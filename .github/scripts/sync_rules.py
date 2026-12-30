#!/usr/bin/env python3
"""
Surge RULE-SET 同步脚本

功能：
1. 统一下载 sync_rules.txt 规则与模块，再生成各自的产物
2. 地区合集 ↔ 独立子项双向同步
3. 按 ### 标签双向同步独立子项和本地合集，保留手写分节
4. Surge → QX / Clash / sing-box 格式转换（# >> Clash 条目已由 Step 1 直接写入，跳过）
5. 按生成归属与内容指纹清理已删除来源的产物
"""

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from graphlib import TopologicalSorter
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

from _common import prefetch_urls, write_if_changed
from module_sync.convert import (
    GENERATED_HEADER, _rule_parts, merge_modules, module_targets,
    render_stash, render_surge, stash_diagnostic_level,
)
from module_sync.loon_convert import prepare_loon_modules
from module_sync.qx_scripts import prepare_qx_modules
from rule_sync.mixed_history import read_mixed_history
from rule_sync.mixed_sections import MixedSections, SHARED_DOMAIN, deduplicate_domains, expand_shared
from rule_sync.singbox_asn import ASNPrefixes

# ─── 目录配置 ─────────────────────────────────────────────────────────
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SURGE_DIR = REPO_ROOT / "Surge" / "RULE-SET"
QX_DIR = REPO_ROOT / "Quantumult" / "X" / "Filter"
CLASH_DIR = REPO_ROOT / "Clash" / "RuleSet"
SINGBOX_DIR = REPO_ROOT / "sing-box" / "source"
SYNC_RULES_TXT = REPO_ROOT / ".github" / "scripts" / "sync_rules.txt"
_UA = "sync-rules/1.0"
RULE_OWNERS_FILE = ".github/scripts/state/rules_owned.json"
LOCAL_RULES_BOUNDARY = "### LOCAL RULES"
_rule_owner_root = None
_rule_owner_files = None


def _valid_rule_output(relative):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or "\\" in relative:
        return False
    formats = {
        "Surge/RULE-SET": {".list"},
        "Quantumult/X/Filter": {".list"},
        "Clash/RuleSet": {".yaml", ".txt"},
        "sing-box/source": {".json"},
    }
    return any(relative.startswith(prefix + "/") and path.suffix in suffixes
               for prefix, suffixes in formats.items())


def _rule_owners():
    global _rule_owner_root, _rule_owner_files
    root = REPO_ROOT.resolve()
    if _rule_owner_root != root or _rule_owner_files is None:
        path = root / RULE_OWNERS_FILE
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"version": 1, "files": {}}
        if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("files"), dict):
            raise ValueError("Invalid sync-rules ownership record; refusing to guess which files may be removed")
        files = state["files"]
        if any(not isinstance(name, str) or not _valid_rule_output(name) or
               not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
               for name, digest in files.items()):
            raise ValueError("Invalid path or fingerprint in sync-rules ownership record")
        _rule_owner_root, _rule_owner_files = root, dict(files)
    return _rule_owner_files


def _write_rule_output(path, content):
    relative = path.relative_to(REPO_ROOT).as_posix()
    if not _valid_rule_output(relative) or path.is_symlink() or not path.resolve().is_relative_to(REPO_ROOT.resolve()):
        raise ValueError(f"Invalid generated rule path: {relative}")
    owners = _rule_owners()
    changed = write_if_changed(path, content)
    # Register unchanged legacy files only after this run has actually generated
    # and checked their contents; an arbitrary 'fork from' comment proves nothing.
    owners[relative] = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return changed


def _remove_owned_rule(relative):
    owners = _rule_owners()
    path = REPO_ROOT / relative
    if not path.exists():
        owners.pop(relative, None)
        return False
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(REPO_ROOT.resolve()):
        raise ValueError(f"Refusing to remove an unsafe generated path: {relative}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != owners[relative]:
        print(f"  [WARN] {relative} 已被手动修改，保留文件并解除自动清理归属")
        owners.pop(relative, None)
        return False
    path.unlink()
    owners.pop(relative, None)
    print(f"  ✗ 删除 {relative}（本轮不再生成）")
    return True


def _recently_changed_files() -> set[str]:
    """Use the push base through the checked-out HEAD, including queued edits.

    Scheduled/manual CI runs do not replay the last commit. Local runs can set
    SYNC_BASE_SHA explicitly; otherwise HEAD's changes and working edits apply.
    Missing/rewritten push history is an error, never an empty change set.
    """
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=REPO_ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()

    event = os.environ.get("SYNC_EVENT_NAME", "")
    base = os.environ.get("SYNC_BASE_SHA", "")
    event_sha = os.environ.get("SYNC_EVENT_SHA", "")
    changed: set[str] = set()
    if event == "push" or base:
        if not base:
            raise ValueError("push 同步缺少 SYNC_BASE_SHA，拒绝猜测同步方向")
        if event_sha:
            git("merge-base", "--is-ancestor", event_sha, "HEAD")
        if set(base) == {"0"}:
            changed.update(git("ls-files").splitlines())
        else:
            git("merge-base", "--is-ancestor", base, "HEAD")
            changed.update(git("diff", "--no-renames", "--name-only", base, "HEAD").splitlines())
    elif not event:
        changed.update(git("diff-tree", "--root", "--no-commit-id", "-r",
                           "--name-only", "HEAD").splitlines())
    changed.update(git("diff", "--no-renames", "--name-only", "HEAD").splitlines())
    return changed

# ─── QX 不支持的规则类型 ──────────────────────────────────────────────
QX_SKIP = {"URL-REGEX", "AND", "OR", "NOT", "PROCESS-NAME", "PROCESS-NAME-REGEX"}

# ─── Clash 不支持的规则类型 ──────────────────────────────────────────
CLASH_SKIP = {"USER-AGENT", "URL-REGEX"}

# ─── sing-box 字段映射 ───────────────────────────────────────────────
SINGBOX_MAP = {
    "DOMAIN":              "domain",
    "DOMAIN-SUFFIX":       "domain_suffix",
    "DOMAIN-KEYWORD":      "domain_keyword",
    "DOMAIN-REGEX":        "domain_regex",
    "IP-CIDR":             "ip_cidr",
    "IP-CIDR6":            "ip_cidr",
    "PROCESS-NAME":        "process_name",
}

# ─── Clash 专属规则类型（Surge 不支持，手动维护后同步到 sing-box）────────
CLASH_PROCESS_TYPES = {"PROCESS-NAME", "PROCESS-NAME-REGEX"}

# ─── Clash CIDR 伴生文件：stem → 伴生文件名 ──────────────────────────
# 生成与 Loyalsoldier lancidr.txt 同格式的纯 CIDR ipcidr payload（扩展名为 .txt）
CLASH_CIDR_COMPANION = {"LAN": "lancidr.txt"}

# ─── Streaming 配置 ──────────────────────────────────────────────────


# 地区合集与 Streaming.list 成员由独立文件内的占位符动态扫描得出（见 scan_streaming_placeholders）
# 占位符格式：### Streaming [REGION]
#   ### Streaming TW  → 拼入 Streaming_TW.list 及 Streaming.list
#   ### Streaming US  → 拼入 Streaming_US.list 及 Streaming.list
#   ### Streaming JP  → 拼入 Streaming_JP.list 及 Streaming.list
#   ### Streaming     → 仅拼入 Streaming.list
STREAMING_PLACEHOLDER_RE = re.compile(r"^###\s+Streaming(?:\s+([A-Z]+))?\s*$")


# ═══════════════════════════════════════════════════════════════════════
#  通用工具
# ═══════════════════════════════════════════════════════════════════════

def is_blank(line: str) -> bool:
    return not line.strip()


def strip_streaming_placeholders(text: str) -> str:
    """从文件内容中去除 ### Streaming * 占位符行。"""
    lines = [l for l in text.splitlines()
             if not STREAMING_PLACEHOLDER_RE.match(l.strip()) and not is_local_aggregate_tag(l)]
    return "\n".join(lines)


def scan_streaming_placeholders() -> dict[str, list[str]]:
    """扫描各独立 .list 文件，收集 ### Streaming [REGION] 占位符。

    返回 {"": [仅总表 stems], "JP": [...], "TW": [...], "US": [...]}。
    聚合文件（Streaming*.list）跳过。
    """
    result: dict[str, list[str]] = {}
    for p in sorted(SURGE_DIR.glob("*.list")):
        if p.stem.startswith("Streaming"):
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            m = STREAMING_PLACEHOLDER_RE.match(line.strip())
            if m:
                region = m.group(1) or ""
                result.setdefault(region, []).append(p.stem)
                break
    return result


# ═══════════════════════════════════════════════════════════════════════
#  Step 1 & 2: Streaming 双向同步
# ═══════════════════════════════════════════════════════════════════════

STREAMING_SECTION_RE = re.compile(r"^[ \t]*#[ \t]*>(?!>)[ \t]*([^\s>][^\r\n]*)", re.M)


def _streaming_blocks(text: str):
    """Yield the preamble and named blocks, including their original separators."""
    start, name = 0, None
    for match in STREAMING_SECTION_RE.finditer(text):
        if match.start() > start:
            yield name, text[start:match.start()]
        start, name = match.start(), match[1].strip()
    if start < len(text):
        yield name, text[start:]


def parse_sections(text: str) -> dict[str, list[str]]:
    return {name: body.rstrip().splitlines() for name, body in _streaming_blocks(expand_shared(text)) if name}


def read_standalone(stem: str) -> str | None:
    """读取独立 .list 文件内容，不存在返回 None。"""
    p = SURGE_DIR / f"{stem}.list"
    if p.exists():
        return p.read_text(encoding="utf-8")
    return None


def _member_sections(stems):
    """Map headings to the tagged source that owns them (including grouped services)."""
    owners = {}
    for stem in stems:
        for heading in parse_sections(read_standalone(stem) or ""):
            if heading in owners:
                raise ValueError(f"Streaming 标题 {heading} 同时属于 {owners[heading]} 和 {stem}")
            owners[heading] = stem
    return owners


def _extract_members(path, regions, *, remove_missing=False, staged=None):
    """Stage member updates in memory when requested. A None value means deletion."""
    def update(member, content):
        if staged is not None:
            if content is None or member.read_bytes() != content.encode("utf-8"):
                staged[member] = content
                return True
            return False
        if content is None:
            member.unlink()
            return True
        return write_if_changed(member, content)

    owners = _member_sections(regions)
    contents: dict[str, list[str]] = {}
    for heading, lines in parse_sections(path.read_text(encoding="utf-8")).items():
        stem = owners.get(heading)
        if stem is None:
            continue  # aggregate-only section
        if stem in contents:
            contents[stem].append("")
        contents.setdefault(stem, []).extend(line for line in lines
                                             if not is_local_aggregate_tag(line)
                                             and not STREAMING_PLACEHOLDER_RE.fullmatch(line.strip()))
    for stem, lines in contents.items():
        out_lines = _inject_placeholder(lines, regions[stem])
        other_tags = [line for line in (read_standalone(stem) or "").splitlines()
                      if is_local_aggregate_tag(line)]
        if other_tags:
            index = next(i for i, line in enumerate(out_lines) if STREAMING_PLACEHOLDER_RE.match(line.strip()))
            out_lines[index + 1:index + 1] = other_tags
        if update(SURGE_DIR / f"{stem}.list", "\n".join(out_lines) + "\n"):
            print(f"  ✓ {path.name} → {stem}.list")
    missing = regions.keys() - contents.keys() if remove_missing else set()
    if missing:
        # A shared file can be a member *or* a target of another local aggregate.
        files = set(SURGE_DIR.rglob("*.list"))
        shared = set()
        for source in files:
            if source.is_symlink() or not source.resolve().is_relative_to(SURGE_DIR.resolve()):
                raise ValueError(f"Unsafe aggregate source: {source}")
            for line in source.read_text(encoding="utf-8").splitlines():
                target = local_aggregate_target(line, files)
                if target is not None:
                    shared.update((source, target))
        for stem in missing:
            member = SURGE_DIR / f"{stem}.list"
            if member in shared:
                lines = member.read_bytes().decode("utf-8").splitlines(keepends=True)
                update(member, "".join(line for line in lines
                                       if not STREAMING_PLACEHOLDER_RE.fullmatch(line.strip())))
            else:
                update(member, None)
            print(f"  ✓ {path.name} 移除成员 {stem}")
    return missing


def _streaming_sections(text: str) -> dict[str, list[str]]:
    return {name: [line.strip() for line in lines
                   if line.strip() and not STREAMING_PLACEHOLDER_RE.match(line.strip()) and not is_local_aggregate_tag(line)]
            for name, lines in parse_sections(text).items()}


def _managed_agrees(text, expected):
    members = _streaming_sections(expected)
    actual = _streaming_sections(text)
    return all(actual.get(name) == lines for name, lines in members.items())


def _assert_consistent_aggregate(path: Path, stems: list[str]) -> None:
    expected = "\n".join(read_standalone(stem) or "" for stem in stems)
    if not _managed_agrees(path.read_text(encoding="utf-8"), expected):
        raise ValueError(f"{path.name} 与成员/其他合集同时修改且内容不一致；"
                         "请保留一处编辑或先将两侧内容对齐，未执行双向覆盖")


def _check_idle_streaming() -> None:
    """Reject unprocessed edits before downloading or replacing any upstreams.

    A job may acquire the shared queue after a user push but before its matching
    sync run. Check the committed inputs before fetching/writing any upstreams.
    """
    placeholders = scan_streaming_placeholders()
    stems = sorted({stem for members in placeholders.values() for stem in members})
    total = SURGE_DIR / "Streaming.list"
    aggregates = [(total, stems)] if stems and total.exists() else []
    for region, members in placeholders.items():
        path = SURGE_DIR / f"Streaming_{region}.list"
        if region and path.exists():
            aggregates.append((path, members))
    event, base = os.environ.get("SYNC_EVENT_NAME", ""), os.environ.get("SYNC_BASE_SHA", "")
    if event in {"schedule", "workflow_dispatch"} and not base:
        for path, members in aggregates:
            _assert_consistent_aggregate(path, members)
    elif event == "push" or base:
        changed = _recently_changed_files()  # also verifies reachable push history
        if base and set(base) != {"0"}:
            _assert_no_prior_streaming_edits(base, changed, aggregates, placeholders)


def _assert_no_prior_streaming_edits(base, changed, aggregates, placeholders):
    """Do not discard an inconsistent aggregate already present at event.before.

    A later push may change a member, not just an unrelated file. Its changed-file
    set cannot establish the direction of an older failed edit. A now-consistent
    aggregate (for example one processed by an earlier queued bot run) is safe.
    """
    inconsistent = []
    for path, members in aggregates:
        expected = "\n".join(read_standalone(stem) or "" for stem in members)
        if not _managed_agrees(path.read_text(encoding="utf-8"), expected):
            inconsistent.append(path)
    if not inconsistent:
        return

    def git(*args):
        return subprocess.run(["git", *args], cwd=REPO_ROOT, check=True,
                              capture_output=True, text=True).stdout

    source_dir = SURGE_DIR.relative_to(REPO_ROOT)
    tracked = set(git("ls-tree", "-r", "--name-only", base, "--", source_dir.as_posix()).splitlines())
    # Include removed/renamed members and changed region markers from the push,
    # so a normal deletion or a region change is compared with the old membership.
    candidates = {source_dir / f"{stem}.list" for members in placeholders.values() for stem in members}
    candidates.update(Path(path) for path in changed
                      if Path(path).parent == source_dir and Path(path).suffix == ".list"
                      and not Path(path).stem.startswith("Streaming"))
    prior_members = {}
    prior_texts = {}
    for path in sorted(candidates):
        if path.as_posix() not in tracked:
            continue
        text = git("show", f"{base}:{path.as_posix()}")
        marker = next((match for line in text.splitlines()
                       if (match := STREAMING_PLACEHOLDER_RE.match(line.strip()))), None)
        if marker:
            prior_members.setdefault(marker[1] or "", []).append(path.stem)
            prior_texts[path.stem] = text
    for path in inconsistent:
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel not in tracked:
            continue  # a newly introduced aggregate has no earlier edit to lose
        region = path.stem[len("Streaming_"):] if path.stem.startswith("Streaming_") else None
        members = (sorted(prior_texts) if region is None else sorted(prior_members.get(region, [])))
        old_expected = "\n".join(prior_texts[stem] for stem in members)
        if not _managed_agrees(git("show", f"{base}:{rel}"), old_expected):
            raise ValueError(f"{path.name} 在本次 push 基准中已有未完成的 Streaming 编辑；"
                             "请重跑原失败任务，或先对齐合集与成员，未执行覆盖")


def _extract_streaming_edits(*, prechecked: bool = False, staged=None) -> list[tuple[Path, list[str], set[str]]]:
    """Streaming 三层双向同步：总合集 ↔ 地区合集 ↔ 独立子项，以独立子项为枢纽。

    同步方向由 push 完整范围与工作区改动决定（本地可用 SYNC_BASE_SHA）：
    - 仅总合集有改动       → 提取到独立子项，再重建各地区合集和总合集
    - 仅某地区合集有改动   → 提取到对应独立子项，再重建所有合集
    - 独立子项有改动       → 直接重建各地区合集和总合集
    - 无改动（cron/首次）  → 从独立子项重建各合集的受管分节，保留手写内容
    """
    print("\n── Step 2/3: Streaming 三层同步 ──")

    if not prechecked:
        _check_idle_streaming()

    changed = _recently_changed_files()
    placeholders = scan_streaming_placeholders()
    streaming_path = SURGE_DIR / "Streaming.list"

    def rel(p: Path) -> str:
        return p.relative_to(REPO_ROOT).as_posix()

    all_regions = {stem: region for region, members in placeholders.items() for stem in members}
    all_stems = sorted(all_regions)
    # Previous headings distinguish a deleted/moved member from a handwritten block.
    previous = _previous_streaming_inputs(changed)
    owned_before: dict[str, set[str]] = defaultdict(set)
    for path, text in previous.items():
        if Path(path).stem.startswith("Streaming"):
            continue
        for line in text.splitlines():
            marker = STREAMING_PLACEHOLDER_RE.fullmatch(line.strip())
            if marker:
                owned_before[marker[1] or ""].update(parse_sections(text))
                break
    for region, members in placeholders.items():
        owned_before[region].update(_member_sections(members))
    total_owned = set().union(*owned_before.values())
    regionals = {}
    for region in sorted(set(placeholders) | set(owned_before)):
        if region:
            name = f"Streaming_{region}"
            path = SURGE_DIR / f"{name}.list"
            if path.exists():
                regionals[name] = (path, placeholders.get(region, []), region)

    def managed_changed(path, names, current_stems):
        if rel(path) not in changed:
            return False
        before = previous.get(rel(path))
        if before is None:
            return True
        old = _streaming_sections(before)
        now = _streaming_sections(path.read_text(encoding="utf-8"))
        retired = names - _member_sections(current_stems).keys()
        if any(name in now and old.get(name) != now[name] for name in retired):
            raise ValueError(f"{path.name} 与已移除的成员同时修改，未执行覆盖")
        return any(now.get(name) != old.get(name) for name in names)

    member_changed = any(rel(SURGE_DIR / f"{s}.list") in changed for s in all_stems)
    streaming_changed = managed_changed(streaming_path, total_owned, all_stems)
    changed_regions = {region for path, members, region in regionals.values()
                       if managed_changed(path, owned_before[region], members)}
    any_reg_changed = bool(changed_regions)

    # Conflicting edits are rejected before either side can overwrite the other.
    # Already-synchronized bot commits compare equal and remain idempotent.
    if streaming_changed and (member_changed or any_reg_changed):
        _assert_consistent_aggregate(streaming_path, all_stems)
    for path, stems, _region in regionals.values():
        if _region in changed_regions and (streaming_changed or any(
                rel(SURGE_DIR / f"{stem}.list") in changed for stem in stems)):
            _assert_consistent_aggregate(path, stems)

    # ── 阶段一：将"被直接编辑的上层合集"落实到独立子项 ──────────────────
    removed = set()
    if streaming_changed and not member_changed and not any_reg_changed:
        print("  [方向] 总合集 → 独立子项")
        _extract_members(streaming_path, all_regions, staged=staged)
    else:
        for name, (path, stems, region) in regionals.items():
            existing = [s for s in stems if (SURGE_DIR / f"{s}.list").exists()]
            if region in changed_regions and existing and not any(
                    rel(SURGE_DIR / f"{s}.list") in changed for s in existing):
                print(f"  [方向] {name} → 独立子项")
                removed.update(_extract_members(path, dict.fromkeys(existing, region),
                                                remove_missing=True, staged=staged))

    # Keep the old ownership while the member files may still be regenerated.
    active = {region: [stem for stem in members if stem not in removed]
              for region, members in placeholders.items()}
    rebuilds = [(path, active.get(region, []), owned_before[region])
                for path, _, region in regionals.values()]
    active_stems = sorted({stem for members in active.values() for stem in members})
    rebuilds.append((streaming_path, active_stems, total_owned))
    return rebuilds


def _finish_streaming(rebuilds) -> None:
    for path, stems, old_headings in rebuilds:
        _rebuild_streaming(path, stems, old_headings)


def sync_streaming(*, prechecked: bool = False) -> None:
    """Synchronize Streaming only when no intermediate member generation is needed."""
    _finish_streaming(_extract_streaming_edits(prechecked=prechecked))


def _previous_streaming_inputs(changed):
    """Read changed rule files from before the push to track former ownership."""
    base = os.environ.get("SYNC_BASE_SHA")
    if not base and not os.environ.get("SYNC_EVENT_NAME"):
        # Local sync considers HEAD's commit and working edits as well.
        for ref in ("HEAD^", "HEAD"):
            check = subprocess.run(["git", "rev-parse", "--verify", ref], cwd=REPO_ROOT,
                                   capture_output=True, text=True)
            if check.returncode == 0:
                base = check.stdout.strip()
                break
    if not base or set(base) == {"0"}:
        return {}
    directory = SURGE_DIR.relative_to(REPO_ROOT)
    paths = sorted(path for path in changed if Path(path).parent == directory and path.endswith(".list"))
    if not paths:
        return {}
    def git(*args):
        return subprocess.run(["git", *args], cwd=REPO_ROOT, check=True,
                              capture_output=True, text=True).stdout
    tracked = git("ls-tree", "-r", "--name-only", base, "--", *paths).splitlines()
    return {path: git("show", f"{base}:{path}") for path in tracked}


def _rebuild_streaming(path, stems, previous_headings):
    """Update managed blocks in place and retain each aggregate's own rules."""
    sections = {}
    for stem in stems:
        text = strip_streaming_placeholders(read_standalone(stem) or "")
        for name, body in _streaming_blocks(text):
            if name:
                sections[name] = body.rstrip("\n")
    if not path.exists() and not sections:
        return
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    blocks = list(_streaming_blocks(original))
    if all(name in previous_headings or name in sections for name, _ in blocks):
        # Keep the usual sorted rebuild for aggregates that contain only members.
        blocks = []
    seen = set()
    parts = []
    for name, block in blocks:
        if name in sections:
            trailing_lfs = len(block) - len(block.rstrip("\n"))
            parts.append(deduplicate_domains(sections.pop(name), seen) + "\n" * trailing_lfs)
        elif name not in previous_headings:
            parts.append(block)
    result = "".join(parts)
    if sections:
        if result:
            result += "\n" * max(0, 2 - (len(result) - len(result.rstrip("\n"))))
        result += "\n\n".join(deduplicate_domains(body, seen) for body in sections.values()) + "\n"
    if write_if_changed(path, result):
        print(f"  ✓ 独立子项 → {path.name}")


def _inject_placeholder(lines: list[str], region: str) -> list[str]:
    """在 lines 的第一个 '# > Name' 行之后插入 '### Streaming REGION'（若尚不存在）。"""
    placeholder = f"### Streaming {region}".rstrip()
    if any(STREAMING_PLACEHOLDER_RE.match(l.strip()) for l in lines):
        return lines
    result = []
    inserted = False
    for line in lines:
        result.append(line)
        if not inserted and re.match(r"^#\s*>\s*(.+)$", line.strip()):
            result.append(placeholder)
            inserted = True
    return result


# Recognize a tag only if it names a local .list. Other triple-hash comments are ordinary metadata.
def local_aggregate_target(line: str, known_targets=None) -> Path | None:
    tag = line.strip()
    if not tag.startswith("### ") or tag == LOCAL_RULES_BOUNDARY or tag.startswith("### fork from "):
        return None
    if STREAMING_PLACEHOLDER_RE.fullmatch(tag):
        return None
    name = tag[4:]
    relative = Path(name + ".list")
    if relative.is_absolute() or ".." in relative.parts or "\\" in name:
        return None
    path = SURGE_DIR / relative
    if path.parent == SURGE_DIR and re.fullmatch(r"Streaming(?:_[A-Z]+)?", path.stem):
        return None
    if known_targets is not None:
        return path if path in known_targets else None
    return path if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(SURGE_DIR.resolve()) else None


def is_local_aggregate_tag(line: str) -> bool:
    return local_aggregate_target(line) is not None


def _mixed_texts():
    texts = {}
    for path in sorted(SURGE_DIR.rglob("*.list")):
        if path.is_symlink() or not path.resolve().is_relative_to(SURGE_DIR.resolve()):
            raise ValueError(f"Unsafe aggregate source: {path}")
        texts[path] = path.read_bytes().decode("utf-8")
    return texts


def _mixed_graph(texts, rules):
    graph = defaultdict(list)
    domainsets = {SURGE_DIR / (e["name"] + ".list") for e in (rules or {}).get("surge_domainset", [])}
    for path, text in texts.items():
        if path.parent == SURGE_DIR and re.fullmatch(r"Streaming(?:_[A-Z]+)?", path.stem):
            continue
        targets = set()
        for line in text.splitlines():
            target = local_aggregate_target(line, texts)
            if target is None:
                continue
            if target in targets:
                raise ValueError(f"Repeated aggregate tag {target.name} in {path}")
            if (path in domainsets) != (target in domainsets):
                raise ValueError(f"Cannot mix DOMAIN-SET and RULE-SET: {path.name} → {target.name}")
            targets.add(target)
            graph[target].append(path)
    return graph


def _mixed_layout(target, texts, sources):
    def is_tag(line):
        return STREAMING_PLACEHOLDER_RE.fullmatch(line.strip()) or local_aggregate_target(line, texts) is not None
    return MixedSections(target, texts[target], {p: texts[p] for p in sources}, is_tag, LOCAL_RULES_BOUNDARY)


def _merge_upstream_tail(layout, member, section, before, current):
    """Apply a local edit without rolling back a concurrently refreshed upstream prefix."""
    delimiter = re.compile(r"^" + re.escape(LOCAL_RULES_BOUNDARY) + r"(?:\r?\n|$)", re.M)
    old_boundary = delimiter.search(before)
    new_boundary = delimiter.search(current)
    if not old_boundary or not new_boundary:
        raise ValueError(f"{member.name}: 上游镜像不接受从合集回写")
    desired = layout.restore(member, section, before)
    local = desired[old_boundary.end():]
    if current[new_boundary.end():] not in (before[old_boundary.end():], local):
        raise ValueError(f"{member.name}: 本地分节有不同修改，未执行覆盖")
    return current[:new_boundary.end()] + local


def _project_parent_edits(current, baseline, graph, order, rules):
    """Propagate edited sections down the graph in memory before rebuilding any output."""
    if baseline is None:
        return
    previous = _mixed_graph(baseline, None)
    upstream = {SURGE_DIR / (entry["name"] + ".list")
                for kind in ("surge", "surge_domainset") for entry in (rules or {}).get(kind, [])}
    for target in reversed(order):
        if target not in graph:
            continue
        new_members = set(graph[target]).difference(previous.get(target, ()))
        old_target = baseline.get(target, "")
        initial_target = baseline.get(target, current[target])
        if new_members and old_target != current[target] and (
                not initial_target.startswith("### fork from ") or LOCAL_RULES_BOUNDARY in initial_target.splitlines()):
            # Adding a tag adopts a matching handwritten section. Never discard a
            # concurrent edit to that section when the new member supplies different rules.
            layout = _mixed_layout(target, current, graph[target])
            old_bodies, new_bodies = layout.sections(old_target), layout.sections()
            for member in sorted(new_members):
                if target not in baseline and not new_bodies[member]:
                    continue  # A new empty section is a placeholder for its first projection.
                if old_bodies[member] != new_bodies[member] and new_bodies[member] != layout.member_body(member):
                    raise ValueError(f"{target.name} / {member.name}: 新增标签与分节修改冲突")
        if target not in previous:
            continue
        layout = _mixed_layout(target, baseline, previous[target])
        old = layout.sections()
        edited = layout.sections(current[target])
        for member in graph[target]:
            if member not in old:
                continue
            old_section = old[member]
            section = edited[member]
            if old_section is None and section is None and not os.environ.get("SYNC_EVENT_NAME"):
                continue  # Initialize locally authored, unbuilt targets.
            was = layout.member_body(member)
            now = layout.member_body(member, current[member])
            if section == now:
                continue  # Both edits agree, or a pending edit was already reconciled.
            if old_section != was:
                raise ValueError(f"{target.name} / {member.name}: 先前的分节修改尚未同步，"
                                 "请重跑原 push 或对齐两侧内容")
            if section == old_section:
                continue  # Only the source changed; the forward pass will rebuild this section.
            if section is None:
                raise ValueError(f"{target.name}: 删除或改名 {member.name} 分节前，请移除成员标签")
            if member in upstream:
                current[member] = _merge_upstream_tail(layout, member, section, baseline[member], current[member])
            elif now == was:
                current[member] = layout.restore(member, section, current[member])
            else:
                raise ValueError(f"{target.name} / {member.name}: 同一分节有不同修改，未执行覆盖")


def _mixed_plan(texts, baseline, rules, *, forward=True):
    graph = _mixed_graph(texts, rules)
    order = tuple(TopologicalSorter(graph).static_order())
    planned = dict(texts)
    _project_parent_edits(planned, baseline, graph, order, rules)
    if forward:
        for target in order:
            if target in graph:
                planned[target] = _mixed_layout(target, planned, graph[target]).render()
    return {path: text for path, text in planned.items() if text != texts[path]}


def sync_mixed_rules(rules=None, *, baseline=None, staged=None):
    texts = _mixed_texts()
    if baseline is None:
        baseline = read_mixed_history(REPO_ROOT, SURGE_DIR, texts)
    combined = dict(staged or {})
    for path, content in combined.items():
        if content is None:
            texts.pop(path, None)
        else:
            texts[path] = content
    combined.update(_mixed_plan(texts, baseline, rules))
    for path, content in combined.items():
        if content is None:
            path.unlink()
        elif write_if_changed(path, content):
            print(f"  ✓ 标签分节同步 → {path.name}")


# ═══════════════════════════════════════════════════════════════════════
#  解析辅助
# ═══════════════════════════════════════════════════════════════════════

_LOGICAL = {"AND", "OR", "NOT"}


def _condition_fields(text):
    """Split only at unquoted top-level commas, including regex quantifiers."""
    parts, stack, quote, escaped, start = [], [], None, False, 0
    pairs = {"(": ")", "[": "]", "{": "}"}
    for i, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in pairs and (not stack or stack[-1] != "]"):
            stack.append(pairs[char])
        elif char in ")]}" and (not stack or stack[-1] != "]" or char == "]"):
            if not stack or stack.pop() != char:
                raise ValueError("Unbalanced condition")
        elif char == "," and not stack:
            parts.append(text[start:i].strip())
            start = i + 1
    if stack or quote or escaped:
        raise ValueError("Unterminated condition")
    parts.append(text[start:].strip())
    return parts


def _unwrap_condition(value):
    if not value.startswith("(") or not value.endswith(")"):
        raise ValueError("Missing condition parentheses")
    return value[1:-1].strip()


def _condition(text, depth=0):
    if depth > 32:
        raise ValueError("Logical rule nesting too deep")
    fields = _condition_fields(text)
    if len(fields) < 2 or not fields[0] or not fields[1]:
        raise ValueError("Missing condition type or value")
    kind, value, *flags = fields
    if any(flag.lower() not in {"no-resolve", "extended-matching", "pre-matching"} for flag in flags):
        raise ValueError("Unknown condition option")
    if kind not in _LOGICAL:
        if value[0] in "\"'" and value[-1] == value[0]:
            value = value[1:-1]
        if not value:
            raise ValueError("Empty condition")
        return kind, value
    children = _condition_fields(_unwrap_condition(value))
    if (kind == "NOT" and len(children) != 1) or (kind != "NOT" and len(children) < 2):
        raise ValueError("Invalid logical rule arity")
    return kind, [_condition(_unwrap_condition(child), depth + 1) for child in children]


def _clash_supported(condition):
    kind, value = condition
    return (all(_clash_supported(child) for child in value) if kind in _LOGICAL
            else kind not in CLASH_SKIP)


# ═══════════════════════════════════════════════════════════════════════
#  Step 4: Surge → QX / Clash / sing-box
# ═══════════════════════════════════════════════════════════════════════

class PendingSection:
    """缓冲 '# > Section' 与 '# >> Sub' 头部，等到真的有规则 emit 才刷出。

    push_section('# > X') 会清空 pending sub（新 section 重置子结构）。
    push_sub('# >> Y') 只替换 pending sub。
    flush() 返回当前持有行并清空。规则/普通 # 注释被 skip 时不做任何事 ——
    pending 自然保留到下一次 emit 或被新同级 header 覆盖，整节全 skip 时自然丢弃。
    """

    __slots__ = ("section", "sub")

    def __init__(self) -> None:
        self.section: str | None = None
        self.sub: str | None = None

    def push_section(self, line: str) -> None:
        self.section = line
        self.sub = None

    def push_sub(self, line: str) -> None:
        self.sub = line

    def flush(self) -> list[str]:
        out = [x for x in (self.section, self.sub) if x is not None]
        self.section = None
        self.sub = None
        return out


def _split_inline_comment(rule: str) -> tuple[str, str]:
    """拆出 Surge 行内 // 注释。返回 (规则体, 注释文本)；无注释则注释为空串。"""
    idx = rule.find("//")
    if idx == -1:
        return rule.rstrip(), ""
    return rule[:idx].rstrip().rstrip(","), rule[idx + 2:].strip()


def _emit_with_prelude(
    out: list[str],
    line: str,
    ps: PendingSection,
    pending_blank: bool,
    head_guard: int = 0,
) -> bool:
    """真正 emit 时统一处理：空行分隔 + flush pending section/sub + 追加 line。
    返回新的 pending_blank (总是 False)。head_guard 指 out 初始非空内容行数
    （Clash 的 'payload:' 为 1，QX 为 0），用于避免紧跟头插入空行。
    """
    if pending_blank and len(out) > head_guard:
        out.append("")
    out.extend(ps.flush())
    out.append(line)
    return False


def convert_qx(lines: list[str], policy: str) -> str:
    out: list[str] = []
    ps = PendingSection()
    pending_blank = False

    for line in lines:
        stripped = line.strip()

        if is_blank(line):
            pending_blank = True
            continue
        if stripped.startswith("# >>"):
            ps.push_sub(stripped)
            continue
        if stripped.startswith("# >"):
            ps.push_section(stripped)
            continue
        if stripped.startswith("//"):
            pending_blank = _emit_with_prelude(out, f"# {stripped[2:].strip()}", ps, pending_blank)
            continue
        if STREAMING_PLACEHOLDER_RE.match(stripped) or is_local_aggregate_tag(stripped) or stripped == LOCAL_RULES_BOUNDARY:
            continue
        if stripped.startswith("#"):
            pending_blank = _emit_with_prelude(out, stripped, ps, pending_blank)
            continue

        body, inline = _split_inline_comment(stripped)
        parts = [p.strip() for p in body.split(",")]
        rule_type = parts[0] if parts else ""
        if rule_type in QX_SKIP:
            continue

        value = parts[1] if len(parts) > 1 else ""
        no_resolve = (any(part.lower() == "no-resolve" for part in parts[2:])
                      if rule_type in ("IP-CIDR", "IP-CIDR6")
                      else len(parts) > 2 and parts[2].lower() == "no-resolve")

        if rule_type in ("IP-CIDR", "IP-CIDR6", "IP6-CIDR", "GEOIP", "IP-ASN"):
            # QX uses IP6-CIDR instead of Surge/Clash's IP-CIDR6
            qx_type = "IP6-CIDR" if rule_type == "IP-CIDR6" else rule_type
            suffix = ",no-resolve" if no_resolve else ""
            rule_line = f"{qx_type},{value},{policy}{suffix}"
        elif rule_type in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD"):
            rule_line = f"{rule_type},{value},{policy}"
        elif value:
            rule_line = f"{rule_type},{value},{policy}"
        else:
            continue

        if inline:
            rule_line = f"{rule_line}  // {inline}"

        pending_blank = _emit_with_prelude(out, rule_line, ps, pending_blank)

    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + "\n"


_SURGE_ONLY_FLAG_RE = re.compile(r"\s*,\s*(?:extended-matching|pre-matching)(?=\s*[,)])", re.I)


def convert_clash(lines: list[str]) -> str:
    out: list[str] = ["payload:"]
    ps = PendingSection()
    pending_blank = False

    for line in lines:
        stripped = line.strip()

        if is_blank(line):
            pending_blank = True
            continue
        if stripped.startswith("# >>"):
            ps.push_sub(f"  {stripped}")
            continue
        if stripped.startswith("# >"):
            ps.push_section(f"  {stripped}")
            continue
        if stripped.startswith("//"):
            pending_blank = _emit_with_prelude(out, f"  # {stripped[2:].strip()}", ps, pending_blank, head_guard=1)
            continue
        if STREAMING_PLACEHOLDER_RE.match(stripped) or is_local_aggregate_tag(stripped) or stripped == LOCAL_RULES_BOUNDARY:
            continue
        if stripped.startswith("#"):
            pending_blank = _emit_with_prelude(out, f"  {stripped}", ps, pending_blank, head_guard=1)
            continue

        body, inline = _split_inline_comment(stripped)
        # Surge-only matching options have no Clash/Mihomo counterpart.
        rule_type = body.split(",", 1)[0].strip()
        if rule_type in _LOGICAL:
            body = _SURGE_ONLY_FLAG_RE.sub("", body)
        parts = [p.strip() for p in body.split(",")]
        if rule_type not in _LOGICAL:
            parts[2:] = [p for p in parts[2:] if p.lower() not in ("extended-matching", "pre-matching")]
        if rule_type in CLASH_SKIP:
            continue

        if rule_type in _LOGICAL:
            if not _clash_supported(_condition(body)):
                continue

        rule_line = f"  - {','.join(parts)}"
        if inline:
            rule_line = f"{rule_line}  # {inline}"

        pending_blank = _emit_with_prelude(out, rule_line, ps, pending_blank, head_guard=1)

    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + "\n"


_SINGBOX_TYPE_ORDER = [
    "domain", "domain_suffix", "domain_keyword", "domain_regex",
    "ip_cidr", "process_name", "process_path_regex",
]


def _groups_to_singbox_rules(
    groups: dict[str, list[str]],
    logical_rules: list[dict] | None = None,
) -> list[dict]:
    """将 {sb_type: [values]} 分组 + logical_rules 列表转换为 sing-box rules 数组。"""
    rules: list[dict] = []
    for key in _SINGBOX_TYPE_ORDER:
        if key in groups:
            rules.append({key: sorted(set(groups[key]))})
    if logical_rules:
        rules.extend(logical_rules)
    return rules


def convert_qx_domainset(lines: list[str], policy: str) -> str:
    """DOMAIN-SET 文件 → QX filter（QX 无 domain-set 概念，展开为带类型的规则行）：
    `.foo` →（含自身与子域）DOMAIN-SUFFIX,foo,policy；裸域名 → DOMAIN,foo,policy。"""
    out: list[str] = []
    for line in lines:
        s = line.strip()
        if not s or s == LOCAL_RULES_BOUNDARY or STREAMING_PLACEHOLDER_RE.fullmatch(s) or is_local_aggregate_tag(s):
            continue
        if s.startswith("#"):
            out.append(s)
        elif s.startswith("."):
            out.append(f"DOMAIN-SUFFIX,{s[1:]},{policy}")
        else:
            out.append(f"DOMAIN,{s},{policy}")
    return "\n".join(out) + "\n"


def convert_clash_domainset(lines: list[str]) -> str:
    """DOMAIN-SET 文件 → Clash domain-behavior payload：`.foo` → '+.foo'，裸域名原样。"""
    out = ["payload:"]
    for line in lines:
        s = line.strip()
        if not s or s == LOCAL_RULES_BOUNDARY or STREAMING_PLACEHOLDER_RE.fullmatch(s) or is_local_aggregate_tag(s):
            continue
        if s.startswith("#"):
            out.append(f"  {s}")
        elif s.startswith("."):
            out.append(f"  - '+.{s[1:]}'")
        else:
            out.append(f"  - {s}")
    return "\n".join(out) + "\n"


def convert_domain_payload_to_singbox(text: str) -> str | None:
    """Clash domain-behavior payload → sing-box JSON（domain / domain_suffix）。"""
    groups: dict[str, list[str]] = {}
    for line in _iter_clash_payload_rules(text):
        if line.startswith("#") or line.startswith("//"):
            continue
        v = line.strip().strip("'\"")
        if not v:
            continue
        if v.startswith("+."):
            groups.setdefault("domain_suffix", []).append(v[2:])
        else:
            groups.setdefault("domain", []).append(v)
    if not groups:
        return None
    rules = _groups_to_singbox_rules(groups)
    return json.dumps({"version": 2, "rules": rules}, indent=2, ensure_ascii=False) + "\n"


def _current_surge_sources(rules):
    """A clean retired mirror is removed by cleanup and cannot claim a new target."""
    declared = {entry["name"] for section in ("surge", "surge_domainset")
                for entry in rules.get(section, [])}
    owners = _rule_owners()
    sources = {}
    for path in sorted(SURGE_DIR.rglob("*.list")):
        name = path.relative_to(SURGE_DIR).with_suffix("").as_posix()
        previous = owners.get(path.relative_to(REPO_ROOT).as_posix())
        if name not in declared and previous and hashlib.sha256(path.read_bytes()).hexdigest() == previous:
            continue
        sources[name] = path
    return sources


def _check_rule_destinations(rules):
    """Local subdirectories share a flat output namespace. Exact manifest targets may merge."""
    sources = _current_surge_sources(rules)
    classical = {entry["name"] for entry in rules.get("surge", [])}
    domains = {entry["name"] for entry in rules.get("surge_domainset", [])}
    if conflicts := classical & domains:
        raise ValueError(f"混用 RULE-SET / DOMAIN-SET: {sorted(conflicts)}")
    destinations = {}
    for source in sorted(sources.keys() | classical | domains):
        stem = Path(source).name
        if stem in destinations:
            raise ValueError(f"规则输出路径冲突 {stem}: {destinations[stem]} / {source}")
        destinations[stem] = source
    for entry in rules.get("clash", []):
        name = entry["name"]
        if name in destinations and destinations[name] != name:
            raise ValueError(f"规则输出路径冲突 {name}: {destinations[name]} / Clash {name}")
    clash_domains = {e["name"] for e in rules.get("clash", []) if e.get("domainset")}
    clash_classical = {e["name"] for e in rules.get("clash", []) if not e.get("domainset")}
    if conflicts := clash_domains & clash_classical:
        raise ValueError(f"Clash 规则来源混用 classical 与 domain 格式: {sorted(conflicts)}")
    for name in rules.get("clash_process", {}):
        if (name not in sources.keys() | classical or name in domains or
                any(entry["name"] == name for entry in rules.get("clash", []))):
            raise ValueError(f"Clash 进程规则没有对应的 Surge RULE-SET: {name}")
    return sources.values()


def _referenced_singbox_sets():
    config = REPO_ROOT / "sing-box/config.json"
    if not config.exists():
        return set()
    result = set()
    for item in json.loads(config.read_text(encoding="utf-8")).get("route", {}).get("rule_set", []):
        path = unquote(urlsplit(item.get("url") or item.get("path", "")).path)
        if re.search(r"/HotKids/Rules(?:@[^/]+)?/", path, re.I) or item.get("type") == "local":
            result.add(Path(path).stem)
    return result


def _singbox_output(name, body, domainset, referenced, source_lines=(), *, asn=None):
    content = (convert_domain_payload_to_singbox(body) if domainset
               else convert_classical_payload_to_singbox(body, name, asn=asn))
    path = SINGBOX_DIR / f"{name}.json"
    if content:
        return {path: content}
    if (name in referenced or path.exists() or
            (REPO_ROOT / "sing-box/rule-set" / f"{name}.srs").exists()):
        # Some Surge matchers (e.g. USER-AGENT) were already removed by the Clash stage.
        kinds = {rule.partition(",")[0] for rule in _iter_clash_payload_rules(body)}
        kinds.update(line.partition(",")[0].strip() for line in source_lines
                     if "," in line and not line.lstrip().startswith(("#", "//")))
        raise ValueError(f"{name}: sing-box 转换没有可用规则，保留上次发布；输入类型 {sorted(kinds)}")
    return {}


# Stash and Mihomo consume the same classical YAML. Use exact app names
# there and keep the original basename globs for sing-box's path regexes.
_CLASH_PROCESS_NAMES = {
    "OneDrive*": ("OneDrive", "OneDrive.exe"),
    "*spark": ("Spark", "Spark.exe"),
}


def _clash_process_names(body):
    def replace(match):
        names = _CLASH_PROCESS_NAMES.get(match[1])
        if not names:
            return match[0]
        return "\n".join(f"  - PROCESS-NAME,{name}" for name in names)

    return re.sub(r"^  - PROCESS-NAME,([^,\s]+)$", replace, body, flags=re.M)


def _render_rule_file(source, rules, referenced, asn):
    text = source.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if not SHARED_DOMAIN.fullmatch(line)]
    stem = source.stem
    name = source.relative_to(SURGE_DIR).with_suffix("").as_posix()
    domainset = any(entry["name"] == name for entry in rules["surge_domainset"])
    qx = (convert_qx_domainset if domainset else convert_qx)(lines, stem)
    outputs = {QX_DIR / f"{stem}.list": qx}
    if any(entry["name"] == name for entry in rules["clash"]):
        return outputs

    body = (convert_clash_domainset if domainset else convert_clash)(lines)
    manual = rules.get("clash_process", {}).get(name, [])
    if manual:
        existing = set(_iter_clash_payload_rules(body))
        body += "".join(f"  - {rule}\n" for rule in manual if rule not in existing)
    outputs[CLASH_DIR / f"{stem}.yaml"] = _clash_process_names(body)
    companion = CLASH_CIDR_COMPANION.get(stem)
    if companion and not domainset and (cidrs := convert_ipcidr_to_clash(text)):
        outputs[CLASH_DIR / companion] = cidrs
    outputs.update(_singbox_output(stem, body, domainset, referenced, lines, asn=asn))
    return outputs


def convert_all(rules=None, *, asn=None):
    """Validate the complete conversion plan before replacing any client output."""
    rules = parse_sync_rules() if rules is None else rules
    sources = _check_rule_destinations(rules)
    referenced = _referenced_singbox_sets()
    outputs = {}
    for source in sources:
        outputs.update(_render_rule_file(source, rules, referenced, asn))
    changed = sum(_write_rule_output(path, content) for path, content in outputs.items())
    print(f"  Surge → QX / Clash / sing-box: 更新 {changed} 个文件")


# ═══════════════════════════════════════════════════════════════════════
#  Step 5: 清理已删除的文件
# ═══════════════════════════════════════════════════════════════════════

def cleanup_stale(rules=None):
    """Remove fingerprinted outputs whose source no longer generates them.

    Existing files with a third-party fork comment are not adopted here. They
    become managed only after a real generation pass reproduces their contents.
    This also covers JSON outputs and CIDR companion .txt files without adding
    format-specific comments to every generated artifact.
    """
    print("\n── Step 5: 清理已删除的文件 ──")
    rules = parse_sync_rules() if rules is None else rules
    owners = _rule_owners()
    managed_sources = {f"Surge/RULE-SET/{entry['name']}.list"
                       for section in ("surge", "surge_domainset")
                       for entry in rules.get(section, [])}
    deleted = 0
    for relative in list(owners):
        if relative.startswith("Surge/RULE-SET/") and relative not in managed_sources:
            deleted += _remove_owned_rule(relative)

    source_files = list(SURGE_DIR.rglob("*.list"))
    domainset_stems = {entry["name"].rsplit("/", 1)[-1]
                       for entry in rules.get("surge_domainset", [])}
    clash_overrides = {entry["name"] for entry in rules.get("clash", [])}
    expected = set(managed_sources)
    for source in source_files:
        expected.update({f"Quantumult/X/Filter/{source.stem}.list",
                         f"Clash/RuleSet/{source.stem}.yaml",
                         f"sing-box/source/{source.stem}.json"})
        companion = CLASH_CIDR_COMPANION.get(source.stem)
        relative = source.relative_to(SURGE_DIR).with_suffix("").as_posix()
        if (companion and source.stem not in domainset_stems and relative not in clash_overrides
                and _extract_cidrs(source.read_text(encoding="utf-8"))):
            expected.add(f"Clash/RuleSet/{companion}")
    for entry in rules.get("clash", []):
        expected.update({f"Clash/RuleSet/{entry['name']}.yaml",
                         f"sing-box/source/{entry['name']}.json"})
    for stem in _referenced_singbox_sets():
        relative = f"sing-box/source/{stem}.json"
        if relative in owners and relative not in expected:
            raise ValueError(f"{stem}: 删除 sing-box 规则集前须同时撤销配置引用")
    for relative in list(owners):
        if relative not in expected:
            deleted += _remove_owned_rule(relative)
    state = {"version": 1, "files": dict(sorted(owners.items()))}
    write_if_changed(REPO_ROOT / RULE_OWNERS_FILE,
                     json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    if not deleted:
        print("  无需清理")


# ═══════════════════════════════════════════════════════════════════════
#  Step 1: sync_rules.txt 外部规则拉取
# ═══════════════════════════════════════════════════════════════════════

def parse_sync_rules() -> dict:
    """解析 sync_rules.txt，返回 {"surge": [...], "surge_domainset": [...], "clash": [...], "module": [...]}，
    条目均为 {url, name, overrides}。# >> Surge 段内以 `DOMAIN-SET,` 前缀标注的条目
    为 DOMAIN-SET 格式来源（裸域名 / `.` 前缀域名），落库保持原格式、
    Step 4 按各平台原生 domain 语义派生；无前缀条目为 RULE-SET 格式来源。"""
    result = {"surge": [], "surge_domainset": [], "clash": [], "module": [], "clash_process": {}}
    if not SYNC_RULES_TXT.exists():
        return result
    section = None
    for line in SYNC_RULES_TXT.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s == "# >> Surge":
            section = "surge"
        elif s == "# >> Clash":
            section = "clash"
        elif s == "# >> Clash Process":
            section = "clash_process"
        elif s == "# >> Module":
            section = "module"
        elif section == "clash_process" and s and not s.startswith("#"):
            fields = s.split(",", 2)
            if len(fields) != 3 or fields[1] not in CLASH_PROCESS_TYPES or not fields[2].strip():
                raise ValueError(f"无效的 Clash 进程规则: {s}")
            entries = result["clash_process"].setdefault(fields[0].strip(), [])
            rule = fields[1] + "," + fields[2].strip()
            if rule not in entries:
                entries.append(rule)
        elif section and s and not s.startswith("#") and "," in s:
            is_domainset = False
            if section in ("surge", "clash") and s.upper().startswith("DOMAIN-SET,"):
                is_domainset, s = True, s[len("DOMAIN-SET,"):].strip()
            section_key = "surge_domainset" if (section == "surge" and is_domainset) else section
            url, rest = s.split(",", 1)
            # rest = "name" 或 "name #!key=value #!key=value ..."（空格+#! 分隔）
            parts = rest.split(" #!")
            name = parts[0].strip()
            overrides = {}
            for part in parts[1:]:
                if "=" in part:
                    k, v = part.split("=", 1)
                    overrides[k.strip()] = v.strip()
            if "app" in overrides and (section != "module" or not any(
                    target.endswith(".sgmodule") for target in module_targets(name))):
                raise ValueError("#!app requires a Surge module target, optionally paired with Stash")
            entry = {"url": url.strip(), "name": name, "overrides": overrides}
            if section == "clash":
                entry["domainset"] = is_domainset
            result[section_key].append(entry)
    return result


def _removal_domain(line: str) -> str | None:
    """取规则行的域名用于 #!remove 匹配：DOMAIN-SET 行 = 整行；
    RULE-SET / payload 行（TYPE,value,… 或 '+.x' / '.x'）= 域名值。
    去前导 '+'/'.'、小写；注释 / 空行返回 None。"""
    s = line.strip().strip("'\"")
    if not s or s.startswith(("#", "//")):
        return None
    parts = [p.strip().strip("'\"") for p in s.split(",")]
    cand = parts[1] if len(parts) >= 2 else parts[0]
    cand = cand.lstrip("+").lstrip(".").lower()
    return cand or None


def _build_removals(entries: list[dict]) -> dict[str, set[str]]:
    """从条目的 `#!remove=a.com,b.com` 覆盖构造 {name: {去点小写域名}}。
    匹配忽略前导 '.'/'+.'，故 remove=.sellfox.com 同时命中 sellfox.com /
    .sellfox.com / +.sellfox.com / DOMAIN-SUFFIX,sellfox.com。"""
    rem: dict[str, set[str]] = defaultdict(set)
    for e in entries:
        raw = e["overrides"].get("remove")
        if not raw:
            continue
        for tok in raw.split(","):
            tok = tok.strip().lstrip("+").lstrip(".").lower()
            if tok:
                rem[e["name"]].add(tok)
    return rem


def _is_clash_payload(text: str) -> bool:
    """检测文本是否为 Clash payload: 格式（前 10 行内含 'payload:'）。"""
    for line in text.splitlines()[:10]:
        if line.strip() == "payload:":
            return True
    return False


def ensure_cidr_no_resolve(line: str) -> str:
    """Add only missing CIDR flags, retaining rule layout and inline comments."""
    def rewrite(value):
        match = re.match(r"\s*(IP-CIDR6?|AND|OR|NOT)\s*,", value, re.I)
        kind = match[1].upper() if match else None
        if kind in ("IP-CIDR", "IP-CIDR6"):
            # Mask quoted policy text only for option detection. The original
            # string is retained, including escaped quotes and backslashes.
            quoted = r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"
            fields = _rule_parts(re.sub(quoted, '\"\"', value))
            if len(fields) < 2 or not fields[1] or any(field.lower() == "no-resolve" for field in fields[2:]):
                return value
            body = value.rstrip()
            return body + ("" if body.endswith(",") else ",") + "no-resolve" + value[len(body):]
        if kind not in ("AND", "OR", "NOT") and not value.lstrip().startswith("("):
            return value
        # Logical rules own their options: descend into CIDR leaves instead of
        # adding a flag to the outer AND/OR/NOT expression or its other rules.
        out, start, opening, depth, quote, escaped = [], 0, 0, 0, None, False
        for index, char in enumerate(value):
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
            elif char in "\"'":
                quote = char
            elif char == "(":
                if depth == 0:
                    opening = index
                depth += 1
            elif char == ")" and depth:
                depth -= 1
                if depth == 0:
                    out.extend((value[start:opening + 1], rewrite(value[opening + 1:index]), ")"))
                    start = index + 1
        return "".join(out) + value[start:]

    # Surge requires whitespace before an inline comment delimiter. Do not
    # mistake quoted policy names or URL/regex fragments for comment markers.
    quote, escaped = None, False
    for index, char in enumerate(line):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif (index == 0 or line[index - 1].isspace()) and (char in "#;" or line.startswith("//", index)):
            return rewrite(line[:index]) + line[index:]
    return rewrite(line)


def normalize_local_surge_cidrs():
    """Keep local source files and generated sources consistent before export."""
    owners = _rule_owners()
    for path in sorted(SURGE_DIR.rglob("*.list")):
        if path.is_symlink() or not path.resolve().is_relative_to(REPO_ROOT.resolve()):
            raise ValueError(f"Unsafe Surge rule path: {path.relative_to(REPO_ROOT)}")
        original = path.read_bytes()
        text = original.decode("utf-8")
        updated = "".join(ensure_cidr_no_resolve(line) for line in text.splitlines(keepends=True))
        if updated == text:
            continue
        content = updated.encode("utf-8")
        path.write_bytes(content)
        relative = path.relative_to(REPO_ROOT).as_posix()
        # Only a verified, already managed source keeps its generated ownership.
        # Normalizing a hand-maintained file must never adopt its other edits.
        if owners.get(relative) == hashlib.sha256(original).hexdigest():
            owners[relative] = hashlib.sha256(content).hexdigest()
        print(f"  ✓ {relative} 补齐 CIDR no-resolve")


def normalize_surge_rules(text: str) -> str | None:
    """规范化 Surge 规则文本为项目风格。
    保留 '# > Section' header，剥掉其他来源注释，输出干净规则行。
    """
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("//"):
            out.append(f"# {stripped[2:].strip()}")
            continue
        if stripped.startswith("#"):
            # 仅保留 '# > Name' section header（排除 '# >>' 配置标记）
            if re.match(r"^#\s*>(?!>)\s*\S", stripped):
                out.append(stripped)
            continue
        out.append(ensure_cidr_no_resolve(stripped))
    return ("\n".join(out) + "\n") if out else None


def _iter_clash_payload_rules(text: str):
    """从 Clash payload: 文本中逐行 yield 规则字符串（去掉 '  - ' 前缀和引号）。"""
    in_payload = False
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped == "payload:":
            in_payload = True
            continue
        if not in_payload:
            continue
        if stripped.startswith("- "):
            rule = stripped[2:].strip()
            if len(rule) >= 2 and rule[0] in {"'", '"'} and rule[-1] == rule[0]:
                rule = rule[1:-1]
            if rule and not rule.startswith("#"):
                yield rule


def normalize_clash_payload(text: str) -> str | None:
    """规范化 Clash payload 格式：提取规则行，剥掉内嵌元数据注释，重新格式化输出。"""
    rules = list(_iter_clash_payload_rules(text))
    if not rules:
        return None
    out = ["payload:"] + [f"  - {r}" for r in rules]
    return "\n".join(out) + "\n"


def _clash_body_rules(text: str) -> list[str]:
    """将原始下载文本转换为规则字符串列表（去掉 '  - ' 前缀），供同名条目合并使用。"""
    if _is_clash_payload(text):
        body = normalize_clash_payload(text) or ""
    else:
        body = convert_clash(text.splitlines())
    rules = []
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("- "):
            rules.append(s[2:].strip())
    return rules


def convert_clash_payload_to_surge(text: str) -> str | None:
    """Clash classical payload: → Surge RULE-SET .list 格式（仅规则行，无注释）。"""
    out = list(_iter_clash_payload_rules(text))
    return ("\n".join(out) + "\n") if out else None


# ── ipcidr behavior ──────────────────────────────────────────────────

def _extract_cidrs(text: str) -> list[str]:
    """从 Surge RULE-SET 或纯 CIDR 列表中提取 IP CIDR 字符串。"""
    cidrs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if parts[0].upper() in ("IP-CIDR", "IP-CIDR6", "IP6-CIDR") and len(parts) > 1:
            cidrs.append(parts[1])
        elif "/" in line and "," not in line:
            # 纯 CIDR 行（无规则类型前缀）
            cidrs.append(line)
    return cidrs


def convert_ipcidr_to_clash(text: str) -> str | None:
    """Surge IP-CIDR 规则列表 → Clash ipcidr YAML。"""
    cidrs = _extract_cidrs(text)
    if not cidrs:
        return None
    out = ["payload:"]
    for c in sorted(set(cidrs)):
        out.append(f"  - '{c}'")
    return "\n".join(out) + "\n"


# ── classical behavior ───────────────────────────────────────────────

def _domain_glob(pattern):
    # Surge's '*' spans dots. Anchor the entire hostname and quote literals.
    parts = []
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if char == "[":
            end = pattern.find("]", i + 1)
            if end < 0 or not re.fullmatch(r"[a-zA-Z0-9._-]+", pattern[i + 1:end]):
                raise ValueError(f"Unsupported DOMAIN-WILDCARD class: {pattern}")
            parts.append(pattern[i:end + 1])
            i = end
        else:
            parts.append({"*": ".*", "?": "."}.get(char, re.escape(char)))
        i += 1
    return "(?i)^" + "".join(parts) + "$"


def _singbox_match(kind, value, asn, name):
    if kind == "DOMAIN-WILDCARD":
        return "domain_regex", [_domain_glob(value.partition(",")[0].strip())]
    if kind == "IP-ASN":
        number = value.partition(",")[0].strip()
        if asn is None:
            # Standalone conversions and tests stay offline.
            path = REPO_ROOT / ".github/scripts/state/singbox_asn.json"
            asn = ASNPrefixes(path).cached
        try:
            return "ip_cidr", asn(number)
        except ValueError as error:
            raise ValueError(f"{name}: IP-ASN {number}: {error}") from error
    if kind == "PROCESS-NAME" and ("*" in value or "?" in value):
        pattern = re.escape(value).replace(r"\*", r"[^/\\]*").replace(r"\?", r"[^/\\]")
        return "process_path_regex", [r"(^|[/\\])" + pattern + "$"]
    return SINGBOX_MAP.get(kind), [value]


def _singbox_condition(condition, asn, name, dropped):
    kind, value = condition
    if kind not in _LOGICAL:
        key, values = _singbox_match(kind, value, asn, name)
        if not key:
            dropped[kind] = dropped.get(kind, 0) + 1
        return {key: values} if key and values else None
    children = [_singbox_condition(child, asn, name, dropped) for child in value]
    # Never keep a partial expression, particularly under NOT.
    if None in children:
        return None
    if kind == "NOT":
        return {**children[0], "invert": not children[0].get("invert", False)}
    return {"type": "logical", "mode": kind.lower(), "rules": children}


def convert_classical_payload_to_singbox(text: str, name: str = "", *, asn=None) -> str | None:
    """Convert classical payloads to sing-box, reporting any unsupported matchers."""
    groups: dict[str, list[str]] = {}
    logical_rules: list[dict] = []
    dropped: dict[str, int] = {}
    for line in _iter_clash_payload_rules(text):
        if line.startswith("#") or line.startswith("//"):
            continue
        # 剥掉 YAML 行内注释（`  # ...`），避免 "domain  # comment" 混入值
        if " #" in line or "\t#" in line:
            line = re.split(r"\s+#", line, maxsplit=1)[0].rstrip(",")
        line = line.strip()

        kind = line.partition(",")[0].strip()
        if kind in _LOGICAL:
            try:
                condition = _condition(line)
            except ValueError as error:
                raise ValueError(f"{name}: invalid {kind} rule: {error}") from error
            logical = _singbox_condition(condition, asn, name, dropped)
            if logical:
                logical_rules.append(logical)
            continue

        if kind == "DOMAIN-REGEX":
            _, value = _condition(line)
        else:
            parts = line.split(",", 2)
            if len(parts) < 2:
                continue
            value = parts[1].strip()
        sb_type, values = _singbox_match(kind, value, asn, name)
        if sb_type:
            if values:
                groups.setdefault(sb_type, []).extend(values)
        else:
            # 有类型前缀但 SINGBOX_MAP 无对应字段 → 记录后丢弃
            dropped[kind] = dropped.get(kind, 0) + 1

    if dropped:
        label = f"{name} " if name else ""
        summary = ", ".join(f"{t}×{n}" for t, n in sorted(dropped.items()))
        print(f"    [WARN] {label}sing-box 无对应类型，已丢弃: {summary}")

    if not groups and not logical_rules:
        return None

    rules = _groups_to_singbox_rules(groups, logical_rules)
    return (json.dumps({"version": 2, "rules": rules}, indent=2, ensure_ascii=False) + "\n"
            if rules else None)


def _external_mixed_targets(names):
    """Find configured upstream outputs named by a local membership tag."""
    outputs = {SURGE_DIR / f"{name}.list" for name in names}
    targets = set()
    for source in SURGE_DIR.rglob("*.list"):
        if source.is_symlink() or not source.resolve().is_relative_to(SURGE_DIR.resolve()):
            continue
        for line in source.read_text(encoding="utf-8").splitlines():
            if target := local_aggregate_target(line, outputs):
                targets.add(target)
    return targets


def _write_external_surge(path: Path, upstream: str, mixed: bool) -> bool:
    """Refresh the upstream part without adopting local tags or the mixed target's tail."""
    if path.is_symlink() or not path.resolve().is_relative_to(SURGE_DIR.resolve()):
        raise ValueError(f"Unsafe external rule path: {path}")
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    tags, before, after = [], [], []
    bounded = False
    for line in old.splitlines(keepends=True):
        value = line.strip()
        if value == LOCAL_RULES_BOUNDARY:
            if bounded:
                raise ValueError(f"Duplicate local rules boundary: {path}")
            bounded = True
        elif (not bounded and value.startswith("### ")
              and (STREAMING_PLACEHOLDER_RE.fullmatch(value) or is_local_aggregate_tag(value))):
            tags.append(value)
        elif bounded:
            after.append(line)
        else:
            before.append(line)

    if not (tags or mixed or bounded):
        return _write_rule_output(path, upstream)
    relative = path.relative_to(REPO_ROOT).as_posix()
    if mixed and not bounded and before:
        # A new mixed target may already have handwritten lines after its old upstream.
        # Recover the exact previous prefix even when this refresh also adds/removes upstream rules.
        old_text = "".join(before)
        if not old_text.startswith("### fork from "):
            after.append(old_text)
        else:
            digest = hashlib.sha256()
            expected = _rule_owners().get(relative)
            for i, line in enumerate(before):
                digest.update(line.encode("utf-8"))
                if expected and digest.hexdigest() == expected:
                    after.extend(before[i + 1:])
                    break
            else:
                if old_text.startswith(upstream):
                    after.append(old_text[len(upstream):])
                else:
                    raise ValueError(f"{path}: cannot separate upstream from local edits; place "
                                     f"{LOCAL_RULES_BOUNDARY} immediately before the local rules")
    header, _, body = upstream.partition("\n")
    content = "".join(s + "\n" for s in [header, *tags]) + body
    if mixed or bounded:
        content += LOCAL_RULES_BOUNDARY + "\n" + "".join(after)
    changed = _write_rule_output(path, content)
    # Only the unmodified upstream is safe to delete when its sync-list entry is removed.
    _rule_owners()[relative] = hashlib.sha256(upstream.encode("utf-8")).hexdigest()
    return changed


# Recognized rule-set entries shared by the supported Surge and Clash inputs.
CLASSICAL_TYPES = set("""
    DOMAIN DOMAIN-SUFFIX DOMAIN-KEYWORD DOMAIN-WILDCARD DOMAIN-REGEX DOMAIN-SET
    IP-CIDR IP-CIDR6 IP6-CIDR IP-ASN IP-SUFFIX IP-VERSION GEOIP GEOSITE
    SRC-IP SRC-IP-CIDR SRC-IP-SUFFIX SRC-IP-ASN SRC-GEOIP SRC-GEOSITE
    SRC-PORT SRC-MAC DST-PORT IN-PORT DEST-PORT
    PROCESS-NAME PROCESS-PATH PROCESS-NAME-REGEX PROCESS-PATH-REGEX
    USER-AGENT URL-REGEX NETWORK PROTOCOL SUBNET DEVICE-NAME IN-USER IN-NAME IN-TYPE
    AND OR NOT RULE-SET CELLULAR-RADIO CELLULAR-CARRIER SCRIPT
""".split())


def _has_effective_rule(lines, domainset):
    """Require a rule in the declared format, independently for each upstream."""
    for line in lines:
        value = re.split(r"\s+(?:#|//)", line.strip(), maxsplit=1)[0].strip("'\"")
        if domainset:
            if re.fullmatch(r"(?:[+*]?\.)?[\w-]+(?:\.[\w-]+)*\.?", value):
                return True
        else:
            kind, comma, operand = value.partition(",")
            if comma and kind in CLASSICAL_TYPES and operand.partition(",")[0].strip():
                return True
    return False


def fetch_external_rules(rules=None, prefetched=None, *, asn=None):
    """拉取 sync_rules.txt 外部规则。

    # >> Surge  → Surge/RULE-SET/<name>.list（首行加 fork header，Step 4 正常转换）
    # >> Clash  → Clash/RuleSet/<name>.yaml + sing-box/source/<name>.json（直接写入，
                  Step 4 对同名 Surge 文件跳过 Clash/sing-box 输出）
    """
    print("\n── Step 1: 拉取外部规则 ──")
    rules = parse_sync_rules() if rules is None else rules

    _check_rule_destinations(rules)
    if not rules["surge"] and not rules["surge_domainset"] and not rules["clash"]:
        print("  sync_rules.txt 无规则条目")
        return

    # 预先并发拉取所有 URL（去重后并发，避免同 URL 重复下载）
    all_urls = list({e["url"] for e in rules["surge"] + rules["surge_domainset"] + rules["clash"]})
    if all_urls:
        print(f"  并发下载 {len(all_urls)} 个 URL …")
    if prefetched is None:
        prefetched = prefetch_urls(all_urls, _UA) if all_urls else {}

    # ── # >> Surge / # >> Surge Domain-Set section（同名多 URL 合并去重）──
    surge_groups: dict[str, list[str]] = defaultdict(list)
    for e in rules["surge"] + rules["surge_domainset"]:
        surge_groups[e["name"]].append(e["url"])
    domainset_names = {e["name"] for e in rules["surge_domainset"]}
    surge_removals = _build_removals(rules["surge"] + rules["surge_domainset"])
    mixed_targets = _external_mixed_targets(surge_groups) if surge_groups else set()

    pending_surge = {}
    pending_clients = {}
    for name, urls in surge_groups.items():
        fork_urls: list[str] = []
        rule_lines: list[str] = []
        seen_rules: set[str] = set()
        section_names: list[str] = []  # 单来源保留原有标题；多来源另作分节小标题
        target_name = name.rsplit("/", 1)[-1]
        merged = len(urls) > 1
        removal = surge_removals.get(name, set())  # #!remove= 要剔除的域名

        for url in urls:
            print(f"  [Surge] {name} ← {url}")
            text = prefetched.get(url)
            if not text:
                raise ValueError(f"规则来源为空，中止同步: {url}")
            if name not in domainset_names and _is_clash_payload(text):
                text = convert_clash_payload_to_surge(text)
                if text is None:
                    raise ValueError(f"{name} Clash→Surge 转换为空，中止同步: {url}")
            normalized = normalize_surge_rules(text)
            if not normalized or not _has_effective_rule(normalized.splitlines(), name in domainset_names):
                raise ValueError(f"{name} 规则内容为空，中止同步: {url}")
            fork_urls.append(url)
            sections: list[tuple[str, list[str]]] = [("", [])]
            for line in normalized.splitlines():
                if re.match(r"^#\s*>(?!>)\s*\S", line):
                    display = re.sub(r"^#\s*>\s*", "", line).strip()
                    if display not in section_names:
                        section_names.append(display)
                    sections.append((display, []))
                elif line not in seen_rules:
                    if removal and _removal_domain(line) in removal:
                        continue  # #!remove= 命中，剔除该域名
                    seen_rules.add(line)
                    sections[-1][1].append(line)
            for display, lines in sections:
                # 只给有保留规则、且与合集不同名的来源分节，避免重复或空标题。
                if merged and display and display != target_name and any(not line.startswith("#") for line in lines):
                    rule_lines.append(f"# > {display}")
                rule_lines.extend(lines)

        if not _has_effective_rule(rule_lines, name in domainset_names):
            raise ValueError(f"{name} 全部来源没有有效规则，中止同步")
        header = " & ".join(section_names) if not merged and section_names else target_name
        rule_lines.insert(0, f"# > {header}")

        content = "### fork from " + " & ".join(fork_urls) + "\n" + "\n".join(rule_lines) + "\n"
        path = SURGE_DIR / f"{name}.list"
        pending_surge[path] = content

    # ── # >> Clash section（同名多 URL 合并去重）──────────────────────
    clash_groups: dict[str, list[str]] = defaultdict(list)
    clash_domainset_names = {e["name"] for e in rules["clash"] if e.get("domainset")}
    clash_removals = _build_removals(rules["clash"])
    for e in rules["clash"]:
        clash_groups[e["name"]].append(e["url"])

    referenced = _referenced_singbox_sets() if clash_groups else set()
    for name, urls in clash_groups.items():
        fork_urls = []
        all_rules: list[str] = []
        seen_rules = set()
        removal = clash_removals.get(name, set())  # #!remove= 要剔除的域名

        for url in urls:
            print(f"  [Clash] {name} ← {url}")
            text = prefetched.get(url)
            if not text:
                raise ValueError(f"规则来源为空，中止同步: {url}")
            fork_urls.append(url)
            source_rules = _clash_body_rules(text)
            if not _has_effective_rule(source_rules, name in clash_domainset_names):
                raise ValueError(f"{name} Clash 来源没有有效规则: {url}")
            for rule in source_rules:
                if rule not in seen_rules:
                    if removal and _removal_domain(rule) in removal:
                        continue  # #!remove= 命中，剔除该域名
                    seen_rules.add(rule)
                    all_rules.append(rule)

        if not _has_effective_rule(all_rules, name in clash_domainset_names):
            raise ValueError(f"{name} Clash 转换为空，中止同步")

        body = "payload:\n" + "\n".join(f"  - {r}" for r in all_rules) + "\n"
        clash_content = "### fork from " + " & ".join(fork_urls) + "\n" + body
        pending_clients[CLASH_DIR / f"{name}.yaml"] = clash_content
        pending_clients.update(_singbox_output(name, body, name in clash_domainset_names, referenced, asn=asn))

    for path, content in pending_surge.items():
        if _write_external_surge(path, content, path in mixed_targets):
            print(f"    ✓ {path.relative_to(REPO_ROOT)}")
    for path, content in pending_clients.items():
        if _write_rule_output(path, content):
            print(f"    ✓ {path.relative_to(REPO_ROOT)}")


# ═══════════════════════════════════════════════════════════════════════
#  Step 1b: Module generation
# ═══════════════════════════════════════════════════════════════════════

def _check_script_plan_collisions(prepared_loon, prepared_qx):
    if set(getattr(prepared_loon, "scripts", {})) & set(getattr(prepared_qx, "scripts", {})):
        raise ValueError("Loon and QX adapters require the same generated script path")


def fetch_external_modules(rules=None, prefetched=None, *, prepared_qx=None, prepared_loon=None):
    """Generate current outputs, then remove obsolete files owned by this generator."""
    print("\n── Step 1b: 同步 Surge / Stash 模块 ──")
    if not SYNC_RULES_TXT.is_file():
        raise FileNotFoundError(f"模块清单不存在，保留现有文件：{SYNC_RULES_TXT}")
    rules = parse_sync_rules() if rules is None else rules
    entries = rules.get("module", [])
    if not entries:
        print("  sync_rules.txt 无 Module 条目")
    groups = {}
    for entry in entries:
        for target in module_targets(entry["name"]):
            groups.setdefault(target, []).append(entry)
    if prefetched is None:
        prefetched = prefetch_urls([e["url"] for e in entries], _UA, encode=True)
    if prepared_loon is None:
        prepared_loon = prepare_loon_modules(entries, prefetched, REPO_ROOT,
                                             lambda urls: prefetch_urls(urls, _UA, encode=True))
    prepared_loon.validate_inputs(REPO_ROOT, entries, prefetched)
    native_sources = prepared_loon.sources
    if prepared_qx is None:
        prepared_qx = prepare_qx_modules(entries, native_sources, REPO_ROOT,
                                        lambda urls: prefetch_urls(urls, _UA, encode=True))
    prepared_qx.validate_inputs(REPO_ROOT, entries, native_sources)
    _check_script_plan_collisions(prepared_loon, prepared_qx)
    outputs = {}
    # Validate every source and conversion before writing any module in the batch.
    for target, sources in groups.items():
        module = merge_modules([(e["url"], prepared_qx.source_text(
                                    e["url"], target, prepared_loon.source_text(
                                        e["url"], target, native_sources.get(e["url"]) or "")), e["overrides"])
                                for e in sources])
        if target.endswith(".stoverride"):
            payloads = {}
            content, warnings = render_stash(module, target, payloads=payloads)
            for name, items in payloads.items():
                path = REPO_ROOT / "Clash/RuleSet" / Path(target).stem / f"{name}.yaml"
                outputs[path] = GENERATED_HEADER + "\n" + yaml.safe_dump({"payload": items}, sort_keys=False)
            for warning in warnings:
                print(f"  [{stash_diagnostic_level(warning)}] {target}: {warning}")
        else:
            content = render_surge(module)
        outputs[REPO_ROOT / "Surge" / "Module" / target] = content
    prepared_loon.write_scripts()
    prepared_qx.write_scripts()
    for path, content in outputs.items():
        changed = write_if_changed(path, content)
        print(f"  {'✓' if changed else '·'} {path.relative_to(REPO_ROOT)} {'已更新' if changed else '无变化'}")
    # Only our exact generation marker establishes ownership. A third-party
    # 'fork from' comment also appears in hand-maintained modules.
    modules = (REPO_ROOT / "Surge/Module").rglob("*")
    payloads = (REPO_ROOT / "Clash/RuleSet").glob("*/*-app_*.yaml")
    for path in sorted([*modules, *payloads]):
        if path.suffix not in (".sgmodule", ".stoverride", ".yaml") or path in outputs or not path.is_file() or path.is_symlink():
            continue
        if GENERATED_HEADER in path.read_text(encoding="utf-8").splitlines():
            path.unlink()
            print(f"  ✗ 删除 {path.relative_to(REPO_ROOT)}（已从 sync_rules.txt 移除或改名）")
    prepared_qx.finish()
    prepared_loon.finish()


# ═══════════════════════════════════════════════════════════════════════

def main():
    print("=" * 60)
    print("  Rules 同步脚本")
    print("=" * 60)

    # Fail before any upstream write if older Streaming edits are unresolved.
    _check_idle_streaming()

    rules = parse_sync_rules()
    # Read the push baseline before upstream refreshes or Streaming extraction.
    # Check direct edits early; reconcile again against the final inputs below.
    initial = _mixed_texts()
    baseline = read_mixed_history(REPO_ROOT, SURGE_DIR, initial)
    _mixed_plan(initial, baseline, rules, forward=False)
    urls = [entry["url"] for section in ("surge", "surge_domainset", "clash", "module")
            for entry in rules.get(section, [])]
    # Complete one deduplicated batch before any rule or module output is written.
    prefetched = prefetch_urls(urls, _UA, encode=True)
    # Complete every Loon conversion and additional JavaScript download before
    # allowing any rule/module write. Native binary bodies stay out of QX's API facade.
    prepared_loon = prepare_loon_modules(rules.get("module", []), prefetched, REPO_ROOT,
                                        lambda urls: prefetch_urls(urls, _UA, encode=True))
    prepared_qx = prepare_qx_modules(rules.get("module", []), prepared_loon.sources, REPO_ROOT,
                                    lambda urls: prefetch_urls(urls, _UA, encode=True))
    _check_script_plan_collisions(prepared_loon, prepared_qx)

    # Step 1: 拉取外部规则（Surge 文件 + Clash 直转）
    asn = ASNPrefixes(REPO_ROOT / ".github/scripts/state/singbox_asn.json")
    fetch_external_rules(rules, prefetched, asn=asn)

    # Step 1b: 拉取外部 sgmodule
    fetch_external_modules(rules, prefetched, prepared_qx=prepared_qx, prepared_loon=prepared_loon)

    # Apply direct aggregate edits once, then use the final member files for both
    # Streaming levels. A member can itself be built from other tagged sources.
    staged = {}
    rebuilds = _extract_streaming_edits(prechecked=True, staged=staged)
    sync_mixed_rules(rules, baseline=baseline, staged=staged)
    normalize_local_surge_cidrs()
    _finish_streaming(rebuilds)

    # Step 4: Surge → QX / Clash / sing-box
    convert_all(rules, asn=asn)

    # Step 5: 清理
    cleanup_stale(rules)
    asn.save()

    print(f"\n{'=' * 60}")
    print("  完成")
    print("=" * 60)


if __name__ == "__main__":
    main()
