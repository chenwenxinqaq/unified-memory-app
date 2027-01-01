"""Minimal local status shared by the navigation and client panels."""

from async_sync import is_stale_active
import sync_git

SCOPE_CONTRACT_VERSION = 1


def summary(library):
    config = library.sync_config or {}
    git = sync_git.git_status(library.root, remote=config.get("remote") or "origin", branch=config.get("branch") or "")
    background = library.async_sync_status() if hasattr(library, "async_sync_status") else {}
    state = str(background.get("status") or "").casefold()
    if state in {"pending", "running"}:
        state = "stale" if is_stale_active(background) else "active"
    # A configured URL can contain credentials. The summary needs only its presence.
    return {
        "role": library.role,
        "readonly": library.is_readonly,
        "auto": bool(config.get("auto_push") and not library.is_readonly),
        "state": state if state in {"active", "stale", "conflict", "error"} else "idle",
        "repo": bool(git.get("is_repo")),
        "branch": git.get("branch") or "main",
        "remote": bool(git.get("remote_url")),
        "ahead": git.get("ahead", 0), "behind": git.get("behind", 0), "dirty": git.get("dirty_count", 0),
        "conflicts": len(git.get("conflicts") or []),
    }
