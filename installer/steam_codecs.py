#!/usr/bin/env python3
"""Steam's x86_64 FFmpeg for the private Proton, fetched from Valve's Steam client CDN.

Proton's GStreamer libav plugin and winedmo link libavcodec.so.58 and its siblings, and
Proton expects the Steam client to provide them (it adds ubuntu12_64/video to
LD_LIBRARY_PATH). The Frame's Steam client is ARM64 and ships only ARM64 copies, which the
x86_64 Proton running under FEX cannot load. Without them AAC audio has no decoder, so
every MP4/HLS video with AAC audio fails to open.

The package is the one the x86_64 Steam client installs on every Linux PC. Only the
libraries below are taken, and only when they match the tested hashes; nothing else from
the package is written.
"""
import hashlib
import io
from pathlib import Path
import stat
import urllib.request
import zipfile

CDN = 'https://client-update.steamstatic.com/'
MANIFEST = 'steam_client_steamrt64'
PACKAGE = 'bins_codecs_steamrt64'
MEMBER_PREFIX = 'ubuntu12_64/'
LIBRARIES = {
    'libavcodec.so.58': '2f8494ad8dff5846b082441b83ae16bcd2e100eea17d5fcc18fbf13eebd6b3a0',
    'libavfilter.so.7': 'fa29c7f7b6e3f142b36e6056125a5106ecae49a533c91316c3c9c7ef63ae43f3',
    'libavformat.so.58': '44fae5df238b6c15a670faaaa01fc9b384fa8c735cd6ef2a3aa4048d883ce78b',
    'libavutil.so.56': 'abe873b05afcc2ab76f04311d2889536895e2cabf664c977edd8277c186c0dc5',
    'libvpx.so.6': '9d49a91cd03815885d998365c40088a6da6f28ddd9d83786d3d7e486f1f9cc21',
}
MAX_MANIFEST = 1 << 20
MAX_PACKAGE = 64 << 20


class CodecsUnavailable(RuntimeError):
    """Videos with AAC audio stay unplayable; the installation itself continues."""


def fetch(url, limit):
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise CodecsUnavailable('配信データが想定より大きいため使いません。')
    return data


def package_entry(manifest_path):
    from framectl import at, read_vdf
    entry = at(read_vdf(manifest_path), 'steamrt64', PACKAGE)
    name, digest, size = (at(entry, key) for key in ('file', 'sha2', 'size'))
    if (not all(isinstance(value, str) for value in (name, digest, size)) or not size.isdigit()
            or not name.startswith(PACKAGE + '.zip.') or '/' in name):
        raise CodecsUnavailable('Steamクライアントのmanifestを解釈できません。')
    if int(size) > MAX_PACKAGE:
        raise CodecsUnavailable('配信データが想定より大きいため使いません。')
    return name, digest.lower(), int(size)


def extract(package, target):
    """Check every pinned library before writing any of them."""
    chosen = {}
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        for name, digest in LIBRARIES.items():
            info = archive.getinfo(MEMBER_PREFIX + name)
            if stat.S_ISLNK(info.external_attr >> 16) or info.is_dir():
                raise CodecsUnavailable('Steamの' + name + 'が通常のファイルではありません。')
            if info.file_size > MAX_PACKAGE:
                raise CodecsUnavailable("Oversized Steam codec library")
            data = archive.read(info)
            if hashlib.sha256(data).hexdigest() != digest:
                raise CodecsUnavailable('Steamの' + name + 'が確認済み版と異なります。未検証の版は使いません。')
            chosen[name] = data
    written = []
    try:
        for name, data in chosen.items():
            path = target / name
            with path.open('xb') as stream:
                written.append(path)
                stream.write(data)
            path.chmod(0o755)
    except BaseException:
        for path in written:
            path.unlink()
        raise
    return written


def install(target, work, emit, fetch=fetch):
    """Return the written libraries; on any failure warn, write nothing and return []."""
    target = Path(target)
    if any((target / name).exists() or (target / name).is_symlink() for name in LIBRARIES):
        emit('codecs', 'ProtonにFFmpegが含まれているため、SteamのFFmpegは追加しません。')
        return []
    emit('codecs', '動画の音声用に、Steamのx86_64版FFmpegをValveのSteam配信元から取得しています。')
    try:
        manifest = Path(work) / (MANIFEST + '.vdf')
        manifest.write_bytes(fetch(CDN + MANIFEST, MAX_MANIFEST))
        name, digest, size = package_entry(manifest)
        package = fetch(CDN + name, MAX_PACKAGE)
        if len(package) != size or hashlib.sha256(package).hexdigest() != digest:
            raise CodecsUnavailable('取得した内容がSteamクライアントのmanifestと一致しません。')
        return extract(package, target)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, CodecsUnavailable) as error:
        emit('warning', 'SteamのFFmpegを導入できませんでした（' + str(error) + '）。'
             'AAC音声を含む動画は再生できません。アンインストール後の再インストールで再試行できます。')
        return []
