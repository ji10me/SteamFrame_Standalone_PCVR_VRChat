import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools')]
from installer import steam_codecs as codecs

LIBS = {name: ('x86_64 ' + name).encode() for name in codecs.LIBRARIES}
PINS = {name: hashlib.sha256(data).hexdigest() for name, data in LIBS.items()}


def package(members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, value in members.items():
            if isinstance(value, zipfile.ZipInfo):
                archive.writestr(value, 'libavcodec.so.58')
            else:
                archive.writestr(name, value)
    return stream.getvalue()


class SteamCodecs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.target = Path(self.tmp.name) / 'proton/files/lib/x86_64-linux-gnu'
        self.target.mkdir(parents=True)
        self.work = Path(self.tmp.name) / 'work'
        self.work.mkdir()
        self.events = []
        self.members = {'ubuntu12_64/' + n: d for n, d in LIBS.items()}
        self.members['ubuntu12_64/libavcodec.so.62'] = b'newer ABI, not used by Proton'
        self.members['ubuntu12_32/libavcodec.so.58'] = b'i386'
        pin = patch.object(codecs, 'LIBRARIES', PINS)
        pin.start()
        self.addCleanup(pin.stop)

    def serve(self, data, manifest_digest=None, manifest_size=None):
        name = 'bins_codecs_steamrt64.zip.0123abcd'
        manifest = ('"steamrt64"\n{\n "version" "1"\n "bins_codecs_steamrt64"\n {\n'
                    f'  "file" "{name}"\n  "size" "{manifest_size or len(data)}"\n'
                    f'  "sha2" "{manifest_digest or hashlib.sha256(data).hexdigest()}"\n }}\n}}\n')
        responses = {codecs.CDN + codecs.MANIFEST: manifest.encode(), codecs.CDN + name: data}
        self.requested = []

        def fetch(url, limit):
            self.requested.append(url)
            return responses[url]
        return fetch

    def install(self, fetch):
        return codecs.install(self.target, self.work, lambda *event: self.events.append(event), fetch)

    def warnings(self):
        return [message for stage, message in self.events if stage == 'warning']

    def test_installs_only_the_pinned_x86_64_libraries(self):
        written = self.install(self.serve(package(self.members)))
        self.assertEqual(sorted(p.name for p in written), sorted(LIBS))
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), sorted(LIBS))
        for name, data in LIBS.items():
            self.assertEqual((self.target / name).read_bytes(), data)
        self.assertEqual(self.warnings(), [])
        self.assertTrue(all(url.startswith('https://client-update.steamstatic.com/') for url in self.requested))

    def test_changed_library_writes_nothing_and_warns(self):
        self.members['ubuntu12_64/libavutil.so.56'] = b'updated by Valve'
        self.assertEqual(self.install(self.serve(package(self.members))), [])
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertIn('libavutil.so.56', self.warnings()[0])

    def test_download_not_matching_the_manifest_writes_nothing(self):
        self.assertEqual(self.install(self.serve(package(self.members), manifest_digest='0' * 64)), [])
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual(len(self.warnings()), 1)

    def test_oversized_package_is_not_downloaded(self):
        fetch = self.serve(package(self.members), manifest_size=codecs.MAX_PACKAGE + 1)
        self.assertEqual(self.install(fetch), [])
        self.assertEqual(self.requested, [codecs.CDN + codecs.MANIFEST])

    def test_symlink_member_is_refused(self):
        link = zipfile.ZipInfo('ubuntu12_64/libavcodec.so.58')
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        self.members['ubuntu12_64/libavcodec.so.58'] = link
        self.assertEqual(self.install(self.serve(package(self.members))), [])
        self.assertEqual(list(self.target.iterdir()), [])

    def test_partial_write_is_removed(self):
        original = Path.open
        def open_file(path, mode='r', *args, **kwargs):
            stream = original(path, mode, *args, **kwargs)
            if mode == 'xb' and path.name == 'libavfilter.so.7':
                stream.write(b'partial')
                def fail(data):
                    raise OSError('disk full')
                stream.write = fail
            return stream

        with patch.object(Path, 'open', open_file):
            self.assertEqual(self.install(self.serve(package(self.members))), [])
        self.assertEqual(list(self.target.iterdir()), [])

    def test_missing_library_writes_nothing(self):
        del self.members['ubuntu12_64/libvpx.so.6']
        self.assertEqual(self.install(self.serve(package(self.members))), [])
        self.assertEqual(list(self.target.iterdir()), [])

    def test_offline_install_continues_with_a_warning(self):
        def offline(url, limit):
            raise urllib.error.URLError('no route')
        self.assertEqual(self.install(offline), [])
        self.assertEqual(len(self.warnings()), 1)

    def test_proton_shipping_its_own_ffmpeg_is_left_alone(self):
        (self.target / 'libavcodec.so.58').write_bytes(b'from Proton')
        fetch = self.serve(package(self.members))
        self.assertEqual(self.install(fetch), [])
        self.assertEqual(self.requested, [])
        self.assertEqual((self.target / 'libavcodec.so.58').read_bytes(), b'from Proton')


if __name__ == '__main__':
    unittest.main()
