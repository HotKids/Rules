"""Offline checks for the BlockAds Surge aggregator."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


class AggregateInputTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("sync_modules_aggregate", SCRIPTS / "sync-modules.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.module.OUTPUT_FILE = self.root / "BlockAds.sgmodule"
        self.output = self.module.OUTPUT_FILE
        self.sources = {
            "zulu": (
                "#!name=Zulu去广告\n#!arguments=enabled:true\n"
                "#!arguments-desc=enabled:Upstream choice\n#!date=2026-01-02\n"
                "[MITM]\nhostname = %APPEND% api.zulu.example\n"
                "[Script]\nZulu = type=http-response,pattern=^https://api\\.zulu\\.example/,"
                "script-path=https://example.invalid/zulu_remove.js,argument={{{enabled}}}\n"
            ),
            "alpha": (
                "#!name=Alpha去广告\n[Rule]\nDOMAIN,api.alpha.example,REJECT\n"
                "[Script]\nAlpha = type=http-response,pattern=^https://api\\.alpha\\.example/,"
                "script-path=https://example.invalid/alpha_remove.js\n"
                "[MITM]\nhostname = api.alpha.example\n"
            ),
        }
        self.entries = [("zulu", "zulu"), ("alpha", "alpha")]

    def aggregate(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.module.aggregate(**kwargs)

    def test_preserve_manual_headers_and_rebuild_source_controls(self):
        self.output.write_text(
            "#!name=Fixture\n#!desc=Stable description\n#!category=去广告\n#!remark=Stable remark\n"
            "#!arguments=stale:false\n#!arguments-desc=Stale help\n", encoding="utf-8")
        content = self.aggregate(url_alias_list=self.entries, source_texts=self.sources)
        self.assertEqual(content, self.output.read_text(encoding="utf-8"))
        header = self.module.parse_sgmodule(content)["meta"]
        self.assertEqual(header["name"], "Fixture")
        self.assertEqual(header["desc"], "Stable description")
        self.assertEqual(header["category"], "去广告")
        self.assertEqual(header["remark"], "Stable remark")
        self.assertEqual(header["arguments"], "Zulu:zulu,Zulu-enabled:true,Alpha:alpha")
        self.assertIn("enabled:Upstream choice", header["arguments-desc"])
        self.assertNotIn("Stale help", content)
        self.assertRegex(header["date"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertIn("hostname = %APPEND% api.{{{Alpha}}}.example, api.{{{Zulu}}}.example", content)
        self.assertIn("argument={{{Zulu-enabled}}}", content)
        self.assertIn("pattern=^https://api\\.{{{Zulu}}}\\.example/", content)
        self.assertIn("script-path=https://example.invalid/zulu_remove.js", content)
        self.assertLess(content.index("# > Alpha去广告", content.index("[Script]")),
                        content.index("# > Zulu去广告", content.index("[Script]")))

    def test_load_enabled_sources_in_manifest_order(self):
        listing = self.root / "sources.txt"
        listing.write_text("# disabled,off\nzulu,zulu\n\nalpha,alpha\n", encoding="utf-8")
        with patch.object(self.module, "SYNC_TXT", listing), \
             patch.object(self.module, "prefetch_urls", return_value=self.sources) as fetch:
            self.assertEqual(self.module.load_urls(), self.entries)
            self.aggregate()
            fetch.assert_called_once_with(["zulu", "alpha"], self.module._UA, encode=True)

    def test_reject_duplicate_titles_controls_and_prefixed_options(self):
        for second in ("Zulu去广告", "Zulu", "Zulu-enabled"):
            sources = dict(self.sources)
            sources["alpha"] = sources["alpha"].replace("Alpha去广告", second)
            with self.subTest(second=second), self.assertRaisesRegex(ValueError, "重复"):
                self.aggregate(url_alias_list=self.entries, source_texts=sources)
            self.assertFalse(self.output.exists())

    def test_fixed_rules_and_rewrites_share_only_their_apps_switch(self):
        sources = dict(self.sources)
        sources['zulu'] += ('[Rule]\nIP-CIDR,192.0.2.1/32,REJECT,no-resolve\n'
                            'DOMAIN,fixed.example,REJECT\n# operator note\n'
                            '[Map Local]\n^https://fixed.example data-type=text data=""\n')
        content = self.aggregate(url_alias_list=self.entries, source_texts=sources)
        zulu = ' //!REQUIREMENT "\'{{{Zulu}}}\' != \'NO\'"'
        alpha = ' //!REQUIREMENT "\'{{{Alpha}}}\' != \'NO\'"'
        for line in ('IP-CIDR,192.0.2.1/32,REJECT,no-resolve', 'DOMAIN,fixed.example,REJECT',
                     '^https://fixed.example data-type=text data=""'):
            self.assertIn(line + zulu, content.splitlines())
        self.assertIn('DOMAIN,api.{{{Alpha}}}.example,REJECT' + alpha, content.splitlines())
        self.assertIn('# operator note', content.splitlines())
        self.assertIn('script-path=https://example.invalid/alpha_remove.js' + alpha, content)

    def test_upstream_conditions_retain_position_and_precedence(self):
        rule = 'DOMAIN,fixed.example,REJECT'
        zulu = "'{{{Zulu}}}' != 'NO'"
        existing = "CORE_VERSION<30 OR SYSTEM=='iOS'"
        guard = self.module.app_controlled_line
        self.assertEqual(guard(f'#!REQUIREMENT "{existing}" {rule}', 'Zulu'),
                         f'#!REQUIREMENT "({existing}) AND ({zulu})" {rule}')
        self.assertEqual(guard(rule + ' //!REQUIREMENT CORE_VERSION>=20', 'Zulu'),
                         rule + f' //!REQUIREMENT "(CORE_VERSION>=20) AND ({zulu})"')
        self.assertEqual(guard(rule + ' #!IOS-ONLY', 'Zulu'),
                         rule + f''' #!REQUIREMENT "(SYSTEM == 'iOS') AND ({zulu})"''')
        self.assertEqual(guard('// note #!IOS-ONLY', 'Zulu'), '// note #!IOS-ONLY')

    def test_missing_source_preserves_previous_output(self):
        self.output.write_text("previous complete output", encoding="utf-8")
        with patch.object(self.module, "prefetch_urls") as fetch:
            with self.assertRaisesRegex(ValueError, "alpha"):
                self.aggregate(url_alias_list=self.entries, source_texts={"zulu": self.sources["zulu"]},
                               output_file=self.output)
        fetch.assert_not_called()
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous complete output")

    def test_date_only_refresh_preserves_bytes_but_rule_change_writes_new_stamp(self):
        old = '#!name=Fixture\n#!date=2026-01-01 12:00:00\n[Rule]\nDOMAIN,old.example,REJECT\n'
        self.output.write_text(old, encoding="utf-8")
        refreshed = old.replace('2026-01-01', '2026-01-02')
        self.assertFalse(self.module._write_stamped_if_changed(self.output, refreshed))
        self.assertEqual(self.output.read_bytes(), old.encode())
        changed = refreshed.replace('old.example', 'new.example')
        self.assertTrue(self.module._write_stamped_if_changed(self.output, changed))
        self.assertEqual(self.output.read_bytes(), changed.encode())


if __name__ == "__main__":
    unittest.main()
