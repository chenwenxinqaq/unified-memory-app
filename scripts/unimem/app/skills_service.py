"""Scoped skills catalog, client attachments, and Markdown document access."""

from pathlib import Path

import skills_hub
import unimem_engine as engine
from .documents import document

SCOPE_CONTRACT_VERSION = 1


def discover_skills(library, key):
    """Only the personal library is linked to local client configurations."""
    from unimem.features.clients.state import skill_category

    personal = key == "primary" and library.role == "personal"
    return [
        {
            **item,
            "folder": item["slug"],
            "path": item["source_path"],
            "category": skill_category(item["slug"]),
        }
        for item in skills_hub.discover_library_skills(library.root, "personal" if personal else key, trust="personal" if personal else "shared")
    ]


def _skills_and_clients(library, key, agent_home):
    from unimem.app import control

    if key != "primary" or library.role != "personal":
        return discover_skills(library, key), {}
    try:
        matrix = control.inspect_skills_matrix(home=agent_home)
    except OSError:
        return discover_skills(library, key), {}
    specs = {aid: spec for aid, spec in control.agent_specs(home=agent_home).items() if "skills_dir" in spec}
    return matrix, specs


def _matches_state(skill, state):
    return state == "all" or skill["enabled"] == (state == "enabled")


def filter_skills(skills_matrix, q, cat, sk_state):
    """Filter unified skills by category, enabled state, and search query."""
    raw_terms, subtokens = engine.build_query_features(q)
    out = []
    for sk in skills_matrix:
        if (cat and sk["category"] != cat) or not _matches_state(sk, sk_state):
            continue
        score = 1
        if q.strip():
            try:
                body = (Path(sk["path"]) / "SKILL.md").read_text(encoding="utf-8", errors="replace")
            except OSError:
                # A skill can disappear between discovery and indexing the list.
                body = ""
            score, _ = engine.score_fields(
                raw_terms, subtokens, sk["folder"].casefold(), sk["name"].casefold(),
                sk["description"].casefold(), body.casefold(), task_query=False,
            )
            if not score:
                continue
        out.append((score, sk))
    if raw_terms:
        out.sort(key=lambda r: (-r[0], r[1]["name"].casefold()))
    return [sk for _, sk in out]


def _summary(skill):
    agents = skill.get("agents", {})
    connected = sum(state in {"linked", "managed_copy"} for state in agents.values())
    return {**{k: skill[k] for k in ("folder", "name", "description", "enabled", "category")},
            "attached": connected, "total": len(agents)}


def _catalog(matrix, q, cat, state):
    # Rank once. The two filter counts include the opposite filter.
    results = filter_skills(matrix, q, "", "all")
    in_state = [s for s in results if _matches_state(s, state)]
    in_cat = [s for s in results if not cat or s["category"] == cat]
    enabled = sum(s["enabled"] for s in in_cat)
    return {
        "rows": [_summary(s) for s in in_cat if _matches_state(s, state)],
        "counts": {"all": len(in_cat), "enabled": enabled, "disabled": len(in_cat) - enabled},
        "categories": {k: sum(not k or s["category"] == k for s in in_state) for k in ("", "infra", "general")},
        "empty": not matrix,
        "filtered": bool(q or cat or state != "all"),
        "enable_all": not (q or cat or state != "all") and any(not s["enabled"] for s in matrix),
    }


def _content(library, topics, params, slug, doc, raw):
    hub = library.root / "skills"
    resources = skills_hub.resource_catalog(hub).get(slug, [])
    roots = [(hub / name).resolve() for name in [slug, *resources]]
    path = skills_hub._safe_resolve_within(hub / slug / doc, library.root)
    if Path(doc).is_absolute() or not path or not any(path.is_relative_to(base) for base in roots):
        raise ValueError("Invalid skill document")
    content = library.read_markdown(path)
    if raw:
        return {"raw": content}
    return document(content, f"skills/{slug}/{doc}", library.root, topics, {**params, "skill": slug})


def skills_state(library, key, topics, *, q="", cat="", sk_state="all", skill_slug="", sub_doc="",
                 raw_mode=False, agent_home=None):
    matrix, specs = _skills_and_clients(library, key, agent_home)
    params = dict(library=key, tab="skills", q=q, cat=cat, sk_state="" if sk_state == "all" else sk_state)
    state = {"params": params, "can_toggle": key == "primary" and library.role == "personal",
             "slug": skill_slug, "doc": sub_doc}
    if not skill_slug:
        return {**state, **_catalog(matrix, q, cat, sk_state)}
    skill = next((s for s in matrix if s["folder"] == skill_slug), None)
    if not skill:
        return {**state, "problem": "missing"}
    try:
        body = _content(library, topics, params, skill_slug, sub_doc or "SKILL.md", raw_mode)
    except (ValueError, RuntimeError, OSError):
        return {**state, "problem": "unreadable"}
    connections = [
        {"name": spec["name"], "state": skill["agents"].get(aid, "absent"),
         "enabled": skill.get("enabled_by_client", {}).get(aid, True)}
        for aid, spec in specs.items()
    ]
    title = skill["name"] + (f" · {Path(sub_doc).name}" if sub_doc else "")
    return {**state, "skill": _summary(skill), "connections": connections, "title": title, "content": body}
