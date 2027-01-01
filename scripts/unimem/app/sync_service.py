"""Mount and remote status for the local console. Never expose raw config or Git output."""

from library_actions import mount_revision
from library_paths import ALL_LAYERS, DESCRIPTION_LIMIT
import sync_git
from . import libraries as mounts
from .sync_status import display_remote_url, git_summary
from .vault_service import settings


SCOPE_CONTRACT_VERSION = 1


def _options(item):
    config = item.get("sync") or {}
    git = item.get("git") or {}
    return {
        "remote": display_remote_url(config.get("remote_url") or git.get("remote_url")),
        "branch": config.get("branch") or git.get("branch") or "main",
        "auto_commit": bool(config.get("auto_commit", True)),
        "auto_push": bool(config.get("auto_push", False)),
    }


def _card(item, libraries):
    lid = item.get("id") or "unavailable"
    card = {"id": lid, "label": item.get("label") or lid, "path": str(item.get("path") or "")}
    if not item.get("available", True):
        issue = item.get("issue") or {}
        return {**card, "problem": issue.get("code") or "unavailable",
                "message": issue.get("message") or "记忆库目录不可用。"}
    personal = lid == "personal"
    nav = "primary" if personal else lid
    active = nav in libraries
    editable = active and item["mode"] == "rw" and not libraries[nav].is_readonly
    git = item.get("git") or {}
    options = _options(item)
    can_sync = bool(active and git.get("is_repo") and git.get("remote_url"))
    return {
        **card, "access": "personal" if personal else item["mode"], "library": nav,
        "revision": mount_revision(libraries[nav]) if active else "",
        "layers": item["layers"], "enabled": bool(item.get("enabled", True)),
        "description": item.get("library_description", ""), "local": item.get("local_description", ""),
        "invalid": bool(item.get("description_error")), "git": git_summary(git),
        "remote": display_remote_url(git.get("remote_url")) or options["remote"],
        "options": None if personal else options, "can_edit": editable, "can_sync": can_sync,
        "can_open": active, "can_resolve": bool(active and git.get("conflicts")),
        "auth": sync_git.auth_method(git["remote_url"]) if can_sync else "",
    }


def hub_state(key, libraries, home=None):
    revision = mounts.mount_config_revision(home=home)
    items = mounts.mount_list(home=home)
    personal = next((item for item in items if item.get("id") == "personal"), {})
    return {
        "key": key, "config_revision": revision, "cards": [_card(item, libraries) for item in items],
        "personal": _options(personal), "limit": DESCRIPTION_LIMIT, "layers": list(ALL_LAYERS),
        "vault": settings(key, personal=libraries[key].role == "personal"),
    }
