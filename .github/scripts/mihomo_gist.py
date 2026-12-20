"""Derive Mihomo's node blocks from the same private snapshot as Stash."""
import yaml

from gist_yaml import load_gist_yaml


BANNER = '# Generated from snell.yaml. Edit that file to update nodes and subscriptions.\n'


def _dump(data):
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=10**9)


def _legacy_extras(previous, shared, providers):
    """Import independent Mihomo sources once. Never resurrect removed Snell nodes."""
    old = load_gist_yaml(previous)
    if not isinstance(old.get('proxies'), list):
        raise ValueError('Invalid legacy proxies')

    def independent(nodes):
        return [node for node in nodes if node['type'] != 'snell' and node not in shared]

    extras = {}
    if nodes := independent(old['proxies']):
        extras['proxies'] = nodes
    for name, provider in (old.get('proxy-providers') or {}).items():
        if provider['type'] == 'inline':
            payload = independent(provider['payload'])
            if not payload:
                continue
            provider = {**provider, 'payload': payload}
        if providers.get(name) != provider:
            extras.setdefault('proxy-providers', {})[name] = provider
    return extras


def node_blocks(source_text, stash_text, previous):
    """Return the Mihomo input blocks and original or once-extended snell.yaml."""
    source = load_gist_yaml(source_text)
    # Stash already resolved YAML anchors and validated/deduplicated top-level
    # and inline nodes. Keep these local so dialer-proxy can reference them.
    shared = yaml.safe_load(stash_text)['proxies']
    providers = {}
    for name, provider in (source.get('proxy-providers') or {}).items():
        if provider.get('type') == 'inline':
            continue
        item = {'type': 'http', **provider}
        if 'headers' in item:
            item['header'] = item.pop('headers')
        providers[name] = item

    if previous and not previous.startswith(BANNER) and 'mihomo-only' not in source:
        extras = _legacy_extras(previous, shared, providers)
        if extras:
            # Append instead of reserializing the user's comments, anchors and keys.
            source_text += '\n' + _dump({'mihomo-only': extras})
            source['mihomo-only'] = extras
            if load_gist_yaml(source_text) != source:
                raise ValueError('Cannot safely extend snell.yaml')

    extra = source.get('mihomo-only', {})
    if not isinstance(extra, dict) or set(extra) - {'proxies', 'proxy-providers'}:
        raise ValueError('Invalid Mihomo-only sources')
    nodes = list(shared)
    names = {node['name'] for node in nodes}

    def reserve(items):
        if not isinstance(items, list):
            raise ValueError('Expected a list of nodes')
        for node in items:
            if node['type'] == 'snell' or node['name'] in names:
                raise ValueError('Conflicting Mihomo-only node')
            names.add(node['name'])

    local = extra.get('proxies', [])
    reserve(local)
    nodes.extend(local)
    for name, provider in extra.get('proxy-providers', {}).items():
        if name in providers:
            raise ValueError('Conflicting provider names')
        if provider['type'] == 'inline':
            reserve(provider['payload'])
        providers[name] = provider

    blocks = {'proxies': nodes, 'proxy-providers': providers}
    text = _dump(blocks)
    if load_gist_yaml(text) != blocks:
        raise ValueError('Mihomo node conversion changed data')
    return text, source_text
