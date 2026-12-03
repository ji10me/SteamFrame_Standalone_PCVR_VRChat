"""Shared helpers for the A/B performance kit (tools/perf_ab*.py).

Errors, hashing, /proc scanning, temperature reading and small JSON helpers.
Standard library only; every path that reads the system takes an injectable root so
the tests can use fake /proc and /sys trees.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from guard_frame_thermals import StopGuard, read_temperatures

STEAM_APP_ID = '438100'
BASELINE = 'baseline'


class PerfAbError(RuntimeError):
    """Base class for every error this kit raises on purpose."""


class Refused(PerfAbError):
    """A precondition failed. Nothing was changed."""


class Aborted(PerfAbError):
    """The environment cannot give valid measurements; the whole bench stops.

    `code` is a short machine-readable reason that ends up in the results.
    """

    def __init__(self, message: str, code: str = 'aborted'):
        super().__init__(message)
        self.code = code


def bilingual(japanese: str, english: str) -> str:
    """Messages that tell a person to do something are shown in both languages."""
    return f'{japanese} / {english}'


def file_sha256(path) -> str:
    """SHA-256 of a file. Uncached on purpose: callers compare files they just wrote."""
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')


def write_json_atomic(path, value, *, mode: int = 0o600) -> None:
    """Write JSON through a temporary file so readers never see a partial file."""
    path = Path(path)
    temporary = path.with_name(path.name + '.new')
    with open(temporary, 'w', encoding='utf-8') as stream:
        os.chmod(temporary, mode)
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def append_jsonl(path, record) -> None:
    """Append one JSON object per line and flush, so a killed run keeps its data."""
    with open(path, 'a', encoding='utf-8') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())


# --- processes -----------------------------------------------------------------

class ProcessInfo:
    """What the kit needs to know about one /proc entry."""

    def __init__(self, pid: int, directory: Path):
        self.pid = pid
        self.directory = directory

    def comm(self) -> Optional[str]:
        try:
            return (self.directory / 'comm').read_text().strip()
        except OSError:
            return None

    def exe(self) -> Optional[str]:
        try:
            return os.readlink(self.directory / 'exe')
        except OSError:
            return None

    def environment(self) -> Dict[bytes, bytes]:
        try:
            raw = (self.directory / 'environ').read_bytes()
        except OSError:
            return {}
        pairs = (item.split(b'=', 1) for item in raw.split(b'\0') if b'=' in item)
        return {key: value for key, value in pairs}

    def cpu_ticks(self) -> Optional[int]:
        """utime + stime in clock ticks, or None if the process is gone."""
        try:
            text = (self.directory / 'stat').read_text()
        except OSError:
            return None
        # comm may contain spaces and parentheses: the fields start after the last ')'.
        fields = text.rsplit(')', 1)[1].split()
        return int(fields[11]) + int(fields[12])


def iter_processes(proc_root=Path('/proc')) -> Iterator[ProcessInfo]:
    for entry in Path(proc_root).glob('[0-9]*'):
        if entry.name.isdecimal():
            yield ProcessInfo(int(entry.name), entry)


def pids_by_comm(name: str, proc_root=Path('/proc')) -> List[int]:
    """Exact match on the kernel's process name, like `pgrep -x`."""
    return sorted(p.pid for p in iter_processes(proc_root) if p.comm() == name)


def vrchat_pids(proc_root=Path('/proc')) -> List[int]:
    """Processes belonging to the VRChat Steam launch.

    Same test as the installer's game_active(): the Steam app id in the environment.
    The process name is checked too so a launch without that variable is still seen.
    """
    found = []
    for process in iter_processes(proc_root):
        environment = process.environment()
        if (environment.get(b'SteamAppId') == STEAM_APP_ID.encode()
                or environment.get(b'SteamGameId') == STEAM_APP_ID.encode()
                or process.comm() == 'VRChat.exe'):
            found.append(process.pid)
    return sorted(found)


# --- temperature ---------------------------------------------------------------

def zone_temperatures(thermal_root=Path('/sys/class/thermal')) -> Dict[str, float]:
    """Degrees Celsius per CPU/GPU thermal zone, read with the thermal guard's own reader.

    An empty dict where the Frame's zones are missing (a PC, a test) or give an impossible
    value; callers then have no temperature to act on.
    """
    try:
        return read_temperatures(Path(thermal_root))
    except (StopGuard, OSError, ValueError):
        return {}


def hottest_zone(zones: Dict[str, float], prefixes: Tuple[str, ...] = ('cpu', 'gpuss')) -> Optional[float]:
    values = [value for name, value in zones.items() if name.startswith(prefixes)]
    return max(values) if values else None


def settled_temperature(read=zone_temperatures, *, samples: int = 3, interval: float = 0.2,
                        sleep=time.sleep, prefixes: Tuple[str, ...] = ('cpu', 'gpuss')) -> Optional[float]:
    """Hottest CPU/GPU zone, using each zone's median of a few quick samples.

    Single per-core zones spike for a fraction of a second under changing load; the
    median of three readings keeps those spikes out of cool-down decisions.
    """
    readings = []
    for index in range(samples):
        if index:
            sleep(interval)
        readings.append(read())
    medians = []
    for name in readings[0]:
        if not name.startswith(prefixes):
            continue
        values = sorted(reading[name] for reading in readings if name in reading)
        medians.append(values[len(values) // 2])
    return max(medians) if medians else None


def wait_until_cool(limit_c: float, timeout: float, *, read=settled_temperature, poll: float = 2.0,
                    sleep=time.sleep, clock=time.monotonic) -> Tuple[bool, Optional[float]]:
    """Block until the SoC is at or below `limit_c`, or `timeout` seconds pass.

    Returns (reached, last temperature). A missing sensor counts as "cool" so the
    kit still works on a machine without the Frame's thermal zones (tests, PCs).
    """
    deadline = clock() + timeout
    while True:
        temperature = read()
        if temperature is None or temperature <= limit_c:
            return True, temperature
        if clock() >= deadline:
            return False, temperature
        sleep(min(poll, max(0.0, deadline - clock())))


def median(values: List[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def rotation(items: Sequence, round_index: int) -> List:
    """Round 0 in the given order, round 1 starting one further on, and so on.

    With as many rounds as items every item runs once in every position, so neither
    heat building up nor a slow start of the session favours one of them.
    """
    shift = round_index % len(items)
    return list(items[shift:]) + list(items[:shift])


class BenchLock:
    """One bench at a time: two would disturb each other's measurements."""

    def __init__(self, path):
        self.path = Path(path)
        self.stream = None

    def __enter__(self) -> 'BenchLock':
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.stream = open(self.path, 'a+')
        try:
            fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.stream.seek(0)
            holder = self.stream.read().strip() or 'unknown'
            self.stream.close()
            self.stream = None
            raise Refused(bilingual('別の計測が実行中です', f'another bench is running (pid {holder}, {self.path})')) from None
        self.stream.seek(0)
        self.stream.truncate()
        self.stream.write(f'{os.getpid()}\n')
        self.stream.flush()
        return self

    def __exit__(self, *exc_info) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None
