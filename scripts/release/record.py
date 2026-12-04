#!/usr/bin/env python3
"""Build records. `component` is called by the build scripts after each build, `build` merges the component records into
the payload/BUILD.json of the kit. Everything in them is a function of the pins, the commit of this repository and the build
outputs: no run id, host name, user or time, so a rebuild anywhere yields the same bytes."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
COMMIT = re.compile(r'[0-9a-f]{40}')


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def read_pins(path=HERE / 'pins.txt'):
    pins = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if parts and not parts[0].startswith('#'):
            pins[parts[1]] = parts
    return pins


def source(pins, name):
    _, _, commit, url, *extra = pins[name]
    entry = {'name': name, 'repo': url, 'commit': commit}
    for token in extra:
        if token.startswith('fork-of='):
            entry['fork_of'] = {k: v for k, v in source(pins, token[8:]).items() if k != 'fork_of'}
    return entry


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def component(args, pins=None):
    pins = pins or read_pins()
    out = Path(args.out)
    record = {
        'name': args.name,
        'files': {rel: sha256(out / rel) for rel in args.file},
        'aux': {rel: sha256(out / rel) for rel in args.aux},
        'sources': [source(pins, n) for n in args.source],
        'patches': {p: sha256(REPO / p) for p in args.patch},
        'builder': pins[args.builder][2], 'source_date_epoch': int(args.epoch),
    }
    dump(out / 'components' / (args.name + '.json'), record)


def build(args):
    files, builds, epochs = {}, {}, set()
    for path in sorted(Path(args.components).glob('*.json')):
        record = json.loads(path.read_text())
        epochs.add(record['source_date_epoch'])
        for rel, digest in record['files'].items():
            if 'payload/' + rel in files:
                raise SystemExit('payload/%s is produced by two components' % rel)
            files['payload/' + rel] = digest
        builds[record['name']] = {
            'aux': record['aux'], 'builder': record['builder'], 'files': sorted('payload/' + r for r in record['files']),
            'patches': record['patches'], 'source_date_epoch': record['source_date_epoch'], 'sources': record['sources']}
    if epochs != {int(args.epoch)}:
        raise SystemExit('components were built with different SOURCE_DATE_EPOCH values: %s' % sorted(epochs))
    if not COMMIT.fullmatch(args.source_commit):
        raise SystemExit('--source-commit must be a full commit id')
    dump(Path(args.out), {'format': 'frame-build-record-v1', 'source_commit': args.source_commit,
                          'source_date_epoch': int(args.epoch), 'files': files, 'builds': builds})


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    c = sub.add_parser('component', help='write <out>/components/<name>.json')
    c.add_argument('name')
    c.add_argument('--out', required=True, help='directory holding the outputs')
    c.add_argument('--builder', required=True, help='image pin name')
    c.add_argument('--epoch', required=True)
    c.add_argument('--source', action='append', default=[], help='git pin name')
    c.add_argument('--patch', action='append', default=[], help='patch path relative to the repository')
    c.add_argument('--file', action='append', default=[], help='output that ships in the kit, relative to --out')
    c.add_argument('--aux', action='append', default=[], help='other output (source archive), relative to --out')
    b = sub.add_parser('build', help='merge component records into BUILD.json')
    b.add_argument('--components', required=True)
    b.add_argument('--source-commit', required=True)
    b.add_argument('--epoch', required=True)
    b.add_argument('--out', required=True)
    args = p.parse_args(argv)
    {'component': component, 'build': build}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
