"""A fake SFVR installation with the real layout, and candidate files for it, for the perf_ab tests."""
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools')]

import perf_ab_release as release_module  # noqa: E402
from installer import launch  # noqa: E402


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def group_files(group: str, tag: str) -> dict:
    """The files of one swappable group ('fex', 'dxvk', 'mf', 'gst') of build `tag`, by release-relative key."""
    return {key: f'{tag}:{key}'.encode() for key in release_module.GROUPS[group]}


class FakeInstallation:
    """<home>/.local/share/frame-pcvr-easy with installation.json, one release and its runtime.json."""

    def __init__(self, root):
        self.home = Path(root) / 'home'
        base = self.home / '.local/share/frame-pcvr-easy'
        self.release = base / 'releases' / 'a-test0001'
        self.runtime_json = self.release / 'runtime.json'
        prefix = base / 'p'
        files = {'gaze-bridge': b'gaze', 'openvr-stats': b'#!/bin/sh\n', 'work/session.log': b'started\n'}
        for group in release_module.GROUPS:
            files.update(group_files(group, 'installed'))
        for number, (key, data) in enumerate(sorted(files.items())):
            path = self.release / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o755)
            os.utime(path, (1_000_000_000 + number,) * 2)  # old and distinct, so a restore has to bring them back
        (prefix / 'pfx/drive_c/users/steamuser/AppData/Roaming/EasyAntiCheat').mkdir(parents=True)
        config = {'runtime': f'{self.release}/runtime', 'prefix': str(prefix), 'proton': f'{self.release}/proton',
                  'standard': f'{self.home}/steam-runtime', 'standard_proton': f'{self.home}/steam-proton',
                  'hashes': {key: sha256(data) for key, data in files.items() if key != 'work/session.log'}}
        self.runtime_json.write_text(json.dumps(config, indent=2))  # the installer writes no trailing newline
        os.utime(self.runtime_json, (1_000_000_000,) * 2)
        (base / 'installation.json').write_text(json.dumps(
            {'format': 'frame-easy-install-v1', 'phase': 'installed', 'release': str(self.release), 'prefix': str(prefix)}))

    def launch_check(self) -> list:
        """launch.py's own check: the command it would run, or the RuntimeError it refuses with."""
        config = json.loads(self.runtime_json.read_text())
        arguments = [config['standard'] + '/fex-compat-tool', config['standard_proton'] + '/proton', 'run']
        return launch.command(arguments, {'SteamAppId': '438100'}, self.release, config)

    def snapshot(self) -> dict:
        info = {path: path.stat() for path in sorted(self.release.rglob('*')) if path.is_file()}
        return {path.relative_to(self.release).as_posix(): (sha256(path.read_bytes()), stat.S_IMODE(i.st_mode), i.st_mtime_ns)
                for path, i in info.items()}


def fake_process(proc_root: Path, pid: int, comm: str, environment=None, exe=None) -> None:
    directory = Path(proc_root) / str(pid)
    directory.mkdir(parents=True)
    (directory / 'comm').write_text(comm + '\n')
    (directory / 'environ').write_bytes(b''.join(f'{k}={v}'.encode() + b'\0' for k, v in (environment or {}).items()))
    if exe:
        (directory / 'exe').symlink_to(exe)
