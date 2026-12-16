"""Standalone Stash generation reuses private node data without public output."""
import importlib.util
from pathlib import Path
import sys
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github/scripts'))
from config_sync import stash
SPEC = importlib.util.spec_from_file_location('render_stash_gist', ROOT / '.github/scripts/render-stash-gist.py')
renderer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(renderer)


class StashGistTests(unittest.TestCase):
    def setUp(self):
        self.base = (ROOT / 'Clash/Script/MyStash.stoverride').read_text()
        self.nodes = [
            {'name': 'HK test', 'type': 'snell', 'server': 'example.invalid', 'port': 443,
             'psk': 'test-only # :', 'version': 5, 'udp': True, 'tfo': True},
            {'name': 'JP test', 'type': 'snell', 'server': 'example.invalid', 'port': 8443,
             'psk': 'test-only', 'version': 5, 'dialer-proxy': 'HK test'},
        ]

    def test_inline_payload_becomes_single_line_nodes_with_template_settings_unchanged(self):
        source = {'proxies': [], 'proxy-providers': {'Manual': {'type': 'inline', 'payload': self.nodes,
                   'health-check': {'enable': True, 'interval': 600}}}}
        text = renderer.render(self.base, yaml.safe_dump(source, allow_unicode=True))
        actual = yaml.safe_load(text)
        self.assertEqual(actual['proxies'], self.nodes)
        self.assertNotIn('proxy-providers', actual)
        for key in ('name', 'desc', 'author', 'category', 'icon'):
            self.assertNotIn(key, actual)
        self.assertNotIn('#!replace', text)
        self.assertNotIn('https://sub.hotkids.me', text)
        actual.pop('proxies')
        expected = yaml.safe_load(stash.stash_resolve_arguments(self.base))
        for key in ('name', 'desc', 'author', 'category', 'icon'):
            expected.pop(key, None)
        self.assertEqual(actual, expected)
        tree = yaml.compose(text)
        sequence = next(value for key, value in tree.value if key.value == 'proxies')
        self.assertEqual(len(sequence.value), 2)
        self.assertTrue(all(node.flow_style and node.start_mark.line == node.end_mark.line
                            for node in sequence.value))
        self.assertEqual(renderer.render(self.base, yaml.safe_dump(source, allow_unicode=True)), text)

    def test_optional_routes_are_override_arguments_with_expected_defaults(self):
        keys = ['streaming', 'cntv', 'apple', 'google', 'onedrive', 'microsoft', 'telegram',
                'aigc', 'crypto', 'finance', 'mail', 'speedtest', 'adguard']
        for file, disabled in (('Stash', {'speedtest'}), ('MyStash', {'speedtest', 'telegram'})):
            with self.subTest(file=file):
                text = (ROOT / f'Clash/Script/{file}.stoverride').read_text()
                config = yaml.safe_load(text)
                self.assertEqual(config['arguments-version'], 1)
                arguments = config['arguments']
                self.assertEqual(list(arguments), keys)
                names = {group['name'] for group in config['proxy-groups']}
                for key, spec in arguments.items():
                    values = ['false', 'true']
                    self.assertEqual(spec['type'], 'select')
                    self.assertEqual([option['label'] for option in spec['options']], ['开启', '关闭'])
                    self.assertEqual([option['value'] for option in spec['options']], values)
                    self.assertEqual(spec['default'], values[key in disabled])
                    marker = '${args.%s}' % key
                    rules = [rule for rule in config['rules'] if marker in rule]
                    self.assertTrue(rules)
                    group = rules[0].rsplit(',', 1)[1]
                    self.assertIn(group, names)
                    # 该组的规则全部受参数控制，其余策略组的规则不受影响
                    self.assertFalse([rule for rule in config['rules']
                                      if rule.endswith(',' + group) and marker not in rule])
                    # 同一参数既写入 hidden，又拼进规则集名称选择原规则集或占位规则集
                    target = next(g for g in config['proxy-groups'] if g['name'] == group)
                    self.assertEqual(target['hidden'], marker)
                    for rule in rules:
                        kind, provider, policy = rule.split(',')
                        self.assertEqual((kind, policy), ('RULE-SET', group))
                        self.assertTrue(provider.endswith('-' + marker))
                        name = provider[:-len(marker) - 1]
                        self.assertNotIn(name, config['rule-providers'])
                        self.assertNotIn('/Clash/Disabled.yaml', config['rule-providers'][name + '-false']['url'])
                        self.assertTrue(config['rule-providers'][name + '-true']['url'].endswith('/Clash/Disabled.yaml'))
                paths = [provider['path'] for provider in config['rule-providers'].values()]
                self.assertEqual(len(paths), len(set(paths)))
                self.assertEqual(text.count('${args.'), len(keys) + sum('${args.' in rule for rule in config['rules']))
                disabled_set = yaml.safe_load((ROOT / 'Clash/Disabled.yaml').read_text())
                self.assertEqual(disabled_set, {'payload': ['DOMAIN,disabled.invalid']})

    def test_resolving_arguments_restores_enabled_routes_and_drops_disabled_groups(self):
        resolved = stash.stash_resolve_arguments(self.base, 'MyStash')
        config = yaml.safe_load(resolved)
        self.assertNotIn('arguments', config)
        self.assertNotIn('arguments-version', config)
        self.assertNotIn('${args.', resolved)
        self.assertIn('# 通用设置', resolved)
        names = {group['name'] for group in config['proxy-groups']}
        self.assertFalse({'📬 Telegram', '⏱️ Speedtest'} & names)
        self.assertFalse({'Telegram', 'Speedtest'} & set(config['rule-providers']))
        self.assertIn('RULE-SET,Microsoft,Ⓜ️ Microsoft', config['rules'])
        self.assertFalse([rule for rule in config['rules'] if rule.endswith((',📬 Telegram', ',⏱️ Speedtest'))])
        self.assertEqual(stash.stash_resolve_arguments(resolved), resolved)
        # 已带参数的覆写再次叠加 overlay / 生成参数，结果不变
        lines = self.base.splitlines()
        plain, groups = stash._stash_strip_arguments(lines)
        self.assertEqual(len(groups), 13)
        self.assertNotIn('Disabled.yaml', '\n'.join(plain))
        self.assertIn('Telegram', yaml.safe_load('\n'.join(plain))['rule-providers'])
        self.assertEqual(stash._stash_optional_arguments(plain, {'📬 Telegram'}), lines)

    def test_top_nodes_and_multiple_inline_sources_preserve_order_and_identical_duplicates(self):
        source = {'proxies': self.nodes[:1], 'proxy-providers': {
            'A': {'type': 'inline', 'payload': self.nodes},
            'B': {'type': 'inline', 'payload': []}}}
        actual = yaml.safe_load(renderer.render(self.base, yaml.safe_dump(source)))
        self.assertEqual(actual['proxies'], self.nodes)
        source['proxy-providers']['A']['payload'][0] = {**self.nodes[0], 'psk': 'different-test'}
        with self.assertRaisesRegex(ValueError, 'Conflicting duplicate'):
            renderer.render(self.base, yaml.safe_dump(source))

    def test_dynamic_groups_keep_only_template_choices_when_nodes_change(self):
        providers = {name: {'type': 'http', 'url': 'https://example.invalid/' + name}
                     for name in ('Z', 'A')}
        expected = yaml.safe_load(stash.stash_resolve_arguments(self.base))['proxy-groups']
        for included in (self.nodes, self.nodes[:1], []):
            source = {'proxies': included, 'proxy-providers': providers}
            text = renderer.render(self.base, yaml.safe_dump(source, sort_keys=False))
            output = yaml.safe_load(text)
            self.assertIn('snell.yaml', text.splitlines()[0])
            self.assertNotIn('mihomo.yaml', text)
            self.assertEqual(output['proxies'], included)
            self.assertEqual(list(output['proxy-providers']), ['Z', 'A'])
            self.assertEqual(output['proxy-groups'], expected)
            groups = {group['name']: group for group in output['proxy-groups']}
            for name in ('🇺🇳 Server', '📧 Mail'):
                self.assertIs(groups[name]['include-all'], True)
                self.assertNotIn('use', groups[name])
            self.assertNotIn('proxies', groups['🇺🇳 Server'])
            self.assertEqual(groups['📧 Mail']['proxies'], ['🔰 Proxy', '🔘 DIRECT'])
            # 默认关闭的可选分流在独立配置里整组移除
            self.assertNotIn('⏱️ Speedtest', groups)
            self.assertNotIn('📬 Telegram', groups)

    def test_http_provider_uses_stash_headers_and_leaves_group_health_checks_to_template(self):
        source = {'proxies': self.nodes, 'proxy-providers': {'Remote': {
            'type': 'http', 'url': 'https://example.invalid/private?token=test-only', 'interval': 1234,
            'header': {'Authorization': ['Bearer test-only']},
            'health-check': {'enable': True, 'url': 'https://example.invalid/check'}}}}
        actual = yaml.safe_load(renderer.render(self.base, yaml.safe_dump(source)))
        self.assertEqual(actual['proxies'], self.nodes)
        self.assertEqual(actual['proxy-providers']['Remote'], {
            'url': 'https://example.invalid/private?token=test-only', 'interval': 1234,
            'headers': {'Authorization': ['Bearer test-only']}})

    def test_merged_node_secrets_keep_spelling_without_changing_typed_fields(self):
        source = ('defaults: &base {type: snell, server: example.invalid, port: &port 443, psk: 000123, udp: true}\n'
                  'proxies:\n  - {<<: *base, name: alpha}\n'
                  '  - {<<: *base, name: beta, psk: on}\n'
                  '  - {<<: *base, name: gamma, psk: *port}\n')
        nodes = yaml.safe_load(renderer.render(self.base, source))['proxies']
        self.assertEqual([node['psk'] for node in nodes], ['000123', 'on', '443'])
        for node in nodes:
            self.assertEqual(node['port'], 443)
            self.assertIs(node['udp'], True)

    def test_rejects_incomplete_snell_in_top_level_and_inline_nodes(self):
        for field in ('server', 'port', 'psk'):
            node = self.nodes[0].copy()
            del node[field]
            for source in ({'proxies': [node]}, {'proxy-providers': {'A': {'type': 'inline', 'payload': [node]}}}):
                with self.assertRaises(ValueError):
                    renderer.render(self.base, yaml.safe_dump(source))

    def test_unresolved_or_cyclic_dependencies_are_rejected(self):
        first, second = self.nodes
        for nodes in ([{'name': 'incomplete'}], [dict(first, name='🇺🇳 Server')],
                      [dict(first, name='DIRECT')], [second],
                      [{**first, 'dialer-proxy': 'HK test'}],
                      [{**first, 'dialer-proxy': 'JP test'}, second],
                      [{**first, 'dialer-proxy': '🇺🇳 Server'}]):
            with self.subTest(nodes=nodes), self.assertRaises(ValueError):
                renderer.render(self.base, yaml.safe_dump({'proxies': nodes}))

    def test_filtered_pool_only_closes_a_cycle_if_the_dialer_is_included(self):
        base = ('mode: rule\nproxy-groups:\n'
                '  - {name: pool, type: select, include-all: true, filter: "^JP"}\n'
                '  - {name: route, type: select, proxies: [pool]}\n')
        nodes = [{**self.nodes[0], 'dialer-proxy': 'route'}, {**self.nodes[0], 'name': 'JP clean'}]
        result = renderer.render(base, yaml.safe_dump({'proxies': nodes}))
        self.assertEqual(yaml.safe_load(result)['proxy-groups'], yaml.safe_load(base)['proxy-groups'])
        with self.assertRaisesRegex(ValueError, 'Cyclic'):
            renderer.render(base.replace('^JP', '^HK'), yaml.safe_dump({'proxies': nodes}))
        for option in ('exclude-filter: "^SG`^HK"', 'exclude-type: "Shadowsocks|VMess"'):
            filtered = base.replace('filter: "^JP"', option)
            nodes[0].update(type='ss', cipher='aes-128-gcm', password='test')
            result = renderer.render(filtered, yaml.safe_dump({'proxies': nodes}))
            self.assertEqual(yaml.safe_load(result)['proxy-groups'], yaml.safe_load(filtered)['proxy-groups'])

    def test_unsupported_sources_fail_without_silently_losing_nodes(self):
        for provider in ({'type': 'file', 'path': './unavailable.yaml'},
                         {'type': 'inline'}, {'type': 'inline', 'payload': None},
                         {'type': 'inline', 'payload': {}},
                         {'type': 'inline', 'payload': False},
                         {'type': 'inline', 'payload': self.nodes, 'override': {'udp': False}},
                         {'type': 'inline', 'payload': self.nodes, 'filter': 'HK'}):
            with self.subTest(provider=provider), self.assertRaises(ValueError):
                renderer.render(self.base, yaml.safe_dump({'proxy-providers': {'Manual': provider}}))


if __name__ == '__main__':
    unittest.main()
