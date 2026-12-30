"""Check repository-local references without executing workflow jobs."""
import re
import unittest

import yaml

from support import ROOT


class WorkflowTests(unittest.TestCase):
    def test_local_actions_and_script_paths_resolve(self):
        workflows = ROOT / ".github/workflows"
        for file in workflows.glob("*.yml"):
            workflow = yaml.load(file.read_text(), Loader=yaml.BaseLoader)
            for job in workflow["jobs"].values():
                for step in job.get("steps", []):
                    uses = step.get("uses", "")
                    if uses.startswith("./"):
                        self.assertTrue((ROOT / uses / "action.yml").is_file(), (file.name, uses))
            for path in re.findall(r"\.github/scripts/[\w./-]+", file.read_text()):
                self.assertTrue((ROOT / path).exists(), (file.name, path))

    def test_downstream_workflow_names_resolve(self):
        workflows = [yaml.load(p.read_text(), Loader=yaml.BaseLoader)
                     for p in (ROOT / ".github/workflows").glob("*.yml")]
        names = {item["name"] for item in workflows}
        for item in workflows:
            upstream = item["on"].get("workflow_run", {}).get("workflows", [])
            self.assertFalse(set(upstream) - names, item["name"])

    def test_push_paths_keep_shared_changes_on_one_publication_chain(self):
        from fnmatch import fnmatchcase

        paths = {}
        for file in (ROOT / ".github/workflows").glob("*.yml"):
            workflow = yaml.load(file.read_text(), Loader=yaml.BaseLoader)
            if "push" in workflow["on"]:
                paths[file.stem] = workflow["on"]["push"]["paths"]

        def triggered(path):
            return {name for name, patterns in paths.items()
                    if any(fnmatchcase(path, pattern) for pattern in patterns)}

        for path in (".github/scripts/validate.py", ".github/scripts/install_cores.py",
                     ".github/scripts/toolchain.json", ".github/scripts/requirements.txt",
                     ".github/scripts/_common.py", ".github/scripts/publish_generated.py",
                     ".github/actions/setup-runtime/action.yml"):
            self.assertEqual(triggered(path), {"lint", "sync-rules"}, path)
        for path in (".github/tests/gist/test_publish.py", ".github/tests/modules/test_convert.py",
                     ".github/tests/rules/test_sync.py", "Surge/Surfboard.conf", "Surge/Balloon.lcf"):
            self.assertEqual(triggered(path), {"lint"}, path)
        for path in ("Surge/Profile.conf", "Clash/General.yaml", ".github/scripts/templates/qx.ini"):
            self.assertEqual(triggered(path), {"lint", "sync-config"}, path)
        for path in ("Surge/MySurge.conf", ".github/scripts/gist_sync/stash.py"):
            self.assertEqual(triggered(path), {"lint", "sync-mihomo-gist"}, path)

    def test_sync_chain_and_manual_history_rewrite(self):
        workflows = {}
        for file in (ROOT / ".github/workflows").glob("*.yml"):
            item = yaml.load(file.read_text(), Loader=yaml.BaseLoader)
            workflows[item["name"]] = item["on"]
        self.assertEqual(set(workflows["Rewrite Commit Messages"]), {"workflow_dispatch"})
        self.assertEqual(set(workflows["Sync Config"]["workflow_run"]["workflows"]),
                         {"Sync Rules", "Rewrite Commit Messages"})
        self.assertEqual(workflows["Sync Gist"]["workflow_run"]["workflows"], ["Sync Config"])
        for name in ("Sync Rules", "Sync Config", "Sync Gist"):
            self.assertIn("workflow_dispatch", workflows[name])
        for name in ("Sync Rules", "Sync Gist"):
            self.assertTrue(workflows[name]["schedule"])
