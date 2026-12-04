#!/bin/bash
# Runs inside Valve's sdk-arm64-llvm image (aarch64 Linux, no network): builds the 8 FEX binaries of the EAC fork and packs
# /out/fex/runtime.tar.xz (format frame-fex-prebuilt-v2, see scripts/release/pack_fex.py).
#   /in/fex-eac             the fork's tree with the 8 submodules scripts/build-fex-stage.sh initialises (no .git)
#   /in/fex-eac.submodules  their `git submodule status --recursive` (git is not available here)
#   /in/linux-gpl-2.0  /in/linux-syscall-note   pinned Linux license texts that the DRM headers' license notice refers to
#   /repo                   this repository, read-only
#
# The recipe is scripts/build-fex-stage.sh (same cmake options, same 8 targets, `cmake --install --component Runtime --strip`),
# fixed for a build that has to come out identical everywhere:
#   * compiler: the image's clang 22.1.8 (/opt/llvm-mingw/bin; not the ccache shims that lead PATH), GNU ld 2.44 and libstdc++ 14
#     of the image. The binaries link dynamically against the Frame's glibc, libstdc++ and libgcc_s.
#   * -DTUNE_CPU=<pin fex-tune-cpu> (cortex-a720: what `native` resolves to on the Frame, 2x A520, 5x A720, 1x X4); never `native`.
#   * fixed paths (/work/src/fex-eac, /work/build/fex), mapped to "." by -ffile-prefix-map.
#   * __DATE__/__TIME__ (embedded in the guest's uname -v and /proc/version by three sources) are stamped by clang from
#     SOURCE_DATE_EPOCH; the build stops if it does not.
#   * no git: -DOVERRIDE_VERSION and -DOVERRIDE_HASH replace `git describe` and `git rev-parse` (CMakeLists.txt).
#   * -fstack-protector-strong and -Wl,--build-id: what the v0.3.7 binaries have (the distribution clang of the author's Frame
#     defaults to both). -DENABLE_GDB_SYMBOLS=ON: the author's build host had gdb/jit-reader.h, so FEX's CMake enabled it (the
#     image has the header too; the option is explicit so that it cannot turn off silently).
#   * -DENABLE_CCACHE=OFF, `llvm-strip` of the image as CMAKE_STRIP.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
[ -n "${SOURCE_DATE_EPOCH:-}" ] || { echo 'SOURCE_DATE_EPOCH is not set' >&2; exit 1; }
# shellcheck source=../lib.sh
. /repo/scripts/release/lib.sh # pin, log, die

LLVM=/opt/llvm-mingw/bin
export PATH=$LLVM:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
SRC=/work/src/fex-eac B=/work/build/fex STAGE=/work/stage
TUNE_CPU=$(pin fex-tune-cpu 3)
COMMIT=$(pin fex-eac 3)
# What FEX reports as its version (`FEXGetConfig --version`, the FEXServer banner, VERSIONS.txt, the guest's uname -v). FEX keeps
# it in 30 bytes (CPUID leaf 0x40000001, static_assert in CPUID.cpp), and without git it has no `git describe`: the pin name and
# the abbreviated commit id of the fork, so it can only be stale if the pin is.
VERSION=fex-eac-${COMMIT:0:7}
TARGETS=(FEX FEXBash FEXGetConfig FEXOfflineCompiler FEXServer FEXServerManager FEXpidof FEXCompatTool)

log "toolchain"
LD=$("$LLVM/clang" -print-prog-name=ld)
"$LLVM/clang++" --version | sed -n 1p
"$LD" --version | sed -n 1p
want=$(date -u -d "@$SOURCE_DATE_EPOCH" '+"%b %e %Y" "%T"')
got=$(echo '__DATE__ __TIME__' | "$LLVM/clang" -E -P -x c -)
[ "$got" = "$want" ] || die "clang stamps __DATE__ __TIME__ as $got, not $want (SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH)"

log "configure $VERSION (TUNE_CPU=$TUNE_CPU)"
mkdir -p /work/src /out/fex
cp -a /in/fex-eac "$SRC"
FLAGS="-fstack-protector-strong -ffile-prefix-map=$SRC=. -ffile-prefix-map=$B=."
cmake -S "$SRC" -B "$B" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_COMPILER="$LLVM/clang" -DCMAKE_CXX_COMPILER="$LLVM/clang++" -DCMAKE_ASM_COMPILER="$LLVM/clang" \
  -DCMAKE_STRIP="$LLVM/llvm-strip" "-DCMAKE_C_FLAGS=$FLAGS" "-DCMAKE_CXX_FLAGS=$FLAGS" -DCMAKE_EXE_LINKER_FLAGS=-Wl,--build-id \
  -DBUILD_STEAM_SUPPORT=ON -DBUILD_TESTING=OFF -DBUILD_THUNKS=OFF -DBUILD_FEXCONFIG=OFF \
  -DENABLE_LTO=OFF -DENABLE_ASSERTIONS=OFF -DENABLE_CCACHE=OFF -DENABLE_GDB_SYMBOLS=ON \
  -DTUNE_CPU="$TUNE_CPU" -DOVERRIDE_VERSION="$VERSION" -DOVERRIDE_HASH="$COMMIT" \
  -DCMAKE_CXX_SCAN_FOR_MODULES=OFF -DCMAKE_INSTALL_PREFIX=/usr

log "build ${TARGETS[*]} (-j $JOBS)"
cmake --build "$B" --target "${TARGETS[@]}" -j "$JOBS"
DESTDIR=$STAGE cmake --install "$B" --component Runtime --strip

log "pack"
python3 /repo/scripts/release/pack_fex.py --in /in --stage "$STAGE" --tune-cpu "$TUNE_CPU" --epoch "$SOURCE_DATE_EPOCH" --out /out/fex/runtime.tar.xz
