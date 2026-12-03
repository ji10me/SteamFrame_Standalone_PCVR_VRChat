import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('compare', Path(__file__).resolve().parents[1] / 'scripts' / 'release' / 'compare.py')
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)

BINARY = 'payload/dfr/d3d11.dll'


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build_json(digest):
    return json.dumps({'files': {BINARY: digest}}).encode()


class CompareTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.release, self.rebuild = Path(temporary.name, 'release'), Path(temporary.name, 'rebuild')
        for name, data in {'BUILD.json': build_json('a' * 64), 'frame-payload.zip': b'payload', 'source.tar': b'source'}.items():
            write(self.release / name, data)
            write(self.rebuild / 'release' / name, data)

    def run_main(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = compare.main(['compare.py', str(self.release), str(self.rebuild)])
        return status, out.getvalue(), err.getvalue()

    def test_identical_files_pass_and_each_one_is_listed(self):
        status, out, err = self.run_main()
        self.assertEqual((status, err), (0, ''))
        for name in ('BUILD.json', 'frame-payload.zip', 'source.tar'):
            self.assertIn('identical:   ' + name, out)
        self.assertIn('3 identical, 0 mismatching', out)

    def test_a_file_that_differs_is_a_mismatch(self):
        write(self.rebuild / 'release' / 'frame-payload.zip', b'other')
        status, out, err = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn('MISMATCH:    frame-payload.zip: not byte-identical to the rebuild', err)
        self.assertIn('2 identical, 1 mismatching', out)

    def test_a_different_build_json_names_the_binary_that_differs(self):
        write(self.rebuild / 'release' / 'BUILD.json', build_json('b' * 64))
        _, bad = compare.compare(self.release, self.rebuild)
        self.assertEqual(len(bad), 1)
        self.assertIn('%s: the release has %s, the rebuild has %s' % (BINARY, 'a' * 64, 'b' * 64), bad[0])

    def test_a_file_that_only_one_side_has_is_a_mismatch(self):
        write(self.release / 'only-in-release', b'x')
        write(self.rebuild / 'release' / 'only-in-rebuild', b'x')
        _, bad = compare.compare(self.release, self.rebuild)
        self.assertEqual(sorted(bad), ['only-in-rebuild: the rebuild produces it but the release does not have it',
                                       'only-in-release: is in the release but the rebuild does not produce it'])

    def test_comparing_nothing_is_not_a_pass(self):
        for directory in (self.release, self.rebuild / 'release'):
            shutil.rmtree(directory)
            directory.mkdir()
        self.assertEqual(self.run_main()[0], 1)

    def test_a_rebuild_that_was_not_packaged_is_refused(self):
        shutil.rmtree(self.rebuild / 'release')
        with self.assertRaisesRegex(SystemExit, 'usage'):
            self.run_main()


if __name__ == '__main__':
    unittest.main()
