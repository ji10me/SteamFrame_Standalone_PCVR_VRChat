#!/usr/bin/env bash
# package.sh --assets DIR --out DIR --work DIR
#
# BUILD.json -> kit (frame-payload.zip) -> FrameSetup.exe -> release assets, from the outputs of the component builds.
# --assets has the layout that build-*.sh produce into one directory:
#   dfr/ wine/ video/ fex/   the binaries of the kit          components/*.json   one record per build
#   sources/*.tar.xz         the pinned upstream trees
# Result: OUT/release/  the files that a release publishes (and attests): the Windows distribution zip, frame-payload.zip
#                       (the kit that FrameSetup.exe embeds, also what the Linux install uses), BUILD.json,
#                       SteamFrame-PCVR-VRChat-source.tar, SHA256SUMS
#         OUT/extra/    files that are attested but not published separately (FrameSetup.exe, which is inside the zip)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

ASSETS='' args=()
while [ $# -gt 0 ]; do
  case $1 in --assets) ASSETS=$(realpath "$2"); shift 2 ;; *) args+=("$1"); shift ;; esac
done
[ -d "$ASSETS" ] || die "usage: $0 --assets DIR --out DIR --work DIR"
parse_args "${args[@]}"
need git python3 sha256sum
for f in dfr/d3d11.dll dfr/dxgi.dll wine/mf.dll video/libgstvideo4linux2.so fex/runtime.tar.xz; do
  [ -f "$ASSETS/$f" ] || die "missing component output $ASSETS/$f"
done
if [ -n "$(git -C "$REPO_DIR" status --porcelain --untracked-files=no)" ] && [ -z "${SFVR_ALLOW_DIRTY:-}" ]; then
  die "uncommitted changes: BUILD.json would name a commit that is not what was built (SFVR_ALLOW_DIRTY=1 overrides)"
fi
EPOCH=$(source_date_epoch)
COMMIT=$(git -C "$REPO_DIR" rev-parse HEAD)

log 'BUILD.json'
python3 "$REL_DIR/record.py" build --components "$ASSETS/components" --source-commit "$COMMIT" --epoch "$EPOCH" --out "$IN/BUILD.json"

log 'inputs'
mkdir -p "$IN/assets" "$IN/openvr"
for d in dfr wine video fex; do cp -R "$ASSETS/$d" "$IN/assets/$d"; done
cp "$(fetch_file openvr-header)" "$IN/openvr/openvr.h"
cp "$(fetch_file openvr-license)" "$IN/openvr/LICENSE"
cp "$(fetch_file openssh)" "$IN/openssh.zip"
container_run sdk-x86_64-llvm scripts/release/inner/package.sh

log 'release assets'
REL=$OUT/release EXTRA=$OUT/extra
rm -rf "$REL" "$EXTRA"; mkdir -p "$REL" "$EXTRA"
cp "$WORK/kit/SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip" "$WORK/kit/frame-payload.zip" "$IN/BUILD.json" "$REL/"
cp "$WORK/kit/FrameSetup.exe" "$EXTRA/"

# The corresponding source of every binary, in the same release: this repository at the built commit (patches, build
# scripts, installer) and the pinned upstream trees exactly as the builds saw them.
S=$WORK/source-bundle; mkdir -p "$S/upstream"
git -C "$REPO_DIR" archive --format=tar --prefix=SteamFrame_Standalone_PCVR_VRChat/ "$COMMIT" >"$S/repository.tar"
cp "$ASSETS"/sources/*.tar.xz "$S/upstream/"
cp "$IN/BUILD.json" "$S/"
cat >"$S/README.txt" <<EOF
Corresponding source of the binaries in this release / このリリースのバイナリに対応するソース

repository.tar   this repository at commit $COMMIT: in-repo patches (patches/), build scripts (scripts/release/), installer
upstream/*.tar.xz  the pinned upstream source trees exactly as the build containers saw them (no .git); the pins
                 (URL, full commit id, SHA-256) are in scripts/release/pins.txt and BUILD.json
BUILD.json       which sources, patches and build image produced which binary, with SHA-256 of every input/output

Rebuild and compare: docs/REPRODUCIBLE_BUILDS.en.md (inside repository.tar), scripts/release/verify.sh
EOF
archive sdk-x86_64-llvm /work/source-bundle /out/release/SteamFrame-PCVR-VRChat-source.tar '' tar

(cd "$REL" && find . -maxdepth 1 -type f -printf '%P\n' | LC_ALL=C sort | xargs -d '\n' sha256sum --) >"$WORK/SHA256SUMS"
mv "$WORK/SHA256SUMS" "$REL/SHA256SUMS"
log 'done'
(cd "$OUT" && sha256sum release/* extra/*) >&2
