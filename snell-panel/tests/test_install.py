"""Exercise the install lifecycle without contacting the panel or modifying a host."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


INSTALLER = Path(__file__).resolve().parents[1] / "scripts" / "panel-install.sh"
HARNESS = r"""
source "$INSTALLER" help --protocol "$PROTOCOL" --node-id test-node --token fixture --ss-version v1 \
  --api-url https://panel.invalid --ip example.invalid --port 12345 >/dev/null
# Keep the real download functions, including their nested commands and explicit exits.
export TMPDIR="$PWD"
SNDIR="$PWD/snell"; SSDIR="$PWD/ss"; SSVER="$SSDIR/version"
SNBIN="$SNDIR/service"; SSBIN="$SSDIR/service"
event(){ printf '%s\n' "$1" >> "$EVENTS"; }
root(){ :; }
deps(){ if [ "$FAIL" = deps ]; then die "missing dependency"; fi; }
genpsk(){ printf 'synthetic-only'; }
backup(){ :; }
sn_arch(){ echo amd64; }
ss_arch(){ echo x86_64-unknown-linux-gnu; }
unzip(){ if [ "$FAIL" = unpack ]; then return 2; fi; }
tar(){ if [ "$FAIL" = unpack ]; then return 2; fi; touch "$tmp/ssserver"; }
install(){ event installed; }
write_conf(){ :; }
tfo(){ :; }
write_unit(){ :; }
systemctl(){ if [ "$FAIL" = service ] && [ "$1" = restart ]; then return 3; fi; }
openport(){ :; }
meta(){ :; }
setup_heartbeat(){ event heartbeat; if [ "$FAIL" = heartbeat ]; then return 4; fi; }
curl(){
  case "$*" in
    *"/verify-token?"*) event verify; if [ "$FAIL" = verify ]; then return 22; fi
      printf '{"ok":true}\n200' ;;
    *--progress-bar*) if [ "$FAIL" = download ]; then return 22; fi; event downloaded ;;
    *"/register?"*) event register; if [ "$FAIL" = register ]; then return 28; fi
      printf '{"heartbeat_token":"fixture","heartbeat_interval":60}' ;;
    *"/install-failed?"*'"operation":"install"'*) event install-failed; return 7 ;;
    *) event unexpected; return 64 ;;
  esac
}
install_node >/dev/null
"""


class InstallTests(unittest.TestCase):
    def test_report_once_only_between_verified_preflight_and_registration(self):
        for failure, code, expected in (
            ("verify", 22, ["verify"]),
            ("deps", 1, ["verify", "install-failed"]),
            ("download", 22, ["verify", "install-failed"]),
            ("unpack", 2, ["verify", "downloaded", "install-failed"]),
            ("service", 3, ["verify", "downloaded", "installed", "install-failed"]),
            ("register", 28, ["verify", "downloaded", "installed", "register", "install-failed"]),
            ("heartbeat", 4, ["verify", "downloaded", "installed", "register", "heartbeat"]),
            ("none", 0, ["verify", "downloaded", "installed", "register", "heartbeat"]),
        ):
            for protocol in ("snell", "ss2022"):
                with self.subTest(protocol=protocol, failure=failure), tempfile.TemporaryDirectory() as tmp:
                    events = Path(tmp) / "events"
                    env = dict(os.environ, INSTALLER=str(INSTALLER), EVENTS=str(events),
                               FAIL=failure, PROTOCOL=protocol)
                    result = subprocess.run(["bash", "-c", HARNESS], cwd=tmp, env=env, capture_output=True)
                    self.assertEqual(result.returncode, code)
                    self.assertEqual(events.read_text().splitlines(), expected)
