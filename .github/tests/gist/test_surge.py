"""Verify that private sections are scoped to the correct generated clients."""
import json
import shutil
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import yaml

from support import ROOT
from config_sync import surge
from config_sync.common import parse_group_line
from config_sync.profile_module import _sections
from gist_sync import surge as surge_gist
import publish_gist as pub

BASE = ROOT / 'Surge/MySurge.conf'
STASH = ROOT / 'Clash/Script/MyStash.stoverride'
SINGBOX = ROOT / 'sing-box/config.json'
SOURCE = '''[Proxy]
HK GoMaMi = snell, 192.0.2.1, 443, psk=synthetic-secret, version=6, tfo=true
HK HKT = snell, 192.0.2.2, 443, psk=synthetic-secret, version=6, underlying-proxy="🇸🇱 Relay"
HK02 = snell, 192.0.2.3, 443, psk=synthetic-secret, version=6, underlying-proxy="🇸🇱 Relay"

[Proxy Group]
Private = select, policy-path=https://example.invalid/private?key=test-only, icon-url=https://example.invalid/icon.png

[MITM]
# Reserved for local input.
'''
PRIVATE = 'ca-p12 = opaque==\nca-passphrase = 000abc=def\nh2 = false\n'
GIST_ID = 'a' * 32
MANAGED = f'#!MANAGED-CONFIG https://gist.githubusercontent.com/Example-User/{GIST_ID}/raw/surge.conf interval=86400'
CONTROL = """[General]
external-controller-access = 127.0.0.1:9010
http-api = sample-only@127.0.0.1:9011
http-api-mcp = true
http-api-tls = false
http-api-web-dashboard = true

"""
DEVICES = '''Home = subnet, default=Desktop, "SSID:Test WiFi"=🔘 DIRECT
Desktop = select, DEVICE:TESTMAC, hidden=1
'''


def base():
    return pub.overlay.render((ROOT / 'Clash/Mihomo.yaml').read_text(),
                              json.loads((ROOT / '.github/scripts/templates/overlays/my_script.overlay.json').read_text()),
                              'my_script.overlay.json')


def gist(source):
    return {'public': False, 'id': GIST_ID, 'owner': {'login': 'Example-User'},
            'files': {'Snell.conf': {'content': source}}}


def render(snapshot):
    return pub._render_changes(snapshot, base(), False, False, None, STASH, SINGBOX, BASE)


class SurgePublicationTests(unittest.TestCase):
    def setUp(self):
        for fn in ['_check_mihomo', '_check_singbox']:
            p = patch.object(pub, fn)
            p.start()
            self.addCleanup(p.stop)

    def test_native_source_drives_four_clients_once(self):
        snapshot = gist(SOURCE + PRIVATE)
        changes = render(snapshot)
        self.assertEqual(set(changes), {'surge.conf', 'mihomo.yaml', 'stash.yaml', 'sing-box.json'})
        self.assertEqual(changes['surge.conf'].splitlines()[0], MANAGED)
        self.assertEqual(changes['surge.conf'].count('#!MANAGED-CONFIG'), 1)
        self.assertIn(PRIVATE, changes['surge.conf'])
        self.assertNotIn('[Script]', changes['surge.conf'])
        proxies = _sections(changes['surge.conf'])['Proxy']
        self.assertEqual(proxies[0], '🔘 DIRECT = direct')
        expected = [line for line in _sections(SOURCE)['Proxy'] if line]
        expected[1] = expected[1].replace('🇸🇱 Relay', '🇭🇰 HKT Relay')
        self.assertEqual([line for line in proxies if ' = snell,' in line], expected)
        self.assertEqual(changes['surge.conf'].count('h2 = '), 1)
        self.assertEqual(snapshot['files']['Snell.conf']['content'], SOURCE + PRIVATE)
        for key in ('mihomo.yaml', 'stash.yaml', 'sing-box.json'):
            self.assertNotIn('🇭🇰 HKT Relay', changes[key])
            self.assertNotIn(GIST_ID, changes[key])
            self.assertNotIn('test-only', changes[key])
            self.assertNotIn('opaque', changes[key])
            self.assertNotIn('000abc', changes[key])
            self.assertNotIn('snell.yaml', changes[key])
        for key in ('mihomo.yaml', 'stash.yaml'):
            self.assertEqual(yaml.safe_load(changes[key])['proxies'][1]['dialer-proxy'], '🇸🇱 Relay')
        self.assertEqual(next(o['detour'] for o in json.loads(changes['sing-box.json'])['outbounds']
                              if o['tag'] == 'HK HKT'), '🇸🇱 Relay')
        snapshot['files'].update({k: {'content': v} for k, v in changes.items()})
        self.assertEqual(render(snapshot), {})
        snapshot['files']['Snell.conf']['content'] = SOURCE
        self.assertEqual(set(render(snapshot)), {'surge.conf'})
        snapshot['files']['Snell.conf']['content'] = SOURCE.replace('key=test-only','key=rotated')
        self.assertEqual(set(render(snapshot)), {'surge.conf'})

    def test_hkt_dials_directly_only_on_cellular_without_a_manual_selector(self):
        source = SOURCE.replace('HK02 =', '🇭🇰 HK hkt02 =').replace(
            'underlying-proxy="🇸🇱 Relay"', 'underlying-proxy = 🇸🇱 Relay, tfo=true', 1)
        shared, profile = surge_gist.render(BASE.read_text(), source, owner='Example', gist_id=GIST_ID)
        self.assertEqual([p.get('dialer-proxy') for p in shared['proxies']], [None, '🇸🇱 Relay', '🇸🇱 Relay'])
        sections = _sections(profile)
        self.assertEqual(sum('🇭🇰 HKT Relay' in line for line in sections['Proxy']), 2)
        self.assertTrue(any('🇭🇰 HKT Relay' in line and line.endswith(', tfo=true')
                            for line in sections['Proxy']))
        groups = [g for line in sections['Proxy Group'] if (g := parse_group_line(line))]
        self.assertFalse(any('Cellular' in g['name'] for g in groups))
        hkt, = [g for g in groups if g['name'] == '🇭🇰 HKT Relay']
        self.assertEqual(hkt['type'], 'subnet')
        self.assertEqual(hkt['params'], {
            'default': '🇸🇱 Relay', '"TYPE:WIFI"': '🇸🇱 Relay', '"TYPE:CELLULAR"': '🔘 DIRECT', 'hidden': '1',
        })
        self.assertEqual(sections['Rule'], _sections(BASE.read_text())['Rule'])

    def test_hkt_keeps_explicit_other_paths_and_skips_unrelated_names(self):
        for source in (SOURCE.replace('HK HKT =', 'HK HKTV ='),
                       SOURCE.replace('HK HKT =', 'HK XHKT ='),
                       SOURCE.replace(', underlying-proxy="🇸🇱 Relay"', '', 1),
                       SOURCE.replace('🇸🇱 Relay', '🇭🇰 HK Relay', 1)):
            _, profile = surge_gist.render(BASE.read_text(), source, owner='Example', gist_id=GIST_ID)
            self.assertNotIn('🇭🇰 HKT Relay', profile)
            self.assertEqual([line for line in _sections(profile)['Proxy'] if ' = snell,' in line],
                             [line for line in _sections(source)['Proxy'] if line])

    def test_hkt_rejects_empty_pool_cycles_and_name_collisions(self):
        hkt = next(line for line in SOURCE.splitlines() if line.startswith('HK HKT ='))
        for source in ('[Proxy]\n' + hkt + '\n[MITM]\n',
                       SOURCE.replace('HK HKT =', 'HK HKT Pro ='),
                       SOURCE.replace('Private =', '🇭🇰 HKT Relay ='),
                       SOURCE.replace('HK02 =', '🇭🇰 HKT Relay =')):
            with self.assertRaises(ValueError):
                surge_gist.render(BASE.read_text(), source, owner='Example', gist_id=GIST_ID)

    def test_managed_url_follows_current_gist_even_if_an_old_profile_exists(self):
        snapshot = gist(SOURCE)
        initial = render(snapshot)
        snapshot['files'].update({k: {'content': v} for k, v in initial.items()})
        snapshot['files']['surge.conf']['raw_url'] = 'https://example.invalid/raw/old-version/surge.conf'
        snapshot['id'] = 'b' * 32
        snapshot['owner']['login'] = 'NewOwner'
        changes = render(snapshot)
        expected = MANAGED.replace(GIST_ID, snapshot['id']).replace('Example-User', 'NewOwner')
        self.assertEqual(changes, {'surge.conf': initial['surge.conf'].replace(MANAGED, expected)})

    def test_invalid_managed_source_stops_publication(self):
        for invalid in ({'id': 'invalid/path'}, {'owner': {'login': 'bad\n[Rule]'}}, {'owner': None}):
            with self.subTest(invalid=invalid), self.assertRaises(pub.PublishError):
                render({**gist(SOURCE), **invalid})

    def test_profile_updates_propagate_through_the_generated_base(self):
        source = (ROOT / 'Surge/Profile.conf').read_text()
        updated = source.replace('test-timeout = 5', 'test-timeout = 7').replace(
            'FINAL,🔰 Proxy,dns-failed', 'DOMAIN,example.invalid,🔘 DIRECT\nFINAL,🔰 Proxy,dns-failed')
        initial = render(gist(SOURCE))
        snapshot = gist(SOURCE)
        snapshot['files'].update({name: {'content': body} for name, body in initial.items()})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'MySurge.conf'
            path.write_text(surge.render(updated))
            changes = pub._render_changes(snapshot, base(), False, False, None, STASH, SINGBOX, path)
        self.assertEqual(set(changes), {'surge.conf'})
        self.assertIn('test-timeout = 7', changes['surge.conf'])
        self.assertIn('DOMAIN,example.invalid,🔘 DIRECT', changes['surge.conf'])
        for part in ('Proxy', 'Proxy Group', 'MITM'):
            self.assertEqual(_sections(changes['surge.conf'])[part], _sections(initial['surge.conf'])[part])

    def test_subscription_is_inserted_only_in_existing_service_slots(self):
        profile = render(gist(SOURCE))['surge.conf']
        lines = _sections(profile)['Proxy Group']
        slots = {g['name']: g['proxies'] for l in lines
                 if (g := parse_group_line(l)) and 'Private' in g['proxies']}
        self.assertEqual(set(slots), {'🔰 Proxy', '📺 CNTV', '🎬 Streaming', '🔴 YouTube',
                                      '⚫️ Netflix', '🔵 Disney+', '🟣 HBO Max', '🥷 AntiIP'})
        self.assertEqual(slots['🔰 Proxy'][-2:], ['Private', '🔘 DIRECT'])
        self.assertEqual(slots['🎬 Streaming'][0], '🔰 Proxy')
        self.assertEqual(slots['🎬 Streaming'][-2:], ['🇺🇳 Server', 'Private'])
        self.assertEqual(slots['🥷 AntiIP'][-1], 'Private')
        self.assertIn('\n# SNS\n🥷 AntiIP = ', profile)
        self.assertIn('\n# Subscriptions\n# > Private\nPrivate = ', profile)
        self.assertNotIn('ca-p12 =', profile)
        private_line = next(l for l in lines if l.startswith('Private ='))
        self.assertIn('icon-url=https://example.invalid/icon.png', private_line)
        self.assertEqual(private_line.count('update-interval=-1'), 1)
        self.assertEqual(render(gist(SOURCE.replace('icon-url=', 'update-interval=-1, icon-url=')))[
            'surge.conf'].count('update-interval=-1'), 1)
        self.assertNotIn('Private = select', render(gist(SOURCE.replace(
            SOURCE[SOURCE.index('[Proxy Group]'):SOURCE.index('[MITM]')], '')))['surge.conf'])

    def test_subscription_block_follows_server_with_single_blank_lines(self):
        profile = render(gist(SOURCE))['surge.conf']
        lines = _sections(profile)['Proxy Group']
        server = next(i for i, line in enumerate(lines) if line.startswith('🇺🇳 Server = '))
        self.assertEqual(lines[server+1:server+4], ['', '# Subscriptions', '# > Private'])
        self.assertTrue(lines[server+4].startswith('Private = select, '))
        self.assertEqual(lines[server+5:server+7], ['', '# Area'])
        self.assertNotIn('\n\n\n', '\n'.join(lines))
        self.assertNotIn('# Subscriptions', BASE.read_text())

    def test_private_icons_share_the_public_cdn_without_rewriting_policy_paths(self):
        raw = 'https://raw.githubusercontent.com/HotKids/Rules/master/'
        cdn = 'https://fastly.jsdelivr.net/gh/HotKids/Rules@master/'
        path = 'Quantumult/X/Images/Liquid%20Glass/TV.png'
        source = SOURCE.replace('https://example.invalid/private', raw + 'example').replace(
            'icon-url=https://example.invalid/icon.png', f'icon-url = "{raw}{path}"')
        source = source.replace('[Proxy Group]\n', '[Proxy Group]\n' + DEVICES.rstrip() + f', icon-url={raw}{path}\n')
        lines = _sections(render(gist(source))['surge.conf'])['Proxy Group']
        private = next(l for l in lines if l.startswith('Private = '))
        self.assertIn(f'policy-path={raw}example?key=test-only, icon-url="{cdn}{path}", update-interval=-1', private)
        self.assertIn(f'Desktop = select, DEVICE:TESTMAC, hidden=1, icon-url={cdn}{path}', lines)

    def test_device_groups_and_local_controllers_stay_private_and_out_of_subscription_slots(self):
        original = render(gist(SOURCE))
        source = CONTROL + SOURCE.replace('[Proxy Group]\n', '[Proxy Group]\n' + DEVICES + '\n')
        updated = render(gist(source))
        sections = _sections(updated['surge.conf'])
        self.assertIn(CONTROL.split('\n', 1)[1].rstrip(), '\n'.join(sections['General']))
        lines = sections['Proxy Group']
        gateway = next(i for i, line in enumerate(lines) if line.startswith('🏠 Gateway = '))
        self.assertEqual(lines[gateway+1:gateway+7], ['', '# Ponte', *DEVICES.splitlines(), '', '# Nodes'])
        self.assertNotIn('Home', next(line for line in lines if line.startswith('🔰 Proxy = ')))
        self.assertEqual(sections['Ponte'], _sections(BASE.read_text())['Ponte'])
        self.assertEqual(sections['Rule'], _sections(BASE.read_text())['Rule'])
        for file in ('mihomo.yaml', 'stash.yaml', 'sing-box.json'):
            self.assertEqual(updated[file], original[file])

    def test_device_only_profile_needs_no_subscription(self):
        source = SOURCE[:SOURCE.index('Private =')] + DEVICES + '\n[MITM]\n'
        rendered = render(gist(source))['surge.conf']
        self.assertIn('# Ponte\n' + DEVICES, rendered)
        self.assertNotIn('# Subscriptions', rendered)

    def test_invalid_device_references_and_unrelated_groups_fail_closed(self):
        for bad in (DEVICES.replace('default=Desktop', 'default=Missing'),
                    DEVICES.replace('🔘 DIRECT', 'Missing'), DEVICES.replace('🔘 DIRECT', 'Home'),
                    DEVICES.replace('DEVICE:TESTMAC', 'Unknown'), DEVICES.replace('DEVICE:TESTMAC', 'DEVICE:'),
                    DEVICES.replace('hidden=1', 'policy-path=https://example.invalid/nodes')):
            with self.subTest(bad=bad), self.assertRaises(pub.PublishError):
                render(gist(SOURCE.replace('[Proxy Group]\n', '[Proxy Group]\n' + bad)))

    def test_subscription_layout_uses_overlay_and_preserves_source_order(self):
        source = SOURCE.replace('Private =', '\n# > Private\nPrivate =').replace(
            '[MITM]', '// Keep this note\nSecond = select, policy-path=https://example.invalid/b\n\n[MITM]')
        layout = {'insert_after': '🇪🇺 EU Relay', 'tag': 'External'}
        with patch.object(surge, '_overlay', return_value={'subscriptions': layout}):
            profile = render(gist(source))['surge.conf']
        lines = _sections(profile)['Proxy Group']
        anchor = next(i for i, line in enumerate(lines) if line.startswith('🇪🇺 EU Relay = '))
        self.assertEqual(lines[anchor+1:anchor+4], ['', '# External', '# > Private'])
        self.assertEqual(lines[anchor+5:anchor+8], ['', '// Keep this note', '# > Second'])
        self.assertTrue(lines[anchor+8].startswith('Second = select, '))
        self.assertEqual(lines[anchor+9:], [''])
        self.assertEqual(profile.count('update-interval=-1'), 2)
        self.assertIn('🇺🇳 Server, Private, Second, 🔘 DIRECT', profile)
        self.assertNotIn('# Subscriptions', lines)

    def test_invalid_subscription_layout_stops_publication(self):
        for layout in ({'insert_after': 'Missing', 'tag': 'Subscriptions'},
                       {'insert_after': '🇺🇳 Server', 'tag': 'External\n[Script]'}):
            with self.subTest(layout=layout), patch.object(surge, '_overlay', return_value={'subscriptions': layout}):
                with self.assertRaises(pub.PublishError):
                    render(gist(SOURCE))

    def test_device_requirements_survive_with_and_without_subscriptions(self):
        no_subscription = SOURCE.replace(SOURCE[SOURCE.index('[Proxy Group]'):SOURCE.index('[MITM]')], '')
        for source in (SOURCE, no_subscription):
            with self.subTest(subscription=source == SOURCE):
                sections = _sections(render(gist(source))['surge.conf'])
                lines = sections['Proxy Group']
                self.assertEqual(sections['Rule'], _sections(BASE.read_text())['Rule'])
                self.assertEqual('# Subscriptions' in lines, source == SOURCE)
                by_name = {line.partition(' = ')[0]: line for line in lines if ' = ' in line}
                stream = parse_group_line(by_name['🎬 Streaming'])['proxies']
                self.assertEqual('Private' in stream, source == SOURCE)
                for name in ('🔴 YouTube', '⚫️ Netflix', '🔵 Disney+', '🟣 HBO Max'):
                    line = by_name[name]
                    self.assertTrue(line.endswith(" #!REQUIREMENT DEVICE_MODEL=='Mac16,10'"))
                    self.assertEqual(line.count('#!'), 1)
                    self.assertEqual(parse_group_line(line)['proxies'], stream)
                    targets = [r for r in sections['Rule'] if f',{name},' in r]
                    self.assertEqual(len(targets), 1)
                    self.assertTrue(targets[0].endswith(parse_group_line(line)['requirement']))
                self.assertTrue(by_name['👁️‍🗨️ APNs'].endswith(' #!IOS-ONLY'))

    def test_incomplete_invalid_or_cyclic_inputs_stop_all_writes(self):
        for source in (SOURCE + 'ca-p12 = opaque\n',
                       SOURCE.replace('https://example.invalid/private', 'http://example.invalid/private'),
                       SOURCE.replace('icon-url=', 'update-interval=86400, icon-url='),
                       SOURCE.replace('icon.png', 'icon.png //!IOS-ONLY'),
                       SOURCE.replace('Private =', '🎬 Streaming ='),
                       SOURCE.replace('HK HKT =', 'HK Pro ='),
                       SOURCE.replace('🇸🇱 Relay', '🇯🇵 JP Relay'),
                       SOURCE.replace('🇸🇱 Relay', 'missing'),
                       SOURCE.replace('HK HKT =', 'HK GoMaMi =')):
            with self.assertRaises(pub.PublishError) as caught:
                render(gist(source))
            self.assertNotIn('test-only', str(caught.exception))
            self.assertNotIn('synthetic-secret', str(caught.exception))

    def test_never_recover_from_a_generated_file_or_the_old_source(self):
        for files in ({'snell.yaml': {'content': 'proxies: []'}},
                      {'Snell.conf': {'truncated': True, 'content': SOURCE}},
                      {'Snell.conf': {'content': SOURCE}, 'snell.yaml': {'content': 'proxies: []'}},
                      {'Snell.conf': {'content': SOURCE}, 'surge.conf': {'truncated': True}}):
            with self.assertRaises(pub.PublishError):
                render({'public': False, 'files': files})

    @unittest.skipUnless(shutil.which('mihomo') and shutil.which('sing-box'), 'requires both pinned cores')
    def test_native_publication_worker_uses_real_checks_and_stops_on_failure(self):
        changes = pub._render_isolated(gist(SOURCE), base(), STASH, SINGBOX, BASE)
        self.assertEqual(changes['surge.conf'].splitlines()[0], MANAGED)
        with self.assertRaises(pub.PublishError):
            pub._render_isolated(gist(SOURCE + 'ca-p12 = invalid'), base(), STASH, SINGBOX, BASE)
