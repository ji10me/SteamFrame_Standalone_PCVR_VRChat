"""Verify the CI-built ARM64 FEX runtime (fex/runtime.tar.xz, format v2) before writing a private stage.

The archive is built by scripts/release/pack_fex.py. Nothing about its bytes is pinned here: the kit that carries this module
is itself covered by the digest the EXE embeds and by MANIFEST.json. This module checks that the archive is what pack_fex.py
writes: flat regular files only, every member hashed in PREBUILT.json, ARM64 ELF binaries, all dependency licenses present.
"""
import hashlib
import io
import json
import lzma
from pathlib import Path, PurePosixPath
import tarfile

FORMAT='frame-fex-prebuilt-v2'
BINARIES=tuple('usr/bin/'+n for n in ['FEX','FEXBash','FEXGetConfig','FEXOfflineCompiler','FEXServer','FEXServerManager','FEXpidof'])+('FEXCompatTool',)
DATA=('ConfigTemplate.json','VERSIONS.txt')
# The licenses of FEX and of every dependency compiled into the binaries. The paths below licenses/ are those of the source
# tree, except the three DRM-header files (pack_fex.py generates the notices and takes the two Linux texts from pinned files).
LICENSES=tuple('licenses/'+n for n in [
    'External/cephes/LICENSE','External/drm-headers/GPL-2.0','External/drm-headers/Linux-syscall-note',
    'External/drm-headers/header-notices.txt','External/fmt/LICENSE','External/fmt/doc/LICENSE-exception',
    'External/jemalloc_glibc/COPYING','External/range-v3/LICENSE.txt','External/rpmalloc/LICENSE',
    'External/tiny-json/LICENSE','External/unordered_dense/LICENSE','External/xxhash/LICENSE',
    'External/xxhash/cli/COPYING','External/xxhash/tests/bench/LICENSE','External/xxhash/tests/collisions/LICENSE',
    'FEXCore/LICENSE','LICENSE','Source/Common/cpp-optparse/LICENSE'])
REQUIRED=set(BINARIES)|set(DATA)|set(LICENSES)
RECORD='PREBUILT.json'
MAX_MEMBERS,MAX_BYTES=512,32*1024**2


def inspect(data):
    """Check the archive bytes; returns (the parsed PREBUILT.json, {member name: bytes}) including PREBUILT.json itself."""
    files={};total=0
    try:
        with tarfile.open(fileobj=io.BytesIO(data),mode='r:xz') as archive:
            for member in archive:
                p=PurePosixPath(member.name)
                if (not member.isfile() or p.is_absolute() or '..' in p.parts or '\\' in member.name or
                    ':' in member.name or member.name in files or len(files)>=MAX_MEMBERS):
                    raise RuntimeError('同梱FEXに予期しないファイルがあります。 / The bundled FEX archive contains an unexpected file.')
                total+=member.size
                if member.size<0 or total>MAX_BYTES:raise RuntimeError('同梱FEXのサイズが上限を超えています。 / The bundled FEX archive is larger than the allowed size.')
                files[member.name]=archive.extractfile(member).read()
    except (tarfile.TarError,lzma.LZMAError,EOFError,OSError) as error:
        raise RuntimeError('同梱FEXを展開できません。 / The bundled FEX archive cannot be unpacked.') from error
    if RECORD not in files:raise RuntimeError('同梱FEXの来歴情報がありません。 / The bundled FEX archive has no provenance record (PREBUILT.json).')
    try:record=json.loads(files[RECORD])
    except ValueError as error:raise RuntimeError('同梱FEXの来歴情報を読めません。 / The provenance record (PREBUILT.json) of the bundled FEX cannot be read.') from error
    if not isinstance(record,dict) or record.get('format')!=FORMAT or record.get('architecture')!='aarch64':
        raise RuntimeError('同梱FEXの形式またはアーキテクチャーが想定と異なります。 / The format or the architecture of the bundled FEX is not the expected one.')
    hashes=record.get('files')
    if not isinstance(hashes,dict) or set(files)!=(set(hashes)|{RECORD}) or not REQUIRED<=set(hashes):
        raise RuntimeError('同梱FEXの構成ファイルが一致しません。 / The files of the bundled FEX do not match its hash table, or a required file or license is missing.')
    for name,digest in hashes.items():
        if name not in REQUIRED:raise RuntimeError('同梱FEXに不要なファイルがあります。 / The bundled FEX archive contains a file that does not belong in it.')
        if hashlib.sha256(files[name]).hexdigest()!=digest:raise RuntimeError('同梱FEXの部品ハッシュが一致しません。 / A file of the bundled FEX does not match its recorded SHA-256.')
    for name in BINARIES:
        head=files[name][:20]
        if len(head)<20 or head[:6]!=b'\x7fELF\x02\x01' or head[18:20]!=b'\xb7\x00':
            raise RuntimeError('同梱FEXがARM64 ELF実行ファイルではありません。 / A binary of the bundled FEX is not an ARM64 ELF executable.')
    return record,files


def unpack(archive,destination):
    record,files=inspect(Path(archive).read_bytes())
    destination=Path(destination)
    destination.mkdir(mode=0o700,parents=True,exist_ok=False)
    for name,data in files.items():
        p=destination/name;p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with p.open('xb') as out:out.write(data)
        p.chmod(0o700 if name in BINARIES else 0o600)
    return destination
