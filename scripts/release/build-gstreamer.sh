#!/usr/bin/env bash
# GStreamer's V4L2 plugin for the x86-64 guest (VRChat under FEX + Proton): video/libgstvideo4linux2.so.
#   scripts/release/build-gstreamer.sh --out DIR --work DIR
# Input: the official GStreamer monorepo at tag 1.22.0 (core, base and good in one commit; pins.txt `gstreamer`), plus the two
# patches of patches/gstreamer-iris-drain-restart (Frame Iris decoder), built in Valve's sdk-x86_64-llvm image (inner/gstreamer.sh).
# Output: $OUT/video/libgstvideo4linux2.so  $OUT/sources/gstreamer.tar.xz  $OUT/components/gstreamer.json
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"
parse_args "$@"
need git python3

# Applied in this order, with `patch -p1 --fuzz=0`, to subprojects/gst-plugins-good. restart-after-drain.patch is history that the
# README of the directory says must never be stacked on frame-iris-compat.patch.
PATCHES=(patches/gstreamer-iris-drain-restart/frame-iris-compat.patch patches/gstreamer-iris-drain-restart/lifecycle-errors.patch)

fetch_git gstreamer "$IN/gstreamer"
strip_git "$IN/gstreamer"
mkdir -p "$OUT/sources"
archive sdk-x86_64-llvm /in/gstreamer /out/sources/gstreamer.tar.xz gstreamer

container_run sdk-x86_64-llvm scripts/release/inner/gstreamer.sh -e "GST_PATCHES=${PATCHES[*]}"

record=()
for p in "${PATCHES[@]}"; do record+=(--patch "$p"); done
python3 "$REL_DIR/record.py" component gstreamer --out "$OUT" --builder sdk-x86_64-llvm --epoch "$(source_date_epoch)" \
  --source gstreamer "${record[@]}" --file video/libgstvideo4linux2.so --aux sources/gstreamer.tar.xz
log "gstreamer: $(sha256_of "$OUT/video/libgstvideo4linux2.so")  video/libgstvideo4linux2.so"
