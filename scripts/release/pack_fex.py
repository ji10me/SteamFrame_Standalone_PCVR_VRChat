#!/usr/bin/env python3
"""Pack the FEX runtime as fex/runtime.tar.xz (format frame-fex-prebuilt-v2, checked by installer/prebuilt_fex.py).

scripts/release/inner/fex.sh runs this inside the build container, after `cmake --install --component Runtime` into a stage
directory. The archive holds the 8 binaries, ConfigTemplate.json and VERSIONS.txt of the stage, the license files of FEX and of
every dependency (an explicit list: prebuilt_fex.LICENSES), and PREBUILT.json: where the source came from (pins.txt), how it was
built and the SHA-256 of every other member. Nothing else of the stage is packed.

The bytes are a function of those inputs only: members sorted, flat, regular files, mtime = SOURCE_DATE_EPOCH, owner root,
modes 0644/0755, xz preset 6 with a CRC64 check (single-threaded).

    pack_fex.py --in DIR --stage DIR --tune-cpu CPU --epoch N --out FILE
      --in     the pinned inputs (/in): fex-eac/ (the source tree), linux-gpl-2.0, linux-syscall-note (pinned files) and
               fex-eac.submodules (`git submodule status --recursive` of the fetched tree, without the describe suffixes)
"""
import argparse
import hashlib
import io
import json
import lzma
import re
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'installer'))  # prebuilt_fex.py: the format, its checks and the member lists
sys.path.insert(0, str(HERE))
import prebuilt_fex  # noqa: E402
import record as pins_reader  # noqa: E402  (read_pins, source)

SOURCE_PIN, IMAGE_PIN = 'fex-eac', 'sdk-arm64-llvm'
DRM_HEADERS = 'External/drm-headers/include/fex-drm'
NOTICES = 'licenses/External/drm-headers/header-notices.txt'
# The two Linux license texts that FEX's drm-headers submodule does not carry: member name -> file pin (also the file name in --in)
LINUX = {'licenses/External/drm-headers/GPL-2.0': 'linux-gpl-2.0', 'licenses/External/drm-headers/Linux-syscall-note': 'linux-syscall-note'}
NOTICE = re.compile(r'copyright|SPDX-License-Identifier|permission', re.I)


def _leading_comments(text):
    """The /* ... */ comment blocks at the top of a header, up to its first line of code."""
    blocks, block = [], None
    for line in text.split('\n'):
        stripped = line.strip()
        if block is None:
            if not stripped:
                continue
            if not stripped.startswith('/*'):
                break
            block = []
        block.append(line)
        if '*/' in stripped:
            blocks.append('\n'.join(block))
            block = None
    return blocks


def header_notices(tree):
    """licenses/External/drm-headers/header-notices.txt: for every DRM uapi header of the source tree (sorted by name) the
    leading comment blocks that carry a copyright, SPDX or permission statement (the others only describe the file)."""
    entries = []
    for header in sorted((Path(tree) / DRM_HEADERS).glob('*.h')):
        blocks = [b for b in _leading_comments(header.read_bytes().decode('utf-8')) if NOTICE.search(b)]
        entries.append('===== %s/%s =====\n%s' % (DRM_HEADERS, header.name, '\n\n'.join(blocks)))
    if not entries:
        raise ValueError('no DRM headers in %s/%s' % (tree, DRM_HEADERS))
    return ('\n\n'.join(entries) + '\n').encode()


def collect_licenses(tree, linux):
    """{member name: bytes} for prebuilt_fex.LICENSES: copies of files of the source tree, the generated DRM header notices
    and the two Linux texts, passed as {member name: bytes} in `linux`."""
    licenses = {}
    for name in prebuilt_fex.LICENSES:
        if name in LINUX:
            licenses[name] = linux[name]
        elif name == NOTICES:
            licenses[name] = header_notices(tree)
        else:
            licenses[name] = (Path(tree) / name[len('licenses/'):]).read_bytes()
    return licenses


def _archive(members, epoch):
    buffer = io.BytesIO()
    with lzma.LZMAFile(buffer, 'wb', format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, preset=6) as xz, \
            tarfile.open(fileobj=xz, mode='w', format=tarfile.GNU_FORMAT) as tar:
        for name in sorted(members):
            mode, data = members[name]
            info = tarfile.TarInfo(name)
            info.type, info.size, info.mode, info.mtime = tarfile.REGTYPE, len(data), mode, epoch
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def pack(stage_dir, license_files, record, output_path):
    """Write the runtime archive to `output_path` and return the PREBUILT.json record it carries.

    stage_dir      install tree: usr/bin/*, FEXCompatTool, ConfigTemplate.json, VERSIONS.txt (the rest is not packed)
    license_files  {member name: bytes or path of the file}, exactly prebuilt_fex.LICENSES
    record         the provenance fields of PREBUILT.json: source, build, submodules, additional_header_license_sources;
                   format, architecture and files are added here, build.source_date_epoch is the mtime of the members
    The result is checked with prebuilt_fex.inspect before it is written."""
    stage = Path(stage_dir)
    members = {}
    for name in prebuilt_fex.BINARIES + prebuilt_fex.DATA:
        path = stage / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('%s is not a regular file of the stage %s' % (name, stage))
        members[name] = (0o755 if name in prebuilt_fex.BINARIES else 0o644, path.read_bytes())
    if set(license_files) != set(prebuilt_fex.LICENSES):
        raise ValueError('license files must be exactly prebuilt_fex.LICENSES (missing: %s; unexpected: %s)' % (
            sorted(set(prebuilt_fex.LICENSES) - set(license_files)), sorted(set(license_files) - set(prebuilt_fex.LICENSES))))
    for name, value in license_files.items():
        members[name] = (0o644, value if isinstance(value, bytes) else Path(value).read_bytes())
    record = dict(record, format=prebuilt_fex.FORMAT, architecture='aarch64',
                  files={name: hashlib.sha256(data).hexdigest() for name, (_, data) in sorted(members.items())})
    members[prebuilt_fex.RECORD] = (0o644, (json.dumps(record, indent=2, sort_keys=True) + '\n').encode())
    archive = _archive(members, record['build']['source_date_epoch'])
    try:
        prebuilt_fex.inspect(archive)
    except RuntimeError as error:
        raise ValueError('the archive does not pass installer/prebuilt_fex.py: %s' % error) from error
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_bytes(archive)
    return record


def prebuilt_record(pins, tune_cpu, epoch, submodules):
    """The provenance fields of PREBUILT.json: the fork and its base, the builder image, tuning and epoch, all from pins.txt."""
    for name in (SOURCE_PIN, IMAGE_PIN, *LINUX.values()):
        if name not in pins:
            raise ValueError('no pin named %s' % name)
    source = pins_reader.source(pins, SOURCE_PIN)
    if 'fork_of' not in source:
        raise ValueError('%s must be a fork-of= pin' % SOURCE_PIN)
    return {
        'source': {'repo': source['repo'], 'commit': source['commit'],
                   'base_repo': source['fork_of']['repo'], 'base_commit': source['fork_of']['commit']},
        'build': {'image': pins[IMAGE_PIN][2], 'tune_cpu': tune_cpu, 'source_date_epoch': int(epoch)},
        'submodules': submodules,
        'additional_header_license_sources': {name: {'url': pins[pin][3], 'sha256': pins[pin][2]} for name, pin in LINUX.items()},
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--in', dest='inputs', required=True, type=Path, help='the pinned inputs (see above)')
    p.add_argument('--stage', required=True, type=Path, help='install tree of `cmake --install --component Runtime`')
    p.add_argument('--tune-cpu', required=True, help='the -DTUNE_CPU the binaries were built with')
    p.add_argument('--epoch', required=True, type=int, help='SOURCE_DATE_EPOCH of the build')
    p.add_argument('--out', required=True, type=Path, help='runtime.tar.xz to write')
    p.add_argument('--pins', default=HERE / 'pins.txt', type=Path)
    args = p.parse_args(argv)
    try:
        pins = pins_reader.read_pins(args.pins)
        record = prebuilt_record(pins, args.tune_cpu, args.epoch, (args.inputs / (SOURCE_PIN + '.submodules')).read_text())
        linux = {name: (args.inputs / pin).read_bytes() for name, pin in LINUX.items()}
        for name, pin in LINUX.items():
            if hashlib.sha256(linux[name]).hexdigest() != pins[pin][2]:
                raise ValueError('%s is not the pinned file %s' % (args.inputs / pin, pin))
        record = pack(args.stage, collect_licenses(args.inputs / SOURCE_PIN, linux), record, args.out)
    except (ValueError, OSError) as error:
        raise SystemExit('pack_fex: %s' % error)
    packed = set(prebuilt_fex.BINARIES + prebuilt_fex.DATA)
    left = sorted(str(f.relative_to(args.stage)) for f in args.stage.rglob('*') if f.is_file() and f.relative_to(args.stage).as_posix() not in packed)
    print('pack_fex: %s: %d members; not packed: %s' % (args.out, len(record['files']) + 1, ' '.join(left) or '-'), file=sys.stderr)


if __name__ == '__main__':
    sys.exit(main())
