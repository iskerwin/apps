import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import merge

URL = 'https://github.com/o/r/releases/download/{}/A.ipa'


def version(tag, **extra):
    return dict(version='1.0', buildVersion=tag, date='2026-01-01', size=1, downloadURL=URL.format(tag), **extra)


def upstream(*versions):
    return {'apps': [{'name': 'A', 'bundleIdentifier': 'a', 'iconURL': 'https://x/i.png', 'versions': list(versions)}]}


def release(path):
    return {'assets': [{'name': 'A.ipa', 'digest': 'sha256:abc'}]}


class MergeTests(unittest.TestCase):
    def test_adds_missing_digest_and_keeps_given_one(self):
        app = merge.pick_app(upstream(version('2'), version('1', sha256='given')), 'a', release)
        self.assertEqual([v['sha256'] for v in app['versions']], ['abc', 'given'])

    def test_deleted_package_is_left_out(self):
        app = merge.pick_app(upstream(version('2'), version('1')), 'a',
                             lambda path: None if path.endswith('/2') else release(path))
        self.assertEqual([v['buildVersion'] for v in app['versions']], ['1'])
        self.assertEqual(app['downloadURL'], URL.format('1'))

    def test_stops_without_app_or_versions(self):
        for source, read in ((None, release), ({'apps': []}, release), (upstream(), release),
                             (upstream(version('1')), lambda path: None)):
            with self.assertRaises(merge.MergeError):
                merge.pick_app(source, 'a', read)

    def test_mirror_covers_every_address_and_leaves_direct_alone(self):
        direct = merge.direct_source([merge.pick_app(upstream(version('1')), 'a', release)])
        mirror = merge.mirrored_source(direct)
        app = mirror['apps'][0]
        for url in (mirror['sourceURL'], mirror['iconURL'], app['iconURL'], app['downloadURL'],
                    app['versions'][0]['downloadURL']):
            self.assertTrue(url.startswith(merge.MIRROR + 'https://'), url)
            self.assertEqual(url.count(merge.MIRROR), 1)
        self.assertEqual(app['versions'][0]['sha256'], 'abc')
        self.assertNotEqual(mirror['identifier'], direct['identifier'])
        self.assertEqual(direct['apps'][0]['downloadURL'], URL.format('1'))


if __name__ == '__main__':
    unittest.main()
