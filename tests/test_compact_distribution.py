import unittest

from installer.release_bundle import files


class SmallDistributionTests(unittest.TestCase):
    def test_exactly_one_installer_and_two_notice_documents(self):
        kit = {'LICENSE': b'MIT License\nCopyright (c) 2026 JITOME\n',
               'THIRD_PARTY.md': b'component overview', 'payload/sources/large.tar.xz': b'not duplicated',
               'licenses/a': b'original license A\r\n', 'licenses/b': b'original license B\n'}
        result = files(b'original exe', kit, b'original SSH license\r\n', b'original SSH notice\r\n')
        self.assertEqual(set(result), {'FrameSetup.exe', 'LICENSE.txt', 'THIRD_PARTY_LICENSES.txt'})
        self.assertEqual(result['FrameSetup.exe'], b'original exe')
        self.assertIn(kit['LICENSE'], result['LICENSE.txt'])
        for original in (kit['licenses/a'], kit['licenses/b'], b'original SSH license\r\n', b'original SSH notice\r\n'):
            self.assertIn(original, result['THIRD_PARTY_LICENSES.txt'])
        self.assertNotIn(b'not duplicated', b''.join(result.values()))

    def test_notices_say_how_the_binaries_were_built_where_the_source_is_and_how_to_verify(self):
        text = files(b'exe', {'LICENSE': b'MIT', 'THIRD_PARTY.md': b'overview'}, b'l', b'n')['THIRD_PARTY_LICENSES.txt'].decode()
        for needle in ('GitHub Actions', 'payload/BUILD.json', 'SteamFrame-PCVR-VRChat-source.tar'):
            self.assertIn(needle, text)


if __name__ == '__main__':
    unittest.main()
