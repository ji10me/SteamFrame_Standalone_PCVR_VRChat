# Performance A/B testing

How to find out, on a real Steam Frame, whether a candidate (a FEX build, DXVK DLLs, `mf.dll`, the GStreamer plugin, or a whole kit) is faster than what is installed.
Japanese version: [PERFORMANCE_TESTING.md](PERFORMANCE_TESTING.md)

The installed release is the baseline. A candidate is put into it for the length of a run and the original comes back afterwards, byte for byte.
Runs alternate between the builds (the order rotates every round), wait for the headset to cool down, and end in tables you can paste into a pull request.

The tools are `tools/perf_ab*.py` and `tools/fex_microbench.c`. They run on the headset, over SSH as `steamos` (Python 3.9 or newer).

## Before you start

* SteamVR is running and the headset is unlocked. After a reboot or a wake from sleep it sits at the PIN lock screen: VRChat still starts there, but the numbers are wrong.
* The headset is worn, or the presence sensor is covered with a cloth, when `ingame` starts and during every window. To measure with the sensor open (DFR off), use `--uncovered`; see [Cloth or uncovered](#cloth-or-uncovered-dfr). The bench keeps the displays on, so between windows the headset may lie anywhere.
* VRChat is closed. You have started VRChat once on the headset and logged in: the bench reads your user id from VRChat's log to create private instances.

## Workflow

```sh
# From the PC: put tools/ on the headset (without __pycache__)
FRAME=steamos@<Frame host name or IP>
ssh "$FRAME" 'mkdir -p ~/sfvr-perf-bench/tools'
tar -C tools --exclude=__pycache__ -cf - . | ssh "$FRAME" 'tar -C ~/sfvr-perf-bench/tools -xf -'

# On the headset
cd ~/sfvr-perf-bench/tools
python3 perf_ab.py build-micro                    # build the x86-64 microbenchmark
python3 perf_ab.py add mine --fex runtime.tar.xz  # stage a candidate
python3 perf_ab.py micro --rounds 6
python3 perf_ab.py ingame --rounds 6
python3 perf_ab.py summarize --markdown           # the tables for the PR
```

`--work DIR` (before the command, or `SFVR_PERF_BENCH`) moves the work directory; the default is `~/sfvr-perf-bench`, holding `variants/` (staged candidates), `results/` and `microbench/`.
A dropped ssh session ends a run through its cleanup (VRChat is stopped, the installation restored). To let a run outlive ssh, start it under systemd (`systemctl --user stop sfvr-perf-ab` ends it the same way):

```sh
systemd-run --user --unit=sfvr-perf-ab --collect -p StandardOutput=append:$HOME/perf-ab.log -p StandardError=append:$HOME/perf-ab.log \
    python3 ~/sfvr-perf-bench/tools/perf_ab.py ingame --rounds 6
```

### Staging a candidate (`add NAME ...`)

| Option | What it replaces |
|---|---|
| `--fex PATH` | the eight FEX files: a `runtime.tar.xz`, an unpacked one, or a release's `runtime/` directory |
| `--dxvk PATH...` | `d3d11.dll` and `dxgi.dll` (a directory or the two files) |
| `--mf PATH` | `mf.dll` |
| `--gst PATH` | `libgstvideo4linux2.so` |
| `--kit PATH` | a `frame-payload.zip` or unpacked kit: every component it carries |

Only files that `runtime.json` already lists can be replaced, FEX and DXVK only as complete sets. Nothing else about a candidate is checked: you are measuring a build you already trust. The sha256 of every file goes into the results, so a table says what was measured.
`--replace` overwrites a staged candidate (to drop one, delete its directory under `variants/`). `apply NAME` puts a candidate into the release by hand until `restore`; `status` shows what is applied and staged.

### Microbenchmarks (`micro`)

`tools/fex_microbench.c` is a static x86-64 program without libc (no binary is committed):

* `syscall N`: N `getppid` calls; FEX's syscall translation.
* `jit N`: writes N distinct functions, then calls each once; stresses FEX's compiler, much like a world load.
* `compute N`: integer hashing over a 4 MiB array; the quality of already translated code.

The headset has no x86-64 gcc, so `build-micro` cross-compiles with clang and `ld.lld` (both are on the Frame), or uses an x86-64 gcc if there is one. The exact command is printed.

Every FEX build runs pinned with `taskset` to CPU 6 (an A720) and CPU 7 (the X4), in a rotating order per round, with its own FEX configuration and scratch directory, after cooling down to 70 °C (`--cpus` changes the cores).
SteamVR keeps vrcompositor and vrserver on CPUs 0-4, and with VRChat stopped other processes used 10-16 % of CPUs 3-5; CPU 6 and 7 are the quiet ones. Even CPU 6 is not always quiet (other processes used 11-14 % of it at times, against 2 % of CPU 7), so use more rounds, or `--cpus 7`, when many CPU 6 runs are rejected.
A run whose check value is not the known answer is invalid (`wrong-result`), and so is one where other processes used the pinned core for more than 10 % of the run (`busy-core`).

### In VR (`ingame`)

Each round runs every build in a rotating order: stop VRChat, swap, launch into a private instance of the world, time until `Finished entering world`, wait 20 s, sample 60 s (`openvr-stats` every 0.5 s). In `vrcmark` the window is taken inside the benchmark room C1 instead (see [VRCMark C1](#vrcmark-c1)). `--world`, `--region`, `--rounds`, `--variant NAME` (repeatable) choose what runs.

| Metric | Meaning |
|---|---|
| `load_s` | launch until the world is entered |
| `frames_per_s`, `presents_per_s`, `reprojected_per_s`, `dropped_per_s` | frames, presents, reprojected and dropped frames |
| `client_interval_ms`, `scene_gpu_ms`, `compositor_gpu_ms` | `openvr-stats` timing |
| `cpu_ms_per_frame` | CPU time of everything Steam started for VRChat, per frame: the CPU signal for FEX comparisons |
| `cpu_temp_c`, `gpu_mhz` | temperature and GPU clock, for context |
| `gaze_valid_share` | share of samples in which the DFR gaze bridge had a valid gaze (DFR on), for context. Recorded, never a reason to reject a run |

## Worlds and private instances

| `--world` | What |
|---|---|
| `box` (default) | "1's Optimized Box". A light world (72 fps, scene GPU about 11 ms, `client_interval` about 4 ms, about 1.5 cores busy), so CPU effects show in `cpu_ms_per_frame` and `load_s` rather than in fps. Recommended for CPU and FEX comparisons |
| `idle-home` | Idle Home. GPU-bound (scene GPU about 27 ms): frame rate hides CPU differences, so it is the reference for GPU-side changes. Its ProTV player starts a YouTube video by itself about 12 s after the world loads, so the window covers video decoding too: use it for `--mf` and `--gst` candidates. VRChat's log shows whether the video played (`[Video Playback] ... resolved`, then `Now Playing`); a run whose URL did not resolve had no video |
| `vrcmark` | VRCMark v3, room C1 only: it simulates PhysBones on several cores (about 11 fps, about 3.7 cores busy), the heaviest CPU work of the presets and the same with the sensor covered or open. A person presses C1 in every run |
| `wrld_...` | any other world id |

Every run creates a fresh invite-only instance of your own, `wrld_...:sfvr<token>~private(<your id>)~region(jp)` (`--region us|use|eu|jp`, default `jp`), so nobody else is in it and nobody's avatar loads during a window. There is nothing to configure.

* VRChat is launched with `steam -ifrunning -applaunch 438100 "vrchat://launch?ref=sfvr-perf-ab&id=<location>"`, which keeps VR mode.
* Your user id is read from an earlier VRChat log (the "post login checks" line). It is never printed or stored; results carry the world id, instance name and region only.
* After every join, the log's `Joining` line must show the requested world, instance and `~private(<you>)`; otherwise the bench aborts (`wrong-instance`, `instance-not-private`). Another player's `OnPlayerJoined` line before the window ends aborts it too (`other-player`).
* VRChat logs `Failed creating world instance ...: Bad response data` for these launches and then joins the instance anyway; that is harmless. A client-made `~nonce(...)` is worse: VRChat rejects it and loads the Error World, so none is used.

### VRCMark C1

VRCMark scores a room with its frame count, 60 × its average fps: a 10.97 fps C1 scored 662 where the bench counted 658 frames for the same 60 s. So the bench measures C1 with its own counters and does not read VRCMark's result photo. Only C1 is used: C2 is GPU bound on the Frame, and G1 and G2 duplicate `idle-home` at 9-18 fps.

1. Start `ingame --world vrcmark` (or with `--uncovered`) and wear the headset.
2. When the bench says `press C1`, press the room's start button C1 in VRCMark (not Run All).
3. Take the headset off and cover the sensor (or, with `--uncovered`, leave it open).

The room is taken as started once the frame rate stays under 25 fps for 5 s, so a short hitch at spawn is not mistaken for it. The window starts 25 s after the room did, which leaves time to take the headset off, and lasts 33 s, inside the room's 60 s. A run in which nobody presses C1 within 600 s is invalid (`no-room`), and so is one where the frame rate is back above 25 fps at the end of the window (`room-ended`). Repeat steps 2-3 for every run.

## Invalid measurements

| Trap | What the tool does |
|---|---|
| Desktop mode (`Could not initialize OpenVR`; vrserver, vrcompositor or gamescope-wl gone or restarted) | the bench aborts. Later launches stay in desktop mode and a reboot may be needed |
| Lock screen (PIN after a reboot or a wake from sleep) | VRChat starts and `scene_app_is_vrchat` is true, but the numbers are wrong (`client_interval_ms` about 48 ms instead of 10-15 ms). Before the start, before every run and after every window the bench asks Steam `IsLockScreenActive()` through its loopback debugging port (checked on the headset: true at the PIN screen, false after unlocking) and aborts if it is true. It is the only lock screen test, so a flag that cannot be read aborts too. Frame times are not used for this: heavy worlds such as VRCMark C1 take about 80 ms per frame anyway |
| Presence sensor (IR) | the headset counts as worn only with `hmd_activity` 1, a valid pose and tracking OK (a covered sensor counts as worn). A window that is not mostly worn is invalid (`not-worn`); outside the windows presence does not matter, and the bench never waits for it. Without the raised screen timeout an uncovered headset enters standby after about 4.7 s. With `--uncovered` it is the reverse: `hmd_activity` must be 0, and a window that is not mostly uncovered is invalid (`covered`) |
| Heat | cool-down to 70 °C before every run; the order rotates |
| Others | load timeout (240 s), crash, dashboard open, VRChat not in the scene, counters going backwards, under 5 fps, C1 not started or over before the window ended: that run only. Three invalid runs in a row abort |

Dark displays render nothing, so `ingame` sets `power.turnOffScreensTimeout` to 86400 for its whole length (through SteamVR's `vrcmd`) and puts it back afterwards (writing the default back removes the key from `steamvr.vrsettings`, which was byte-identical afterwards on the Frame). The raised timeout keeps lit displays on but does not wake a headset in standby, so after raising it the bench waits up to 120 s for one presence hit (worn or covered) and aborts with `not-worn` without one. With the displays on, uncovering the sensor for about 38 s in the box world changed nothing in rendering (only `hmd_activity` became 0), but such a window is still `not-worn` unless the bench runs with `--uncovered`.

### Cloth or uncovered (DFR)

SFVR renders with eye-tracked foveation (DFR): with a valid gaze DXVK renders only around the gaze at full rate, without one it renders everything at full rate. Valve's eye tracking reports a valid gaze whenever the presence sensor is covered, even under a cloth, so the cloth keeps DFR on as in real play. Measured on the Frame (one run each):

| Room | Covered (cloth) | Uncovered |
|---|---|---|
| VRCMark G1 (GPU bound) | 17.7 fps, scene GPU 55.8 ms, gaze valid 97 % | 14.9 fps, scene GPU 67.1 ms, gaze valid 3 % |
| VRCMark C1 (CPU bound) | 10.97 fps, 3.67 cores | 10.97 fps, 3.68 cores |

* Covered: DFR is on, but the gaze is wherever the tracker resolves an eye under the cloth. It stays near one point, yet it can wander, so a GPU-bound scene may vary from run to run.
* `--uncovered`: everything renders at full rate, a guaranteed stable baseline, but GPU-bound scenes are slower than in real play. Put the headset down with the sensor open before the window starts.

For CPU and FEX comparisons the mode made no difference in C1, nor in `box`, which renders at 72 fps either way. `gaze_valid_share` shows which one a run had, and `meta.json` records the mode (`sensor`).

## Safety

* Before swapping, VRChat must not be running and the installed files must match `runtime.json`; otherwise nothing is changed (exit code 2).
* The originals and `runtime.json` are saved under `<release>/work/perf-ab/`. `restore` brings back every file and `runtime.json` byte for byte, with their modification times. Every swap rewrites the hashes in `runtime.json` so that `launch.py`'s integrity check still passes.
* `micro` and `ingame` restore in a `finally`. After a hard kill run `python3 perf_ab.py restore` (it also puts back the power setting); `status` shows the state.
* Only this release's FEXServer is stopped when swapping, by exact PID. The installer's lock is honoured and only one bench runs at a time.

### How VRChat is stopped

`TerminateApp("438100", false)` through Steam's debugging port, which is what Steam's own Stop button does. No gentler way exists: both `TerminateApp` forms and SIGTERM end VRChat within about 0.6 s with no graceful quit, and the VR session was unaffected. Once the headset's gamescope crashed (SIGABRT, `wlr_seat_keyboard_notify_enter: Assertion 'surface' failed`) about 5 s after a stop; the headset had been idle with the sensor covered for a long time, and the cause is unknown.
So the bench watches the vrserver, vrcompositor and gamescope-wl PIDs for 15 s after every stop and aborts if they change.

## Reading the result

`summarize` (or `--markdown`) shows, per metric, the medians with their range, the change against the baseline (change of the medians, median of the per-round changes, rounds where the candidate was better, exact two-sided sign test p), and the baseline's own spread (`base spread %`, the noise to compare the change with). Invalid runs are listed with their reasons and never enter a median. Notes appear for under 6 rounds, unequal valid counts and an aborted bench.
A change inside `base spread %` is not a difference. Six rounds is the fewest that can reach p ≤ 0.05 (the candidate better in all six gives p = 0.031); with fewer, read the numbers as indications only.

## Known limits

* Swapping was verified live with FEX files; DXVK, `mf.dll` and GStreamer swaps are covered by the unit tests only.
* One headset only: heat and CPU clocks cannot be removed entirely, so compare several rounds.
* In VRCMark a person has to press C1 in every run.
