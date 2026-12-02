"""Exercise deployment entry points in a local Git clone with a fake Wrangler."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PANEL = Path(__file__).resolve().parents[1]
DB = "57b972fc-32e1-4e94-8a64-01e31f2b0b7b"
MOCK = """#!/usr/bin/env bash
set -eu
[[ "$1" == wrangler ]]
shift
printf '%s\\n' "$1" >> "$TEST_LOG"
case "$1" in
  whoami)
    [[ "$2" == --json ]]
    if [[ -e "$TEST_LOG.error" ]]; then echo 'request failed' >&2; exit 3; fi
    if [[ -e "$TEST_LOG.logged-out" ]]; then echo '{"loggedIn":false}'; exit 1; fi
    echo '{"loggedIn":true}' ;;
  login) rm -f "$TEST_LOG.logged-out" ;;
  secret)
    [[ "$2" == put ]]
    cat > "$TEST_LOG.$3" ;;
  d1)
    if [[ "$2" == execute ]]; then
      while [[ "$1" != --file ]]; do shift; done
      [[ -f "$2" ]] && cat "$2" > "$TEST_LOG.restore"
    fi ;;
esac
"""


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        work = Path(self.tmp.name)
        self.upstream = work / "upstream"
        base = self.upstream / "snell-panel"
        for rel in ["scripts/deploy-common.sh", "scripts/deployment-config.cjs",
                    "apps/server/wrangler.jsonc", ".gitignore", "update.sh", "deploy.sh", "restore.sh"]:
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PANEL / rel, base / rel)
        subprocess.run(["git", "init", "-q", "-b", "master"], cwd=self.upstream, check=True)
        self.commit("base")
        self.clone = work / "clone"
        subprocess.run(["git", "clone", "-q", str(self.upstream), str(self.clone)], check=True)
        self.panel = self.clone / "snell-panel"
        self.template = self.panel / "apps/server/wrangler.jsonc"
        self.local = self.panel / "apps/server/wrangler.local.jsonc"
        self.log = work / "wrangler"
        bins = work / "bin"
        bins.mkdir()
        for name, body in [("bunx", MOCK), ("bun", "#!/bin/sh\necho fixture-bun\n")]:
            exe = bins / name
            exe.write_text(body)
            exe.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bins}:{os.environ['PATH']}", "TEST_LOG": str(self.log)}
        self.env.pop("CLOUDFLARE_API_TOKEN", None)

    def commit(self, message):
        subprocess.run(["git", "add", "."], cwd=self.upstream, check=True)
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", message], cwd=self.upstream, check=True)

    def command(self, *args, inputs="", ok=True):
        result = subprocess.run(args, cwd=self.panel, env=self.env, input=inputs,
                                text=True, capture_output=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_deploy_then_update_and_restore(self):
        self.log.with_suffix(".logged-out").touch()
        deploy = self.command("bash", "deploy.sh", inputs=f"y\n{DB}\ny\nn\nmanual-test-token\ny\n")
        self.assertEqual(self.log.with_suffix(".ACCESS_TOKEN").read_bytes(), b"manual-test-token")
        self.assertNotIn("manual-test-token", deploy.stdout + deploy.stderr)
        self.assertRegex(self.log.with_suffix(".API_TOKEN").read_bytes(), rb"^[a-f0-9]{48}\Z")
        self.assertIn("login", self.log.read_text().splitlines())
        self.assertEqual(self.command("git", "status", "--porcelain").stdout, "")
        self.assertNotIn(DB, self.template.read_text())
        repo_template = self.upstream / "snell-panel/apps/server/wrangler.jsonc"
        repo_template.write_text(repo_template.read_text().replace("v6.0.0", "fixture-build"))
        self.commit("update defaults")
        self.command("bash", "update.sh", inputs="n\n")
        self.assertIn("fixture-build", self.local.read_text())
        self.assertIn(DB, self.local.read_text())
        self.assertEqual(self.command("git", "status", "--porcelain").stdout, "")

        backup = self.panel / "backups/a backup.sql"
        backup.parent.mkdir()
        backup.write_text("SELECT 1;\n")
        for path in [str(backup.relative_to(self.panel)), str(backup)]:
            self.command("bash", "restore.sh", path, inputs="y\n")
            self.assertEqual(self.log.with_suffix(".restore").read_text(), backup.read_text())

    def test_legacy_binding_moves_without_reverting_custom_settings(self):
        original = self.template.read_text()
        customized = original.replace("v6.0.0", "custom-build")
        self.template.write_text(customized.replace("replace-with-your-d1-database-id", DB))
        self.command("bash", "-c", "cd scripts && git show HEAD:snell-panel/scripts/deployment-config.cjs "
                     "| node --input-type=commonjs - migrate")
        self.assertEqual(self.template.read_text(), customized)
        self.assertIn(DB, self.local.read_text())
        self.assertIn("custom-build", self.local.read_text())
        blocked = self.command("bash", "update.sh", ok=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("uncommitted", blocked.stderr)
        self.template.write_text(original.replace("replace-with-your-d1-database-id", DB))
        self.command("bash", "update.sh", inputs="n\n")
        self.assertEqual(self.template.read_text(), original)
        self.assertIn(DB, self.local.read_text())

    def test_id_update_only_changes_the_panel_d1_binding(self):
        original = self.template.read_text().replace('"d1_databases": [', f'''// "database_id": "{DB}"
  "d1_databases": [
    {{"binding": "REPORTS", "database_id": "replace-with-your-d1-database-id"}},''')
        self.template.write_text(original)
        self.command("node", "scripts/deployment-config.cjs", "set", DB)
        self.assertEqual(self.local.read_text(), original.replace(
            '"database_name": "snell-panel",\n      "database_id": "replace-with-your-d1-database-id"',
            f'"database_name": "snell-panel",\n      "database_id": "{DB}"'))
        self.assertEqual(self.command("node", "scripts/deployment-config.cjs", "id").stdout.strip(), DB)
        self.assertEqual(self.template.read_text(), original)

    def test_archive_update_preserves_original_on_failure_and_custom_settings_on_success(self):
        folder = Path(self.tmp.name) / "standalone panel"
        shutil.copytree(self.panel, folder)
        self.panel = folder
        file = folder / "apps/server/wrangler.jsonc"
        original = file.read_text().replace("v6.0.0", "custom-archived-build").replace("replace-with-your-d1-database-id", DB)
        file.write_text(original)
        self.env["UPDATE_REPO_URL"] = str(folder / "missing")
        self.assertNotEqual(self.command("bash", "update.sh", ok=False).returncode, 0)
        self.assertEqual(file.read_text(), original)
        self.env["UPDATE_REPO_URL"] = str(self.upstream)
        self.command("bash", "update.sh", inputs="n\n")
        self.assertTrue((folder / "update.sh").is_file())
        self.assertIn("custom-archived-build", file.read_text())
        self.assertNotIn(DB, file.read_text())
        deployed = (folder / "apps/server/wrangler.local.jsonc").read_text()
        self.assertIn("custom-archived-build", deployed)
        self.assertIn(DB, deployed)

    def test_authentication_query_error_does_not_start_login(self):
        self.log.with_suffix(".error").touch()
        failed = self.command("bash", "deploy.sh", ok=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Could not query", failed.stderr)
        self.assertNotIn("login", self.log.read_text().splitlines())
