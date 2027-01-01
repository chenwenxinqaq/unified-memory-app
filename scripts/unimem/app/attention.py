"""Map visible, independently actionable requests into a single library queue."""
from dataclasses import dataclass
from datetime import datetime

import environment_scope
import upkeep

SCOPE_CONTRACT_VERSION = 1


@dataclass(frozen=True)
class Task:
    kind: str
    id: str
    library: str
    title: str
    reasons: str
    target: str = ""
    version: str = ""
    environment_id: str = ""
    layer: str = ""
    updated: float = 0
    expired: bool = False
    permitted_actions: tuple = ()
    details: dict = None

    def visible(self, filters, current, now):
        if (filters.lens != "attention" or filters.status != "active" or filters.source == "user"
                or filters.env == "other" or filters.layer and filters.layer != self.layer):
            return False
        if not self.layer and (filters.env or filters.source == "index"):
            return False
        if filters.env == "local" and self.environment_id != current:
            return False
        if filters.env == "global" and self.environment_id:
            return False
        if filters.window == "7d" and self.updated < now - 7 * 86400:
            return False
        if filters.window == "expired" and not self.expired:
            return False
        return filters.q.casefold() in (self.title + " " + self.reasons).casefold()

    def snapshot(self):
        return {"kind": self.kind, "id": self.id, "title": self.title, **(self.details or {})}


def _epoch(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0


def collect(key, library, health, items, signals, *, agent_home=None):
    """No generated diff, unreviewed text, or contribution from a second library."""
    tasks, merged = {}, {}
    incomplete = False
    current = environment_scope.current_environment_id()
    by_path = {i.path: i for i in items if hasattr(i, "path")}
    if key == "primary" and library.role == "personal" and "L0" in library.allowed_layers:
        try:
            for item in library.store.list_l0_proposals():
                name = str(item.get("title") or item.get("name") or "操作约束")
                by = str(item.get("client") or "AI 客户端")
                tasks["proposal", item["id"]] = Task(
                    "proposal", item["id"], key, name, by + " 提议 · L0 待审批",
                    item.get("base_path", ""), item.get("revision", ""), item.get("environment_id", ""),
                    "L0", _epoch(item.get("updated_at") or item.get("created_at")),
                    permitted_actions=() if library.is_readonly else ("approve", "preview", "reject"),
                    details={"client": str(item.get("client") or "")})
        except (OSError, ValueError, RuntimeError):
            incomplete = True
    if health["conflicts"] or health["sync_issue"]:
        count = health["conflicts"]
        title = "处理同步冲突" if count else "检查同步设置"
        reason = f"{count} 个冲突待合并" if count else health["sync_issue"]
        tasks["sync_issue", "1"] = Task("sync_issue", "1", key, title, reason,
                                            details={"conflicts": count, "issue": health["sync_issue"]})
    try:
        suggestions = upkeep.suggestion_summaries(library.store, audit_home=agent_home)
    except (OSError, ValueError, RuntimeError):
        suggestions = []
        incomplete = True
    for item in suggestions:
        kind, target = item["kind"], item["target_path"]
        entry = by_path.get(target)
        if kind != "rebuild_index" and not entry:
            continue
        if kind == "merge_duplicate" and item.get("secondary_path") not in by_path:
            continue
        if not environment_scope.matches(item.get("environment_id", ""), role=library.role, current=current):
            continue
        signal = signals.for_item(entry) if entry else None
        if kind == "archive_stale" and signal and signal.attention:
            merged[target] = item["id"]
            continue
        title = item["title"]
        reason = "整理建议 · " + item["reason"].partition("。")[0]
        if kind == "merge_duplicate":
            title = by_path[item["secondary_path"]].title + " → " + entry.title
            reason = "合并重复 · " + item["reason"].partition("；")[0]
        tasks[kind, target, item.get("secondary_path", "")] = Task(
            "upkeep", item["id"], key, title, reason,
            target, item["fingerprint"], item.get("environment_id", ""), getattr(entry, "layer", ""),
            getattr(entry, "updated_epoch", 0), bool(signal and signal.expiration == "已过期"),
            () if library.is_readonly else (("apply", "dismiss") if item.get("can_apply") else ("dismiss",)),
            details={"type": kind, "name": entry.title if entry else "", "overlap": item.get("overlap"),
                     "saved": item.get("saved_chars"), "facts": item.get("facts", {})})
    return tuple(tasks.values()), merged, incomplete
