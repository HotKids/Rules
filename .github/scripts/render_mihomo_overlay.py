#!/usr/bin/env python3
"""Render a personal Mihomo YAML without changing the public base configuration."""
import argparse
import json
from pathlib import Path
import re

import yaml

from config_sync.clash import (
    _apply_lan_overlay,
    _apply_overlay,
    _ordered_group,
    _rule_policy_index,
    _scan_sample_item_comments,
    _yaml_flow,
    _yaml_sq,
)
from config_sync.common import _REGION_CODE, strip_emoji
from gist_sync.nodes import load_gist_yaml, validate_mihomo_nodes


def _filter_anchors(prefix: str, groups: list[dict]) -> tuple[str, dict[str, str]]:
    """Keep final region/Relay filters in the base's anchor section."""
    declarations, references = {}, {}
    codes = {**_REGION_CODE, "England": "UK", "Germany": "DE"}
    for group in sorted(groups, key=lambda g: "Relay" in g["name"]):
        if not group.get("filter"):
            continue
        name = strip_emoji(group["name"])
        suffix = codes.get(name, "".join(re.findall(r"[A-Za-z0-9]+", name))) or "Group"
        anchor = "Filter" + suffix
        while anchor in declarations:
            anchor += "Group"
        declarations[anchor] = group["filter"]
        references[group["name"]] = anchor
    lines = prefix.splitlines()
    indices = [i for i, line in enumerate(lines) if re.match(r"^  - &Filter\w+\s", line)]
    if declarations and not indices:
        raise ValueError("Missing Mihomo filter anchor section")
    if indices:
        at = indices[0]
        lines = [line for i, line in enumerate(lines) if i not in indices]
        lines[at:at] = [f"  - &{name} {_yaml_sq(value)}" for name, value in declarations.items()]
    lines = ["  # 地区与 Relay 节点筛选正则（基座叠加 overlay 后的结果）"
             if line.startswith("  # 地区节点筛选正则") else line for line in lines]
    return "\n".join(lines) + "\n", references


def _group_lines(source: str, groups: list[dict], references: dict[str, str],
                 tags: dict[str, str] | None = None) -> list[str]:
    comments = _scan_sample_item_comments(source, "proxy-groups")
    lines = ["# ── 策略组 ──", "proxy-groups:"]
    has_region = bool(re.search(r"(?m)^  - &Region\s", source))
    for group in groups:
        if tags and group["name"] in tags:
            lines.append("  # " + tags[group["name"]])
        lines.extend("  " + line for line in comments.get(group["name"], []))
        parts = []
        for key, value in _ordered_group(group).items():
            if has_region and group.get("include-all-providers") and key == "name":
                parts += [f"name: {_yaml_flow(value)}", "<<: *Region"]
            elif has_region and group.get("include-all-providers") and (
                    key in {"include-all-providers", "empty-fallback"} or key == "type" and value == "select"):
                continue
            elif key == "filter" and group["name"] in references:
                parts.append(f"filter: *{references[group['name']]}")
            else:
                parts.append(f"{key}: {_yaml_flow(value)}")
        lines.append("  - {" + ", ".join(parts) + "}")
    return lines


def render(base: str, overlay: dict, label: str) -> str:
    # This target uses one overlay; never silently ignore chained differences.
    if overlay.get("extends"):
        raise ValueError("Chained overlays are not supported by this YAML target")
    supported = {
        "_comment", "output", "stash_output", "share_lan", "disabled_by_default", "rules_insert",
        "group_overrides", "group_proxies_insert", "extra_pool_groups",
        "rule_policy_redirect", "remove_groups", "rename_map", "icon_overrides", "move_after",
    }
    if set(overlay) - supported:
        raise ValueError("Unsupported overlay directive")
    data = yaml.safe_load(base)
    groups, rules = data["proxy-groups"], data["rules"]
    pools = {g["name"]: g.get("filter") for g in groups
             if g.get("include-all-providers") or g.get("use") == ["Server"]}
    structural = set(pools)
    _apply_overlay(groups, pools, rules, structural, overlay, label)

    # Static YAML has no JavaScript switches: apply their declared default state.
    main_group = next((r.split(",", 1)[1] for r in rules if r.startswith("MATCH,")), None)
    referenced = {p for g in groups for p in g.get("proxies", [])}
    optional = {g["name"] for g in groups if not g.get("hidden") and g["name"] != main_group
                and (g["name"] not in structural or g["name"] not in referenced)}
    disabled = overlay.get("disabled_by_default", [])
    if set(disabled) - optional:
        raise ValueError("disabled_by_default references a missing or required group")
    _apply_overlay(groups, pools, rules, structural, {"remove_groups": disabled}, label)
    tags = {g["name"]: g.pop("_tag") for g in groups if "_tag" in g}
    for group in groups:
        if group["name"] not in pools:
            continue
        # Native provider selection keeps the subscription order and static candidates.
        group["include-all-providers"] = True
        group["empty-fallback"] = "REJECT"
        value = pools[group["name"]]
        if value is None:
            group.pop("filter", None)
        else:
            group["filter"] = value

    used = {m[1] for r in rules for m in re.finditer(r"(?:^|\()RULE-SET,([^,()]+),", r)}
    providers = {name: spec for name, spec in data["rule-providers"].items() if name in used}
    if used - providers.keys():
        raise ValueError("A rule references an undefined provider")
    names = {g["name"] for g in groups}
    if len(names) != len(groups):
        raise ValueError("Duplicate proxy group name")
    known = names | {p["name"] for p in data.get("proxies", [])} | {
        "DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL",
    }
    if any(set(g.get("proxies", [])) - known for g in groups):
        raise ValueError("A group references an undefined proxy")
    if any(r.split(",")[_rule_policy_index(r.split(","))] not in known for r in rules):
        raise ValueError("A rule references an undefined policy")

    # Retain base settings/subscriptions; update filter anchors to their final values.
    prefix, separator, _ = base.partition("# ── 策略组 ──")
    if not separator:
        raise ValueError("Missing Mihomo proxy group section")
    prefix = prefix.replace("# 本地节点（订阅覆盖此处）", "# 本地节点（手动维护，同步保留）", 1)
    prefix = prefix.replace("# 服务器订阅配置（每小时更新，健康检查用 Cloudflare 204）",
                            "# 服务器订阅配置（手动维护，同步保留）", 1)
    if overlay.get("share_lan") is True:
        _apply_lan_overlay(data, overlay)
        prefix = re.sub(r"^(allow-lan|bind-address|dns): .*",
                        lambda m: f"{m[1]}: {_yaml_flow(data[m[1]])}", prefix, flags=re.M)
    prefix, references = _filter_anchors(prefix, groups)
    data["anchors"] = yaml.safe_load(prefix)["anchors"]
    header = f"# Personal Mihomo configuration: Clash/Mihomo.yaml + {label}\n"
    lines = [header + prefix.rstrip(), "", *_group_lines(base, groups, references, tags)]
    lines.extend(["", "# ── 规则集 ──", "rule-providers:"])
    for name, spec in providers.items():
        lines.append("  " + _yaml_flow(name) + ": " + _yaml_flow(spec))
    lines.extend(["", "# ── 规则 ──", "rules:"])
    comments = dict(_scan_sample_item_comments(base, "rules").get("__list__", []))
    for rule in rules:
        lines.extend("  " + line for line in comments.get(rule, []))
        lines.append("  - " + _yaml_sq(rule))
    result = "\n".join(lines) + "\n"
    if yaml.safe_load(result) != {**data, "rule-providers": providers}:
        raise ValueError("Rendered YAML differs from the merged configuration")
    return result


def _editable_block(text: str, key: str, required: bool = False) -> tuple | None:
    """Read one top-level block without parsing unrelated generated sections."""
    escaped = re.escape(key)
    matches = list(re.finditer(rf"(?m)^(?:{escaped}|'{escaped}'|\"{escaped}\")\s*:[^\n]*(?:\n|$)", text))
    if not matches and not required:
        return None
    if len(matches) != 1:
        raise ValueError(f"Expected one editable {key} block")
    start, after_key = matches[0].span()
    following = re.search(r"(?m)^(?:[A-Za-z_][\w-]*|'[^'\n]+'|\"[^\"\n]+\")\s*:", text[after_key:])
    end = after_key + following.start() if following else len(text)
    block = text[start:end]
    # Only a generated, unindented heading introduces the following section.
    # An operator's notes, disabled entries and blank lines belong to this block.
    if following:
        headings = r"── (?:策略组|规则集|规则) ──|(?:服务器订阅配置|本地节点)（[^\n]*）"
        section = re.search(r"(?m)^(?:# (?:" + headings + r")[ \t\r\n]*)+\Z", block)
        if section:
            end = start + section.start()
    block = text[start:end]
    try:
        value = load_gist_yaml(block)[key]
    except (yaml.YAMLError, KeyError, TypeError):
        raise ValueError(f"Cannot parse the editable {key} block; nothing was published") from None
    return start, end, block, value


def _manual_proxies(text: str) -> tuple[int, int, str, list[dict]]:
    """Validate the required user-owned node list, retaining its source text."""
    start, end, block, proxies = _editable_block(text, "proxies", required=True)
    if not isinstance(proxies, list) or any(
            not isinstance(p, dict) or not isinstance(p.get("name"), str) or not p["name"]
            for p in proxies):
        raise ValueError("Editable proxies must be a list of named nodes")
    if len({p["name"] for p in proxies}) != len(proxies):
        raise ValueError("Editable proxies contain duplicate node names")
    return start, end, block, proxies


def _manual_proxy_providers(text: str) -> tuple | None:
    block = _editable_block(text, "proxy-providers")
    if block is not None and block[3] is not None and not isinstance(block[3], dict):
        raise ValueError("Editable proxy-providers must be a mapping or empty")
    if block and block[3]:
        for provider in block[3].values():
            if isinstance(provider, dict) and provider.get("type") == "inline":
                _inline_nodes(provider)
    return block


def _provider_name(providers: dict, name: str | None) -> str:
    if name is not None:
        if not isinstance(name, str) or not name.strip() or re.search(r"[\r\n\x00]", name):
            raise ValueError("Invalid target provider name")
        return name.strip()
    inline = [key for key, value in providers.items()
              if isinstance(value, dict) and value.get("type") == "inline"]
    if len(inline) != 1:
        raise ValueError("Specify a provider name when there is no unique inline provider")
    return inline[0]


def _inline_nodes(provider: dict) -> list[dict]:
    nodes = provider.get("payload")
    if not isinstance(nodes, list) or any(
            not isinstance(node, dict) or not isinstance(node.get("name"), str) or not node["name"]
            for node in nodes):
        raise ValueError("The inline payload must be a list of named nodes")
    if len({node["name"] for node in nodes}) != len(nodes):
        raise ValueError("Duplicate inline node names")
    return nodes


def migrate_inline_provider(existing: str, provider_name: str | None = None) -> str:
    """One-time, explicitly requested move; normal synchronization never calls this."""
    node_start, node_end, _, nodes = _manual_proxies(existing)
    if not nodes:
        return existing
    original = _manual_proxy_providers(existing)
    providers = dict(original[3] or {}) if original is not None else {}
    name = _provider_name(providers, provider_name)
    provider = providers.get(name)
    if provider is not None and (not isinstance(provider, dict) or provider.get("type") != "inline"):
        raise ValueError("The target provider must be inline")
    if provider is None:
        provider = {"type": "inline", "payload": [], "health-check": {
            "enable": True, "url": "https://cp.cloudflare.com/generate_204", "interval": 600}}
    combined = list(_inline_nodes(provider))
    known = {node["name"]: node for node in combined}
    for node in nodes:
        if node["name"] in known:
            if known[node["name"]] != node:
                raise ValueError("Conflicting node names prevent migration")
        else:
            combined.append(node)
            known[node["name"]] = node
    providers[name] = {**provider, "payload": combined}

    class IndentedDumper(yaml.SafeDumper):
        def increase_indent(self, flow=False, indentless=False):
            return super().increase_indent(flow, False)

    block = yaml.dump({"proxy-providers": providers}, Dumper=IndentedDumper,
                      allow_unicode=True, sort_keys=False, width=1000)
    replacements = [(node_start, node_end, "proxies: []\n")]
    if original is not None:
        replacements.append((*original[:2], block))
    result = existing
    for start, end, content in sorted(replacements, reverse=True):
        result = result[:start] + content + result[end:]
    if original is None:
        at = _manual_proxies(result)[1]
        result = result[:at] + "\n" + block + result[at:]
    moved = _manual_proxy_providers(result)[3]
    if _manual_proxies(result)[3] or moved != providers or moved[name]["payload"] != combined:
        raise ValueError("Inline provider migration failed validation")
    return result


def compact_inline_provider(existing: str, provider_name: str | None = None) -> str:
    """Explicit formatting only; discover inline providers without relying on names."""
    original = _manual_proxy_providers(existing)
    providers = original[3] if original is not None else None
    providers = providers if isinstance(providers, dict) else {}
    names = [_provider_name(providers, provider_name)] if provider_name is not None else [
        name for name, value in providers.items()
        if isinstance(value, dict) and value.get("type") == "inline"]
    if not names:
        return existing

    class FlowNode(dict):
        pass

    class CompactDumper(yaml.SafeDumper):
        def increase_indent(self, flow=False, indentless=False):
            return super().increase_indent(flow, False)

    CompactDumper.add_representer(FlowNode, lambda dumper, node:
        dumper.represent_mapping('tag:yaml.org,2002:map', node, flow_style=True))
    CompactDumper.add_representer(str, lambda dumper, value:
        dumper.represent_scalar('tag:yaml.org,2002:str', value,
                               style='"' if value.splitlines() != [value] else None))
    updated = dict(providers)
    for name in names:
        provider = providers.get(name)
        if not isinstance(provider, dict) or provider.get("type") != "inline":
            raise ValueError("The target provider must be inline")
        updated[name] = {**provider, "payload": [FlowNode(node) for node in _inline_nodes(provider)]}
    block = yaml.dump({"proxy-providers": updated}, Dumper=CompactDumper,
                      allow_unicode=True, sort_keys=False, width=10**9)
    if yaml.safe_load(block)["proxy-providers"] != providers:
        raise ValueError("Compact node formatting changed provider data")
    start, end = original[:2]
    return existing[:start] + block + existing[end:]


def apply_manual_proxies(rendered: str, existing: str) -> str:
    """Preserve both user-owned node source blocks and include inline nodes in pools."""
    _, _, manual, proxies = _manual_proxies(existing)
    providers = _manual_proxy_providers(existing)
    # An empty inline pool may be filled by migration, but Mihomo rejects
    # it in the final configuration. Never delete a user-owned provider.
    provider_map = (providers[3] or {}) if providers else {}
    for provider in provider_map.values():
        if not isinstance(provider, dict):
            raise ValueError("Invalid proxy provider")
        if provider.get("type") == "inline" and not provider["payload"]:
            raise ValueError("Mihomo cannot load an empty inline provider")
    start, end, template, _ = _manual_proxies(rendered)
    if not manual.endswith("\n"):
        manual += "\n"
    if template.endswith("\n\n") and manual.splitlines()[-1].strip():
        # A trailing |+ scalar can treat a separator as part of the last node.
        if load_gist_yaml(manual + "\n")["proxies"] == proxies:
            manual += "\n"
    result = rendered[:start] + manual + rendered[end:]
    generated_providers = _editable_block(result, "proxy-providers")
    provider_text = providers[2] if providers is not None else ""
    if provider_text and not provider_text.endswith("\n"):
        provider_text += "\n"
    if generated_providers is not None:
        start, end = generated_providers[:2]
        result = result[:start] + provider_text + result[end:]
    elif provider_text:
        at = result.index("\n# ── 策略组 ──\nproxy-groups:") + 1
        result = result[:at] + provider_text + "\n" + result[at:]
    try:
        data = load_gist_yaml(result)
        groups = data["proxy-groups"]
        node_names = [p["name"] for p in proxies]
        validate_mihomo_nodes(proxies, provider_map, groups)
        for group in groups:
            if not (group.get("include-all-providers") or group.get("use") == ["Server"]):
                continue
            pattern = group.get("filter")
            # Match the existing MyScript.js filters while keeping manual node order.
            matched = [name for name in node_names if not pattern or re.search(pattern, name, re.ASCII)]
            candidates = list(group.get("proxies", []))
            candidates.extend(name for name in matched if name not in candidates)
            if candidates:
                group["proxies"] = candidates
            elif not provider_map:
                # Match MyScript.js when no provider can populate an empty pool.
                group["proxies"] = ["REJECT"]
        references = {}
        for line in rendered.splitlines():
            if not (match := re.search(r"^  - \{name: (.*?), .*\bfilter: \*(Filter\w+)", line)):
                continue
            references[yaml.safe_load(match[1])] = match[2]
        lines = _group_lines(rendered, groups, references)
        start = result.index("\n# ── 策略组 ──\nproxy-groups:") + 1
        end = result.index("\n# ── 规则集 ──\nrule-providers:", start) + 1
        result = result[:start] + "\n".join(lines) + "\n\n" + result[end:]
        if load_gist_yaml(result) != data:
            raise ValueError("Manual node merge failed validation")
    except (yaml.YAMLError, KeyError, TypeError, ValueError, re.error):
        # Never expose node credentials through parser messages or tracebacks.
        raise ValueError("Cannot merge the editable proxies/proxy-providers blocks; nothing was published") from None
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() in {args.base.resolve(), args.overlay.resolve()}:
        parser.error("Output must be separate from the source files")
    result = render(args.base.read_text(encoding="utf-8"),
                    json.loads(args.overlay.read_text(encoding="utf-8")), args.overlay.name)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(result, encoding="utf-8")
    print("Personal Mihomo configuration rendered and validated")


if __name__ == "__main__":
    main()
