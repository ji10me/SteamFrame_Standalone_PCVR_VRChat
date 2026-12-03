#!/usr/bin/env bash
# Runs inside Valve's sdk-x86_64-llvm image (lib.sh container_run; started by build-dxvk.sh): /repo and /in read-only, no network.
# Builds d3d11.dll and dxgi.dll of the DXVK-DFR fork with the image's llvm-mingw (clang/lld), meson, ninja and glslang, exactly as
# the fork documents (frame/docs/BUILD_AND_USE.en.md): meson release build with its own build-win64.txt cross file, d3d8/d3d9/d3d10
# off. In this image x86_64-w64-mingw32-{gcc,g++} (the names in that cross file) are wrappers around clang, so it works unchanged.
set -euo pipefail

SRC=/work/src/dxvk-dfr BUILD=/work/build/dxvk
log() { printf '\n==> %s\n' "$*" >&2; }
: "${JOBS:?}" "${SOURCE_DATE_EPOCH:?}"   # both are set by container_run

# ccache is first in the image's PATH: keep it out of the build. PYTHONHASHSEED: no hash-order dependent generator output.
# GIT_CEILING_DIRECTORIES: DXVK's vcs_tag runs `git describe`; the tree has no .git, so the version stays the project version.
export CCACHE_DISABLE=1 PYTHONHASHSEED=0 GIT_CEILING_DIRECTORIES=/work

log "toolchain: meson $(meson --version), ninja $(ninja --version), $(glslang --version | sed -n 1p), \
$(x86_64-w64-mingw32-g++ --version | sed -n 1p), $(ld.lld --version)"

mkdir -p /work/src /work/build /out/dfr
cp -a /in/dxvk-dfr "$SRC"
cd "$SRC"

# meson spells every source path relative to the build directory (../../src/dxvk-dfr/src/...), and DXVK's asserts embed them via
# __FILE__: map that prefix to "dxvk-dfr", so no in-container layout ends up in the DLLs.
# Debug info is stripped at link time (the DLLs would otherwise carry the DWARF of the toolchain's CRT objects, with the paths of
# the machine that built llvm-mingw); the COFF symbol table stays (function names for Wine backtraces and for anyone auditing the DLL).
prefix=$(realpath -m --relative-to="$BUILD" "$SRC")
log "meson setup"
meson setup "$BUILD" --cross-file build-win64.txt --buildtype release --wrap-mode=nodownload \
  -Denable_d3d8=false -Denable_d3d9=false -Denable_d3d10=false \
  "-Dc_args=-ffile-prefix-map=$prefix=dxvk-dfr" "-Dcpp_args=-ffile-prefix-map=$prefix=dxvk-dfr" \
  -Dc_link_args=-Wl,--strip-debug -Dcpp_link_args=-Wl,--strip-debug

log "build (-j $JOBS)"
meson compile -C "$BUILD" -j "$JOBS"

# Checks on the product: lld took the PE timestamp from SOURCE_DATE_EPOCH, no debug sections are left, the source paths were mapped and
# nothing of this container's layout is embedded. What is left of absolute paths comes from the image's own libc++abi.
check_dll() {
  python3 - "$1" "$SOURCE_DATE_EPOCH" "$prefix" <<'EOF'
import re, struct, sys
path, epoch, prefix = sys.argv[1], int(sys.argv[2]), sys.argv[3].encode()
d = open(path, 'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
assert d[:2] == b'MZ' and d[pe:pe + 4] == b'PE\0\0', 'not a PE file'
machine, count, stamp, _, _, optional, _ = struct.unpack_from('<HHIIIHH', d, pe + 4)
assert machine == 0x8664, 'not an x86-64 PE'
assert stamp == epoch, 'TimeDateStamp %#x is not SOURCE_DATE_EPOCH %#x' % (stamp, epoch)
table = pe + 24 + optional
names = [d[o:o + 8].rstrip(b'\0').decode() for o in range(table, table + 40 * count, 40)]
assert not [n for n in names if n.startswith(('/', '.debug'))], 'debug sections left: %s' % names
assert not re.search(rb'[\\/]'.join(map(re.escape, prefix.split(b'/'))), d), 'source paths not mapped by -ffile-prefix-map'
assert not re.search(rb'(?<![\w.-])/(?:work|in|out|repo)(?:/|\0)', d), 'container path embedded'
print('%s: %d bytes, TimeDateStamp %#x, sections %s' % (path, len(d), stamp, ' '.join(names)), file=sys.stderr)
for p in sorted(set(re.findall(rb'(?<![\w.-])/(?:tmp|home|opt|usr|root|build)/[\w./+-]*', d))):
    print('  absolute path left: %s' % p.decode(), file=sys.stderr)
EOF
}

log "check and install"
for dll in d3d11 dxgi; do
  check_dll "$BUILD/src/$dll/$dll.dll"
  install -m 0644 "$BUILD/src/$dll/$dll.dll" "/out/dfr/$dll.dll"
done
(cd /out/dfr && sha256sum d3d11.dll dxgi.dll >&2)
