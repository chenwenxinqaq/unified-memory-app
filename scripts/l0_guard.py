"""Local review queue protecting L0 constraints against unapproved agent writes.

When an AI client calls ``memory_upsert`` for ``layer="L0"``, the proposed
constraint is staged here (outside the Git-tracked memory library) instead of
immediately overwriting ``constraints/``. A human reviews the diff in the
Desktop/Web console or via ``umem l0 approve`` before the rule takes effect.
"""

from contextlib import contextmanager
from datetime import datetime
import difflib
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets

import environment_scope
import entry_fields
from entry_metadata import INDEX_LAYER_RE, index_target, parse_frontmatter
from library_paths import _atomic_write_json, library_state_dir, lock_file, unlock_file

PROPOSAL_ID_RE = re.compile(r"^(l0-[0-9a-f]{16})-[0-9a-f]{16}$")


def l0_guard_enabled():
    """Return True unless the user explicitly disables L0 write protection."""
    raw = os.environ.get("UNIFIED_MEMORY_L0_GUARD", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def proposal_id_for_name(name):
    """Only the queue slot is stable. Each revision gets a fresh action ID."""
    digest = sha256(str(name).strip().casefold().encode("utf-8")).hexdigest()[:16]
    return f"l0-{digest}"


def queue_dir(root):
    root_path = Path(root).resolve()
    directory = (library_state_dir(root_path) / "l0-proposals").resolve()
    if directory.is_relative_to(root_path):
        raise ValueError("L0 待确认区需要配置在记忆库目录之外。")
    return directory


@contextmanager
def queue_lock(root):
    directory = queue_dir(root)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / ".lock").open("a") as handle:
        lock_file(handle.fileno())
        try:
            yield directory
        finally:
            unlock_file(handle.fileno())


def proposal_revision(item):
    payload = json.dumps({k: v for k, v in item.items() if k != "revision"}, sort_keys=True)
    return sha256(payload.encode("utf-8")).hexdigest()[:16]


def file_digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _index_digest(root, name, base_path):
    """Cover every row the engine removes or replaces, including duplicates."""
    targets = {f"constraints/{name}.md"}
    if base_path:
        targets.add(base_path)
    layer = ""
    rows = []
    has_l0 = False
    for line in (Path(root) / "MEMORY.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            match = INDEX_LAYER_RE.match(line)
            layer = match[1] if match else ""
            has_l0 |= layer == "L0"
        if index_target(line) in targets:
            rows.append((layer, line))
    if not has_l0:
        raise ValueError("MEMORY.md 缺少 L0 标题，请先修复索引。")
    return sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()


def check_proposal_index(root, proposal):
    # Leave legacy proposals readable and rejectable. Their original index
    # state cannot be reconstructed safely at review time.
    expected = proposal.get("base_index_digest")
    if not expected:
        raise ValueError("该 L0 提案缺少索引版本，请重新提议后复核。")
    if expected != _index_digest(root, proposal["name"], proposal["base_path"]):
        raise ValueError("该 L0 提案关联的索引行已变化，请重新提议后复核。")


def _now_iso():
    return datetime.now().astimezone().isoformat()


def _ensure_local_proposal(item):
    # Even a proposed global rule remains a draft in its capture environment.
    if "review_environment_id" in item:
        environment_scope.ensure_local({"environment_id": item["review_environment_id"]})
    environment_scope.ensure_local(item)
    if item.get("source_environment_id"):
        environment_scope.ensure_local({"environment_id": item["source_environment_id"]})


def stage_proposal(
    root,
    *,
    name,
    title,
    description,
    body,
    topic_type="feedback",
    action="create",
    client="",
    mode="replace",
    section="",
    base_updated_at="",
    base_path="",
    base_digest="",
    verified_at="",
    valid_until="",
    migrated_from=(),
    environment_id="",
    source_environment_id="",
    extras=None,
):
    """Persist or update one pending L0 constraint proposal in local state."""
    pid = proposal_id_for_name(name)
    now = _now_iso()
    with queue_lock(root) as directory:
        dest = directory / f"{pid}.json"
        created_at = now
        if dest.is_symlink():
            raise ValueError("待确认 L0 提案不能是符号链接。")
        if dest.is_file():
            existing = json.loads(dest.read_text(encoding="utf-8"))
            if not isinstance(existing, dict) or existing.get("name") != name:
                raise ValueError("已存在同名提案，请核对原文件名或另存。")
            _ensure_local_proposal(existing)
            created_at = existing.get("created_at") or now
        item = {
            "id": f"{pid}-{secrets.token_hex(8)}",
            "name": name,
            "layer": "L0",
            "target_path": f"constraints/{name}.md",
            "action": action,
            "title": title,
            "description": description,
            "body": body,
            "topic_type": topic_type or "feedback",
            "mode": mode or "replace",
            "section": section or "",
            "base_updated_at": base_updated_at or "",
            "base_path": base_path,
            "base_digest": base_digest,
            "base_index_digest": _index_digest(root, name, base_path),
            "review_environment_id": environment_scope.current_environment_id(),
            "source_environment_id": source_environment_id,
            "verified_at": verified_at or "",
            "valid_until": valid_until or "",
            "migrated_from": list(migrated_from or ()),
            "client": (client or "").strip() or "AI 客户端",
            "created_at": created_at,
            "updated_at": now,
        }
        item.update(entry_fields.preserved(extras or {}))
        if environment_id:
            item["environment_id"] = environment_id
        _ensure_local_proposal(item)
        item["revision"] = proposal_revision(item)
        _atomic_write_json(dest, item)
        return item


def list_proposals(root):
    """List all pending L0 proposals for a library, newest first."""
    directory = queue_dir(root)
    if not directory.is_dir():
        return []
    items = []
    for path in sorted(directory.glob("l0-*.json")):
        if path.is_symlink():
            continue
        try:
            items.append(_read_slot(path))
        except (OSError, ValueError):
            continue
    items.sort(key=lambda it: (it.get("updated_at") or "", it.get("id") or ""), reverse=True)
    return items


def count_proposals(root):
    return len(list_proposals(root))


def _read_slot(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("找不到对应的待确认 L0 提案，可能已处理。")
    try:
        item = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("待确认 L0 提案文件损坏。") from exc
    match = PROPOSAL_ID_RE.fullmatch(str(item.get("id", ""))) if isinstance(item, dict) else None
    if (not match or match[1] != path.stem or proposal_id_for_name(item.get("name")) != path.stem
            or item.get("revision") != proposal_revision(item)
            or not environment_scope.valid_id(item.get("review_environment_id"))
            or "base_path" not in item or "source_environment_id" not in item):
        raise ValueError("待确认 L0 提案版本过旧或已损坏，请重新提交。")
    _ensure_local_proposal(item)
    return item


def read_proposal(root, proposal_id):
    pid = str(proposal_id or "").strip()
    match = PROPOSAL_ID_RE.fullmatch(pid)
    if not match:
        raise ValueError("待确认 L0 提案编号无效，请重新提交。")
    item = _read_slot(queue_dir(root) / f"{match[1]}.json")
    if item["id"] != pid:
        raise ValueError("该 L0 提案内容已更新，请刷新后重新核对。")
    return item


def delete_proposal(root, proposal_id):
    with queue_lock(root) as directory:
        item = read_proposal(root, proposal_id)
        path = directory / f"{proposal_id_for_name(item['name'])}.json"
        path.unlink()
        return item


def proposal_diff(root, proposal):
    """Return a unified diff between the current live L0 entry (if any) and the proposal."""
    _ensure_local_proposal(proposal)
    check_proposal_index(root, proposal)
    target_rel = proposal.get("target_path") or f"constraints/{proposal['name']}.md"
    source_rel = proposal.get("base_path") or target_rel
    live_path = Path(root).resolve() / source_rel
    if not live_path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("提案关联路径超出当前记忆库。")
    before_lines = []
    if live_path.is_file() and not live_path.is_symlink():
        try:
            text = live_path.read_text(encoding="utf-8", errors="replace")
            meta, _ = parse_frontmatter(text)
            if environment_scope.is_visible(meta.get("environment_id", "")):
                before_lines = text.splitlines()
        except OSError:
            before_lines = []
    after_body = (proposal.get("body") or "").strip()
    if not after_body.startswith("# "):
        after_body = f"# {proposal.get('title') or proposal['name']}\n\n{after_body}"
    after_preview = [
        f"title: {proposal.get('title') or proposal['name']}",
        f"description: {proposal.get('description') or ''}",
        f"type: {proposal.get('topic_type') or 'feedback'}",
    ]
    after_preview.extend(f"{key}: {json.dumps(value, ensure_ascii=False)}"
                         for key, value in entry_fields.preserved(proposal).items())
    if proposal.get("verified_at"):
        after_preview.append(f"verified_at: {proposal['verified_at']}")
    if proposal.get("valid_until"):
        after_preview.append(f"valid_until: {proposal['valid_until']}")
    if proposal.get("environment_id"):
        after_preview.append(f"environment_id: {proposal['environment_id']}")
    scope = f"本环境 {proposal['environment_id']}" if proposal.get("environment_id") else "通用，所有环境"
    after_lines = ["---", *after_preview, "---", "", *after_body.splitlines()]
    diff = list(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=f"当前生效 ({source_rel})" if before_lines else "（新建约束）",
            tofile=f"提议生效 ({target_rel} · {scope})",
            lineterm="",
            n=3,
        )
    )
    return "\n".join(diff)
