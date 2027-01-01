"""Vault actions are single requests. GET snapshots never expose discovery or credentials."""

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


def enabled():
    try:
        return bool(vault.Vault().config(False).get("enabled"))
    except (ValueError, OSError, AttributeError):
        return False


def panel_state():
    try:
        status = vault.Vault().status()
        return {key: bool(status.get(key)) for key in ("enabled", "initialized", "dirty", "auto_sync")}
    except (ValueError, OSError, KeyError, AttributeError, TypeError):
        return {"failed": True}


def action(fields):
    v, op = vault.Vault(), fields.get('op')
    if op == 'configure':
        auto_raw = fields.get('auto_sync')
        auto_flag = None if auto_raw in (None, '') else (str(auto_raw).lower() == 'true')
        v.configure(fields.get('remote_url', ''), fields.get('path', ''), fields.get('branch', 'main'), auto_sync=auto_flag)
        return {"enabled": True}
    if op == 'auto_sync':
        status = v.set_auto_sync(str(fields.get('auto_sync', '')).lower() == 'true')
        return {"auto_sync": bool(status.get("auto_sync"))}
    if op == 'disable':
        v.disable()
        return {"enabled": False}
    if op == 'pull':
        return v.pull()
    if op == 'push':
        return v.push()
    password = fields.get('master_password', '')
    if op == 'init':
        if password != fields.get('confirm_password'):
            raise vault.VaultError('两次主密码不一致。')
        return v.initialize(password)
    if op == 'rekey':
        if fields.get('new_password') != fields.get('confirm_password'):
            raise vault.VaultError('两次新密码不一致。')
        return v.rekey(password, fields.get('new_password', ''))
    if op == 'use':
        args = {'master_password': password, 'id': fields.get('id', ''), 'entry_ref': fields.get('entry_ref', ''), 'title': fields.get('title', '')}
        verb = fields.get('action')
        if verb not in ('list', 'read', 'put', 'delete'):
            raise vault.VaultError('未知操作。')
        if verb == 'put':
            args['value'] = vault._json(fields.get('value', ''))
        return vault.mcp_call('vault_' + verb, args)
    raise vault.VaultError('未知操作。')
