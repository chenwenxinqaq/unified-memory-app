"""Session settings and local grants shared by the CLI and the manager.

The HTTP adapter checks the personal workspace and CSRF token. The access
module checks the revision, environment and grants under the configuration lock.
"""

import os

import session_access as access

SCOPE_CONTRACT_VERSION = 1
SOURCES = access.SOURCES


def settings(home=None):
    """Build one settings snapshot without exposing grant keys or transcript data."""
    try:
        state = access.status(home)
    except access.SessionError as exc:
        return {"error": str(exc)}
    rules = [grant for grant in state["projects"] if grant["project"] != access.ALL]
    exact = bool(rules) and state["mode"] == "project"
    # A follow policy already resolved the live enrollments when loading status.
    # An exact grant cannot follow enrollment or change global exclusions.
    connected = state["sources"] if state["follow_connected"] else (
        () if exact else access.connected_sources(home)
    )
    return {
        **state,
        "source_labels": dict(SOURCES),
        "connected": list(connected),
        "directories": rules,
        "exact": exact,
        "can_edit_filters": state["current_environment"] and (
            not exact or (len(rules) == 1 and rules[0]["active"])
        ),
    }


def save_filters(expected_mode, *, revision, sources, excluded, follow_connected, home=None):
    """The displayed mode is a precondition. Never replace grants or grant MCP here."""
    return access.configure(
        expected_mode, sources=sources, excluded=excluded, follow_connected=follow_connected,
        filters_only=True, revision=revision, home=home,
    )


def switch_mode(mode, *, revision, sources=None, excluded=None, follow_connected=None, home=None):
    """Only an explicit scope switch replaces independent directory grants."""
    return access.configure(
        mode, sources=sources, excluded=excluded, follow_connected=follow_connected,
        allow_mcp=mode != "off", revision=revision, home=home,
    )


def refresh_index(home=None):
    import session_index

    return session_index.refresh(home)


def local_target(project=None, *, all_projects=False, home=None):
    """An active exact grant takes precedence over the global CLI default."""
    if project == access.ALL:
        raise access.SessionError("请用 --all-projects 明确指定跨项目范围。")
    if all_projects:
        return access.ALL
    if project:
        return project
    cwd = os.getcwd()
    state = access.status(home)
    if state["mode"] == "all" and not any(
        p.get("project") == os.path.realpath(cwd) and p.get("active") for p in state["projects"]
    ):
        return access.ALL
    return cwd
