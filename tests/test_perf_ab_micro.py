"""Tests for tools/perf_ab_micro.py: a pretend machine stands in for the Frame; one test runs the real benchmark."""
import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import perf_ab_micro as micro
from perf_ab_common import BASELINE
from perf_ab_summary import ResultWriter, load_results
from perf_ab_fixtures import fake_process

RUN_SECONDS = 2.0
COOL_DOWN_SECONDS = 10.0


class PretendMachine:
    """Time only moves when something sleeps or runs; every run heats the SoC for a while."""

    def __init__(self, wrong_checks=None, other_busy_seconds=None):
        self.now = 0.0
        self.hot_until = 0.0
        self.other_total = 0.0
        self.wrong_checks = wrong_checks or {}
        self.other_busy_seconds = other_busy_seconds or {}
        self.events = []  # 'temperature' per reading; (build, cpu, workload, start, hot_until) per run

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def zones(self):
        self.events.append('temperature')
        return {'cpu0': 90.0 if self.now < self.hot_until else 50.0}

    def other_busy(self, cpu):
        return self.other_total

    def run(self, command, **options):
        _taskset, _flag, cpu, fex, _bench, workload, size = command
        build = Path(fex).parent.name
        self.events.append((build, int(cpu), workload, self.now, self.hot_until))
        self.now += RUN_SECONDS
        self.hot_until = self.now + COOL_DOWN_SECONDS
        self.other_total += self.other_busy_seconds.get(build, 0.0)
        check = self.wrong_checks.get(build, micro.KNOWN_CHECKS[workload])
        return subprocess.CompletedProcess(command, 0, f'{workload} {size} 1.500000000 {check}\n', '')


class MicroBenchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def measure(self, machine, names=(BASELINE, 'a', 'b'), rounds=3, cpus=(6,)):
        builds = [micro.FexBuild(name, self.directory / name / 'FEX') for name in names]
        writer = ResultWriter(self.directory / 'result', 'micro')
        bench = micro.MicroBench(builds, micro.MicroSettings(self.directory / 'bench', cpus, rounds), writer,
                                 self.directory / 'scratch', log=lambda text: None, clock=machine.clock,
                                 sleep=machine.sleep, zones=machine.zones, run=machine.run,
                                 other_busy=machine.other_busy)
        bench.measure()
        return load_results(self.directory / 'result').runs

    def test_builds_rotate_by_one_position_each_round_and_visit_every_slot(self):
        runs = self.measure(PretendMachine())
        syscall = sorted((run for run in runs if run['series'] == 'syscall cpu6'), key=lambda run: run['slot'])
        order = {number: [run['variant'] for run in syscall if run['round'] == number] for number in (1, 2, 3)}
        self.assertEqual(order, {1: [BASELINE, 'a', 'b'], 2: ['a', 'b', BASELINE], 3: ['b', BASELINE, 'a']})
        self.assertEqual(len(runs), 3 * 3 * len(micro.WORKLOADS))

    def test_every_run_waits_for_the_soc_to_cool_down_first(self):
        machine = PretendMachine()
        self.measure(machine, rounds=1)
        runs = [event for event in machine.events if event != 'temperature']
        self.assertEqual(len(runs), 3 * len(micro.WORKLOADS))
        for run in runs:
            self.assertGreaterEqual(run[3], run[4])

    def test_a_wrong_result_invalidates_that_build_only(self):
        runs = self.measure(PretendMachine(wrong_checks={'a': '1'}))
        for run in runs:
            if run['variant'] == 'a':
                self.assertFalse(run['valid'])
                self.assertTrue(run['problems'][0].startswith('wrong-result'))
            else:
                self.assertTrue(run['valid'], run['problems'])
                self.assertEqual(run['metrics'], {'seconds': 1.5})

    def test_a_busy_pinned_core_invalidates_the_run_unless_the_other_work_is_small(self):
        busy = {'a': 0.05 * RUN_SECONDS, 'b': 0.5 * RUN_SECONDS}
        runs = self.measure(PretendMachine(other_busy_seconds=busy))
        for run in runs:
            if run['variant'] == 'b':
                self.assertFalse(run['valid'])
                self.assertTrue(run['problems'][0].startswith('busy-core'))
            else:
                self.assertTrue(run['valid'], run['problems'])

    def test_cleanup_stops_our_fexservers_but_not_one_a_game_started_from_the_same_release(self):
        proc = self.directory / 'proc'
        release_bin = (self.directory / 'release/runtime/usr/bin').resolve()
        builds = [micro.FexBuild(BASELINE, release_bin / 'FEX')]
        fake_process(proc, 111, 'FEXServer', {'FEX_SERVERSOCKETPATH': micro.SOCKET_PREFIX + BASELINE}, release_bin / 'FEXServer')
        fake_process(proc, 222, 'FEXServer', {'FEX_SERVERSOCKETPATH': 'frame-pcvr-438100-6f057a2b'}, release_bin / 'FEXServer')
        fake_process(proc, 333, 'FEXServer', {}, release_bin / 'FEXServer')
        self.assertEqual(micro.own_fexservers(builds, proc), [111])


class NativeBenchmark(unittest.TestCase):
    def test_the_default_sizes_print_the_known_answers_in_the_documented_format(self):
        if platform.machine() != 'x86_64' or not micro.compiler_command('gcc'):
            self.skipTest('needs an x86-64 machine with an x86-64 gcc')
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / 'fex_microbench'
            micro.build_microbench(binary, 'gcc')
            for workload, size in micro.WORKLOADS:
                completed = subprocess.run([str(binary), workload, str(size)], capture_output=True, text=True)
                expected = rf'{workload} {size} \d+\.\d{{9}} {micro.KNOWN_CHECKS[workload]}\n'
                self.assertRegex(completed.stdout, f'^{expected}$')
                self.assertEqual(completed.returncode, 0)
