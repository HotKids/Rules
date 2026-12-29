"""Read native Snell.conf and migrate the shared nodes from the previous Gist source."""
import re

from .nodes import load_gist_yaml, validate_node


_RELAY = '🇸🇱 Relay'
_SECTIONS = {'[Proxy]', '[Proxy Group]', '[MITM]', '[General]'}
_GENERAL_SWITCHES = {'http-api-mcp', 'http-api-tls', 'http-api-web-dashboard'}
_MITM_KEYS = {'ca-p12', 'ca-passphrase', 'hostname', 'skip-server-cert-verify', 'h2',
              'auto-quic-block', 'client-source-address', 'client-process'}
_FIELDS = {'psk': 'psk', 'version': 'version', 'user-key': 'userkey', 'mode': 'mode',
           'reuse': 'reuse', 'tfo': 'tfo', 'udp-relay': 'udp', 'underlying-proxy': 'dialer-proxy'}
_SWITCHES = {'tfo', 'reuse', 'udp'}


def _sections(text):
    parts, current = {}, None
    for line in text.splitlines(keepends=True):
        item = line.strip()
        if item.startswith('['):
            if item not in _SECTIONS or item in parts:
                raise ValueError('Unexpected or duplicate Snell.conf section')
            current = parts[item] = []
        elif item.startswith('#!') or '\0' in line:
            raise ValueError('Snell.conf cannot contain directives or NUL bytes')
        elif current is not None:
            current.append(line)
        elif item and not item.startswith(('#', '//')):
            raise ValueError('Expected a Snell.conf section')
    if not {'[Proxy]', '[MITM]'} <= parts.keys():
        raise ValueError('Missing required Snell.conf section')
    return parts


def _value(text):
    value = text.strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if not value or not value.isprintable() or value != value.strip() or '"' in value or '#!' in value:
        raise ValueError('Invalid Snell field')
    return value


def _node(line):
    name, _, definition = line.partition('=')
    fields = definition.split(',')
    if len(fields) < 4 or fields[0].strip() != 'snell' or ',' in name:
        raise ValueError('Expected a Snell node')
    server, port = map(_value, fields[1:3])
    if not re.fullmatch(r'[0-9]{1,5}', port) or re.search(r'[\s=/]', server):
        raise ValueError('Invalid Snell endpoint')
    node = {'name': _value(name), 'type': 'snell', 'server': server, 'port': int(port)}
    for option in fields[3:]:
        key, _, raw = option.partition('=')
        key = key.strip()
        field = 'userkey' if key == 'userkey' else _FIELDS.get(key)
        if not field or field in node:
            raise ValueError('Unsupported or duplicate Snell option')
        value = _value(raw)
        if field in _SWITCHES:
            if value not in {'true', 'false'}:
                raise ValueError('Expected a boolean Snell option')
            value = value == 'true'
        elif field == 'version':
            if value not in {'4', '5', '6'}:
                raise ValueError('Unsupported shared Snell version')
            value = int(value)
        node[field] = value
    if 'version' not in node or ('mode' in node and (
            node['version'] != 6 or node['mode'] not in {'default', 'unshaped'})):
        raise ValueError('Unsupported Snell version or mode')
    validate_node(node, mihomo=True)
    return node


def _check_general(lines):
    seen = set()
    for line in lines:
        if not line.strip() or line.lstrip().startswith(('#', '//')):
            continue
        key, _, value = line.partition('=')
        key, value = key.strip(), value.strip()
        if key in seen:
            raise ValueError('Duplicate General field')
        seen.add(key)
        if key in _GENERAL_SWITCHES:
            if value not in {'true', 'false'}:
                raise ValueError('Invalid General switch')
        elif key in {'external-controller-access', 'http-api'}:
            prefix = r'[^\s@,]+@' if key == 'http-api' else ''
            match = re.fullmatch(prefix + r'127\.0\.0\.1:([0-9]{1,5})', value)
            if not match or not 1 <= int(match[1]) <= 65535:
                raise ValueError('Invalid loopback control endpoint')
        else:
            raise ValueError('Unsupported General field')


def parse(conf_text: str) -> tuple[dict, str, str, str, str]:
    """Return shared nodes and the private Proxy, MITM, Proxy Group and General bodies."""
    parts = _sections(conf_text)
    nodes, names = [], set()
    for line in parts['[Proxy]']:
        if not line.strip() or line.lstrip().startswith(('#', '//')):
            continue
        node = _node(line)
        if node['name'] in names:
            raise ValueError('Duplicate Snell node name')
        names.add(node['name'])
        nodes.append(node)
    if not nodes:
        raise ValueError('Empty Snell proxy list')

    # Validate only the MITM keys. Opaque values stay in the Surge body verbatim.
    seen = set()
    for line in parts['[MITM]']:
        if not line.strip() or line.lstrip().startswith(('#', '//')):
            continue
        key, separator, _ = line.partition('=')
        key = key.strip()
        if not separator or key not in _MITM_KEYS or key in seen:
            raise ValueError('Unsupported or duplicate MITM field')
        seen.add(key)
    general = parts.get('[General]', [])
    _check_general(general)
    return ({'proxies': nodes}, ''.join(parts['[Proxy]']), ''.join(parts['[MITM]']),
            ''.join(parts.get('[Proxy Group]', [])), ''.join(general))


def _check_legacy(source):
    if (not isinstance(source, dict) or set(source) - {'proxies', 'proxy-groups', 'rules'}
            or not isinstance(source.get('proxies'), list)):
        raise ValueError('Cannot migrate independent providers or other private inputs')
    # The previous sample carried unused Relay selectors. Only the recognized
    # shape can be discarded. Client groups and rules come from the templates.
    groups = source.get('proxy-groups', [])
    if not isinstance(groups, list) or source.get('rules', []) not in ([], ['MATCH,DIRECT']):
        raise ValueError('Cannot migrate custom legacy rules or groups')
    if groups:
        expected = {_RELAY, '🇭🇰 HK Relay', '🇨🇳 TW Relay', '🇯🇵 JP Relay', '🇺🇸 US Relay', '🇪🇺 EU Relay'}
        for group in groups:
            if not isinstance(group, dict) or group.get('name') not in expected:
                raise ValueError('Unexpected legacy group')
            name = group['name']
            expected.remove(name)
            keys = {'filter', 'hidden', 'include-all', 'interval', 'name', 'type', 'url'}
            if name == _RELAY:
                keys.add('tolerance')
            if set(group) != keys or group['type'] != ('url-test' if name == _RELAY else 'fallback'):
                raise ValueError('Cannot migrate custom legacy groups')
        if expected:
            raise ValueError('Incomplete legacy group set')


def _line(node):
    fields = [f"{node['name']} = snell", node['server'], str(node['port'])]
    for key, field in _FIELDS.items():
        if field not in node:
            continue
        value = node[field]
        if isinstance(value, bool):
            value = str(value).lower()
        elif field == 'dialer-proxy':
            value = f'"{value}"'
        fields.append(f'{key}={value}')
    return ', '.join(fields)


def migrate(yaml_text: str) -> str:
    """One-time conversion. Never reserialize the native source after migration."""
    try:
        source = load_gist_yaml(yaml_text)
        _check_legacy(source)
        lines = ['[Proxy]']
        for node in source['proxies']:
            validate_node(node)
            if 'user-key' in node:
                alias = node.pop('user-key')
                if 'userkey' in node and node['userkey'] != alias:
                    raise ValueError('Conflicting Snell user keys')
                node['userkey'] = alias
            if any(type(node[k]) is not bool for k in _SWITCHES & node.keys()):
                raise ValueError('Invalid boolean type')
            lines.append(_line(node))
        lines.extend(['', '[Proxy Group]', '', '[MITM]',
                      '# Add ca-passphrase and ca-p12 here when ready. Only Surge uses this section.', ''])
        result = '\n'.join(lines)
        if parse(result)[0]['proxies'] != source['proxies']:
            raise ValueError('Node data changed during migration')
        return result
    except Exception:
        # YAML exceptions can contain entire private lines.
        raise ValueError('Cannot migrate snell.yaml to Snell.conf without data loss') from None
