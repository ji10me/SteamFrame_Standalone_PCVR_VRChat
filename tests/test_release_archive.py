import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ARCHIVE = Path(__file__).resolve().parents[1] / 'scripts' / 'release' / 'inner' / 'archive.sh'
EPOCH = 1_700_000_000


def gnu_tar_and_xz():
    try:
        return 'GNU tar' in subprocess.run(['tar', '--version'], capture_output=True, text=True).stdout and shutil.which('xz') is not None
    except OSError:
        return False


@unittest.skipUnless(gnu_tar_and_xz(), 'needs GNU tar and xz')
class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def tree(self, name, order, mtime):
        root = self.tmp / name
        for rel, mode in order:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('content of %s\n' % rel)
            path.chmod(mode)
            os.utime(path, (mtime, mtime))
        return root

    def run_archive(self, src, dst, *, prefix='', kind=None, epoch=str(EPOCH)):
        env = {'PATH': os.environ['PATH'], 'SRC': str(src), 'DST': str(dst), 'PREFIX': prefix}
        if kind:
            env['KIND'] = kind
        if epoch is not None:
            env['SOURCE_DATE_EPOCH'] = epoch
        return subprocess.run(['bash', str(ARCHIVE)], capture_output=True, text=True, env=env)

    FILES = [('z.txt', 0o644), ('a/b.txt', 0o755), ('a/a.txt', 0o600), ('m/n/o.txt', 0o644)]

    def test_members_are_sorted_prefixed_and_normalized(self):
        src = self.tree('src', self.FILES, mtime=1_500_000_000)
        out = self.tmp / 'out.tar.xz'
        done = self.run_archive(src, out, prefix='pkg')
        self.assertEqual(done.returncode, 0, done.stderr)
        with tarfile.open(out, 'r:xz') as tar:
            members = tar.getmembers()
        names = [m.name.rstrip('/') for m in members]
        self.assertEqual(names, sorted(names))
        self.assertEqual(names[0], '.')  # GNU tar does not rename the root entry
        self.assertIn('pkg/a/a.txt', names)
        self.assertTrue(all(n.startswith('pkg/') for n in names[1:]))
        for m in members:
            self.assertEqual((m.uid, m.gid, m.uname, m.gname, m.mtime), (0, 0, '', '', EPOCH), m.name)

    def test_same_files_give_the_same_bytes_whatever_the_creation_order_and_times(self):
        first, second = self.tmp / 'one.tar.xz', self.tmp / 'two.tar.xz'
        self.run_archive(self.tree('one', self.FILES, mtime=1_500_000_000), first, prefix='pkg')
        self.run_archive(self.tree('two', list(reversed(self.FILES)), mtime=1_600_000_000), second, prefix='pkg')
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertGreater(first.stat().st_size, 0)

    def test_the_clock_is_never_used(self):
        out = self.tmp / 'out.tar.xz'
        done = self.run_archive(self.tree('src', self.FILES, 1_500_000_000), out, epoch=None)
        self.assertEqual(done.returncode, 1)
        self.assertIn('SOURCE_DATE_EPOCH', done.stderr)
        self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
