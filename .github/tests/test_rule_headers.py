"""Merged rule sets keep their title and label only nonempty source sections."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))


class RuleHeaderTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('rule_headers_fixture', SCRIPTS / 'sync-rules.py')
        self.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runner)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.runner.REPO_ROOT = self.root
        self.runner.SURGE_DIR = self.root / 'Surge/RULE-SET'
        self.runner.SURGE_DIR.mkdir(parents=True)

    def fetch(self, name, sources):
        rules = {
            'surge': [{'url': url, 'name': name, 'overrides': {}} for url in sources],
            'surge_domainset': [], 'clash': [], 'module': [],
        }
        with contextlib.redirect_stdout(io.StringIO()):
            self.runner.fetch_external_rules(rules, sources)
        return self.runner.SURGE_DIR / f'{name}.list'

    def test_google_merge_uses_target_title_and_preserves_rules_on_repeat(self):
        base = 'https://example.invalid/Google.list'
        extra = 'https://example.invalid/Colab.list'
        sources = {
            base: ('# 内容：Google\n# 数量：2条\nDOMAIN-KEYWORD,google\n'
                   'DOMAIN-SUFFIX,googleapis.com\n'),
            extra: ('# > Google Colab\nDOMAIN-SUFFIX,googleapis.com\n'
                    'DOMAIN-SUFFIX,colab.dev\nDOMAIN,colab.new\n'),
        }
        target = self.fetch('Google', sources)
        expected = (f'### fork from {base} & {extra}\n# > Google\n'
                    'DOMAIN-KEYWORD,google\nDOMAIN-SUFFIX,googleapis.com\n'
                    '# > Google Colab\nDOMAIN-SUFFIX,colab.dev\nDOMAIN,colab.new\n')
        self.assertEqual(target.read_text(), expected)
        with patch.object(Path, 'write_text') as write:
            self.fetch('Google', sources)
        write.assert_not_called()
        self.assertEqual(target.read_text(), expected)

    def test_multiple_upstream_titles_use_target_basename(self):
        first = 'https://example.invalid/first.list'
        second = 'https://example.invalid/second.list'
        target = self.fetch('Services/Combined', {
            first: '# > First service\nDOMAIN,first.example.invalid\n',
            second: '# > Second service\nDOMAIN,second.example.invalid\n',
        })
        self.assertEqual(target.read_text(),
                         f'### fork from {first} & {second}\n# > Combined\n'
                         '# > First service\nDOMAIN,first.example.invalid\n'
                         '# > Second service\nDOMAIN,second.example.invalid\n')

    def test_empty_sections_and_repeated_target_titles_are_not_emitted(self):
        first = 'https://example.invalid/first.list'
        second = 'https://example.invalid/second.list'
        target = self.fetch('Services/Combined', {
            first: ('# > Combined\nDOMAIN,first.example.invalid\n'
                    '# > Empty section\nDOMAIN,first.example.invalid\n'
                    '# > Active section\nDOMAIN,active.example.invalid\n'),
            second: ('# > Empty source\nDOMAIN,first.example.invalid\n'
                     'DOMAIN,active.example.invalid\n'),
        })
        self.assertEqual(target.read_text(),
                         f'### fork from {first} & {second}\n# > Combined\n'
                         'DOMAIN,first.example.invalid\n'
                         '# > Active section\nDOMAIN,active.example.invalid\n')

    def test_single_source_preserves_upstream_titles(self):
        url = 'https://example.invalid/upstream.list'
        for headings, expected in [
            ('# > Upstream service\n', 'Upstream service'),
            ('# > First service\n# > Second service\n', 'First service & Second service'),
        ]:
            with self.subTest(expected=expected):
                target = self.fetch('LocalName', {url: headings + 'DOMAIN,example.invalid\n'})
                self.assertEqual(target.read_text(),
                                 f'### fork from {url}\n# > {expected}\nDOMAIN,example.invalid\n')

    def test_sources_without_titles_fall_back_to_target_basename(self):
        first = 'https://example.invalid/first.list'
        second = 'https://example.invalid/second.list'
        for sources in [
            {first: '# Plain comment\nDOMAIN,first.example.invalid\n'},
            {first: '# Plain comment\nDOMAIN,first.example.invalid\n',
             second: '// Another comment\nDOMAIN,second.example.invalid\n'},
        ]:
            with self.subTest(source_count=len(sources)):
                target = self.fetch('Services/LocalName', sources)
                self.assertEqual(target.read_text().splitlines()[1], '# > LocalName')

    def test_locally_tagged_upstream_member_survives_two_refreshes(self):
        (self.runner.SURGE_DIR / 'Finance.list').write_text('# > PayPal\n')
        (self.runner.SURGE_DIR / 'Another.list').write_text('# > Other\n')
        url = 'https://example.invalid/paypal'
        member = self.fetch('PayPal', {url: 'DOMAIN,old.invalid\n'})
        member.write_text(member.read_text() + '### Finance\n')
        source = '### Another\n# > PayPal\nDOMAIN,new.invalid\n'
        for _ in range(2):
            self.fetch('PayPal', {url: source})
            self.assertEqual(member.read_text(),
                             f'### fork from {url}\n### Finance\n# > PayPal\nDOMAIN,new.invalid\n')
        self.runner.cleanup_stale({'surge': [], 'surge_domainset': [], 'clash': []})
        self.assertTrue(member.exists())

    def test_upstream_mixed_target_keeps_only_local_tail_on_refresh(self):
        url = 'https://example.invalid/google'
        target = self.fetch('Google', {url: 'DOMAIN,kept.invalid\nDOMAIN,removed.invalid\n'})
        local = '# > Personal\nDOMAIN,handwritten.invalid\n'
        target.write_text(target.read_text() + local)
        (self.runner.SURGE_DIR / 'Colab.list').write_text('### Google\n# > Colab\nDOMAIN,colab.invalid\n')
        # A shortening upstream is also a prefix of the old file. The recorded hash
        # distinguishes an upstream deletion from the following handwritten section.
        self.fetch('Google', {url: 'DOMAIN,kept.invalid\n'})
        boundary = self.runner.LOCAL_RULES_BOUNDARY + '\n'
        self.assertEqual(target.read_text().partition(boundary)[2], local)
        self.assertNotIn('removed.invalid', target.read_text())
        self.fetch('Google', {url: 'DOMAIN,next.invalid\n'})
        self.assertEqual(target.read_text(), f'### fork from {url}\n# > Google\nDOMAIN,next.invalid\n'
                         + boundary + local)


if __name__ == '__main__':
    unittest.main()
