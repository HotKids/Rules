#!/usr/bin/env python3
"""Update private client configurations without printing their contents or URL."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

import render_mihomo_overlay as overlay
from gist_sync import mihomo, stash
from gist_sync.singbox import ProfileError, render as render_singbox


class PublishError(Exception):
    """A message safe to display in public workflow logs."""


def _apply_manual_proxies(rendered, existing, migrate_inline=False, compact_inline=False, provider_name=None):
    try:
        if migrate_inline:
            existing = overlay.migrate_inline_provider(existing, provider_name)
        if compact_inline:
            existing = overlay.compact_inline_provider(existing, provider_name)
        return overlay.apply_manual_proxies(rendered, existing)
    except Exception:
        # Parser exceptions can contain private node values and source lines.
        raise PublishError('Cannot preserve the manual proxies/proxy-providers blocks; no changes published.') from None


def _render_stash(base_path, snell, *, source_name='snell.yaml'):
    try:
        content = stash.render(Path(base_path).read_text(encoding='utf-8'), snell, source_name=source_name)
        if not isinstance(content, str) or not content.strip():
            raise ValueError('Empty Stash output')
        return content
    except Exception:
        raise PublishError(f'Cannot generate stash.yaml from MyStash and {source_name}; no changes published.') from None


def _read_gist(gist_id, token):
    request = urllib.request.Request('https://api.github.com/gists/' + gist_id, headers={
        'Accept': 'application/vnd.github+json',
        'Authorization': f'Bearer {token}',
        'User-Agent': 'HotKids-Rules-private-gist-sync',
        'X-GitHub-Api-Version': '2022-11-28',
    })
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise PublishError(f'Gist request failed (HTTP {error.code}). Check GIST_TOKEN validity and Gist access in Actions Secrets.') from None
        raise PublishError(f'Gist request failed (HTTP {error.code}).') from None
    except (OSError, ValueError):
        raise PublishError('Gist request failed; response details omitted.') from None
    if not isinstance(result, dict):
        raise PublishError('Unexpected Gist response; details omitted.')
    return result


def _push_files(remote, token, expected, changes):
    """Append one commit to the exact revision used to render all files.

    False means a concurrent edit won. The caller must re-read and re-render.
    Keep credentials out of command lines, repository config and diagnostics.
    """
    credentials = base64.b64encode(f'x-access-token:{token}'.encode()).decode('ascii')
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GIT_CONFIG_COUNT': '1',
           'GIT_CONFIG_KEY_0': 'http.https://gist.github.com/.extraHeader',
           'GIT_CONFIG_VALUE_0': 'Authorization: Basic ' + credentials}
    with tempfile.TemporaryDirectory(prefix='private-gist-') as directory:
        def git(*args, data=None, check=True):
            try:
                result = subprocess.run(
                    ['git', '-c', 'user.name=github-actions[bot]',
                     '-c', 'user.email=41898282+github-actions[bot]@users.noreply.github.com', *args],
                    cwd=directory, env=env, input=data, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, timeout=90)
            except (OSError, subprocess.TimeoutExpired):
                raise PublishError('Private Gist Git operation failed or timed out; details omitted.') from None
            if check and result.returncode:
                raise PublishError('Private Gist Git operation failed. Check GIST_TOKEN access and retry.')
            return result

        # Bare clone and Git plumbing preserve the rest of the tree byte-for-byte:
        # no checkout, user filters, CRLF conversion, or unrelated staged files.
        git('clone', '--bare', '--depth=1', '--single-branch', '--no-tags', '--', remote, '.')
        if git('rev-parse', 'HEAD').stdout.decode().strip() != expected:
            return False
        ref = git('symbolic-ref', 'HEAD').stdout.decode().strip()
        git('read-tree', expected)
        for name, content in changes.items():
            blob = git('hash-object', '-w', '--stdin', data=content.encode('utf-8')).stdout.decode().strip()
            git('update-index', '--add', '--cacheinfo', '100644', blob, name)
        tree = git('write-tree').stdout.decode().strip()
        commit = git('commit-tree', tree, '-p', expected, '-m', 'Sync client configurations').stdout.decode().strip()
        if git('push', 'origin', f'{commit}:{ref}', check=False).returncode == 0:
            return True
        # An unknown network outcome or a competing editor can move the ref.
        remote_tip = git('ls-remote', '--refs', '--exit-code', 'origin', ref).stdout.split()[0].decode()
        if remote_tip == commit:
            return True
        if remote_tip != expected:
            return False
        raise PublishError('Gist rejected the update. Check GIST_TOKEN write access and retry.')


_OUTPUTS = {'surge.conf', 'mihomo.yaml', 'stash.yaml', 'sing-box.json'}


def _render_isolated(gist, content, stash_base, singbox_base, surge_base):
    # Only the owner and ID are needed to build a stable managed URL. Never
    # forward GitHub credentials, revision metadata or unrelated Gist files.
    if gist.get('public') is not False or not isinstance(gist.get('files'), dict):
        raise PublishError('Expected a secret Gist with a file list.')
    files = gist['files']
    if 'snell.yaml' in files:
        raise PublishError('Migrate snell.yaml to Snell.conf before running the four-client workflow.')
    selected = {'Snell.conf'} | (_OUTPUTS & files.keys())
    snapshot = {
        'public': False,
        'files': {k: {'content': _file_content(files, k)} for k in selected},
        'id': gist.get('id'),
        'owner': {'login': gist['owner'].get('login') if isinstance(gist.get('owner'), dict) else None},
    }
    try:
        result = subprocess.run(
            [sys.executable, '-B', str(Path(__file__).with_name('render_private.py')),
             str(stash_base), str(singbox_base), str(surge_base)],
            input=json.dumps([snapshot, content]).encode(), stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env={'PATH': os.environ['PATH']}, timeout=150, check=True)
        changes = json.loads(result.stdout)
        if not isinstance(changes, dict) or changes.keys() - _OUTPUTS or not all(
                isinstance(v, str) and v.strip() for v in changes.values()):
            raise ValueError('Invalid render result')
        return changes
    except (OSError, ValueError, subprocess.SubprocessError):
        raise PublishError('Private profile validation failed. Check Snell.conf, relay references and client checks. Nothing published.') from None


def publish(path, migrate_inline=False, compact_inline=False, stash_base=None, provider_name=None,
            singbox_base=None, surge_base=None):
    if surge_base and (not stash_base or not singbox_base or migrate_inline or compact_inline or provider_name):
        raise PublishError('Native publication requires all three client bases and no manual provider options.')
    gist_id = os.environ.get('MIHOMO_GIST_ID', '').strip()
    token = os.environ.get('GIST_TOKEN', '').strip()
    missing = [name for name, value in (('MIHOMO_GIST_ID', gist_id), ('GIST_TOKEN', token)) if not value]
    if missing:
        raise PublishError('Missing repository Secrets: ' + ', '.join(missing) + '.')
    if not re.fullmatch(r'[0-9a-fA-F]{5,64}', gist_id):
        raise PublishError('MIHOMO_GIST_ID must contain only the Gist ID.')
    try:
        content = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        raise PublishError('Cannot read the generated configuration; details omitted.') from None
    if not content.strip():
        raise PublishError('Refusing to publish an empty configuration.')

    for _ in range(3):
        gist = _read_gist(gist_id, token)
        if surge_base:
            changes = _render_isolated(gist, content, stash_base, singbox_base, surge_base)
        else:
            changes = _render_changes(gist, content, migrate_inline, compact_inline, provider_name, stash_base, singbox_base)
        if singbox_base and os.environ.get('GITHUB_ACTIONS') == 'true':
            if 'sing-box.json' in changes:
                print('::notice::sing-box.json validated and queued for publication.')
            elif 'sing-box.json' in gist['files']:
                print('::notice::sing-box.json validated and already up to date.')
        if not changes:
            if stash_base and os.environ.get('GITHUB_ACTIONS') == 'true':
                print('::notice::All generated profiles match the shared source. No changes needed.')
            return False
        history = gist.get('history')
        version = history[0].get('version') if isinstance(history, list) and history and isinstance(history[0], dict) else None
        if not isinstance(version, str) or not re.fullmatch(r'[0-9a-f]{40}', version):
            raise PublishError('Cannot verify the base Gist revision; no changes published.')
        if _push_files(f'https://gist.github.com/{gist_id}.git', token, version, changes):
            return True
    raise PublishError('The private Gist changed during all publication attempts; retry the workflow.')


def _file_content(files, name):
    entry = files.get(name) if isinstance(files, dict) else None
    if not isinstance(entry, dict) or entry.get('truncated') or not isinstance(entry.get('content'), str):
        raise PublishError(f'Cannot verify the existing {name}; no changes published.')
    return entry['content']


def _check_mihomo(content):
    """Parse real rules and groups using only local synthetic provider and Geo data."""
    try:
        with tempfile.TemporaryDirectory(prefix='private-mihomo-') as directory:
            check = mihomo.offline_check_config(content, Path(directory))
            path = Path(directory) / 'check.yaml'
            path.write_text(json.dumps(check, ensure_ascii=False), encoding='utf-8')
            subprocess.run(['mihomo', '-t', '-d', directory, '-f', str(path)], check=True,
                           cwd=directory, env={'PATH': os.environ['PATH'], 'HOME': directory},
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    except Exception:
        raise PublishError('Mihomo offline node/group/rule validation failed; no changes published.') from None


def _check_singbox(content):
    # Keep the private JSON out of argv, logs, the checkout and CI artifacts.
    with tempfile.TemporaryDirectory(prefix='private-sing-box-') as directory:
        subprocess.run(['sing-box', 'check', '-c', 'stdin'], input=content.encode('utf-8'),
                       check=True, cwd=directory, env={'PATH': os.environ['PATH'], 'HOME': directory},
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


def _render_singbox(base_path, stash):
    try:
        content = render_singbox(Path(base_path).read_text(encoding='utf-8'), stash)
    except ProfileError as error:
        raise PublishError(f'Cannot generate sing-box.json: {error}. No changes published.') from None
    except Exception:
        raise PublishError('Cannot read the sing-box.json template or node list. No changes published.') from None
    if content is not None:
        try:
            _check_singbox(content)
        except Exception:
            raise PublishError('Core validation of sing-box.json failed. No changes published.') from None
    return content


def _render_changes(gist, content, migrate_inline, compact_inline, provider_name, stash_base, singbox_base=None,
                    surge_base=None):
    if gist.get('public') is not False:
        raise PublishError('Refusing to publish: the target must be a private Gist.')
    files = gist.get('files')
    changes = {}
    target = _file_content(files, 'mihomo.yaml') if 'mihomo.yaml' in files else None
    if stash_base is None:
        # Standalone CLI compatibility for older Mihomo-only Gists.
        if singbox_base is not None:
            raise PublishError('The sing-box profile requires --stash-base.')
        if target is None:
            raise PublishError('Missing mihomo.yaml.')
        content = _apply_manual_proxies(content, target, migrate_inline=migrate_inline,
                                       compact_inline=compact_inline, provider_name=provider_name)
    else:
        if migrate_inline or compact_inline or provider_name:
            raise PublishError('Manage shared nodes in snell.yaml instead of migrating generated files.')
        if surge_base:
            from gist_sync import surge
            if 'snell.yaml' in files:
                raise PublishError('Ambiguous node sources. Keep only Snell.conf.')
            native = _file_content(files, 'Snell.conf')
            previous = _file_content(files, 'surge.conf') if 'surge.conf' in files else None
            try:
                shared, generated = surge.render(Path(surge_base).read_text(encoding='utf-8'), native,
                                                 owner=gist['owner']['login'], gist_id=gist['id'])
                source = json.dumps(shared, ensure_ascii=False)
            except Exception:
                raise PublishError('Cannot assemble surge.conf from Snell.conf. No changes published.') from None
            if generated != previous:
                changes['surge.conf'] = generated
        else:
            source = _file_content(files, 'snell.yaml')
        stash_target = _file_content(files, 'stash.yaml') if 'stash.yaml' in files else None
        source_name = 'Snell.conf' if surge_base else 'snell.yaml'
        stash_content = _render_stash(stash_base, source, source_name=source_name)
        try:
            blocks, migrated = mihomo.node_blocks(source, stash_content, None if surge_base else target)
        except Exception:
            raise PublishError(f'Cannot merge {source_name} and independent Mihomo sources. '
                               'Check node and provider conflicts. No changes published.') from None
        if not surge_base and migrated != source:
            changes['snell.yaml'] = migrated
        content = content.replace('（手动维护，同步保留）', f'（来源：{source_name}）')
        banner = mihomo.BANNER.replace('snell.yaml', source_name)
        content = banner + _apply_manual_proxies(content, blocks)
        if stash_target != stash_content:
            changes['stash.yaml'] = stash_content
        if singbox_base is not None:
            name = 'sing-box.json'
            previous = _file_content(files, name) if name in files else None
            generated = _render_singbox(singbox_base, stash_content)
            if generated is None:
                if previous is not None:
                    raise PublishError('No local Snell nodes in snell.yaml; refusing to replace sing-box.json.')
                if os.environ.get('GITHUB_ACTIONS') == 'true':
                    print('::warning::Skipping sing-box.json: no local Snell nodes in snell.yaml.')
            elif previous != generated:
                changes[name] = generated
    _check_mihomo(content)
    if target != content:
        changes['mihomo.yaml'] = content
    return changes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--migrate-inline', action='store_true',
                        help='Explicitly move top-level nodes into a selected inline provider')
    parser.add_argument('--compact-inline', action='store_true',
                        help='Explicitly format inline payload nodes as flow-style lines')
    parser.add_argument('--provider-name',
                        help='Optional target; migration auto-selects a unique existing inline provider')
    parser.add_argument('--stash-base', type=Path,
                        help='Combine this MyStash override with the shared Gist nodes')
    parser.add_argument('--surge-base', type=Path,
                        help='Use native Snell.conf for all four clients with this public Surge base')
    parser.add_argument('--sing-box-base', type=Path,
                        help='Generate sing-box.json from the same local Snell nodes as Stash')
    parser.add_argument('config', help='Path to the generated configuration')
    args = parser.parse_args(argv)
    try:
        changed = publish(args.config, migrate_inline=args.migrate_inline, compact_inline=args.compact_inline,
                          stash_base=args.stash_base, provider_name=args.provider_name,
                          singbox_base=args.sing_box_base, surge_base=args.surge_base)
    except PublishError as error:
        prefix = '::error::' if os.environ.get('GITHUB_ACTIONS') == 'true' else ''
        print(prefix + str(error), file=sys.stderr)
        return 1
    print('Private Gist updated.' if changed else 'Private Gist already up to date.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
