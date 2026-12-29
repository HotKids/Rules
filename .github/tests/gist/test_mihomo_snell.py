"""Only synthetic Snell nodes and opaque placeholders belong in these tests."""
import unittest

import yaml

from support import ROOT
from gist_sync import snell


NODE = {'name': 'HK Test', 'type': 'snell', 'server': 'example.invalid',
        'port': 443, 'psk': 'test-only-key', 'version': 6, 'mode': 'default', 'tfo': True}
LINE = 'HK Test = snell, example.invalid, 443, psk=test-only-key, version=6'


class SnellSourceTests(unittest.TestCase):
    def test_migration_round_trip_preserves_order_types_and_relay_meaning(self):
        nodes = [
            dict(NODE, name='HK Direct', reuse=False),
            dict(NODE, name='🇭🇰 HK HKT', **{'dialer-proxy': '🇸🇱 Relay'}),
            dict(NODE, name='HK BAGE', **{'dialer-proxy': '🇸🇱 Relay'}),
            dict(NODE, name='US Test', **{'dialer-proxy': '🇺🇸 US Relay'}),
        ]
        native = snell.migrate(yaml.safe_dump({'proxies': nodes}))
        shared, proxies, mitm, groups, general = snell.parse(native)
        self.assertEqual(general, '')
        self.assertEqual(shared, {'proxies': nodes})
        self.assertIn('reuse=false', proxies)
        self.assertEqual(proxies.count('underlying-proxy="🇸🇱 Relay"'), 2)
        self.assertIn('underlying-proxy="🇺🇸 US Relay"', proxies)
        self.assertEqual(groups.strip(), '')
        self.assertIn('ca-passphrase', mitm)
        self.assertIn('ca-p12', mitm)
        self.assertFalse(any(line and not line.startswith('#') for line in mitm.splitlines()))

    def test_native_sections_keep_private_material_out_of_shared_nodes(self):
        proxy = LINE + ', user-key = "00091", tfo = false\n'
        group = 'Demo = select, policy-path=https://example.invalid/a?b=1&c=2\n'
        mitm = 'ca-passphrase = example-only\r\nca-p12 = TEST//OPAQUE==\r\nhostname = *.invalid\r\n'
        general = ('# Local control only\r\nhttp-api-tls=false\r\n'
                   'external-controller-access = 127.0.0.1:1\r\n'
                   'http-api = example-only==@127.0.0.1:65535\r\n'
                   'http-api-mcp = true\r\nhttp-api-web-dashboard = false\r\n')
        source = f'[General]\n{general}[Proxy]\n{proxy}[Proxy Group]\n{group}[MITM]\n{mitm}'
        shared, raw, cert, paths, settings = snell.parse(source)
        self.assertEqual(settings, general)
        self.assertEqual(raw, proxy)
        self.assertEqual(cert, mitm)
        self.assertEqual(paths, group)
        self.assertEqual(shared, {'proxies': [dict(name='HK Test', type='snell', server='example.invalid',
                                                   port=443, version=6, psk='test-only-key',
                                                   userkey='00091', tfo=False)]})

    def test_yaml_text_fields_and_optional_group(self):
        source = ('proxies: [{name: A, type: snell, server: 192.0.2.5, port: 80, '
                  'psk: 00000000000123, version: 6, user-key: 000123}]\n')
        native = snell.migrate(source)
        shared, _, _, group, _ = snell.parse(native.replace('[Proxy Group]', ''))
        self.assertEqual(shared['proxies'][0]['psk'], '00000000000123')
        self.assertEqual(shared['proxies'][0]['userkey'], '000123')
        self.assertEqual(group, '')

    def test_private_general_requires_loopback_and_known_unique_keys(self):
        for bad in ('dns-server = 127.0.0.1', 'http-api-mcp = 1', 'http-api-tls=true\nhttp-api-tls=false',
                    'external-controller-access = 0.0.0.0:6170', 'external-controller-access = 127.0.0.1:0',
                    'http-api = example-only@192.0.2.10:6171', 'http-api = @127.0.0.1:6171',
                    'http-api = example-only@127.0.0.1:65536', 'http-api = example-only@127.0.0.1:6171,extra',
                    'http-api = example-only@0.0.0.0:6171@127.0.0.1:6171', '[General]'):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as error:
                snell.parse(f'[Proxy]\n{LINE}\n[MITM]\n[General]\n{bad}\n')
            self.assertNotIn('example-only', str(error.exception))

    def test_old_template_groups_and_explicit_udp_switch(self):
        names = ['🇸🇱 Relay', '🇭🇰 HK Relay', '🇨🇳 TW Relay', '🇯🇵 JP Relay', '🇺🇸 US Relay', '🇪🇺 EU Relay']
        groups = [{'name': name, 'type': 'fallback', 'filter': 'Example', 'include-all': True,
                   'interval': 600, 'hidden': True, 'url': 'https://example.invalid/'} for name in names]
        groups[0].update(type='url-test', tolerance=50)
        node = dict(NODE, mode='unshaped', udp=False)
        legacy = {'proxies': [node], 'proxy-groups': groups, 'rules': ['MATCH,DIRECT']}
        native = snell.migrate(yaml.safe_dump(legacy))
        self.assertIn('udp-relay=false', native)
        self.assertEqual(snell.parse(native)[0], {'proxies': [node]})
        groups[0]['proxies'] = ['Custom']
        with self.assertRaises(ValueError):
            snell.migrate(yaml.safe_dump(legacy))

    def test_reject_lossy_legacy_inputs(self):
        for extra in ({'proxy-providers': {'Remote': {'type': 'http'}}}, {'mihomo-only': {}},
                      {'rules': ['MATCH,DIRECT', 'MATCH,REJECT']},
                      {'proxy-groups': [{'name': 'Custom'}]}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                snell.migrate(yaml.safe_dump({'proxies': [NODE], **extra}))
        for change in ({'psk': 'test-only-key, tfo=false'}, {'name': 'Bad\n[Rule]'},
                       {'type': 'ss'}, {'tls': True}, {'tfo': 1}, {'port': 0},
                       {'mode': 'unsupported'}, {'psk': ' padded-password '},
                       {'userkey': '000123', 'user-key': '000456'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                snell.migrate(yaml.safe_dump({'proxies': [{**NODE, **change}]}))

    def test_invalid_native_fields_never_expose_source_text(self):
        for line in ('', LINE + ', version=6', LINE + ', userkey=1, user-key=2',
                     LINE + ', bad=1', LINE + ', tfo=maybe', LINE + ', psk=another',
                     LINE + ', underlying-proxy="unfinished', LINE + ' #!IOS-ONLY',
                     LINE.replace('443', '65536'), LINE.replace('snell', 'ss'),
                     LINE + '\n' + LINE, LINE + '\n#!include remote.conf',
                     LINE + '\n[Rule]\nFINAL,DIRECT', LINE + '\n[Proxy]',
                     LINE + '\n[MITM]\nca-passphrase=test-only-key'):
            with self.subTest(line=line), self.assertRaises(ValueError) as error:
                snell.parse(f'[Proxy]\n{line}\n[MITM]\n')
            self.assertNotIn('test-only-key', str(error.exception))
        for bad in ('foo = test-only-key', 'ca-p12=a\nca-p12=b', '#!include source.conf'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                snell.parse(f'[Proxy]\n{LINE}\n[MITM]\n{bad}')


if __name__ == '__main__':
    unittest.main()
