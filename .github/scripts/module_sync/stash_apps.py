"""Bind a merged module's Surge app switches to Stash override arguments."""
import re

import yaml


class OverrideDumper(yaml.SafeDumper):
    """Stash expands arguments in quoted YAML strings."""


def _quoted_args(dumper, value):
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="'" if "${args." in value else None)


OverrideDumper.add_representer(str, _quoted_args)


def app_arguments(defaults, sections):
    """Use display names, not list indices, for stable saved selections."""
    names = {m[1] for lines in sections.values() for line in lines
             if (m := re.search(r"""//!REQUIREMENT "'\{\{\{([\w -]+)\}\}\}' != 'NO'"$""", line))}
    schema, refs = {}, {}
    if names:
        from pypinyin import lazy_pinyin

        for name in defaults:
            if name not in names or defaults[name] == "NO":
                continue
            key = "app_" + re.sub("[^a-z0-9]", "", "".join(lazy_pinyin(name.casefold())))
            if key in schema or key == "app_":
                raise ValueError(f"Invalid or duplicate Stash app key for {name}")
            schema[key] = {
                "type": "select", "title": name, "default": "",
                "options": [{"value": "", "label": "开启"}, {"value": ".invalid", "label": "关闭"}],
            }
            refs[name] = "${args." + key + "}"
    return schema, refs


def gated_pattern(pattern, ref):
    # The disabled suffix cannot match the beginning of an HTTP(S) URL.
    # Preserve leading flags, alternation, capture numbers and unanchored matches.
    flags = re.match(r"^\(\?[imsx]+\)", pattern)
    prefix = flags[0] if flags else ""
    body = pattern[len(prefix):]
    return prefix + "^" + ref + ("" if body.startswith("^") else ".*?") + "(?:" + body + ")"


def _rule_parts(line):
    parts, start, depth, quote = [], 0, 0, None
    for index, char in enumerate(line):
        if char in "\"'" and (index == 0 or line[index - 1] != "\\"):
            quote = None if quote == char else char if quote is None else quote
        if quote:
            continue
        if char == "(": depth += 1
        elif char == ")": depth -= 1
        elif char == "," and depth == 0:
            parts.append(line[start:index].strip()); start = index + 1
    parts.append(line[start:].strip())
    return parts


def _gate_condition(condition, ref):
    """Require a positive host test in every possible matching branch."""
    kind, *values = _rule_parts(condition[1:-1])
    if kind in {"DOMAIN", "DOMAIN-SUFFIX"}:
        return f"({kind},{values[0]}{ref})"
    if kind not in {"AND", "OR"}:
        return None
    children = _rule_parts(values[0][1:-1])
    switched = [_gate_condition(child, ref) for child in children]
    if not any(switched) or (kind == "OR" and not all(switched)):
        return None
    tests = ",".join(new or old for old, new in zip(children, switched))
    return f"({kind},({tests}))"


def gated_rule(rule, ref, rules, providers, payloads, module):
    """Keep each app's rules independent, even when upstreams overlap."""
    kind, value, *actions = _rule_parts(rule)
    gated = _gate_condition(f"({kind},{value})", ref)
    if gated:
        return ",".join([gated[1:-1], *actions])
    # A destination can be an IP literal. Use a classical provider for these
    # contiguous REJECT blocks, not a hostname guard or a DIRECT fallback.
    if kind not in {"IP-CIDR", "IP-CIDR6"} and not (kind == "AND" and "(IP-CIDR" in value and "DOMAIN" not in value):
        raise ValueError(f"Unsupported switched Stash rule: {rule}")
    if actions not in (["REJECT"], ["REJECT", "no-resolve"]) or payloads is None:
        raise ValueError("Switched IP rules require a generated REJECT rule set")
    key = ref.removeprefix("${args.").removesuffix("}")
    name = f"{module}-{key}"
    reference = f"RULE-SET,{name}{ref},REJECT"
    if name in payloads and (not rules or rules[-1] != reference):
        raise ValueError("Cannot merge non-adjacent Stash IP rules")
    payload = payloads.setdefault(name, [])
    value = ",".join([kind, value, *actions[1:]])
    if value not in payload:
        payload.append(value)
    for suffix, path in (("", f"RuleSet/{module}/{name}.yaml"), (".invalid", "RuleSet/Disabled.yaml")):
        providers[name + suffix] = {
            "behavior": "classical", "format": "yaml", "interval": 86400,
            "path": f"./Provider/RuleSet/{name}{suffix}.yaml",
            "url": "https://raw.githubusercontent.com/HotKids/Rules/master/Clash/" + path,
        }
    return reference
