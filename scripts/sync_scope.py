"""Check the logical entries touched on both sides before Git combines their text."""

from pathlib import PurePosixPath
import unicodedata

import environment_scope
from entry_metadata import parse_frontmatter
from library_paths import ALL_LAYERS


def entry_key(path):
    """Case- and Unicode-normalized identity, stable when a topic changes layer."""
    p = PurePosixPath(path)
    return ("手记" if p.parts[0] == "user-managed" else "主题", unicodedata.normalize("NFC", p.stem).casefold())


def _binding(text, *, note=False):
    # Missing is compatible with old documents. An unparseable binding is not.
    if "\x00" in text or any(line.startswith("<<<<<<< ") for line in text.splitlines()):
        raise ValueError("文件编码或冲突标记异常")
    fields, _ = parse_frontmatter(text)
    owner = fields.get("environment_id", "")
    if "environment_id" in fields and not environment_scope.valid_id(owner):
        raise ValueError("环境编号无效")
    layer = fields.get("layer", "L2") if note else ""
    if note and layer not in ALL_LAYERS:
        raise ValueError("手记层级无效")
    return owner, layer


def check_resolution(local, remote, merged, *, shared, note=False):
    """Check all available inputs under the library lock, before moving either file."""
    owner, layer = _binding(local, note=note)
    if owner and (shared or not environment_scope.is_visible(owner)):
        raise ValueError("专属条目只能在原环境的个人库中处理冲突。")
    for text in (remote, merged):
        if text is not None and _binding(text, note=note) != (owner, layer):
            raise ValueError("冲突双方与合并结果的适用环境及手记层级必须一致。请先备份两份原文，"
                             "将不同范围的内容另存新名，恢复冲突时的原路径和版本后再处理。")


def _tree(git, rev, folders, is_conflict, pending=None):
    """Read tree metadata only. Load bodies lazily for keys that overlap."""
    files = {}
    for record in git("ls-tree", "-rz", rev, "--", *sorted(folders)).split(b"\0"):
        if not record:
            continue
        info, raw_path = record.split(b"\t", 1)
        mode, _, oid = info.split()
        files[raw_path.decode("utf-8")] = oid if mode in (b"100644", b"100755") else None

    # A pre-pull snapshot would otherwise advance HEAD before discovering a conflict.
    for path, source in (pending or {}).items():
        if source.is_file():
            files[path] = source
        else:
            files.pop(path, None)

    entries = {}
    for path, blob in files.items():
        p = PurePosixPath(path)
        if (len(p.parts) != 2 or p.parts[0] not in folders or p.suffix.lower() != ".md"
                or p.stem.casefold() == "readme" or is_conflict(p.name)):
            continue
        entries.setdefault(entry_key(p), {})[path] = blob
    return entries


def _read_entry(git, entries):
    if not entries:
        return None
    if len(entries) != 1:
        raise ValueError("同一条目存在多个路径")
    path, source = next(iter(entries.items()))
    if source is None:
        raise ValueError("不是普通文件")
    if isinstance(source, bytes):
        data = git("cat-file", "blob", source.decode("ascii"))
    else:
        data = source.read_bytes()
    return path, data.decode("utf-8")


def check_divergence(git, base, local, remote, folders, is_conflict, pending=None):
    """Permit ordinary text conflicts, index rebuilds and unrelated environment changes.

    A delete vs edit in the same layer and scope is handled by the existing
    conflict workflow. Never use this device's identity to filter synced files.
    """
    ancestor = _tree(git, base, folders, is_conflict)
    ours = _tree(git, local, folders, is_conflict, pending)
    theirs = _tree(git, remote, folders, is_conflict)
    for key in sorted(ancestor.keys() | ours.keys() | theirs.keys()):
        old, left, right = (tree.get(key, {}) for tree in (ancestor, ours, theirs))
        if left == old or right == old:
            continue
        try:
            # Pending changes are paths, committed versions are object ids.
            # Compare the actual bytes too, so restoring the base before retry works.
            before, ours_doc, theirs_doc = (_read_entry(git, entries) for entries in (old, left, right))
            if ours_doc == before:
                continue
            bindings = {_binding(item[1], note=key[0] == "手记")
                        for item in (before, ours_doc, theirs_doc) if item is not None}
            if ours_doc == theirs_doc:
                continue
            if len(old.keys() | left.keys() | right.keys()) > 1 or len({layer for _, layer in bindings}) > 1:
                raise ValueError("两端同时迁层、改名或使用了不同路径")
            if len(bindings) > 1:
                raise ValueError("适用环境不同或变更范围时另一端也在修改")
        except (ValueError, OSError) as exc:
            paths = "、".join(sorted(old.keys() | left.keys() | right.keys()))
            raise ValueError(f"{key[0]} {key[1]}（{paths}）无法自动合并，{exc}") from exc
