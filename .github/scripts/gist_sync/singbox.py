"""Build the private sing-box profile from the checked template and normalized Stash nodes."""
from graphlib import CycleError, TopologicalSorter
import json
import re

import yaml

from config_sync.singbox import SB_DIRECT_TAG, SB_PLACEHOLDER


class ProfileError(ValueError):
    """Only fixed diagnostics, never include node fields or parser exceptions."""


_SINGLE_PROBES = {
    '🇭🇰 HK Relay', '🇨🇳 TW Relay', '🇯🇵 JP Relay', '🇺🇸 US Relay', '🇪🇺 EU Relay',
    '🇸🇬 Singapore', '🇯🇵 Japan', '🇬🇧 England', '🇩🇪 Germany',
}
_MULTI_PROBES = {'🇸🇱 Relay', '🇭🇰 Hong Kong', '🇨🇳 Taiwan'}


def _tune_urltest(group):
    """Only tune reviewed pools. New or reshaped groups inherit the template."""
    if group['type'] != 'urltest':
        return
    tag, size = group['tag'], len(group['outbounds'])
    if tag in _SINGLE_PROBES and size == 1:
        group['interval'] = '900s'
    elif tag in _MULTI_PROBES and size > 1:
        group.update(interval='180s', tolerance=80)
    elif tag == '🇺🇸 America' and size == 2:
        group.update(interval='180s', tolerance=50)
    else:
        return
    group['interrupt_exist_connections'] = False


def _snell_outbound(node):
    # Stash has already validated names, endpoints, PSKs and dependency cycles.
    version = str(node.get('version', ''))
    if version not in {'4', '5', '6'}:
        raise ProfileError('Expected an explicit Snell version of 4, 5 or 6')
    if node.get('quic'):
        raise ProfileError('QUIC mode is unsupported')
    out = {
        'type': 'snell', 'tag': node['name'], 'server': node['server'],
        'server_port': int(node['port']), 'psk': node['psk'],
        # The ordinary v5 wire protocol uses the v4 outbound in sing-box.
        'version': 6 if version == '6' else 4,
    }
    for key, target in [('userkey', 'userkey'), ('user-key', 'userkey'), ('reuse', 'reuse'),
                        ('tfo', 'tcp_fast_open'), ('dialer-proxy', 'detour')]:
        if key in node:
            if target in out and out[target] != node[key]:
                raise ProfileError('Conflicting Snell options')
            out[target] = node[key]
    if 'udp' in node:
        if not isinstance(node['udp'], bool):
            raise ProfileError('Invalid UDP switch')
        if not node['udp']:
            out['network'] = 'tcp'

    obfs = node.get('obfs-opts', {})
    if not isinstance(obfs, dict) or set(obfs) - {'mode', 'host'}:
        raise ProfileError('Invalid Snell obfuscation')
    mode = obfs.get('mode', node.get('obfs', 'none'))
    host = obfs.get('host', node.get('obfs-host'))
    if version == '6':
        if mode != 'none' or host or not 12 <= len(node['psk'].encode()) <= 255:
            raise ProfileError('Invalid Snell v6 settings')
        if 'mode' in node:
            out['mode'] = node['mode']
    elif mode == 'http' and 'mode' not in node:
        out['obfs_mode'] = mode
        if host:
            out['obfs_host'] = host
    elif mode != 'none' or host or 'mode' in node:
        raise ProfileError('Unsupported Snell obfuscation')
    return out


def _validate_paths(outbounds, pools, source_nodes):
    # Resolve detours only after all selectors and filtered Relay groups exist.
    known = {out['tag']: out for out in outbounds}
    if len(known) != len(outbounds):
        raise ProfileError('Duplicate outbound tag')
    graph = TopologicalSorter()
    for out in outbounds:
        target = out.get('detour')
        if target in {'DIRECT', '🔘 DIRECT'}:
            out['detour'] = target = SB_DIRECT_TAG
        # An unconfigured direct hop is implicit. Explicitly dialing through
        # it passes check but fails on the first Snell connection.
        if (out['type'] == 'snell' and target and
                known.get(target) == {'type': 'direct', 'tag': target}):
            del out['detour']
            target = None
        if target and target not in known:
            if target in pools:
                raise ProfileError('Snell detour group has no matching local Snell nodes')
            if target in source_nodes:
                raise ProfileError('Snell detour references a non-Snell proxy')
            raise ProfileError('Snell detour requires a policy absent from the sing-box profile')
        members = out.get('outbounds', [])
        if set(members) - known.keys():
            raise ProfileError('Unresolved selector member')
        graph.add(out['tag'], *members)
        if target:
            graph.add(out['tag'], target)
    try:
        graph.prepare()
    except CycleError:
        raise ProfileError('Cyclic sing-box outbound dependency') from None


def render(base_text, stash_text):
    """Use only local Snell nodes. Never fetch providers or copy other Stash settings."""
    config = json.loads(base_text)
    stash = yaml.safe_load(stash_text)
    nodes = [_snell_outbound(n) for n in stash['proxies'] if n['type'] == 'snell']
    if not nodes:
        return None
    tags = [n['tag'] for n in nodes]
    node_names = set(tags)

    # Keep the sing-box service graph. Reuse MyStash's private region filters and
    # selector order, including UK/DE, without importing its DNS, scripts or CA.
    groups = {g['name']: g for g in stash['proxy-groups']}
    base = config['outbounds']
    examples = {o['tag'] for o in base if o['type'] == 'snell'}
    if not examples:
        raise ProfileError('Expected Snell template')
    examples.add(SB_PLACEHOLDER)
    urltest = next(o for o in base if o['type'] == 'urltest')
    regions = {o['tag'] for o in base if o['type'] == 'urltest'}
    pools = {}
    for name, group in groups.items():
        if group.get('include-all') and group.get('filter'):
            # Use the same word boundaries as Mihomo and JS for names like 香港HK01.
            pattern = re.compile(group['filter'], re.ASCII)
            pools[name] = [tag for tag in tags if pattern.search(tag)]
    if not regions.issubset(pools):
        raise ProfileError('Missing region filter')
    reserved = set(pools) | {o['tag'] for o in base if o['tag'] not in examples}
    if node_names & reserved or len(node_names) != len(tags):
        raise ProfileError('Conflicting outbound tags')

    outbounds = []
    for out in base:
        name = out['tag']
        if name in examples or name in regions:
            continue
        if out['type'] == 'selector':
            group = groups.get(name, {})
            members = group.get('proxies', out['outbounds'])
            selected = []
            for member in members:
                if member in examples or (member in pools and not pools[member]):
                    continue
                selected.append(SB_DIRECT_TAG if member == '🔘 DIRECT' else member)
            if group.get('include-all') or examples.intersection(members):
                selected.extend(tags)
            out['outbounds'] = list(dict.fromkeys(selected))
            if not out['outbounds']:
                raise ProfileError('Empty selector')
        outbounds.append(out)
    for name, members in pools.items():
        if members:
            group = {**urltest, 'tag': name, 'outbounds': members}
            _tune_urltest(group)
            outbounds.append(group)
    config['outbounds'] = outbounds + nodes
    _validate_paths(config['outbounds'], pools, {n['name'] for n in stash['proxies']})
    # A rule targeting an absent region follows the main proxy, never a demo node.
    for rule in config['route']['rules']:
        if rule.get('outbound') in regions and not pools[rule['outbound']]:
            rule['outbound'] = config['route']['final']
    return json.dumps(config, ensure_ascii=False, indent=2) + '\n'
