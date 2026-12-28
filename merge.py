#!/usr/bin/env python3
"""Merge the IPA sources of Ledger X and Lossless into one source, direct and through a mirror.

Writes apps.json (every address points at GitHub) and mirror/apps.json (every address goes through gh-proxy.com).
Nothing is written when an app is missing or has no versions: a source without an app takes it away from its followers.

Usage: uv run merge.py   (needs `gh` with a token)
"""
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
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


class PairError(Exception):
    """The two files may no longer belong together."""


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
    builds = set()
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
        digest = version.get('sha256')
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest):
            raise MergeError('安装包 SHA256 格式错误')
        key = (str(version['version']), str(version['buildVersion']))
        if key in builds:
            raise MergeError('上游包含重复构建')
        builds.add(key)
        kept.append(version)
    return kept


def pick_app(source, bundle, read=gh):
    matches = [a for a in (source or {}).get('apps', []) if a.get('bundleIdentifier') == bundle]
    if len(matches) > 1:
        raise MergeError(f'上游有多个 {bundle}')
    if not matches:
        raise MergeError(f'上游的源里没有 {bundle}')
    app = matches[0]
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


def current(path):
    """The bytes of a published file, or None when there is none yet."""
    for folder in path.parents:
        if folder == ROOT:
            break
        if folder.is_symlink():
            raise MergeError(f'{folder} 是软链接，会写到别处')
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise MergeError(f'{path} 不是普通文件')
    return path.read_bytes() if path.exists() else None


def staged(path, data):
    """Write data beside path, ready to be renamed over it."""
    fd, name = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(name, path.stat().st_mode & 0o777 if path.exists() else 0o644)
    except BaseException:
        os.unlink(name)
        raise
    return Path(name)


def write_pair(contents, before):
    """Replace every file or none. `before` holds what each was when the merge began: one changed since is left alone.

    A failure puts back what was replaced; what cannot be put back stays beside it, and the error
    says where. Being killed between the two renames is not covered; CI commits nothing then.
    """
    new, old, done = {}, {}, []

    def kept(path):
        return f'（原内容在 {old.pop(path)}）' if path in old else '（原来没有这个文件）'

    try:
        # before anything is created: a folder may have become a link to somewhere else while the upstreams were read
        for path in contents:
            if current(path) != before[path]:
                raise MergeError(f'{path} 在合并期间被改过')
        for path, data in contents.items():
            path.parent.mkdir(exist_ok=True)
            current(path)
            new[path] = staged(path, data)
            if before[path] is not None:
                old[path] = staged(path, before[path])
        for path in contents:
            if current(path) != before[path]:
                raise MergeError(f'{path} 在合并期间被改过')
            os.replace(new[path], path)
            done.append(path)
    except BaseException as error:
        stuck = []
        for path in reversed(done):
            try:
                if current(path) != contents[path]:
                    stuck.append(f'{path} 又被改过，没有动它{kept(path)}')
                elif path in old:
                    os.replace(old[path], path)
                else:
                    path.unlink()
            except (OSError, MergeError) as problem:
                stuck.append(f'{path} 没能恢复：{problem}{kept(path)}')
        if stuck:
            raise PairError(f'{error}；{"；".join(stuck)}；两个文件可能不一致，请先核对') from error
        if isinstance(error, OSError):
            raise MergeError(f'写入失败：{error}') from error
        raise
    finally:
        for temp in (*new.values(), *old.values()):
            temp.unlink(missing_ok=True)


def main():
    direct, mirror = ROOT / 'apps.json', ROOT / 'mirror/apps.json'
    try:
        before = {path: current(path) for path in (direct, mirror)}
        source = direct_source([pick_app(fetch(repo, branch, path), bundle) for repo, branch, path, bundle in UPSTREAM])
        write_pair({path: (json.dumps(content, ensure_ascii=False, indent=2) + '\n').encode()
                    for path, content in ((direct, source), (mirror, mirrored_source(source)))}, before)
    except MergeError as error:
        sys.exit(f'{error}；没有写入，已发布的源保持不变')
    except PairError as error:
        sys.exit(str(error))
    for app in source['apps']:
        print(app['name'], app['version'], app['versions'][0]['buildVersion'], f'共 {len(app["versions"])} 个版本')


if __name__ == '__main__':
    main()
