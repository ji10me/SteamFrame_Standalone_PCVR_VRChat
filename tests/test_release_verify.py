import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

REL = Path(__file__).resolve().parents[1] / 'scripts' / 'release'
TAG = 'v9.9.9-test'
ZIP = 'SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip'

# Stands in for gh. STUB_GH_FAIL_ON=<file name>: attesting that file fails with STUB_GH_ERROR. Every call is appended to STUB_GH_LOG.
GH = '''#!/usr/bin/env bash
echo "gh $*" >>"$STUB_GH_LOG"
if [ "$1" = attestation ] && [ "${3##*/}" = "${STUB_GH_FAIL_ON:-}" ]; then echo "$STUB_GH_ERROR" >&2; exit 1; fi
'''
WRONG_TAG = 'Error: expected SourceRepositoryRef to be refs/tags/%s, got refs/tags/v1.0' % TAG


def git(directory, *args):
    subprocess.run(['git', '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false',
                    '-C', str(directory), *args], check=True, capture_output=True)


class VerifyTest(unittest.TestCase):
    """verify.sh up to the attestation checks, with a gh that answers as the test says (the rebuild needs Docker: not run here)"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        # a checkout of its own: verify.sh wants a clean tree, whatever state this repository is in
        self.checkout = tmp / 'checkout'
        (self.checkout / 'scripts' / 'release').mkdir(parents=True)
        for name in ('verify.sh', 'lib.sh'):
            shutil.copy(REL / name, self.checkout / 'scripts' / 'release' / name)
        git(self.checkout, 'init', '-q')
        git(self.checkout, 'add', '-A')
        git(self.checkout, 'commit', '-q', '-m', 'release scripts')
        self.commit = subprocess.run(['git', '-C', str(self.checkout), 'rev-parse', 'HEAD'], check=True, capture_output=True,
                                     text=True).stdout.strip()

        self.release = tmp / 'release'
        self.release.mkdir()
        (self.release / 'frame-payload.zip').write_bytes(b'kit')
        with zipfile.ZipFile(self.release / ZIP, 'w') as windows:
            windows.writestr('FrameSetup.exe', b'exe')
        (self.release / 'SHA256SUMS').write_text(''.join(
            '%s  %s\n' % (hashlib.sha256((self.release / name).read_bytes()).hexdigest(), name) for name in ('frame-payload.zip', ZIP)))

        self.bin, self.log, self.work = tmp / 'bin', tmp / 'gh.log', tmp / 'work'
        self.bin.mkdir()
        for name, text in (('gh', GH), ('docker', '#!/bin/sh\nexit 0\n')):
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)

    def verify(self, *args, **env):
        env = {**os.environ, 'PATH': str(self.bin) + os.pathsep + os.environ['PATH'], 'STUB_GH_LOG': str(self.log), **env}
        return subprocess.run(['bash', str(self.checkout / 'scripts' / 'release' / 'verify.sh'), '--release-dir', str(self.release),
                               '--work', str(self.work), *args, TAG], capture_output=True, text=True, env=env)

    def gh_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def attested(self, done):
        return sorted(line.split(': ', 1)[1] for line in done.stdout.splitlines() if line.startswith('attested: '))

    def test_every_release_file_and_the_exe_in_the_zip_is_attested(self):
        done = self.verify('--repo', 'someone/fork')
        self.assertEqual(self.attested(done), sorted(['FrameSetup.exe', 'SHA256SUMS', 'frame-payload.zip', ZIP]))

    def test_each_attestation_is_pinned_to_the_repository_workflow_tag_and_commit(self):
        self.verify('--repo', 'someone/fork')
        want = ('gh attestation verify %s -R someone/fork --signer-workflow someone/fork/.github/workflows/release.yml '
                '--source-ref refs/tags/%s --source-digest %s') % (self.release / 'frame-payload.zip', TAG, self.commit)
        self.assertIn(want, self.gh_calls())

    def test_the_first_file_without_an_attestation_stops_it(self):
        done = self.verify(STUB_GH_FAIL_ON=ZIP, STUB_GH_ERROR=WRONG_TAG)
        self.assertEqual(done.returncode, 1)
        self.assertIn('attested: SHA256SUMS', done.stdout)
        self.assertNotIn('attested: frame-payload.zip', done.stdout)  # sorted after the zip: never reached
        self.assertIn(WRONG_TAG, done.stderr)  # gh's own message is shown
        self.assertIn('no valid attestation for ' + ZIP, done.stderr)


if __name__ == '__main__':
    unittest.main()
