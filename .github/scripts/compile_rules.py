#!/usr/bin/env python3
"""Compile SRS and MRS outputs for Sync Rules using the pinned command-line tools."""
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[2]

# Match only repository assets, including commit-pinned jsDelivr links.
_OWN_BINARY = re.compile(
    r"(?i:raw\.githubusercontent\.com/HotKids/Rules/[^/]+|github\.com/HotKids/Rules/raw/[^/]+"
    r"|[\w-]+\.jsdelivr\.net/gh/HotKids/Rules@[^/]+)/"
    r"(sing-box/rule-set/[^/]+\.srs|Clash/RuleSet/[^/]+\.mrs)"
)


def _rule_urls(root):
    config = root / "sing-box/config.json"
    if config.is_file():
        data = json.loads(config.read_text(encoding="utf-8"))
        for item in data.get("route", {}).get("rule_set", []):
            yield item.get("url")

    clash = root / "Clash"
    scripts = clash / "Script"
    for profile in [clash / "Mihomo.yaml", clash / "Sample.yaml", *scripts.glob("*.stoverride")]:
        if profile.is_file():
            data = yaml.safe_load(profile.read_text(encoding="utf-8"))
            for provider in data.get("rule-providers", {}).values():
                yield provider.get("url")

    # Inspect generated object literals without executing any override.
    for script in scripts.glob("*.js"):
        for line in script.read_text(encoding="utf-8").splitlines():
            if not line.lstrip().startswith("//"):
                yield from re.findall(r"""\burl:\s*['"]([^'"]+)['"]""", line)


def _check_references(root, outputs):
    missing = set()
    for url in _rule_urls(root):
        if not url:
            continue
        parts = urlsplit(url)
        match = _OWN_BINARY.fullmatch((parts.hostname or "") + unquote(parts.path))
        if match and root / match[1] not in outputs:
            missing.add(match[1])
    if missing:
        raise ValueError(f"Missing sources for referenced rule sets: {sorted(missing)}")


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
    srs_sources = sorted(source.glob("*.json"))
    mrs_sources = [(path, behavior) for path in sorted([*clash.glob("*.yaml"), *clash.glob("*.txt")])
                   if (behavior := mihomo_behavior(path))]
    if not srs_sources or not mrs_sources:
        raise ValueError("Refusing to prune: no compilable sources for SRS or MRS")
    outputs = {srs / (path.stem + ".srs") for path in srs_sources}
    outputs.update(path.with_suffix(".mrs") for path, _ in mrs_sources)
    _check_references(root, outputs)

    srs.mkdir(parents=True, exist_ok=True)
    for path in srs_sources:
        output = srs / (path.stem + ".srs")
        subprocess.run(["sing-box", "rule-set", "compile", "--output", output, path], check=True)

    for path, behavior in mrs_sources:
        output = path.with_suffix(".mrs")
        subprocess.run(["mihomo", "convert-ruleset", behavior, "yaml", path, output], check=True)

    # Only prune obsolete binaries once both compilers have succeeded.
    for path in [*srs.glob("*.srs"), *clash.glob("*.mrs")]:
        if path not in outputs:
            path.unlink()
            print("Removed obsolete rule set", path.relative_to(root))


if __name__ == "__main__":
    subprocess.run(["sing-box", "version"], check=True)
    subprocess.run(["mihomo", "-v"], check=True)
    compile_rules(ROOT)
