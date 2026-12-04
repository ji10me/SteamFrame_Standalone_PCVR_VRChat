"""In-VR half of the A/B kit: time VRChat's world load and sample the compositor.

Each run stops the game, applies a variant, cools down, launches VRChat into a private instance of
the world and samples `openvr-stats` for a window, in rotating variant order. A run that fails a
check is recorded as invalid; what spoils every later run aborts the bench. The VRChat user id that
the private location needs stays in memory: everything printed or stored goes through `redact`.
In a world with a benchmark room (VRCMark), a person presses the room's button every run and the
window is taken inside the room.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Callable, Dict, Iterator, List, Optional, Tuple

import steam_cdp
from perf_ab_common import (STEAM_APP_ID, Aborted, PerfAbError, ProcessInfo, Refused, bilingual, hottest_zone,
                            pids_by_comm, rotation, settled_temperature, utc_now, vrchat_pids, wait_until_cool,
                            write_json_atomic, zone_temperatures)
from perf_ab_summary import ResultWriter
from record_vr_performance import visible_frames_ready

VRCHAT_PROCESS = 'VRChat.exe'
LAUNCH_URL = 'vrchat://launch?ref=sfvr-perf-ab&id='
REGIONS = ('us', 'use', 'eu', 'jp')
DEFAULT_REGION = 'jp'
POWER_SETTING = 'power.turnOffScreensTimeout'
KEEP_DISPLAYS_ON_S = 86400.0
CONTROLLER_CPUS = {0, 1}  # the Frame's small cores: VRChat runs on 3-7, so the bench's own work stays off its cores
TRACKING_OK = 200  # OpenVR's ETrackingResult_Running_OK
IN_USE, IDLE = 1, 0  # OpenVR's EDeviceActivityLevel: worn or sensor covered; unworn with the sensor open

# Seconds unless the name says otherwise.
WINDOW_S = 60.0
WARMUP_S = 20.0
SAMPLE_INTERVAL_S = 0.5
LOAD_TIMEOUT_S = 240.0         # launch until "Finished entering world"
READY_TIMEOUT_S = 90.0         # world entered until frames are visible
STOP_TIMEOUT_S = 60.0
SETTLE_S = 15.0                # after a stop: watch the VR session before the next launch
DISPLAY_WAKE_TIMEOUT_S = 120.0  # start: one presence hit lights the displays, which then stay on
COOL_LIMIT_C = 70.0
COOL_TIMEOUT_S = 240.0
MIN_GOOD_FRACTION = 0.95       # share of window samples that must show presence, no dashboard, VRChat in the scene
MIN_FRAMES_PER_S = 5.0
# A benchmark room: spawn renders at about 60 fps, VRCMark's C1 at about 11.
ROOM_FPS = 25.0                # below this the room is running
ROOM_CONFIRM_S = 5.0           # ... for this long, so a hitch at spawn is not taken for the room
ROOM_START_TIMEOUT_S = 600.0   # world visible until the person has pressed the room's button
ROOM_SKIP_S = 25.0             # room start until the window: time to take the headset off and cover the sensor
ROOM_WINDOW_S = 33.0           # ends before the 60 s room does
MAX_CONSECUTIVE_INVALID = 3

USER_ID = r'usr_[0-9a-fA-F-]{36}'
WORLD_ID = re.compile(r'wrld_[0-9a-fA-F-]{36}')
LOGIN_LINE = re.compile(r'post login checks for .*\((' + USER_ID + r')\)')  # VRChat's own spelling is "Preforming"
JOINING = re.compile(r'\[Behaviour\] Joining (\S+:\S+)')  # "Joining or Creating Room: title" does not match
PLAYER_JOINED = re.compile(r'OnPlayerJoined .* \((' + USER_ID + r')\)')  # once for ourselves, once per other player


@dataclass(frozen=True)
class World:
    """A world to launch into a fresh invite-only instance of its own.

    `room`: the button a person presses in the world every run; the window is then taken inside that room.
    """

    key: str
    world_id: str
    room: str = ''


# box is light and CPU bound (the default, for CPU and FEX changes); idle-home is GPU bound and plays a
# YouTube video by itself (for GPU and video decoding changes); vrcmark's room C1 simulates PhysBones on
# several cores at about 11 fps (heavy CPU work).
WORLD_PRESETS = {
    'box': World('box', 'wrld_1a8b8684-3b19-4770-a4a7-288762f57b29'),
    'idle-home': World('idle-home', 'wrld_c16e4dee-d149-4116-adbc-16bc30b664b0'),
    'vrcmark': World('vrcmark', 'wrld_d53ea798-9b34-41a9-8906-e20a9175ee51', room='C1'),
}
DEFAULT_WORLD = 'box'


def resolve_world(spec: str) -> World:
    """A preset name or a bare wrld_ id."""
    spec = spec.strip()
    if spec in WORLD_PRESETS:
        return WORLD_PRESETS[spec]
    if WORLD_ID.fullmatch(spec):
        return World(spec, spec)
    raise Refused(bilingual(f'ワールドの指定が正しくありません: {redact(spec)}',
                            f'not a preset ({", ".join(WORLD_PRESETS)}) or a wrld_ id: {redact(spec)}'))


def redact(text: str) -> str:
    """Hide VRChat user ids in anything that is printed or stored."""
    return re.sub(USER_ID, 'usr_...', text)


def parse_location(text: str) -> Tuple[str, str, Dict[str, str]]:
    """(world id, instance name, tags) of wrld_<uuid>:<name>~tag(argument)~tag..."""
    world_id, _, rest = text.partition(':')
    name, *tags = rest.split('~')
    return world_id, name, {tag.partition('(')[0]: tag.partition('(')[2].rstrip(')') for tag in tags}


def private_location(world_id: str, user_id: str, region: str, name: str) -> str:
    """An invite-only instance of the user's own.

    No `~nonce(...)`: VRChat rejects a client-made nonce and joins the Error World. Without it the log
    shows "Attempted to change instance ID for an existing instance" and "Failed creating world
    instance ... Bad response data", and VRChat then joins normally: those lines are not a failure.
    """
    return f'{world_id}:{name}~private({user_id})~region({region})'


def own_user_id(log_dir) -> str:
    """The account's user id from the newest earlier VRChat log that has the login line."""
    for path in sorted(Path(log_dir).glob('output_log_*.txt'), reverse=True):
        match = LOGIN_LINE.search(path.read_text(encoding='utf-8', errors='replace'))
        if match:
            return match.group(1)
    raise Refused(bilingual('VRChatのログにユーザーIDがありません。一度ヘッドセットでVRChatを起動してログインしてください',
                            'no VRChat log has the login line: start VRChat once on the headset, log in, and retry'))


def pin_controller() -> None:
    """Keep this process, and so openvr-stats, on the small cores (a PC or a test has no such cores: no-op)."""
    if CONTROLLER_CPUS <= os.sched_getaffinity(0):
        os.sched_setaffinity(0, CONTROLLER_CPUS)


def read_openvr_stats(tool) -> dict:
    """Run the release's openvr-stats once. A failure is data, not an exception."""
    try:
        return json.loads(subprocess.run([str(tool)], capture_output=True, text=True, timeout=10, check=True).stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        return {'error': f'{type(error).__name__}: {error}'}


def read_lock_screen() -> Optional[bool]:
    """Steam's lock screen flag via its loopback debugging endpoint (never the PIN); None if unreadable."""
    try:
        answer = steam_cdp.evaluate('window.securitystore && window.securitystore.IsLockScreenActive()')
    except (OSError, RuntimeError, ValueError, EOFError):
        return None
    return answer if isinstance(answer, bool) else None


def presence_problem(stats: dict, uncovered: bool = False) -> Optional[str]:
    """Why the headset is not as the bench needs it right now, or None.

    Normally it must be in use: worn, or its presence sensor covered (a covered sensor counts as worn and
    keeps DFR on). With `uncovered` it must lie unworn with the sensor open, so DFR stays off.
    """
    activity = stats.get('hmd_activity')
    pose = stats.get('hmd_pose_valid')
    tracking = stats.get('hmd_tracking_result', TRACKING_OK)
    wanted = IDLE if uncovered else IN_USE
    if 'error' in stats or (activity == wanted and pose is True and tracking == TRACKING_OK):
        return None
    state = f'hmd_activity {activity}, pose valid {pose}, tracking result {tracking}'
    if uncovered:
        return bilingual(f'ヘッドセットが装着されているか、センサーが覆われているか、トラッキングが失われています({state})。'
                         '--uncovered ではセンサーを覆わずに外して置いてください',
                         f'the headset is worn, its sensor covered, or tracking lost ({state}); '
                         'with --uncovered it must lie unworn with the sensor open')
    return bilingual(f'ヘッドセットが使用中でないか、トラッキングが失われています({state})。装着するか、センサーを布で覆ってください',
                     f'the headset is not in use or lost tracking ({state}); wear it or cover the presence sensor')


def session_fingerprint(pids: Callable[[str], List[int]] = pids_by_comm) -> Dict[str, List[int]]:
    """PIDs of vrserver, vrcompositor and the main gamescope. A change means SteamVR restarted."""
    return {name: pids(name) for name in ('vrserver', 'vrcompositor', 'gamescope-wl')}


def session_problem(baseline: Dict[str, List[int]], current: Dict[str, List[int]]) -> Optional[str]:
    gone = ', '.join(name for name, pids in current.items() if not pids)
    changed = ', '.join(name for name in baseline if baseline[name] != current[name])
    if gone or changed:
        return bilingual(f'VRセッションが終了または再起動されました({gone or changed})。ヘッドセットの再起動が必要です',
                         f'the VR session is gone or was restarted ({gone or changed}); reboot the headset')
    return None


def game_cpu_seconds() -> Dict[int, float]:
    """CPU time used so far by each process Steam started for VRChat (game, wine services, FEX, launcher), by PID."""
    clock_ticks = os.sysconf('SC_CLK_TCK')
    return {pid: (ProcessInfo(pid, Path('/proc', str(pid))).cpu_ticks() or 0) / clock_ticks for pid in vrchat_pids()}


def cpu_used_since(before: Dict[int, float], after: Dict[int, float]) -> float:
    """CPU seconds used between two game_cpu_seconds() readings. Counted per process: one that exited in
    between loses only its share since `before`, not its whole lifetime, and a new one counts from zero."""
    return sum(seconds - before.get(pid, 0.0) for pid, seconds in after.items())


def read_gpu_mhz() -> Optional[int]:
    for path in sorted(Path('/sys/class/devfreq').glob('*gpu*/cur_freq')):
        return int(path.read_text()) // 1_000_000
    return None


def read_gaze_valid(path: Optional[Path]) -> Optional[bool]:
    """Whether the DFR gaze bridge last published a valid gaze; None without the file. Recorded, never enforced.

    With a valid gaze DXVK renders foveated; without one it renders everything at full rate. Valve's
    eye tracking reports a valid gaze whenever the presence sensor is covered, even with no eyes there.
    The file is the bridge's 64-byte packet: word 1 version, 2 size, 4 valid.
    """
    if path is None:
        return None
    try:
        words = struct.unpack('<16I', Path(path).read_bytes()[:64])
    except (OSError, struct.error):
        return None
    if words[1] != 1 or words[2] != 64:
        return None
    return words[4] == 1


def read_sensors(gaze_file: Optional[Path] = None) -> Dict[str, Optional[float]]:
    """Read with every sample: the hottest CPU/GPU zone, the GPU clock and the gaze flag; None where one is missing."""
    return {'temp_c': hottest_zone(zone_temperatures()), 'gpu_mhz': read_gpu_mhz(),
            'gaze_valid': read_gaze_valid(gaze_file)}


class LogWatcher:
    """Reads the one output_log_*.txt that VRChat creates after this watcher was made."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.earlier = set(self.directory.glob('output_log_*.txt'))
        self.path: Optional[Path] = None
        self.desktop_mode = False
        self.finished_loading = False
        self.joins: List[str] = []       # every location VRChat logged "Joining"
        self.player_ids: List[str] = []  # one per OnPlayerJoined line; never stored anywhere

    def poll(self) -> None:
        if self.path is None:
            new = sorted(set(self.directory.glob('output_log_*.txt')) - self.earlier)
            if not new:
                return
            self.path = new[-1]
        text = self.path.read_text(encoding='utf-8', errors='replace')
        text = text[:text.rfind('\n') + 1]  # a line that is still being written waits for the next poll
        self.desktop_mode = 'Could not initialize OpenVR' in text
        self.finished_loading = '[Behaviour] Finished entering world' in text
        self.joins = JOINING.findall(text)
        self.player_ids = PLAYER_JOINED.findall(text)


def frames_per_second(samples: List[dict]) -> Optional[float]:
    """VRChat's frame rate between the first and the last sample that has timing; None with fewer than two."""
    timed = [sample for sample in samples if sample['stats'].get('timing')]
    if len(timed) < 2 or timed[-1]['t'] <= timed[0]['t']:
        return None
    frames = timed[-1]['stats']['timing']['frame_index'] - timed[0]['stats']['timing']['frame_index']
    return frames / (timed[-1]['t'] - timed[0]['t'])


def recent(samples: List[dict], seconds: float) -> List[dict]:
    """The samples of the last `seconds`."""
    if not samples:
        return []
    start = samples[-1]['t'] - seconds
    return [sample for sample in samples if sample['t'] >= start]


def window_metrics(samples: List[dict]) -> Dict[str, float]:
    """Rates and medians over the window samples; a metric whose data is missing is left out."""
    metrics: Dict[str, float] = {}
    good = [sample for sample in samples if sample['stats'].get('timing')]
    if len(good) >= 2:
        first, last = good[0]['stats'], good[-1]['stats']
        seconds = good[-1]['t'] - good[0]['t']
        for name in ('presents', 'reprojected', 'dropped'):
            metrics[f'{name}_per_s'] = (last[name] - first[name]) / seconds
        metrics['frames_per_s'] = frames_per_second(good)
        for key in ('client_interval_ms', 'scene_gpu_ms', 'compositor_gpu_ms'):
            metrics[key] = median([sample['stats']['timing'][key] for sample in good])
    for key, name in (('temp_c', 'cpu_temp_c'), ('gpu_mhz', 'gpu_mhz')):
        values = [sample[key] for sample in samples if sample.get(key) is not None]
        if values:
            metrics[name] = median(values)
    gaze = [sample['gaze_valid'] for sample in samples if sample.get('gaze_valid') is not None]
    if gaze:
        metrics['gaze_valid_share'] = sum(gaze) / len(gaze)
    return metrics


def judge_window(samples: List[dict], metrics: Dict[str, float], vrchat_pid: int,
                 uncovered: bool = False, room: bool = False) -> Dict[str, str]:
    """Reasons why the window cannot be used, as {code: text}. An empty dict means the run is valid.

    `uncovered`: the sensor had to stay open (--uncovered). `room`: the window was taken in a benchmark
    room, which must still be running at its end. The lock screen is not judged here: the bench asks Steam.
    """
    problems: Dict[str, str] = {}
    stats = [sample['stats'] for sample in samples if 'error' not in sample['stats']]

    def mostly(check: Callable[[dict], bool]) -> bool:
        return sum(1 for item in stats if check(item)) >= MIN_GOOD_FRACTION * len(stats)

    if not mostly(lambda item: presence_problem(item, uncovered) is None):
        if uncovered:
            problems['covered'] = 'the headset was worn or its sensor covered during the window'
        else:
            problems['not-worn'] = 'the headset was not in use during the window'
    if not mostly(lambda item: item.get('dashboard_visible') is False):
        problems['dashboard'] = 'the SteamVR dashboard was open during the window'
    if not mostly(lambda item: item.get('scene_app_is_vrchat') is True and item.get('scene_pid') == vrchat_pid):
        problems['wrong-process'] = f'the compositor was not showing VRChat (pid {vrchat_pid})'
    counters = [(item['presents'], item['reprojected'], item['dropped']) for item in stats if 'presents' in item]
    if any(now < before for earlier, later in zip(counters, counters[1:]) for before, now in zip(earlier, later)):
        problems['counter-reset'] = 'the compositor counters went backwards (VRChat or vrcompositor restarted)'
    if metrics.get('frames_per_s', 0.0) < MIN_FRAMES_PER_S:
        problems['stalled'] = f'{metrics.get("frames_per_s", 0.0):.1f} frames/s: VRChat is not rendering'
    if room:
        ending = frames_per_second(recent(samples, 2.0))
        if ending is not None and ending >= ROOM_FPS:
            problems['room-ended'] = f'{ending:.0f} frames/s at the end of the window: the room was already over'
    return problems


def launch_vrchat(location: str) -> None:
    """Ask the running Steam to start VRChat at a location. The URL is one argument, never a shell string."""
    command = ['steam', '-ifrunning', '-applaunch', STEAM_APP_ID, LAUNCH_URL + location]
    try:
        completed = subprocess.run(command, env=dict(os.environ, DISPLAY=os.environ.get('DISPLAY', ':0')),
                                   capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise PerfAbError('steam did not answer within 30 s') from None  # the exception would carry the user id
    if completed.returncode != 0:
        raise PerfAbError(f'steam exited with {completed.returncode}: {redact(completed.stderr.strip())}')


def stop_vrchat() -> None:
    """Ask Steam to terminate VRChat, as its own Stop button does."""
    steam_cdp.evaluate(f'SteamClient.Apps.TerminateApp("{STEAM_APP_ID}",false)')


class VrCmd:
    """SteamVR's command line tool, for float settings. It talks to the running vrserver."""

    def __init__(self):
        pids = pids_by_comm('vrserver')
        if not pids:
            raise Refused(bilingual('vrserverが起動していません', 'vrserver is not running, so vrcmd has nothing to talk to'))
        self.path = Path(os.readlink(f'/proc/{pids[0]}/exe')).with_name('vrcmd')  # next to the running vrserver

    def run(self, *arguments: str) -> str:
        completed = subprocess.run([str(self.path), *arguments], capture_output=True, text=True, timeout=15)
        if completed.returncode != 0:
            raise PerfAbError(f'vrcmd {arguments[0]} failed: {completed.stderr.strip() or completed.stdout.strip()}')
        return completed.stdout

    def get(self, name: str) -> Optional[float]:
        """The number in vrcmd's "section.key=value" line, or None when there is no such line."""
        found = re.search(rf'^{re.escape(name)}=(\S+)', self.run('--settings-float', name), re.MULTILINE)
        return float(found.group(1)) if found else None

    def set(self, name: str, value: float) -> None:
        self.run('--set-settings-float', name, repr(float(value)))


class PowerKeeper:
    """Raises the screen-off timeout for a bench so an unworn headset cannot go to standby.

    The original goes into the state file BEFORE anything is changed, so `release` (or
    `release_leftover_power`, after a crash) can undo it.
    """

    def __init__(self, vrcmd, state_path, log: Callable[[str], None] = print):
        self.vrcmd = vrcmd
        self.state_path = Path(state_path)
        self.log = log

    def engage(self) -> None:
        original = self.vrcmd.get(POWER_SETTING)
        if self.state_path.exists() or original is None:
            raise Refused(bilingual('前回の計測が電源設定を戻していません。perf_ab.py restore を実行してください',
                                    f'{POWER_SETTING} is unknown or was left changed: run perf_ab.py restore'))
        state = {'setting': POWER_SETTING, 'original': original, 'during': KEEP_DISPLAYS_ON_S}
        write_json_atomic(self.state_path, state)
        self.vrcmd.set(POWER_SETTING, KEEP_DISPLAYS_ON_S)
        self.log(f'{POWER_SETTING} = {KEEP_DISPLAYS_ON_S:g} (was {original:g}); restored when the run ends')

    def release(self) -> bool:
        """Put the saved original back. True if there was something to restore."""
        if not self.state_path.exists():
            return False
        original = json.loads(self.state_path.read_text())['original']
        self.vrcmd.set(POWER_SETTING, original)
        self.state_path.unlink()
        self.log(f'{POWER_SETTING} restored to {original:g}')
        return True


def release_leftover_power(state_path, log: Callable[[str], None] = print) -> bool:
    """Undo a power setting that an interrupted run left behind (`perf_ab.py restore`). Needs vrserver."""
    return Path(state_path).exists() and PowerKeeper(VrCmd(), state_path, log).release()


class InvalidRun(PerfAbError):
    """This run's numbers cannot be used ("code: text"); the next run may be fine."""


@dataclass
class Bench:
    """Runs the rounds. `swapper` needs apply(name) and restore(); `power` is held for the whole bench.

    On the headset: Bench(installation.log_dir, lambda: read_openvr_stats(installation.stats_tool), swapper, ...).
    `run()` leaves the game stopped and the installation restored whatever happens, unless VRChat
    cannot be stopped: then it says so and the person stops it and runs `perf_ab.py restore`.
    `uncovered`: the headset lies unworn with its sensor open instead of worn or covered (DFR off).
    The last nine fields are what a test replaces: VRChat's launch and stop, Steam's lock screen flag,
    the sensors, the game's CPU time, the process table, the processes of VRChat's Steam launch and the clock.
    """

    log_dir: Path
    stats: Callable[[], dict]
    swapper: object
    writer: ResultWriter
    world: World
    variants: List[str]
    rounds: int
    power: PowerKeeper
    region: str = DEFAULT_REGION
    uncovered: bool = False
    log: Callable[[str], None] = print
    launch: Callable[[str], None] = launch_vrchat
    terminate: Callable[[], None] = stop_vrchat
    lock_screen: Callable[[], Optional[bool]] = read_lock_screen
    sensors: Callable[[], Dict[str, Optional[float]]] = read_sensors
    cpu_seconds: Callable[[], Dict[int, float]] = game_cpu_seconds
    pids: Callable[[str], List[int]] = pids_by_comm
    launch_pids: Callable[[], List[int]] = vrchat_pids
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    session: Dict[str, List[int]] = field(default_factory=dict, init=False)
    own_id: str = field(default='', init=False)
    record: dict = field(default_factory=dict, init=False)  # the run in progress
    samples: List[dict] = field(default_factory=list, init=False)
    watcher: Optional[LogWatcher] = field(default=None, init=False)
    launched: float = field(default=0.0, init=False)

    def say(self, text: str) -> None:
        self.log(redact(text))

    def game_pids(self) -> List[int]:
        return self.pids(VRCHAT_PROCESS)

    def ticks(self, duration: float, interval: float) -> Iterator[None]:
        """Yield every `interval` seconds for `duration`; a slow loop body shortens the next sleep, not the window."""
        end = self.clock() + duration
        due = self.clock()
        while self.clock() < end:
            yield
            due += interval
            self.sleep(max(0.0, due - self.clock()))

    def check_session(self) -> None:
        problem = session_problem(self.session, session_fingerprint(self.pids))
        if problem:
            raise Aborted(problem, 'vr-session')

    def check_lock_screen(self) -> None:
        """Steam's own flag is the only lock screen test, so a flag that cannot be read stops the bench too."""
        locked = self.lock_screen()
        if locked is None:
            raise Aborted(bilingual('ロック画面かどうかをSteamから読めません(デバッグポート)',
                                    "Steam's lock screen flag cannot be read (debugging port)"), 'lock-screen')
        if locked:
            raise Aborted(bilingual('ロック画面が表示されています。PINで解除してください',
                                    'the lock screen is showing; unlock the headset with the PIN'), 'lock-screen')

    def stop_game(self) -> None:
        """Stop VRChat if it runs, and wait until nothing of its Steam launch is left: the swapper refuses
        until then. After VRChat quits by itself, Steam may still start a process for it for a few seconds."""
        if not self.launch_pids():
            return
        if self.game_pids():
            self.terminate()
        for _ in self.ticks(STOP_TIMEOUT_S, 0.5):
            if not self.launch_pids():
                return
        raise Aborted(bilingual(f'VRChatが{STOP_TIMEOUT_S:g}秒以内に終了しません。手動で終了し、perf_ab.py restore を実行してください',
                                f'VRChat did not exit within {STOP_TIMEOUT_S:g} s; stop it, run perf_ab.py restore'),
                      'stop-failed')

    def preflight(self) -> None:
        """Refuse to start unless a run could be valid. Presence is judged in the window only."""
        if self.launch_pids():
            raise Refused(bilingual('VRChatが起動中です。終了してから実行してください', 'VRChat is running; stop it first'))
        self.session = session_fingerprint(self.pids)
        problem = session_problem({}, self.session) or self.stats().get('error')
        if problem:
            raise Refused(problem)
        self.check_lock_screen()
        self.own_id = own_user_id(self.log_dir)

    def run_one(self, round_number: int, slot: int, variant: str) -> bool:
        """One launch-to-window run; returns whether it is valid. The record is written even if the run is cut short."""
        location = private_location(self.world.world_id, self.own_id, self.region, 'sfvr' + secrets.token_hex(3))
        world_id, name, _ = parse_location(location)
        record = self.record = {
            'type': 'run', 'kind': 'ingame', 'round': round_number, 'slot': slot, 'variant': variant, 'series': '',
            'valid': False, 'problems': [], 'started': utc_now(), 'world_id': world_id, 'instance': name, 'metrics': {}}
        self.samples = []
        self.watcher = LogWatcher(self.log_dir)
        try:
            self.stop_game()
            for _ in self.ticks(SETTLE_S, 1.0):
                self.check_session()
            self.check_lock_screen()
            self.swapper.apply(variant)
            wait_until_cool(COOL_LIMIT_C, COOL_TIMEOUT_S, sleep=self.sleep, clock=self.clock,
                            read=lambda: settled_temperature(sleep=self.sleep))
            self.launch_and_load(location)
            self.sample_window()
        except InvalidRun as invalid:
            record['problems'].append(str(invalid))
        except BaseException as error:  # an abort or something unexpected: the bench stops
            record['problems'].append(f'{getattr(error, "code", type(error).__name__)}: {error}')
            raise
        finally:
            record['valid'] = not record['problems']
            record['problems'] = [redact(problem) for problem in record['problems']]
            record['metrics'] = {key: round(value, 4) for key, value in record['metrics'].items()}
            self.writer.add_run(record, self.samples)
        self.say(f'  {variant}: ' + ('valid' if record['valid'] else 'INVALID ' + '; '.join(record['problems'])))
        return record['valid']

    def launch_and_load(self, location: str) -> None:
        """Launch and wait for "Finished entering world"."""
        self.launched = self.clock()
        self.say(f'launching {self.world.key}, instance {self.record["instance"]}')
        self.launch(location)
        started = False
        while not self.watcher.finished_loading:
            self.sleep(SAMPLE_INTERVAL_S)
            running = bool(self.game_pids())
            if started and not running:
                raise InvalidRun('crashed: VRChat exited before the world finished loading')
            started = started or running
            self.poll_log()
            if self.watcher.desktop_mode:
                raise Aborted(bilingual('VRChatがデスクトップモードで起動しました。VRセッションを確認してください',
                                        'VRChat started in desktop mode: check the VR session'), 'desktop-mode')
            if self.clock() - self.launched > LOAD_TIMEOUT_S:
                raise InvalidRun(f'load-timeout: no "Finished entering world" within {LOAD_TIMEOUT_S:g} s')
        if not self.watcher.joins:
            raise Aborted('the log has no "Joining" line, so the instance cannot be checked', 'wrong-instance')
        self.record['metrics']['load_s'] = self.clock() - self.launched

    def poll_log(self) -> None:
        """Read the new log lines and hold the instance to the rules."""
        self.watcher.poll()
        for joined in self.watcher.joins:
            world_id, name, tags = parse_location(joined)
            if (world_id, name) != (self.record['world_id'], self.record['instance']):
                raise Aborted(f'VRChat joined {redact(joined)}, not the instance we asked for', 'wrong-instance')
            if tags.get('private') != self.own_id or 'canRequestInvite' in tags:
                raise Aborted(f'VRChat joined {redact(joined)}, which is not our own invite-only instance',
                              'instance-not-private')
        if any(user != self.own_id for user in self.watcher.player_ids):
            raise Aborted('another player is in the instance', 'other-player')

    def take(self, phase: str, pid: Optional[int] = None) -> dict:
        """One stats sample; a game that has exited since `pid` was seen invalidates the run."""
        stats = self.stats()
        self.samples.append({'t': round(self.clock() - self.launched, 3), 'phase': phase, 'stats': stats,
                             **self.sensors()})
        self.poll_log()
        if pid is not None and pid not in self.game_pids():
            raise InvalidRun(f'crashed: VRChat (pid {pid}) exited during the run')
        return stats

    def sample_window(self) -> None:
        """Wait until frames are visible, then take the window: after a warm-up at spawn, or inside the world's room."""
        pid = self.wait_until_visible()
        if self.world.room:
            room_started = self.wait_for_room(pid)
            for _ in self.ticks(room_started + ROOM_SKIP_S - self.clock(), SAMPLE_INTERVAL_S):
                self.take('settle', pid)
            self.measure(pid, ROOM_WINDOW_S)
        else:
            for _ in self.ticks(WARMUP_S, SAMPLE_INTERVAL_S):
                self.take('warmup', pid)
            self.measure(pid, WINDOW_S)

    def wait_until_visible(self) -> int:
        """The pid of VRChat once it submits visible frames."""
        for _ in self.ticks(READY_TIMEOUT_S, SAMPLE_INTERVAL_S):
            stats = self.take('ready')
            pid = stats.get('scene_pid')
            if pid in self.game_pids() and visible_frames_ready(stats, pid):
                return pid
        raise InvalidRun(f'never-visible: no frames within {READY_TIMEOUT_S:g} s of the world loading')

    def wait_for_room(self, pid: int) -> float:
        """Wait until the person has started the world's benchmark room; returns when it started (on `clock`).

        The room is running once the frame rate has stayed under ROOM_FPS for ROOM_CONFIRM_S.
        """
        afterwards = 'leave the sensor open' if self.uncovered else 'cover the sensor'
        self.say(f'press {self.world.room} in the world now, then take the headset off and {afterwards}')
        slow_since = None
        for _ in self.ticks(ROOM_START_TIMEOUT_S, SAMPLE_INTERVAL_S):
            self.take('waiting', pid)
            last_seconds = recent(self.samples, 2.0)
            rate = frames_per_second(last_seconds)
            if rate is None or last_seconds[-1]['t'] - last_seconds[0]['t'] < 1.5:
                continue
            if rate >= ROOM_FPS:
                slow_since = None
            elif slow_since is None:
                slow_since = last_seconds[0]['t']
            elif last_seconds[-1]['t'] - slow_since >= ROOM_CONFIRM_S:
                self.say(f'{self.world.room} is running; the window starts {ROOM_SKIP_S:g} s after its start')
                return self.launched + slow_since
        raise InvalidRun(f'no-room: nobody started {self.world.room} within {ROOM_START_TIMEOUT_S:g} s')

    def measure(self, pid: int, seconds: float) -> None:
        """Sample the window, then compute its metrics and judge it."""
        cpu_before = self.cpu_seconds()
        for _ in self.ticks(seconds, SAMPLE_INTERVAL_S):
            self.take('window', pid)
        self.check_session()
        self.check_lock_screen()
        window = [sample for sample in self.samples if sample['phase'] == 'window']
        metrics = self.record['metrics']
        metrics.update(window_metrics(window))
        if metrics.get('frames_per_s'):
            frames = metrics['frames_per_s'] * seconds
            metrics['cpu_ms_per_frame'] = cpu_used_since(cpu_before, self.cpu_seconds()) * 1000 / frames
        problems = judge_window(window, metrics, pid, uncovered=self.uncovered, room=bool(self.world.room))
        self.record['problems'] += [f'{code}: {text}' for code, text in problems.items()]

    def run(self) -> None:
        """Preflight, all rounds, and always: stop the game and put the installation back."""
        self.preflight()
        self.writer.write_meta(started=utc_now(), world=self.world.key, region=self.region, rounds=self.rounds,
                               sensor='uncovered' if self.uncovered else 'covered')
        invalid_in_a_row = 0
        try:
            self.power.engage()
            self.light_displays()
            if self.uncovered:
                self.say('take the headset off and leave the presence sensor open (DFR stays off)')
            for round_number in range(1, self.rounds + 1):
                for slot, variant in enumerate(rotation(self.variants, round_number - 1)):
                    self.say(f'round {round_number}/{self.rounds}, run {slot + 1}/{len(self.variants)}: {variant}')
                    invalid_in_a_row = 0 if self.run_one(round_number, slot, variant) else invalid_in_a_row + 1
                    if invalid_in_a_row >= MAX_CONSECUTIVE_INVALID:
                        raise Aborted(f'{invalid_in_a_row} invalid runs in a row; runs.jsonl has the reasons',
                                      'too-many-invalid')
        finally:
            self.finish(sys.exc_info()[1])

    def light_displays(self) -> None:
        """Wait for one presence hit after the timeout was raised. The raised timeout keeps lit displays on
        but does not wake a headset in standby, and a game behind dark displays renders nothing."""
        asked = False
        for _ in self.ticks(DISPLAY_WAKE_TIMEOUT_S, 1.0):
            self.check_session()
            if presence_problem(self.stats()) is None:
                return
            if not asked:
                self.say('put the headset on or cover the sensor once, to light the displays')
                asked = True
        raise Aborted(bilingual(f'{DISPLAY_WAKE_TIMEOUT_S:g}秒以内に装着もセンサーの覆いもなく、ディスプレイが点きません',
                                f'nobody wore the headset or covered the sensor within {DISPLAY_WAKE_TIMEOUT_S:g} s, '
                                'so the displays are off'), 'not-worn')

    def finish(self, failure: Optional[BaseException]) -> None:
        """Stop the game, give the installation and the power setting back, and say in meta.json how it went."""
        restored = power_restored = None
        try:
            try:
                self.stop_game()
                restored = self.swapper.restore()  # only after a successful stop: it refuses while the game runs
            finally:
                power_restored = self.power.release()
        finally:
            aborted = f'{getattr(failure, "code", type(failure).__name__)}: {failure}' if failure else None
            self.writer.write_meta(finished=utc_now(), restored=restored, power_restored=power_restored,
                                   aborted=aborted and redact(aborted))
