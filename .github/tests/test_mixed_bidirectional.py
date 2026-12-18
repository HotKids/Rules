"""Git push integration tests for editing either side of a tagged rule section."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_streaming_recovery import load_generator


class MixedDirectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.runner = load_generator()
        self.runner.REPO_ROOT = self.repo
        self.rules_dir = self.repo / 'Surge/RULE-SET'
        self.rules_dir.mkdir(parents=True)
        self.runner.SURGE_DIR = self.rules_dir
        self.runner.CLASH_DIR = self.repo / 'Clash/RuleSet'
        self.runner.QX_DIR = self.repo / 'Quantumult/X/Filter'
        self.runner.SINGBOX_DIR = self.repo / 'sing-box/source'
        self.runner.SYNC_RULES_TXT = self.repo / '.github/scripts/sync-rules.txt'
        self.runner.SYNC_RULES_TXT.parent.mkdir(parents=True)
        self.runner.SYNC_RULES_TXT.write_text('# >> Surge\n')
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.gemini = ('# Google AI Studio\n### GenAI\n### Tools\n'
                       '# > API\n# existing documentation\n// literal comment\n'
                       'DOMAIN,old.example\nDOMAIN,retained.example\n')
        body = ('// Google AI Studio\n# > API\n// existing documentation\n// literal comment\n'
                'DOMAIN,old.example\nDOMAIN,retained.example\n')
        self.write('Gemini', self.gemini)
        self.write('OpenAI', '# > OpenAI\n### GenAI\nDOMAIN,openai.example\n')
        self.write('Meta', 'DOMAIN,independent.example\n')
        self.write('GenAI', '## GenAI\n# Google\n' + body
                   + '\n# Meta\n// spacing  \nDOMAIN,manual.example\n\n# OpenAI\nDOMAIN,openai.example\n')
        self.write('Tools', '# Gemini\n' + body)
        self.base = self.commit('Coherent inputs and both projections')

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.repo, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.git('add', '.')
        self.git('commit', '-qm', message)
        return self.git('rev-parse', 'HEAD')

    def write(self, name, content):
        (self.rules_dir / f'{name}.list').write_text(content)

    def read(self, name):
        return (self.rules_dir / f'{name}.list').read_text()

    def edit(self, name, old, new):
        text = self.read(name)
        self.assertEqual(text.count(old), 1)
        self.write(name, text.replace(old, new))

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.rules_dir.glob('*.list')}

    def event(self, base=None, event='push'):
        env = {'SYNC_EVENT_NAME': event,
               'SYNC_BASE_SHA': (base or self.base) if event == 'push' else '',
               'SYNC_EVENT_SHA': self.git('rev-parse', 'HEAD')}
        return patch.dict(os.environ, env)

    def sync(self, base=None, event='push', rules=None):
        with self.event(base, event), contextlib.redirect_stdout(io.StringIO()):
            self.runner.sync_mixed_rules(rules)

    def assert_conflict(self, **kwargs):
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.sync(**kwargs)
        self.assertEqual(self.snapshot(), before)

    def test_reverse_propagates_addition_deletion_and_reordering_preserving_source_metadata(self):
        old = 'DOMAIN,old.example\nDOMAIN,retained.example'
        new = 'DOMAIN,retained.example\nDOMAIN,new.example'
        self.edit('GenAI', old, new)
        self.commit('Edit Google section via GenAI')
        parent, second = self.read('GenAI'), self.read('Tools')
        self.sync()
        self.assertEqual(self.read('GenAI'), parent)
        self.assertEqual(self.read('Gemini'), self.gemini.replace(old, new))
        self.assertEqual(self.read('Tools'), second.replace(old, new))
        self.commit('Publish propagated edits')
        before = self.snapshot()
        self.sync(event='schedule')
        self.assertEqual(self.snapshot(), before)

    def test_disjoint_source_parent_and_handwritten_edits_in_one_push(self):
        self.edit('GenAI', 'old.example', 'from-parent.example')
        self.edit('GenAI', 'manual.example', 'new-manual.example')
        self.edit('OpenAI', 'openai.example', 'from-child.example')
        self.commit('Independent edits to different sections')
        parent = self.read('GenAI')
        self.sync()
        self.assertEqual(self.read('GenAI'), parent.replace('openai.example', 'from-child.example'))
        self.assertEqual(self.read('Gemini'), self.gemini.replace('old.example', 'from-parent.example'))
        self.assertIn('DOMAIN,from-parent.example', self.read('Tools'))
        self.assertEqual(self.read('Meta'), 'DOMAIN,independent.example\n')

    def test_conflicting_parent_and_source_edits_leave_every_file_untouched(self):
        self.edit('GenAI', 'old.example', 'parent.example')
        self.edit('Gemini', 'old.example', 'source.example')
        self.edit('OpenAI', 'openai.example', 'independent-change.example')
        self.commit('Conflicting edits')
        self.assert_conflict()

    def test_multiple_targets_disagree_on_the_same_source(self):
        self.edit('GenAI', 'old.example', 'first.example')
        self.edit('Tools', 'old.example', 'second.example')
        self.commit('Different edits at two targets')
        self.assert_conflict()

    def test_identical_changes_from_both_parents_are_accepted(self):
        for name in ('GenAI', 'Tools'):
            self.edit(name, 'old.example', 'agreed.example')
        self.commit('Matching edits at two targets')
        parents = [self.read(name) for name in ('GenAI', 'Tools')]
        self.sync()
        self.assertEqual(self.read('Gemini'), self.gemini.replace('old.example', 'agreed.example'))
        self.assertEqual(parents, [self.read(name) for name in ('GenAI', 'Tools')])

    def test_single_section_member_keeps_its_heading_without_nesting(self):
        self.write('Hub', '# > Manual\nDOMAIN,manual.example\n')
        base = self.commit('Handwritten flat target')
        self.write('Store', '# > Vendor Store\n### Hub\n## note\nDOMAIN,store.example\n')
        self.commit('Single-section member joins')
        self.sync(base)
        hub = '# > Manual\nDOMAIN,manual.example\n\n# > Vendor Store\n## note\nDOMAIN,store.example\n'
        self.assertEqual(self.read('Hub'), hub)
        base = self.commit('Projected')
        self.edit('Hub', 'store.example', 'edited.example')
        self.commit('Edit the flat section')
        self.sync(base)
        self.assertEqual(self.read('Store'), '# > Vendor Store\n### Hub\n## note\nDOMAIN,edited.example\n')
        self.assertEqual(self.read('Hub'), hub.replace('store.example', 'edited.example'))

    def test_previously_wrapped_single_section_is_flattened(self):
        self.write('Store', '# > Vendor Store\n### Hub\nDOMAIN,store.example\n')
        self.write('Hub', '# > Manual\nDOMAIN,manual.example\n\n'
                   '# > Store\n# >> Vendor Store\nDOMAIN,store.example\n')
        base = self.commit('Layout from the older generator')
        for event in ('push', 'schedule'):
            self.sync(base, event=event)
            self.assertEqual(self.read('Hub'), '# > Manual\nDOMAIN,manual.example\n\n'
                             '# > Vendor Store\nDOMAIN,store.example\n')
            self.assertEqual(self.read('Store'), '# > Vendor Store\n### Hub\nDOMAIN,store.example\n')

    def test_nested_outer_edits_reach_leaf_without_leaking_intermediate_manual_rules(self):
        self.write('Leaf', '# > Leaf\n### Tier\nDOMAIN,leaf.example\n')
        self.write('Tier', '# > Leaf\n### All\nDOMAIN,leaf.example\n\n'
                   '# > Local only\nDOMAIN,local.example\n')
        self.write('All', '# > Tier\n# >> Leaf\nDOMAIN,leaf.example\n\n'
                   '# >> Local only\nDOMAIN,local.example\n')
        base = self.commit('Nested targets')
        self.edit('All', 'leaf.example', 'outer-leaf.example')
        self.edit('All', 'local.example', 'outer-local.example')
        self.commit('Edit two nested subsections')
        outer = self.read('All')
        self.sync(base)
        self.assertEqual(self.read('All'), outer)
        self.assertEqual(self.read('Leaf'), '# > Leaf\n### Tier\nDOMAIN,outer-leaf.example\n')
        self.assertEqual(self.read('Tier'), '# > Leaf\n### All\nDOMAIN,outer-leaf.example\n\n'
                         '# > Local only\nDOMAIN,outer-local.example\n')

    def test_reverse_keeps_original_comment_style_and_line_endings(self):
        source = self.rules_dir / 'Gemini.list'
        original = self.gemini.rstrip('\n').replace('\n', '\r\n').encode()
        source.write_bytes(original)
        base = self.commit('CRLF member with no final newline')
        self.edit('GenAI', '// existing documentation', '// edited documentation')
        self.edit('GenAI', '// literal comment', '// edited literal')
        self.commit('Edit both forms of projected comments')
        self.sync(base)
        expected = original.replace(b'# existing documentation', b'# edited documentation')
        self.assertEqual(source.read_bytes(), expected.replace(b'// literal comment', b'// edited literal'))

    def test_tagged_section_cannot_be_removed_renamed_or_emptied(self):
        original = self.read('GenAI')
        for replacement in ('', '# Renamed\nDOMAIN,openai.example\n', '# OpenAI\n// empty\n'):
            with self.subTest(replacement=replacement):
                self.write('GenAI', original.replace('# OpenAI\nDOMAIN,openai.example\n', replacement))
                self.commit('Remove, rename or empty a managed section')
                self.assert_conflict()

    def test_pure_mirror_cannot_receive_an_edit_through_a_parent(self):
        self.write('Mirror', '### fork from https://example.invalid/list\n### Finance\n'
                   '# > Mirror\nDOMAIN,upstream.example\n')
        self.write('Finance', '# > Mirror\nDOMAIN,upstream.example\n')
        base = self.commit('Add external mirror')
        self.edit('Finance', 'upstream.example', 'local.example')
        self.commit('Edit upstream-owned rule indirectly')
        rules = {'surge': [{'name': 'Mirror', 'url': 'https://example.invalid/list', 'overrides': {}}],
                 'surge_domainset': [], 'clash': [], 'module': []}
        self.assert_conflict(base=base, rules=rules)

    def test_mirrored_prefix_is_preserved_when_a_parent_edits_its_local_tail(self):
        source = ('### fork from https://example.invalid/list\n### Finance\n# > Mirror\n'
                  'DOMAIN,upstream.example\n### LOCAL RULES\nDOMAIN,editable.example\n')
        self.write('Mirror', source)
        self.write('Finance', '# > Mirror\nDOMAIN,upstream.example\nDOMAIN,editable.example\n')
        base = self.commit('Mirror with a local tail')
        rules = {'surge': [{'name': 'Mirror', 'url': 'https://example.invalid/list', 'overrides': {}}],
                 'surge_domainset': [], 'clash': [], 'module': []}
        self.edit('Finance', 'editable.example', 'new-local.example')
        self.commit('Edit local rule through its parent')
        self.sync(base, rules=rules)
        self.assertEqual(self.read('Mirror'), source.replace('editable.example', 'new-local.example'))
        base = self.commit('Publish edited tail')
        self.edit('Finance', 'upstream.example', 'forbidden.example')
        self.commit('Edit remote rule through its parent')
        self.assert_conflict(base=base, rules=rules)

    def test_removing_a_membership_releases_only_that_parents_section(self):
        self.edit('Gemini', '### GenAI\n', '')
        self.edit('Gemini', 'old.example', 'member.example')
        self.edit('GenAI', 'old.example', 'manual.example')
        self.commit('Detach from one of two parents')
        detached = self.read('GenAI')
        self.sync()
        self.assertEqual(self.read('GenAI'), detached)
        self.assertIn('DOMAIN,member.example', self.read('Gemini'))
        self.assertIn('DOMAIN,member.example', self.read('Tools'))

    def test_new_membership_cannot_overwrite_a_simultaneous_edit_to_a_formerly_manual_section(self):
        self.edit('Meta', 'DOMAIN,independent.example', '# > Meta\n### GenAI\nDOMAIN,independent.example')
        self.edit('GenAI', 'manual.example', 'new-manual.example')
        self.commit('Join GenAI while its existing Meta section is also edited')
        self.assert_conflict()

    def test_first_tag_to_an_existing_target_detects_a_concurrent_section_edit(self):
        self.write('Catalog', '# > Meta\nDOMAIN,previous.example\n')
        base = self.commit('Manual catalog with no tagged members yet')
        self.edit('Meta', 'DOMAIN,independent.example', '### Catalog\nDOMAIN,independent.example')
        self.edit('Catalog', 'previous.example', 'new-manual.example')
        self.commit('Add the first member while the catalog is also edited')
        self.assert_conflict(base=base)

    def test_new_target_preserves_handwritten_input_when_member_is_first_linked(self):
        self.edit('Meta', 'DOMAIN,independent.example', '### Catalog\nDOMAIN,independent.example')
        self.write('Catalog', '# > Meta\nDOMAIN,handwritten.example\n')
        self.commit('Create a new target with different rules for the same section')
        self.assert_conflict()
        self.write('Catalog', '# > Meta\n// retain this note\n')
        self.commit('Keep only the handwritten note')
        self.assert_conflict()

    def test_new_targets_accept_missing_empty_or_matching_member_sections(self):
        rule = 'DOMAIN,independent.example\n'
        targets = {'Missing': '## Catalog\n', 'Empty': '# > Meta\n  \n',
                   'Matching': '# > Meta\n' + rule}
        self.write('Meta', ''.join('### ' + name + '\n' for name in targets) + rule)
        for name, initial in targets.items():
            self.write(name, initial)
        self.commit('Initialize three new catalogs')
        self.sync()
        for name in targets:
            with self.subTest(name=name):
                self.assertEqual(self.read(name).count(rule), 1)
                self.assertIn('# > Meta\n', self.read(name))

    def test_schedule_and_later_unrelated_push_do_not_discard_a_pending_parent_edit(self):
        self.edit('GenAI', 'old.example', 'pending.example')
        pending = self.commit('Aggregate edit whose workflow has not published')
        self.write('Unrelated', 'DOMAIN,unrelated.example\n')
        self.commit('Unrelated change')
        self.assert_conflict(base=pending)
        self.assert_conflict(event='schedule')

    def test_sync_refreshes_remote_prefix_and_reverses_local_edit_in_one_run(self):
        url = 'https://example.invalid/list'
        self.runner.SYNC_RULES_TXT.write_text(f'# >> Surge\n{url},Mirror\n')
        source = (f'### fork from {url}\n### Finance\n# > Mirror\n'
                  'DOMAIN,upstream.example\n### LOCAL RULES\nDOMAIN,local.example\n')
        self.write('Mirror', source)
        self.write('Finance', '# > Mirror\nDOMAIN,upstream.example\nDOMAIN,local.example\n')
        base = self.commit('Declare mirror with local tail')
        self.edit('Finance', 'local.example', 'edited.example')
        self.commit('Edit the local rule via Finance')
        batch = {url: '# > Mirror\nDOMAIN,fresh.example\n'}
        with self.event(base), patch.object(self.runner, 'prefetch_urls', return_value=batch), \
                contextlib.redirect_stdout(io.StringIO()):
            self.runner.main()
        updated = source.replace('upstream.example', 'fresh.example').replace('local.example', 'edited.example')
        self.assertEqual(self.read('Mirror'), updated)
        self.assertEqual(self.read('Finance'), '# > Mirror\nDOMAIN,fresh.example\nDOMAIN,edited.example\n')
        for stem in ('Mirror', 'Finance'):
            clash = (self.runner.CLASH_DIR / f'{stem}.yaml').read_text()
            for domain in ('fresh.example', 'edited.example'):
                self.assertIn(domain, clash)

    def test_streaming_and_generic_reverse_edits_to_one_member_cannot_publish_conflicting_rules(self):
        self.write('Video', '# > Video\n### Streaming\n### Catalog\nDOMAIN,video.example\n')
        for parent in ('Streaming', 'Catalog'):
            self.write(parent, '# > Video\nDOMAIN,video.example\n')
        base = self.commit('Share a member between Streaming and a generic target')
        self.edit('Streaming', 'video.example', 'streaming.example')
        self.edit('Catalog', 'video.example', 'catalog.example')
        self.commit('Edit the same member through different aggregate systems')
        before = self.snapshot()
        with self.event(base), patch.object(self.runner, 'prefetch_urls', return_value={}), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            self.runner.main()
        self.assertFalse(self.runner.CLASH_DIR.exists())
        self.assertEqual(self.snapshot(), before)
