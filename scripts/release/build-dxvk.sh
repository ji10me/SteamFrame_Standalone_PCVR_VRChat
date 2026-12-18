#!/usr/bin/env bash
# DXVK-DFR d3d11.dll + dxgi.dll, built from the pinned fork commit and its pinned submodules in Valve's sdk-x86_64-llvm image.
#
#   build-dxvk.sh --out DIR --work DIR        (--work must be new or empty; JOBS=n limits the build parallelism)
#
# Writes to --out:  dfr/d3d11.dll  dfr/dxgi.dll  sources/dxvk-dfr.tar.xz  components/dxvk.json
# The container (inner/dxvk.sh) sees exactly the tree that sources/dxvk-dfr.tar.xz contains: the fork's tree with all six
# submodules (five, plus the one nested in dxbc-spirv) checked out and every .git removed.
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"
parse_args "$@"
need git python3

fetch_git dxvk-dfr "$IN/dxvk-dfr"
fetch_submodules "$IN/dxvk-dfr"
git -C "$IN/dxvk-dfr" submodule status --recursive >&2
strip_git "$IN/dxvk-dfr"

mkdir -p "$OUT/sources"
archive sdk-x86_64-llvm /in/dxvk-dfr /out/sources/dxvk-dfr.tar.xz dxvk-dfr

container_run sdk-x86_64-llvm scripts/release/inner/dxvk.sh

python3 "$REL_DIR/record.py" component dxvk --out "$OUT" --builder sdk-x86_64-llvm --epoch "$(source_date_epoch)" \
  --source dxvk-dfr --file dfr/d3d11.dll --file dfr/dxgi.dll --aux sources/dxvk-dfr.tar.xz
log "dxvk: $OUT/dfr/{d3d11,dxgi}.dll, $OUT/components/dxvk.json"
