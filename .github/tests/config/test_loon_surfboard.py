"""Offline checks for Loon and Surfboard profile generation."""
import re
import unittest

from support import ROOT
from config_sync import loon, parser, surfboard
from config_sync.common import parse_group_line


class LoonProfileTests(unittest.TestCase):
    def test_auto_test_parameters_preserve_explicit_filter_overrides(self):
        groups = [
            'HK = smart, interval=600, tolerance=50, hidden=1',
            'TW = smart, interval=300, tolerance=0',
            'JP = smart, interval=120, tolerance=30',
            'US = smart',
        ]
        filters = {'HK': 'FilterHK', 'TW': 'FilterTW', 'JP': 'FilterJP,interval=900', 'US': 'FilterUS'}
        self.assertEqual(loon.gen_loon_proxy_groups(groups, [], None, filters).splitlines(), [
            '[Proxy Group]',
            'HK = url-test,FilterHK,interval=600,tolerance=50',
            'TW = url-test,FilterTW,interval=300,tolerance=0',
            'JP = url-test,FilterJP,interval=900,tolerance=30',
            'US = url-test,FilterUS',
        ])

    def test_ssh_is_not_promoted_above_an_earlier_rule_or_broadened(self):
        ssh = 'AND,((DEST-PORT,22),(PROTOCOL,TCP)),Local'
        proxies = ['Local = direct']
        self.assertEqual(loon._loon_ssh_rule(['# SSH', ssh], proxies), ssh)
        for rules in (
            ['RULE-SET,LAN,Proxy', ssh], ['# ' + ssh], [ssh.replace('22', '2222')],
            [ssh.replace('TCP', 'UDP')], [ssh.replace('Local', 'Proxy')], ['DEST-PORT,22,Local'],
        ):
            with self.subTest(rules=rules):
                self.assertEqual(loon._loon_ssh_rule(rules, proxies), '')

    def test_published_local_rules_follow_surge(self):
        _, _, rules, _, _ = parser.parse_surge_profile(ROOT / 'Surge/Profile.conf')
        source = [rule for rule in rules if not rule.startswith('#')]
        profile = (ROOT / 'Surge/Balloon.lcf').read_text()
        section = profile.split('[Rule]\n')[1].split('[Remote Rule]')[0]
        active = [line for line in section.splitlines() if line and not line.startswith('#')]
        self.assertEqual(active[0], source[0])
        self.assertIn('((DEST-PORT,22),(PROTOCOL,TCP))', active[0])
        self.assertEqual(active[-1], ','.join(source[-1].split(',')[:2]))


class SurfboardProfileTests(unittest.TestCase):
    def test_regions_import_nodes_and_match_full_names(self):
        profile = (ROOT / 'Surge/Surfboard.conf').read_text()
        groups = [parse_group_line(line) for line in profile.splitlines() if ' = url-test,' in line]
        samples = {
            '🇭🇰 Hong Kong': 'Transit hk01 Pro', '🇨🇳 Taiwan': 'Edge TW2 Premium',
            '🇸🇬 Singapore': 'Edge SG3 Premium', '🇯🇵 Japan': 'Edge JP4 Premium',
            '🇺🇸 America': 'Edge US5 Premium',
        }
        self.assertCountEqual([group['name'] for group in groups], samples.keys())
        for group in groups:
            with self.subTest(region=group['name']):
                params = group['params']
                self.assertEqual(group['proxies'], [])
                self.assertEqual(params['include-other-group'], '"🇺🇳 Server"')
                self.assertEqual(params['include-all-proxies'], 'false')
                pattern = re.compile(params['policy-regex-filter'])
                hits = [name for name, sample in samples.items() if pattern.fullmatch(sample)]
                self.assertEqual(hits, [group['name']])
                self.assertIsNone(pattern.fullmatch('Server'))

    def test_full_match_preserves_alternation_and_anchors(self):
        for pattern in ['HK|Hong Kong', '(?i)^hk', 'HK$', r'\bHK\d+\b']:
            for name in ['HK', 'hk01', 'Edge HK1 Premium', 'Edge Hong Kong', 'TW']:
                with self.subTest(pattern=pattern, name=name):
                    actual = re.fullmatch(surfboard._surfboard_filter(pattern), name)
                    self.assertEqual(bool(actual), bool(re.search(pattern, name)))

    def test_snell_v6_preserves_native_mode_and_underlying_proxy(self):
        node = ('Exit = snell, exit.example.invalid, 443, psk=synthetic-only, version=6, '
                'mode=unshaped, underlying-proxy=Relay, udp-relay=false')
        text = surfboard.gen_surfboard_profile(
            ['Relay = socks5, relay.example.invalid, 1080', node], [], ['FINAL,Exit'], [])
        self.assertIn(node, text.splitlines())
