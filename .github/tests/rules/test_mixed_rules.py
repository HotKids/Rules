"""Membership comments project one local rule file into existing aggregate sections."""
from pathlib import Path
import tempfile
import unittest

from support import load_rules


class MixedRuleTests(unittest.TestCase):
    def setUp(self):
        self.runner = load_rules()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runner.REPO_ROOT = self.root
        self.root = self.root / 'Surge/RULE-SET'
        self.root.mkdir(parents=True)
        self.runner.SURGE_DIR = self.root
        self.genai = self.root / 'GenAI.list'
        self.gemini = self.root / 'Gemini.list'

    def test_shared_domains_preserve_both_members_and_reverse_edits(self):
        other = self.root / 'Other.list'
        common = 'DOMAIN-SUFFIX,shared.example'
        self.genai.write_text('# Google\n\n# Other\n')
        self.gemini.write_text(f'# Google\n### GenAI\n{common}\n')
        other.write_text(f'# Other\n### GenAI\n{common}\nDOMAIN,old.example\n')
        self.runner.sync_mixed_rules()
        rendered = self.genai.read_text()
        self.assertEqual(rendered.count(common), 1)
        self.assertIn('// @shared DOMAIN-SUFFIX shared.example', rendered)
        baseline = self.runner._mixed_texts()
        self.genai.write_text(rendered.replace('old.example', 'new.example'))
        self.runner.sync_mixed_rules(baseline=baseline)
        self.assertIn(common, other.read_text())
        self.assertIn('DOMAIN,new.example', other.read_text())
        baseline = self.runner._mixed_texts()
        self.gemini.write_text('# Google\n### GenAI\nDOMAIN,new-owner.example\n')
        self.runner.sync_mixed_rules(baseline=baseline)
        self.assertIn(common, self.genai.read_text())
        self.assertNotIn('@shared', self.genai.read_text())

    def test_member_edits_update_natural_sections_in_place(self):
        manual = '# Meta\n// keep this line and its spacing  \nDOMAIN,manual.example\n'
        original = ('## GenAI\n# Google\nDOMAIN,removed.example\n\n'
                    + manual + '\n# Apple Intelligence\nDOMAIN,old-apple.example\n')
        self.genai.write_text(original)
        source = ('# Google AI Studio\n### GenAI\n# > AI Studio\n# documentation\n'
                  'DOMAIN,studio.example\n# > Google Colab\nDOMAIN,colab.example\n')
        self.gemini.write_text(source)
        apple = self.root / 'Apple/Apple Intelligence.list'
        apple.parent.mkdir()
        apple.write_text('# > Apple Intelligence\n### GenAI\nDOMAIN,apple.example\n')
        (self.root / 'Dola.list').write_text('# > Dola\nDOMAIN,unselected.example\n')

        self.runner.sync_mixed_rules()
        current = self.genai.read_text()
        self.assertIn('# Google\n// Google AI Studio\n# > AI Studio\n// documentation\nDOMAIN,studio.example\n'
                      '# > Google Colab\nDOMAIN,colab.example\n', current)
        self.assertIn(manual, current)
        self.assertLess(current.index('# Google\n'), current.index(manual))
        self.assertLess(current.index(manual), current.index('# Apple Intelligence\n'))
        self.assertIn('# Apple Intelligence\nDOMAIN,apple.example\n', current)
        self.assertNotIn('### GenAI', current)
        self.assertNotIn('removed.example', current)
        self.assertNotIn('old-apple.example', current)
        self.assertNotIn('unselected.example', current)
        self.assertEqual(self.gemini.read_text(), source)

        self.gemini.write_text(source.replace('DOMAIN,studio.example', 'DOMAIN,new.example'))
        self.runner.sync_mixed_rules()
        self.assertEqual(self.genai.read_text(), current.replace('DOMAIN,studio.example', 'DOMAIN,new.example'))
        before = self.genai.stat().st_mtime_ns
        self.runner.sync_mixed_rules()
        self.assertEqual(self.genai.stat().st_mtime_ns, before)

    def test_new_member_appends_and_untagging_leaves_a_manual_section(self):
        self.genai.write_text('## GenAI\n# Meta\nDOMAIN,meta.example\n')
        member = self.root / 'Another.list'
        member.write_text('# > Another\n### GenAI\nDOMAIN,another.example\n')
        self.runner.sync_mixed_rules()
        published = self.genai.read_text()
        self.assertEqual(published, '## GenAI\n# Meta\nDOMAIN,meta.example\n\n'
                         '# Another\nDOMAIN,another.example\n')
        member.write_text('# > Another\nDOMAIN,private.example\n')
        self.runner.sync_mixed_rules()
        self.assertEqual(self.genai.read_text(), published)

    def test_invalid_tagged_member_does_not_partially_refresh_aggregate(self):
        original = '## GenAI\n# Google\nDOMAIN,old.example\n\n# OpenAI\nDOMAIN,keep.example\n'
        self.genai.write_text(original)
        self.gemini.write_text('# Google AI Studio\n### GenAI\nDOMAIN,new.example\n')
        (self.root / 'OpenAI.list').write_text('# OpenAI\n### GenAI\n// Empty source\n')
        with self.assertRaises((ValueError, RuntimeError)):
            self.runner.sync_mixed_rules()
        self.assertEqual(self.genai.read_text(), original)

    def test_one_source_can_update_two_named_targets_with_existing_headings(self):
        finance = self.root / 'Finance.list'
        cntv = self.root / 'Asia/CN TV.list'
        cntv.parent.mkdir()
        manual = '# > Manual\n// a note  \nDOMAIN,manual.example\n'
        for target in (finance, cntv):
            target.write_text('# > Shared\nDOMAIN,old.example\n\n' + manual)
        source = self.root / 'Shared.list'
        source.write_text('# > Shared\n### Finance\n### Asia/CN TV\n'
                          '### fork from https://example.invalid/source\nDOMAIN,new.example\n')
        self.runner.sync_mixed_rules()
        for target in (finance, cntv):
            with self.subTest(target=target.name):
                content = target.read_text()
                self.assertTrue(content.startswith('# > Shared\n'))
                self.assertIn('DOMAIN,new.example\n', content)
                self.assertIn(manual, content)
                self.assertNotIn('old.example', content)
                self.assertNotIn('### Finance', content)
                self.assertNotIn('### Asia/CN TV', content)

    def test_cycle_does_not_publish_other_pending_aggregates(self):
        files = {'Alpha': '# > Alpha\n### Beta\nDOMAIN,alpha.example\n',
                 'Beta': '# > Beta\n### Alpha\nDOMAIN,beta.example\n',
                 'New': '# > New\n### AReady\nDOMAIN,new.example\n',
                 'AReady': '# > New\nDOMAIN,old.example\n'}
        for name, text in files.items():
            (self.root / f'{name}.list').write_text(text)
        with self.assertRaises((ValueError, RuntimeError)):
            self.runner.sync_mixed_rules()
        for name, text in files.items():
            self.assertEqual((self.root / f'{name}.list').read_text(), text)

    def test_nested_target_sees_updated_member_content_in_one_run(self):
        inner = self.root / 'Tier.list'
        outer = self.root / 'All.list'
        inner.write_text('# > Child\n### All\nDOMAIN,old.example\n')
        outer.write_text('# > Tier\nDOMAIN,old.example\n')
        (self.root / 'Child.list').write_text('# > Child\n### Tier\nDOMAIN,fresh.example\n')
        self.runner.sync_mixed_rules()
        for target in (inner, outer):
            self.assertIn('DOMAIN,fresh.example', target.read_text().splitlines())
            self.assertNotIn('old.example', target.read_text())
        self.assertIn('### All', inner.read_text().splitlines())

    def test_flat_sections_with_an_intro_match_the_existing_subsection(self):
        target = self.root / 'Streaming+.list'
        intro = '# 一些无需验证地区的 HOST\n\n# > Disney+\nDOMAIN,manual.example\n\n'
        target.write_text(intro + '# > HBO Max\nDOMAIN,old.example\n')
        (self.root / 'HBO_Max.list').write_text(
            '### fork from https://example.invalid/source\n# > HBO Max\n### Streaming+\nDOMAIN,new.example\n')
        self.runner.sync_mixed_rules()
        self.assertEqual(target.read_text(), intro + '# > HBO Max\nDOMAIN,new.example\n')

    def test_upstream_refresh_preserves_local_membership_and_supplies_fresh_rules(self):
        url = 'https://example.invalid/PayPal.list'
        rules = {'surge': [{'url': url, 'name': 'PayPal', 'overrides': {}}],
                 'surge_domainset': [], 'clash': [], 'module': []}
        source = self.root / 'PayPal.list'
        source.write_text(f'### fork from {url}\n# > PayPal\n### Finance\nDOMAIN,old.example\n')
        target = self.root / 'Finance.list'
        target.write_text('# > PayPal\nDOMAIN,old.example\n')
        self.runner.fetch_external_rules(rules, {url: '# > PayPal\nDOMAIN,fresh.example\n'})
        self.runner.sync_mixed_rules(rules)
        self.assertIn('### Finance', source.read_text().splitlines())
        self.assertIn('DOMAIN,fresh.example', target.read_text().splitlines())
        self.assertNotIn('old.example', target.read_text())
        self.assertNotIn('### Finance', target.read_text())

    def test_streaming_membership_does_not_import_streaming_aggregates_or_metadata(self):
        self.genai.write_text('## GenAI\n# Meta\nDOMAIN,meta.example\n')
        for filename in ('Streaming', 'Streaming_US'):
            (self.root / f'{filename}.list').write_text(f'### GenAI\nDOMAIN,{filename}.example\n')
        member = self.root / 'Streaming+.list'
        for tag in ('### Streaming', '### Streaming US'):
            with self.subTest(tag=tag):
                source = f'# > Streaming+\n{tag}\n### GenAI\nDOMAIN,member.example\n'
                member.write_text(source)
                self.runner.sync_mixed_rules()
                self.assertEqual(self.genai.read_text(), '## GenAI\n# Meta\nDOMAIN,meta.example\n\n'
                                 '# Streaming+\nDOMAIN,member.example\n')
                self.assertEqual(member.read_text(), source)
                lines = source.splitlines()
                for output in (self.runner.convert_qx(lines, 'Proxy'), self.runner.convert_clash(lines)):
                    self.assertIn('member.example', output)
                    self.assertNotIn('###', output)
