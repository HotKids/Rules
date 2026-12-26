"""Read private node YAML without silently replacing data or coercing secrets."""
import yaml


_TEXT_FIELDS = {
    'psk', 'userkey', 'user-key', 'password', 'username', 'uuid', 'token', 'auth-str', 'obfs-password',
    'private-key', 'public-key', 'pre-shared-key', 'short-id',
}


class _GistLoader(yaml.SafeLoader):
    def compose_mapping_node(self, anchor):
        mapping = super().compose_mapping_node(anchor)
        # Check explicit keys before PyYAML flattens << defaults into this map.
        seen = set()
        for index, (key, value) in enumerate(mapping.value):
            if not isinstance(key, yaml.ScalarNode):
                raise yaml.YAMLError('Expected a scalar configuration key')
            name = '<<' if key.tag == 'tag:yaml.org,2002:merge' else self.construct_object(key)
            if name in seen:
                raise yaml.YAMLError('Duplicate configuration key')
            seen.add(name)
            if name in _TEXT_FIELDS and isinstance(value, yaml.ScalarNode) and value.value:
                # Copy just this occurrence: the same anchor may have a typed use elsewhere.
                mapping.value[index] = (key, yaml.ScalarNode('tag:yaml.org,2002:str', value.value))
        return mapping


def load_gist_yaml(text):
    return yaml.load(text, Loader=_GistLoader)


# Only enforce common required fields. Client-specific protocols stay with
# their own core. In particular Stash does not inherit Mihomo's Snell limit.
_REQUIRED = {
    'snell': ('psk',), 'ss': ('cipher', 'password'), 'trojan': ('password',),
    'vmess': ('uuid',), 'vless': ('uuid',), 'http': (), 'socks5': (),
}


def validate_node(node, *, mihomo=False):
    def text(key):
        return isinstance(node.get(key), str) and node[key].strip()

    if not isinstance(node, dict) or not text('name') or not text('type'):
        raise ValueError('Invalid node definition')
    kind = node['type']
    if kind in _REQUIRED:
        port = str(node.get('port', ''))
        if (not text('server') or not port.isascii() or not port.isdecimal()
                or not 1 <= int(port) <= 65535 or not all(map(text, _REQUIRED[kind]))):
            raise ValueError('Incomplete node definition')
    if mihomo and kind == 'snell' and str(node.get('version', 1)) not in {'1', '2', '3', '4', '5', '6'}:
        raise ValueError('Unsupported Mihomo Snell version')
    if mihomo and kind == 'snell' and 'user-key' in node:
        # Standalone manual blocks are preserved verbatim. Do not silently
        # pass an unsupported alias through to the core.
        raise ValueError('Use userkey for manual Mihomo Snell nodes')


def validate_mihomo_nodes(nodes, providers, groups):
    reserved = {'DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE', 'GLOBAL'}
    reserved.update(group['name'] for group in groups)
    targets = reserved.union(n['name'] for n in nodes)
    candidates = list(nodes)
    for provider in providers.values():
        kind = provider.get('type')
        field = {'http': 'url', 'file': 'path'}.get(kind)
        if kind == 'inline':
            candidates.extend(provider['payload'])
        elif not field or not isinstance(provider.get(field), str) or not provider[field].strip():
            raise ValueError('Invalid provider source')
    for node in candidates:
        validate_node(node, mihomo=True)
        if node['name'] in reserved:
            raise ValueError('Reserved node name')
        if 'dialer-proxy' in node and (node['dialer-proxy'] not in targets
                                       or node['dialer-proxy'] == node['name']):
            raise ValueError('Unresolved dialer-proxy')
