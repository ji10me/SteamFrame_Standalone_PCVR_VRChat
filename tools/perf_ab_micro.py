"""Microbenchmarks: the x86-64 workloads of tools/fex_microbench.c under each FEX build.

  syscall  raw getppid system calls (FEX's syscall translation)
  jit      generated functions, each run once (FEX translating new code, as a world load does)
  compute  integer hashing over a 4 MiB array (quality of the generated code)

Every build runs the same static program pinned to one CPU with taskset, with its own FEX
configuration and FEXServer socket, after a cool-down. The builds of one workload on one CPU run
back to back in a rotating order, so heat and background activity touch them all alike. A run
counts only if it printed the known answer (`wrong-result`) and nothing else used the pinned CPU
for long (`busy-core`; SteamVR keeps the Frame's CPUs 0-4 busy, 6 and 7 stay quiet).
"""
from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from perf_ab_common import (PerfAbError, ProcessInfo, Refused, bilingual, file_sha256, rotation, settled_temperature, utc_now,
                            vrchat_pids, wait_until_cool, zone_temperatures)
from perf_ab_release import fexserver_pids, stop_processes
from perf_ab_summary import ResultWriter

# About 1 s each for syscall and jit, 0.5 s for compute, under FEX on the Frame; the checks are what
# those sizes compute, found by running tools/fex_microbench.c natively.
WORKLOADS = (('syscall', 3_000_000), ('jit', 200_000), ('compute', 200))
KNOWN_CHECKS = {'syscall': '3000000', 'jit': '14275856706540', 'compute': '104335383'}
DEFAULT_CPUS = (6, 7)
COOL_LIMIT_C = 70.0
COOL_TIMEOUT_S = 60.0
RUN_TIMEOUT_S = 300.0
MAX_OTHER_BUSY_PCT = 10.0  # share of a run during which something else used the pinned CPU
FEX_CONFIG = {'Config': {'DiskCache': '0', 'X87ReducedPrecision': '1', 'ProfileStats': '0'}}
FOREIGN_PREFIXES = ('FEX_', 'LD_', 'VK_', 'DXVK_', 'SteamApp', 'SteamGame')  # the ones the installer clears
SOURCE = Path(__file__).with_name('fex_microbench.c')
SOCKET_PREFIX = 'sfvr-perf-ab-'  # FEX_SERVERSOCKETPATH of our runs; a FEXServer inherits it from the FEX that started it
COMPILE_FLAGS = ['-O2', '-static', '-nostdlib', '-ffreestanding', '-fno-builtin', '-fno-pie', '-fno-stack-protector',
                 '-fcf-protection=none', '-fno-asynchronous-unwind-tables', '-Wl,--build-id=none', '-s']


@dataclass(frozen=True)
class FexBuild:
    """One FEX build to measure: the FEX executable, with FEXServer and friends next to it."""

    name: str
    fex: Path


@dataclass(frozen=True)
class MicroSettings:
    bench: Path
    cpus: Tuple[int, ...] = DEFAULT_CPUS
    rounds: int = 3


def parse_cpus(text: str) -> Tuple[int, ...]:
    try:
        cpus = tuple(int(item) for item in text.split(',') if item.strip())
    except ValueError:
        cpus = ()
    if not cpus or len(set(cpus)) != len(cpus):
        raise Refused(f'--cpus {text!r}: expected different CPU numbers such as 6,7')
    return cpus


def compiler_command(name: str) -> Optional[List[str]]:
    """The command prefix of a compiler that makes x86-64 code here, else None: clang cross-compiles
    (with ld.lld, the only linker the Frame has), gcc has to be an x86-64 gcc."""
    path = shutil.which(name)
    if path is None:
        return None
    if Path(path).name.startswith('clang'):
        return [path, '--target=x86_64-linux-gnu', '-fuse-ld=lld'] if shutil.which('ld.lld') else None
    machine = subprocess.run([path, '-dumpmachine'], capture_output=True, text=True, timeout=30).stdout
    return [path] if machine.startswith('x86_64') else None


def build_microbench(output: Path, compiler: Optional[str] = None) -> Tuple[List[str], str]:
    """Compile the benchmark to `output`; returns the compile command and the binary's sha256."""
    prefix = next(filter(None, map(compiler_command, [compiler] if compiler else ['gcc', 'clang'])), None)
    if prefix is None:
        raise Refused(bilingual('x86-64用のコンパイラがありません(x86-64のgcc、またはld.lld付きのclangが必要です)',
                                'no compiler for x86-64 code: need an x86-64 gcc, or clang with ld.lld'))
    command = [*prefix, *COMPILE_FLAGS, '-o', str(output), str(SOURCE)]
    output.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if completed.returncode != 0:
        raise PerfAbError(f'{" ".join(command)}\nfailed:\n{completed.stderr.strip()[-1500:]}')
    return command, file_sha256(output)


def fex_environment(directory: Path, name: str) -> Dict[str, str]:
    """A private FEX setup for one build: own configuration, data and FEXServer socket, none of the user's
    (FEX_PORTABLE and the *_LOCATION variables are what the installer sets for its own runs of FEX)."""
    home = Path(directory) / name
    for folder in ('config', 'data', 'xdg-config', 'xdg-data', 'xdg-cache'):
        (home / folder).mkdir(parents=True, exist_ok=True, mode=0o700)
    (home / 'config' / 'Config.json').write_text(json.dumps(FEX_CONFIG))
    environment = {key: value for key, value in os.environ.items() if not key.startswith(FOREIGN_PREFIXES)}
    environment.update(
        HOME=str(home), XDG_CONFIG_HOME=str(home / 'xdg-config'), XDG_DATA_HOME=str(home / 'xdg-data'),
        XDG_CACHE_HOME=str(home / 'xdg-cache'), FEX_PORTABLE='1', FEX_SERVERSOCKETPATH=SOCKET_PREFIX + name,
        FEX_APP_CONFIG_LOCATION=str(home / 'config') + '/', FEX_APP_DATA_LOCATION=str(home / 'data') + '/')
    return environment


def own_fexservers(builds: List[FexBuild], proc_root=Path('/proc')) -> List[int]:
    """The FEXServers our runs started: next to a measured build and on one of our sockets. The baseline is the
    release's own FEX, so a game started meanwhile has its FEXServer in the same directory, on its own socket."""
    own = []
    for build in builds:
        for pid in fexserver_pids(build.fex.parent, proc_root):
            socket = ProcessInfo(pid, Path(proc_root, str(pid))).environment().get(b'FEX_SERVERSOCKETPATH', b'')
            if socket.startswith(SOCKET_PREFIX.encode()):
                own.append(pid)
    return own


def other_busy_seconds(cpu: int) -> float:
    """Busy CPU time (not idle, not iowait) of one logical CPU, minus what our own child processes used."""
    for line in Path('/proc/stat').read_text().splitlines():
        if line.startswith(f'cpu{cpu} '):
            user, nice, system, _idle, _iowait, irq, softirq, steal = (int(item) for item in line.split()[1:9])
            busy = (user + nice + system + irq + softirq + steal) / os.sysconf('SC_CLK_TCK')
            children = resource.getrusage(resource.RUSAGE_CHILDREN)
            return busy - children.ru_utime - children.ru_stime
    raise Refused(f'cpu{cpu} is not listed in /proc/stat: this machine has no such CPU')


class MicroBench:
    """Runs the microbenchmarks; the clock, sleep, thermal zones, process runner and CPU accounting are seams."""

    def __init__(self, builds: List[FexBuild], settings: MicroSettings, writer: ResultWriter, scratch, *,
                 log: Callable[[str], None] = print, clock=time.monotonic, sleep=time.sleep, zones=zone_temperatures,
                 run=subprocess.run, other_busy=other_busy_seconds):
        self.builds = builds
        self.settings = settings
        self.writer = writer
        self.scratch = Path(scratch)
        self.log = log
        self.clock = clock
        self.sleep = sleep
        self.zones = zones
        self.run_command = run
        self.other_busy = other_busy

    def run(self) -> None:
        """Refuse what would disturb the numbers, measure, and always stop the FEXServers the runs started."""
        if vrchat_pids():
            raise Refused(bilingual('VRChatが起動中です。終了してから実行してください',
                                    'VRChat is running; it would disturb every measurement'))
        if not shutil.which('taskset'):
            raise Refused('taskset (util-linux) is needed to pin the benchmark to one CPU')
        bench = Path(self.settings.bench)
        if not bench.is_file():
            raise Refused(bilingual('ベンチマークが未ビルドです。先に perf_ab.py build-micro を実行してください',
                                    f'{bench} is not built; run "perf_ab.py build-micro" first'))
        declared = {entry['name']: entry for entry in self.writer.meta.get('variants', [])}
        self.writer.write_meta(  # label what is measured
            started=utc_now(), rounds=self.settings.rounds, cpus=list(self.settings.cpus),
            microbench_sha256=file_sha256(bench),
            variants=[{**declared.get(build.name, {'name': build.name}), 'fex_sha256': file_sha256(build.fex)}
                      for build in self.builds])
        try:
            self.measure()
        finally:
            self.writer.write_meta(finished=utc_now())
            stop_processes(own_fexservers(self.builds), sleep=self.sleep, clock=self.clock)
            shutil.rmtree(self.scratch, ignore_errors=True)

    def measure(self) -> None:
        """round > CPU > workload > the builds, starting one build further on each round."""
        for round_number in range(1, self.settings.rounds + 1):
            order = rotation(self.builds, round_number - 1)
            for cpu in self.settings.cpus:
                for workload, size in WORKLOADS:
                    for slot, build in enumerate(order):
                        record = self.run_once(round_number, slot, build, cpu, workload, size)
                        self.writer.add_run(record)
                        outcome = '; '.join(record['problems']) or f'{record["metrics"]["seconds"]:.4f} s'
                        self.log(f'round {round_number} {record["series"]} {build.name}: {outcome}')

    def run_once(self, round_number: int, slot: int, build: FexBuild, cpu: int, workload: str, size: int) -> dict:
        reached, temperature = wait_until_cool(
            COOL_LIMIT_C, COOL_TIMEOUT_S, sleep=self.sleep, clock=self.clock,
            read=lambda: settled_temperature(read=self.zones, sleep=self.sleep))
        record = {'round': round_number, 'slot': slot, 'variant': build.name, 'series': f'{workload} cpu{cpu}',
                  'valid': False, 'problems': [], 'started': utc_now(),
                  'warnings': [] if reached else [f'hot: {temperature:.1f} C is above {COOL_LIMIT_C:g} C']}
        command = ['taskset', '-c', str(cpu), str(build.fex), str(self.settings.bench), workload, str(size)]
        other_before = self.other_busy(cpu)
        started = self.clock()
        try:
            completed = self.run_command(command, env=fex_environment(self.scratch, build.name), capture_output=True,
                                         text=True, timeout=RUN_TIMEOUT_S)
        except (subprocess.TimeoutExpired, OSError) as error:
            record['problems'].append(f'cannot-run: {error}')
            return record
        busy_pct = (self.other_busy(cpu) - other_before) / max(self.clock() - started, 1e-9) * 100
        record['other_busy_pct'] = round(max(busy_pct, 0.0), 1)
        lines = completed.stdout.strip().splitlines()
        fields = lines[-1].split() if lines else []
        if completed.returncode != 0 or len(fields) != 4 or fields[:2] != [workload, str(size)]:
            record['problems'].append(f'failed: exit {completed.returncode}: {completed.stdout.strip()[-120:]!r} '
                                      f'{completed.stderr.strip()[-200:]!r}')
            return record
        record['metrics'] = {'seconds': float(fields[2])}
        if fields[3] != KNOWN_CHECKS[workload]:
            record['problems'].append(f'wrong-result: computed {fields[3]}, expected {KNOWN_CHECKS[workload]}; '
                                      f'this build changes what the program computes')
        if record['other_busy_pct'] > MAX_OTHER_BUSY_PCT:
            record['problems'].append(f'busy-core: something else used cpu{cpu} for '
                                      f'{record["other_busy_pct"]:.0f}% of the run (limit {MAX_OTHER_BUSY_PCT:g}%)')
        record['valid'] = not record['problems']
        return record
