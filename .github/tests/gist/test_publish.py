"""Private Gist publication uses mock HTTP and isolated Git repositories; no credentials or user data."""
import contextlib
import io
import json
import os
import shutil
import socket
import time
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

import yaml

from support import ROOT
from config_sync import stash as stash_sync
from gist_sync import singbox as singbox_gist
import publish_gist as publisher


class SubscriptionProbeTests(unittest.TestCase):
    def test_singbox_and_mihomo_match_region_codes_next_to_chinese(self):
        overlay = ROOT / '.github/scripts/templates/overlays/my_script.overlay.json'
        mihomo = publisher.overlay.render((ROOT / 'Clash/Mihomo.yaml').read_text(),
                                          json.loads(overlay.read_text()), 'MyScript')
        hk, us, relay = '🇭🇰 Hong Kong', '🇺🇸 America', '🇭🇰 HK Relay'
        for names, expected_hk in [
            (['香港HK01', 'US01'], ['香港HK01']),
            (['US01', 'HK02香港', '🇭🇰 hk03', '香港 HK', '香港HK Pro', 'XHK04', 'HK05X'],
             ['HK02香港', '🇭🇰 hk03', '香港 HK']),
            (['XHK01', 'US01'], []),
        ]:
            with self.subTest(names=names):
                source = yaml.safe_dump({'proxies': [
                    dict(name=name, type='snell', version=4, server='example.invalid',
                         port=443, psk='test-only') for name in names
                ]})
                stash = publisher._render_stash(ROOT / 'Clash/Script/MyStash.stoverride', source)
                blocks, _ = publisher.mihomo.node_blocks(source, stash, None)
                mh = yaml.safe_load(publisher.overlay.apply_manual_proxies(mihomo, blocks))
                sb = json.loads(singbox_gist.render((ROOT / 'sing-box/config.json').read_text(), stash))
                pools = {g['name']: g.get('proxies', []) for g in mh['proxy-groups']}
                groups = {o['tag']: o['outbounds'] for o in sb['outbounds'] if 'outbounds' in o}
                self.assertEqual(pools[hk], expected_hk or ['REJECT'])
                self.assertEqual(groups.get(hk, []), expected_hk)
                self.assertEqual(groups['🔰 Proxy'][0], hk if expected_hk else us)
                if '香港HK Pro' in names:
                    self.assertEqual(pools[relay], ['香港HK Pro'])
                    self.assertEqual(groups[relay], pools[relay])

    def test_only_reviewed_probe_fields_change_after_filtering(self):
        root = ROOT
        names = ['HK01', 'TW01', 'JP01', 'US01', 'UK01', 'SG01', 'HK02',
                 'HK Pro', 'TW Neburst', 'JP Pro', 'US Pro', 'DE Pro', 'US02']
        nodes = [dict(name=name, type='snell', version=4, server='example.invalid',
                      port=443, psk='test-only') for name in names]
        nodes[0]['dialer-proxy'] = '🇭🇰 HK Relay'
        stash = publisher._render_stash(root / 'Clash/Script/MyStash.stoverride',
                                        yaml.safe_dump({'proxies': nodes}))
        template = (root / 'sing-box/config.json').read_text()
        with patch.object(singbox_gist, '_tune_urltest'):
            expected = json.loads(singbox_gist.render(template, stash))
        actual = json.loads(singbox_gist.render(template, stash))
        groups = {o['tag']: o for o in expected['outbounds'] if o['type'] == 'urltest'}
        self.assertEqual(len(groups), 13)
        self.assertEqual(sum(len(g['outbounds']) == 1 for g in groups.values()), 9)
        self.assertEqual(groups['🇺🇸 America']['outbounds'], ['US01', 'US02'])
        for tag, group in groups.items():
            group.update(interval='900s' if len(group['outbounds']) == 1 else '180s',
                         tolerance=80 if tag in {'🇸🇱 Relay', '🇭🇰 Hong Kong', '🇨🇳 Taiwan'} else 50,
                         interrupt_exist_connections=False)
        self.assertEqual(actual, expected)

    def test_unreviewed_shapes_keep_template_settings(self):
        for kind, tag, size in [('selector', '🇯🇵 Japan', 1), ('urltest', 'Other', 1),
                                ('urltest', '🇭🇰 Hong Kong', 1), ('urltest', '🇯🇵 Japan', 2),
                                ('urltest', '🇺🇸 America', 3)]:
            group = dict(type=kind, tag=tag, outbounds=list(range(size)), interval='180s')
            previous = group.copy()
            singbox_gist._tune_urltest(group)
            self.assertEqual(group, previous)


class CoreCheckTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('mihomo'), 'requires Mihomo')
    def test_mihomo_checks_overlay_rules_including_geo_and_asn_offline(self):
        overlay = ROOT / '.github/scripts/templates/overlays/my_script.overlay.json'
        config = publisher.overlay.render((ROOT / 'Clash/Mihomo.yaml').read_text(),
                                          json.loads(overlay.read_text()), 'MyScript')
        publisher._check_mihomo(config)
        bad = yaml.safe_load(config)
        bad['rules'].insert(0, 'IP-CIDR,invalid,DIRECT')
        with self.assertRaises(publisher.PublishError):
            publisher._check_mihomo(yaml.safe_dump(bad, allow_unicode=True))

    def test_snell_user_key_alias_preserves_text_and_rejects_conflicts(self):
        base = ROOT / 'Clash/Script/MyStash.stoverride'
        source = ('proxies: [{name: HK01, type: snell, version: 6, server: example.invalid, '
                  'port: 443, psk: test-only-key, user-key: 000321}]\n'
                  'proxy-providers:\n  local:\n    type: inline\n    payload:\n'
                  '      - {name: US01, type: snell, version: 6, server: example.invalid, '
                  'port: 443, psk: test-only-key, user-key: 000123, userkey: 000123}\n')
        stash = publisher._render_stash(base, source)
        blocks, unchanged = publisher.mihomo.node_blocks(source, stash, None)
        self.assertEqual(unchanged, source)
        sb = json.loads(singbox_gist.render((ROOT / 'sing-box/config.json').read_text(), stash))
        for nodes in (yaml.safe_load(blocks)['proxies'], yaml.safe_load(stash)['proxies'],
                      [o for o in sb['outbounds'] if o['type'] == 'snell']):
            self.assertEqual([n['userkey'] for n in nodes], ['000321', '000123'])
            self.assertFalse(any('user-key' in n for n in nodes))
        with self.assertRaises(publisher.PublishError):
            publisher._render_stash(base, source.replace('userkey: 000123', 'userkey: 000456'))

    def test_only_bare_direct_snell_detours_are_omitted(self):
        direct = {'tag': singbox_gist.SB_DIRECT_TAG, 'type': 'direct'}
        for name in ('DIRECT', '🔘 DIRECT', direct['tag']):
            node = {'type': 'snell', 'tag': 'test', 'detour': name}
            singbox_gist._validate_paths([node, direct], {}, set())
            self.assertNotIn('detour', node)
            node['detour'] = name
            singbox_gist._validate_paths([node, dict(direct, bind_interface='test')], {}, set())
            self.assertEqual(node['detour'], direct['tag'])

    @unittest.skipUnless(shutil.which('sing-box'), 'requires sing-box')
    def test_snell_first_dial_reaches_loopback_for_explicit_direct(self):
        # check and startup alone succeed with a broken direct detour. Exercise
        # a SOCKS CONNECT and stop at TCP accept, before Snell authentication.
        with tempfile.TemporaryDirectory() as directory, socket.socket() as upstream:
            upstream.bind(('127.0.0.1', 0))
            upstream.listen()
            upstream.settimeout(4)
            node = dict(name='HK01', type='snell', version=6, server='127.0.0.1',
                        port=upstream.getsockname()[1], psk='test-only-key')
            node['dialer-proxy'] = 'DIRECT'
            stash = publisher._render_stash(ROOT / 'Clash/Script/MyStash.stoverride',
                                            yaml.safe_dump({'proxies': [node]}))
            data = json.loads(singbox_gist.render((ROOT / 'sing-box/config.json').read_text(), stash))
            with socket.socket() as reserve:
                reserve.bind(('127.0.0.1', 0))
                addr = reserve.getsockname()
            config = {
                'inbounds': [dict(type='mixed', listen=addr[0], listen_port=addr[1])],
                'outbounds': [o for o in data['outbounds'] if o['type'] in ('direct', 'snell')],
                'route': {'final': 'HK01'},
            }
            path = Path(directory) / 'sing-box.json'
            path.write_text(json.dumps(config))
            with subprocess.Popen(['sing-box', 'run', '-c', str(path)], cwd=directory,
                                  env={'PATH': os.environ['PATH'], 'HOME': directory},
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
                try:
                    deadline = time.monotonic() + 5
                    while True:
                        try:
                            client = socket.create_connection(addr, timeout=2)
                            break
                        except ConnectionRefusedError:
                            if proc.poll() is not None or time.monotonic() >= deadline:
                                self.fail('sing-box loopback listener unavailable')
                            time.sleep(0.05)
                    with client:
                        client.sendall(b'\x05\x01\x00')
                        self.assertEqual(client.recv(2, socket.MSG_WAITALL), b'\x05\x00')
                        client.sendall(b'\x05\x01\x00\x01\xc0\x00\x02\x01\x01\xbb')
                        upstream.accept()[0].close()
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()

    def test_singbox_checks_private_json_via_stdin_without_logs_or_tokens(self):
        source = yaml.safe_dump({'proxies': [dict(name='HK test', type='snell', version=5,
                                                  server='example.invalid', port=443, psk='test-only')]})
        stash = publisher._render_stash(ROOT / 'Clash/Script/MyStash.stoverride', source)
        with patch.object(publisher.subprocess, 'run', side_effect=RuntimeError('private error')) as check:
            with self.assertRaises(publisher.PublishError) as error:
                publisher._render_singbox(ROOT / 'sing-box/config.json', stash)
        self.assertNotIn('private error', str(error.exception))
        self.assertEqual(check.call_args.args[0], ['sing-box', 'check', '-c', 'stdin'])
        kwargs = check.call_args.kwargs
        self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
        self.assertNotIn('GIST_TOKEN', kwargs['env'])
        self.assertIn(b'test-only', kwargs['input'])

    def test_offline_validation_omits_remote_sources_secrets_and_core_output(self):
        inputs = []

        def inspect(command, **kwargs):
            inputs.append(Path(command[-1]).read_text())
            raise RuntimeError('private-url')
        with patch.object(publisher.subprocess, 'run', side_effect=inspect) as run:
            with self.assertRaises(publisher.PublishError) as error:
                publisher._check_mihomo('proxies: []\nproxy-groups: [{name: 🔰 Proxy}]\nproxy-providers: {A: {type: http, url: private-url}}\n'
                                        'rule-providers: {P: {type: http, behavior: domain, url: private-rules}}\n'
                                        'rules: ["RULE-SET,P,🔰 Proxy"]\n')
            run.assert_called_once()
            self.assertNotIn('GIST_TOKEN', run.call_args.kwargs['env'])
            self.assertEqual(run.call_args.kwargs['stdout'], subprocess.DEVNULL)
            self.assertEqual(run.call_args.kwargs['stderr'], subprocess.DEVNULL)
            self.assertEqual(len(inputs), 1)
            self.assertNotIn('private-url', inputs[0])
            self.assertNotIn('private-rules', inputs[0])
            self.assertEqual(json.loads(inputs[0])['rules'], ['RULE-SET,P,🔰 Proxy'])
            self.assertNotIn('private-url', str(error.exception))


class PrivateGistTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config = Path(temporary.name) / 'mihomo.yaml'
        self.config.write_text(
            'proxies: []\n'
            'proxy-providers: {Server: {type: http, url: https://example.invalid/sub}}\n'
            '# ── 策略组 ──\n'
            'proxy-groups:\n'
            '  - {name: Pool, type: select, include-all-providers: true}\n'
            '# ── 规则集 ──\n'
            'rule-providers: {}\n'
            'rules:\n'
            '  - MATCH,Pool\n')
        self.manual = (
            'proxies: # keep manual formatting\n'
            '  # local node note\n'
            '  - name: Manual test node\n'
            '    type: socks5\n'
            '    server: example.invalid\n'
            '    port: 1080\n')
        self.providers = (
            'proxy-providers: # keep my source\n'
            '  Personal:\n'
            '    type: http\n'
            '    url: "https://example.invalid/private?token=test-only"\n'
            '    interval: 4321\n')
        self.singbox_base = ROOT / 'sing-box/config.json'
        self.stash_base = ROOT / 'Clash/Script/MyStash.stoverride'
        self.snell = {'proxies': [{'name': 'Stash only', 'type': 'snell', 'server': 'example.invalid',
                                   'port': 443, 'psk': 'test-only', 'version': 5}]}
        environment = patch.dict(os.environ, {'MIHOMO_GIST_ID': 'a' * 32, 'GIST_TOKEN': 'dummy-test-token', 'GITHUB_ACTIONS': 'false'})
        environment.start()
        self.addCleanup(environment.stop)
        if not shutil.which('mihomo'):
            core = patch.object(publisher, '_check_mihomo')
            core.start()
            self.addCleanup(core.stop)
        if not shutil.which('sing-box'):
            core = patch.object(publisher, '_check_singbox')
            core.start()
            self.addCleanup(core.stop)
        self.real_push = publisher._push_files
        git_push = patch.object(publisher, '_push_files', return_value=True)
        self.push = git_push.start()
        self.addCleanup(git_push.stop)

    def gist(self, **changes):
        return {'public': False, 'history': [{'version': '1' * 40}], 'files': {
            'mihomo.yaml': {'content': self.manual + self.providers + 'rules: []\n', 'truncated': False},
            'other.yaml': {'content': 'keep this file'},
        }, **changes}

    def response(self, payload):
        return io.BytesIO(json.dumps(payload).encode())

    def inline_gist(self):
        node = {'name': 'HK shared test', 'type': 'socks5', 'server': 'example.invalid', 'port': 1080}
        content = yaml.safe_dump({'proxies': [], 'proxy-providers': {
            'Manual': {'type': 'inline', 'payload': [node]}}}, sort_keys=False)
        return self.gist(files={'mihomo.yaml': {'content': content, 'truncated': False},
                                'snell.yaml': {'content': yaml.safe_dump(self.snell), 'truncated': False},
                                'other.yaml': {'content': 'leave this private file untouched'}})

    def test_update_only_the_requested_file_without_changing_visibility(self):
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(self.gist())) as request:
            self.assertTrue(publisher.publish(self.config))
        self.assertEqual(request.call_count, 1)
        self.push.assert_called_once()
        _, _, version, payload = self.push.call_args.args
        self.assertEqual(version, '1' * 40)
        self.assertEqual(set(payload), {'mihomo.yaml'})
        content = payload['mihomo.yaml']
        self.assertIn(self.manual, content)
        self.assertIn(self.providers, content)
        parsed = yaml.safe_load(content)
        self.assertEqual(parsed['proxies'][0]['name'], 'Manual test node')
        self.assertEqual(parsed['proxy-providers'], yaml.safe_load(self.providers)['proxy-providers'])
        self.assertIn('Manual test node', parsed['proxy-groups'][0]['proxies'])

    def test_identical_configuration_does_not_publish_again(self):
        gist = self.gist()
        gist['files']['mihomo.yaml']['content'] = publisher._apply_manual_proxies(
            self.config.read_text(), gist['files']['mihomo.yaml']['content'])
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertFalse(publisher.publish(self.config))
        self.assertEqual(request.call_count, 1)
        self.push.assert_not_called()

    def test_missing_revision_never_writes_and_conflicting_edits_have_bounded_retries(self):
        with patch.object(publisher, '_read_gist', return_value=self.gist(history=[])):
            with self.assertRaisesRegex(publisher.PublishError, 'revision'):
                publisher.publish(self.config)
        self.push.assert_not_called()
        with patch.object(publisher, '_read_gist', return_value=self.gist()) as read:
            self.push.return_value = False
            with self.assertRaisesRegex(publisher.PublishError, 'changed'):
                publisher.publish(self.config)
        self.assertEqual(read.call_count, 3)

    def test_only_snell_yaml_required_for_create_upgrade_delete_and_repeat(self):
        old = dict(self.snell['proxies'][0], name='HK01')
        deleted = dict(old, name='US02')
        files = {'snell.yaml': {'content': yaml.safe_dump({'proxies': [old, deleted]})}}
        options = dict(stash_base=self.stash_base, singbox_base=self.singbox_base)
        with patch.object(publisher, '_read_gist', return_value=self.gist(files=files)):
            for version in (5, 6):
                if version == 6:
                    updated = dict(old, version=6, psk='updated-test-key', mode='default')
                    files['snell.yaml']['content'] = yaml.safe_dump({
                        'proxy-providers': {'local': {'type': 'inline', 'payload': [updated]}}})
                self.assertTrue(publisher.publish(self.config, **options))
                payload = self.push.call_args.args[-1]
                self.assertEqual(set(payload), {'mihomo.yaml', 'stash.yaml', 'sing-box.json'})
                files.update({name: {'content': text} for name, text in payload.items()})
                self.assertFalse(publisher.publish(self.config, **options))
        for name in ('mihomo.yaml', 'stash.yaml'):
            self.assertEqual(yaml.safe_load(payload[name])['proxies'], [updated])
        self.assertTrue(all('US02' not in text and 'test-only' not in text for text in payload.values()))
        out = [o for o in json.loads(payload['sing-box.json'])['outbounds'] if o['type'] == 'snell']
        self.assertEqual([(n['tag'], n['version'], n['psk']) for n in out], [('HK01', 6, updated['psk'])])

    def test_independent_sources_survive_once_and_do_not_return_when_removed(self):
        gist = self.inline_gist()
        files = gist['files']
        files['mihomo.yaml']['content'] = self.manual + self.providers
        source = '# preserve this comment\n' + files['snell.yaml']['content']
        files['snell.yaml']['content'] = source
        with patch.object(publisher, '_read_gist', return_value=gist):
            publisher.publish(self.config, stash_base=self.stash_base)
            changes = self.push.call_args.args[-1]
            self.assertTrue(changes['snell.yaml'].startswith(source))
            self.assertEqual(yaml.safe_load(changes['snell.yaml'])['mihomo-only'],
                             yaml.safe_load(self.manual + self.providers))
            for text in ('Manual test node', 'example.invalid/private'):
                self.assertIn(text, changes['mihomo.yaml'])
                self.assertNotIn(text, changes['stash.yaml'])
            files.update({name: {'content': text} for name, text in changes.items()})
            self.assertFalse(publisher.publish(self.config, stash_base=self.stash_base))
            files['snell.yaml']['content'] = source
            self.assertTrue(publisher.publish(self.config, stash_base=self.stash_base))
            update = self.push.call_args.args[-1]
            self.assertEqual(set(update), {'mihomo.yaml'})
            self.assertNotIn('Manual test node', update['mihomo.yaml'])
            self.assertNotIn('example.invalid/private', update['mihomo.yaml'])

    def test_migration_conflicts_are_atomic_and_redacted(self):
        gist = self.inline_gist()
        gist['files']['mihomo.yaml']['content'] = self.manual.replace('Manual test node', 'Stash only')
        with patch.object(publisher, '_read_gist', return_value=gist):
            with self.assertRaises(publisher.PublishError) as error:
                publisher.publish(self.config, stash_base=self.stash_base)
            self.assertNotIn('Stash only', str(error.exception))
            self.push.assert_not_called()

    def test_three_profiles_share_one_revision_and_repeat_without_changes(self):
        gist = self.inline_gist()
        files = gist['files']
        snell = """proxies:
  - {name: HK01, type: snell, version: 6, server: example.invalid, port: 443, psk: 000123456789, userkey: 000321, mode: unshaped, tfo: true, udp: false}
proxy-providers:
  Local:
    type: inline
    payload:
      - {name: DE01, type: snell, version: 5, server: example.invalid, port: 444, psk: demo, obfs-opts: {mode: http, host: example.invalid}}
      - {name: JP01, type: snell, version: 4, server: example.invalid, port: 445, psk: demo, dialer-proxy: HK01}
      - {name: other, type: socks5, server: example.invalid, port: 1080}
  Remote: {type: http, url: https://example.invalid/private}
"""
        files['snell.yaml']['content'] = snell
        files['mihomo.yaml']['content'] = ('proxies: [{name: HK manual, type: snell, version: 6, '
                                          'server: example.invalid, port: 443, psk: manual-test-key}]\n')
        options = dict(stash_base=self.stash_base, singbox_base=self.singbox_base)
        with patch.object(publisher, '_read_gist', return_value=gist):
            self.assertTrue(publisher.publish(self.config, **options))
            self.push.assert_called_once()
            payload = self.push.call_args.args[-1]
            self.assertEqual(set(payload), {'mihomo.yaml', 'stash.yaml', 'sing-box.json'})
            mihomo = yaml.safe_load(payload['mihomo.yaml'])
            self.assertNotIn('HK manual', payload['mihomo.yaml'])
            self.assertEqual(mihomo['proxies'], yaml.safe_load(payload['stash.yaml'])['proxies'])
            self.assertEqual(mihomo['proxies'][0]['psk'], '000123456789')
            self.assertEqual(mihomo['proxies'][0]['userkey'], '000321')
            self.assertEqual(list(mihomo['proxy-providers']), ['Remote'])
            text = payload['sing-box.json']
            for value in ('REPLACE_WITH_YOUR_PSK', 'example.invalid/private', 'HK manual', 'manual-test-key'):
                self.assertNotIn(value, text)
            config = json.loads(text)
            template = json.loads(self.singbox_base.read_text())
            self.assertEqual(config['http_clients'], template['http_clients'])
            self.assertEqual(config['route']['rule_set'], template['route']['rule_set'])
            groups = {o['tag']: o for o in config['outbounds']}
            self.assertEqual(groups['HK01'], {
                'type': 'snell', 'version': 6, 'tag': 'HK01', 'server': 'example.invalid',
                'server_port': 443, 'psk': '000123456789', 'userkey': '000321', 'mode': 'unshaped',
                'tcp_fast_open': True, 'network': 'tcp'})
            self.assertEqual(groups['DE01']['version'], 4)
            self.assertEqual(groups['DE01']['obfs_mode'], 'http')
            self.assertEqual(groups['JP01']['detour'], 'HK01')
            self.assertEqual(groups['🇭🇰 Hong Kong']['outbounds'], ['HK01'])
            self.assertEqual(groups['🇩🇪 Germany']['outbounds'], ['DE01'])
            self.assertIn('🇩🇪 Germany', groups['🔰 Proxy']['outbounds'])
            self.assertNotIn('🇺🇸 America', groups)
            self.assertEqual(groups['🇺🇳 Server']['outbounds'], ['HK01', 'DE01', 'JP01'])
            self.assertEqual(groups['⏱️ Speedtest']['outbounds'][-3:], groups['🇺🇳 Server']['outbounds'])
            for group in groups.values():
                self.assertTrue(set(group.get('outbounds', [])) <= groups.keys())
            for rule in config['route']['rules']:
                if 'outbound' in rule:
                    self.assertIn(rule['outbound'], groups)
            files.update({k: {'content': v} for k, v in payload.items()})
            self.assertFalse(publisher.publish(self.config, **options))
            self.push.assert_called_once()
            self.assertEqual(files['snell.yaml']['content'], snell)

    def test_singbox_resolves_filtered_relay_detours_after_building_pools(self):
        node = dict(self.snell['proxies'][0], version=6, psk='local-test-key')
        source = yaml.safe_dump({'proxies': [
            dict(node, name='HK Pro 01'),
            dict(node, name='US01', **{'dialer-proxy': '🇭🇰 HK Relay'}),
            dict(node, name='TW01', **{'dialer-proxy': 'DIRECT'}),
        ]})
        stash = publisher._render_stash(self.stash_base, source)
        config = json.loads(publisher._render_singbox(self.singbox_base, stash))
        groups = {o['tag']: o for o in config['outbounds']}
        self.assertEqual(groups['US01']['detour'], '🇭🇰 HK Relay')
        self.assertEqual(groups['🇭🇰 HK Relay']['outbounds'], ['HK Pro 01'])
        self.assertNotIn('detour', groups['TW01'])
        stash = publisher._render_stash(self.stash_base, source.replace('HK Pro 01', 'HK01'))
        with self.assertRaisesRegex(publisher.PublishError, 'no matching'):
            publisher._render_singbox(self.singbox_base, stash)

    def test_singbox_rejects_invalid_input_without_leaking_credentials(self):
        for options in ({'version': 6}, {'version': 3}, {'quic': True},
                        {'obfs-opts': {'mode': 'tls'}}, {'name': '🔘 Direct'}):
            gist = self.inline_gist()
            self.snell['proxies'][0]['psk'] = 'sensitive'
            gist['files']['snell.yaml']['content'] = yaml.safe_dump({
                'proxies': [dict(self.snell['proxies'][0], **options)]})
            with self.subTest(options=options), patch.object(publisher, '_read_gist', return_value=gist):
                with self.assertRaisesRegex(publisher.PublishError, 'sing-box.json') as error:
                    publisher.publish(self.config, stash_base=self.stash_base, singbox_base=self.singbox_base)
                self.assertNotIn('sensitive', str(error.exception))
                self.push.assert_not_called()

    def test_singbox_remote_only_never_publishes_placeholders_or_replaces_existing_file(self):
        gist = self.inline_gist()
        files = gist['files']
        files['snell.yaml']['content'] = 'proxy-providers: {R: {type: http, url: https://example.invalid/list}}'
        options = dict(stash_base=self.stash_base, singbox_base=self.singbox_base)
        with patch.object(publisher, '_read_gist', return_value=gist):
            self.assertTrue(publisher.publish(self.config, **options))
            self.assertNotIn('sing-box.json', self.push.call_args.args[-1])
            for truncated in (False, True):
                files['sing-box.json'] = {'content': '{}', 'truncated': truncated}
                with self.assertRaisesRegex(publisher.PublishError, 'sing-box.json'):
                    publisher.publish(self.config, **options)
            self.push.assert_called_once()

    def test_atomic_publication_imports_independent_inline_provider_once(self):
        gist = self.inline_gist()
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertTrue(publisher.publish(self.config, stash_base=self.stash_base))
        self.assertEqual(request.call_count, 1)
        self.push.assert_called_once()
        _, _, version, payload = self.push.call_args.args
        self.assertEqual(version, '1' * 40)
        self.assertEqual(set(payload), {'mihomo.yaml', 'stash.yaml', 'snell.yaml'})
        mihomo = yaml.safe_load(payload['mihomo.yaml'])
        stash = yaml.safe_load(payload['stash.yaml'])
        original = yaml.safe_load(gist['files']['mihomo.yaml']['content'])
        self.assertEqual(mihomo['proxy-providers'], original['proxy-providers'])
        self.assertEqual(stash['proxies'], self.snell['proxies'])
        self.assertNotIn('HK shared test', payload['stash.yaml'])
        self.assertEqual(mihomo['proxies'], self.snell['proxies'])
        self.assertTrue(payload['snell.yaml'].startswith(gist['files']['snell.yaml']['content']))
        migrated = yaml.safe_load(payload['snell.yaml'])
        self.assertEqual(migrated['mihomo-only']['proxy-providers'], original['proxy-providers'])
        expected_groups = yaml.safe_load(stash_sync.stash_resolve_arguments(self.stash_base.read_text()))['proxy-groups']
        self.assertEqual(stash['proxy-groups'], expected_groups)

    def test_snell_rename_updates_both_yaml_outputs_without_rewriting_source(self):
        gist = self.inline_gist()
        files = gist['files']
        with patch.object(publisher, '_read_gist', return_value=gist):
            self.assertTrue(publisher.publish(self.config, stash_base=self.stash_base))
            for name, content in self.push.call_args.args[3].items():
                files[name] = {'content': content}
            files['snell.yaml']['content'] = files['snell.yaml']['content'].replace('Stash only', 'Renamed')
            self.assertTrue(publisher.publish(self.config, stash_base=self.stash_base))
            update = self.push.call_args.args[3]
            self.assertEqual(set(update), {'stash.yaml', 'mihomo.yaml'})
            for name in update:
                self.assertNotIn('Stash only', update[name])
                self.assertIn('Renamed', update[name])
            self.assertIn('HK shared test', update['mihomo.yaml'])
            stash = yaml.safe_load(update['stash.yaml'])
            self.assertEqual(stash['proxies'], yaml.safe_load(files['snell.yaml']['content'])['proxies'])
            self.assertEqual(stash['proxy-groups'], yaml.safe_load(files['stash.yaml']['content'])['proxy-groups'])

    def test_missing_truncated_or_invalid_snell_blocks_publication_without_falling_back(self):
        for source in (None, {'content': 'proxies: []', 'truncated': True}, {'content': None},
                       {'content': ''}, {'content': 'rules: []'}, {'content': 'proxies: null'},
                       {'content': 'proxies: [private-snell-value]\nproxies: []'},
                       {'content': 'proxies: [{name: test, type: snell, psk: private-snell-value, psk: x}]'},
                       {'content': 'proxies: [{name: test, type: snell, dialer-proxy: private-snell-value}]'},
                       {'content': 'proxy-providers: {private-snell-value: {type: inline}}'},
                       {'content': 'proxies: [private-snell-value'}):
            gist = self.gist()
            if source is not None:
                gist['files']['snell.yaml'] = source
            with self.subTest(source=source), patch.object(publisher, '_read_gist', return_value=gist):
                with self.assertRaisesRegex(publisher.PublishError, 'snell.yaml') as error:
                    publisher.publish(self.config, stash_base=self.stash_base)
                self.assertNotIn('private-snell-value', str(error.exception))
                self.push.assert_not_called()

    def test_stash_can_be_created_or_updated_when_mihomo_is_unchanged(self):
        for existing in (None, {'content': 'proxies: []\n', 'truncated': False}):
            with self.subTest(existing=existing):
                gist = self.inline_gist()
                with patch.object(publisher, '_read_gist', return_value=gist):
                    publisher.publish(self.config, stash_base=self.stash_base)
                for name, content in self.push.call_args.args[-1].items():
                    if name != 'stash.yaml':
                        gist['files'][name] = {'content': content}
                if existing is not None:
                    gist['files']['stash.yaml'] = existing
                with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
                    self.assertTrue(publisher.publish(self.config, stash_base=self.stash_base))
                update = self.push.call_args.args[3]
                self.assertEqual(set(update), {'stash.yaml'})
                gist['files']['stash.yaml'] = {'content': update['stash.yaml']}
                with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
                    self.assertFalse(publisher.publish(self.config, stash_base=self.stash_base))
                self.assertEqual(request.call_count, 1)

    def test_stash_render_failure_prevents_partial_mihomo_publication_and_hides_details(self):
        invalid = self.config.with_name('invalid.stoverride')
        invalid.write_text('proxy-groups: [private-stash-value\n')
        output = io.StringIO()
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(self.inline_gist())) as request, contextlib.redirect_stderr(output):
            self.assertEqual(publisher.main(['--stash-base', str(invalid), str(self.config)]), 1)
        self.assertEqual(request.call_count, 1)
        self.assertIn('no changes published', output.getvalue())
        self.assertNotIn('private-stash-value', output.getvalue())

    def test_unverifiable_existing_stash_stops_before_any_push(self):
        for target in ({'content': 'partial', 'truncated': True}, {'content': None}, 'invalid', None):
            gist = self.inline_gist()
            gist['files']['stash.yaml'] = target
            with self.subTest(target=target), patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
                with self.assertRaises(publisher.PublishError):
                    publisher.publish(self.config, stash_base=self.stash_base)
                self.assertEqual(request.call_count, 1)

    def test_explicit_inline_migration_moves_nodes_and_remains_idempotent(self):
        gist = self.gist()
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertTrue(publisher.publish(self.config, migrate_inline=True, provider_name='Snell'))
        content = self.push.call_args.args[3]['mihomo.yaml']
        data = yaml.safe_load(content)
        self.assertEqual(data['proxies'], [])
        self.assertEqual(data['proxy-providers']['Snell']['payload'][0]['name'], 'Manual test node')
        self.assertEqual(data['proxy-providers']['Personal'], yaml.safe_load(self.providers)['proxy-providers']['Personal'])
        self.assertNotIn('Manual test node', data['proxy-groups'][0].get('proxies', []))
        gist['files']['mihomo.yaml']['content'] = content
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertFalse(publisher.publish(self.config, migrate_inline=True))
        self.assertEqual(request.call_count, 1)

    def test_explicit_compact_formatting_is_published_once_and_normal_sync_preserves_it(self):
        gist = self.gist()
        gist['files']['mihomo.yaml']['content'] = publisher._apply_manual_proxies(
            self.config.read_text(), gist['files']['mihomo.yaml']['content'],
            migrate_inline=True, provider_name='Custom name')
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertTrue(publisher.publish(self.config, compact_inline=True))
        content = self.push.call_args.args[3]['mihomo.yaml']
        self.assertIn('- {name: Manual test node,', content)
        self.assertEqual(yaml.safe_load(content), yaml.safe_load(gist['files']['mihomo.yaml']['content']))
        gist['files']['mihomo.yaml']['content'] = content
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertFalse(publisher.publish(self.config))
        self.assertEqual(request.call_count, 1)

    def test_ambiguous_or_conflicting_migration_never_pushes_private_data(self):
        for providers in ({}, {'A': {'type': 'inline', 'payload': []},
                              'B': {'type': 'inline', 'payload': []}}):
            gist = self.gist()
            gist['files']['mihomo.yaml']['content'] = self.manual + yaml.safe_dump(
                {'proxy-providers': providers})
            with self.subTest(providers=providers), patch.object(
                    publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
                with self.assertRaises(publisher.PublishError):
                    publisher.publish(self.config, migrate_inline=True)
                self.assertEqual(request.call_count, 1)

    def test_renamed_inline_provider_normal_sync_preserves_raw_block(self):
        gist = self.inline_gist()
        raw = gist['files']['mihomo.yaml']['content'].replace('Manual:', 'Arbitrary new name:')
        gist['files']['mihomo.yaml']['content'] = raw
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertTrue(publisher.publish(self.config))
        content = self.push.call_args.args[3]['mihomo.yaml']
        self.assertIn(raw[raw.index('proxy-providers:'):], content)

    def test_invalid_manual_proxies_abort_without_logging_node_data(self):
        gist = self.gist(files={'mihomo.yaml': {'content': 'proxies: [private-node-value\n', 'truncated': False}})
        output = io.StringIO()
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request, contextlib.redirect_stderr(output):
            self.assertEqual(publisher.main([str(self.config)]), 1)
        self.assertEqual(request.call_count, 1)
        self.assertNotIn('private-node-value', output.getvalue())
        self.assertIn('no changes published', output.getvalue())

    def test_invalid_manual_providers_abort_without_logging_source_details(self):
        for providers in ('proxy-providers: [private-provider-value\n',
                          'proxy-providers: [private-provider-value]\n',
                          'proxy-providers: {private-provider-value: {type: inline}}\n',
                          'proxy-providers: {private-provider-value: {type: inline, payload: null}}\n',
                          'proxy-providers: {private-provider-value: {type: inline, payload: []}}\n',
                          'proxy-providers: {A: {url: private-provider-value}, A: {url: other}}\n',
                          'proxy-providers: {}\nproxy-providers: {}\n'):
            gist = self.gist(files={'mihomo.yaml': {'content': self.manual + providers, 'truncated': False}})
            output = io.StringIO()
            with self.subTest(providers=providers), patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request, contextlib.redirect_stderr(output):
                self.assertEqual(publisher.main([str(self.config)]), 1)
            self.assertEqual(request.call_count, 1)
            self.assertNotIn('private-provider-value', output.getvalue())
            self.assertIn('no changes published', output.getvalue())

    def test_existing_errors_outside_manual_proxies_do_not_block_preservation(self):
        gist = self.gist(files={'mihomo.yaml': {
            'content': self.manual + 'rules:\n  - [invalid-old-rule\n', 'truncated': False}})
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertTrue(publisher.publish(self.config))
        content = self.push.call_args.args[3]['mihomo.yaml']
        self.assertIn(self.manual, content)
        self.assertEqual(yaml.safe_load(content)['rules'], ['MATCH,Pool'])

    def test_user_owned_empty_proxies_block_is_preserved(self):
        manual = 'proxies: [] # user owned\n'
        gist = self.gist(files={'mihomo.yaml': {'content': manual + 'rules: []\n', 'truncated': False}})
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertTrue(publisher.publish(self.config))
        content = self.push.call_args.args[3]['mihomo.yaml']
        self.assertIn(manual, content)
        self.assertEqual(yaml.safe_load(content)['proxies'], [])

    def test_blank_provider_value_is_preserved_without_filling_the_default(self):
        manual = self.manual + 'proxy-providers: # left blank by user\n'
        gist = self.gist(files={'mihomo.yaml': {'content': manual + 'rules: []\n', 'truncated': False}})
        with patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
            self.assertTrue(publisher.publish(self.config))
        content = self.push.call_args.args[3]['mihomo.yaml']
        self.assertIn(manual, content)
        self.assertIsNone(yaml.safe_load(content)['proxy-providers'])
        self.assertNotIn('https://example.invalid/sub', content)

    def test_public_or_unverifiable_target_never_receives_a_push(self):
        for gist in (self.gist(public=True), self.gist(public=None), self.gist(files={}),
                     self.gist(files={'mihomo.yaml': {'content': 'partial', 'truncated': True}})):
            with self.subTest(gist=gist), patch.object(publisher.urllib.request, 'urlopen', return_value=self.response(gist)) as request:
                with self.assertRaises(publisher.PublishError):
                    publisher.publish(self.config)
                self.assertEqual(request.call_count, 1)

    def test_missing_secrets_or_empty_configuration_do_not_make_requests(self):
        with patch.object(publisher.urllib.request, 'urlopen') as request:
            with patch.dict(os.environ, {'GIST_TOKEN': ''}):
                with self.assertRaises(publisher.PublishError):
                    publisher.publish(self.config)
            self.config.write_text(' \n')
            with self.assertRaises(publisher.PublishError):
                publisher.publish(self.config)
            request.assert_not_called()

    def test_http_failure_logs_no_url_token_or_response_body(self):
        error = urllib.error.HTTPError('https://api.github.com/gists/' + 'a' * 32, 403,
                                       'dummy-test-token private response', {}, None)
        output = io.StringIO()
        with patch.object(publisher.urllib.request, 'urlopen', side_effect=error), contextlib.redirect_stderr(output):
            self.assertEqual(publisher.main([str(self.config)]), 1)
        self.assertIn('HTTP 403', output.getvalue())
        for sensitive in ('a' * 32, 'https://', 'dummy-test-token', 'private response'):
            self.assertNotIn(sensitive, output.getvalue())

    def test_non_fast_forward_reloads_all_outputs_and_preserves_concurrent_edit(self):
        # A bare repository is the Gist. Only the metadata GET and transport URL
        # are replaced; both writers commit and push with the actual Git binary.
        root = self.config.parent
        remote, editor = root / 'remote.git', root / 'editor'
        git_run = subprocess.run

        def git(cwd, *args):
            return git_run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                            *args], cwd=cwd, capture_output=True, check=True).stdout.decode().strip()

        git(root, 'init', '--bare', '-b', 'fixture', str(remote))
        git(root, 'clone', str(remote), str(editor))
        initial = self.inline_gist()['files']
        for name, file in initial.items():
            (editor / name).write_text(file['content'])
        git(editor, 'add', '.')
        git(editor, 'commit', '-m', 'original')
        git(editor, 'push', 'origin', 'HEAD')

        def read_snapshot(_id, _token):
            sha = git(remote, 'rev-parse', 'HEAD')
            # Use exact committed text, preserving comments and line endings.
            files = {name: {'content': git_run(['git', 'show', sha + ':' + name], cwd=remote,
                                               capture_output=True, check=True).stdout.decode()}
                     for name in git(remote, 'ls-tree', '--name-only', sha).splitlines()}
            return self.gist(history=[{'version': sha}], files=files)

        real_push = self.real_push
        self.push.side_effect = lambda _, token, sha, changes: real_push(remote.as_uri(), token, sha, changes)
        competing = []

        def race(command, *args, **kwargs):
            if 'push' in command and not competing:
                path = editor / 'mihomo.yaml'
                path.write_text(path.read_text().replace('HK shared test', 'newer node'))
                snell = editor / 'snell.yaml'
                snell.write_text(snell.read_text().replace('Stash only', 'newer Stash node') +
                                 '  # manual footer\n\n')
                git(editor, 'commit', '-am', 'manual node edit')
                git(editor, 'push', 'origin', 'HEAD')
                competing.append(git(editor, 'rev-parse', 'HEAD'))
            return git_run(command, *args, **kwargs)

        with patch.object(publisher, '_read_gist', side_effect=read_snapshot) as read, \
                patch.object(publisher.subprocess, 'run', side_effect=race):
            self.assertTrue(publisher.publish(self.config, stash_base=self.stash_base, singbox_base=self.singbox_base))
            self.assertEqual(read.call_count, 2)
            self.assertFalse(publisher.publish(self.config, stash_base=self.stash_base, singbox_base=self.singbox_base))
        self.assertEqual(competing, [git(remote, 'rev-parse', 'HEAD^')])
        self.assertEqual(git(remote, 'rev-list', '--count', 'HEAD'), '3')
        files = read_snapshot(None, None)['files']
        self.assertEqual(files['other.yaml']['content'], initial['other.yaml']['content'])
        self.assertIn('  # manual footer\n\n', files['snell.yaml']['content'])
        self.assertIn('newer Stash node', files['mihomo.yaml']['content'])
        self.assertIn('newer node', files['mihomo.yaml']['content'])
        self.assertIn('newer Stash node', files['sing-box.json']['content'])
        self.assertNotIn('Stash only', files['sing-box.json']['content'])
        self.assertNotIn('HK shared test', files['mihomo.yaml']['content'])
        self.assertTrue(files['snell.yaml']['content'].startswith(
            initial['snell.yaml']['content'].replace('Stash only', 'newer Stash node')))
        self.assertIn('newer node', files['snell.yaml']['content'])
        self.assertEqual(yaml.safe_load(files['stash.yaml']['content'])['proxies'],
                         yaml.safe_load(files['snell.yaml']['content'])['proxies'])


if __name__ == '__main__':
    unittest.main()
