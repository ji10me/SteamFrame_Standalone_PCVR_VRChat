#!/usr/bin/env bash
# Inside Valve's sdk-x86_64-llvm image, no network; started by build-gstreamer.sh.
#   /repo this repository (ro)   /in/gstreamer pristine GStreamer monorepo, tag 1.22.0 (ro)   /work scratch   /out results
# Builds gst-plugins-good's V4L2 plugin with the repository's patches. The image has no GStreamer development files, so core and base are
# built from the same tree: the plugin is linked and load-tested against them, but only the plugin is shipped (stripped, as
# /out/video/libgstvideo4linux2.so). At run time it binds to the GStreamer of Proton: built from the 1.22 headers it declares plugin API
# 1.22, which Proton's 1.22.x loads (headers of 1.24 would make that runtime refuse it).
set -euo pipefail
umask 022
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
log() { printf '\n==> %s\n' "$*" >&2; }
: "${GST_PATCHES:?the patches to apply are set by build-gstreamer.sh}"

SRC=/work/src/gstreamer BUILD=/work/build/gstreamer DEST=/work/dest PLUG=/work/plugin
P=$PLUG/libgstvideo4linux2.so
export PATH=${PATH#/usr/lib/ccache:} CC=clang CXX=clang++   # the image's clang (its gcc is a link to it), not through ccache

rm -rf /work/src /work/build "$DEST" "$PLUG"
mkdir -p /work/src "$PLUG"
cp -a /in/gstreamer "$SRC"   # the input is read-only; patch and meson write into the tree

log "patch gst-plugins-good: $GST_PATCHES"
for p in $GST_PATCHES; do patch -d "$SRC/subprojects/gst-plugins-good" -p1 --fuzz=0 -i "/repo/$p"; done

# Only core, base and good, and in good only the V4L2 plugin: no other subproject or plugin, tests, examples, docs, introspection, orc
# or translations (auto_features=disabled covers every feature option not named). The V4L2 plugin takes no libv4l2 and no libgudev
# (their DT_NEEDED would not exist in the guest) but keeps probing: that is what registers the codec elements (v4l2h264dec) from
# /dev/video* when the plugin loads. The tools are for the load test below only; the PTP helper is not given capabilities (no setcap).
# -ffile-prefix-map and the relative source paths that meson passes keep the build directories out of the binary; --build-id gives it
# a build id like the previous plugin had.
log "configure"
meson setup "$BUILD" "$SRC" --prefix=/usr --libdir=lib --buildtype=release --wrap-mode=nodownload \
  -Dc_args="-ffile-prefix-map=$SRC=/gstreamer -ffile-prefix-map=$BUILD=/build" -Dc_link_args=-Wl,--build-id=sha1 \
  -Dauto_features=disabled -Dbase=enabled -Dgood=enabled \
  -Dtests=disabled -Dexamples=disabled -Dintrospection=disabled -Ddoc=disabled -Dorc=disabled -Dnls=disabled -Dtools=enabled \
  -Dgstreamer:ptp-helper-permissions=none \
  -Dgst-plugins-good:v4l2=enabled -Dgst-plugins-good:v4l2-probe=true \
  -Dgst-plugins-good:v4l2-libv4l2=disabled -Dgst-plugins-good:v4l2-gudev=disabled

log "build"
ninja -C "$BUILD" -j "${JOBS:-$(nproc)}"
meson install -C "$BUILD" --no-rebuild --destdir "$DEST" --quiet   # removes the RUNPATH entry that meson gave the build-tree binaries

# meson leaves the text of the removed RUNPATH (relative paths into the build tree) unreferenced in .dynstr: blank it in place
cp "$DEST/usr/lib/gstreamer-1.0/libgstvideo4linux2.so" "$P"
python3 - "$P" <<'PY'
import re, sys
data = open(sys.argv[1], 'rb').read()
open(sys.argv[1], 'wb').write(re.sub(rb'\$ORIGIN/[^\0]*', lambda m: b'\0' * len(m.group()), data))
PY
llvm-strip --strip-debug "$P"

log "check the plugin"
dynamic=$(readelf -d "$P")
needed=$(sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p' <<<"$dynamic")
printf 'DT_NEEDED: %s\n' "$(tr '\n' ' ' <<<"$needed")" >&2
extra=$(grep -vxE 'libgst(reamer|base|video|allocators)-1\.0\.so\.0|libg(lib|object)-2\.0\.so\.0|libc\.so\.6|libm\.so\.6' <<<"$needed" || true)
[ -z "$extra" ] || die "DT_NEEDED is not only soname of the GStreamer, GLib and C libraries: $extra"
if grep -qE '\((RPATH|RUNPATH)\)' <<<"$dynamic"; then die "the plugin has an RPATH/RUNPATH"; fi
sections=$(readelf -S -W "$P")
if grep -q '\.debug_' <<<"$sections"; then die "debug info is left"; fi
max=$(readelf --dyn-syms -W "$P" | grep -o 'GLIBC_[0-9.]*' | sort -V | tail -1 || true)
printf 'highest glibc symbol version: %s\n' "${max:-none}" >&2
[ "$(printf '%s\n' "${max#GLIBC_}" 2.41 | sort -V | tail -1)" = 2.41 ] || die "needs $max, the Steam Runtime 4 has glibc 2.41"
if grep -aqE '/work|/in/|/out/|/repo|/home/|/root|[$]ORIGIN' "$P"; then die "build paths in the plugin"; fi
for marker in FRAME_V4L2_IRIS_RESTART FRAME_V4L2_IRIS_POOL; do grep -aq "$marker" "$P" || die "$marker is not in the plugin: patches not built in"; done

# Load test in the GStreamer 1.22.0 of this build (no /dev/video* here, so only the elements that need no device): the plugin declares
# API 1.22 and registers its elements.
export LD_LIBRARY_PATH=$DEST/usr/lib GST_REGISTRY_1_0=/work/registry.bin GST_REGISTRY_FORK=no \
  GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_PATH_1_0=$PLUG
for element in v4l2src v4l2sink v4l2radio; do "$DEST/usr/bin/gst-inspect-1.0" --exists "$element" || die "$element is not registered"; done
declared=$(python3 -c 'import ctypes, sys
f = ctypes.CDLL(sys.argv[1]).gst_plugin_video4linux2_get_desc
f.restype = ctypes.POINTER(ctypes.c_int)
print(f()[0], f()[1])' "$P")
[ "$declared" = '1 22' ] || die "the plugin declares GStreamer '$declared', not '1 22'"

install -D -m 0644 "$P" /out/video/libgstvideo4linux2.so
log "libgstvideo4linux2.so ready after ${SECONDS} s: $(sha256sum "$P" | cut -d' ' -f1)"
