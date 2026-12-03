"""The kit of the CI-built release: build-record cross-check, assembly up to the EXE compile, and verification on the Frame."""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from installer import build_windows as bw  # noqa: E402
from installer import frame_setup as setup  # noqa: E402
from installer import prebuilt_fex  # noqa: E402
from installer import verify_release as vr  # noqa: E402


def load(name, relative):
    saved = list(sys.path)  # pack_fex.py puts installer/ and scripts/release/ on sys.path while it is imported
    try:
        spec = importlib.util.spec_from_file_location(name, ROOT / relative)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path[:] = saved


record_py = load('kit_test_record', 'scripts/release/record.py')
pack_fex = load('kit_test_pack_fex', 'scripts/release/pack_fex.py')

EPOCH = 1_700_000_000
COMMIT = 'c' * 40
PINS = '''# synthetic pins
git up %s https://example.invalid/up.git
git fork %s https://example.invalid/fork.git fork-of=up
git fexbase %s https://example.invalid/fexbase.git
git fexfork %s https://example.invalid/fexfork.git fork-of=fexbase
image amd registry.example/sdk/amd@sha256:%s linux/amd64
image arm registry.example/sdk/arm@sha256:%s linux/arm64
''' % ('1' * 40, '2' * 40, '3' * 40, '4' * 40, '5' * 64, '6' * 64)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def make_fex(output):
    """A small but complete fex/runtime.tar.xz (format v2), written by the producer that CI uses."""
    stage = output.parent / 'stage'
    head = bytearray(64)
    head[:6], head[18:20] = b'\x7fELF\x02\x01', b'\xb7\x00'
    for name in prebuilt_fex.BINARIES:
        write(stage / name, bytes(head) + name.encode())
    write(stage / 'ConfigTemplate.json', b'{"Config": {}}\n')
    write(stage / 'VERSIONS.txt', b'FEX fixture\n')
    provenance = {
        'source': {'repo': 'https://example.invalid/fexfork.git', 'commit': '4' * 40,
                   'base_repo': 'https://example.invalid/fexbase.git', 'base_commit': '3' * 40},
        'build': {'image': 'registry.example/sdk/arm@sha256:' + '6' * 64, 'tune_cpu': 'cortex-a720', 'source_date_epoch': EPOCH},
        'submodules': ' ' + 'd' * 40 + ' External/fmt\n', 'additional_header_license_sources': {}}
    pack_fex.pack(stage, {name: ('license text of %s\n' % name).encode() for name in prebuilt_fex.LICENSES}, provenance, output)
    shutil.rmtree(stage)


PATCHES = {
    'wine-mf': ['patches/wine-mf-audio-rate-resume/rate-resume.patch'],
    'gstreamer': ['patches/gstreamer-iris-drain-restart/frame-iris-compat.patch',
                  'patches/gstreamer-iris-drain-restart/lifecycle-errors.patch'],
}


def make_build_record(assets, root):
    """BUILD.json as the release scripts write it (scripts/release/record.py), from synthetic pins and the real in-repo patches."""
    pins_file = root / 'pins.txt'
    pins_file.write_text(PINS)
    pins = record_py.read_pins(pins_file)

    def component(name, builder, sources, files, patches=()):
        record_py.component(argparse.Namespace(name=name, out=assets, builder=builder, epoch=str(EPOCH), source=sources,
                                               patch=list(patches), file=files, aux=[]), pins)

    component('dxvk', 'amd', ['fork'], ['dfr/d3d11.dll', 'dfr/dxgi.dll'])
    component('wine-mf', 'amd', ['up'], ['wine/mf.dll'], PATCHES['wine-mf'])
    component('gstreamer', 'amd', ['up'], ['video/libgstvideo4linux2.so'], PATCHES['gstreamer'])
    component('fex', 'arm', ['fexfork'], ['fex/runtime.tar.xz'])
    out = root / 'BUILD.json'
    record_py.build(argparse.Namespace(components=assets / 'components', source_commit=COMMIT, epoch=str(EPOCH), out=out))
    return out


class KitFixture(unittest.TestCase):
    """Tiny fake assets, a real build record for them, a fake llvm-mingw tree and a fake OpenVR checkout."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.assets = self.root / 'assets'
        for name in bw.BINARIES:
            if name != 'fex/runtime.tar.xz':
                write(self.assets / name, ('binary ' + name).encode())
        make_fex(self.assets / 'fex/runtime.tar.xz')
        self.record = make_build_record(self.assets, self.root)
        write(self.root / 'llvm-mingw/LICENSE.TXT', b'LLVM license')
        for name in ('COPYING', 'COPYING.MinGW-w64.txt'):
            write(self.root / 'llvm-mingw/x86_64-w64-mingw32/share/mingw32' / name, name.encode())
        self.toolchain = self.root / 'llvm-mingw/bin'
        self.toolchain.mkdir()
        write(self.root / 'openvr/openvr.h', b'// openvr.h fixture\n')
        write(self.root / 'openvr/LICENSE', b'OpenVR license')
        self.openvr = self.root / 'openvr'

    def assemble(self):
        return bw.assemble_kit(self.assets, self.openvr, self.toolchain, self.record)

    def edit_record(self, change):
        data = json.loads(self.record.read_text())
        change(data)
        self.record.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


class BuildRecordTests(KitFixture):
    def test_matching_record_is_embedded_byte_identical(self):
        kit = self.assemble()
        self.assertEqual(kit['payload/BUILD.json'], self.record.read_bytes())
        files = json.loads(self.record.read_text())['files']
        self.assertEqual({n: sha(kit[n]) for n in files}, files)

    def test_binary_that_is_not_the_recorded_one_is_refused(self):
        (self.assets / 'dfr/dxgi.dll').write_bytes(b'built on somebody\'s machine')
        with self.assertRaisesRegex(ValueError, 'payload/dfr/dxgi.dll is not the binary of the build record'):
            self.assemble()

    def test_record_must_list_exactly_the_binaries(self):
        for name, change in (('leaves one out', lambda d: d['files'].pop('payload/wine/mf.dll')),
                             ('names another file', lambda d: d['files'].update({'payload/extra.bin': '0' * 64}))):
            with self.subTest(name):
                self.setUp()
                self.edit_record(change)
                with self.assertRaisesRegex(ValueError, 'exactly'):
                    self.assemble()

    def test_patch_that_differs_from_the_recorded_one_is_refused(self):
        self.edit_record(lambda d: d['builds']['wine-mf']['patches'].update({PATCHES['wine-mf'][0]: '0' * 64}))
        with self.assertRaisesRegex(ValueError, 'differs from the patch'):
            self.assemble()


class KitAssemblyTests(KitFixture):
    def test_payload_is_the_ci_binaries_their_record_and_the_patches_under_their_repository_paths(self):
        expected = {'payload/' + n for n in bw.BINARIES} | {
            'payload/BUILD.json', 'payload/sources/REBUILD.md',
            'payload/sources/patches/wine-mf-audio-rate-resume/rate-resume.patch',
            'payload/sources/patches/gstreamer-iris-drain-restart/frame-iris-compat.patch',
            'payload/sources/patches/gstreamer-iris-drain-restart/lifecycle-errors.patch'}
        kit = self.assemble()
        self.assertEqual({n for n in kit if n.startswith('payload/')}, expected)
        for name in expected:
            if '/sources/patches/' in name:
                self.assertEqual(kit[name], (ROOT / name.replace('payload/sources/', '')).read_bytes())

    def test_fex_dependency_licenses_are_mirrored(self):
        mirrored = {n[len('licenses/FEX/'):] for n in self.assemble() if n.startswith('licenses/FEX/')}
        self.assertEqual(mirrored, {n[len('licenses/'):] for n in prebuilt_fex.LICENSES})

    def test_gaze_bridge_uses_the_directory_of_this_installer(self):
        bridge = self.assemble()['support/gaze/frame_gaze_bridge.cpp']
        self.assertIn(b'/.local/share/frame-pcvr-easy/gaze', bridge)
        self.assertNotIn(b'/.local/share/frame-pcvr/gaze', bridge)

    def test_assembled_kit_passes_verify_kit_and_a_changed_binary_does_not(self):
        kit = self.assemble()
        kit['MANIFEST.json'] = (json.dumps(bw.make_manifest(kit), indent=2) + '\n').encode()
        directory = self.root / 'frame-kit'
        for name, data in kit.items():
            write(directory / name, data)
        manifest = setup.verify_kit(directory)
        self.assertEqual(manifest['files']['payload/BUILD.json'], sha(self.record.read_bytes()))
        self.assertEqual(set(manifest['files']), set(kit) - {'MANIFEST.json'})
        (directory / 'payload/dfr/d3d11.dll').write_bytes(b'x')
        with self.assertRaises(RuntimeError):
            setup.verify_kit(directory)

    def test_private_development_markers_are_refused_in_own_files_only(self):
        for marker in (b'/Users/', b'/home/steamos/', b'192.168.1.', b'PRIVATE KEY-----', b'github_pat_'):
            with self.assertRaisesRegex(ValueError, 'Private development marker in frame_setup.py'):
                bw.check_private_markers({'frame_setup.py': b'x ' + marker + b' y'})
            bw.check_private_markers({'licenses/a': marker, 'payload/BUILD.json': marker, 'support/gaze/openvr.h': marker})


class MainTests(KitFixture):
    """build_windows.main() with the compiler replaced by a recorder: everything up to, not including, the EXE compile."""

    def setUp(self):
        super().setUp()
        self.openssh = self.root / 'openssh.zip'
        with zipfile.ZipFile(self.openssh, 'w') as z:
            for _, name in bw.OPENSSH_RESOURCES:
                z.writestr('OpenSSH-Win64/' + name, ('fixture ' + name).encode())
        self.calls = []

    def run_main(self, output, epoch=str(EPOCH), openssh_sha256=None, openvr_sha256=None):
        argv = ['build_windows.py', '--assets', str(self.assets), '--toolchain', str(self.toolchain), '--openvr', str(self.openvr),
                '--openssh', str(self.openssh), '--build-record', str(self.record), '--output', str(output)]
        environment = {k: v for k, v in os.environ.items() if k != 'SOURCE_DATE_EPOCH'}
        if epoch is not None:
            environment['SOURCE_DATE_EPOCH'] = epoch

        def fake_run(command, check, env):
            self.calls.append((command, env))
            if command[0].endswith('clang++'):
                Path(command[command.index('-o') + 1]).write_bytes(b'MZ fixture executable')
            else:
                Path(command[command.index('/fo') + 1]).write_bytes(b'fixture resources')

        with mock.patch.object(sys, 'argv', argv), mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(bw.subprocess, 'run', fake_run), \
                mock.patch.object(bw, 'OPENSSH_SHA256', openssh_sha256 or sha(self.openssh.read_bytes())), \
                mock.patch.object(bw, 'OPENVR_SHA256', openvr_sha256 or sha((self.openvr / 'openvr.h').read_bytes())), \
                contextlib.redirect_stdout(io.StringIO()):
            bw.main()

    def test_writes_package_resources_and_distribution_for_the_compiler(self):
        out = self.root / 'out'
        self.run_main(out)
        self.assertEqual({p.name for p in out.iterdir()},
                         {'frame-payload.zip', 'generated_package.h', 'package.rc', 'package.res', 'FrameSetup.exe', 'LICENSE.txt',
                          'THIRD_PARTY_LICENSES.txt', 'SHA256SUMS.json', 'openssh', 'SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip',
                          'SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip.sha256'})
        self.assertEqual([Path(c[0]).name for c, _ in self.calls], ['llvm-rc', 'x86_64-w64-mingw32-clang++'])
        for _, env in self.calls:
            self.assertEqual(env['SOURCE_DATE_EPOCH'], str(EPOCH))
        kit = zipfile.ZipFile(io.BytesIO((out / 'frame-payload.zip').read_bytes()))
        self.assertEqual(kit.read('payload/BUILD.json'), self.record.read_bytes())
        kit.extractall(self.root / 'extracted')
        setup.verify_kit(self.root / 'extracted')
        distribution = zipfile.ZipFile(out / 'SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip')
        self.assertEqual(set(distribution.namelist()), {'FrameSetup.exe', 'LICENSE.txt', 'THIRD_PARTY_LICENSES.txt'})

    def test_same_inputs_give_the_same_bytes(self):
        self.run_main(self.root / 'a')
        self.run_main(self.root / 'b')
        for name in ('frame-payload.zip', 'generated_package.h', 'SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip', 'SHA256SUMS.json'):
            self.assertEqual((self.root / 'a' / name).read_bytes(), (self.root / 'b' / name).read_bytes(), name)

    def test_source_date_epoch_is_required_before_anything_is_written(self):
        for value in (None, '', 'yesterday', '-1'):
            out = self.root / ('out-%s' % value)
            with self.assertRaisesRegex(ValueError, 'SOURCE_DATE_EPOCH'):
                self.run_main(out, epoch=value)
            self.assertFalse(out.exists())
        self.assertEqual(self.calls, [])

    def test_unpinned_openssh_archive_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'OpenSSH'):
            self.run_main(self.root / 'out', openssh_sha256='0' * 64)
        self.assertFalse((self.root / 'out').exists())

    def test_changed_openvr_header_is_refused(self):
        pinned = sha((self.openvr / 'openvr.h').read_bytes())
        (self.openvr / 'openvr.h').write_bytes(b'// another header\n')
        with self.assertRaisesRegex(ValueError, 'OpenVR header changed'):
            self.run_main(self.root / 'out', openvr_sha256=pinned)
        self.assertFalse((self.root / 'out').exists())

    def test_binary_that_is_not_in_the_record_stops_the_build_before_the_compiler(self):
        (self.assets / 'video/libgstvideo4linux2.so').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'not the binary of the build record'):
            self.run_main(self.root / 'out')
        self.assertEqual(self.calls, [])
        self.assertFalse((self.root / 'out').exists())


def tiny_pe(names=(b'.text', b'.rsrc')):
    data = bytearray(0x400)
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 60, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<HHIIIHH', data, 0x84, 0x8664, len(names), 0, 0, 0, 0xF0, 0x22)
    for i, name in enumerate(names):
        struct.pack_into('<8sIIIIIIHHI', data, 0x80 + 24 + 0xF0 + i * 40, name, 0x1000, 0x1000 * (i + 1), 0x200, 0x200 * (i + 1),
                         0, 0, 0, 0, 0x60000020)
    return bytes(data)


class VerifyReleaseHelperTests(unittest.TestCase):
    def test_pe_sections_of_a_pe_and_refusal_of_anything_else(self):
        self.assertEqual(vr.pe_sections(tiny_pe()), {'.text': {'offset': 0x200, 'size': 0x200, 'address': 0x1000, 'virtual_size': 0x1000},
                                                    '.rsrc': {'offset': 0x400, 'size': 0x200, 'address': 0x2000, 'virtual_size': 0x1000}})
        with self.assertRaisesRegex(ValueError, 'Expected PE'):
            vr.pe_sections(b'MZ' + bytes(126))


class PreflightTests(unittest.TestCase):
    """`frame_setup.py check` needs the CI-built FEX in the kit, nothing else from the release pipeline."""

    def preflight(self, kit):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name)
        steam = home / 'steamapps'
        steam.mkdir()
        paths = {'home': home, 'base': home / 'easy', 'steam': steam, 'standard': steam / 'fex', 'proton': steam / 'proton', 'prefix': steam / 'prefix'}
        deps = types.SimpleNamespace(TOOLS={}, game_edition=lambda s: {'steamapps': str(s)}, edition_error=lambda e: None)
        looked_for = []

        def which(tool):
            looked_for.append(tool)
            return '/usr/bin/' + tool

        with mock.patch.object(setup, 'KIT', kit), mock.patch.object(setup, 'paths', lambda home=None: paths), \
                mock.patch.object(setup, 'game_active', lambda: False), mock.patch.object(setup, 'dependency_module', lambda: deps), \
                mock.patch.object(setup, 'options_get', lambda: 'launch options'), mock.patch.object(setup.shutil, 'which', which), \
                mock.patch.object(setup.platform, 'system', return_value='Linux'), mock.patch.object(setup.platform, 'machine', return_value='aarch64'), \
                mock.patch.object(setup.os, 'geteuid', return_value=1000):
            return setup.preflight(), looked_for

    def test_kit_without_the_prebuilt_fex_is_a_hard_error_and_nothing_is_built(self):
        with tempfile.TemporaryDirectory() as kit:
            result, looked_for = self.preflight(Path(kit))
        self.assertFalse(result['ready'])
        self.assertTrue(any('payload/fex/runtime.tar.xz' in e for e in result['errors']), result['errors'])
        for tool in ('git', 'cmake', 'ninja'):
            self.assertNotIn(tool, looked_for)

    def test_kit_with_the_prebuilt_fex_has_no_such_error_and_never_asks_for_the_build_record(self):
        with tempfile.TemporaryDirectory() as kit:
            write(Path(kit) / 'payload/fex/runtime.tar.xz', b'archive')
            write(Path(kit) / 'compatibility.json', (ROOT / 'installer/compatibility.json').read_bytes())
            result, looked_for = self.preflight(Path(kit))
        text = '\n'.join(result['errors'] + result['warnings'])
        self.assertNotIn('runtime.tar.xz', text)
        self.assertNotIn('BUILD.json', text)
        self.assertIn('FEX-Emuが確認済み版と異なります', text)  # the compatibility list is still applied
        for tool in ('git', 'cmake', 'ninja'):
            self.assertNotIn(tool, looked_for)


class HygieneTests(unittest.TestCase):
    def test_no_hash_of_a_ci_built_binary_or_commit_is_hard_coded_under_installer(self):
        allowed = {bw.OPENSSH_SHA256, bw.OPENVR_SHA256}  # the two third-party inputs that are not built here
        found = {}
        for path in sorted((ROOT / 'installer').rglob('*')):
            if not path.is_file() or path.name == 'compatibility.json' or '__pycache__' in path.parts:
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            for match in re.findall(r'(?<![0-9a-fA-F])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-fA-F])', text):
                if match not in allowed:
                    found.setdefault(path.relative_to(ROOT).as_posix(), []).append(match)
        self.assertEqual(found, {})

    def test_openssh_and_openvr_pins_are_the_ones_of_the_release_pins(self):
        pins = (ROOT / 'scripts/release/pins.txt').read_text()
        for name, digest in (('openssh', bw.OPENSSH_SHA256), ('openvr-header', bw.OPENVR_SHA256)):
            self.assertRegex(pins, r'(?m)^file\s+%s\s+%s\s' % (name, digest))


if __name__ == '__main__':
    unittest.main()
