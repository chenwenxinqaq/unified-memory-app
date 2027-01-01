"""Search the visible mounted stores and return commands for the active library."""

from pathlib import Path

import unimem_engine as engine
from .documents import query

SCOPE_CONTRACT_VERSION = 1


def command_state(libraries, key, text):
    # Use the same request snapshot for visibility, hit identities and targets.
    library = libraries[key]
    stores = [lib.store for lib in libraries.values()]
    labels = {lib.library_id: (k, lib.label) for k, lib in libraries.items()}
    term = text.strip()[:120]
    if term:
        hits = engine.WorkspaceStore.search_stores(
            stores, term, limit=12, include_archived=True, include_expired=True,
        )
    else:
        hits = engine.WorkspaceStore.list_stores(stores, limit=10, include_expired=True)
    items = []
    for hit in hits:
        library_key, label = labels[hit["library"]]
        path = hit["path"]
        target = {"entry": Path(path).stem} if path.startswith("user-managed/") else {"topic": path}
        items.append({
            "title": hit.get("title") or path, "description": hit.get("description") or hit.get("snippet") or "",
            "layer": hit.get("layer") or "", "library": label, "library_key": library_key, "ref": path,
            "href": query(library=library_key, **target) + "#detail-title",
            "expired": bool(hit.get("expired")), "fuzzy": hit.get("match") == "fuzzy",
        })
    actions = []
    for name in ("new", "activity", "clients", "sync_hub", "skills", "index"):
        if name == "new" and library.is_readonly:
            continue
        target = {"tab": name} if name == "skills" else {"view": name}
        suffix = "#detail-title" if name in ("new", "index") else ""
        actions.append({"name": name, "href": query(library=key, **target) + suffix})
    return {"query": term, "library": key, "label": library.label, "items": items, "actions": actions}


def legacy_commands(state, *, all_actions=False):
    """Preserve the text and filtering of /quick_search for already open windows."""
    label = state["label"]
    titles = {
        "new": ("新建记忆", f"写入 {label}"),
        "activity": ("读写动态与体检", "查看 AI 调用、7 天趋势与一键修复"),
        "clients": ("客户端接入", "管理 Claude / Codex / Cursor / Claude Desktop"),
        "sync_hub": ("共享与 Git 同步", "查看个人同步与团队共享记忆库"),
        "skills": ("Skills 技能中心", "启用或停用跨客户端共享技能"),
        "index": ("查看 MEMORY.md 规范与索引", label),
    }
    term = state["query"].casefold()
    actions = []
    for action in state["actions"]:
        title, subtitle = titles[action["name"]]
        if not all_actions and term not in title.casefold() and term not in subtitle.casefold():
            continue
        item = {"title": title, "subtitle": subtitle, "href": action["href"]}
        if action["name"] == "new":
            item["shortcut"] = "⌘N"
        actions.append(item)
    items = [{k: v for k, v in item.items() if k != "library_key"} for item in state["items"]]
    return {"query": state["query"], "library": state["library"], "items": items, "actions": actions}
