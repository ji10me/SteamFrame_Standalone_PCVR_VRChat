#!/usr/bin/env bash
# Runs inside Valve's sdk-x86_64-llvm image (lib.sh container_run; started by build-wine-mf.sh): /repo and /in read-only, no network.
# Builds the PE x86_64 mf.dll of Valve's wine tree (/in/wine) plus patches/wine-mf-audio-rate-resume with the configure options and
# compiler flags of Valve's Proton build (its Makefile.in: WINE_AUTOCONF_ARGS, CFLAGS, x86_64_CFLAGS), reduced to this one DLL.
# In this image Proton's MINGW_TYPE is clang: `--with-mingw=clang` makes Wine's configure use the image's `clang -target x86_64-windows`
# with lld and Wine's own import libraries and compiler-rt; no mingw CRT and no C library of the toolchain go into the DLL.
set -euo pipefail

: "${SOURCE_DATE_EPOCH:?}" "${JOBS:?}"
SRC=/work/src/wine BUILD=/work/build/wine DLL=dlls/mf/x86_64-windows/mf.dll
log() { printf '\n==> %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# ccache is first in the image's PATH: keep it out of the build.
export CCACHE_DISABLE=1

log "toolchain"
clang --version | sed -n 1p >&2
ld.lld --version >&2
autoconf --version | sed -n 1p >&2

mkdir -p /work/src "$BUILD" /out/wine
cp -a /in/wine "$SRC"
cd "$SRC"

log "patch: patches/wine-mf-audio-rate-resume"
patch -p1 --fuzz=0 --no-backup-if-mismatch -i /repo/patches/wine-mf-audio-rate-resume/rate-resume.patch

# Valve builds from a tree without generated files: autogen.sh writes the server headers and winevulkan sources, updates the
# .spec files and runs autoreconf (autoconf 2.72 in the image). All offline.
log "autogen"
./autogen.sh

# Proton's flags for x86_64 PE code (Makefile.in: x86_64_CFLAGS, CFLAGS). Valve maps its source directory to "." with
# -ffile-prefix-map; so do we, and the build directory too: no in-container path stays in __FILE__ strings or debug information.
cflags="-mcmodel=small -march=nocona -mtune=core-avx2 -mfpmath=sse -O2 -fwrapv -fno-strict-aliasing -ggdb -ffunction-sections \
-fdata-sections -fno-omit-frame-pointer -ffile-prefix-map=$SRC=. -ffile-prefix-map=$BUILD=."

# Every optional library off, so that nothing of the image's -dev packages is probed or can leak into the build: all --without-*
# switches of this tree except mingw (the PE cross compiler) and pthread (Wine cannot work without it), plus --without-x.
mapfile -t without < <("$SRC/configure" --help | sed -n 's/^  \(--without-[a-z0-9-]*\) .*/\1/p' | grep -vx -e --without-mingw -e --without-pthread)
[ "${#without[@]}" -gt 0 ] || die "no --without-* switches found in configure --help"

log "configure"
cd "$BUILD"
CROSSCFLAGS=$cflags "$SRC/configure" --enable-werror --with-mingw=clang --disable-tests --enable-archs=x86_64 --without-x "${without[@]}"

log "build (-j $JOBS)"
make -j"$JOBS" "$DLL"

# -ggdb on this target puts CodeView into the objects, which lld does not copy into the image: the DLL has no debug information.
# The strip is a safeguard against any DWARF that a flag change would let through; the COFF symbol table stays (function names
# for Wine backtraces and for auditing).
log "install"
out=/out/wine/mf.dll
llvm-strip --strip-debug -o "$out" "$DLL"
chmod 0644 "$out"

# Checks on the product: lld took the PE timestamp from SOURCE_DATE_EPOCH, no debug sections are left, and nothing of this
# container's layout is embedded.
hdr=$(llvm-readobj --file-headers --sections "$out")
grep -q "TimeDateStamp: .*(0x$(printf '%08X' "$SOURCE_DATE_EPOCH"))" <<<"$hdr" || die "mf.dll: PE TimeDateStamp is not SOURCE_DATE_EPOCH ($SOURCE_DATE_EPOCH)"
! grep -q 'Name: \.debug' <<<"$hdr" || die "mf.dll: debug sections left"
! grep -aqP '(?<![\w.-])/(work|in|out|repo)(/|\x00)' "$out" || die "mf.dll: container path embedded"
sha256sum "$out" >&2
