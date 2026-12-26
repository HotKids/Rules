"""Keep binary rule sets aligned with supported sources."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import support  # Add the scripts directory to the import path.
import compile_rules


class CompileTests(unittest.TestCase):
    def test_source_types_and_pruning_after_success_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, "run") as run:
            root = Path(tmp)
            sources = root / "sing-box/source"
            srs = root / "sing-box/rule-set"
            clash = root / "Clash/RuleSet"
            for folder in (sources, srs, clash):
                folder.mkdir(parents=True)
            (sources / "a.json").touch()
            (clash / "b.yaml").write_text("payload:\n  - 'example.org'\n")
            (clash / "c.txt").write_text('payload:\n  - "2001:db8::/32"\n')
            (clash / "d.yaml").write_text("payload:\n  - DOMAIN,example.org\n")
            kept = [srs / "a.srs", clash / "b.mrs", clash / "c.mrs"]
            stale = [srs / "missing.srs", clash / "d.mrs"]
            for path in kept + stale:
                path.touch()

            run.side_effect = [None, subprocess.CalledProcessError(1, "mihomo")]
            with self.assertRaises(subprocess.CalledProcessError):
                compile_rules.compile_rules(root)
            self.assertTrue(all(path.exists() for path in stale))

            run.reset_mock(side_effect=True)
            compile_rules.compile_rules(root)
            self.assertEqual([call.args[0][2] for call in run.call_args_list],
                             ["compile", "domain", "ipcidr"])
            self.assertTrue(all(path.exists() for path in kept))
            self.assertFalse(any(path.exists() for path in stale))
