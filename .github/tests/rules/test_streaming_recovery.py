"""Streaming recovery uses committed inputs, never the most recent push alone."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from support import load_rules
import _common


class StreamingRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.r = load_rules()
        self.r.REPO_ROOT = self.root
        self.r.SURGE_DIR = self.root / 'Surge/RULE-SET'
        self.r.SURGE_DIR.mkdir(parents=True)
        self.r.MERGE_SECTION_TO_FILE = {}
        self.write('Alpha', '# > Alpha\n### Streaming\nDOMAIN,alpha.example\n')
        self.write('Beta', '# > Beta\n### Streaming US\nDOMAIN,beta.example\n')
        self.write('Streaming_US', '# > Beta\nDOMAIN,beta.example\n')
        self.write('Streaming', '# > Alpha\nDOMAIN,alpha.example\n\n# > Beta\nDOMAIN,beta.example\n')
        self.git('init', '-q')
        self.baseline = self.commit('coherent baseline')

    def path(self, name):
        return self.r.SURGE_DIR / (name + '.list')

    def write(self, name, content):
        self.path(name).write_text(content, encoding='utf-8')

    def replace(self, name, before, after):
        path = self.path(name)
        path.write_text(path.read_text().replace(before, after), encoding='utf-8')

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, title):
        self.git('add', '.')
        self.git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', title)
        return self.git('rev-parse', 'HEAD')

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.r.SURGE_DIR.glob('*.list')}

    def event(self, base):
        return patch.dict(os.environ, {'SYNC_EVENT_NAME': 'push', 'SYNC_BASE_SHA': base,
                                      'SYNC_EVENT_SHA': self.git('rev-parse', 'HEAD')})

    def run_sync(self, base):
        with self.event(base), contextlib.redirect_stdout(io.StringIO()):
            self.r.sync_streaming()

    def test_shared_rule_in_multiple_streaming_members_remains_reversible(self):
        self.replace('Beta', 'DOMAIN,beta.example', 'DOMAIN,alpha.example\nDOMAIN,beta.example')
        self.commit('Beta also needs alpha')
        self.run_sync(self.baseline)
        self.assertEqual(self.path('Streaming').read_text().count('DOMAIN,alpha.example'), 1)
        self.assertIn('DOMAIN,alpha.example', self.path('Streaming_US').read_text())
        base = self.commit('regenerate shared domains')
        self.replace('Streaming', 'DOMAIN,beta.example', 'DOMAIN,new.example')
        self.commit('edit second section')
        self.run_sync(base)
        self.assertIn('DOMAIN,alpha.example\nDOMAIN,new.example', self.path('Beta').read_text())
        self.assertNotIn('@shared', self.path('Beta').read_text())

    def fail_original_run(self, aggregate):
        old, new = ('alpha.example', 'pending.example') if aggregate == 'Streaming' else ('beta.example', 'pending.example')
        self.replace(aggregate, old, new)
        failed_sha = self.commit('A edits aggregate')
        before = self.snapshot()
        rules = {'surge': [], 'surge_domainset': [], 'clash': [], 'module': []}
        with self.event(self.baseline), patch.object(self.r, 'parse_sync_rules', return_value=rules), \
                patch.object(self.r, 'prefetch_urls', side_effect=RuntimeError('upstream unavailable')), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, 'upstream unavailable'):
                self.r.main()
        self.assertEqual(before, self.snapshot())
        return failed_sha

    def assert_pending_preserved(self, aggregate, later_member):
        failed_sha = self.fail_original_run(aggregate)
        if later_member:
            self.replace('Alpha', 'alpha.example', 'later.example')
        else:
            self.write('Unrelated', 'DOMAIN,unrelated.example\n')
        self.commit('B edits member' if later_member else 'B edits unrelated rule')
        before = self.snapshot()
        with self.event(failed_sha), patch.object(self.r, 'prefetch_urls') as downloads, \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, '基准中已有未完成'):
                self.r.main()
        downloads.assert_not_called()
        self.assertEqual(before, self.snapshot())

    def test_later_unrelated_push_preserves_failed_total_edit(self):
        self.assert_pending_preserved('Streaming', False)

    def test_later_member_push_preserves_failed_total_edit(self):
        self.assert_pending_preserved('Streaming', True)

    def test_later_unrelated_push_preserves_failed_regional_edit(self):
        self.assert_pending_preserved('Streaming_US', False)

    def test_later_member_push_preserves_failed_regional_edit(self):
        self.assert_pending_preserved('Streaming_US', True)

    def test_manual_total_and_regional_blocks_survive_member_edits_and_schedule(self):
        # Include a same-named untagged file: a heading alone never declares ownership.
        self.write('Local', 'DOMAIN,standalone.example\n')
        manual = '# > Local\n# >> Subsection\nDOMAIN,manual.example\n\n'
        total = self.path('Streaming').read_text().replace('# > Beta', manual + '# > Beta')
        self.write('Streaming', 'DOMAIN,preamble.example\n\n' + total)
        self.write('Streaming_US', self.path('Streaming_US').read_text() + '\n' + manual)
        self.replace('Beta', 'beta.example', 'edited.example')
        self.commit('edit local blocks and member together')
        self.run_sync(self.baseline)
        self.assertEqual(self.path('Local').read_text(), 'DOMAIN,standalone.example\n')
        self.assertEqual(self.path('Streaming').read_text(),
                         'DOMAIN,preamble.example\n\n' + total.replace('beta.example', 'edited.example'))
        self.assertEqual(self.path('Streaming_US').read_text(),
                         '# > Beta\nDOMAIN,edited.example\n\n' + manual)
        self.commit('sync')
        before = self.snapshot()
        with patch.dict(os.environ, {'SYNC_EVENT_NAME': 'schedule', 'SYNC_BASE_SHA': ''}):
            self.r.sync_streaming()
        self.assertEqual(self.snapshot(), before)

    def test_mixed_regional_edits_reverse_sync_only_tagged_members(self):
        self.write('Streaming_US', '# > Regional only\nDOMAIN,manual.example\n\n'
                   '# > Beta\nDOMAIN,regional-edit.example\n')
        self.commit('regional hand-written and managed rules')
        self.run_sync(self.baseline)
        self.assertIn('regional-edit.example', self.path('Beta').read_text())
        self.assertIn('regional-edit.example', self.path('Streaming').read_text())
        self.assertNotIn('manual.example', self.path('Streaming').read_text())
        self.assertFalse(self.path('Regional only').exists())

    def test_retired_member_and_last_region_preserve_only_handwritten_rules(self):
        manual = '# > Custom\nDOMAIN,manual.example\n'
        for target in ['Streaming', 'Streaming_US']:
            self.write(target, self.path(target).read_text() + '\n' + manual)
        base = self.commit('manual section on both lists')
        self.path('Beta').unlink()
        self.commit('remove last US member')
        self.run_sync(base)
        self.assertEqual(self.path('Streaming_US').read_text(), manual)
        self.assertIn(manual, self.path('Streaming').read_text())
        self.assertNotIn('beta.example', self.path('Streaming').read_text())

    def test_reverse_sync_preserves_other_aggregate_membership_without_exporting_tags(self):
        self.write('Gaming', '# Gaming\n')
        self.write('GenAI', '## GenAI\n')
        self.replace('Beta', '### Streaming US\n', '### Streaming US\n### GenAI\n### Gaming\n')
        base = self.commit('also include Beta in GenAI')
        self.replace('Streaming_US', 'beta.example', 'edited.example')
        self.commit('edit shared member from regional')
        self.run_sync(base)
        self.assertEqual(self.path('Beta').read_text(),
                         '# > Beta\n### Streaming US\n### GenAI\n### Gaming\nDOMAIN,edited.example\n')
        for name in ['Streaming', 'Streaming_US']:
            self.assertNotIn('### GenAI', self.path(name).read_text())
            self.assertNotIn('### Gaming', self.path(name).read_text())
            self.assertIn('edited.example', self.path(name).read_text())

    def test_edit_to_retired_section_fails_without_losing_aggregate_edit(self):
        self.path('Beta').unlink()
        self.replace('Streaming', 'beta.example', 'keep-this-edit.example')
        self.commit('retire Beta while editing its aggregate section')
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, '同时修改'):
            self.run_sync(self.baseline)
        self.assertEqual(self.snapshot(), before)

    def test_main_rebuilds_streaming_from_refreshed_nested_member_in_same_run(self):
        self.write('WeTV', '# > WeTV\n### Streaming TW\nDOMAIN,wetv.example\n')
        self.write('Streaming_TW', '# > WeTV\nDOMAIN,wetv.example\n')
        self.write('Streaming', self.path('Streaming').read_text() + '\n' + self.path('Streaming_TW').read_text())
        base = self.commit('WeTV belongs to Streaming TW')
        # Simultaneous regional edits should reach WeTV, then newly tagged rules
        # should reach WeTV, TW and the total in this same execution.
        self.replace('Streaming_TW', 'wetv.example', 'edited.example')
        self.write('Extra', '# > Extra\n### WeTV\nIP-CIDR,192.0.2.0/24\n')
        self.commit('edit TW and add another source to WeTV')
        rules = {'surge': [], 'surge_domainset': [], 'clash': [], 'module': []}
        def main():
            with patch.object(self.r, 'parse_sync_rules', return_value=rules), \
                    patch.object(self.r, 'fetch_external_rules'), patch.object(self.r, 'fetch_external_modules'), \
                    patch.object(self.r, 'convert_all'), patch.object(self.r, 'cleanup_stale'), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.r.main()
        with self.event(base):
            main()
        for name in ['WeTV', 'Streaming_TW', 'Streaming']:
            actual = self.path(name).read_text()
            self.assertIn('DOMAIN,edited.example\n', actual)
            self.assertEqual(actual.count('IP-CIDR,192.0.2.0/24,no-resolve\n'), 1)
            self.assertNotIn('### WeTV', actual)
        self.commit('publish')
        before = self.snapshot()
        with patch.dict(os.environ, {'SYNC_EVENT_NAME': 'schedule', 'SYNC_BASE_SHA': ''}):
            main()
        self.assertEqual(self.snapshot(), before)

    def test_removing_regional_member_preserves_other_aggregate_relationships(self):
        # Beta belongs to another aggregate; Receiver is itself another member's target.
        self.write('Gaming', '## Gaming\n')
        self.replace('Beta', '### Streaming US', '### Streaming US\n### Gaming')
        self.write('Receiver', '# > Receiver\n### Streaming US\nDOMAIN,receiver.example\n')
        self.write('Child', '# > Child\n### Receiver\nDOMAIN,child.example\n')
        for name in ['Streaming', 'Streaming_US']:
            self.write(name, self.path(name).read_text() + '\n# > Receiver\nDOMAIN,receiver.example\n')
        base = self.commit('shared regional members')
        self.write('Streaming_US', '# > Local only\nDOMAIN,local.example\n')
        self.commit('remove both shared members from the regional')
        self.run_sync(base)
        self.r.sync_mixed_rules()
        self.assertIn('DOMAIN,beta.example', self.path('Gaming').read_text())
        self.assertIn('DOMAIN,child.example', self.path('Receiver').read_text())
        self.assertIn('### Gaming', self.path('Beta').read_text())
        for stem in ['Beta', 'Receiver']:
            self.assertNotIn('### Streaming', self.path(stem).read_text())
            self.assertNotIn(f'# > {stem}', self.path('Streaming').read_text())
        self.assertEqual(self.path('Streaming_US').read_text(), '# > Local only\nDOMAIN,local.example\n')

    def test_normal_total_edit_is_applied(self):
        self.replace('Streaming', 'alpha.example', 'edited.example')
        self.commit('edit total')
        self.run_sync(self.baseline)
        self.assertIn('edited.example', self.path('Alpha').read_text())
        self.assertIn('### Streaming\n', self.path('Alpha').read_text())

    def test_normal_regional_edit_is_applied(self):
        self.replace('Streaming_US', 'beta.example', 'edited.example')
        self.commit('edit regional')
        self.run_sync(self.baseline)
        self.assertIn('edited.example', self.path('Beta').read_text())
        self.assertIn('edited.example', self.path('Streaming').read_text())

    def test_normal_member_edit_rebuilds_aggregates(self):
        self.replace('Beta', 'beta.example', 'edited.example')
        self.commit('edit member')
        self.run_sync(self.baseline)
        self.assertIn('edited.example', self.path('Streaming').read_text())
        self.assertIn('edited.example', self.path('Streaming_US').read_text())

    def test_normal_member_deletion_is_not_mistaken_for_failed_prior_edit(self):
        self.path('Alpha').unlink()
        self.commit('delete member')
        self.run_sync(self.baseline)
        self.assertNotIn('Alpha', self.path('Streaming').read_text())

    def test_normal_member_rename_is_not_mistaken_for_failed_prior_edit(self):
        self.path('Alpha').rename(self.path('Renamed'))
        self.commit('rename member')
        self.run_sync(self.baseline)
        self.assertIn('alpha.example', self.path('Streaming').read_text())
        self.assertFalse(self.path('Alpha').exists())

    def test_normal_region_change_uses_base_membership_for_comparison(self):
        self.replace('Beta', '### Streaming US', '### Streaming')
        self.commit('change region marker')
        self.run_sync(self.baseline)
        self.assertIn('beta.example', self.path('Streaming').read_text())

    def test_already_reconciled_head_is_safe_even_if_base_was_pending(self):
        failed_sha = self.fail_original_run('Streaming')
        self.replace('Alpha', 'alpha.example', 'pending.example')
        self.commit('reconcile both sides')
        before = self.snapshot()
        self.run_sync(failed_sha)
        self.assertEqual(before, self.snapshot())


class RulesBatchTests(unittest.TestCase):
    def setUp(self):
        self.r = load_rules()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.r.REPO_ROOT = Path(temp.name)
        self.r.SURGE_DIR = self.r.REPO_ROOT / 'Surge/RULE-SET'
        self.r.SURGE_DIR.mkdir(parents=True)
        self.rules = {'surge': [{'url': 'https://example.invalid/rule', 'name': 'Fixture'}],
                      'surge_domainset': [], 'clash': [],
                      'module': [{'url': 'https://example.invalid/module'}]}

    def test_parse_once_and_share_one_rule_module_download_batch(self):
        events = []
        batch = {'https://example.invalid/rule': 'rule text',
                 'https://example.invalid/module': 'module text'}
        def fetch(urls, *_args, **kwargs):
            self.assertEqual(set(urls), set(batch))
            self.assertTrue(kwargs['encode'])
            events.append('download')
            return batch
        def stage(name):
            def apply(rules, prefetched, **kwargs):
                self.assertIs(rules, self.rules)
                self.assertIs(prefetched, batch)
                events.append(name)
            return apply
        with patch.object(self.r, '_check_idle_streaming'), \
                patch.object(self.r, 'parse_sync_rules', return_value=self.rules) as parse, \
                patch.object(self.r, 'prefetch_urls', side_effect=fetch) as download, \
                patch.object(self.r, 'fetch_external_rules', side_effect=stage('rules')), \
                patch.object(self.r, 'fetch_external_modules', side_effect=stage('modules')), \
                patch.object(self.r, '_extract_streaming_edits', return_value=[]) as streaming, \
                patch.object(self.r, 'convert_all') as convert, \
                patch.object(self.r, 'cleanup_stale') as cleanup, contextlib.redirect_stdout(io.StringIO()):
            self.r.main()
        parse.assert_called_once_with()
        download.assert_called_once()
        self.assertEqual(events, ['download', 'rules', 'modules'])
        streaming.assert_called_once_with(prechecked=True, staged={})
        convert.assert_called_once_with(self.rules, asn=unittest.mock.ANY)
        cleanup.assert_called_once_with(self.rules)

    def test_module_download_failure_happens_before_any_rule_or_module_writes(self):
        def fetch(url, *_args, **_kwargs):
            if url.endswith('/module'):
                raise _common.DownloadError(url, 'timeout')
            return 'rule text'
        with patch.object(self.r, '_check_idle_streaming'), \
                patch.object(self.r, 'parse_sync_rules', return_value=self.rules), \
                patch.object(_common, 'fetch_url', side_effect=fetch), \
                patch.object(self.r, 'fetch_external_rules') as rules, \
                patch.object(self.r, 'fetch_external_modules') as modules, \
                patch.object(self.r, '_extract_streaming_edits', return_value=[]) as streaming, \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(_common.DownloadBatchError):
                self.r.main()
        rules.assert_not_called()
        modules.assert_not_called()
        streaming.assert_not_called()


if __name__ == '__main__':
    unittest.main()
