"""Install-side half of the A/B performance kit.

`VariantStore` keeps candidate files under their release-relative paths. `Swapper` puts one
into the installed release, rewrites its hashes in runtime.json so launch.py's integrity
check passes, and restores the original byte for byte. Only files that runtime.json lists
can be swapped, as the complete sets in GROUPS. Provenance is not checked: the results
record each file's sha256 instead.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import tarfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Dict, Iterator, List

import framectl
from perf_ab_common import (BASELINE, PerfAbError, Refused, bilingual, file_sha256, iter_processes, vrchat_pids,
                            write_json_atomic)

DXVK_DIRECTORY = 'proton/files/lib/wine/dxvk/x86_64-windows/'
MF_KEY = 'proton/files/lib/wine/x86_64-windows/mf.dll'
GST_KEY = 'video/libgstvideo4linux2.so'
FEX_EXECUTABLE = 'runtime/usr/bin/FEX'

# Files that must be swapped together (a FEX client and its server must match).
GROUPS = {
    'fex': tuple('runtime/usr/bin/' + name for name in framectl.FEX_BINS) + ('runtime/FEXCompatTool',),
    'dxvk': (DXVK_DIRECTORY + 'd3d11.dll', DXVK_DIRECTORY + 'dxgi.dll'),
    'mf': (MF_KEY,),
    'gst': (GST_KEY,),
}
# A FEX build (runtime.tar.xz, unpacked, or a release's runtime/) names its files without "runtime/".
FEX_MEMBERS = {key.removeprefix('runtime/'): key for key in GROUPS['fex']}
# Where the kit (frame-payload.zip or its unpacked directory) keeps each component.
KIT_FEX_ARCHIVE = 'payload/fex/runtime.tar.xz'
KIT_MEMBERS = {
    'payload/dfr/d3d11.dll': GROUPS['dxvk'][0],
    'payload/dfr/dxgi.dll': GROUPS['dxvk'][1],
    'payload/wine/mf.dll': MF_KEY,
    'payload/video/libgstvideo4linux2.so': GST_KEY,
}

Overlay = Dict[str, bytes]


class Installation:
    """The release that Steam's VRChat launch option points at."""

    def __init__(self, base: Path, release: Path, prefix: Path, version: str = ''):
        self.release = release
        self.version = version
        self.runtime_json = release / 'runtime.json'
        self.state_dir = release / 'work' / 'perf-ab'
        self.lock_path = base / 'installer.lock'
        self.stats_tool = release / 'openvr-stats'
        self.log_dir = prefix / 'pfx/drive_c/users/steamuser/AppData/LocalLow/VRChat/VRChat'

    @classmethod
    def locate(cls, home=None) -> 'Installation':
        base = Path(home or Path.home()) / '.local/share/frame-pcvr-easy'
        try:
            record = json.loads((base / 'installation.json').read_text())
        except (OSError, ValueError):
            record = {}
        if record.get('phase') != 'installed':
            raise Refused(bilingual('SFVRが導入されていません', f'No finished installation in {base}'))
        release = Path(record['release'])
        # The same containment test frame_setup.uninstall() applies before it deletes anything.
        if release.is_symlink() or release.resolve().parent != (base / 'releases').resolve():
            raise Refused('The recorded release is not a private release directory')
        return cls(base, release, Path(record.get('prefix') or base / 'p'), str(record.get('version', '')))

    def read_config(self) -> dict:
        """runtime.json: the hashes of everything launch.py checks, plus where the runtime lives."""
        return json.loads(self.runtime_json.read_text())

    def problems(self) -> List[str]:
        """What launch.py would refuse: files that are symlinks, outside the release, missing or not as hashed."""
        problems = []
        for key, expected in self.read_config()['hashes'].items():
            path = self.release / key
            if path.is_symlink() or not path.resolve().is_relative_to(self.release.resolve()):
                problems.append(f'{key}: symlink or outside the release')
            elif not path.is_file() or file_sha256(path) != expected:
                problems.append(f'{key}: missing or not as hashed in runtime.json')
        return problems


def read_members(root, members: Dict[str, str]) -> Overlay:
    """The files of `members` (name -> key) that exist under `root` (a directory or zipfile.Path)."""
    return {key: (root / name).read_bytes() for name, key in members.items() if (root / name).is_file()}


def read_tar(stream) -> Overlay:
    """The FEX files of a tar archive. Members are read into memory, never extracted to disk."""
    with tarfile.open(fileobj=stream) as archive:
        files = {PurePosixPath(member.name).as_posix(): member for member in archive.getmembers() if member.isfile()}
        return {key: archive.extractfile(files[name]).read() for name, key in FEX_MEMBERS.items() if name in files}


def read_fex(path) -> Overlay:
    """--fex: a runtime.tar.xz, an unpacked one, or a release's runtime/ directory."""
    path = Path(path)
    if path.is_dir():
        return read_members(path, FEX_MEMBERS)
    with open(path, 'rb') as stream:
        return read_tar(stream)


def read_kit(path) -> Overlay:
    """--kit: whichever swappable components the kit (a frame-payload.zip or its directory) carries."""
    path = Path(path)
    with contextlib.ExitStack() as stack:
        root = path if path.is_dir() else zipfile.Path(stack.enter_context(zipfile.ZipFile(path)))
        overlay = read_members(root, KIT_MEMBERS)
        if (root / KIT_FEX_ARCHIVE).is_file():
            with (root / KIT_FEX_ARCHIVE).open('rb') as stream:
                overlay.update(read_tar(stream))
    return overlay


def read_dxvk(paths) -> Overlay:
    """--dxvk: a directory holding d3d11.dll and dxgi.dll, or the two files."""
    paths = [Path(item) for item in paths]
    if len(paths) == 1 and paths[0].is_dir():
        paths = [paths[0] / 'd3d11.dll', paths[0] / 'dxgi.dll']
    return {DXVK_DIRECTORY + path.name: path.read_bytes() for path in paths}


def check_overlay(overlay: Overlay) -> None:
    """Non-empty, known file names only, and each group complete."""
    if not overlay:
        raise Refused('No candidate files given')
    unknown = sorted(set(overlay) - {key for keys in GROUPS.values() for key in keys})
    if unknown:
        raise Refused('Not a swappable component: ' + ', '.join(unknown))
    for group, keys in GROUPS.items():
        missing = [key for key in keys if key not in overlay]
        if missing and len(missing) != len(keys):
            raise Refused(f'The {group} files are swapped as a set; missing: ' + ', '.join(missing))


class Variant:
    """One candidate: the files it replaces, stored at <directory>/files/<release-relative key>."""

    def __init__(self, name: str, directory: Path):
        self.name = name
        self.directory = directory
        self.files = sorted(item.relative_to(directory / 'files').as_posix()
                            for item in (directory / 'files').rglob('*') if item.is_file())

    def path(self, key: str) -> Path:
        return self.directory / 'files' / key

    def hashes(self) -> Dict[str, str]:
        """{release-relative key: sha256}; what the results record to say what was measured."""
        return {key: file_sha256(self.path(key)) for key in self.files}


class VariantStore:
    """Named candidates, one directory each, under <work>/variants/."""

    def __init__(self, root):
        self.root = Path(root)

    def names(self) -> List[str]:
        return sorted(path.parent.name for path in self.root.glob('[!.]*/files') if path.is_dir())

    def add(self, name: str, overlay: Overlay, *, replace: bool = False) -> Variant:
        if name == BASELINE or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}', name):
            raise Refused(f'Bad variant name {name!r}: letters, digits, "." "_" "-"; "{BASELINE}" is reserved')
        check_overlay(overlay)
        if name in self.names() and not replace:
            raise Refused(f'Variant {name!r} already exists (use --replace)')
        staging = self.root / f'.{name}.new'  # a leftover from a failed add is hidden from names()
        shutil.rmtree(staging, ignore_errors=True)
        for key, data in overlay.items():
            path = staging / 'files' / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if key in GROUPS['fex']:
                path.chmod(0o755)  # programs: `micro` runs a candidate's FEX straight from the store
        shutil.rmtree(self.root / name, ignore_errors=True)
        staging.rename(self.root / name)
        return self.load(name)

    def load(self, name: str) -> Variant:
        if name not in self.names():
            raise Refused(f'No variant named {name!r}')
        return Variant(name, self.root / name)

    def remove(self, name: str) -> None:
        shutil.rmtree(self.load(name).directory)


def fexserver_pids(directory: Path, proc_root=Path('/proc')) -> List[int]:
    """FEXServer processes whose executable lives under `directory`."""
    prefix = str(Path(directory).resolve()) + '/'
    return sorted(process.pid for process in iter_processes(proc_root)
                  if process.comm() == 'FEXServer' and (process.exe() or '').startswith(prefix))


def process_alive(pid: int, proc_root=Path('/proc')) -> bool:
    try:
        text = (Path(proc_root) / str(pid) / 'stat').read_text()
    except OSError:
        return False
    return text.rsplit(')', 1)[1].split()[0] != 'Z'


def stop_processes(pids: List[int], proc_root=Path('/proc'), *, timeout: float = 5.0, sleep=time.sleep,
                   clock=time.monotonic, kill=None) -> None:
    """SIGTERM exactly these PIDs and wait for them to go; raise if one stays."""
    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            (kill or os.kill)(pid, signal.SIGTERM)
    deadline = clock() + timeout
    while (alive := [pid for pid in pids if process_alive(pid, proc_root)]) and clock() < deadline:
        sleep(0.1)
    if alive:
        raise PerfAbError(f'process {alive} did not stop; stop it manually first')


def replace_file(destination: Path, source: Path, *, copy_times: bool = False) -> None:
    """Replace `destination` with a copy of `source` by rename (a running executable cannot be written to)."""
    temporary = destination.with_name(destination.name + '.perf-ab-new')
    shutil.copyfile(source, temporary)
    os.chmod(temporary, destination.stat().st_mode & 0o777)
    if copy_times:
        shutil.copystat(source, temporary)
    os.replace(temporary, destination)


class Swapper:
    """Applies a variant to the installed release and restores the original.

    While the release is modified, <release>/work/perf-ab/ holds runtime.json.orig and
    files/ (the saved originals, modification times kept). Applying a variant while
    another is applied first restores the original, so every swap starts from it. This
    release's FEXServer is stopped around each swap: a leftover one would serve the next build.
    """

    def __init__(self, installation: Installation, store: VariantStore, proc_root=Path('/proc')):
        self.installation = installation
        self.store = store
        self.proc_root = Path(proc_root)
        self.saved_runtime_json = installation.state_dir / 'runtime.json.orig'
        self.backups = installation.state_dir / 'files'

    @contextlib.contextmanager
    def exclusive(self) -> Iterator[None]:
        """Refuse while VRChat runs, and hold the installer's own lock so no install interleaves."""
        if vrchat_pids(self.proc_root):
            raise Refused(bilingual('VRChatが起動中です。終了してから実行してください',
                                    'VRChat is running; stop it before swapping files'))
        with open(self.installation.lock_path, 'a') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Refused(bilingual('インストーラーが実行中です', 'the installer holds installer.lock')) from None
            yield

    def _require_consistent(self) -> None:
        problems = self.installation.problems()
        if problems:
            raise Refused(bilingual('導入済みの部品がruntime.jsonと一致しません。再導入してください',
                                    'the release does not match its runtime.json: ' + '; '.join(problems)))

    def modified(self) -> bool:
        """True while a variant is applied (or an apply or restore was interrupted)."""
        return self.saved_runtime_json.exists()

    def original_file(self, key: str) -> Path:
        """The release's own copy of `key`: the saved original if it is currently swapped."""
        return self.backups / key if (self.backups / key).exists() else self.installation.release / key

    def baseline_hashes(self) -> Dict[str, str]:
        """{key: sha256} of the swappable files as installed, also while a variant is applied."""
        config = json.loads(self.saved_runtime_json.read_text()) if self.modified() else self.installation.read_config()
        hashes = config['hashes']
        return {key: hashes[key] for keys in GROUPS.values() for key in keys if key in hashes}

    def apply(self, name: str) -> dict:
        """Make the release the original plus the variant's files (BASELINE: just the original)."""
        variant = None if name == BASELINE else self.store.load(name)
        with self.exclusive():
            if self.modified():
                self._restore_locked()
            if variant:
                self._install(variant)
        return {'applied': name, 'changed': variant.files if variant else []}

    def _install(self, variant: Variant) -> None:
        """Save the originals, then write the variant's files and runtime.json with their hashes."""
        release = self.installation.release
        config = self.installation.read_config()
        unlisted = sorted(set(variant.files) - set(config['hashes']))
        if unlisted:
            raise Refused('runtime.json does not list: ' + ', '.join(unlisted))
        self._require_consistent()
        self.backups.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.installation.runtime_json, self.saved_runtime_json)
        try:
            stop_processes(fexserver_pids(release / 'runtime', self.proc_root), self.proc_root)
            for key in variant.files:
                (self.backups / key).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(release / key, self.backups / key)
                replace_file(release / key, variant.path(key))
            config['hashes'].update(variant.hashes())
            write_json_atomic(self.installation.runtime_json, config)
            self._require_consistent()
        except Exception:
            self._restore_locked()  # if this fails too, its error is raised with this one attached
            raise

    def restore(self) -> dict:
        """Put every saved original back and runtime.json exactly as it was."""
        with self.exclusive():
            return self._restore_locked()

    def _restore_locked(self) -> dict:
        release = self.installation.release
        if not self.modified():
            return {'restored': False, 'files': [], 'problems': self.installation.problems()}
        originals = self.baseline_hashes()
        saved = sorted(path.relative_to(self.backups).as_posix() for path in self.backups.rglob('*') if path.is_file())
        stop_processes(fexserver_pids(release / 'runtime', self.proc_root), self.proc_root)
        for key in saved:
            if file_sha256(release / key) != originals[key]:
                if file_sha256(self.backups / key) != originals[key]:
                    raise PerfAbError(f'The saved original of {key} is damaged; reinstall SFVR')
                replace_file(release / key, self.backups / key, copy_times=True)
        replace_file(self.installation.runtime_json, self.saved_runtime_json, copy_times=True)
        shutil.rmtree(self.installation.state_dir)
        return {'restored': True, 'files': saved, 'problems': self.installation.problems()}
