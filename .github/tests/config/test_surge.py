"""Check the public Surge profile against its shared and native inputs."""
import re
import unittest
from urllib.parse import unquote

from support import ROOT
from config_sync import surge
from config_sync.common import parse_group_line
from config_sync.profile_module import _sections, _settings


PROFILE = (ROOT / 'Surge/Profile.conf').read_text(encoding='utf-8')


def groups(rendered):
    lines = _sections(rendered)['Proxy Group']
    return {group['name']: group for line in lines
            if not line.startswith('#') and (group := parse_group_line(line))}


class SurgeTests(unittest.TestCase):
    def test_profile_tracks_public_sections_without_certificates_or_managed_url(self):
        changed = PROFILE.replace('test-timeout = 5', 'test-timeout = 7').replace(
            'FINAL,🔰 Proxy,dns-failed', 'FINAL,🔘 DIRECT,dns-failed')
        result = surge.render(changed)
        actual, original = _sections(result), _sections(changed)
        for section in ['Host', 'Ponte']:
            self.assertEqual(actual[section], original[section])
        inherited = iter(actual['Rule'])
        for rule in original['Rule']:
            self.assertIn(rule, inherited)
        self.assertNotIn('Script', actual)
        proxies = original['Proxy'].copy()
        proxies.remove('🔘 DIRECT = direct')
        self.assertEqual(actual['Proxy'], ['🔘 DIRECT = direct', *proxies])
        self.assertEqual(_settings(actual['General']), {
            k: v for k, v in _settings(original['General']).items()
            if not k.startswith(('http-api', 'external-controller-access'))
        })
        self.assertEqual(_settings(actual['MITM']), {
            k: v for k, v in _settings(original['MITM']).items()
            if k not in {'ca-p12', 'ca-passphrase'}
        })
        self.assertNotIn('#!MANAGED-CONFIG', result)
        self.assertNotIn('#!include', result)
        self.assertNotIn('ca-p12', result)
        self.assertNotIn('ca-passphrase', result)
        self.assertEqual(surge.render(PROFILE), (ROOT / 'Surge/MySurge.conf').read_text(encoding='utf-8'))

    def test_script_definitions_survive_removal_of_the_module_catalog(self):
        script = 'Example = type=cron, cronexp="0 8 * * *", script-path=example.js'
        source = PROFILE.replace('[MITM]', script + '\n\n[MITM]')
        self.assertEqual(_sections(surge.render(source))['Script'], [script, ''])

    def test_streaming_rules_precede_the_shared_list_and_follow_device_requirements(self):
        rendered = surge.render(PROFILE)
        policies = groups(rendered)
        rules = _sections(rendered)['Rule']
        original = _sections(PROFILE)['Rule']
        anchor = next(line for line in original if '/Streaming.list,🎬 Streaming,' in line)
        start, end = original.index(anchor), rules.index(anchor)
        self.assertEqual(rules[:start], original[:start])
        inserted = [line for line in rules[start:end] if not line.startswith('#')]
        services = [('🔴 YouTube', 'YouTube'), ('⚫️ Netflix', 'Netflix'),
                    ('🔵 Disney+', 'Disney+'), ('🟣 HBO Max', 'HBO_Max')]
        expected = []
        for name, file in services:
            path = f'Surge/RULE-SET/{file}.list'
            self.assertTrue((ROOT / path).is_file())
            expected.append(f'RULE-SET,https://raw.githubusercontent.com/HotKids/Rules/master/{path},'
                            f'{name},extended-matching ' + policies[name]['requirement'])
        self.assertEqual(inserted, expected)

    def test_apns_routes_only_on_ios_before_general_apple_rules(self):
        rendered = surge.render(PROFILE)
        rules = _sections(rendered)['Rule']
        name = '👁️‍🗨️ APNs'
        line = ('RULE-SET,https://raw.githubusercontent.com/HotKids/Rules/master/Surge/RULE-SET/'
                f'Apple/APNS.list,{name},extended-matching ' + groups(rendered)[name]['requirement'])
        self.assertEqual(rules.count(line), 1)
        self.assertLess(rules.index(line), rules.index('# >> Apple Services'))

    def test_antiip_uses_the_shared_geoloc_list_before_general_fallbacks(self):
        rules = _sections(surge.render(PROFILE))['Rule']
        targets = [line for line in rules if ',🥷 AntiIP' in line]
        self.assertEqual(targets, [
            'RULE-SET,https://raw.githubusercontent.com/HotKids/Rules/master/Surge/RULE-SET/'
            'GeoLoc.list,🥷 AntiIP,extended-matching'
        ])
        self.assertLess(rules.index(targets[0]), rules.index('# > Speedtest'))

    def test_service_headings_follow_their_sections(self):
        lines = _sections(surge.render(PROFILE))['Proxy Group']
        for group, title in (
            ('🔴 YouTube', '> YouTube'), ('⚫️ Netflix', '> Netflix'),
            ('🔵 Disney+', '> Disney+'), ('🟣 HBO Max', '> HBO Max'),
            ('👁️‍🗨️ APNs', '> APNs'), ('🥷 AntiIP', 'SNS'),
        ):
            with self.subTest(group=group):
                i = next(i for i, line in enumerate(lines) if line.startswith(group + ' = '))
                self.assertEqual(lines[i-2:i], ['', '# ' + title])

    def test_shared_regions_and_surge_candidates_keep_their_order(self):
        policies = groups(surge.render(PROFILE))
        defaults = groups(PROFILE)
        stream = policies['🎬 Streaming']['proxies']
        expected = defaults['🎬 Streaming']['proxies'].copy()
        at = expected.index('🇺🇸 America') + 1
        expected[at:at] = ['🇬🇧 England', '🇩🇪 Germany']
        self.assertEqual(stream, expected)
        for name in ('🔴 YouTube', '⚫️ Netflix', '🔵 Disney+', '🟣 HBO Max'):
            self.assertEqual(policies[name]['proxies'], stream)
        for name in ('🔍 Google', '📬 Telegram'):
            with self.subTest(group=name):
                self.assertEqual(policies[name]['proxies'], defaults[name]['proxies'])
        self.assertEqual(policies['🤖 AIGC']['proxies'][1], '🇩🇪 Germany')
        self.assertEqual(policies['🚧 AdGuard']['params']['policy-path'],
                         'https://raw.githubusercontent.com/HotKids/Rules/master/Surge/ADVERTISING.list')
        for name in stream:
            if name in ('🔰 Proxy', '🇺🇳 Server'):
                continue
            self.assertEqual(policies[name]['type'], 'fallback')
            self.assertEqual(policies[name]['params']['timeout'], '3')
            self.assertEqual(policies[name]['params']['no-alert'], '1')
        for name in ['🥷 AntiIP', '📧 Mail', '⏱️ Speedtest', '🏠 Gateway']:
            self.assertEqual(policies[name]['params']['include-all-proxies'], 'true')

    def test_device_requirements_are_separate_from_candidates_and_icons(self):
        rendered = surge.render(PROFILE)
        policies = groups(rendered)
        mac = "#!REQUIREMENT DEVICE_MODEL=='Mac16,10'"
        expected = {name: mac for name in ('🔴 YouTube', '⚫️ Netflix', '🔵 Disney+', '🟣 HBO Max')}
        expected['👁️‍🗨️ APNs'] = '#!IOS-ONLY'
        self.assertEqual({name: group['requirement'] for name, group in policies.items()
                          if 'requirement' in group}, expected)
        for name, directive in expected.items():
            line = next(line for line in rendered.splitlines() if line.startswith(name + ' = '))
            self.assertTrue(line.endswith(' ' + directive))
            self.assertEqual(surge.format_group(policies[name]), line)
            self.assertNotIn('#!', policies[name]['params']['icon-url'])

    def test_shared_relay_pools_do_not_switch_by_network(self):
        policies = groups(surge.render(PROFILE))
        def matches(name, candidate):
            return re.search(policies[name]['params']['policy-regex-filter'], candidate) is not None
        self.assertTrue(matches('🇭🇰 Hong Kong', 'HK Node'))
        self.assertFalse(matches('🇭🇰 Hong Kong', 'HK Pro'))
        self.assertTrue(matches('🇭🇰 HK Relay', 'HK Pro'))
        self.assertTrue(matches('🇬🇧 England', 'UK Node'))
        relays = ['🇸🇱 Relay', '🇭🇰 HK Relay', '🇨🇳 TW Relay', '🇯🇵 JP Relay', '🇺🇸 US Relay', '🇪🇺 EU Relay']
        self.assertEqual([name for name in policies if 'Relay' in name], relays)
        self.assertTrue(matches('🇸🇱 Relay', 'JP Pro'))
        self.assertFalse(matches('🇸🇱 Relay', 'HK HKT'))
        self.assertEqual(policies['🇸🇱 Relay']['params']['tolerance'], '50')
        for name in relays:
            self.assertEqual(policies[name]['type'], 'url-test' if name == '🇸🇱 Relay' else 'fallback')
            self.assertEqual(policies[name]['params']['interval'], '300')
            self.assertEqual(policies[name]['params']['hidden'], '1')
        self.assertEqual(policies['👁️‍🗨️ APNs']['params']['"TYPE:CELLULAR"'], '🔘 DIRECT')

    def test_public_profile_rejects_nodes_and_dangling_candidates(self):
        for profile in (PROFILE.replace('[Proxy]', '[Proxy]\nSynthetic = snell, 192.0.2.1, 443'),
                        PROFILE.replace('🇭🇰 Hong Kong,', 'Missing,', 1),
                        PROFILE.replace('FINAL,🔰 Proxy,dns-failed', 'FINAL,Missing,dns-failed'),
                        PROFILE.replace('server-proxy-name = 🏠 Gateway', 'server-proxy-name = Missing'),
                        PROFILE.replace('[Proxy]', '[Proxy]\n#!include Snell.conf'),
                        PROFILE.replace('[Proxy Group]', '[Proxy Group]\n🔰 Proxy = select, DIRECT')):
            with self.assertRaises(ValueError):
                surge.render(profile)

    def test_icons_use_fastly_and_exist_in_the_repository(self):
        base = 'https://fastly.jsdelivr.net/gh/HotKids/Rules@master/'
        for name, group in groups(surge.render(PROFILE)).items():
            with self.subTest(group=name):
                icon = group['params']['icon-url']
                self.assertTrue(icon.startswith(base + 'Quantumult/X/Images/'), icon)
                self.assertTrue((ROOT / unquote(icon.removeprefix(base))).is_file(), name)
