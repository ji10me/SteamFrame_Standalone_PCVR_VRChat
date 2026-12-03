#!/usr/bin/env bash
# The 8 aarch64 Linux FEX binaries (FEX FEXBash FEXGetConfig FEXOfflineCompiler FEXServer FEXServerManager FEXpidof FEXCompatTool)
# of the EAC fork, built from the pinned fork commit and its pinned submodules in Valve's sdk-arm64-llvm image, and packed as
# fex/runtime.tar.xz (the format the installer verifies: installer/prebuilt_fex.py).
#
#   build-fex.sh --out DIR --work DIR        (--work must be new or empty; JOBS=n limits the build parallelism)
#
# Needs an aarch64 Linux host: the image only exists for arm64 and FEX does not cross-compile (CI: ubuntu-24.04-arm, about 5 minutes).
# SFVR_FEX_EMULATED=1 runs the arm64 container under qemu-user on any other host instead: about 13 minutes on a 16-core PC
# (JOBS=5, SFVR_DOCKER_ARGS='--cpus=12'). The same image, sources and recipe give the same bytes, so an emulated
# build that is byte-identical to the release counts as a rebuild. It needs a qemu-user binfmt handler for aarch64 with the F
# flag (your distribution's qemu-user-static, or docker run --privileged --rm tonistiigi/binfmt --install arm64), else the arm64
# container cannot run.
#
# Writes to --out:  fex/runtime.tar.xz  sources/fex-eac.tar.xz  components/fex.json
# The container (inner/fex.sh) sees exactly the tree that sources/fex-eac.tar.xz contains: the fork's tree with the eight
# submodules scripts/build-fex-stage.sh initialises (the others are tests, Vulkan headers, the VIXL simulator, Zydis and Tracy),
# every .git removed. Next to it: the two pinned Linux license texts (for the DRM headers' license notice) and the
# `git submodule status` text of the fetched tree, which is recorded in the archive's PREBUILT.json (git itself is gone by then).
. "$(dirname "$0")/lib.sh"
case $(uname -m) in
  aarch64 | arm64) ;;
  *) [ "${SFVR_FEX_EMULATED:-}" = 1 ] || die "FEX is built natively on aarch64 Linux (CI: ubuntu-24.04-arm), not on $(uname -m); SFVR_FEX_EMULATED=1 runs the arm64 container under qemu-user (about 13 minutes on 16 cores; needs a qemu-user binfmt handler for aarch64)" ;;
esac
parse_args "$@"
need git curl python3

SUBMODULES=(Source/Common/cpp-optparse External/fmt External/drm-headers External/xxhash External/jemalloc_glibc External/range-v3 External/unordered_dense External/rpmalloc)
fetch_git fex-eac "$IN/fex-eac"
fetch_submodules "$IN/fex-eac" "${SUBMODULES[@]}"
# without the "(describe)" suffix: it depends on the git version and on which tags the shallow clones have
git -C "$IN/fex-eac" submodule status --recursive | sed 's/ ([^)]*)$//' >"$IN/fex-eac.submodules"
cat "$IN/fex-eac.submodules" >&2
strip_git "$IN/fex-eac"
cp "$(fetch_file linux-gpl-2.0)" "$IN/linux-gpl-2.0"
cp "$(fetch_file linux-syscall-note)" "$IN/linux-syscall-note"

mkdir -p "$OUT/sources"
archive sdk-arm64-llvm /in/fex-eac /out/sources/fex-eac.tar.xz fex-eac

container_run sdk-arm64-llvm scripts/release/inner/fex.sh

python3 "$REL_DIR/record.py" component fex --out "$OUT" --builder sdk-arm64-llvm --epoch "$(source_date_epoch)" \
  --source fex-eac --file fex/runtime.tar.xz --aux sources/fex-eac.tar.xz
log "fex: $OUT/fex/runtime.tar.xz, $OUT/components/fex.json"
