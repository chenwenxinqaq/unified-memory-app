"""Public vault settings only. Never serialize unlock state, discovery or credentials."""

import sync_git
import vault
from .sync_status import display_remote_url

SCOPE_CONTRACT_VERSION = 1


def _remote(config):
    raw = config.get("remote_url", "").strip()
    display = display_remote_url(raw)
    if config.get("enabled"):
        return display
    # A disabled vault reuses the original URL for setup. Never submit a
    # redaction placeholder, query string or unvalidated userinfo to Git.
    if "***@" in raw or "?" in raw or "#" in raw:
        return ""
    if display != raw and (not raw.lower().startswith(("ssh://", "https://", "http://")) or raw.count("@") != 1):
        return ""
    try:
        return sync_git.validate_remote_url(raw)
    except ValueError:
        return ""


def settings(key="primary", *, personal=True):
    if key != "primary" or not personal:
        return {"personal": False}
    try:
        config = vault.Vault().config(False)
        if any(not isinstance(config.get(k, ""), str) for k in ("path", "branch", "remote_url")):
            return {"personal": True, "failed": True}
    except (ValueError, OSError, AttributeError):
        return {"personal": True, "failed": True}
    return {
        "personal": True, "enabled": bool(config.get("enabled")), "remote": _remote(config),
        "path": str(config.get("path") or ""), "branch": config.get("branch") or "main",
        "auto": bool(config.get("auto_sync")),
    }
