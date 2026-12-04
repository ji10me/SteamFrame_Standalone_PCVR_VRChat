#!/usr/bin/env bash
# build-all.sh --out DIR --work DIR
#
# Everything CI builds, with the same scripts: the four components and the release assets.
#   OUT/assets/   component outputs, sources/, components/      OUT/release/ and OUT/extra/  from package.sh
# FEX is built for aarch64: on an aarch64 host, or with SFVR_FEX_EMULATED=1 (qemu-user, slower).
# Local runs: SFVR_DOCKER_ARGS='--memory=8g --cpus=4' limits the containers, JOBS sets the build parallelism.
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

OUT='' WORK=''
while [ $# -gt 0 ]; do
  case $1 in
    --out) OUT=$(realpath -m "$2"); shift 2 ;;
    --work) WORK=$(realpath -m "$2"); shift 2 ;;
    *) die "unknown argument: $1" ;;
  esac
done
[ -n "$OUT" ] && [ -n "$WORK" ] || die "usage: $0 --out DIR --work DIR"

for c in fex dxvk wine-mf gstreamer; do  # fex first: off aarch64 it stops at once unless SFVR_FEX_EMULATED=1
  "$REL_DIR/build-$c.sh" --out "$OUT/assets" --work "$WORK/$c"
done
"$REL_DIR/package.sh" --assets "$OUT/assets" --out "$OUT" --work "$WORK/package"
