"""Assemble a private Surge profile without fetching remote policies."""
from graphlib import TopologicalSorter
import re
from urllib.parse import urlsplit

from config_sync.common import parse_group_line, strip_emoji
from config_sync.surge import format_group, subscription_layout
from config_sync.profile_module import _sections, _settings
from .snell import parse

_SUBSCRIPTION_GROUPS = {'🔰 Proxy', '📺 CNTV', '🎬 Streaming', '🔴 YouTube',
                        '⚫️ Netflix', '🔵 Disney+', '🟣 HBO Max', '🥷 AntiIP'}


def _subscriptions(text):
    names = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith(('#', '//')):
            continue
        group = parse_group_line(line)
        if (not group or not group['name'] or group['type'] != 'select' or group['proxies']
                or group['name'] in names or any(c in group['name'] for c in ',="')
                or '#!' in line or 'requirement' in group
                or set(group['params']) - {'policy-path', 'icon-url', 'update-interval'}
                or line.count(',') != len(group['params']) or 'policy-path' not in group['params']):
            raise ValueError('Invalid private subscription')
        if group['params'].get('update-interval', '-1') != '-1':
            raise ValueError('Expected a manual-only subscription')
        for key, value in group['params'].items():
            if key == 'update-interval':
                continue
            url = urlsplit(value.strip('"'))
            if url.scheme != 'https' or not url.hostname or any(c.isspace() for c in value):
                raise ValueError('Expected HTTPS subscription and icon URLs')
        names.append(group['name'])
    return names


def _groups(lines, extra):
    subscriptions = _subscriptions(extra)
    if not subscriptions:
        return lines
    anchor, tag = subscription_layout()
    missing = _SUBSCRIPTION_GROUPS.copy()
    result = []
    position = None
    for line in lines:
        name = line.partition('=')[0].strip()
        if name in missing:
            group = parse_group_line(line)
            members = group['proxies']
            at = members.index('🇺🇳 Server') + 1 if '🇺🇳 Server' in members else len(members)
            members[at:at] = subscriptions
            missing.remove(group['name'])
            line = format_group(group)
        result.append(line)
        if name == anchor and '=' in line and not line.lstrip().startswith(('#', '//', ';')):
            position = len(result)
    if missing:
        raise ValueError('Missing private subscription slot')
    if position is None:
        raise ValueError('Missing subscription anchor group')

    block = ['']
    if tag:
        block.append('# ' + tag)
    for line in extra.strip('\r\n').splitlines():
        if line.strip() and not line.lstrip().startswith(('#', '//')):
            group = parse_group_line(line)
            heading = '# > ' + (strip_emoji(group['name']) or group['name'])
            if block[-1] != heading:
                block.append(heading)
            if 'update-interval' not in group['params']:
                line += ', update-interval=-1'
        block.append(line)
    if position < len(result) and result[position].strip():
        block.append('')
    result[position:position] = block
    return result


def _validate_routes(sections):
    # A tested relay can select a node that depends on the same relay,
    # even when the currently selected path is acyclic.
    proxies = _settings(sections['Proxy'])
    nodes = {name for name, value in proxies.items() if value.partition(',')[0].strip() == 'snell'}
    groups = {}
    for line in sections['Proxy Group']:
        if not line.strip() or line.lstrip().startswith(('#', '//', ';')):
            continue
        group = parse_group_line(line)
        if not group or group['name'] in groups or group['name'] in proxies:
            raise ValueError('Conflicting Surge policy')
        groups[group['name']] = group
    graph = TopologicalSorter()
    empty = set()
    for name, group in groups.items():
        params = group['params']
        members = set(group['proxies'])
        members.update(v for k, v in params.items() if k == 'default' or k.startswith('"TYPE:'))
        if params.get('include-all-proxies') in {'1', 'true'}:
            members.update(nodes)
        if 'include-other-group' in params:
            if params['include-other-group'] != '🇺🇳 Server':
                raise ValueError('Unknown Surge pool')
            pattern = re.compile(params['policy-regex-filter'])
            members.update(n for n in nodes if pattern.search(n))
            if not members:
                empty.add(name)
        if members - groups.keys() - proxies.keys():
            raise ValueError('Unknown Surge member')
        graph.add(name, *members)
    for name in nodes:
        match = re.search(r',\s*underlying-proxy\s*=\s*([^,]+)', proxies[name])
        if match:
            target = match[1].strip().strip('"')
            if target in empty or target not in groups.keys() | proxies.keys() | {'DIRECT'}:
                raise ValueError('Unresolved Surge relay')
            graph.add(name, target)
    graph.prepare()


def render(template, source, *, owner, gist_id):
    if (not isinstance(owner, str) or not re.fullmatch(r'[a-zA-Z0-9-]+', owner)
            or not isinstance(gist_id, str) or not re.fullmatch(r'[0-9a-fA-F]{5,64}', gist_id)):
        raise ValueError('Invalid Gist identity')
    managed_url = f'https://gist.githubusercontent.com/{owner}/{gist_id}/raw/surge.conf'
    shared, proxies, mitm, subscriptions = parse(source)
    sections = _sections(template)
    if {n['name'] for n in shared['proxies']} & _settings(sections['Proxy']).keys():
        raise ValueError('Reserved Surge proxy name')
    sections['Proxy'].extend(proxies.rstrip('\r\n').splitlines())
    sections['Proxy Group'] = _groups(sections['Proxy Group'], subscriptions)
    _validate_routes(sections)
    keys = {line.partition('=')[0].strip() for line in mitm.splitlines()
            if line.strip() and not line.lstrip().startswith(('#', '//'))}
    if ('ca-passphrase' in keys) != ('ca-p12' in keys):
        raise ValueError('The private certificate and passphrase must be supplied together')
    # The private block replaces only explicitly supplied settings. Never
    # decode, reformat or project its certificate fields into another client.
    sections['MITM'] = [line for line in sections['MITM'] if line.partition('=')[0].strip() not in keys]
    text = [f'#!MANAGED-CONFIG {managed_url} interval=86400\n'
            '# Generated from Surge/MySurge.conf and Snell.conf. Edit Snell.conf to update private settings.']
    for name, lines in sections.items():
        block = '\n'.join([f'[{name}]', *lines]).rstrip('\n')
        if name == 'MITM' and mitm:
            block += '\n' + mitm.rstrip('\r\n')
        text.append(block)
    return shared, '\n\n'.join(text) + '\n'
