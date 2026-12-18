import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parents[1] / 'scripts' / 'release' / 'check-pins.sh'
GIT_ENV = {
    **os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 'Dev', 'GIT_AUTHOR_EMAIL': 'dev@example.invalid',
    'GIT_COMMITTER_NAME': 'Dev', 'GIT_COMMITTER_EMAIL': 'dev@example.invalid',
    'GIT_AUTHOR_DATE': '2026-01-01T00:00:00+00:00', 'GIT_COMMITTER_DATE': '2026-01-01T00:00:00+00:00'}


class PinFormatTest(unittest.TestCase):
    def check(self, text=None):
        with tempfile.TemporaryDirectory() as tmp:
            args = [] if text is None else [str(Path(tmp, 'pins.txt'))]
            if text is not None:
                Path(args[0]).write_text(text)
            return subprocess.run(['bash', str(CHECK), '--offline', *args], capture_output=True, text=True)

    def test_the_repository_pins_pass(self):
        done = self.check()
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_pin_that_could_move_or_has_no_claim_is_refused(self):
        c, d, i = 'a' * 40, 'b' * 64, 'r.example/x@sha256:' + 'c' * 64
        good = ('git a %s https://h/a.git on=refs/heads/main\ngit b %s https://h/b.git fork-of=a\ngit p %s https://h/p.git valve=a:path\n'
                'file f %s https://h/f\nimage i %s linux/amd64\nvalue v cortex-a720\n') % (c, c, c, d, i)
        self.assertEqual(self.check(good).returncode, 0)
        cases = {
            'a tag instead of a commit': good.replace('git a ' + c, 'git a v1.0'),
            'a short commit': good.replace('git a ' + c, 'git a ' + c[:12]),
            'a URL that is not https': good.replace('https://h/a.git', 'http://h/a.git'),
            'a file pinned by SHA-1': good.replace(d, d[:40]),
            'an image pinned by tag': good.replace('@sha256:' + 'c' * 64, ':latest'),
            'an unknown kind': good + 'tar t %s https://h/t\n' % d,
            'a duplicate name': good + 'file a %s https://h/f\n' % d,
            'a git pin without a claim': good + 'git z %s https://h/z.git\n' % c,
            'a fork of a pin that is not official itself': good + 'git z %s https://h/z.git fork-of=b\n' % c,
            'a fork of a pin that does not exist': good.replace('fork-of=a', 'fork-of=zzz'),
            'valve= naming a file pin': good.replace('valve=a:path', 'valve=f:path'),
            'on= something that is not a branch or tag': good.replace('on=refs/heads/main', 'on=refs/pull/1/head'),
            'a value that is not a plain setting': good.replace('cortex-a720', 'Cortex_A720'),
        }
        for label, text in cases.items():
            with self.subTest(label):
                done = self.check(text)
                self.assertNotEqual(done.returncode, 0, done.stderr)
                self.assertIn('check-pins:', done.stderr)


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()


def commit(repo, message, files=(), gitlink=None):
    for name, data in files:
        Path(repo, name).write_text(data)
        git(repo, 'add', '--', name)
    if gitlink:
        git(repo, 'update-index', '--add', '--cacheinfo', '160000,%s,%s' % (gitlink[1], gitlink[0]))
    git(repo, 'commit', '-q', '--allow-empty', '-m', message)
    return git(repo, 'rev-parse', 'HEAD')


class ForkChecksTest(unittest.TestCase):
    """The online claims of check-pins.sh, against local repositories that stand in for the official project and its forks."""
    SUB1, SUB2 = '1' * 40, '2' * 40
    MODULES = '[submodule "sub"]\n\tpath = sub\n\turl = https://example.invalid/sub.git\n'

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='check-pins-')).resolve()
        cls.official = cls.tmp / 'official'
        git(cls.tmp, 'init', '-q', '-b', 'main', str(cls.official))
        cls.root = commit(cls.official, 'root', [('README', 'readme\n')])
        cls.base = commit(cls.official, 'base', [('.gitmodules', cls.MODULES)], gitlink=('sub', cls.SUB1))
        cls.later = commit(cls.official, 'official later', [('a.txt', 'one\n')])
        git(cls.official, 'checkout', '-q', '-b', 'side', cls.base)
        cls.side = commit(cls.official, 'only on a side branch', [('side.txt', 's\n')])
        git(cls.official, 'checkout', '-q', 'main')
        cls.forks = {}
        for name, start, files, gitlink in (
                ('good', cls.later, [('tools.txt', 'added\n')], None),
                ('gitlink', cls.later, [], ('sub', cls.SUB2)),
                ('new-gitlink', cls.later, [], ('sub2', cls.SUB1)),
                ('gitmodules', cls.later, [('.gitmodules', cls.MODULES.replace('example.invalid', 'evil.invalid'))], None),
                ('diverged', cls.root, [('x', 'x\n')], None)):
            repo = cls.tmp / name
            git(cls.tmp, 'clone', '-q', '--no-checkout', str(cls.official), str(repo))
            git(repo, 'checkout', '-q', '-b', 'fork', start)
            cls.forks[name] = commit(repo, 'fork change', files, gitlink)
        for repo in (cls.official, *(cls.tmp / name for name in cls.forks)):
            git(repo, 'config', 'uploadpack.allowFilter', 'true')
            git(repo, 'config', 'uploadpack.allowAnySHA1InWant', 'true')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def check(self, fork, base=None):
        pins = ('git base %s https://example.invalid/official.git on=refs/heads/main\n'
                'git fork %s https://example.invalid/fork.git fork-of=base\n') % (base or self.base, self.forks[fork])
        redirect = {'GIT_CONFIG_COUNT': '2', 'GIT_CONFIG_KEY_0': 'url.%s.insteadOf' % self.official,
                    'GIT_CONFIG_VALUE_0': 'https://example.invalid/official.git', 'GIT_CONFIG_KEY_1': 'url.%s.insteadOf' % (self.tmp / fork),
                    'GIT_CONFIG_VALUE_1': 'https://example.invalid/fork.git'}
        with tempfile.TemporaryDirectory(dir=self.tmp) as work:
            Path(work, 'pins.txt').write_text(pins)
            return subprocess.run(['bash', str(CHECK), str(Path(work, 'pins.txt'))], capture_output=True, text=True, env={**GIT_ENV, **redirect})

    def test_a_fork_that_descends_from_its_official_base_passes(self):
        done = self.check('good')
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_fork_that_does_not_descend_from_its_base_is_refused(self):
        done = self.check('diverged')
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn('does not descend from its base', done.stderr)

    def test_a_fork_that_changes_a_submodule_or_gitmodules_is_refused(self):
        for name in ('gitlink', 'new-gitlink', 'gitmodules'):
            with self.subTest(name):
                done = self.check(name)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn('changes a submodule or .gitmodules', done.stderr)

    def test_a_base_that_is_not_on_the_official_branch_is_refused(self):
        done = self.check('good', base=self.side)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn('is not on refs/heads/main', done.stderr)


if __name__ == '__main__':
    unittest.main()
