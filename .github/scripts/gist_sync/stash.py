#!/usr/bin/env python3
"""Build standalone Stash YAML from MyStash and the private Gist's snell.yaml."""
from graphlib import CycleError, TopologicalSorter
import re

import yaml

from config_sync.stash import stash_resolve_arguments
from .nodes import load_gist_yaml, validate_node


_METADATA = {'name', 'desc', 'author', 'category', 'icon'}
_BUILTINS = {'DIRECT', 'REJECT', 'REJECT-DROP', 'REJECT-TINYGIF', 'PASS', 'GLOBAL'}


class _FlowDumper(yaml.SafeDumper):
    pass


_FlowDumper.add_representer(str, lambda dumper, value:
    dumper.represent_scalar('tag:yaml.org,2002:str', value,
                           style='"' if value.splitlines() != [value] else None))


def _flow(value):
    return yaml.dump(value, Dumper=_FlowDumper, allow_unicode=True,
                     default_flow_style=True, sort_keys=False, width=10**9).rstrip()


def _matches(pattern, name):
    try:
        return any(re.search(part, name) for part in pattern.split('`'))
    except re.error:
        raise ValueError('Cannot verify Stash group filter') from None


def _group_dependencies(group, nodes, chained):
    # https://stash.wiki/proxy-protocols/proxy-groups
    # filter applies only to imported nodes; exclusions apply to all members.
    members = set(group.get('proxies', []))
    if group.get('include-all') or group.get('include-all-proxies'):
        # Only nodes with outgoing dependencies can close a cycle.
        pattern = group.get('filter')
        members.update(name for name in chained if not pattern or _matches(pattern, name))
    exclude = group.get('exclude-filter')
    types = {item.strip().lower() for item in group.get('exclude-type', '').split('|')}
    for name in members:
        if exclude and _matches(exclude, name):
            continue
        if name in nodes:
            kind = nodes[name]['type'].lower()
            if {'ss': 'shadowsocks', 'ssr': 'shadowsocksr'}.get(kind, kind) in types:
                continue
        yield name


def _validate_dependencies(groups, nodes):
    group_names = {group['name'] for group in groups}
    policies = group_names | nodes.keys()
    if len(group_names) != len(groups) or group_names & nodes.keys() or _BUILTINS & policies:
        raise ValueError('Conflicting Stash policy names')
    known = policies | _BUILTINS
    graph = TopologicalSorter()
    chained = {name: node['dialer-proxy'] for name, node in nodes.items() if 'dialer-proxy' in node}
    for name, target in chained.items():
        if not isinstance(target, str) or target not in known:
            raise ValueError('Unknown dialer-proxy target')
        graph.add(name, target)
    for group in groups:
        if set(group.get('proxies', [])) - known:
            raise ValueError('Unknown Stash group member')
        graph.add(group['name'], *_group_dependencies(group, nodes, chained))
    try:
        graph.prepare()
    except CycleError:
        raise ValueError('Cyclic Stash proxy dependencies') from None


def render(stash_base_text: str, snell_text: str, *, source_name='snell.yaml') -> str:
    try:
        # 独立配置不展开覆写参数：按默认值还原，默认关闭的可选分流整组移除。
        stash_base_text = stash_resolve_arguments(stash_base_text, 'MyStash')
        base = load_gist_yaml(stash_base_text)
        source = load_gist_yaml(snell_text)
    except yaml.YAMLError:
        raise ValueError('Cannot parse the Stash base or private node sources') from None
    if not isinstance(base, dict) or not isinstance(source, dict):
        raise ValueError('Configuration must be a mapping')
    if 'proxies' in base or 'proxy-providers' in base:
        raise ValueError('The Stash override must inherit its node sources')
    nodes, by_name, remote = [], {}, {}

    def add_nodes(items):
        if not isinstance(items, list):
            raise ValueError('Node sources must contain a list')
        for node in items:
            validate_node(node)
            # Normalize before comparing top-level and inline definitions.
            if node['type'] == 'snell' and 'user-key' in node:
                node = node.copy()
                alias = node.pop('user-key')
                if 'userkey' in node and node['userkey'] != alias:
                    raise ValueError('Conflicting Snell user keys')
                node['userkey'] = alias
            name = node['name']
            if name in by_name:
                if by_name[name] != node:
                    raise ValueError('Conflicting duplicate node definitions')
                continue
            nodes.append(node)
            by_name[name] = node

    if 'proxies' not in source and not source.get('proxy-providers'):
        raise ValueError('Missing node sources in snell.yaml')
    add_nodes(source.get('proxies', []))
    providers = source.get('proxy-providers')
    providers = providers if providers is not None else {}
    if not isinstance(providers, dict):
        raise ValueError('Invalid provider mapping')
    for name, provider in providers.items():
        if not isinstance(provider, dict):
            raise ValueError('Invalid provider definition')
        kind = provider.get('type', 'http')
        if kind == 'inline':
            if set(provider) - {'type', 'payload', 'health-check'}:
                raise ValueError('Unsupported inline provider options')
            add_nodes(provider.get('payload'))
            continue
        if kind != 'http' or not isinstance(provider.get('url'), str) or not provider['url']:
            raise ValueError('Stash requires inline nodes or an HTTP provider URL')
        allowed = {'type', 'url', 'path', 'interval', 'filter', 'header', 'headers', 'health-check'}
        if set(provider) - allowed:
            raise ValueError('Unsupported remote provider options')
        item = {key: value for key, value in provider.items() if key not in {'type', 'header', 'health-check'}}
        if 'header' in provider:
            if 'headers' in provider and provider['header'] != provider['headers']:
                raise ValueError('Conflicting provider headers')
            item['headers'] = provider['header']
        # Stash health checks are managed by the groups from MyStash.stoverride.
        remote[name] = item

    _validate_dependencies(base.get('proxy-groups', []), by_name)
    lines = [line for line in stash_base_text.splitlines()
             if not re.match(r'^(?:name|desc|author|category|icon):', line)]
    text = re.sub(r'[ \t]+#!(?:replace|override|append)\b', '', '\n'.join(lines))
    prefix, separator, suffix = text.partition('\nproxy-groups:')
    if not separator:
        raise ValueError('Missing Stash proxy groups')
    group_text = 'proxy-groups:' + suffix
    marker = re.search(r'(?m)^# 服务器订阅配置\s*$', prefix)
    if marker:
        prefix = prefix[:marker.start()]
    out = [f'# 来源：Clash/Script/MyStash.stoverride，节点来自同一 Gist 的 {source_name}。',
           f'# 请在 {source_name} 维护节点，再运行同步 Action 更新本文件。',
           prefix.strip(), '', f'# 节点（自动同步自 {source_name}）']
    if nodes:
        out.append('proxies:')
        out.extend('  - ' + _flow(node) for node in nodes)
    else:
        out.append('proxies: []')
    if remote:
        out.extend(['', f'# 远程代理集（自动同步自 {source_name}）', 'proxy-providers:'])
        out.extend('  ' + _flow(name).removesuffix('\n...') + ': ' + _flow(item)
                   for name, item in remote.items())
    out.extend(['', group_text])
    result = '\n'.join(out).rstrip() + '\n'
    expected = {key: value for key, value in base.items() if key not in _METADATA}
    expected['proxies'] = nodes
    if remote:
        expected['proxy-providers'] = remote
    try:
        actual = yaml.safe_load(result)
    except yaml.YAMLError:
        raise ValueError('Generated Stash configuration is invalid') from None
    if actual != expected:
        raise ValueError('Generated Stash configuration differs from its sources')
    return result
