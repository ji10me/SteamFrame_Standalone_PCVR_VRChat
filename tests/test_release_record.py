import hashlib
import importlib.util
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location('release_record', Path(__file__).resolve().parents[1] / 'scripts' / 'release' / 'record.py')
record = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(record)

C1, C2, C3 = 'a' * 40, 'b' * 40, 'c' * 40
IMAGE = 'registry.example/sdk@sha256:' + 'd' * 64
PINS_TEXT = '''git base %s https://example.invalid/base.git
git fork %s https://example.invalid/fork.git fork-of=base
image sdk %s linux/amd64
''' % (C1, C2, IMAGE)


def sha(data):
    return hashlib.sha256(data).hexdigest()


class RecordTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        (self.tmp / 'pins.txt').write_text(PINS_TEXT)
        self.pins = record.read_pins(self.tmp / 'pins.txt')
        (self.tmp / 'repo' / 'patches').mkdir(parents=True)
        (self.tmp / 'repo' / 'patches' / 'p1').write_bytes(b'patch one')
        patcher = mock.patch.object(record, 'REPO', self.tmp / 'repo')
        patcher.start()
        self.addCleanup(patcher.stop)

    def component(self, name, out, files, epoch='1700000000', **changes):
        """Writes the outputs below `out` and their component record; returns the directory of the records."""
        for rel in files:
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            (out / rel).write_bytes(files[rel])
        args = dict(name=name, out=str(out), builder='sdk', epoch=epoch, source=['fork'], patch=['patches/p1'], file=list(files), aux=[])
        record.component(Namespace(**{**args, **changes}), self.pins)
        return out / 'components'

    def build(self, components, out=None, **changes):
        out = out or self.tmp / 'BUILD.json'
        record.build(Namespace(**{**dict(components=str(components), source_commit=C3, epoch='1700000000', out=str(out)), **changes}))
        return out

    def test_records_are_the_same_wherever_they_are_made(self):
        made = []
        for name in ('one', 'two'):
            components = self.component('dxvk', self.tmp / name, {'dfr/a.dll': b'AAA'})
            made.append(self.build(components, self.tmp / (name + '.json')).read_bytes())
        self.assertEqual(made[0], made[1])
        self.assertNotIn(str(self.tmp), made[0].decode())

    def test_build_merges_the_components_with_their_sources_and_patches(self):
        out = self.tmp / 'out'
        self.component('dxvk', out, {'dfr/a.dll': b'A'})
        components = self.component('wine', out, {'wine/mf.dll': b'M'}, source=['base'], patch=[])
        data = json.loads(self.build(components).read_text())
        self.assertEqual(data['files'], {'payload/dfr/a.dll': sha(b'A'), 'payload/wine/mf.dll': sha(b'M')})
        self.assertEqual((data['source_commit'], data['source_date_epoch']), (C3, 1700000000))
        dxvk, wine = data['builds']['dxvk'], data['builds']['wine']
        self.assertEqual(dxvk['patches'], {'patches/p1': sha(b'patch one')})
        self.assertEqual(dxvk['sources'], [{'name': 'fork', 'repo': 'https://example.invalid/fork.git', 'commit': C2,
                                            'fork_of': {'name': 'base', 'repo': 'https://example.invalid/base.git', 'commit': C1}}])
        self.assertEqual((wine['patches'], 'fork_of' in wine['sources'][0]), ({}, False))
        self.assertEqual(dxvk['builder'], IMAGE)

    def test_a_file_that_two_components_produce_is_refused(self):
        out = self.tmp / 'out'
        self.component('one', out, {'dfr/a.dll': b'A'})
        components = self.component('two', out, {'dfr/a.dll': b'A'})
        with self.assertRaisesRegex(SystemExit, 'two components'):
            self.build(components)
        self.assertFalse((self.tmp / 'BUILD.json').exists())

    def test_components_built_with_another_epoch_are_refused(self):
        out = self.tmp / 'out'
        self.component('one', out, {'dfr/a.dll': b'A'})
        disagree = self.component('two', out, {'wine/mf.dll': b'M'}, epoch='1700000001')
        with self.assertRaisesRegex(SystemExit, 'SOURCE_DATE_EPOCH'):
            self.build(disagree)
        agree = self.component('one', self.tmp / 'other', {'dfr/a.dll': b'A'})
        with self.assertRaisesRegex(SystemExit, 'SOURCE_DATE_EPOCH'):
            self.build(agree, epoch='1700000001')

    def test_the_source_commit_must_be_a_full_commit_id(self):
        components = self.component('one', self.tmp / 'out', {'dfr/a.dll': b'A'})
        for bad in ('abc123', C3.upper(), 'v0.4.0', C3 + '0'):
            with self.subTest(bad), self.assertRaisesRegex(SystemExit, 'full commit id'):
                self.build(components, source_commit=bad)


if __name__ == '__main__':
    unittest.main()
