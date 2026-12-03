#!/usr/bin/env bash
# Wine's mf.dll (Media Foundation, PE x86_64): Valve's pinned wine commit plus patches/wine-mf-audio-rate-resume, built in Valve's
# sdk-x86_64-llvm image the way Proton builds Wine's PE modules, reduced to this one DLL.
#
#   build-wine-mf.sh --out DIR --work DIR        (--work must be new or empty; JOBS=n limits the build parallelism)
#
# Writes to --out:  wine/mf.dll  sources/wine.tar.xz  components/wine-mf.json
# The container (inner/wine-mf.sh) sees exactly the tree that sources/wine.tar.xz contains: Valve's wine at the pinned commit,
# without .git. The patch stays in this repository and is applied inside the container.
. "$(dirname "$0")/lib.sh"
parse_args "$@"
need git python3

fetch_git wine "$IN/wine"
strip_git "$IN/wine"

mkdir -p "$OUT/sources"
archive sdk-x86_64-llvm /in/wine /out/sources/wine.tar.xz wine

container_run sdk-x86_64-llvm scripts/release/inner/wine-mf.sh

python3 "$REL_DIR/record.py" component wine-mf --out "$OUT" --builder sdk-x86_64-llvm --epoch "$(source_date_epoch)" \
  --source wine --patch patches/wine-mf-audio-rate-resume/rate-resume.patch --file wine/mf.dll --aux sources/wine.tar.xz
log "wine-mf: $OUT/wine/mf.dll, $OUT/components/wine-mf.json"
