#!/usr/bin/env python3
"""
Surge RULE-SET 同步脚本

功能：
1. 统一下载 sync-rules.txt 规则与模块，再生成各自的产物
2. 地区合集 ↔ 独立子项双向同步
3. 独立子项 → 重建 Streaming.list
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
from pathlib import Path

from _common import write_if_changed, prefetch_urls
from module_convert import GENERATED_HEADER, module_targets, merge_modules, render_surge, render_stash, apply_stash_ca, _rule_parts
from config_sync.parser import parse_surge_profile
from qx_scripts import prepare_qx_modules
from loon_convert import prepare_loon_modules

# ─── 目录配置 ─────────────────────────────────────────────────────────
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SURGE_DIR = REPO_ROOT / "Surge" / "RULE-SET"
QX_DIR = REPO_ROOT / "Quantumult" / "X" / "Filter"
CLASH_DIR = REPO_ROOT / "Clash" / "RuleSet"
SINGBOX_DIR = REPO_ROOT / "sing-box" / "source"
SYNC_RULES_TXT = REPO_ROOT / ".github" / "scripts" / "sync-rules.txt"
_UA = "sync-rules/1.0"
RULE_OWNERS_FILE = ".github/scripts/sync-rules-owned.json"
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
    "IP-CIDR":             "ip_cidr",
    "IP-CIDR6":            "ip_cidr",
    "PROCESS-NAME":        "process_name",
    "PROCESS-NAME-REGEX":  "process_name_regex",
}

# ─── Clash 专属规则类型（Surge 不支持，手动维护后同步到 sing-box）────────
CLASH_PRESERVE_TYPES = {"PROCESS-NAME", "PROCESS-NAME-REGEX"}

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


# 合并组：含 ### Streaming 占位符且含多个 '# > Name' 节的文件视为合并组
# 只扫描 streaming 服务文件，排除 Block.list / Unbreak.list 等多节非 streaming 文件
def _build_merge_maps() -> dict[str, str]:
    """扫描根目录各 streaming .list 文件，将含多个 '# > Name' 节的 section 名映射到其文件 stem。"""
    reverse: dict[str, str] = {}
    for p in sorted(SURGE_DIR.glob("*.list")):
        if p.stem.startswith("Streaming"):
            continue
        text = p.read_text(encoding="utf-8")
        lines = text.splitlines()
        if not any(STREAMING_PLACEHOLDER_RE.match(line.strip()) for line in lines):
            continue  # 非 streaming 服务文件，跳过
        secs = [m.group(1).strip()
                for line in lines
                if (m := re.match(r"^#\s*>\s*(.+)$", line.strip()))]
        if len(secs) > 1:
            for s in secs:
                reverse[s] = p.stem
    return reverse

MERGE_SECTION_TO_FILE = _build_merge_maps()


# ═══════════════════════════════════════════════════════════════════════
#  通用工具
# ═══════════════════════════════════════════════════════════════════════

def is_blank(line: str) -> bool:
    return not line.strip()


def strip_streaming_placeholders(text: str) -> str:
    """从文件内容中去除 ### Streaming * 占位符行。"""
    lines = [l for l in text.splitlines()
             if not STREAMING_PLACEHOLDER_RE.match(l.strip())]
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

def parse_sections(text: str) -> dict:
    """按 '# > Name' 分隔符拆分为 {section_name: content_lines}。"""
    sections: dict = {}
    current = None
    buf = []
    for line in text.splitlines():
        m = re.match(r"^#\s*>\s*(.+)$", line.strip())
        if m:
            if current is not None:
                while buf and not buf[-1].strip():
                    buf.pop()
                sections[current] = buf
            current = m.group(1).strip()
            buf = [line]
        elif current is not None:
            buf.append(line)
    if current is not None:
        while buf and not buf[-1].strip():
            buf.pop()
        sections[current] = buf
    return sections


def section_name_to_file(name: str) -> str:
    """section 名 → 文件名 stem。空格与下划线等价（先查显式映射，再尝试空格→下划线）。"""
    if name in MERGE_SECTION_TO_FILE:
        return MERGE_SECTION_TO_FILE[name]
    normalized = name.replace(" ", "_")
    if (SURGE_DIR / f"{normalized}.list").exists():
        return normalized
    return name


def read_standalone(stem: str) -> str | None:
    """读取独立 .list 文件内容，不存在返回 None。"""
    p = SURGE_DIR / f"{stem}.list"
    if p.exists():
        return p.read_text(encoding="utf-8")
    return None


def _extract_streaming(streaming_path: Path, placeholders: dict[str, list[str]]) -> None:
    """总合集 → 独立子项（保留各文件的 ### Streaming 占位符）。"""
    text = streaming_path.read_text(encoding="utf-8")
    sections = parse_sections(text)
    stem_to_region = {
        stem: region
        for region, stems in placeholders.items()
        for stem in stems
    }
    contents: dict[str, list[str]] = {}
    for sec_name, lines in sections.items():
        stem = section_name_to_file(sec_name)
        if stem not in stem_to_region:
            raise ValueError(f"总合集包含未声明 Streaming 标记的成员: {sec_name}")
        if stem in contents:
            contents[stem].append("")
        contents.setdefault(stem, []).extend(lines)
    for stem, lines in contents.items():
        out_lines = _inject_placeholder(lines, stem_to_region[stem])
        if write_if_changed(SURGE_DIR / f"{stem}.list", "\n".join(out_lines) + "\n"):
            print(f"  ✓ Streaming.list → {stem}.list")


def _streaming_sections(text: str) -> dict[str, list[str]]:
    return {name: [line.strip() for line in lines
                   if line.strip() and not STREAMING_PLACEHOLDER_RE.match(line.strip())]
            for name, lines in parse_sections(text).items()}


def _assert_consistent_aggregate(path: Path, stems: list[str]) -> None:
    expected = "\n".join(read_standalone(stem) or "" for stem in stems)
    if _streaming_sections(path.read_text(encoding="utf-8")) != _streaming_sections(expected):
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
        if _streaming_sections(path.read_text(encoding="utf-8")) != _streaming_sections(expected):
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
        if _streaming_sections(git("show", f"{base}:{rel}")) != _streaming_sections(old_expected):
            raise ValueError(f"{path.name} 在本次 push 基准中已有未完成的 Streaming 编辑；"
                             "请重跑原失败任务，或先对齐合集与成员，未执行覆盖")


def sync_streaming(*, prechecked: bool = False) -> None:
    """Streaming 三层双向同步：总合集 ↔ 地区合集 ↔ 独立子项，以独立子项为枢纽。

    同步方向由 push 完整范围与工作区改动决定（本地可用 SYNC_BASE_SHA）：
    - 仅总合集有改动       → 提取到独立子项，再重建各地区合集和总合集
    - 仅某地区合集有改动   → 提取到对应独立子项，再重建所有合集
    - 独立子项有改动       → 直接重建各地区合集和总合集
    - 无改动（cron/首次）  → 从独立子项重建所有合集（或从地区合集提取首次建档）
    """
    print("\n── Step 2/3: Streaming 三层同步 ──")

    if not prechecked:
        _check_idle_streaming()

    changed = _recently_changed_files()
    placeholders = scan_streaming_placeholders()
    streaming_path = SURGE_DIR / "Streaming.list"

    def rel(p: Path) -> str:
        return p.relative_to(REPO_ROOT).as_posix()

    all_stems = sorted(set().union(*placeholders.values()))

    # 各地区合集元信息
    regionals: dict[str, tuple[Path, list[str], str]] = {}
    for region_key, stems in placeholders.items():
        if not region_key:
            continue
        name = f"Streaming_{region_key}"
        path = SURGE_DIR / f"{name}.list"
        if path.exists():
            regionals[name] = (path, stems, region_key)

    member_changed     = any(rel(SURGE_DIR / f"{s}.list") in changed for s in all_stems)
    streaming_changed  = rel(streaming_path) in changed
    any_reg_changed    = any(rel(p) in changed for p, _, _ in regionals.values())

    # Conflicting edits are rejected before either side can overwrite the other.
    # Already-synchronized bot commits compare equal and remain idempotent.
    if streaming_changed and (member_changed or any_reg_changed):
        _assert_consistent_aggregate(streaming_path, all_stems)
    for path, stems, _region in regionals.values():
        if rel(path) in changed and (streaming_changed or any(
                rel(SURGE_DIR / f"{stem}.list") in changed for stem in stems)):
            _assert_consistent_aggregate(path, stems)

    # ── 阶段一：将"被直接编辑的上层合集"落实到独立子项 ──────────────────
    if streaming_changed and not member_changed and not any_reg_changed:
        print("  [方向] 总合集 → 独立子项")
        _extract_streaming(streaming_path, placeholders)
    else:
        for name, (path, stems, region) in regionals.items():
            existing = [s for s in stems if (SURGE_DIR / f"{s}.list").exists()]
            regional_changed     = rel(path) in changed
            this_member_changed  = any(rel(SURGE_DIR / f"{s}.list") in changed for s in existing)
            if not existing:
                # 首次运行：从地区合集提取独立子项
                print(f"  [首次] {name} → 独立子项")
                _extract_regional(path, name, stems, region)
            elif regional_changed and not this_member_changed:
                print(f"  [方向] {name} → 独立子项")
                _extract_regional(path, name, existing, region)

    # ── 阶段二：从独立子项重建所有地区合集 ──────────────────────────────
    for name, (path, stems, _region) in regionals.items():
        existing = [s for s in stems if (SURGE_DIR / f"{s}.list").exists()]
        if existing:
            _rebuild_regional(path, name, existing)

    # ── 阶段三：从独立子项重建总合集 ────────────────────────────────────
    parts = []
    for stem in all_stems:
        content = read_standalone(stem)
        if content is None:
            continue
        text = strip_streaming_placeholders(content).strip()
        if text:
            parts.append(text)
    if not parts:
        print("  [WARN] 无成员文件，跳过总合集重建")
        return
    result = "\n\n".join(parts) + "\n"
    if write_if_changed(streaming_path, result):
        print("  ✓ Streaming.list 已重建")
    else:
        print("  ✓ Streaming.list 无变化")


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


def _extract_regional(regional_path: Path, regional_name: str, members: list[str], region: str):
    """地区合集 → 独立子项。"""
    text = regional_path.read_text(encoding="utf-8")
    sections = parse_sections(text)

    # 收集每个成员文件应得的 sections
    file_contents: dict[str, list[str]] = {}
    found_files: set[str] = set()

    for sec_name, lines in sections.items():
        stem = section_name_to_file(sec_name)
        found_files.add(stem)
        if stem not in file_contents:
            file_contents[stem] = []
        else:
            file_contents[stem].append("")  # 合并组之间空行
        file_contents[stem].extend(lines)

    for stem, lines in file_contents.items():
        lines = _inject_placeholder(lines, region)
        content = "\n".join(lines) + "\n"
        path = SURGE_DIR / f"{stem}.list"
        if write_if_changed(path, content):
            print(f"  ✓ {regional_name} → {stem}.list")

    # 删除不再存在的成员
    for m in members:
        if m not in found_files:
            mp = SURGE_DIR / f"{m}.list"
            if mp.exists():
                mp.unlink()
                print(f"  ✗ 删除 {m}.list（已从 {regional_name} 移除）")


def _rebuild_regional(regional_path: Path, regional_name: str, members: list[str]):
    """独立子项 → 重建地区合集。"""
    parts = []
    for m in members:
        content = read_standalone(m)
        if content is None:
            continue
        text = strip_streaming_placeholders(content).strip()
        if text:
            parts.append(text)

    if parts:
        result = "\n\n".join(parts) + "\n"
        if write_if_changed(regional_path, result):
            print(f"  ✓ 独立子项 → {regional_name}.list")


# ═══════════════════════════════════════════════════════════════════════
#  解析辅助
# ═══════════════════════════════════════════════════════════════════════

def parse_and_rule(raw: str):
    m = re.match(r"AND,\(\((.+)\)\)$", raw.strip())
    if not m:
        return None
    inner = m.group(1)
    parts = re.split(r"\),\s*\(", inner)
    sub_rules = []
    for p in parts:
        p = p.strip().strip("()")
        pieces = p.split(",", 1)
        if len(pieces) == 2:
            sub_rules.append((pieces[0].strip(), pieces[1].strip()))
    return sub_rules if sub_rules else None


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
        if STREAMING_PLACEHOLDER_RE.match(stripped):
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
        if STREAMING_PLACEHOLDER_RE.match(stripped):
            continue
        if stripped.startswith("#"):
            pending_blank = _emit_with_prelude(out, f"  {stripped}", ps, pending_blank, head_guard=1)
            continue

        body, inline = _split_inline_comment(stripped)
        parts = [p.strip() for p in body.split(",")]
        rule_type = parts[0] if parts else ""
        if rule_type in CLASH_SKIP:
            continue

        if rule_type == "AND":
            sub_rules = parse_and_rule(body) or []
            if any(st in CLASH_SKIP for st, sv in sub_rules):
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
    "ip_cidr", "process_name", "process_name_regex",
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
        if not s:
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
        if not s:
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


def process_file(surge_file: Path, clash_override: set[str] | None = None,
                 domainset_stems: set[str] | None = None) -> int:
    text = surge_file.read_text(encoding="utf-8")
    lines = text.splitlines()
    stem = surge_file.stem                                           # 文件名，用作输出文件名及 QX policy
    rel  = str(surge_file.relative_to(SURGE_DIR).with_suffix(""))  # 含子目录，用于 clash_override 匹配
    updated = 0
    # sync-rules.txt # >> Clash 条目已由 Step 1 直接写入 Clash/sing-box，跳过自动转换
    skip_clash_singbox = clash_override is not None and rel in clash_override
    # sync-rules.txt # >> Surge Domain-Set 条目：镜像保持 DOMAIN-SET 原格式，按 domain 语义派生
    is_domainset = domainset_stems is not None and stem in domainset_stems

    # QX / Clash / sing-box 输出全部摊平（不保留子目录结构）
    qx_content = (convert_qx_domainset if is_domainset else convert_qx)(lines, stem)
    if _write_rule_output(QX_DIR / f"{stem}.list", qx_content):
        print(f"    ✓ QX:      {stem}.list")
        updated += 1

    if not skip_clash_singbox:
        if is_domainset:
            # domain-behavior payload：纯域名，无 Clash 专属 preserve / CIDR 伴生可言
            clash_body = convert_clash_domainset(lines)
        else:
            # 读取现有 Clash YAML 中手动添加的 Clash 专属规则（PROCESS-NAME / PROCESS-NAME-REGEX）
            preserved = _extract_preserved_clash_rules(CLASH_DIR / f"{stem}.yaml")

            # Surge → Clash：只追加 Surge 源中没有的手动规则（末尾），防止重复
            clash_body = convert_clash(lines)
            if preserved:
                existing = {l.strip()[2:].strip() for l in clash_body.splitlines()
                            if l.strip().startswith("- ")}
                extra = [(t, v) for t, v in preserved if f"{t},{v}" not in existing]
                if extra:
                    lines_extra = "\n".join(f"  - {t},{v}" for t, v in extra)
                    clash_body = clash_body.rstrip("\n") + "\n" + lines_extra + "\n"
        if _write_rule_output(CLASH_DIR / f"{stem}.yaml", clash_body):
            print(f"    ✓ Clash:   {stem}.yaml")
            updated += 1

        # Clash CIDR 伴生文件（如 LAN → lancidr.txt）：仅提取 IP-CIDR，输出 ipcidr payload
        companion = None if is_domainset else CLASH_CIDR_COMPANION.get(stem)
        if companion:
            cidr_body = convert_ipcidr_to_clash(text)
            if cidr_body and _write_rule_output(CLASH_DIR / companion, cidr_body):
                print(f"    ✓ Clash:   {companion}")
                updated += 1

        # Clash → sing-box：从最终 Clash YAML 派生，保留规则自然包含在内
        sb_content = (convert_domain_payload_to_singbox(clash_body) if is_domainset
                      else convert_classical_payload_to_singbox(clash_body, f"{stem}.json"))
        if sb_content:
            if _write_rule_output(SINGBOX_DIR / f"{stem}.json", sb_content):
                print(f"    ✓ sing-box: {stem}.json")
                updated += 1

    return updated


def convert_all(rules=None):
    """遍历 Surge/RULE-SET 所有 .list（含子目录），逐文件转换。"""
    print("\n── Step 4: Surge → QX / Clash / sing-box ──")

    # # >> Clash 条目优先级高于 Surge 自动转换（Clash/sing-box 已由 Step 1 写入）
    rules_txt = parse_sync_rules() if rules is None else rules
    clash_override = {e["name"] for e in rules_txt["clash"]}
    # # >> Surge Domain-Set 条目按 domain 语义派生（文件名 stem 匹配，与输出摊平规则一致）
    domainset_stems = {e["name"].rsplit("/", 1)[-1] for e in rules_txt["surge_domainset"]}

    surge_files = sorted(SURGE_DIR.rglob("*.list"))
    if not surge_files:
        print("  未找到 Surge 规则文件")
        return

    total = 0
    for sf in surge_files:
        rel = sf.relative_to(SURGE_DIR)
        print(f"  [{rel}]")
        total += process_file(sf, clash_override, domainset_stems)

    print(f"  更新 {total} 个文件")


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
    for relative in list(owners):
        if relative not in expected:
            deleted += _remove_owned_rule(relative)
    state = {"version": 1, "files": dict(sorted(owners.items()))}
    write_if_changed(REPO_ROOT / RULE_OWNERS_FILE,
                     json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    if not deleted:
        print("  无需清理")


# ═══════════════════════════════════════════════════════════════════════
#  Step 1: sync-rules.txt 外部规则拉取
# ═══════════════════════════════════════════════════════════════════════

def parse_sync_rules() -> dict:
    """解析 sync-rules.txt，返回 {"surge": [...], "surge_domainset": [...], "clash": [...], "module": [...]}，
    条目均为 {url, name, overrides}。# >> Surge 段内以 `DOMAIN-SET,` 前缀标注的条目
    为 DOMAIN-SET 格式来源（裸域名 / `.` 前缀域名），落库保持原格式、
    Step 4 按各平台原生 domain 语义派生；无前缀条目为 RULE-SET 格式来源。"""
    result: dict[str, list[dict]] = {"surge": [], "surge_domainset": [], "clash": [], "module": []}
    if not SYNC_RULES_TXT.exists():
        return result
    section = None
    for line in SYNC_RULES_TXT.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s == "# >> Surge":
            section = "surge"
        elif s == "# >> Clash":
            section = "clash"
        elif s == "# >> Module":
            section = "module"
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


def _extract_preserved_clash_rules(path: Path) -> list[tuple[str, str]]:
    """从已有 Clash YAML 中提取 CLASH_PRESERVE_TYPES 规则，返回 [(rule_type, value), ...]。
    用于在 Surge 自动转换覆盖 Clash 文件前保留手动添加的 Clash 专属规则。
    """
    if not path.exists():
        return []
    result = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        rule = stripped[2:].strip()
        parts = rule.split(",", 1)
        if len(parts) == 2 and parts[0].strip() in CLASH_PRESERVE_TYPES:
            result.append((parts[0].strip(), parts[1].strip()))
    return result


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
            rule = stripped[2:].strip().strip("'\"")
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

def convert_classical_payload_to_singbox(text: str, name: str = "") -> str | None:
    """Clash classical payload: → sing-box JSON（外部规则已是 Clash 格式时使用）。

    sing-box 无对应字段的规则类型（如 IP-ASN、DOMAIN-WILDCARD）会被丢弃；此处
    统计并打印告警，避免「新增未映射类型 → 产物静默缺规则」不被察觉（见 SINGBOX_MAP）。
    """
    groups: dict[str, list[str]] = {}
    logical_rules: list[dict] = []
    dropped: dict[str, int] = {}
    for line in _iter_clash_payload_rules(text):
        if line.startswith("#") or line.startswith("//"):
            continue
        # 剥掉 YAML 行内注释（`  # ...`），避免 "domain  # comment" 混入值
        hash_idx = line.find("#")
        if hash_idx > 0:
            line = line[:hash_idx].rstrip().rstrip(",")
        line = line.strip()

        if line.startswith("AND,"):
            # 逻辑规则 → sing-box type:logical/mode:and（version 2 起即支持）。
            # 所有子条件均为 sing-box 支持的类型才转换；含 USER-AGENT 等不支持
            # 子类型则整条跳过（与 Clash preserve / QX 的处理一致）。
            sub = parse_and_rule(line)
            if not sub:
                continue
            sb_sub = [{SINGBOX_MAP[t]: [v]} for t, v in sub if t in SINGBOX_MAP]
            if sb_sub and len(sb_sub) == len(sub):
                logical_rules.append({"type": "logical", "mode": "and", "rules": sb_sub})
            continue

        parts = [p.strip() for p in line.split(",")]
        sb_type = SINGBOX_MAP.get(parts[0])
        if sb_type and len(parts) > 1:
            groups.setdefault(sb_type, []).append(parts[1])
        elif len(parts) > 1:
            # 有类型前缀但 SINGBOX_MAP 无对应字段 → 记录后丢弃
            dropped[parts[0]] = dropped.get(parts[0], 0) + 1

    if dropped:
        label = f"{name} " if name else ""
        summary = ", ".join(f"{t}×{n}" for t, n in sorted(dropped.items()))
        print(f"    [WARN] {label}sing-box 无对应类型，已丢弃: {summary}")

    if not groups and not logical_rules:
        return None

    rules = _groups_to_singbox_rules(groups, logical_rules)
    return (json.dumps({"version": 2, "rules": rules}, indent=2, ensure_ascii=False) + "\n"
            if rules else None)


def fetch_external_rules(rules=None, prefetched=None):
    """拉取 sync-rules.txt 外部规则。

    # >> Surge  → Surge/RULE-SET/<name>.list（首行加 fork header，Step 4 正常转换）
    # >> Clash  → Clash/RuleSet/<name>.yaml + sing-box/source/<name>.json（直接写入，
                  Step 4 对同名 Surge 文件跳过 Clash/sing-box 输出）
    """
    print("\n── Step 1: 拉取外部规则 ──")
    rules = parse_sync_rules() if rules is None else rules

    if not rules["surge"] and not rules["surge_domainset"] and not rules["clash"]:
        print("  sync-rules.txt 无规则条目")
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
            if not normalized:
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

        if not rule_lines:
            raise ValueError(f"{name} 全部来源没有有效规则，中止同步")
        header = " & ".join(section_names) if not merged and section_names else target_name
        rule_lines.insert(0, f"# > {header}")

        content = "### fork from " + " & ".join(fork_urls) + "\n" + "\n".join(rule_lines) + "\n"
        if _write_rule_output(SURGE_DIR / f"{name}.list", content):
            print(f"    ✓ Surge/RULE-SET/{name}.list")
        else:
            print(f"    ✓ {name}.list 无变化")

    # ── # >> Clash section（同名多 URL 合并去重）──────────────────────
    clash_groups: dict[str, list[str]] = defaultdict(list)
    clash_domainset_names = {e["name"] for e in rules["clash"] if e.get("domainset")}
    clash_removals = _build_removals(rules["clash"])
    for e in rules["clash"]:
        clash_groups[e["name"]].append(e["url"])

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
            if not source_rules:
                raise ValueError(f"{name} Clash 来源没有有效规则: {url}")
            for rule in source_rules:
                if rule not in seen_rules:
                    if removal and _removal_domain(rule) in removal:
                        continue  # #!remove= 命中，剔除该域名
                    seen_rules.add(rule)
                    all_rules.append(rule)

        if not all_rules:
            raise ValueError(f"{name} Clash 转换为空，中止同步")

        body = "payload:\n" + "\n".join(f"  - {r}" for r in all_rules) + "\n"
        clash_content = "### fork from " + " & ".join(fork_urls) + "\n" + body
        if _write_rule_output(CLASH_DIR / f"{name}.yaml", clash_content):
            print(f"    ✓ Clash:    {name}.yaml")
        else:
            print(f"    ✓ Clash:    {name}.yaml 无变化")

        # DOMAIN-SET, 前缀条目为 domain payload（裸域名 / +. 前缀），按 domain 语义转换
        sb_content = (convert_domain_payload_to_singbox(body) if name in clash_domainset_names
                      else convert_classical_payload_to_singbox(body, f"{name}.json"))
        if sb_content:
            if _write_rule_output(SINGBOX_DIR / f"{name}.json", sb_content):
                print(f"    ✓ sing-box: {name}.json")
            else:
                print(f"    ✓ sing-box: {name}.json 无变化")
        else:
            print(f"    [WARN] {name} sing-box 转换为空，跳过")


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
        print("  sync-rules.txt 无 Module 条目")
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
            content, warnings = render_stash(module, target)
            if target == "BlockAdsBase.stoverride":
                mitm_lines = parse_surge_profile(REPO_ROOT / "Surge/Profile.conf")[3]
                content = apply_stash_ca(content, mitm_lines)
            for warning in warnings:
                print(f"  [WARN] {target}: {warning}")
        else:
            content = render_surge(module)
        output_dir = REPO_ROOT / "Surge" / "Module"
        if target.endswith(".stoverride"):
            output_dir /= "Stash"
        outputs[output_dir / target] = content
    prepared_loon.write_scripts()
    prepared_qx.write_scripts()
    for path, content in outputs.items():
        changed = write_if_changed(path, content)
        print(f"  {'✓' if changed else '·'} {path.relative_to(REPO_ROOT)} {'已更新' if changed else '无变化'}")
    # Only our exact generation marker establishes ownership. A third-party
    # 'fork from' comment also appears in hand-maintained modules.
    for path in sorted((REPO_ROOT / "Surge" / "Module").rglob("*")):
        if path.suffix not in (".sgmodule", ".stoverride") or path in outputs or not path.is_file() or path.is_symlink():
            continue
        if GENERATED_HEADER in path.read_text(encoding="utf-8").splitlines():
            path.unlink()
            print(f"  ✗ 删除 {path.relative_to(REPO_ROOT)}（已从 sync-rules.txt 移除或改名）")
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
    fetch_external_rules(rules, prefetched)

    # Step 1b: 拉取外部 sgmodule
    fetch_external_modules(rules, prefetched, prepared_qx=prepared_qx, prepared_loon=prepared_loon)

    # Step 2/3: Streaming 三层双向同步
    sync_streaming(prechecked=True)

    # Normalize both imported and handwritten CIDRs before deriving clients.
    normalize_local_surge_cidrs()

    # Step 4: Surge → QX / Clash / sing-box
    convert_all(rules)

    # Step 5: 清理
    cleanup_stale(rules)

    print(f"\n{'=' * 60}")
    print("  完成")
    print("=" * 60)


if __name__ == "__main__":
    main()
