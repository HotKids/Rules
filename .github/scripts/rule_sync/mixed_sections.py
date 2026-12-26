"""Render local-tag aggregates and map managed section edits back to the source text."""
from difflib import SequenceMatcher
import re


_HEADING = re.compile(r"^(# (?:> )?)([^># \t\r\n][^\r\n]*)", re.M)


# Keep membership reversible when the same domain belongs to two services.
# Only plain, identical rules are collapsed. Flags, comments and other rule
# types may carry distinct semantics and are left alone.
SHARED_DOMAIN = re.compile(r"^// @shared (DOMAIN(?:-SUFFIX)?) ([^\s,]+)(?=\r?$)", re.M)
_PLAIN_DOMAIN = re.compile(r"^(DOMAIN(?:-SUFFIX)?),([^\s,]+)(?=\r?$)", re.M)


def expand_shared(text):
    return SHARED_DOMAIN.sub(r"\1,\2", text) if "// @shared " in text else text


def deduplicate_domains(text, seen):
    def replace(match):
        if match[0] in seen:
            return f"// @shared {match[1]} {match[2]}"
        seen.add(match[0])
        return match[0]

    return _PLAIN_DOMAIN.sub(replace, expand_shared(text))


def _logical_body(lines):
    """Outer blank lines separate sections and belong to the containing file."""
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return "\n".join(lines[start:end])


def _line_edits(before, after):
    # Keep a common prefix/suffix anchored even when most lines repeat and
    # SequenceMatcher drops them as popular. Small edits then cost a linear scan.
    start, a_end, b_end = 0, len(before), len(after)
    while start < min(a_end, b_end) and before[start] == after[start]:
        start += 1
    while a_end > start and b_end > start and before[a_end - 1] == after[b_end - 1]:
        a_end -= 1
        b_end -= 1
    matcher = SequenceMatcher(None, before[start:a_end], after[start:b_end])
    for action, a, b, c, d in matcher.get_opcodes():
        if action != "equal":
            yield start + a, start + b, start + c, start + d


def _member_title(target, path):
    return "Google" if (target.stem, path.stem) == ("GenAI", "Gemini") else path.stem


def _forward_line(line, heading):
    if heading == "# > " and line.startswith("# > "):
        return "# >> " + line[4:]
    if line.startswith("# ") and not line.startswith("# >"):
        return "// " + line[2:]
    return line


def _source_line(line, previous, heading):
    # Both "// note" and "# note" appear as "// note" in the aggregate.
    # Retain the spelling of corresponding source comments on edits.
    if line.startswith("// ") and previous.startswith("# ") and not previous.startswith("# >"):
        return "# " + line[3:]
    if heading == "# > " and line.startswith("# >> ") and not previous.startswith("# >> "):
        return "# > " + line[5:]
    return line


class MixedSections:
    """One target's heading style and the identity of each section it gets from a child."""

    def __init__(self, target, original, sources, is_tag, boundary):
        self.target = target
        self.original = original
        self.sources = sources
        self.is_tag = is_tag
        self.boundary = boundary
        self.newline = "\r\n" if "\r\n" in original else "\n"
        _, local = self._local(original)
        names = {"# ": set(), "# > ": set()}
        for style, name in _HEADING.findall(local):
            names[style].add(name.strip())

        preferred = {path: _member_title(target, path) for path in sources}
        aliases = {path: self._source_title(text) for path, text in sources.items()}
        preferred_names, alias_names = set(preferred.values()), set(aliases.values())

        def score(style):
            return len(names[style] & preferred_names), len(names[style] & alias_names)

        plain, flat = "# ", "# > "
        if score(plain) == score(flat) == (0, 0):
            # A plain introduction can precede a flat '# >' layout.
            self.heading = plain if names[plain] and (not names[flat] or len(names[plain]) > 1) else flat
        else:
            self.heading = max((plain, flat), key=score)
        self.members = {}
        self.wrapped = {}
        for path, title in preferred.items():
            sole = self._sole_flat_title(sources[path]) if self.heading == flat else None
            if sole:
                # A member with a single '# >' section keeps that heading instead of
                # being wrapped as '# > file' / '# >> section'.
                if sole != title:
                    self.wrapped[title] = sole
                title = sole
            elif title not in names[self.heading] and aliases[path] in names[self.heading]:
                title = aliases[path]
            if title in self.members:
                raise ValueError(f"Multiple sources for {target.name} section {title}")
            self.members[title] = path
        self.titles = {path: title for title, path in self.members.items()}

    def _local(self, text):
        marker = re.escape(self.boundary)
        matches = list(re.finditer(r"^" + marker + r"(?:\r?\n|$)", text, re.M))
        if len(matches) > 1 or (text.startswith("### fork from ") and not matches):
            raise ValueError(f"Invalid local rules boundary in upstream target {self.target}")
        start = matches[0].end() if matches else 0
        return text[:start], text[start:]

    def _parts(self, text):
        prefix, local = self._local(text)
        parts = re.split(r"(^" + re.escape(self.heading) + r"[^># \t\r\n][^\r\n]*(?:\r?\n|$))",
                         local, flags=re.M)
        positions = {}
        for i in range(1, len(parts), 2):
            title = parts[i][len(self.heading):].strip()
            if title in self.wrapped and title not in self.members:
                # Read a section written before single-section members were flattened.
                body = parts[i + 1].splitlines(keepends=True)
                first = next((n for n, line in enumerate(body) if line.strip() and not self.is_tag(line)), None)
                title = self.wrapped[title]
                ending = parts[i][len(parts[i].rstrip("\r\n")):]
                parts[i] = self.heading + title + ending
                if first is not None and body[first].strip() == "# >> " + title:
                    del body[first]
                    parts[i + 1] = "".join(body)
            if title in self.members:
                if title in positions:
                    raise ValueError(f"Repeated section in {self.target}: {title}")
                positions[title] = i
        return prefix, parts, positions

    def _metadata(self, line):
        return self.is_tag(line) or line.strip() == self.boundary or line.startswith("### fork from ")

    def _sole_flat_title(self, text):
        headings = [match for line in text.splitlines()
                    if not self._metadata(line) and (match := _HEADING.match(line))]
        if len(headings) == 1 and headings[0][1] == "# > ":
            return headings[0][2].strip()
        return None

    def _source_title(self, text):
        for line in text.splitlines():
            if not self._metadata(line) and (match := _HEADING.match(line)):
                return match[2].strip()
        return ""

    def _visible(self, text, title):
        """Keep raw line indexes so reverse edits never have to recreate stripped tags."""
        visible = []
        seen_heading = False
        for index, line in enumerate(text.splitlines()):
            if self._metadata(line):
                continue
            if not seen_heading and (match := _HEADING.match(line)):
                seen_heading = True
                if match[2].strip() == title:
                    continue
            visible.append((index, _forward_line(expand_shared(line), self.heading)))
        return visible

    def _body(self, path, text):
        visible = [line for _, line in self._visible(text, self.titles[path])]
        if not any(s.strip() and not s.lstrip().startswith(("#", "//", ";")) for s in visible):
            raise ValueError(f"Empty aggregate source: {path}")
        return _logical_body(visible)

    def member_body(self, path, text=None):
        return self._body(path, self.sources[path] if text is None else text)

    def sections(self, text=None):
        """Read existing normalized bodies (None for absent), using the original ownership."""
        _, parts, positions = self._parts(self.original if text is None else text)
        result = dict.fromkeys(self.sources)
        for title, i in positions.items():
            result[self.members[title]] = _logical_body(
                [s for s in expand_shared(parts[i + 1]).splitlines() if not self.is_tag(s)])
        return result

    def render(self):
        prefix, parts, positions = self._parts(self.original)
        bodies = {title: self.member_body(path).replace("\n", self.newline)
                  for title, path in self.members.items()}
        seen = set()
        for title, i in positions.items():
            old = parts[i + 1]
            own_tags = [line for line in old.splitlines() if self.is_tag(line)]
            separator = re.search(r"(?:^[ \t]*\r?\n)*\Z", old, flags=re.M)[0]
            if not parts[i].endswith("\n"):
                parts[i] += self.newline
            parts[i + 1] = self.newline.join([*own_tags, deduplicate_domains(bodies[title], seen)]) + self.newline + separator

        result = prefix + "".join(parts)
        for title in sorted(bodies.keys() - positions.keys()):
            if result and not result.endswith(self.newline):
                result += self.newline
            if result and not result.endswith(self.newline * 2):
                result += self.newline
            result += self.heading + title + self.newline + deduplicate_domains(bodies[title], seen) + self.newline
        return result

    def restore(self, path, body, original=None):
        """Apply the visible edit to its original source, protecting hidden metadata and local boundaries."""
        if original is None:
            original = self.sources[path]
        if body == self.member_body(path, original):
            return original
        raw = original.splitlines(keepends=True)
        newline = "\r\n" if "\r\n" in original else "\n"
        visible = self._visible(original, self.titles[path])
        start, end = 0, len(visible)
        while start < end and not visible[start][1].strip():
            start += 1
        while end > start and not visible[end - 1][1].strip():
            end -= 1
        visible = visible[start:end]
        old_lines = [line for _, line in visible]
        new_lines = body.splitlines()
        # End insertions follow metadata (e.g. a LOCAL RULES boundary), before
        # trailing blank lines. Interior insertions likewise follow preceding tags.
        tail = len(raw)
        while tail and not raw[tail - 1].strip():
            tail -= 1
        inserts, replacements = {}, {}
        for a, b, c, d in _line_edits(old_lines, new_lines):
            common = min(b - a, d - c)
            for offset in range(b - a):
                index = visible[a + offset][0]
                previous = raw[index].rstrip("\r\n")
                if offset < common:
                    ending = raw[index][len(previous):] or newline
                    replacements[index] = _source_line(new_lines[c + offset], previous, self.heading) + ending
                else:
                    replacements[index] = ""
            if d - c > common:
                at = visible[b][0] if b < len(visible) else tail
                inserts[at] = [_source_line(line, "", self.heading) + newline for line in new_lines[c + common:d]]

        updated = []
        for i in range(len(raw) + 1):
            updated.extend(inserts.get(i, ()))
            if i < len(raw):
                line = replacements.get(i, raw[i])
                if line:
                    updated.append(line)
        # A last source line may have had no terminator before it acquired a successor.
        for i in range(len(updated) - 1):
            if not updated[i].endswith(("\r", "\n")):
                updated[i] += newline
        if updated and not original.endswith(("\r", "\n")):
            updated[-1] = updated[-1].rstrip("\r\n")
        result = "".join(updated)
        # The caller guards pure upstream mirrors using the sync manifest. A
        # local boundary protects the original prefix even without a provenance header.
        boundary = re.search(r"^" + re.escape(self.boundary) + r"(?:\r?\n|$)", original, re.M)
        if boundary and not result.startswith(original[:boundary.end()]):
            raise ValueError(f"Cannot write aggregate edits into the upstream-managed part of {path}")
        if self._body(path, result) != body:
            raise ValueError(f"Cannot preserve section structure while writing {self.target} to {path}")
        return result
