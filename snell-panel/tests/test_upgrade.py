"""Exercise upgrade_node against temporary files and offline substitutes for host operations."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


INSTALLER = Path(__file__).resolve().parents[1] / "scripts" / "panel-install.sh"
CONFIG = """; preserve operator notes
[snell-server]
# listen and PSK are shared with existing clients
listen = [::1]:27481
psk = 0123456789abcdef0123456789abcdef
obfs = tls
obfs-opts = host=example.invalid
ipv6 = false
dns-ip-preference = prefer-ipv6
reuse-port = true

[other]
listen = 127.0.0.1:1234
ipv6 = false
obfs = untouched
"""
MIGRATED = CONFIG.replace("obfs = tls\nobfs-opts = host=example.invalid\nipv6 = false\n", "")
METADATA = "api_url=https://panel.invalid\nnode_id=test-node\nreport_ip=192.0.2.7\n"

# Source the real flag parser in help mode. Run the production upgrade with isolated
# filesystem paths, real config/metadata handling, and mock external effects.
HARNESS = r"""
set -eu
source "$INSTALLER" help "$@" >/dev/null
SNDIR=$TEST_DIR
SNCONF=$SNDIR/snell-server.conf
SNMETA=$SNDIR/.install_meta
SNBIN=$SNDIR/snell-server
SNUNIT=$SNDIR/snell-server.service
event(){ printf '%s\n' "$*" >> "$EVENTS"; }
root(){ :; }
deps(){ event deps; }
dl_snell(){ event "download $SNVER"; printf 'updated\n' > "$SNBIN"; }
write_unit(){ event unit; }
systemctl(){
  event "systemctl $*"
  if [ "$1" = is-active ]; then return "$SERVICE_STATUS"; fi
}
openport(){ event "firewall $*"; }
setup_heartbeat(){ event heartbeat; }
curl(){
  case "$*" in
    *"/api/nodes/test-node/verify-token?"*)
      event verify
      printf '%s\n%s' "$VERIFY_BODY" "$VERIFY_HTTP_CODE"
      return "$VERIFY_STATUS"
      ;;
    *"/api/nodes/test-node/install-failed?"*'"operation":"upgrade"'*) event install-failed; return "$REPORT_STATUS" ;;
    *"/api/nodes/test-node/register?"*)
      event register
      printf '%s\n' '{"heartbeat_token":"fixture","heartbeat_interval":60}'
      ;;
    *) event "unexpected HTTP request"; return 64 ;;
  esac
}
upgrade_node
"""


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "host"
        self.directory.mkdir()
        self.events = Path(temp.name) / "events"
        self.events.touch()
        self.config = self.directory / "snell-server.conf"
        self.config.write_text(CONFIG)
        self.metadata = self.directory / ".install_meta"
        self.metadata.write_text(METADATA)
        (self.directory / "snell-server").write_text("old binary\n")
        (self.directory / "snell-server.service").write_text("old unit\n")

    def upgrade(self, *flags, verify_status=0, verify_code=200, verify_body='{"ok":true}',
                service_status=0, report_status=0):
        env = dict(os.environ, INSTALLER=str(INSTALLER), TEST_DIR=str(self.directory),
                   EVENTS=str(self.events), VERIFY_STATUS=str(verify_status),
                   VERIFY_HTTP_CODE=str(verify_code), VERIFY_BODY=verify_body,
                   SERVICE_STATUS=str(service_status), REPORT_STATUS=str(report_status))
        return subprocess.run(["bash", "-c", HARNESS, "upgrade-test", *flags],
                              env=env, capture_output=True, text=True)

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.directory.iterdir()}

    def test_failed_preflight_leaves_host_untouched(self):
        before = self.snapshot()
        for status, code, body in [(22, 403, ""), (0, 302, '{"ok":true}'), (0, 200, ""),
                                   (0, 200, "<html>Sign in</html>"), (0, 200, '{"ok":false}')]:
            with self.subTest(status=status, code=code, body=body):
                self.events.write_text("")
                result = self.upgrade("--token", "fixture", verify_status=status,
                                      verify_code=code, verify_body=body)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.events.read_text().splitlines(), ["verify"])
                self.assertEqual(self.snapshot(), before)

    def test_panel_upgrade_preserves_config_and_checks_service_before_registration(self):
        result = self.upgrade("--token", "fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.config.read_text(), MIGRATED)
        self.assertIn("port=27481\n", self.metadata.read_text())
        self.assertIn("psk=0123456789abcdef0123456789abcdef\n", self.metadata.read_text())
        events = self.events.read_text().splitlines()
        self.assertEqual(events[0], "verify")
        self.assertIn("download v6.0.0", events)
        self.assertLess(events.index("systemctl is-active --quiet snell-server"), events.index("register"))

    def test_failed_service_check_does_not_report_success(self):
        result = self.upgrade("--token", "fixture", service_status=3, report_status=22)
        self.assertEqual(result.returncode, 3)
        events = self.events.read_text().splitlines()
        self.assertLess(events.index("systemctl is-active --quiet snell-server"), events.index("install-failed"))
        self.assertNotIn("register", events)
        self.assertEqual(self.metadata.read_text(), METADATA)

    def test_invalid_v6_psk_stops_before_download_and_reports_only_to_panel(self):
        for value in ("x" * 11, "x" * 256, "测" * 85 + "a"):
            for panel in (False, True):
                with self.subTest(size=len(value.encode()), panel=panel):
                    self.config.write_text(CONFIG.replace("0123456789abcdef0123456789abcdef", value))
                    before = self.snapshot()
                    self.events.write_text("")
                    flags = ("--token", "fixture") if panel else ()
                    result = self.upgrade(*flags, report_status=22)
                    self.assertEqual(result.returncode, 1)
                    self.assertNotIn(value, result.stderr + result.stdout)
                    self.assertEqual(self.events.read_text().splitlines(),
                                     ["verify", "install-failed"] if panel else [])
                    self.assertEqual(self.snapshot(), before)

    def test_v6_psk_limits_count_utf8_bytes_inclusively(self):
        for value in ("x" * 12, "测" * 4, "x" * 255, "测" * 85):
            with self.subTest(size=len(value.encode()), characters=len(value)):
                self.config.write_text(CONFIG.replace("0123456789abcdef0123456789abcdef", value))
                self.events.write_text("")
                result = self.upgrade("--token", "fixture")
                self.assertEqual(result.returncode, 0)
                events = self.events.read_text().splitlines()
                self.assertIn("register", events)
                self.assertNotIn("install-failed", events)

    def test_local_upgrade_uses_explicit_build_and_adds_dns_to_snell_section(self):
        explicit_dns = "dns-ip-preference = prefer-ipv6\n"
        self.config.write_text(CONFIG.replace(explicit_dns, ""))
        result = self.upgrade("--snell-version", "v6.0.0rc2")
        self.assertEqual(result.returncode, 0, result.stderr)
        snell, other = self.config.read_text().split("[other]\n")
        self.assertIn("dns-ip-preference = default", snell.splitlines())
        self.assertEqual(other, MIGRATED.split("[other]\n")[1])
        self.assertIn("snell_version=v6.0.0rc2\n", self.metadata.read_text())
        events = self.events.read_text().splitlines()
        self.assertIn("download v6.0.0rc2", events)
        self.assertNotIn("verify", events)
        self.assertNotIn("register", events)


if __name__ == "__main__":
    unittest.main()
