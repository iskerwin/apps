import os
import sys
import json
import tempfile
from unittest.mock import patch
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
    return {'assets': [{'name': 'A.ipa', 'digest': 'sha256:' + 'a' * 64}]}


class MergeTests(unittest.TestCase):
    def test_adds_missing_digest_and_keeps_given_one(self):
        app = merge.pick_app(upstream(version('2'), version('1', sha256='b' * 64)), 'a', release)
        self.assertEqual([v['sha256'] for v in app['versions']], ['a' * 64, 'b' * 64])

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
        self.assertEqual(app['versions'][0]['sha256'], 'a' * 64)
        self.assertNotEqual(mirror['identifier'], direct['identifier'])
        self.assertEqual(direct['apps'][0]['downloadURL'], URL.format('1'))


class ReleaseBoundary(unittest.TestCase):
    def test_invalid_digest(self):
        for value in ('not-a-digest', 'f' * 63, 'g' * 64):
            with self.assertRaises(merge.MergeError):
                merge.pick_app(upstream(version('1',sha256=value)), 'a', release)

    def test_duplicate_build(self):
        with self.assertRaises(merge.MergeError):
            merge.pick_app(upstream(version('1',sha256='a'*64),version('1',sha256='b'*64)), 'a', release)

    def test_duplicate_app(self):
        source = upstream(version('1',sha256='a'*64))
        source['apps'] *= 2
        with self.assertRaises(merge.MergeError):
            merge.pick_app(source,'a',release)

    def test_missing_source_no_publish(self):
        for missing in range(2):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                files = [root/'apps.json',root/'mirror/apps.json']
                for path in files:
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes(b'previous')
                sources = []
                for i,(_,_,_,bundle) in enumerate(merge.UPSTREAM):
                    s = upstream(version('1',sha256='c'*64))
                    s['apps'][0]['bundleIdentifier'] = bundle
                    sources.append(None if i==missing else s)
                with patch.object(merge,'ROOT',root), patch.object(merge,'fetch',side_effect=sources), self.assertRaises(SystemExit):
                    merge.main()
                self.assertEqual([p.read_bytes() for p in files],[b'previous']*2)

    def merge_in(self, root, **patches):
        """Run main() in root with two valid upstreams; the message it stopped with, or None."""
        sources = []
        for *_, bundle in merge.UPSTREAM:
            s = upstream(version('1',sha256='c'*64))
            s['apps'][0]['bundleIdentifier'] = bundle
            sources.append(s)
        with patch.object(merge,'ROOT',root), patch.object(merge,'fetch',side_effect=patches.pop('fetch',None) or sources), \
                patch.object(os,'replace',patches.pop('replace',os.replace)), patch('builtins.print'):
            try:
                merge.main()
            except SystemExit as stop:
                return stop.code

    def pair(self, mirror=b'old mirror'):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root/'apps.json').write_bytes(b'old direct')
        if mirror is not None:
            (root/'mirror').mkdir()
            (root/'mirror/apps.json').write_bytes(mirror)
        return root, root/'apps.json', root/'mirror/apps.json'

    def leftovers(self, root):
        return [p for p in root.rglob('.*.json.*')]

    def test_writes_both(self):
        root, direct, mirror = self.pair()
        direct.chmod(0o640)
        self.assertIsNone(self.merge_in(root))
        self.assertEqual(merge.mirrored_source(json.loads(direct.read_text())), json.loads(mirror.read_text()))
        self.assertEqual(direct.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.leftovers(root), [])

    def test_mirror_folder_taken_by_a_file(self):
        root, direct, _ = self.pair(mirror=None)
        (root/'mirror').write_bytes(b'a file')
        self.assertIn('没有写入', self.merge_in(root))
        self.assertEqual((direct.read_bytes(), (root/'mirror').read_bytes()), (b'old direct', b'a file'))
        self.assertEqual(self.leftovers(root), [])

    def test_second_replace_fails(self):
        for existed in (True, False):
            root, direct, mirror = self.pair(b'old mirror' if existed else None)
            if not existed:
                direct.unlink()
            def replace(a, b):
                if Path(b) == mirror:
                    raise OSError('disk full')
                os_replace(a, b)
            os_replace = os.replace
            self.assertIn('没有写入', self.merge_in(root, replace=replace))
            self.assertEqual([p.read_bytes() if p.exists() else None for p in (direct, mirror)],
                             [b'old direct', b'old mirror'] if existed else [None, None])
            self.assertEqual(self.leftovers(root), [])

    def test_changes_made_meanwhile_are_kept(self):
        for which in (0, 1):
            root, *files = self.pair()
            def fetch(repo, branch, path):
                files[which].write_bytes(b'someone else')
                s = upstream(version('1',sha256='c'*64))
                s['apps'][0]['bundleIdentifier'] = next(b for r, _, _, b in merge.UPSTREAM if r == repo)
                return s
            self.assertIn('被改过', self.merge_in(root, fetch=fetch))
            self.assertEqual(files[which].read_bytes(), b'someone else')
            self.assertEqual(files[1-which].read_bytes(), [b'old direct', b'old mirror'][1-which])
            self.assertEqual(self.leftovers(root), [])

    def test_rollback_leaves_a_newer_change(self):
        root, direct, mirror = self.pair()
        os_replace = os.replace
        def replace(a, b):
            if Path(b) == mirror:
                direct.write_bytes(b'someone else')
                raise OSError('disk full')
            os_replace(a, b)
        message = self.merge_in(root, replace=replace)
        self.assertIn('可能不一致', message)
        self.assertNotIn('没有写入', message)
        self.assertEqual((direct.read_bytes(), mirror.read_bytes()), (b'someone else', b'old mirror'))
        self.assert_original_kept(root, message)

    def assert_original_kept(self, root, message):
        kept, = self.leftovers(root)
        self.assertEqual(kept.read_bytes(), b'old direct')
        self.assertIn(str(kept), message)

    def test_failed_rollback_keeps_the_original(self):
        root, direct, mirror = self.pair()
        os_replace, calls = os.replace, []
        def replace(a, b):
            calls.append(b)
            if len(calls) > 1:
                raise OSError('disk full')
            os_replace(a, b)
        message = self.merge_in(root, replace=replace)
        self.assertIn('没能恢复', message)
        self.assertEqual(mirror.read_bytes(), b'old mirror')
        self.assert_original_kept(root, message)

    def test_linked_folder_is_refused(self):
        for when in ('before', 'during'):
            root, direct, mirror = self.pair(mirror=None)
            other, elsewhere, _ = self.pair(mirror=None)
            def link():
                if not mirror.parent.is_symlink():
                    mirror.parent.symlink_to(other)
            def fetch(repo, branch, path):
                link()
                s = upstream(version('1',sha256='c'*64))
                s['apps'][0]['bundleIdentifier'] = next(b for r, _, _, b in merge.UPSTREAM if r == repo)
                return s
            if when == 'before':
                link()
            made, mkstemp = [], tempfile.mkstemp
            def spy(*args, **kwargs):
                made.append(kwargs['dir'])
                return mkstemp(*args, **kwargs)
            with patch.object(tempfile, 'mkstemp', spy):
                self.assertIn('软链接', self.merge_in(root, fetch=fetch))
            self.assertEqual(made, [])
            self.assertEqual((direct.read_bytes(), elsewhere.read_bytes()), (b'old direct',)*2)
            self.assertEqual(sorted(p.name for p in other.iterdir()), ['apps.json'])
            self.assertEqual(self.leftovers(root), [])

    def test_published_mirror(self):
        direct = json.loads((merge.ROOT/'apps.json').read_text())
        mirror = json.loads((merge.ROOT/'mirror/apps.json').read_text())
        self.assertEqual(merge.mirrored_source(direct),mirror)
        self.assertEqual([app['bundleIdentifier'] for app in direct['apps']],[row[-1] for row in merge.UPSTREAM])
        for app in direct['apps']:
            self.assertTrue(app['versions'])
            for v in app['versions']:
                self.assertRegex(v['sha256'],r'^[a-fA-F0-9]{64}$')


if __name__ == '__main__':
    unittest.main()
