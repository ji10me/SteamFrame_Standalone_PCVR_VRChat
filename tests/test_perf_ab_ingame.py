"""Tests for the in-VR bench: a scripted headset (fake clock, process table, openvr-stats and VRChat log) drives
the real `Bench`, `ResultWriter` and `PowerKeeper`. Nothing sleeps for real."""
import json
import struct
import sys
import tempfile
import unittest
from heapq import heappop, heappush
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

import perf_ab_ingame as ingame  # noqa: E402
from perf_ab_common import Aborted, PerfAbError, Refused  # noqa: E402
from perf_ab_summary import ResultWriter  # noqa: E402

WORLD = 'wrld_12345678-1234-1234-1234-123456789abc'
ME = 'usr_11111111-2222-3333-4444-555555555555'
STRANGER = 'usr_aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
GAME_PID = 4242
VISIBLE_AFTER = 12.0  # seconds after the launch until VRChat submits frames
RUN_END = VISIBLE_AFTER + ingame.WARMUP_S + ingame.WINDOW_S  # seconds after the launch
LOGIN = f'[Authentication - 1] Preforming post login checks for Some Name ({ME})\n'


def healthy_stats(seconds: float) -> dict:
    return {'pid': GAME_PID, 'hmd_activity': 1, 'hmd_pose_valid': True, 'hmd_tracking_result': 200,
            'dashboard_visible': False,
            'scene_loading': False, 'scene_app_is_vrchat': True, 'scene_pid': GAME_PID, 'grid_alpha': 0.0,
            'timing_available': True, 'presents': 5000 + round(72 * seconds), 'reprojected': round(10 * seconds),
            'dropped': round(seconds),
            'timing': {'frame_index': 1 + round(62 * seconds), 'client_interval_ms': 13.5, 'scene_gpu_ms': 9.0,
                       'compositor_gpu_ms': 2.5}}


def room_frames(press_at: float, during: float = 11.0, length: float = 63.7):
    """frame_index at `seconds` after the frames became visible, for a benchmark room started at `press_at`."""
    def frames(seconds: float) -> int:
        before = min(seconds, press_at)
        inside = min(max(seconds - press_at, 0.0), length)
        after = max(seconds - press_at - length, 0.0)
        return 1 + round(62 * (before + after) + during * inside)
    return frames


def gaze_packet(valid: int, version: int = 1, size: int = 64) -> bytes:
    return struct.pack('<16I', 0x5A474652, version, size, 7, valid, *([0] * 11))


class Headset:
    """A fake clock, process table, openvr-stats and VRChat log. `sleep` plays the events that came due."""

    def __init__(self, root: Path):
        self.logs = root / 'logs'
        self.logs.mkdir()
        (self.logs / 'output_log_0.txt').write_text(LOGIN)  # an earlier session
        self.now = 1000.0
        self.pids = {'vrserver': [10], 'vrcompositor': [11], 'gamescope-wl': [12], 'VRChat.exe': []}
        self.helpers = []  # other processes of VRChat's Steam launch
        self.helper_cpu = {}  # CPU seconds of processes beside the game, by PID
        self.queue, self.order = [], count()
        self.launches, self.terminations = [], 0
        self.launched_at = None
        self.terminate_works = True
        self.session_dies_after_stop = False      # gamescope crashed after a stop once
        self.loads = True                         # False: "Finished entering world" never comes
        self.join_as = lambda location: location  # what VRChat claims to have joined
        self.on_launch = lambda: None             # schedule more events after a launch
        self.lock_screen_when = lambda: False
        self.edit_stats = lambda stats: None

    def since_launch(self) -> float:
        return -1.0 if self.launched_at is None else self.now - self.launched_at

    def at(self, delay: float, action) -> None:
        heappush(self.queue, (self.now + delay, next(self.order), action))

    def sleep(self, seconds: float) -> None:
        target = self.now + seconds
        while self.queue and self.queue[0][0] <= target:
            due, _, action = heappop(self.queue)
            self.now = max(self.now, due)
            action()
        self.now = target

    def log_line(self, text: str) -> None:
        with open(self.logs / f'output_log_{len(self.launches)}.txt', 'a', encoding='utf-8') as stream:
            stream.write(f'2026.12.03 10:00:00 Log        -  {text}\n')

    def after_launch(self, delay: float, action) -> None:
        """Make something happen `delay` seconds after every launch."""
        self.on_launch = lambda: self.at(delay, action)

    def launch(self, location: str) -> None:
        self.launches.append(location)
        self.launched_at = self.now
        self.at(2, lambda: self.pids.update({'VRChat.exe': [GAME_PID]}))
        self.at(5, lambda: self.log_line(f'[Behaviour] Joining {self.join_as(location)}'))
        self.at(5, lambda: self.log_line(f'[Behaviour] OnPlayerJoined Some Name ({ME})'))
        if self.loads:
            self.at(8, lambda: self.log_line('[Behaviour] Finished entering world.'))
        self.on_launch()

    def terminate(self) -> None:
        self.terminations += 1
        if self.terminate_works:
            self.at(1, lambda: self.pids.update({'VRChat.exe': []}))
        if self.session_dies_after_stop:
            self.at(5, lambda: self.pids.update({'gamescope-wl': []}))

    def stats(self) -> dict:
        visible = self.pids['VRChat.exe'] and self.since_launch() >= VISIBLE_AFTER
        stats = healthy_stats(self.since_launch() - VISIBLE_AFTER) if visible else {
            'hmd_activity': 1, 'hmd_pose_valid': True, 'scene_loading': True, 'grid_alpha': 1.0, 'presents': 0}
        self.edit_stats(stats)
        return stats

    def launch_pids(self) -> list:
        return self.pids['VRChat.exe'] + self.helpers

    def seams(self) -> dict:
        return dict(log_dir=self.logs, stats=self.stats, launch=self.launch, terminate=self.terminate,
                    lock_screen=lambda: self.lock_screen_when(), sensors=lambda: {'temp_c': 61.0, 'gpu_mhz': 800},
                    cpu_seconds=lambda: {GAME_PID: 0.5 * max(self.since_launch(), 0), **self.helper_cpu},  # half a core
                    pids=lambda name: list(self.pids[name]), launch_pids=self.launch_pids,
                    clock=lambda: self.now, sleep=self.sleep)


class FakeVrCmd:
    """vrcmd's float settings in a dict; records whether the state file existed at every write."""

    def __init__(self, state_path: Path):
        self.values = {ingame.POWER_SETTING: 5.0, 'power.other': 1.0}
        self.state_path = state_path
        self.writes = []
        self.get = self.values.get

    def set(self, name, value):
        self.writes.append((name, self.state_path.exists()))
        self.values[name] = value


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)


class PureFunctionTests(TempDirTestCase):
    def judge(self, edit=lambda index, stats: None) -> list:
        samples = [{'t': i * 0.5, 'phase': 'window', 'stats': healthy_stats(i * 0.5)} for i in range(20)]
        for index, sample in enumerate(samples):
            edit(index, sample['stats'])
        return sorted(ingame.judge_window(samples, ingame.window_metrics(samples), GAME_PID))

    def test_a_clean_window_is_valid_and_each_kind_of_damage_has_its_own_reason(self):
        self.assertEqual(self.judge(), [])
        damage = [
            ('not-worn', lambda i, s: s.update(hmd_activity=3)),
            ('not-worn', lambda i, s: s.update(hmd_tracking_result=100)),
            ('dashboard', lambda i, s: s.update(dashboard_visible=True)),
            ('wrong-process', lambda i, s: s.update(scene_pid=99)),
            ('counter-reset', lambda i, s: s.update(presents=5000) if i == 10 else None),
            ('stalled', lambda i, s: s['timing'].update(frame_index=1)),
        ]
        for code, edit in damage:
            with self.subTest(code):
                self.assertIn(code, self.judge(edit))
        self.assertEqual(self.judge(lambda i, s: s.update(dashboard_visible=True) if i == 3 else None), [])

    def test_uncovered_mode_wants_the_sensor_open_and_calls_a_covered_window_covered(self):
        uncovered = lambda i, s: s.update(hmd_activity=0)
        self.assertEqual(self.window_problems(uncovered, uncovered=True), set())
        self.assertEqual(self.window_problems(lambda i, s: None, uncovered=True), {'covered'})
        self.assertEqual(self.window_problems(uncovered), {'not-worn'})
        lost = lambda i, s: s.update(hmd_activity=0, hmd_pose_valid=False)
        self.assertEqual(self.window_problems(lost, uncovered=True), {'covered'})

    def test_a_heavy_world_is_not_rejected_for_its_frame_time_but_a_room_must_end_inside_the_room(self):
        slow = lambda i, s: s['timing'].update(client_interval_ms=90.0, frame_index=1 + round(11 * i * 0.5))
        self.assertEqual(self.window_problems(slow), set())
        self.assertEqual(self.window_problems(slow, room=True), set())
        over = lambda i, s: s['timing'].update(frame_index=1 + round(11 * i * 0.5) + (100 if i >= 18 else 0))
        self.assertEqual(self.window_problems(over, room=True), {'room-ended'})

    def window_problems(self, edit, **mode) -> set:
        samples = [{'t': i * 0.5, 'phase': 'window', 'stats': healthy_stats(i * 0.5)} for i in range(20)]
        for index, sample in enumerate(samples):
            edit(index, sample['stats'])
        return set(ingame.judge_window(samples, ingame.window_metrics(samples), GAME_PID, **mode))

    def test_the_gaze_flag_comes_from_a_v1_packet_and_its_share_is_reported(self):
        path = self.root / 'frame-gaze-v1.bin'
        self.assertIsNone(ingame.read_gaze_valid(path))
        for packet, expected in ((gaze_packet(1), True), (gaze_packet(0), False), (gaze_packet(1)[:40], None),
                                 (gaze_packet(1, version=2), None), (gaze_packet(1, size=32), None)):
            path.write_bytes(packet)
            self.assertEqual(ingame.read_gaze_valid(path), expected)
        samples = [{'t': i * 0.5, 'stats': healthy_stats(i * 0.5), 'gaze_valid': valid}
                   for i, valid in enumerate([True, True, True, False, None])]
        self.assertEqual(ingame.window_metrics(samples)['gaze_valid_share'], 0.75)
        self.assertNotIn('gaze_valid_share', ingame.window_metrics(samples[4:]))

    def test_private_location_is_invite_only_with_our_id_and_without_nonce_or_invite_requests(self):
        location = ingame.private_location(WORLD, ME, 'jp', 'sfvr123abc')
        self.assertEqual(ingame.parse_location(location),
                         (WORLD, 'sfvr123abc', {'private': ME, 'region': 'jp'}))
        self.assertNotIn('nonce', location)
        self.assertNotIn('canRequestInvite', location)

    def test_own_user_id_comes_from_a_log_that_has_the_login_line_and_is_refused_without_one(self):
        with self.assertRaises(Refused):
            ingame.own_user_id(self.root)
        (self.root / 'output_log_1.txt').write_text(LOGIN)
        (self.root / 'output_log_2.txt').write_text('no login here\n')
        self.assertEqual(ingame.own_user_id(self.root), ME)

    def test_worlds_are_a_preset_or_a_bare_id_and_a_location_is_refused_without_echoing_the_user_id(self):
        self.assertEqual(ingame.resolve_world('box').world_id, ingame.WORLD_PRESETS['box'].world_id)
        self.assertEqual(ingame.resolve_world(WORLD).world_id, WORLD)
        with self.assertRaises(Refused) as caught:
            ingame.resolve_world(f'{WORLD}:1~friends({ME})~region(jp)')
        self.assertNotIn(ME, str(caught.exception))
        self.assertEqual(ingame.redact(f'a {ME} b {STRANGER}'), 'a usr_... b usr_...')

    def test_log_watcher_reads_complete_lines_of_the_new_log_only_and_ignores_room_titles(self):
        (self.root / 'output_log_0.txt').write_text(f'[Behaviour] Joining {WORLD}:old\n')
        watcher = ingame.LogWatcher(self.root)
        (self.root / 'output_log_1.txt').write_text(
            '[Behaviour] Joining or Creating Room: Some World\n'
            f'[Behaviour] Joining {WORLD}:new~private({ME})\n[Behaviour] OnPlayerJoined Some Name ({ME})\n'
            f'[Behaviour] Finished entering world.\n[Behaviour] Joining {WORLD}:part')
        watcher.poll()
        self.assertEqual((watcher.joins, watcher.player_ids), ([f'{WORLD}:new~private({ME})'], [ME]))
        self.assertTrue(watcher.finished_loading)


class BenchTestCase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        mock.patch('os.fsync').start()  # the durability of the result files is not what these tests are about
        self.addCleanup(mock.patch.stopall)
        self.journal, self.messages = [], []
        self.headset = Headset(self.root)
        self.swapper = SimpleNamespace(apply=lambda name: self.swap('apply:' + name),
                                       restore=lambda: self.swap('restore') or {'restored': True})
        self.result_dir = self.root / 'result'
        self.state_path = self.root / 'power-state.json'
        self.vrcmd = FakeVrCmd(self.state_path)

    def swap(self, entry: str) -> None:
        """Like the real swapper: refuses while anything of VRChat's Steam launch runs."""
        if self.headset.launch_pids():
            raise Refused('VRChat is running; stop it before swapping files')
        self.journal.append(entry)

    def bench(self, variants=('a', 'b'), rounds=1, world=None, **overrides) -> ingame.Bench:
        keeper = ingame.PowerKeeper(self.vrcmd, self.state_path, log=self.messages.append)
        return ingame.Bench(swapper=self.swapper, writer=ResultWriter(self.result_dir, 'ingame'),
                            world=world or ingame.resolve_world(WORLD), variants=list(variants), rounds=rounds,
                            power=keeper, log=self.messages.append, **dict(self.headset.seams(), **overrides))

    def abort(self, code: str, **options) -> Aborted:
        with self.assertRaises(Aborted) as caught:
            self.bench(**options).run()
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def runs(self) -> list:
        path = self.result_dir / 'runs.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def meta(self) -> dict:
        return json.loads((self.result_dir / 'meta.json').read_text())

    def assert_cleaned_up(self, code: str, restored: bool = True) -> None:
        """After an abort: power setting back, the cause in meta.json, and unless `restored` is False the game
        stopped and the installation restored (a game that cannot be stopped, or must not be, blocks the restore)."""
        self.assertEqual(self.meta()['aborted'].split(':')[0], code)
        self.assertEqual(self.vrcmd.values[ingame.POWER_SETTING], 5.0)
        self.assertFalse(self.state_path.exists())
        if restored:
            self.assertEqual(self.headset.pids['VRChat.exe'], [])
        self.assertEqual('restore' in self.journal, restored)


class RunTests(BenchTestCase):
    def test_every_run_launches_a_private_instance_of_its_own_and_nothing_stores_the_user_id(self):
        self.bench(rounds=2).run()
        self.assertEqual(len(set(self.headset.launches)), 4)
        for location in self.headset.launches:
            world_id, name, tags = ingame.parse_location(location)
            self.assertEqual((world_id, tags['private'], tags['region']), (WORLD, ME, 'jp'))
            self.assertTrue(name.startswith('sfvr'))
        records = self.runs()
        self.assertEqual([(r['round'], r['slot'], r['variant']) for r in records],
                         [(1, 0, 'a'), (1, 1, 'b'), (2, 0, 'b'), (2, 1, 'a')])
        self.assertTrue(all(r['valid'] for r in records))
        metrics = records[0]['metrics']
        self.assertAlmostEqual(metrics['frames_per_s'], 62, delta=1)
        self.assertAlmostEqual(metrics['cpu_ms_per_frame'], 500 / 62, delta=0.3)  # half a core at 62 frames/s
        self.assertEqual((metrics['cpu_temp_c'], metrics['gpu_mhz']), (61.0, 800))
        self.assertEqual((self.journal[0], self.journal[-1]), ('apply:a', 'restore'))
        stored = ''.join(path.read_text() for path in self.result_dir.rglob('*') if path.is_file())
        self.assertNotIn(ME.split('_')[1], stored + '\n'.join(self.messages))

    def test_a_helper_that_exits_during_the_window_does_not_take_its_lifetime_of_cpu_with_it(self):
        window_start = VISIBLE_AFTER + ingame.WARMUP_S
        self.headset.helper_cpu = {GAME_PID + 1: 100.0}  # yt-dlp or a wine service, busy since the load
        self.headset.after_launch(window_start + 10, lambda: self.headset.helper_cpu.clear())
        self.bench(variants=('a',)).run()
        self.assertAlmostEqual(self.runs()[0]['metrics']['cpu_ms_per_frame'], 500 / 62, delta=0.3)

    def test_a_join_that_is_not_our_private_instance_stops_the_bench_with_the_run_marked_invalid(self):
        cases = [('instance-not-private', lambda loc: loc.replace(f'~private({ME})', f'~friends({ME})')),
                 ('instance-not-private', lambda loc: loc + '~canRequestInvite'),
                 ('wrong-instance', lambda loc: f'{WORLD}:someoneelses~private({STRANGER})~region(jp)')]
        for code, join_as in cases:
            with self.subTest(code):
                self.setUp()
                self.headset.join_as = join_as
                error = self.abort(code)
                self.assertNotIn(STRANGER, str(error))
                self.assertFalse(self.runs()[-1]['valid'])
                self.assertTrue(self.runs()[-1]['problems'][0].startswith(code))
                self.assertNotIn(STRANGER, json.dumps(self.runs()) + json.dumps(self.meta()))
                self.assertEqual(len(self.headset.launches), 1)
                self.assert_cleaned_up(code)

    def test_another_player_joining_during_the_window_invalidates_the_run_and_stops_the_bench(self):
        self.headset.after_launch(17, lambda: self.headset.log_line(f'[Behaviour] OnPlayerJoined Some One ({STRANGER})'))
        self.abort('other-player')
        self.assertTrue(self.runs()[0]['problems'][0].startswith('other-player'))
        self.assert_cleaned_up('other-player')

    def test_a_bad_window_invalidates_only_that_run_but_the_third_in_a_row_aborts(self):
        self.headset.edit_stats = lambda s: s.update(dashboard_visible=True) if len(self.headset.launches) <= 2 else None
        self.bench(rounds=2).run()
        self.assertEqual([r['valid'] for r in self.runs()], [False, False, True, True])
        self.assertIn('dashboard', self.runs()[0]['problems'][0])
        self.setUp()
        self.headset.edit_stats = lambda s: s.update(dashboard_visible=True)
        self.abort('too-many-invalid', rounds=2)
        self.assertEqual(len(self.headset.launches), 3)
        self.assert_cleaned_up('too-many-invalid')

    def test_a_load_that_never_finishes_or_a_game_that_exits_is_one_invalid_run(self):
        self.headset.loads = False
        self.bench(variants=('a',)).run()
        self.assertTrue(self.runs()[0]['problems'][0].startswith('load-timeout'))
        self.setUp()
        self.headset.after_launch(18, lambda: self.headset.pids.update({'VRChat.exe': []}))
        self.bench(variants=('a',)).run()
        self.assertTrue(self.runs()[0]['problems'][0].startswith('crashed'))
        self.assertEqual(self.journal[-1], 'restore')

    def test_after_vrchat_quits_by_itself_the_bench_waits_for_its_steam_launch_to_end_before_restoring(self):
        def quit_with_a_helper_left():
            if len(self.headset.launches) == 2:  # the last run, so the restore follows at once
                self.headset.pids['VRChat.exe'] = []
                self.headset.helpers = [GAME_PID + 1]  # seen on the Frame: Steam starts one after the quit
                self.headset.at(3, lambda: self.headset.helpers.clear())

        self.headset.after_launch(18, quit_with_a_helper_left)
        self.bench().run()
        self.assertEqual([r['valid'] for r in self.runs()], [True, False])
        self.assertTrue(self.runs()[1]['problems'][0].startswith('crashed'))
        self.assertEqual(self.journal, ['apply:a', 'apply:b', 'restore'])


class RoomTests(BenchTestCase):
    WORLD_WITH_ROOM = ingame.World('vrcmark', WORLD, room='C1')

    def play(self, frames) -> dict:
        """One run in which VRChat's frame_index follows `frames` (seconds since visible); returns its record."""
        def edit(stats):
            if 'timing' in stats:
                stats['timing']['frame_index'] = frames(self.headset.since_launch() - VISIBLE_AFTER)
        self.headset.edit_stats = edit
        self.bench(variants=('a',), world=self.WORLD_WITH_ROOM).run()
        return self.runs()[0]

    def window_times(self, record) -> list:
        lines = (self.result_dir / record['samples']).read_text().splitlines()
        return [sample['t'] for sample in map(json.loads, lines) if sample['phase'] == 'window']

    def test_the_window_is_taken_inside_the_room_and_a_short_dip_before_it_is_not_the_room(self):
        press_at = 30.0
        room = room_frames(press_at)
        record = self.play(lambda s: room(s) - round(42 * min(max(s - 5.0, 0.0), 3.0)))  # 20 fps from 5 to 8 s
        self.assertTrue(record['valid'], record['problems'])
        self.assertAlmostEqual(record['metrics']['frames_per_s'], 11, delta=0.3)
        self.assertAlmostEqual(record['metrics']['cpu_ms_per_frame'], 500 / 11, delta=1.5)  # half a core
        times = self.window_times(record)
        room_start = VISIBLE_AFTER + press_at
        self.assertGreaterEqual(times[0], room_start + ingame.ROOM_SKIP_S - 1)
        self.assertLessEqual(times[-1], room_start + 63.7)
        self.assertAlmostEqual(times[-1] - times[0], ingame.ROOM_WINDOW_S, delta=1)

    def test_a_room_nobody_starts_or_one_that_ends_early_is_an_invalid_run(self):
        record = self.play(room_frames(press_at=1e9))
        self.assertTrue(record['problems'][0].startswith('no-room'))
        self.assertEqual(self.journal[-1], 'restore')
        self.setUp()
        record = self.play(room_frames(press_at=30.0, length=40.0))
        self.assertEqual([problem.split(':')[0] for problem in record['problems']], ['room-ended'])


class UncoveredTests(BenchTestCase):
    def test_worn_at_the_start_then_uncovered_runs_are_valid_with_the_displays_kept_on(self):
        off_at = self.headset.now + 5
        power_when_uncovered = []

        def edit(stats):
            if self.headset.now >= off_at:
                stats.update(hmd_activity=0)
                power_when_uncovered.append(self.vrcmd.values[ingame.POWER_SETTING])

        self.headset.edit_stats = edit
        self.bench(uncovered=True, sensors=lambda: {'temp_c': 61.0, 'gpu_mhz': 800, 'gaze_valid': False}).run()
        self.assertEqual([r['valid'] for r in self.runs()], [True, True])
        self.assertEqual(self.runs()[0]['metrics']['gaze_valid_share'], 0.0)
        self.assertEqual(self.meta()['sensor'], 'uncovered')
        self.assertEqual(set(power_when_uncovered), {ingame.KEEP_DISPLAYS_ON_S})
        self.assertEqual(self.vrcmd.values[ingame.POWER_SETTING], 5.0)


class AbortTests(BenchTestCase):
    def test_a_lock_screen_or_an_unreadable_flag_before_the_start_touches_nothing_and_later_cleans_up(self):
        for flag in (True, None):
            with self.subTest(flag):
                self.setUp()
                self.headset.lock_screen_when = lambda: flag
                self.abort('lock-screen')
                self.assertEqual((self.journal, self.headset.launches), ([], []))
                self.setUp()
                self.headset.lock_screen_when = lambda: flag if self.headset.since_launch() >= 18 else False
                self.abort('lock-screen')
                self.assert_cleaned_up('lock-screen')

    def test_one_presence_hit_after_the_timeout_is_raised_lights_the_displays_for_the_whole_bench(self):
        put_on, taken_off = self.headset.now + 30, self.headset.now + 31
        window = (VISIBLE_AFTER + ingame.WARMUP_S, RUN_END)
        timeout_at_the_hit = []

        def edit(stats):
            if self.headset.now < put_on:
                stats.update(hmd_activity=3, hmd_pose_valid=False)  # standby
            elif self.headset.now < taken_off:
                timeout_at_the_hit.append(self.vrcmd.values[ingame.POWER_SETTING])
            elif not window[0] <= self.headset.since_launch() <= window[1]:
                stats.update(hmd_activity=0)  # unworn, but the displays stay on

        self.headset.edit_stats = edit
        self.bench().run()
        self.assertEqual([r['valid'] for r in self.runs()], [True, True])
        self.assertEqual(set(timeout_at_the_hit), {ingame.KEEP_DISPLAYS_ON_S})

    def test_displays_that_nobody_lights_abort_before_any_launch(self):
        self.headset.edit_stats = lambda s: s.update(hmd_activity=3, hmd_pose_valid=False)
        self.abort('not-worn')
        self.assertEqual(self.headset.launches, [])
        self.assert_cleaned_up('not-worn')

    def test_desktop_mode(self):
        self.headset.after_launch(5, lambda: self.headset.log_line('Could not initialize OpenVR'))
        self.abort('desktop-mode')
        self.assert_cleaned_up('desktop-mode')

    def test_vr_session_that_died_or_restarted(self):
        for what in ({'vrserver': []}, {'vrcompositor': [99]}):
            with self.subTest(what):
                self.setUp()
                self.headset.after_launch(6, lambda: self.headset.pids.update(what))
                self.abort('vr-session')
                self.assert_cleaned_up('vr-session')

    def test_a_vr_session_that_dies_after_a_stop_aborts_before_the_next_launch(self):
        self.headset.session_dies_after_stop = True
        self.abort('vr-session', rounds=2)
        self.assertEqual(len(self.headset.launches), 1)
        self.assert_cleaned_up('vr-session')

    def test_vrchat_that_cannot_be_stopped_leaves_a_message_and_no_restore(self):
        self.headset.terminate_works = False
        error = self.abort('stop-failed')
        self.assertIn('perf_ab.py restore', str(error))
        self.assert_cleaned_up('stop-failed', restored=False)

    def test_an_unexpected_exception_still_cleans_up_and_propagates(self):
        def explode(name):
            raise RuntimeError(f'boom for {ME}')

        self.swapper.apply = explode
        with self.assertRaises(RuntimeError):
            self.bench().run()
        self.assertTrue(self.runs()[0]['problems'][0].startswith('RuntimeError'))
        self.assertNotIn(ME, json.dumps(self.runs()) + json.dumps(self.meta()))
        self.assert_cleaned_up('RuntimeError')


class PowerKeeperTests(BenchTestCase):
    def keeper(self) -> ingame.PowerKeeper:
        return ingame.PowerKeeper(self.vrcmd, self.state_path, log=lambda message: None)

    def test_the_original_is_saved_before_the_change_and_only_the_timeout_is_touched(self):
        keeper = self.keeper()
        keeper.engage()
        self.assertEqual(self.vrcmd.writes, [(ingame.POWER_SETTING, True)])
        self.assertEqual(json.loads(self.state_path.read_text())['original'], 5.0)
        self.assertEqual(self.vrcmd.values[ingame.POWER_SETTING], ingame.KEEP_DISPLAYS_ON_S)
        self.assertTrue(keeper.release())
        self.assertEqual(self.vrcmd.values, {ingame.POWER_SETTING: 5.0, 'power.other': 1.0})
        self.assertFalse(self.state_path.exists())
        self.assertFalse(keeper.release())

    def test_a_state_left_by_a_crash_blocks_a_new_run_and_is_released_by_another_keeper(self):
        self.keeper().engage()
        with self.assertRaises(Refused):
            self.keeper().engage()
        self.assertTrue(self.keeper().release())
        self.assertEqual(self.vrcmd.values[ingame.POWER_SETTING], 5.0)

    def test_a_restore_that_fails_keeps_the_state_file_for_a_later_attempt(self):
        self.keeper().engage()
        self.vrcmd.set = lambda name, value: (_ for _ in ()).throw(PerfAbError('vrcmd failed'))
        with self.assertRaises(PerfAbError):
            self.keeper().release()
        self.assertTrue(self.state_path.exists())


if __name__ == '__main__':
    unittest.main()
