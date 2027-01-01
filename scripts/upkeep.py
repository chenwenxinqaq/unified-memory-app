"""Sleep-time upkeep / Morning Note generator and one-click applier.

Combines ``memory_lint`` consolidation checks with recent ``audit_log`` read/write
activity to propose concrete, reversible cleanup actions:
  - merge duplicate entries on the same topic (and archive the older copy)
  - archive stale or expired snapshots that are no longer being read
  - compact oversized entries with a reviewable unified diff (full copy backed up)
  - rebuild drifted MEMORY.md indexes

Every apply action goes through ``MemoryStore`` so trash backups, locks, and Git
sync behave identically to manual edits. Dismissed suggestions are persisted in
local per-library state outside the Git-tracked memory directory.
"""

from copy import deepcopy
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime
import difflib
from hashlib import sha256
import json
from pathlib import Path
import re
from threading import RLock

import audit_log
import environment_scope
import sync_git
from library_paths import ALL_LAYERS, _atomic_write_json, library_state_dir, lock_file, mount_identity, unlock_file
import memory_lint

HEADING_H2_RE = re.compile(r"^##\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _state_dir(root):
    root_path = Path(root).resolve()
    directory = (library_state_dir(root_path) / "upkeep").resolve()
    if directory.is_relative_to(root_path):
        raise ValueError("整理日报状态目录必须位于记忆库目录之外。")
    return directory


@contextmanager
def _state_lock(root):
    directory = _state_dir(root)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / ".lock").open("a") as handle:
        lock_file(handle.fileno())
        try:
            yield directory
        finally:
            unlock_file(handle.fileno())


def _load_dismissed(root):
    path = _state_dir(root) / "dismissed.json"
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def dismiss_suggestion(root, suggestion_id, fingerprint=""):
    """Hide one upkeep suggestion until its underlying files change."""
    sid = str(suggestion_id or "").strip()
    if not sid:
        raise ValueError("建议编号不能为空。")
    with _state_lock(root) as directory:
        data = _load_dismissed(root)
        data[sid] = {
            "dismissed_at": datetime.now().astimezone().isoformat(),
            "fingerprint": str(fingerprint or ""),
        }
        _atomic_write_json(directory / "dismissed.json", data)
    return {"dismissed": sid}


def reset_dismissed(root, suggestion_id=""):
    """Clear one or all dismissed upkeep suggestions."""
    sid = str(suggestion_id or "").strip()
    with _state_lock(root) as directory:
        path = directory / "dismissed.json"
        if not sid:
            path.unlink(missing_ok=True)
            return {"cleared": "all"}
        data = _load_dismissed(root)
        data.pop(sid, None)
        _atomic_write_json(path, data)
        return {"cleared": sid}


def _suggestion_id(kind, *parts):
    digest = sha256("\0".join([kind, *(str(p) for p in parts)]).encode("utf-8")).hexdigest()[:12]
    return f"upkeep-{kind}-{digest}"


def _fingerprint(*parts):
    return sha256("\0".join(str(p or "") for p in parts).encode("utf-8")).hexdigest()[:16]


def _strip_leading_h1(body):
    lines = (body or "").strip().splitlines()
    if lines and lines[0].startswith("# "):
        rest = lines[1:]
        while rest and not rest[0].strip():
            rest.pop(0)
        return "\n".join(rest)
    return (body or "").strip()


def _unified_diff(before_text, after_text, from_label, to_label):
    return "\n".join(
        difflib.unified_diff(
            (before_text or "").splitlines(),
            (after_text or "").splitlines(),
            fromfile=from_label,
            tofile=to_label,
            lineterm="",
            n=2,
        )
    )


def _split_h2_blocks(body):
    """Split Markdown body into ``(preamble, [(heading, block_lines), ...])``, ignoring fenced blocks."""
    lines = (body or "").splitlines()
    preamble = []
    sections = []
    cur_heading = None
    cur_lines = []
    in_fence = False
    fence_char = ""
    for line in lines:
        fm = FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
        if not in_fence:
            hm = HEADING_H2_RE.match(line)
            if hm:
                if cur_heading is not None:
                    sections.append((cur_heading, cur_lines))
                cur_heading = hm.group(1).strip()
                cur_lines = [line]
                continue
        if cur_heading is None:
            preamble.append(line)
        else:
            cur_lines.append(line)
    if cur_heading is not None:
        sections.append((cur_heading, cur_lines))
    return preamble, sections


def _summarize_section(heading, block_lines, max_lines=3, max_chars=280):
    """Condense one long older H2 section to a compact digest while keeping key takeaways."""
    body_lines = block_lines[1:]
    picked = []
    total = 0
    in_fence = False
    for raw in body_lines:
        if FENCE_RE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line = raw.strip()
        if not line:
            continue
        if len(line) > 160:
            line = line[:159].rstrip() + "…"
        picked.append(line if line.startswith(("-", "*", ">", "1.", "2.", "3.")) else f"- {line}")
        total += len(line)
        if len(picked) >= max_lines or total >= max_chars:
            break
    omitted = max(0, len(body_lines) - len(picked))
    summary_lines = [f"## {heading}"]
    if picked:
        summary_lines.extend(picked)
    if omitted:
        summary_lines.append(f"> （已精简 {omitted} 行细节；完整原文保存在本机历史版本中，可随时对比或恢复）")
    return "\n".join(summary_lines)


def _compact_long_body(entry):
    """Produce a deterministic compacted version of an oversized entry, or '' if not shrinkable."""
    body = (entry.get("body") or "").strip()
    if len(body) <= memory_lint.LONG_CHARS:
        return ""
    preamble, sections = _split_h2_blocks(body)
    if len(sections) >= 3:
        # Keep the preamble (capped) + last 2 sections intact; condense earlier long sections.
        keep_tail = 2
        out_parts = []
        pre_text = "\n".join(preamble).strip()
        if pre_text:
            out_parts.append(pre_text)
        for idx, (heading, block_lines) in enumerate(sections):
            block_text = "\n".join(block_lines).strip()
            if idx >= len(sections) - keep_tail or len(block_text) <= 450:
                out_parts.append(block_text)
            else:
                out_parts.append(_summarize_section(heading, block_lines))
        compacted = "\n\n".join(part for part in out_parts if part).strip()
    else:
        # Single long block: keep heading/intro + first 18 non-empty lines + last 10 non-empty lines.
        lines = body.splitlines()
        if len(lines) < 35:
            return ""
        head = lines[:18]
        tail = lines[-10:]
        skipped = len(lines) - len(head) - len(tail)
        compacted = "\n".join(
            head
            + ["", f"> （已精简中间 {skipped} 行过程记录；完整原文已保存在本机历史版本中）", ""]
            + tail
        ).strip()

    saved = len(body) - len(compacted)
    if saved < 500 or saved < len(body) * 0.2:
        return ""
    return compacted


def _build_merged_body(keep_entry, src_entry):
    """Fold ``src_entry`` into ``keep_entry`` while preserving full attribution."""
    keep_body = (keep_entry.get("body") or "").strip()
    src_content = _strip_leading_h1(src_entry.get("body") or "")
    src_title = src_entry.get("title") or src_entry["name"]
    src_date = (src_entry.get("updated_at") or "")[:10] or "日期未知"
    header = f"## 合并自：{src_title}（{src_entry['path']}，更新于 {src_date}）"
    return f"{keep_body}\n\n{header}\n\n{src_content}".strip()


def _merge_diff(keep, source, merged):
    return _unified_diff((keep.get("body") or "").strip(), merged,
                         f"当前 {keep['path']}", f"合并后 {keep['path']}（并归档 {source['path']}）")


def _trim_diff(ref, before, after):
    return _unified_diff(before, after,
                         f"当前 {ref} ({len(before)} 字 / ~{audit_log.estimate_tokens(before)} tokens)",
                         f"精简后 {ref} ({len(after)} 字 / ~{audit_log.estimate_tokens(after)} tokens)")


def _describe_merge_terms(item, keep, source):
    if not any(entry.get(key) for entry in (keep, source) for key in ("aliases", "keywords")):
        return
    import entry_fields

    # Restrict input to the field names understood by the merge validator.
    def terms(entry):
        return {k: entry[k] for k in ("aliases", "keywords") if entry.get(k)}

    try:
        merged = entry_fields.merged_terms(terms(keep), terms(source))
    except ValueError as exc:
        item["can_apply"] = False
        item["merge_note"] = str(exc)
        return
    item["_facts"] = {"terms": merged}
    item["merge_note"] = "合并后" + "，".join(
        label + "为 " + "、".join(merged[key]) for key, label in (("aliases", "别名"), ("keywords", "关键词"))
        if merged.get(key)) + "。"


def _entry_version(ref, rows, raw):
    digest = sha256(raw).hexdigest() if raw is not None else ""
    return _fingerprint(ref, digest, rows.get(ref))


def _recent_read_counts(audit_home=None, days=7, *, library_id="personal", entries=None):
    counts = {}
    now = datetime.now().timestamp()
    start = now - days * 86400
    events = audit_log.read_events(since=start, home=audit_home)
    environment = environment_scope.current_environment_id()
    for ev in events:
        if (not isinstance(ev, dict) or ev.get("source") != "mcp" or ev.get("ok") is not True
                or ev.get("tool") != "memory_read" or ev.get("environment_id") != environment
                or not audit_log.canonical_known_client(ev.get("client"))
                or type(ev.get("t")) not in (int, float) or not start <= ev["t"] <= now):
            continue
        refs = ev.get("refs") if isinstance(ev.get("refs"), list) else []
        layers = ev.get("ref_layers")
        seen = set()
        for pos, ref in enumerate(([ev["ref"]] if ev.get("ref") else []) + refs):
            if not isinstance(ref, str) or audit_log._ref_library(ev, ref) != library_id:
                continue
            path = ref.split(":", 1)[-1]
            if entries is not None:
                entry = entries.get(path)
                if not entry or ev["t"] + 0.001 < (entry.get("created_epoch") or 0):
                    continue
                if isinstance(layers, list) and pos < len(layers) and layers[pos] and layers[pos] != entry["layer"]:
                    continue
            seen.add(path)
        for path in seen:
            counts[path] = counts.get(path, 0) + 1
    return counts


def build_morning_note(store, *, stale_days=memory_lint.STALE_DAYS, audit_days=7, include_dismissed=False,
                       audit_home=None, detail_id=None):
    """None generates the full CLI report, an ID one draft, and "" only summaries."""
    entries, index = store.inspection_entries()
    entry_map = {e["path"]: e for e in entries}
    findings = memory_lint.lint_entries(entries, index=index, stale_days=stale_days, check_duplicates=False)
    read_counts = _recent_read_counts(audit_home=audit_home, days=audit_days,
                                      library_id=store.library_id, entries=entry_map)
    rows = store.parse_index()
    digests = {}

    def version(ref):
        # Include raw metadata (even unknown fields), body, owner and the
        # relevant index row. Unrelated edits need not invalidate the queue.
        if ref not in digests:
            path = store._entry_path(ref)
            digests[ref] = _entry_version(ref, rows, path.read_bytes() if path.is_file() else None)
        return digests[ref]

    def fingerprint(sid, *paths):
        return _fingerprint(sid, *(version(ref) for ref in paths))
    dismissed_map = _load_dismissed(store.root)

    raw_suggestions = []

    def editable(entry):
        # Never use an index typo to modify a constraint or an archived file.
        layers = {"L1": "methods", "L2": "preferences", "L3": "projects"}
        return (entry and entry.get("source") == "index" and entry.get("layer") in layers
                and Path(entry["path"]).parent.as_posix() == layers[entry["layer"]])

    # 1. Duplicate topic merge proposals
    for a_entry, b_entry, overlap in memory_lint.find_duplicate_pairs(entries):
        if not (editable(a_entry) and editable(b_entry)):
            continue
        if a_entry.get("environment_id", "") != b_entry.get("environment_id", ""):
            continue
        if "L4" not in store.allowed_layers:
            continue
        # Keep the more recently updated (tie-break: longer body) entry as primary.
        a_key = (a_entry.get("updated_epoch") or 0, len(a_entry.get("body") or ""))
        b_key = (b_entry.get("updated_epoch") or 0, len(b_entry.get("body") or ""))
        keep, src = (a_entry, b_entry) if a_key >= b_key else (b_entry, a_entry)
        sid = _suggestion_id("merge", keep["path"], src["path"])
        merged_body = diff = ""
        if detail_id in (None, sid):
            merged_body = _build_merged_body(keep, src)
            diff = _merge_diff(keep, src, merged_body)
        fp = fingerprint(sid, keep["path"], src["path"], f"archive/{Path(src['path']).name}")
        raw_suggestions.append(
            {
                "id": sid,
                "kind": "merge_duplicate",
                "severity": "warning",
                "title": f"合并重复主题：「{src.get('title') or src['name']}」→「{keep.get('title') or keep['name']}」",
                "reason": (
                    f"两篇条目主题重合度 {overlap:.0%}；保留更新较近的 {keep['path']}，"
                    f"将 {src['path']} 的内容并入新小节后归档至 L4。"
                ),
                "target_path": keep["path"],
                "target_name": keep["name"],
                "target_layer": keep["layer"],
                "secondary_path": src["path"],
                "secondary_name": src["name"],
                "overlap": round(overlap, 3),
                "reads_recent": read_counts.get(keep["path"], 0) + read_counts.get(src["path"], 0),
                "fingerprint": fp,
                "diff": diff,
                "can_apply": store.mode == "rw",
                "_merged_body": merged_body,
                "_target_version": keep.get("updated_at"),
                "_source_version": src.get("updated_at"),
            }
        )

    # 2. Stale / expired snapshot archive proposals
    archived_candidates = {}
    for finding in findings:
        if finding["check"] not in {"stale-snapshot", "expired-entry"}:
            continue
        ref = finding["ref"]
        entry = entry_map.get(ref)
        if not editable(entry):
            continue
        if "L4" not in store.allowed_layers:
            continue
        existing = archived_candidates.get(ref)
        if existing is None:
            archived_candidates[ref] = (entry, [finding])
        else:
            existing[1].append(finding)

    for ref, (entry, reasons) in sorted(archived_candidates.items()):
        reads = read_counts.get(ref, 0)
        read_note = f"近 {audit_days} 天未被 AI 读取" if reads == 0 else f"近 {audit_days} 天被读取 {reads} 次（建议先核实再归档）"
        detail_text = "；".join(r["detail"] for r in reasons)
        sid = _suggestion_id("archive", ref)
        fp = fingerprint(sid, ref, f"archive/{Path(ref).name}")
        raw_suggestions.append(
            {
                "id": sid,
                "kind": "archive_stale",
                "severity": "warning",
                "title": f"归档过期/陈旧快照：「{entry.get('title') or entry['name']}」",
                "reason": f"{detail_text}。{read_note}。应用后移入 archive/（L4）并保留历史快照身份。",
                "target_path": ref,
                "target_name": entry["name"],
                "target_layer": entry["layer"],
                "secondary_path": f"archive/{entry['name']}.md",
                "reads_recent": reads,
                "_facts": {"days": audit_days,
                           "expired": entry.get("valid_until") if any(r["check"] == "expired-entry" for r in reasons) else "",
                           "stale": stale_days if any(r["check"] == "stale-snapshot" for r in reasons) else 0,
                           "updated": entry.get("updated_at", "")},
                "fingerprint": fp,
                "diff": "",
                "can_apply": store.mode == "rw",
                "_target_version": entry.get("updated_at"),
            }
        )

    # 3. Oversized entry compaction proposals with unified diff
    for finding in findings:
        if finding["check"] != "oversized":
            continue
        ref = finding["ref"]
        entry = entry_map.get(ref)
        if not editable(entry):
            continue
        compacted = _compact_long_body(entry)
        if not compacted:
            continue
        before_body = (entry.get("body") or "").strip()
        before_chars = len(before_body)
        after_chars = len(compacted)
        saved_chars = before_chars - after_chars
        before_tok = audit_log.estimate_tokens(before_body)
        after_tok = audit_log.estimate_tokens(compacted)
        sid = _suggestion_id("trim", ref)
        diff = _trim_diff(ref, before_body, compacted) if detail_id in (None, sid) else ""
        fp = fingerprint(sid, ref)
        raw_suggestions.append(
            {
                "id": sid,
                "kind": "trim_oversized",
                "severity": "info",
                "title": f"精简超长条目：「{entry.get('title') or entry['name']}」（省 {saved_chars:,} 字）",
                "reason": (
                    f"当前正文 {before_chars:,} 字（约 {before_tok:,} tokens），"
                    f"精简后 {after_chars:,} 字（约 {after_tok:,} tokens）。完整原文会自动备份到本地历史版本。"
                ),
                "target_path": ref,
                "target_name": entry["name"],
                "target_layer": entry["layer"],
                "_facts": {"before_tokens": before_tok, "after_tokens": after_tok},
                "before_chars": before_chars,
                "after_chars": after_chars,
                "saved_chars": saved_chars,
                "reads_recent": read_counts.get(ref, 0),
                "fingerprint": fp,
                "diff": diff,
                "can_apply": store.mode == "rw",
                "_compacted_body": compacted,
                "_target_version": entry.get("updated_at"),
            }
        )

    # 4. Index drift fix
    index_issues = [f for f in findings if f["check"] in {"index-missing", "index-orphan"}]
    if index_issues:
        refs = sorted({f["ref"] for f in index_issues})
        sid = _suggestion_id("index", "MEMORY.md")
        index_hash = sha256(store.index_path.read_bytes()).hexdigest() if store.index_path.exists() else ""
        fp = _fingerprint(sid, index_hash, *refs, *(version(ref) for ref in sorted(entry_map)
                                                    if entry_map[ref]["source"] == "index"))
        raw_suggestions.append(
            {
                "id": sid,
                "kind": "rebuild_index",
                "severity": "warning",
                "title": f"修复 MEMORY.md 索引漂移（{len(index_issues)} 处）",
                "reason": "检测到磁盘条目与 MEMORY.md 索引不一致（" + "、".join(refs[:4]) + ("…" if len(refs) > 4 else "") + "）。",
                "target_path": "MEMORY.md",
                "_facts": {"issues": len(index_issues), "refs": refs[:4], "more": len(refs) > 4},
                "fingerprint": fp,
                "diff": "",
                "can_apply": store.mode == "rw" and set(store.allowed_layers) == set(ALL_LAYERS),
            }
        )

    suggestions = []
    dismissed_count = 0
    for item in raw_suggestions:
        target = entry_map.get(item["target_path"], {})
        owner = target.get("environment_id")
        if target:
            item["target_title"] = target.get("title", "")
        if item["kind"] == "merge_duplicate":
            source = entry_map[item["secondary_path"]]
            item["secondary_title"] = source.get("title", "")
            _describe_merge_terms(item, target, source)
        if owner:
            item["environment_id"] = owner
        rec = dismissed_map.get(item["id"])
        is_dismissed = bool(rec and (not rec.get("fingerprint") or rec.get("fingerprint") == item["fingerprint"]))
        item["dismissed"] = is_dismissed
        if is_dismissed:
            dismissed_count += 1
            if not include_dismissed:
                continue
        suggestions.append(item)

    counts_by_kind = {}
    for item in suggestions:
        counts_by_kind[item["kind"]] = counts_by_kind.get(item["kind"], 0) + 1

    try:
        audit_summary = (audit_log.summarize(home=audit_home, environment_id=environment_scope.current_environment_id())
                         if detail_id is None else {})
    except Exception:
        audit_summary = {}

    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "library": store.library_id,
        "entries_count": len(entries),
        "stale_days": stale_days,
        "pending_l0_count": len(store.list_l0_proposals()) if detail_id is None else 0,
        "recent_reads_7d": sum(d.get("reads", 0) for d in audit_summary.get("daily") or []),
        "recent_writes_7d": sum(d.get("writes", 0) for d in audit_summary.get("daily") or []),
        "dismissed_count": dismissed_count,
        "counts_by_kind": counts_by_kind,
        "suggestions": [
            {k: v for k, v in item.items() if not k.startswith("_")}
            for item in suggestions
        ],
        "_internal": {item["id"]: item for item in raw_suggestions},
    }


def public_morning_note(store, *, include_facts=False, **kwargs):
    """Return the JSON-serializable Morning Note without internal draft fields."""
    note = build_morning_note(store, **kwargs)
    # Keep the CLI output unchanged. Only UI clients need typed evidence for
    # localized reasons. Never copy internal drafts, versions or file bodies.
    internal = note.pop("_internal", {})
    if include_facts:
        for row in note["suggestions"]:
            row["facts"] = internal[row["id"]].get("_facts", {})
    return note


# Retain only public rows. The cache is intentionally not used for writes.
_SUMMARIES = OrderedDict()
_SUMMARY_LOCK = RLock()


def _mtime(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino
    except FileNotFoundError:
        return None


def _cache_key(store, audit_home):
    return (store.library_id, store.role, store.mode, str(store.root), mount_identity(store.root),
            tuple(sorted(store.allowed_layers)), store.allow_user_managed, str(audit_home or ""),
            environment_scope.current_environment_id(), datetime.now().date(),
            _mtime(store.index_path), _mtime(_state_dir(store.root) / "dismissed.json"),
            _mtime(audit_log.audit_path(home=audit_home)),
            tuple(_mtime(store.root / folder) for folder in sorted(sync_git.SYNC_ENTRY_DIRS)))


def suggestion_summaries(store, *, audit_home=None):
    """Cheap repeated list reads, partitioned by mount, environment and local day."""
    key = _cache_key(store, audit_home)
    with _SUMMARY_LOCK:
        if key not in _SUMMARIES:
            rows = public_morning_note(store, audit_home=audit_home, detail_id="", include_facts=True)["suggestions"]
            if key != _cache_key(store, audit_home):
                raise ValueError("整理期间记忆库已变化，请刷新后重试。")
            _SUMMARIES[key] = [{k: v for k, v in row.items() if k != "diff"} for row in rows]
            if len(_SUMMARIES) > 8:
                _SUMMARIES.popitem(last=False)
        _SUMMARIES.move_to_end(key)
        return deepcopy(_SUMMARIES[key])


def _current_suggestion(store, suggestion_id, *, expected_fingerprint="", stale_days=memory_lint.STALE_DAYS,
                        audit_home=None):
    sid = str(suggestion_id or "").strip()
    if not sid:
        raise ValueError("请刷新后重新选择整理建议。")
    note = build_morning_note(store, stale_days=stale_days, audit_home=audit_home, detail_id=sid)
    item = note["_internal"].get(sid)
    if not item or item["dismissed"]:
        raise ValueError("找不到对应的整理建议，可能已处理或条目已变化。")
    if expected_fingerprint and expected_fingerprint != item["fingerprint"]:
        raise ValueError("目标条目在此期间已被修改，请刷新整理日报后重新确认。")
    return item


def suggestion_detail(store, suggestion_id, *, audit_home=None):
    """Only load and diff the selected files. Commits always re-run the full check."""
    import unimem_engine as engine

    key = _cache_key(store, audit_home)
    rows = suggestion_summaries(store, audit_home=audit_home)
    item = next((row for row in rows if row["id"] == suggestion_id), None)
    if item is None:
        raise ValueError("该整理建议已变化，请刷新后重试。")
    if item["kind"] == "rebuild_index":
        return item

    index = store.parse_index()
    versions = []

    def read(ref, *, destination=False):
        path = store._entry_path(ref)
        raw = path.read_bytes() if path.is_file() else None
        versions.append(_entry_version(ref, index, raw))
        if destination:
            return
        if raw is None:
            raise ValueError("整理目标已变化，请刷新后重试。")
        meta, body = engine.parse_frontmatter(raw.decode("utf-8"))
        store._check_owner(meta)
        return {"path": ref, "title": meta.get("title") or engine.extract_title(body, path.stem),
                "updated_at": engine.file_timestamps(path, meta)[1], "name": path.stem, "body": body}

    target = read(item["target_path"])
    if item["kind"] == "merge_duplicate":
        source = read(item["secondary_path"])
        read(f"archive/{Path(source['path']).name}", destination=True)
        item["diff"] = _merge_diff(target, source, _build_merged_body(target, source))
    elif item["kind"] == "trim_oversized":
        item["diff"] = _trim_diff(target["path"], target["body"].strip(), _compact_long_body(target))
    elif item["kind"] == "archive_stale":
        read(f"archive/{Path(target['path']).name}", destination=True)
    if _fingerprint(item["id"], *versions) != item["fingerprint"] or key != _cache_key(store, audit_home):
        with _SUMMARY_LOCK:
            _SUMMARIES.pop(key, None)
        raise ValueError("整理目标已变化，请刷新后重试。")
    return item


def _validate_locked(store, item):
    if store.mode != "rw":
        raise ValueError("该记忆库为只读挂载。")
    if item["kind"] == "rebuild_index":
        if not item["can_apply"] or sync_git.find_conflict_files(store.root):
            raise ValueError("重建索引需完整的分层权限，请先处理同步冲突。")
        return
    sync_git.ensure_no_pending_conflict(store.root, item["target_path"])
    if item["kind"] == "merge_duplicate":
        sync_git.ensure_no_pending_conflict(store.root, item["secondary_path"])


def dismiss_reviewed(store, suggestion_id, *, expected_fingerprint, audit_home=None,
                     stale_days=memory_lint.STALE_DAYS):
    """UI dismissals refer only to the reviewed, still pending revision."""
    if not expected_fingerprint:
        raise ValueError("整理建议缺少版本，请刷新重试。")
    with store.write_lock():
        item = _current_suggestion(store, suggestion_id, expected_fingerprint=expected_fingerprint,
                                   stale_days=stale_days, audit_home=audit_home)
        if store.mode != "rw":
            raise ValueError("该记忆库为只读挂载。")
        if item["kind"] != "rebuild_index":
            _validate_locked(store, item)
        return dismiss_suggestion(store.root, item["id"], item["fingerprint"])


def apply_suggestion(store, suggestion_id, *, expected_fingerprint="", stale_days=memory_lint.STALE_DAYS, audit_home=None):
    """Apply one Morning Note suggestion safely through ``MemoryStore``."""
    result = _apply(store, suggestion_id, expected_fingerprint, stale_days, audit_home)
    audit_log.record({"source": store.audit_source or "manager", "tool": "upkeep", "ok": True,
                      "library": store.library_id, "suggestion_id": result["applied"], "kind": result["kind"],
                      "environment_id": environment_scope.current_environment_id(),
                      "ref": store._entry_ref(result["path"])}, home=audit_home)
    return result


def _apply(store, suggestion_id, expected_fingerprint, stale_days, audit_home):
    if store.mode == "ro":
        raise ValueError(f"Library '{store.library_id}' is read-only.")
    item = _current_suggestion(store, suggestion_id, expected_fingerprint=expected_fingerprint,
                               stale_days=stale_days, audit_home=audit_home)

    def recheck():
        # Recompute inside the engine's existing write lock, not a second
        # non-reentrant lock. This also catches same-second external edits.
        current = _current_suggestion(store, suggestion_id, expected_fingerprint=item["fingerprint"],
                                      stale_days=stale_days, audit_home=audit_home)
        _validate_locked(store, current)
        for field in ("_merged_body", "_compacted_body"):
            if current.get(field) != item.get(field):
                raise ValueError("整理内容已变化，请刷新后再确认。")

    kind = item["kind"]
    owner = item.get("environment_id", "")
    if kind == "merge_duplicate":
        updated, archived = store.merge_and_archive(
            item["target_path"], item["secondary_path"], item["target_layer"], item["_merged_body"],
            keep_version=item["_target_version"], source_version=item["_source_version"],
            expected_owner=owner, _before_mutation=recheck,
        )
        return {
            "applied": item["id"],
            "kind": kind,
            "path": updated["path"],
            "archived_path": archived.get("to") or archived.get("path"),
        }
    if kind == "archive_stale":
        archived = store.archive_entry(orig_rel=item["target_path"], expected_updated_at=item["_target_version"],
                                       _expected_owner=owner, _before_mutation=recheck)
        return {
            "applied": item["id"],
            "kind": kind,
            "path": archived.get("to") or archived.get("path"),
            "from_path": item["target_path"],
        }
    if kind == "trim_oversized":
        updated = store.upsert_entry(
            layer=item["target_layer"],
            name=Path(item["target_path"]).stem,
            body=item["_compacted_body"],
            mode="replace",
            expected_updated_at=item["_target_version"],
            scope="local" if owner else "global",
            _expected_owner=owner, _before_mutation=recheck, _writer="upkeep",
        )
        return {
            "applied": item["id"],
            "kind": kind,
            "path": updated["path"],
            "saved_chars": item.get("saved_chars", 0),
            "backup": (updated.get("previous") or {}).get("backup", ""),
        }
    if kind == "rebuild_index":
        with store.write_lock():
            recheck()
            rebuilt = sync_git.rebuild_index(store.root, lock=False)
        return {
            "applied": item["id"],
            "kind": kind,
            "path": "MEMORY.md",
            "indexed_topics": rebuilt.get("indexed_topics", 0),
        }
    raise ValueError(f"不支持的整理建议类型：{kind}")
