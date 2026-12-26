"""Keep binary rule sets aligned with supported sources."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import support  # Add the scripts directory to the import path.
import compile_rules


class CompileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sources = self.root / "sing-box/source"
        self.srs = self.root / "sing-box/rule-set"
        self.clash = self.root / "Clash/RuleSet"
        for folder in (self.sources, self.srs, self.clash, self.root / "Clash/Script"):
            folder.mkdir(parents=True)
        self.stale = [self.srs / "Apple CN.srs", self.clash / "Old Set.mrs"]
        for path in self.stale:
            path.write_bytes(b"last good version")

    def add_sources(self):
        (self.sources / "a.json").write_text('{"version": 3, "rules": [{"domain": "example.org"}]}')
        (self.clash / "b.yaml").write_text("payload:\n  - 'example.org'\n")

    def assert_blocked(self, reason):
        with patch.object(subprocess, "run") as run, self.assertRaisesRegex(ValueError, reason):
            compile_rules.compile_rules(self.root)
        run.assert_not_called()
        for path in self.stale:
            self.assertEqual(path.read_bytes(), b"last good version")

    def test_empty_inputs_on_either_side_stop_before_compilation(self):
        self.assert_blocked("no compilable")
        self.add_sources()
        (self.sources / "a.json").unlink()
        self.assert_blocked("no compilable")
        self.add_sources()
        (self.clash / "b.yaml").unlink()
        self.assert_blocked("no compilable")
        (self.clash / "d.yaml").write_text("payload:\n  - DOMAIN,example.org\n")
        self.assert_blocked("no compilable")

    def test_protect_encoded_srs_and_pinned_mrs_in_all_generated_profiles(self):
        self.add_sources()
        config = self.root / "sing-box/config.json"
        raw = "https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/rule-set/"
        config.write_text(json.dumps({"route": {"rule_set": [{"url": raw + "Apple%20CN.srs?x=1"}]}}))
        self.assert_blocked("Apple CN.srs")
        config.unlink()
        url = f"https://fastly.jsdelivr.net/gh/HotKids/Rules@{'0' * 40}/Clash/RuleSet/Old%20Set.mrs"
        for profile in ("Mihomo.yaml", "Sample.yaml", "Script/Stash.stoverride", "Script/Script.js"):
            with self.subTest(profile=profile):
                path = self.root / "Clash" / profile
                provider = f"{{path: './cache/current.mrs', url: '{url}'}}"
                path.write_text(f"const provider = {provider};" if profile.endswith(".js")
                                else f"rule-providers:\n  Test: {provider}\n")
                self.assert_blocked("Old Set.mrs")
                path.unlink()

    def test_external_urls_and_cache_names_do_not_block_valid_removal(self):
        self.add_sources()
        (self.root / "sing-box/config.json").write_text(json.dumps({"route": {"rule_set": [
            {"url": "https://raw.githubusercontent.com/HotKids/Rules/master/sing-box/rule-set/a.srs"},
            {"url": "https://raw.githubusercontent.com/Other/Rules/master/sing-box/rule-set/Apple%20CN.srs"},
        ]}}))
        (self.root / "Clash/Mihomo.yaml").write_text(
            "rule-providers:\n"
            "  Local: {url: https://cdn.jsdelivr.net/gh/HotKids/Rules@master/Clash/RuleSet/b.mrs}\n"
            "  Other: {url: https://other.invalid/gh/HotKids/Rules@master/Clash/RuleSet/Old%20Set.mrs, "
            "path: './Old Set.mrs'}\n")
        with patch.object(subprocess, "run"):
            compile_rules.compile_rules(self.root)
        self.assertFalse(any(path.exists() for path in self.stale))

    def test_source_types_and_pruning_after_success_only(self):
        self.add_sources()
        with patch.object(subprocess, "run") as run:
            (self.clash / "c.txt").write_text('payload:\n  - "2001:db8::/32"\n')
            (self.clash / "d.yaml").write_text("payload:\n  - DOMAIN,example.org\n")
            kept = [self.srs / "a.srs", self.clash / "b.mrs", self.clash / "c.mrs"]
            self.stale.append(self.clash / "d.mrs")
            for path in kept + self.stale:
                path.touch()

            run.side_effect = [None, subprocess.CalledProcessError(1, "mihomo")]
            with self.assertRaises(subprocess.CalledProcessError):
                compile_rules.compile_rules(self.root)
            self.assertTrue(all(path.exists() for path in self.stale))

            run.reset_mock(side_effect=True)
            compile_rules.compile_rules(self.root)
            self.assertEqual([call.args[0][2] for call in run.call_args_list],
                             ["compile", "domain", "ipcidr"])
            self.assertTrue(all(path.exists() for path in kept))
            self.assertFalse(any(path.exists() for path in self.stale))
