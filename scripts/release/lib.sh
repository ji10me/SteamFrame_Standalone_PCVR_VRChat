#!/usr/bin/env bash
# Shared helpers of the release build scripts. Source it:  . "$(dirname "$0")/lib.sh"
#
# Every component is built the same way, locally and in CI:
#   1. the host script (build-<component>.sh) fetches the pinned inputs listed in pins.txt into $IN (network, verified
#      by commit id / SHA-256) and strips every .git;
#   2. the build runs in the pinned Valve container WITHOUT network (container_run), with fixed paths:
#        /repo  this repository (read-only)      /in    the pinned inputs (read-only)
#        /work  scratch, HOME=/work/home         /out   results (host: $OUT)
#      environment: SOURCE_DATE_EPOCH (commit time of this repository), TZ=UTC, LC_ALL=C.UTF-8, JOBS;
#   3. the archives that end up in the outputs (sources/*.tar.xz and the source tar) are made in the same container (archive),
#      so that their bytes come from the image's tar and xz, not from the host's;
#   4. record.py writes $OUT/components/<name>.json (sha256 of every output, sources, patches, builder image).
# shellcheck shell=bash disable=SC2034  # the variables are for the scripts that source this file
set -euo pipefail
umask 022
export LC_ALL=C.UTF-8 TZ=UTC GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null  # a user's git config must not change a checkout

REL_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd "$REL_DIR/../.." && pwd)
PINS=$REL_DIR/pins.txt
CACHE=${SFVR_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/sfvr-release}
JOBS=${JOBS:-$(nproc)}

log() { printf '\n==> %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
need() { for c in "$@"; do command -v "$c" >/dev/null || die "missing tool: $c"; done; }
retry() { local n; for n in 1 2 3 4; do "$@" && return 0; [ "$n" = 4 ] || { log "retry $n: $*"; sleep $((n * 5)); }; done; return 1; }
sha256_of() { sha256sum "$1" | cut -d' ' -f1; }

# pin <name> <column>: 3 = commit | sha256 | image reference, 4 = url | platform, 5 = file name or extra tokens
pin() {
  awk -v n="$1" -v c="$2" '$1 !~ /^#/ && $2 == n { print $c; f = 1; exit } END { exit !f }' "$PINS" || die "no pin named $1 in $PINS"
}

# SOURCE_DATE_EPOCH of every build: the commit time of this repository (override: SOURCE_DATE_EPOCH)
source_date_epoch() { if [ -n "${SOURCE_DATE_EPOCH:-}" ]; then printf '%s\n' "$SOURCE_DATE_EPOCH"; else git -C "$REPO_DIR" log -1 --format=%ct HEAD; fi; }

# fetch_file <pin>: download (cached) and verify the pinned SHA-256; prints the local path
fetch_file() {
  local name=$1 want url file
  want=$(pin "$name" 3); url=$(pin "$name" 4); file=$(awk -v n="$name" '$1 !~ /^#/ && $2 == n { print $5 }' "$PINS")
  file=${file:-${url##*/}}
  mkdir -p "$CACHE"
  if [ ! -f "$CACHE/$file" ] || [ "$(sha256_of "$CACHE/$file")" != "$want" ]; then
    log "download $name"
    retry curl -fsSL -o "$CACHE/$file.part" "$url"
    [ "$(sha256_of "$CACHE/$file.part")" = "$want" ] || die "$name: SHA-256 of $url is not the pinned $want"
    mv "$CACHE/$file.part" "$CACHE/$file"
  fi
  printf '%s\n' "$CACHE/$file"
}

# fetch_git <pin> <dest>: exactly the pinned commit, detached, no history, no tags
fetch_git() {
  local name=$1 dest=$2 commit url
  commit=$(pin "$name" 3); url=$(pin "$name" 4)
  log "fetch $name @ $commit"
  git init -q "$dest"
  git -C "$dest" remote add origin "$url"
  retry git -C "$dest" fetch -q --depth 1 --no-tags origin "$commit"
  git -C "$dest" checkout -q --detach FETCH_HEAD
  [ "$(git -C "$dest" rev-parse HEAD)" = "$commit" ] || die "$name: fetched commit is not the pinned $commit"
}

# fetch_submodules <dest> [path...]: the submodules (all without paths) at exactly the commits the superproject pins, from
# the URLs in its .gitmodules (check-pins.sh makes sure a fork has the same .gitmodules and gitlinks as its official base)
fetch_submodules() {
  local dest=$1; shift
  git -C "$dest" submodule sync -q
  retry git -C "$dest" submodule update --init --recursive --depth 1 --jobs "$JOBS" -- "$@" \
    || retry git -C "$dest" submodule update --init --recursive --jobs "$JOBS" -- "$@"
  local off; off=$(git -C "$dest" submodule status --recursive -- "$@" | grep -c '^[-+U]' || true)
  [ "$off" = 0 ] || die "$off submodule(s) of $dest are not at the commit the superproject pins"
}

# strip_git <dir>: the build sees a plain tree (no version strings derived from a repository, nothing to talk to)
strip_git() { find "$1" -name .git -prune -exec rm -rf {} +; }

# archive <image pin> <src> <dst> [name prefix] [tar]: reproducible archive (members sorted, owner 0, mtime SOURCE_DATE_EPOCH,
# GNU format; single-threaded xz, or a plain tar if the 5th argument is "tar") made by inner/archive.sh in the pinned container.
# <src> and <dst> are paths inside the container (/in, /work, /out as in container_run).
archive() { container_run "$1" scripts/release/inner/archive.sh -e "SRC=$2" -e "DST=$3" -e "PREFIX=${4:-}" -e "KIND=${5:-xz}"; }

# parse_args "$@": --out DIR --work DIR (both required; --work must not exist or be empty). Sets OUT WORK IN.
parse_args() {
  OUT='' WORK=''
  while [ $# -gt 0 ]; do
    case $1 in
      --out) OUT=$(realpath -m "$2"); shift 2 ;;
      --work) WORK=$(realpath -m "$2"); shift 2 ;;
      *) die "unknown argument: $1" ;;
    esac
  done
  [ -n "$OUT" ] && [ -n "$WORK" ] || die "usage: $0 --out DIR --work DIR"
  if [ -e "$WORK" ] && [ -n "$(ls -A "$WORK")" ]; then die "--work $WORK must not exist or be empty"; fi
  IN=$WORK/in
  mkdir -p "$OUT" "$IN" "$WORK/home"
}

# container_run <image pin> <script in this repository> [docker run options]: hermetic build step (see the header).
# SFVR_DOCKER_ARGS adds options for local runs, e.g. "--memory=6g --cpus=4".
container_run() {
  local img=$1 script=$2 ref platform; shift 2
  ref=$(pin "$img" 3); platform=$(pin "$img" 4)
  need docker
  docker image inspect "$ref" >/dev/null 2>&1 || retry docker pull -q --platform "$platform" "$ref" >&2
  log "build in $ref"
  # shellcheck disable=SC2086
  docker run --rm --platform "$platform" --network none -u "$(id -u):$(id -g)" \
    -e HOME=/work/home -e TZ=UTC -e LC_ALL=C.UTF-8 -e "SOURCE_DATE_EPOCH=$(source_date_epoch)" -e "JOBS=$JOBS" \
    -v "$REPO_DIR:/repo:ro" -v "$IN:/in:ro" -v "$WORK:/work" -v "$OUT:/out" -w /work \
    ${SFVR_DOCKER_ARGS:-} --entrypoint /bin/bash "$@" "$ref" "/repo/$script"
}
