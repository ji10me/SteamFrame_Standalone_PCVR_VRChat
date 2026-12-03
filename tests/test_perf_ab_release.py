"""What perf_ab_release does to an installed release: store candidates, swap, restore, refuse.

installer/launch.py's own hash check is the oracle for "the release can still be launched".
"""
import fcntl
import io
import json
import os
import shutil
import signal
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from perf_ab_fixtures import FakeInstallation, fake_process, group_files, sha256

import perf_ab_release as release
from perf_ab_common import Refused


class SwapCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.fake = FakeInstallation(self.root)
        self.proc = self.root / 'proc'
        self.proc.mkdir()
        self.store = release.VariantStore(self.root / 'variants')
        self.swapper = release.Swapper(release.Installation.locate(self.fake.home), self.store, self.proc)
        self.before = self.fake.snapshot()

    def add(self, name, *groups, tag='cand'):
        return self.store.add(name, {key: data for group in groups for key, data in group_files(group, tag).items()})

    def assertRefusedUntouched(self, call):
        with self.assertRaises(Refused):
            call()
        self.assertEqual(self.fake.snapshot(), self.before)


class RoundTripTests(SwapCase):
    def test_apply_then_restore_is_byte_identical_with_mtimes(self):
        self.add('cand', *release.GROUPS)
        baseline = self.swapper.baseline_hashes()
        self.assertEqual(len(self.swapper.apply('cand')['changed']), 12)
        self.assertNotEqual(self.fake.snapshot(), self.before)
        self.fake.launch_check()
        self.assertEqual(self.swapper.baseline_hashes(), baseline)  # the original stays reachable while swapped
        self.assertEqual(self.swapper.original_file(release.FEX_EXECUTABLE).read_bytes(),
                         group_files('fex', 'installed')[release.FEX_EXECUTABLE])
        self.assertTrue(self.swapper.restore()['restored'])
        self.assertEqual(self.fake.snapshot(), self.before)
        self.fake.launch_check()

    def test_runtime_json_lists_the_candidates_hashes_and_nothing_else_changes(self):
        self.add('cand', 'fex')
        original = json.loads(self.fake.runtime_json.read_text())
        self.swapper.apply('cand')
        new_hashes = {key: sha256(data) for key, data in group_files('fex', 'cand').items()}
        self.assertEqual(json.loads(self.fake.runtime_json.read_text()),
                         dict(original, hashes=dict(original['hashes'], **new_hashes)))
        self.fake.launch_check()

    def test_switching_variants_starts_from_the_original(self):
        self.add('a', 'fex')
        self.add('b', 'dxvk')
        self.swapper.apply('a')
        self.swapper.apply('b')
        for group, tag in (('fex', 'installed'), ('dxvk', 'cand')):
            for key, data in group_files(group, tag).items():
                self.assertEqual((self.fake.release / key).read_bytes(), data)
        self.fake.launch_check()
        self.swapper.apply('baseline')
        self.assertEqual(self.fake.snapshot(), self.before)

    def test_a_staged_fex_build_can_be_run_from_the_store(self):
        variant = self.add('cand', 'fex')
        for key in release.GROUPS['fex']:
            self.assertTrue(os.access(variant.path(key), os.X_OK), key)


class FailureTests(SwapCase):
    def test_a_failure_while_replacing_any_file_rolls_back(self):
        self.add('cand', 'fex', 'dxvk')
        real = release.replace_file
        for failing_call in (1, 5, 10):
            calls = []

            def flaky(*args, **options):
                calls.append(args)
                if len(calls) == failing_call:
                    raise OSError('injected')
                real(*args, **options)

            with self.subTest(failing_call=failing_call), mock.patch.object(release, 'replace_file', flaky):
                with self.assertRaises(OSError):
                    self.swapper.apply('cand')
                self.assertEqual(self.fake.snapshot(), self.before)

    def test_a_failure_writing_runtime_json_rolls_back(self):
        self.add('cand', 'fex')
        with mock.patch.object(release, 'write_json_atomic', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.swapper.apply('cand')
        self.assertEqual(self.fake.snapshot(), self.before)


class RefusalTests(SwapCase):
    def test_vrchat_running_blocks_apply_and_restore(self):
        self.add('cand', 'mf')
        fake_process(self.proc, 4242, 'VRChat.exe', {'SteamAppId': '438100'})
        self.assertRefusedUntouched(lambda: self.swapper.apply('cand'))
        shutil.rmtree(self.proc / '4242')
        self.swapper.apply('cand')
        applied = self.fake.snapshot()
        fake_process(self.proc, 4243, 'other', {'SteamAppId': '438100'})
        with self.assertRaises(Refused):
            self.swapper.restore()
        self.assertEqual(self.fake.snapshot(), applied)

    def test_installer_lock_blocks_apply_and_restore(self):
        self.add('cand', 'mf')
        with open(self.swapper.installation.lock_path, 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertRefusedUntouched(lambda: self.swapper.apply('cand'))
            self.assertRefusedUntouched(self.swapper.restore)

    def test_unexpected_names_incomplete_groups_and_reserved_names_are_not_stored(self):
        fex, dxvk, mf = group_files('fex', 'cand'), group_files('dxvk', 'cand'), group_files('mf', 'cand')
        for name, files in (('cand', {}), ('cand', dict(fex, extra=b'x')), ('cand', dict(list(fex.items())[:1])),
                            ('cand', dict(list(dxvk.items())[:1])), ('baseline', mf), ('../x', mf), ('.hidden', mf)):
            with self.subTest(name=name, files=sorted(files)), self.assertRaises(Refused):
                self.store.add(name, files)
        self.assertEqual(self.store.names(), [])

    def test_a_key_runtime_json_does_not_list_is_refused(self):
        self.add('cand', 'gst')
        config = json.loads(self.fake.runtime_json.read_text())
        del config['hashes'][release.GST_KEY]
        self.fake.runtime_json.write_text(json.dumps(config))
        self.before = self.fake.snapshot()
        self.assertRefusedUntouched(lambda: self.swapper.apply('cand'))

    def test_files_that_do_not_match_runtime_json_are_not_swapped_over(self):
        self.add('cand', 'mf')
        (self.fake.release / release.MF_KEY).write_bytes(b'changed behind the installer')
        self.before = self.fake.snapshot()
        self.assertRefusedUntouched(lambda: self.swapper.apply('cand'))


class FexServerTests(SwapCase):
    def test_only_this_releases_fexservers_are_stopped_by_exact_pid(self):
        server = self.fake.release.resolve() / 'runtime/usr/bin/FEXServer'
        fake_process(self.proc, 111, 'FEXServer', exe=server)
        fake_process(self.proc, 222, 'FEXServer', exe=self.root / 'other-release/runtime/usr/bin/FEXServer')
        fake_process(self.proc, 333, 'bash', exe=server)
        self.add('cand', 'fex')
        with mock.patch('os.kill') as kill:
            self.swapper.apply('cand')
        kill.assert_called_once_with(111, signal.SIGTERM)


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.expected = group_files('fex', 'built')
        for member, key in release.FEX_MEMBERS.items():
            (self.root / 'fex' / member).parent.mkdir(parents=True, exist_ok=True)
            (self.root / 'fex' / member).write_bytes(self.expected[key])
        (self.root / 'fex/PREBUILT.json').write_text('{}')

    def tar_bytes(self, escaping_member=None) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:xz') as archive:
            archive.add(self.root / 'fex', arcname='.')
            if escaping_member:
                info = tarfile.TarInfo(escaping_member)
                info.size = 1
                archive.addfile(info, io.BytesIO(b'x'))
        return buffer.getvalue()

    def test_fex_comes_from_a_directory_or_an_archive_and_nothing_is_extracted(self):
        (self.root / 'runtime.tar.xz').write_bytes(self.tar_bytes('../escape'))
        self.assertEqual(release.read_fex(self.root / 'fex'), self.expected)
        self.assertEqual(release.read_fex(self.root / 'runtime.tar.xz'), self.expected)
        self.assertFalse((self.root.parent / 'escape').exists())

    def test_a_kit_zip_and_an_unpacked_kit_give_the_same_known_files(self):
        members = {'payload/dfr/d3d11.dll': b'd3d11', 'payload/dfr/dxgi.dll': b'dxgi', 'payload/wine/mf.dll': b'mf',
                   'payload/fex/runtime.tar.xz': self.tar_bytes(), 'payload/unrelated.bin': b'?'}
        with zipfile.ZipFile(self.root / 'frame-payload.zip', 'w') as archive:
            for name, data in members.items():
                archive.writestr(name, data)
                (self.root / 'kit' / name).parent.mkdir(parents=True, exist_ok=True)
                (self.root / 'kit' / name).write_bytes(data)
        dxvk = release.GROUPS['dxvk']
        expected = dict(self.expected, **{dxvk[0]: b'd3d11', dxvk[1]: b'dxgi', release.MF_KEY: b'mf'})
        self.assertEqual(release.read_kit(self.root / 'frame-payload.zip'), expected)
        self.assertEqual(release.read_kit(self.root / 'kit'), expected)


class StoreTests(SwapCase):
    def test_hashes_replace_list_and_remove(self):
        variant = self.add('a', 'mf')
        self.assertEqual(variant.hashes(), {release.MF_KEY: sha256(group_files('mf', 'cand')[release.MF_KEY])})
        with self.assertRaises(Refused):
            self.add('a', 'mf', tag='second')
        self.store.add('a', group_files('mf', 'second'), replace=True)
        self.assertEqual(self.store.load('a').hashes(), {release.MF_KEY: sha256(group_files('mf', 'second')[release.MF_KEY])})
        self.add('b', 'gst')
        self.store.remove('a')
        self.assertEqual(self.store.names(), ['b'])
