#!/usr/bin/env bash
# verify.sh [--repo OWNER/REPO] [--release-dir DIR] [--work DIR] TAG
#
# Audit a release in two steps. Run it in a clean checkout of the commit the release was built from (git checkout TAG).
#  1. Provenance: every file of the release, and FrameSetup.exe inside the Windows zip, must carry a GitHub build-provenance
#     attestation made by the release workflow of OWNER/REPO, for exactly this tag and this commit (gh attestation verify;
#     gh must be logged in: gh auth login).
#  2. Rebuild: build-all.sh rebuilds the components in Valve's digest-pinned containers, package.sh builds the kit, FrameSetup.exe
#     and the release files from them, and compare.py checks that every one of them is byte-identical to the release.
#
#   --repo         the repository that PUBLISHED the release (default: the upstream repository). A release that was built in a
#                  fork is attested in that fork, and GitHub answers 404 for a repository that did not publish it.
#   --release-dir  an already downloaded release instead of `gh release download`: the release/ directory of the dist-a artifact of
#                  a run (gh run download RUN_ID -R OWNER/REPO -n dist-a), e.g. for a draft release or a deleted one
#   --work         where everything is written (default: ./verify-TAG)
# FEX is built natively on aarch64; elsewhere SFVR_FEX_EMULATED=1 runs the arm64 container under qemu-user (about 13 minutes on
# 16 cores). Environment: SFVR_CACHE (download cache, default ~/.cache/sfvr-release), SFVR_DOCKER_ARGS (more docker run options,
# e.g. '--memory=8g --cpus=8'), JOBS (build parallelism, default: all CPUs).
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

REPO=ji10me/SteamFrame_Standalone_PCVR_VRChat RELDIR='' WORK='' TAG=''
while [ $# -gt 0 ]; do
  case $1 in
    --repo) REPO=$2; shift 2 ;;
    --release-dir) RELDIR=$(realpath "$2"); shift 2 ;;
    --work) WORK=$(realpath -m "$2"); shift 2 ;;
    -*) die "unknown option: $1" ;;
    *) TAG=$1; shift ;;
  esac
done
[ -n "$TAG" ] || die "usage: $0 [--repo OWNER/REPO] [--release-dir DIR] [--work DIR] TAG"
WORK=${WORK:-$PWD/verify-$TAG}
need gh git docker python3 sha256sum
gh auth status >/dev/null 2>&1 || die "gh is not logged in: attestations are looked up through the GitHub API (gh auth login, or set GH_TOKEN)"
[ -z "$(git -C "$REPO_DIR" status --porcelain --untracked-files=no)" ] || die "the checkout has uncommitted changes"
COMMIT=$(git -C "$REPO_DIR" rev-parse HEAD)
mkdir -p "$WORK"

if [ -z "$RELDIR" ]; then
  RELDIR=$WORK/release
  mkdir -p "$RELDIR"
  gh release download "$TAG" -R "$REPO" -D "$RELDIR" --clobber
fi
(cd "$RELDIR" && sha256sum -c SHA256SUMS)
python3 - "$RELDIR/SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip" "$WORK/extra" <<'PY'
import sys, zipfile
zipfile.ZipFile(sys.argv[1]).extract('FrameSetup.exe', sys.argv[2])
PY

# verify_attestation <file>: gh's own message tells a wrong tag or commit; a 404 does not tell a wrong repository from a modified file
verify_attestation() {
  local file=$1 output
  if output=$(gh attestation verify "$file" -R "$REPO" --signer-workflow "$REPO/.github/workflows/release.yml" \
      --source-ref "refs/tags/$TAG" --source-digest "$COMMIT" 2>&1); then
    echo "attested: ${file##*/}"
    return
  fi
  printf '%s\n' "$output" >&2
  case $output in
    *"HTTP 404"*) echo "hint: GitHub has no attestation for ${file##*/} in $REPO. Either $REPO did not publish this release (--repo OWNER/REPO: the repository whose Releases page it came from), or the file is not what the release workflow built. GitHub answers 404 in both cases." >&2 ;;
  esac
  die "no valid attestation for ${file##*/}"
}

log "provenance: $REPO, workflow release.yml, tag $TAG, commit $COMMIT"
for f in "$RELDIR"/* "$WORK/extra/FrameSetup.exe"; do verify_attestation "$f"; done

log "rebuild"
rm -rf "$WORK/rebuild" "$WORK/build"
"$REL_DIR/build-all.sh" --out "$WORK/rebuild" --work "$WORK/build"
python3 "$REL_DIR/compare.py" "$RELDIR" "$WORK/rebuild"
