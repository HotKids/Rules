"""Standalone Stash generation reuses private node data without public output."""
import importlib.util
from pathlib import Path
import sys
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github/scripts'))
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
        expected = yaml.safe_load(self.base)
        for key in ('name', 'desc', 'author', 'category', 'icon'):
            expected.pop(key, None)
        self.assertEqual(actual, expected)
        tree = yaml.compose(text)
        sequence = next(value for key, value in tree.value if key.value == 'proxies')
        self.assertEqual(len(sequence.value), 2)
        self.assertTrue(all(node.flow_style and node.start_mark.line == node.end_mark.line
                            for node in sequence.value))
        self.assertEqual(renderer.render(self.base, yaml.safe_dump(source, allow_unicode=True)), text)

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
        expected = yaml.safe_load(self.base)['proxy-groups']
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
            for name in ('🇺🇳 Server', '📧 Mail', '⏱️ Speedtest'):
                self.assertIs(groups[name]['include-all'], True)
                self.assertNotIn('use', groups[name])
            self.assertNotIn('proxies', groups['🇺🇳 Server'])
            for name in ('📧 Mail', '⏱️ Speedtest'):
                self.assertEqual(groups[name]['proxies'], ['🔰 Proxy', '🔘 DIRECT'])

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
