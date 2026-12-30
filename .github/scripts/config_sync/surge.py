"""Build the public Surge template from the common profile and personal groups."""
import json
import re
from urllib.parse import quote

from _common import write_if_changed
from .clash import _apply_overlay, _overlay_tag
from .common import (
    HOTKIDS_RAW_BASE, REPO_ROOT, SURGE_OUTPUT, _SURGE_BUILTIN_ACTIONS,
    _apply_gist_reverse_proxy, parse_group_line,
)
from .profile_module import _rule_fields, _sections, _settings


OVERLAYS = REPO_ROOT / ".github/scripts/templates/overlays"
SHARED = "my_script.overlay.json"
COLOR = "my_script_color.overlay.json"
NATIVE = "my_surge.overlay.json"


def format_group(group):
    tokens = [group["type"], *group["proxies"]]
    for key, value in group["params"].items():
        if key == "icon-url" and value.strip('"').startswith("https://raw.githubusercontent.com/"):
            value = _apply_gist_reverse_proxy(value, "fastly.jsdelivr.net")
        tokens.append(f"{key}={value}")
    line = group["name"] + " = " + ", ".join(tokens)
    if requirement := group.get("requirement"):
        line += " " + requirement
    return line


def _overlay(filename):
    return json.loads((OVERLAYS / filename).read_text(encoding="utf-8"))


def private_group_layout(kind):
    spec = _overlay(NATIVE)[kind]
    anchor = spec["insert_after"]
    if not isinstance(anchor, str) or not anchor.strip():
        raise ValueError("Expected an anchor for private policy groups")
    return anchor, _overlay_tag(spec.get("tag", ""), NATIVE)


def _groups(lines, actions, rules):
    groups, headers = [], []
    for line in lines:
        if not line.strip() or line.strip().startswith(("//", ";")):
            continue
        if line.strip().startswith("#"):
            headers.append(line)
            continue
        group = parse_group_line(line)
        if not group:
            raise ValueError("Cannot parse Surge policy group")
        group["headers"], headers = headers, []
        groups.append(group)

    # Share Mihomo pools and candidates while preserving Surge routing and LAN settings.
    common = _overlay(SHARED)
    shared = {key: common[key] for key in ("group_overrides", "group_proxies_insert", "extra_pool_groups")}
    filters, structural = {}, set()
    _apply_overlay(groups, filters, [], structural, shared, SHARED)
    native = _overlay(NATIVE)
    if native.get("output") != SURGE_OUTPUT:
        raise ValueError(f"{NATIVE} must target {SURGE_OUTPUT}")
    _apply_overlay(groups, filters, rules, structural, native, NATIVE)
    icons = _overlay(COLOR)["icon_overrides"]
    by_name = {group["name"]: group for group in groups}
    if len(groups) != len(by_name) or actions.keys() & by_name.keys():
        raise ValueError("Duplicate Surge policy")
    policies = actions.keys() | by_name.keys() | {action.upper() for action in _SURGE_BUILTIN_ACTIONS}
    output = []
    for group in groups:
        name = group["name"]
        candidates = group.setdefault("proxies", [])
        if source := group.get("candidates"):
            candidates.extend(by_name[source]["proxies"])
        params = group.setdefault("params", {})
        original_icon = params.pop("icon-url", None)
        icon = icons.get(name, group.get("icon", original_icon))
        if glass := group.get("glass"):
            icon = HOTKIDS_RAW_BASE + "Quantumult/X/Images/Liquid%20Glass/" + quote(glass, safe="+") + ".png"
        if pattern := filters.get(name):
            params["include-other-group"] = "🇺🇳 Server"
            re.compile(pattern)
            params["policy-regex-filter"] = pattern
            params.pop("include-all-proxies", None)
            if group["type"] in ("url-test", "fallback"):
                params.setdefault("interval", "600")
                params["evaluate-before-use"] = "true"
                if group["type"] == "fallback":
                    params["timeout"] = "3"
                if "tolerance" in group:
                    params["tolerance"] = group["tolerance"]
            if group.get("hidden"):
                params["hidden"] = "1"
        if icon:
            params["icon-url"] = icon
        references = set(candidates)
        references.update(value for key, value in params.items()
                          if key in {"include-other-group", "default"} or key.startswith('"TYPE:'))
        if references - policies:
            raise ValueError(f"Unknown Surge policy in {name}")
        if group.get("headers") or group.get("_tag"):
            if output:
                output.append("")
            output.extend(group.get("headers", []))
            if tag := group.get("_tag"):
                output.append(f"# {tag}")
        output.append(format_group(group))
    requirements = {g["name"]: g["requirement"] for g in groups if g.get("requirement")}
    return output, policies, requirements


def _resolve_references(sections, policies, requirements):
    for i, line in enumerate(sections["Rule"]):
        if not line.strip() or line.strip().startswith(("#", "//", ";")):
            continue
        fields = [line[start:end].strip() for start, end in _rule_fields(line)]
        index = 1 if fields[0] == "FINAL" else 2
        target = fields[index].strip('"') if index < len(fields) else None
        if target not in policies:
            raise ValueError("Unknown Surge rule target")
        # A rule must disappear on the same devices as the policy it targets.
        if requirement := requirements.get(target):
            sections["Rule"][i] = f"{line} {requirement}"
    for key, target in _settings(sections.get("Ponte", [])).items():
        if key.endswith("-proxy-name") and target.strip('"') not in policies:
            raise ValueError("Unknown Surge Ponte target")


def _public_general(lines):
    # Keep the source comments attached to their settings, including when
    # an entire controller paragraph is omitted.
    for paragraph in "\n".join(lines).split("\n\n"):
        block = paragraph.splitlines()
        kept = [line for line in block
                if not line.strip().lower().startswith(("external-controller-access", "http-api"))]
        if len(kept) == len(block) or _settings(kept):
            yield from kept
            yield ""


def render(profile):
    sections = _sections(profile)
    actions = _settings(sections["Proxy"])
    entries = [line for line in sections["Proxy"]
               if line.strip() and not line.strip().startswith(("#", "//", ";"))]
    if len(entries) != len(actions) or any(value.lower() not in _SURGE_BUILTIN_ACTIONS for value in actions.values()):
        raise ValueError("Public Surge base must contain only built-in proxies")
    if re.search(r"(?im)^\s*#!include\b", profile):
        raise ValueError("Surge base must be standalone")
    sections["Proxy"].sort(key=lambda line: line.partition("=")[2].strip().lower() != "direct")
    sections["Proxy Group"], policies, requirements = _groups(sections["Proxy Group"], actions, sections["Rule"])
    _resolve_references(sections, policies, requirements)
    # A managed URL, controller credentials or sample CA from Profile.conf
    # would override the user's private copy or trust settings.
    sections["MITM"] = [line for line in sections["MITM"]
                        if line.partition("=")[0].strip().lower() not in {"ca-passphrase", "ca-p12"}]
    sections["General"] = list(_public_general(sections["General"]))
    parts = [f"# Generated from Surge/Profile.conf and .github/scripts/templates/overlays/{NATIVE}."]
    for name, lines in sections.items():
        if name == "Script":
            # Keep executable entries and #! directives out of the module catalog filter.
            lines = [line for line in lines if line.strip() and not line.lstrip().startswith(("# ", "## "))]
            if not lines:
                continue
        parts.append("\n".join([f"[{name}]", *lines]).rstrip())
    return "\n\n".join(parts) + "\n"


def _sync_surge(config):
    source = REPO_ROOT / config["Surge"]["source"]
    changed = write_if_changed(REPO_ROOT / SURGE_OUTPUT, render(source.read_text(encoding="utf-8")))
    print(f"  ✓ {SURGE_OUTPUT} {'updated' if changed else 'unchanged'}")
