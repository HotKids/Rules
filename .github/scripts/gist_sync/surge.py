"""Assemble a private Surge profile without fetching remote policies."""
from graphlib import TopologicalSorter
import re
from urllib.parse import urlsplit

from config_sync.common import parse_group_line, strip_emoji
from config_sync.surge import format_group, private_group_layout
from config_sync.profile_module import _sections, _settings
from .snell import parse

_SUBSCRIPTION_GROUPS = {'🔰 Proxy', '📺 CNTV', '🎬 Streaming', '🔴 YouTube',
                        '⚫️ Netflix', '🔵 Disney+', '🟣 HBO Max', '🥷 AntiIP'}
_DEVICE = re.compile(r'DEVICE:[A-Za-z0-9_-]+')
_SSID = re.compile(r'"SSID:[^"]+"')
_HKT = re.compile(r'(?<![A-Z0-9])HKT\d*(?![A-Z0-9])', re.IGNORECASE | re.ASCII)
_RELAY = '🇸🇱 Relay'
_HKT_RELAY = '🇭🇰 HKT Relay'
_UNDERLYING = re.compile(r',\s*underlying-proxy\s*=\s*([^,]+)')


def _validate_device_group(group):
    params, members = group['params'], group['proxies']
    allowed = {'hidden', 'icon-url'}
    if group['type'] == 'subnet':
        ssids = {k for k in params if _SSID.fullmatch(k)}
        if members or not ssids or not params.get('default'):
            raise ValueError('Expected a subnet with an SSID and default policy')
        allowed.update(ssids | {'default'})
    elif group['type'] != 'select' or len(members) != 1 or not _DEVICE.fullmatch(members[0]):
        raise ValueError('Expected a Ponte device selector')
    if params.keys() - allowed or params.get('hidden', '0') not in {'0', '1', 'true', 'false'}:
        raise ValueError('Unsupported device group option')


def _private_groups(text):
    subscriptions, blocks, comments = [], {}, []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith(('#', '//')):
            comments.append(line)
            continue
        group = parse_group_line(line)
        if (not group or not group['name'] or any(c in group['name'] for c in ',="')
                or '#!' in line or 'requirement' in group
                or line.count(',') != len(group['params']) + len(group['proxies'])):
            raise ValueError('Invalid private group')
        params = group['params']
        for key in {'icon-url', 'policy-path'} & params.keys():
            value = params[key]
            url = urlsplit(value.strip('"'))
            if url.scheme != 'https' or not url.hostname or any(c.isspace() for c in value):
                raise ValueError('Expected HTTPS subscription and icon URLs')
        if 'policy-path' in params:
            if (group['type'] != 'select' or group['proxies']
                    or params.keys() - {'policy-path', 'icon-url', 'update-interval'}):
                raise ValueError('Invalid private subscription')
            if params.setdefault('update-interval', '-1') != '-1':
                raise ValueError('Expected a manual-only subscription')
            subscriptions.append(group['name'])
            kind = 'subscriptions'
        else:
            _validate_device_group(group)
            kind = 'device_groups'

        block = blocks.setdefault(kind, [])
        for comment in comments:
            if block or comment.strip():
                block.append(comment)
        comments.clear()
        if kind == 'subscriptions':
            heading = '# > ' + (strip_emoji(group['name']) or group['name'])
            if not block or block[-1] != heading:
                block.append(heading)
        block.append(format_group(group))
    if blocks and comments:
        block.extend(comments)
        while block and not block[-1].strip():
            block.pop()
    return subscriptions, blocks


def _groups(lines, extra):
    subscriptions, blocks = _private_groups(extra)
    if not blocks:
        return lines
    missing = _SUBSCRIPTION_GROUPS.copy() if subscriptions else set()
    result = []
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
    if missing:
        raise ValueError('Missing private subscription slot')

    for kind, block in blocks.items():
        anchor, tag = private_group_layout(kind)
        position = next((i + 1 for i, line in enumerate(result)
                         if '=' in line and not line.lstrip().startswith(('#', '//', ';'))
                         and line.partition('=')[0].strip() == anchor), None)
        if position is None:
            raise ValueError('Missing private group anchor')
        if tag:
            block.insert(0, '# ' + tag)
        if position < len(result) and result[position].strip():
            block.append('')
        result[position:position] = ['', *block]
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
        # DEVICE members identify remote Ponte devices, not local policy names.
        members = {p for p in group['proxies'] if not _DEVICE.fullmatch(p)}
        members.update(v for k, v in params.items()
                       if k == 'default' or k.startswith('"TYPE:') or _SSID.fullmatch(k))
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
        match = _UNDERLYING.search(proxies[name])
        if match:
            target = match[1].strip().strip('"')
            if target in empty or target not in groups.keys() | proxies.keys() | {'DIRECT'}:
                raise ValueError('Unresolved Surge relay')
            graph.add(name, target)
    graph.prepare()


def _route_hkt(sections, nodes):
    """Override only the Surge copy of HKT nodes using the shared relay."""
    targets = {n['name'] for n in nodes if n.get('dialer-proxy') == _RELAY and _HKT.search(n['name'])}
    if not targets:
        return

    # Validate the original direct references before the subnet hides an empty relay pool.
    _validate_routes(sections)
    groups = sections['Proxy Group']
    anchor = next(i for i, line in enumerate(groups) if line.partition('=')[0].strip() == _RELAY)
    groups.insert(anchor + 1, f'{_HKT_RELAY} = subnet, default={_RELAY}, '
                  f'"TYPE:WIFI"={_RELAY}, "TYPE:CELLULAR"=🔘 DIRECT, hidden=1')
    proxies = sections['Proxy']
    for i, line in enumerate(proxies):
        if line.partition('=')[0].strip().strip('"') in targets:
            match = _UNDERLYING.search(line)
            proxies[i] = line[:match.start(1)] + f'"{_HKT_RELAY}"' + line[match.end(1):]


def render(template, source, *, owner, gist_id):
    if (not isinstance(owner, str) or not re.fullmatch(r'[a-zA-Z0-9-]+', owner)
            or not isinstance(gist_id, str) or not re.fullmatch(r'[0-9a-fA-F]{5,64}', gist_id)):
        raise ValueError('Invalid Gist identity')
    managed_url = f'https://gist.githubusercontent.com/{owner}/{gist_id}/raw/surge.conf'
    shared, proxies, mitm, private_groups, general = parse(source)
    sections = _sections(template)
    if {n['name'] for n in shared['proxies']} & _settings(sections['Proxy']).keys():
        raise ValueError('Reserved Surge proxy name')
    sections['Proxy'].extend(proxies.rstrip('\r\n').splitlines())
    sections['Proxy Group'] = _groups(sections['Proxy Group'], private_groups)
    _route_hkt(sections, shared['proxies'])
    _validate_routes(sections)
    # Keep controller and certificate lines verbatim and local to Surge.
    overrides = {'General': general, 'MITM': mitm}
    if overrides.keys() - sections.keys():
        raise ValueError('Incomplete Surge template')
    text = [f'#!MANAGED-CONFIG {managed_url} interval=86400\n'
            '# Generated from Surge/MySurge.conf and Snell.conf. Edit Snell.conf to update private settings.']
    for name, lines in sections.items():
        private = overrides.get(name)
        if private:
            replaced = {line.partition('=')[0].strip() for line in private.splitlines()
                        if line.strip() and not line.lstrip().startswith(('#', '//'))}
            if name == 'MITM' and ('ca-passphrase' in replaced) != ('ca-p12' in replaced):
                raise ValueError('The private certificate and passphrase must be supplied together')
            lines = [line for line in lines if line.partition('=')[0].strip() not in replaced]
        block = '\n'.join([f'[{name}]', *lines]).rstrip('\n')
        if private:
            block += '\n' + private.rstrip('\r\n')
        text.append(block)
    return shared, '\n\n'.join(text) + '\n'
