"""Read the rule snapshot preceding a generic aggregate edit."""
import hashlib
import io
import os
from pathlib import Path
import subprocess


def _git(root, *args, check=True, data=None):
    return subprocess.run(["git", *args], cwd=root, input=data, capture_output=True, check=check)


def _snapshot(root, directory, ref, current):
    """Reuse matching working text and batch-read the remaining historical blobs."""
    tree = _git(root, "ls-tree", "-rz", "--full-tree", ref, "--", directory.relative_to(root)).stdout
    paths = {}
    texts = {}
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        metadata, relative = entry.split(b"\t", 1)
        path = root / os.fsdecode(relative)
        if path.suffix != ".list":
            continue
        mode, kind, oid = metadata.split()
        if mode not in {b"100644", b"100755"} or kind != b"blob":
            raise ValueError(f"Unsupported historical rule file: {path.relative_to(root)}")
        paths[path] = oid
        if oid not in texts and path in current:
            raw = current[path].encode("utf-8")
            digest = hashlib.sha1() if len(oid) == 40 else hashlib.sha256()
            digest.update(f"blob {len(raw)}\0".encode("ascii"))
            digest.update(raw)
            if digest.hexdigest().encode("ascii") == oid:
                texts[oid] = current[path]

    missing = sorted(set(paths.values()) - texts.keys())
    if missing:
        output = _git(root, "cat-file", "--batch", data=b"\n".join(missing) + b"\n").stdout
        stream = io.BytesIO(output)
        for oid in missing:
            header = stream.readline().split()
            if len(header) != 3 or header[:2] != [oid, b"blob"]:
                raise ValueError("Missing historical rule blob")
            size = int(header[2])
            content = stream.read(size)
            if len(content) != size or stream.read(1) != b"\n":
                raise ValueError("Incomplete historical rule blob")
            texts[oid] = content.decode("utf-8")
    return {path: texts[oid] for path, oid in paths.items()}


def read_mixed_history(repo_root: Path, surge_dir: Path, current: dict[Path, str]) -> dict[Path, str] | None:
    """Return the pre-edit rule texts; None denotes an initial forward-only build.

    Push jobs check out current master. Comparing event.before against that tree
    includes later queued edits and never re-applies an intermediate event.after.
    Idle CI returns committed HEAD so callers can reject any still-divergent
    managed section before downloading upstream updates.
    """
    event = os.environ.get("SYNC_EVENT_NAME", "")
    before = os.environ.get("SYNC_BASE_SHA", "")
    after = os.environ.get("SYNC_EVENT_SHA", "")
    if not (repo_root / ".git").exists():
        return None

    head = _git(repo_root, "rev-parse", "--verify", "HEAD", check=False)
    if head.returncode and not event and not before:
        # New local checkout, before its first commit.
        return None
    head.check_returncode()
    head_sha = head.stdout.strip().decode("ascii")
    if event == "push" or before:
        if not before:
            raise ValueError("Push synchronization requires SYNC_BASE_SHA")
        if after:
            _git(repo_root, "merge-base", "--is-ancestor", after, head_sha)
        if before == "0" * len(head_sha):
            return None
        _git(repo_root, "merge-base", "--is-ancestor", before, after or head_sha)
        return _snapshot(repo_root, surge_dir, before, current)

    committed = _snapshot(repo_root, surge_dir, head_sha, current)
    if event or committed != current:
        return committed
    parents = _git(repo_root, "rev-list", "-1", "--parents", head_sha).stdout.split()
    if len(parents) < 2:
        return None
    return _snapshot(repo_root, surge_dir, parents[1].decode("ascii"), current)
