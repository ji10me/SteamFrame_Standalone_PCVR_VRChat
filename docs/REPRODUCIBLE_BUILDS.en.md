# Auditable release builds

[日本語](REPRODUCIBLE_BUILDS.md) | **English**

Every binary in a release is built by GitHub Actions from pinned sources, inside Valve's own build containers (pinned by digest).
Everything is built twice, on two separate runner VMs of the same image in the same workflow, and the two builds must be byte-identical: that catches leaks of the clock, the host, the CPU or the build parallelism into the bytes, not a compromised workflow.
The files of a release carry GitHub build-provenance attestations, and the corresponding source is attached to the same release.
This page says who you have to trust, what you would have to read to audit a release, and how to verify one.
It does not say that the software works or that it is safe. To check a release, go to [Verify a release](#verify-a-release); the sections before it are for auditing what goes into the build.

## Who you have to trust

| | Windows install (`FrameSetup.exe`) | Linux install (`frame-payload.zip`) |
|---|:---:|:---:|
| **Valve**: the SDK containers that build everything, the Proton, Wine and OpenVR sources, and the Steam, Proton and FEX that are already on your Frame | yes | yes |
| **GitHub**: runs the workflow, signs the attestations, hosts the sources and the release | yes | yes |
| **Microsoft**: Windows itself, and the Win32-OpenSSH binaries inside `FrameSetup.exe` | yes | **no** |
| The SFVR author, the DXVK-DFR author, the authors of the FEX fork, the authors of patches | **no** | **no** |

The people in the last row are not trusted; you audit what they changed (next section).
The Linux install does not use `FrameSetup.exe` or OpenSSH. What reaches the Frame (DXVK, `mf.dll`, the GStreamer plugin, FEX, the installer scripts) is built in Valve's containers from pinned sources and contains no Microsoft-only input.

## What you have to read

Everything else is a pinned upstream source (by commit ID or SHA-256) or Valve's container.

1. **The patches in this repository** (3 files, 456 lines). Each is applied to a pristine upstream source with `patch -p1 --fuzz=0`; there is no public upstream to take them from.

   | file | applied to | lines |
   |---|---|---:|
   | [`patches/wine-mf-audio-rate-resume/rate-resume.patch`](../patches/wine-mf-audio-rate-resume/rate-resume.patch) | `dlls/mf/sar.c` of Valve's Wine (`mf.dll`) | 27 |
   | [`patches/gstreamer-iris-drain-restart/frame-iris-compat.patch`](../patches/gstreamer-iris-drain-restart/frame-iris-compat.patch), then | `gst-plugins-good` 1.22.0, V4L2 plugin | 374 |
   | [`patches/gstreamer-iris-drain-restart/lifecycle-errors.patch`](../patches/gstreamer-iris-drain-restart/lifecycle-errors.patch) | the same, after the one above | 55 |

   (`restart-after-drain.patch` in that directory is a historical experiment. It is never applied.)
2. **What the two third-party forks change.** DXVK-DFR and the FEX EAC fork are built as they are, from a pinned commit of the fork.
   `git diff <base> <fork>` of the two pinned commits (fetch both from their repositories) shows exactly how each differs from its official project:

   | fork (pinned commit) | official base (pinned commit) | size of the difference |
   |---|---|---|
   | [`ji10me/dxvk-steam-frame-dfr`](https://github.com/ji10me/dxvk-steam-frame-dfr) `6f6ca528…` | [`doitsujin/dxvk`](https://github.com/doitsujin/dxvk) `0cfe0898…` | 5 commits, 40 files, +3241/−162 |
   | [`StonkGuy/FEX`](https://github.com/StonkGuy/FEX) `6effd238…` (EAC) | [`FEX-Emu/FEX`](https://github.com/FEX-Emu/FEX) `14c92681…` (FEX-2610, the commit Valve's `proton_11.0` pins) | 136 commits, 279 files, +14588/−372 |

   Before a release is built, `scripts/release/check-pins.sh` checks that each base is the official commit it is said to be (on `master` of `doitsujin/dxvk`; the one Valve's `proton_11.0` pins for FEX), that the fork descends from its base, and that the fork changes neither `.gitmodules` nor any submodule pin (so every submodule is the official project's own).
   The DXVK difference contains the DFR (dynamic foveated rendering) logic, which comes from a third-party project.
   About 70% of the changed lines of the FEX difference are the fork's own test suite (`eac-tests/`); about a quarter is in `Source/` and `FEXCore/`, the code that ends up in the binaries.
3. **The workflow and the code that builds, packages and checks.** About 1,700 lines in total; nothing else runs in a release build.
   - `.github/workflows/release.yml`
   - `scripts/release/`: `pins.txt` (every external input, below), `build-{dxvk,wine-mf,gstreamer,fex}.sh` and `inner/*.sh` (the part that runs in the container), `pack_fex.py`, `lib.sh`, `check-pins.sh`, `record.py` (the build record), `package.sh`, `notes.sh`; and for verification and local rebuilds `verify.sh`, `build-all.sh`, `compare.py`
   - `installer/build_windows.py`, `installer/prebuilt_fex.py`: assemble the kit and `FrameSetup.exe` from the build outputs

The kit's other files (the installer scripts, `setup.cpp`, helper tools, licenses) are byte-for-byte copies of files in this repository; `verify.sh` rebuilds the kit from the repository and compares it.
They are code of the SFVR author that runs on your PC or Frame, and this page does not say that it is harmless: you can read it in the same repository (and in `repository.tar` of the release).
The Frame itself compiles a few small programs during installation, with its own clang, from the sources in the kit's `support/` directory: the gaze bridge, the OpenVR statistics reader and the Vulkan adapter and probes. They are not CI binaries; their sources are kit files like the others (listed in `MANIFEST.json`).

## What is built from what

| component | source | patches | toolchain image | reproducible |
|---|---|---|---|---|
| DXVK-DFR `d3d11.dll`, `dxgi.dll` | `ji10me/dxvk-steam-frame-dfr` `6f6ca528…` with its 6 pinned submodules | none (the fork is built as is) | `sdk/x86_64-llvm` | yes |
| Wine `mf.dll` | `ValveSoftware/wine` `89728752…`, the Wine of Proton Experimental `20261123b` | `rate-resume.patch` | `sdk/x86_64-llvm` | yes |
| GStreamer V4L2 plugin `libgstvideo4linux2.so` | `GStreamer/gstreamer` tag `1.22.0` (`f13c65d9…`) | `frame-iris-compat.patch`, `lifecycle-errors.patch` | `sdk/x86_64-llvm` | yes |
| FEX `runtime.tar.xz` (aarch64) | `StonkGuy/FEX` `6effd238…` with 8 pinned submodules | none (the fork is built as is) | `sdk/arm64-llvm`, on an aarch64 runner | yes |
| `FrameSetup.exe`, `frame-payload.zip`, distribution zip | this repository | none | `sdk/x86_64-llvm` (llvm-mingw) | yes |

The images are Valve's Steam Runtime SDK containers (`registry.gitlab.steamos.cloud/proton/steamrt4/sdk/…`, tag `4.0.20260714.251823-0`, the tag Valve's Proton pins), referenced by digest in `scripts/release/pins.txt`.
They are not exactly the images Proton builds in: Proton's `Makefile.in` selects `sdk/arm64-llvm` for arm64 (used here for FEX) but `sdk/x86_64` for x86_64, whereas the x86 components here are built in `sdk/x86_64-llvm`, another variant that Valve publishes under the same tag.
They contain LLVM 22.1.8 and llvm-mingw 20260721, meson, ninja, cmake, glslang and the other build tools; nothing is installed during a build.
A full verification needs both images: about 6.0 GB (`x86_64-llvm`) and 5.3 GB (`arm64-llvm`) on disk.

### Older than what Valve's Proton builds

Three components are built from a base that is older than what Valve's Proton builds (the Proton commit `78669afa…`, Experimental `20261123b`, the one on the Frame).
The pipeline builds exactly what the fork or the patches were written for and does not move them to a newer base:

| component | built from | Valve's Proton pins | why this base |
|---|---|---|---|
| DXVK `d3d11.dll`, `dxgi.dll` | `doitsujin/dxvk` `0cfe0898…` plus the 5 commits of the DFR fork | `9e57fa0b…`: **77 commits newer**; two of the five submodule pins differ as well (`dxbc-spirv`, `libdisplay-info`) | `0cfe0898…` is the commit the DFR fork branched from (its merge base with upstream); the fork is built as it is |
| GStreamer V4L2 plugin | official tag `1.22.0` plus the two patches | tag `1.22.5` (`bf6ce1d6…`): **429 commits newer** | the patches are written for the 1.22.0 V4L2 decoder and applied with `--fuzz=0`; this pipeline does not test them against 1.22.5 |
| FEX `runtime.tar.xz` | `FEX-Emu/FEX` `14c92681…` (FEX-2610, Valve's `proton_11.0` pin) plus the 136 commits of the EAC fork | `727948a5…`: **255 commits newer** | the EAC fork is based on FEX-2610; the fork is built as it is |

Wine (`mf.dll`) is the same commit as Valve's (`89728752…`). A newer base for the others is a change to the fork or to the patches, made by their authors; it is not something this pipeline can do.
What the older bases mean for how VR behaves is something to test on a Frame; these checks do not show it.

## Inputs that are not built here (the remaining trusted inputs)

All are pinned by SHA-256 or commit ID in `scripts/release/pins.txt` or in the installer code.

| input | from | pinned as | why it is not built |
|---|---|---|---|
| The SDK containers | Valve (`registry.gitlab.steamos.cloud`) | image digest | they are the trusted toolchain; Valve publishes their sources, they are not rebuilt here |
| Win32-OpenSSH 10.4.0.0p1-Preview (`ssh.exe`, `ssh-keygen.exe`, `libcrypto.dll`) | Microsoft, `PowerShell/Win32-OpenSSH` | SHA-256 of the official zip | Windows installer only; Microsoft publishes binaries only |
| `openvr.h` and its license (OpenVR 2.15.6) | Valve, `ValveSoftware/openvr` | SHA-256 of both files, at commit `09240643…` | header only |
| `installer/compatibility.json` | recorded on a Frame | in the repository | the SHA-256 of Valve's own FEX-Emu tool files and Proton files that the installer accepts; read how to regenerate it in [`installer/REBUILD.md`](../installer/REBUILD.md) |
| License texts of Linux (GPL-2.0, Linux-syscall-note) | `torvalds/linux` | SHA-256, at commit `e0d8e8de…` | texts that FEX's DRM headers refer to |

Where FEX differs from Valve's own: Valve builds its Linux FEX (the one in `FEX-Emu` on the Frame) in a private pipeline; Proton's public build recipe produces only FEX's Windows-side DLLs.
The FEX of a release is therefore built from the fork in Valve's compiler image (`scripts/release/inner/fex.sh`, with the cmake options of this repository's `scripts/build-fex-stage.sh`); see Limits.

## Verify a release

`REPO` below is the repository that **published** the release: `ji10me/SteamFrame_Standalone_PCVR_VRChat` for the project's own releases. A release that was built in a fork is attested in that fork.
Looking an attestation up needs `gh` to be logged in (`gh auth login`). GitHub answers a bare `HTTP 404` both for a repository that did not publish a file and for a file that was modified, so check `REPO` first when you see it.
Only releases that the workflow built carry attestations: v0.3.8-alpha and older releases have none.

**1. Provenance (needs `gh`, no build).** Every file of a release, and the `FrameSetup.exe` inside the distribution zip, is attested by the `release.yml` of `REPO`, for this tag and this commit:

```sh
REPO=ji10me/SteamFrame_Standalone_PCVR_VRChat    # the repository that published the release
TAG=<tag>
gh release download "$TAG" -R "$REPO" -D release
(cd release && sha256sum -c SHA256SUMS)
unzip -p release/SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip FrameSetup.exe >FrameSetup.exe
COMMIT=$(git ls-remote --tags "https://github.com/$REPO" "$TAG" "$TAG^{}" | tail -n1 | cut -f1)   # the commit the tag points to
for f in release/* FrameSetup.exe; do
  gh attestation verify "$f" -R "$REPO" --signer-workflow "$REPO/.github/workflows/release.yml" \
    --source-ref "refs/tags/$TAG" --source-digest "$COMMIT" >/dev/null || { echo "NOT attested: $f"; break; }
  echo "attested: $f"
done
```

The loop stops at the first file without a valid attestation, and `gh` says why (a wrong tag or commit is named in its message).
The kit (`frame-payload.zip`) contains `payload/BUILD.json`: the SHA-256 of every binary, the sources (repository and full commit ID), the patches and the build container that made it.
The binaries inside the kit are not attested one by one: check one with `sha256sum` against `payload/BUILD.json`. That file is the release's `BUILD.json` byte for byte (`unzip -p release/frame-payload.zip payload/BUILD.json | cmp - release/BUILD.json`), and the release's `BUILD.json` is attested (command above).

The workflow attests all files of a release together, so the attestation of one file also covers the others. To keep the proof, or to check without a GitHub login or a network connection, save it once with a logged-in `gh` (`gh attestation download release/BUILD.json -R "$REPO"` writes `sha256:<digest>.jsonl`; `gh attestation trusted-root >trusted_root.jsonl` saves Sigstore's trust root) and add `--bundle sha256:<digest>.jsonl --custom-trusted-root trusted_root.jsonl` to the command above.
The release does not carry these bundles as files of its own: the files of a release stay exactly the set that a rebuild produces.

**2. Rebuild and compare (needs Docker, `gh`, `git`, `python3`).** In a clean checkout of the release tag:

```sh
git checkout "$TAG"
scripts/release/verify.sh --repo "$REPO" "$TAG"
```

`verify.sh` downloads the release, repeats step 1 for every file (bound to this tag and commit), rebuilds the components with the same scripts and containers that CI used, builds the kit, `FrameSetup.exe`, the zips, the source tar and `BUILD.json` from them, and requires every file to be byte-identical to the release.
FEX is built natively on aarch64 only (GitHub's arm64 runner needs about 5 minutes). On a machine that is not aarch64, set `SFVR_FEX_EMULATED=1`: the arm64 container then runs under qemu-user, which took about 13 minutes on a 16-core PC (the whole verification about 18 minutes). A byte-identical emulated result counts as verification: the image, the sources and the recipe are the same. It needs a qemu-user binfmt handler for aarch64 with the `F` flag (your distribution's `qemu-user-static` package, or `docker run --privileged --rm tonistiigi/binfmt --install arm64`).

**Verifying later.** A rebuild resolves no branch or tag name (commits are fetched by ID, files by SHA-256, images by digest) and `verify.sh` does not run `check-pins.sh`, so a later rewrite of an upstream branch cannot change the rebuilt bytes.
It still needs GitHub to serve those commit IDs, and the registry and the download URLs to serve the pinned images and files; the same source trees are in the source tar of the release, but `verify.sh` does not fall back to them.
The `on=`, `valve=` and `fork-of=` claims of `pins.txt` are checked only by `check-pins.sh`, which can fail on the pins of an old release if an upstream branch was rewritten since.

| option or variable | meaning |
|---|---|
| `--repo OWNER/REPO` | the repository that published the release (default: `ji10me/SteamFrame_Standalone_PCVR_VRChat`) |
| `--release-dir DIR` | use a release that is already downloaded instead of `gh release download`, e.g. a draft release, a deleted one, or the artifacts of a tag run (below) |
| `--work DIR` | where everything is written (default: `./verify-<tag>`); a verification needs about 2 GB there, plus the two images |
| `SFVR_CACHE` | where the pinned downloads are cached (default `~/.cache/sfvr-release`); each file is checked against its pinned SHA-256 whenever it is used |
| `SFVR_DOCKER_ARGS` | more options for the build containers, e.g. `'--memory=8g --cpus=8'` |
| `JOBS` | build parallelism inside the containers (default: all CPUs); the result does not depend on it |

To verify the artifacts of a run, for instance of a tag run whose release is still a draft or was deleted (they expire: the component artifacts after 14 days, the `dist-a` artifact after GitHub's default of 90 days):

```sh
gh run download <run-id> -R "$REPO" -n dist-a -D dist-a
scripts/release/verify.sh --repo "$REPO" --release-dir dist-a/release "$TAG"
```

Only runs on a tag are attested; the artifacts of a branch or pull-request run have no attestation, so `verify.sh` stops at step 1 for them. Compare those by hand (step 3).

**3. By hand.** `scripts/release/build-all.sh --out DIR --work DIR` builds everything as CI does, and `python3 scripts/release/compare.py <release dir> DIR` compares the result with a downloaded release (what `verify.sh` does after step 1); `scripts/release/check-pins.sh` re-checks the claims in `pins.txt` about where a pin comes from: `valve=` (the gitlink of Valve's Proton commit), `on=` (the commit is on the named branch or tag of the official repository, e.g. Valve's `experimental-11.0-20261123b`, GStreamer's `1.22.0`) and `fork-of=` (the fork descends from its official base and changes no submodule).
Each build script prints and records what it did: `components/*.json` per component, `BUILD.json` for the kit.

## How the builds are made reproducible

- Every input is fetched by full commit ID or SHA-256 (`pins.txt`); submodules come from the commits the pinned fork or tag itself pins, and the fetched trees have no `.git`.
- The build runs in the pinned container without network, with the repository and the inputs mounted read-only and fixed paths (`/work/src/…`, `/work/build/…`), mapped away with `-ffile-prefix-map`.
- `SOURCE_DATE_EPOCH` is the commit time of the built commit: PE timestamps (lld), archive timestamps, and `__DATE__`/`__TIME__` in FEX. Debug information is stripped; versions that would come from `git describe` are fixed.
- Archives (the source trees, the source bundle) are made inside the same pinned container (`scripts/release/inner/archive.sh`), not with the `tar` and `xz` of the machine that runs the build: sorted, with fixed owner and time, and single-threaded `xz`.
- `release.yml` builds each component twice on two separate runner VMs (the second with a different `JOBS`), builds the kit from each, and fails unless every output and release file is identical.

## Limits

- **No claim about the software.** Identical bytes say where the binaries come from, not that the sources, the forks or the patches are harmless, or that VR works.
- **GitHub and the runners are trusted.** A compromised workflow would produce valid attestations for bad bytes, and its two builds, on two runner VMs of the same image, would agree. Reading `release.yml` and rebuilding yourself are what limit this.
- **Pins are SHA-1 commit IDs for git sources.** The release also contains the exact trees (`SteamFrame-PCVR-VRChat-source.tar`) and `BUILD.json` records their SHA-256.
- **Valve's own FEX cannot be rebuilt from public sources** (see above). The FEX of a release is built from the pinned fork with Valve's compiler image. The CPU it is compiled for is one line of `pins.txt` (`fex-tune-cpu`, now `cortex-a720`, passed as `-mcpu`): the compiler may use that core's ARMv9.2-A extensions (atomics, dot product, SVE2, ...). The Frame's eight cores report one common feature set that includes them; other ARM devices may lack them. Whether it behaves like Valve's FEX is something to test on a Frame; these checks do not show it.
- **Reproducible means: same inputs, same recipe, same container, same bytes.** A different compiler or image gives different bytes, which is why the images are pinned by digest. Each component builds in a few minutes on a current PC.

## For maintainers: making a release

1. Bump the version strings in the installer and merge. Update `pins.txt` if a pin moves (the `check-pins` job runs `scripts/release/check-pins.sh` first, step 3 above: if Valve rewrites a branch a pin sits on, or a fork stops descending from its base, the run fails until the pin is moved).
2. Push the tag (`git tag -a vX.Y.Z-alpha && git push origin vX.Y.Z-alpha`), or run the workflow manually and choose the tag under "Use workflow from" (also the way to go if a tag push did not start the workflow). CI builds, compares, attests and creates a **draft** release with all files and a SHA-256 table.
3. Write the changelog above the marker line of the draft, check the assets and publish. Nothing is published automatically.
4. Branch pushes, manual runs on a branch and pull requests build and upload artifacts without publishing or attesting (a pull request from a fork has no write token). A pull request from a branch of this repository is built once, by its push; the `pull_request` run builds pull requests from forks only.
