#!/usr/bin/env python3
"""Merge the IPA sources of Ledger X and Lossless into one source, direct and through a mirror.

Writes apps.json (every address points at GitHub) and mirror/apps.json (every address goes through gh-proxy.com).
Nothing is written when an app is missing or has no versions: a source without an app takes it away from its followers.

Usage: uv run merge.py   (needs `gh` with a token)
"""
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW = 'https://raw.githubusercontent.com/iskerwin/apps/main/'
MIRROR = 'https://gh-proxy.com/'
# repo, branch, path, bundle identifier
UPSTREAM = [
    ('iskerwin/ledger-x', 'ipa', 'dev.json', 'com.iskerwin.ledger'),
    ('iskerwin/LosslessPlayer', 'main', 'apps.json', 'com.iskerwin.LosslessPlayer'),
]
ASSET = re.compile(r'https://github\.com/([^/]+/[^/]+)/releases/download/([^/]+)/([^/?]+)$')


class MergeError(Exception):
    pass


def gh(*args):
    """The answer of `gh api`, or None when GitHub says there is no such thing."""
    result = subprocess.run(['gh', 'api', *args], capture_output=True, text=True)
    if result.returncode == 0:
        return json.loads(result.stdout)
    if 'HTTP 404' in result.stderr:
        return None
    raise MergeError(f'GitHub 读取失败：{args[-1]}：{result.stderr.strip()}')


def fetch(repo, branch, path):
    # the API, not raw.githubusercontent.com: that one can serve a file several minutes old
    return gh('-H', 'Accept: application/vnd.github.raw+json', f'repos/{repo}/contents/{path}?ref={branch}')


def with_digests(versions, read=gh):
    """Add GitHub's SHA256 where the upstream has none; leave out versions whose package was deleted."""
    kept = []
    for version in versions:
        if not version.get('sha256'):
            match = ASSET.match(version['downloadURL'])
            if not match:
                raise MergeError(f'认不出的下载地址：{version["downloadURL"]}')
            repo, tag, name = match.groups()
            release = read(f'repos/{repo}/releases/tags/{tag}')
            asset = next((a for a in (release or {}).get('assets', []) if a['name'] == name), None)
            if not asset:
                print(f'跳过 {tag}：安装包已不在 GitHub 上', file=sys.stderr)
                continue
            digest = asset.get('digest') or ''
            if not digest.startswith('sha256:'):
                raise MergeError(f'{tag} 的安装包没有 SHA256')
            version = dict(version, sha256=digest.removeprefix('sha256:'))
        kept.append(version)
    return kept


def pick_app(source, bundle, read=gh):
    app = next((a for a in (source or {}).get('apps', []) if a.get('bundleIdentifier') == bundle), None)
    if not app:
        raise MergeError(f'上游的源里没有 {bundle}')
    versions = with_digests(app.get('versions') or [], read)
    if not versions:
        raise MergeError(f'{bundle} 没有可安装的版本')
    return with_latest(dict(app, versions=versions))


def with_latest(app):
    # older SideStore / AltStore read the newest version from the app itself
    latest = app['versions'][0]
    return dict(app, version=latest['version'], versionDate=latest['date'],
                versionDescription=latest.get('localizedDescription', ''),
                downloadURL=latest['downloadURL'], size=latest['size'])


def direct_source(apps):
    return {
        'name': 'iskerwin',
        # not com.iskerwin.apps: LosslessPlayer's own source already uses it
        'identifier': 'com.iskerwin.source',
        'sourceURL': RAW + 'apps.json',
        'iconURL': RAW + 'icon.png',
        'website': 'https://github.com/iskerwin/apps',
        'apps': apps,
        'news': [],
    }


def mirrored_source(source):
    source = copy.deepcopy(source)
    source.update(name=source['name'] + '（镜像）', identifier=source['identifier'] + '.mirror',
                  sourceURL=MIRROR + RAW + 'mirror/apps.json', iconURL=MIRROR + source['iconURL'])
    apps = []
    for app in source['apps']:
        app['iconURL'] = MIRROR + app['iconURL']
        for v in app['versions']:
            # Ledger X reuses one address across builds: the query keeps the proxy from serving an old package
            v['downloadURL'] = f'{MIRROR}{v["downloadURL"]}?v={v["version"]}-{v["buildVersion"]}'
        apps.append(with_latest(app))
    source['apps'] = apps
    return source


def main():
    try:
        source = direct_source([pick_app(fetch(repo, branch, path), bundle) for repo, branch, path, bundle in UPSTREAM])
    except MergeError as error:
        sys.exit(f'{error}；没有写入，已发布的源保持不变')
    for path, content in (('apps.json', source), ('mirror/apps.json', mirrored_source(source))):
        target = ROOT / path
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(content, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for app in source['apps']:
        print(app['name'], app['version'], app['versions'][0]['buildVersion'], f'共 {len(app["versions"])} 个版本')


if __name__ == '__main__':
    main()
