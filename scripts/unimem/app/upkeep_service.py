"""Scoped review data for the daily report and the attention queue."""

import upkeep
from unimem.app.activity_service import reference, title_map
from unimem.app.review_service import review_fields

SCOPE_CONTRACT_VERSION = 1


def _card(key, library, item, titles, filters=None):
    kind = item["kind"]
    writable = not library.is_readonly and library.store.mode == "rw"
    data = {"kind": kind, "id": item["id"], "writable": writable,
            "can_apply": writable and bool(item.get("can_apply")),
            "diff": (item.get("diff") or "").splitlines(), "facts": item.get("facts", {})}
    if writable:
        data["fields"] = {**review_fields(key, library, filters), "suggestion_id": item["id"],
                          "fingerprint": item["fingerprint"]}

    def target(slot):
        path = item[slot + "_path"]
        return reference(path, key, titles={path: item.get(slot + "_title") or titles.get(path)})

    if kind != "rebuild_index":
        data["target"] = target("target")
    if kind == "merge_duplicate":
        data.update(source=target("secondary"), overlap=item["overlap"])
        if not item.get("can_apply") and item.get("merge_note"):
            data["merge_error"] = item["merge_note"]
    elif kind == "archive_stale":
        data["reads"] = item.get("reads_recent", 0)
    elif kind == "trim_oversized":
        data.update(before=item["before_chars"], after=item["after_chars"], saved=item["saved_chars"])
    return data


def suggestion_state(key, library, suggestion_id, *, agent_home=None, filters=None):
    item = upkeep.suggestion_detail(library.store, suggestion_id, audit_home=agent_home)
    return _card(key, library, item, {}, filters)


def daily_state(key, library, agent_home=None):
    data = {"library": key, "label": library.label}
    try:
        note = upkeep.public_morning_note(library.store, audit_home=agent_home, include_facts=True)
        rows = note["suggestions"]
        missing = any(not row.get("target_title") and row["kind"] != "rebuild_index" for row in rows)
        titles = title_map(library.store) if missing else {}
        data.update(pending=note.get("pending_l0_count", 0), cards=[_card(key, library, row, titles) for row in rows])
        if note.get("dismissed_count") and not library.is_readonly and library.store.mode == "rw":
            data.update(dismissed=note["dismissed_count"], reset=review_fields(key, library))
    except (ValueError, OSError, RuntimeError):
        return {"library": key, "label": library.label, "failed": True}
    return data
