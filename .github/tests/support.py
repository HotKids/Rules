"""Shared paths and isolated rule generator instances for unittest discovery."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".github/scripts"
sys.path.insert(0, str(SCRIPTS))


def load_rules():
    """Tests redirect the generator's global paths to per-test temporary trees."""
    spec = importlib.util.spec_from_file_location("sync_rules", SCRIPTS / "sync_rules.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
