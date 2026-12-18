#!/usr/bin/env python3
"""compare.py RELEASE_DIR REBUILD_DIR: is the release what the rebuild produced?

RELEASE_DIR is the downloaded release, REBUILD_DIR the --out of build-all.sh. The files of the release and the files in
REBUILD_DIR/release must be the same set and every one of them byte-identical (the two zips with the installer and the kit
inside, BUILD.json, the source tar, SHA256SUMS). If BUILD.json differs, the binaries whose SHA-256 differs are named.
Exit status 0 only if everything is identical."""
import json
import sys
from pathlib import Path


def digests(path):
    return json.loads(path.read_text())['files']


def compare(release, rebuild):
    release, rebuilt = Path(release), Path(rebuild) / 'release'
    ok, bad = [], []
    for name in sorted({p.name for d in (release, rebuilt) for p in d.iterdir() if p.is_file()}):
        a, b = release / name, rebuilt / name
        if not a.is_file():
            bad.append('%s: the rebuild produces it but the release does not have it' % name)
        elif not b.is_file():
            bad.append('%s: is in the release but the rebuild does not produce it' % name)
        elif a.read_bytes() != b.read_bytes():
            bad.append('%s: not byte-identical to the rebuild' % name)
            if name == 'BUILD.json':
                want, got = digests(a), digests(b)
                for path in sorted(set(want) | set(got)):
                    if want.get(path) != got.get(path):
                        bad[-1] += '\n    %s: the release has %s, the rebuild has %s' % (path, want.get(path), got.get(path))
        else:
            ok.append(name)
    return ok, bad


def main(argv):
    if len(argv) != 3 or not Path(argv[1]).is_dir() or not Path(argv[2], 'release').is_dir():
        sys.exit('usage: compare.py RELEASE_DIR REBUILD_DIR (REBUILD_DIR/release is what build-all.sh --out DIR writes)')
    ok, bad = compare(argv[1], argv[2])
    for name in ok:
        print('identical:   %s' % name)
    for line in bad:
        print('MISMATCH:    ' + line, file=sys.stderr)
    print('%d identical, %d mismatching' % (len(ok), len(bad)))
    return 1 if bad or not ok else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
