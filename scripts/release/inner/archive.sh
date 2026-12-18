#!/bin/bash
# Runs inside a Valve SDK image (no network), started by `archive` in lib.sh: the reproducible archive of one directory.
#   SRC     the directory to archive (a path inside the container)      DST   the file to write
#   PREFIX  directory name that every member gets (empty: none)         KIND  xz (a .tar.xz, the default) or tar
# Members sorted by name, owner 0:0, mtime SOURCE_DATE_EPOCH, GNU format, single-threaded xz: the bytes depend on the files
# and on the tar and xz of the image, not on the host.
set -euo pipefail
[ -n "${SOURCE_DATE_EPOCH:-}" ] || { echo 'SOURCE_DATE_EPOCH is not set' >&2; exit 1; }
: "${SRC:?SRC is not set}" "${DST:?DST is not set}"
[ -d "$SRC" ] || { echo "no such directory: $SRC" >&2; exit 1; }
args=(--sort=name "--mtime=@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner --format=gnu -C "$SRC")
[ -z "${PREFIX:-}" ] || args+=("--transform=s|^\./|$PREFIX/|")
case ${KIND:-xz} in
  xz) tar "${args[@]}" -cf - . | xz -6 -T1 >"$DST" ;;
  tar) tar "${args[@]}" -cf "$DST" . ;;
  *) echo "unknown KIND '$KIND' (xz or tar)" >&2; exit 1 ;;
esac
