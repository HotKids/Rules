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
