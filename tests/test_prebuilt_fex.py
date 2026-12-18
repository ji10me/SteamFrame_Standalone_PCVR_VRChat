import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from installer import prebuilt_fex as fex

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('pack_fex', ROOT / 'scripts' / 'release' / 'pack_fex.py')
pack_fex = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pack_fex)

EPOCH = 1_700_000_000
FORK, BASE = 'a' * 40, 'b' * 40
IMAGE = 'registry.example/sdk/arm64-llvm@sha256:' + 'c' * 64
SUBMODULES = ' ' + 'd' * 40 + ' External/fmt\n'
GPL, NOTE = b'GNU GENERAL PUBLIC LICENSE fixture\n', b'Linux-syscall-note fixture\n'
LINUX = {'licenses/External/drm-headers/GPL-2.0': GPL, 'licenses/External/drm-headers/Linux-syscall-note': NOTE}
PINS_TEXT = '''git fex-base %s https://example.invalid/FEX.git
git fex-eac %s https://example.invalid/FEX-eac.git fork-of=fex-base
image sdk-arm64-llvm %s linux/arm64
file linux-gpl-2.0 %s https://example.invalid/GPL-2.0
file linux-syscall-note %s https://example.invalid/Linux-syscall-note
''' % (BASE, FORK, IMAGE, hashlib.sha256(GPL).hexdigest(), hashlib.sha256(NOTE).hexdigest())
PROVENANCE = {'build': {'source_date_epoch': EPOCH}}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def elf(machine=b'\xb7\x00', bits=2):
    head = bytearray(64)
    head[:6] = b'\x7fELF' + bytes([bits, 1])
    head[18:20] = machine
    return bytes(head)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def make_stage(root):
    """What `cmake --install --component Runtime` leaves: the files that are packed, and some that are not."""
    for name in fex.BINARIES:
        write(root / name, elf() + name.encode())
    write(root / 'ConfigTemplate.json', b'{"Config": {}}\n')
    write(root / 'VERSIONS.txt', b'FEX describe\tfex-eac-aaaaaaa\n')
    for name in ('emulator.json', 'toolmanifest.vdf', 'usr/share/fex-emu/ThunksDB.json'):
        write(root / name, b'not packed')
    return root


def make_tree(root):
    """A FEX source tree with the license files that are copied from it (not the generated and the pinned ones)."""
    for name in fex.LICENSES:
        if name not in pack_fex.LINUX and name != pack_fex.NOTICES:
            write(root / name[len('licenses/'):], ('tree ' + name).encode())


def licenses():
    return {name: LINUX.get(name, ('license text of %s\n' % name).encode()) for name in fex.LICENSES}


def packed(tmp, stage=None):
    out = Path(tmp) / 'runtime.tar.xz'
    pack_fex.pack(stage or make_stage(Path(tmp) / 'stage'), licenses(), PROVENANCE, out)
    return out.read_bytes()


def member(name, content=b'x', **fields):
    info = tarfile.TarInfo(name)
    info.size = len(content)
    for key, value in fields.items():
        setattr(info, key, value)
    return info, content


def archive_of(members, mode='w:xz'):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode=mode) as archive:
        for info, content in members:
            archive.addfile(info, io.BytesIO(content))
    return stream.getvalue()


def repack(data, change=None, extra=()):
    """The valid archive `data` with `change(record, files)` applied (files has no PREBUILT.json: it is written from record)
    and the (TarInfo, bytes) members of `extra` appended."""
    record, files = fex.inspect(data)
    del files[fex.RECORD]
    if change:
        change(record, files)
    files[fex.RECORD] = json.dumps(record).encode()
    return archive_of([member(name, content) for name, content in files.items()] + list(extra))


def replace(name, content):
    def change(record, files):
        files[name] = content
        record['files'][name] = sha(content)
    return change


def remove(name):
    def change(record, files):
        del files[name]
        del record['files'][name]
    return change


class TempDirTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class PrebuiltFexTests(TempDirTests):
    def setUp(self):
        super().setUp()
        self.data = packed(self.tmp)

    def refuse(self, data, pattern):
        with self.assertRaisesRegex(RuntimeError, pattern):
            fex.inspect(data)

    def test_round_trip_keeps_binaries_data_and_licenses_but_not_the_rest_of_the_stage(self):
        record, files = fex.inspect(self.data)
        self.assertEqual(set(files), fex.REQUIRED | {fex.RECORD})
        self.assertEqual(record['files'], {n: sha(d) for n, d in files.items() if n != fex.RECORD})
        self.assertEqual(files['licenses/External/drm-headers/GPL-2.0'], GPL)
        self.assertTrue(files['usr/bin/FEX'].startswith(b'\x7fELF'))

    def test_unpack_writes_a_private_stage_and_never_reuses_a_target(self):
        archive = self.tmp / 'in.tar.xz'
        archive.write_bytes(self.data)
        target = self.tmp / 'private' / 'stage'
        fex.unpack(archive, target)
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        for name in fex.BINARIES:
            self.assertEqual((target / name).stat().st_mode & 0o777, 0o700, name)
        for name in fex.DATA + fex.LICENSES + (fex.RECORD,):
            self.assertEqual((target / name).stat().st_mode & 0o777, 0o600, name)
        with self.assertRaises(FileExistsError):
            fex.unpack(archive, target)

    def test_unpack_refuses_a_tampered_archive_before_writing_anything(self):
        archive = self.tmp / 'bad.tar.xz'
        archive.write_bytes(repack(self.data, replace('usr/bin/FEX', b'not ELF')))
        with self.assertRaisesRegex(RuntimeError, 'ARM64 ELF'):
            fex.unpack(archive, self.tmp / 'never')
        self.assertFalse((self.tmp / 'never').exists())

    def test_the_bytes_depend_only_on_the_inputs_and_the_members_are_reproducible(self):
        stage = make_stage(self.tmp / 'other-stage')
        for i, path in enumerate(sorted(p for p in stage.rglob('*') if p.is_file())):
            os.utime(path, (12345 + i, 54321 + i))
            path.chmod(0o700 if i % 2 else 0o600)
        (self.tmp / 'second').mkdir()
        self.assertEqual(self.data, packed(self.tmp / 'second', stage=stage))
        with tarfile.open(fileobj=io.BytesIO(self.data), mode='r:xz') as archive:
            members = archive.getmembers()
        self.assertEqual([m.name for m in members], sorted(fex.REQUIRED | {fex.RECORD}))
        for m in members:
            self.assertTrue(m.isreg(), m.name)
            self.assertEqual((m.uid, m.gid, m.uname, m.gname, m.mtime), (0, 0, '', '', EPOCH), m.name)

    def test_a_wrong_part_hash_is_refused(self):
        self.refuse(repack(self.data, lambda r, f: r['files'].update({'VERSIONS.txt': sha(b'other')})), '部品ハッシュ')
        self.refuse(repack(self.data, lambda r, f: f.update({'licenses/LICENSE': b'changed'})), '部品ハッシュ')

    def test_files_outside_the_hash_table_or_the_runtime_are_refused(self):
        for name in ['unlisted', 'licenses/unlisted', 'usr/bin/FEX.bak']:
            with self.subTest(unlisted=name):
                self.refuse(repack(self.data, extra=[member(name)]), '構成ファイルが一致しません')
        for name in ['emulator.json', 'licenses/other/LICENSE', 'usr/bin/other']:
            with self.subTest(not_runtime=name):
                self.refuse(repack(self.data, replace(name, b'extra')), '不要なファイル')
        for name in ('usr/bin/FEX', 'licenses/LICENSE'):
            with self.subTest(missing=name):
                self.refuse(repack(self.data, remove(name)), '構成ファイルが一致しません')

    def test_unsafe_duplicate_and_non_regular_members_are_refused(self):
        cases = [member(name) for name in ['../escape', '/absolute', 'C:\\outside', 'usr\\bin\\FEX', 'usr/bin/FEX']]
        cases += [member('licenses/special', b'', type=kind, linkname=link)
                  for kind, link in [(tarfile.SYMTYPE, '/outside'), (tarfile.LNKTYPE, 'usr/bin/FEX'), (tarfile.DIRTYPE, '')]]
        for info, content in cases:
            with self.subTest(name=info.name, type=info.type):
                self.refuse(repack(self.data, extra=[(info, content)]), '予期しないファイル')

    def test_the_size_and_member_limits_hold(self):
        with mock.patch.object(fex, 'MAX_BYTES', 100):
            self.refuse(self.data, 'サイズが上限')
        with mock.patch.object(fex, 'MAX_MEMBERS', 5):
            self.refuse(self.data, '予期しないファイル')

    def test_a_binary_that_is_not_an_arm64_elf_is_refused(self):
        for label, content in [('text', b'not an ELF'), ('too short', b'\x7fELF\x02\x01'), ('x86-64', elf(machine=b'>\x00')),
                               ('32-bit', elf(bits=1)), ('big endian arm64', elf(machine=b'\x00\xb7'))]:
            with self.subTest(label=label):
                self.refuse(repack(self.data, replace('usr/bin/FEXServer', content)), 'ARM64 ELF')

    def test_wrong_format_and_architecture_are_refused(self):
        for label, change in [('v1 format', lambda r, f: r.update(format='frame-fex-prebuilt-v1')),
                              ('x86_64', lambda r, f: r.update(architecture='x86_64'))]:
            with self.subTest(label=label):
                self.refuse(repack(self.data, change), '形式またはアーキテクチャー')

    def test_unreadable_archives_and_records_are_refused(self):
        for label, data in [('garbage', b'arbitrary data'), ('truncated', self.data[:len(self.data) // 2]),
                            ('not xz', archive_of([member(fex.RECORD, b'{}')], 'w:gz'))]:
            with self.subTest(label=label):
                self.refuse(data, '展開できません')
        self.refuse(archive_of([member('licenses/LICENSE')]), '来歴情報')
        self.refuse(archive_of([member(fex.RECORD, b'{')]), '来歴情報')


class PackTests(TempDirTests):
    def setUp(self):
        super().setUp()
        self.stage = make_stage(self.tmp / 'stage')
        self.out = self.tmp / 'out' / 'runtime.tar.xz'

    def pack(self):
        return pack_fex.pack(self.stage, licenses(), PROVENANCE, self.out)

    def test_a_stage_without_a_regular_binary_or_data_file_is_refused(self):
        for name in ('usr/bin/FEX', 'VERSIONS.txt'):
            with self.subTest(missing=name):
                (self.stage / name).rename(self.tmp / 'saved')
                with self.assertRaisesRegex(ValueError, name):
                    self.pack()
                (self.tmp / 'saved').rename(self.stage / name)
        (self.stage / 'usr/bin/FEXpidof').unlink()
        (self.stage / 'usr/bin/FEXpidof').symlink_to('FEX')
        with self.assertRaisesRegex(ValueError, 'FEXpidof'):
            self.pack()

    def test_a_result_the_installer_would_refuse_is_never_written(self):
        write(self.stage / 'usr/bin/FEX', b'not an ELF')
        with self.assertRaisesRegex(ValueError, 'prebuilt_fex'):
            self.pack()
        self.assertFalse(self.out.exists())


class LicenseTests(TempDirTests):
    def setUp(self):
        super().setUp()
        headers = {
            'a.h': '/* a.h -- describes the file only */\n\n/*\n * Copyright 2000 Somebody\n */\n\n#ifndef A\n/* not leading (Copyright) */\n',
            'b.h': '/* SPDX-License-Identifier: GPL-2.0 */\n#include <x>\n',
            'B_x.h': '\n/* license:\n * the permission notice\n */\nint x;\n',
            'c.txt': '/* Copyright: not a header */\n',
        }
        for name, text in headers.items():
            write(self.tmp / pack_fex.DRM_HEADERS / name, text.encode())

    def test_header_notices_keeps_the_leading_license_blocks_of_each_header_in_name_order(self):
        d = pack_fex.DRM_HEADERS
        self.assertEqual(pack_fex.header_notices(self.tmp).decode(),
                         '===== %s/B_x.h =====\n/* license:\n * the permission notice\n */\n\n' % d +
                         '===== %s/a.h =====\n/*\n * Copyright 2000 Somebody\n */\n\n' % d +
                         '===== %s/b.h =====\n/* SPDX-License-Identifier: GPL-2.0 */\n' % d)
        with self.assertRaisesRegex(ValueError, 'no DRM headers'):
            pack_fex.header_notices(self.tmp / 'empty')

    def test_collect_licenses_copies_tree_files_and_adds_the_generated_and_pinned_ones(self):
        with self.assertRaises(FileNotFoundError):
            pack_fex.collect_licenses(self.tmp, LINUX)
        make_tree(self.tmp)
        collected = pack_fex.collect_licenses(self.tmp, LINUX)
        self.assertEqual(set(collected), set(fex.LICENSES))
        self.assertEqual(collected['licenses/FEXCore/LICENSE'], b'tree licenses/FEXCore/LICENSE')
        self.assertEqual(collected['licenses/External/drm-headers/GPL-2.0'], GPL)
        self.assertEqual(collected[pack_fex.NOTICES], pack_fex.header_notices(self.tmp))


class CommandLineTests(TempDirTests):
    def setUp(self):
        super().setUp()
        self.inputs = self.tmp / 'in'
        make_tree(self.inputs / 'fex-eac')
        write(self.inputs / 'fex-eac' / pack_fex.DRM_HEADERS / 'drm.h', b'/* Copyright 1999 Somebody */\n')
        write(self.inputs / 'linux-gpl-2.0', GPL)
        write(self.inputs / 'linux-syscall-note', NOTE)
        write(self.inputs / 'fex-eac.submodules', SUBMODULES.encode())
        self.pins = self.tmp / 'pins.txt'
        self.pins.write_text(PINS_TEXT)
        self.stage = make_stage(self.tmp / 'stage')

    def run_main(self, out):
        argv = ['--in', self.inputs, '--stage', self.stage, '--tune-cpu', 'cortex-a720', '--epoch', EPOCH, '--out', out, '--pins', self.pins]
        with contextlib.redirect_stderr(io.StringIO()):
            pack_fex.main([str(x) for x in argv])

    def test_the_record_comes_from_the_pins_and_the_runtime_from_the_inputs(self):
        out = self.tmp / 'x' / 'runtime.tar.xz'
        self.run_main(out)
        record, files = fex.inspect(out.read_bytes())
        self.assertEqual((record['source']['commit'], record['source']['base_commit']), (FORK, BASE))
        self.assertEqual((record['build']['image'], record['build']['source_date_epoch']), (IMAGE, EPOCH))
        self.assertEqual(record['submodules'], SUBMODULES)
        self.assertEqual(files['licenses/External/drm-headers/Linux-syscall-note'], NOTE)
        self.run_main(self.tmp / 'y' / 'runtime.tar.xz')
        self.assertEqual(out.read_bytes(), (self.tmp / 'y' / 'runtime.tar.xz').read_bytes())

    def test_a_linux_text_that_is_not_the_pinned_file_is_refused(self):
        write(self.inputs / 'linux-gpl-2.0', GPL + b'changed')
        with self.assertRaisesRegex(SystemExit, 'not the pinned file linux-gpl-2.0'):
            self.run_main(self.tmp / 'x' / 'runtime.tar.xz')
        self.assertFalse((self.tmp / 'x').exists())

    def test_the_source_pin_must_be_a_fork_and_the_pins_must_exist(self):
        for pins, message in [(PINS_TEXT.replace(' fork-of=fex-base', ''), 'fork-of'),
                              (PINS_TEXT.replace('image sdk-arm64-llvm', 'image other'), 'no pin named sdk-arm64-llvm')]:
            self.pins.write_text(pins)
            with self.assertRaisesRegex(SystemExit, message):
                self.run_main(self.tmp / 'x' / 'runtime.tar.xz')


@unittest.skipUnless(sys.platform.startswith('linux'), 'the release scripts are POSIX shell scripts for Linux hosts')
class BuildScriptTests(TempDirTests):
    """build-fex.sh (host) and inner/fex.sh (container): what runs without Docker, a network or an aarch64 host."""
    RELEASE = ROOT / 'scripts' / 'release'

    def run_host(self, machine, **env):
        """build-fex.sh on a host whose `uname -m` is `machine` and whose `git` stops at once (nothing is fetched)."""
        stubs = {'uname': 'echo %s' % machine, 'git': 'echo "stub git: $*" >&2; exit 99'}
        for name, body in stubs.items():
            write(self.tmp / 'bin' / name, ('#!/bin/sh\n%s\n' % body).encode())
            (self.tmp / 'bin' / name).chmod(0o755)
        environ = {k: v for k, v in os.environ.items() if k != 'SFVR_FEX_EMULATED'}
        environ.update(env, PATH=str(self.tmp / 'bin') + os.pathsep + environ['PATH'])
        return subprocess.run(
            ['bash', str(self.RELEASE / 'build-fex.sh'), '--out', str(self.tmp / 'out'), '--work', str(self.tmp / 'work')],
            env=environ, capture_output=True, text=True, timeout=60)

    def test_a_host_that_is_not_aarch64_is_refused_before_any_directory_is_created(self):
        done = self.run_host('x86_64')
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn('SFVR_FEX_EMULATED=1', done.stderr)
        self.assertIn('x86_64', done.stderr)
        self.assertFalse((self.tmp / 'out').exists() or (self.tmp / 'work').exists())

    def test_the_emulation_switch_lifts_the_refusal(self):
        done = self.run_host('x86_64', SFVR_FEX_EMULATED='1')
        self.assertEqual(done.returncode, 99, done.stderr)
        self.assertIn('stub git: init', done.stderr)

    def test_an_aarch64_host_needs_no_switch(self):
        for machine in ('aarch64', 'arm64'):
            with self.subTest(machine):
                done = self.run_host(machine)
                self.assertEqual(done.returncode, 99, done.stderr)
                self.assertNotIn('SFVR_FEX_EMULATED=1', done.stderr)
                shutil.rmtree(self.tmp / 'work')

    def test_the_inner_script_needs_the_commit_time_of_the_repository(self):
        environ = {k: v for k, v in os.environ.items() if k != 'SOURCE_DATE_EPOCH'}
        done = subprocess.run(['bash', str(self.RELEASE / 'inner' / 'fex.sh')], env=environ, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn('SOURCE_DATE_EPOCH', done.stderr)

    def test_the_ci_build_initialises_the_submodules_of_the_frame_stage_script(self):
        stage = (ROOT / 'scripts' / 'build-fex-stage.sh').read_text()
        update = re.search(r'submodule update[^\n]*--[ \t]*\\\n((?:.*\\\n)*.*)', stage).group(1)
        host = (self.RELEASE / 'build-fex.sh').read_text()
        self.assertEqual(re.search(r'^SUBMODULES=\((.*)\)$', host, re.M).group(1).split(), update.replace('\\', ' ').split())

    def test_the_ci_build_uses_the_cmake_options_and_targets_of_the_frame_stage_script(self):
        stage = (ROOT / 'scripts' / 'build-fex-stage.sh').read_text()
        inner = (self.RELEASE / 'inner' / 'fex.sh').read_text()
        by_design = {'TUNE_CPU=native', 'CMAKE_C_COMPILER=clang', 'CMAKE_CXX_COMPILER=clang++'}  # a fixed CPU, the image's compilers
        options = set(re.findall(r'-D(\w+=\S+)', stage)) - by_design
        self.assertGreaterEqual(len(options), 8)
        for option in options:
            self.assertIn('-D' + option, inner)
        targets = re.search(r'--target\s+(.*?)\s+-j', stage, re.S).group(1).replace('\\', ' ').split()
        self.assertEqual(re.search(r'^TARGETS=\((.*)\)$', inner, re.M).group(1).split(), targets)
        self.assertRegex(inner, r'(?m)^DESTDIR=\$STAGE cmake --install "\$B" --component Runtime --strip$')


if __name__ == '__main__':
    unittest.main()
