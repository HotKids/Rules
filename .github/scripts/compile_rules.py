#!/usr/bin/env python3
"""Compile SRS and MRS outputs for Sync Rules using the pinned command-line tools."""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def mihomo_behavior(source):
    """Only domain and CIDR payloads support MRS. Keep classical lists as YAML."""
    with source.open(encoding="utf-8") as lines:
        for line in lines:
            if line.strip().startswith("- "):
                first = line.strip()[2:].strip()
                if "," in first:
                    return None
                return "ipcidr" if re.fullmatch(r"[0-9a-fA-F:.]+/\d+", first.strip("'\"")) else "domain"
    return None


def compile_rules(root):
    source = root / "sing-box/source"
    srs = root / "sing-box/rule-set"
    clash = root / "Clash/RuleSet"
    if not source.is_dir() or not clash.is_dir():
        raise FileNotFoundError("Missing rule source directory")
    srs.mkdir(parents=True, exist_ok=True)
    compiled = set()

    for path in sorted(source.glob("*.json")):
        output = srs / (path.stem + ".srs")
        subprocess.run(["sing-box", "rule-set", "compile", "--output", output, path], check=True)
        compiled.add(output)

    for path in sorted([*clash.glob("*.yaml"), *clash.glob("*.txt")]):
        behavior = mihomo_behavior(path)
        if behavior:
            output = path.with_suffix(".mrs")
            subprocess.run(["mihomo", "convert-ruleset", behavior, "yaml", path, output], check=True)
            compiled.add(output)

    # Only prune obsolete binaries once both compilers have succeeded.
    for path in [*srs.glob("*.srs"), *clash.glob("*.mrs")]:
        if path not in compiled:
            path.unlink()
            print("Removed obsolete rule set", path.relative_to(root))


if __name__ == "__main__":
    subprocess.run(["sing-box", "version"], check=True)
    subprocess.run(["mihomo", "-v"], check=True)
    compile_rules(ROOT)
