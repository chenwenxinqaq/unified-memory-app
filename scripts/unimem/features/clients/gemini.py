"""Gemini configuration ownership, installation and rollback."""

import json
import os
from datetime import datetime
from pathlib import Path

import activation_policy
import client_components as profiles
import skills_hub

from unimem.features.clients import state as client_state
from unimem.features.clients.catalog import gemini_instructions_path
from unimem.features.clients.formats import extract_managed_md, read_json_mcp
from unimem.features.clients.hooks import (
    _is_our_gemini_hook, _strip_our_nested_hooks, _validate_gemini_settings, desired_nested_hooks,
    merge_events,
)
from unimem.features.clients.inspection import gemini_mcp_matches, inspect_agent
from unimem.features.clients.launchers import ensure_stable_shims
from unimem.features.clients.skills import is_linked_to_hub, reconcile_skills, restore_skills_dir
from unimem.features.clients.state import (
    GEMINI_HOOK_EVENTS, atomic_write, desired_agent_instructions,
    desired_skill_entries, forget_restore, save_restore, sha256_text,
)
from unimem.features.clients.writers import desired_json_mcp, remove_instruction_text

SCOPE_CONTRACT_VERSION = 1


def _gemini_settings_with_integration(data, spec, plan=None):
    """Project our owned fields without modifying the caller's snapshot."""
    data = json.loads(json.dumps(data))
    servers = data.setdefault("mcpServers", {})
    entry = dict(servers.get(spec["mcp_key"], {}))
    entry.update(desired_json_mcp(spec))
    entry["env"] = {**servers.get(spec["mcp_key"], {}).get("env", {}), **spec["mcp_env"]}
    servers[spec["mcp_key"]] = entry
    if plan is None:
        plan = profiles.event_plan("gemini", profiles.HOOKS, activation_policy.skill_only())
    if plan or "hooks" in data:
        merge_events(data, "gemini", plan)
    return data


def _gemini_file_text(path):
    if path.is_symlink() and not path.is_file():
        raise RuntimeError(f"Gemini CLI 配置是失效的符号链接，已停止修改：{path}")
    if path.exists() and not path.is_file():
        raise RuntimeError(f"Gemini CLI 配置不是普通文件，已停止修改：{path}")
    # read_text translates CRLF. Snapshots must preserve original bytes.
    return path.read_bytes().decode("utf-8") if path.is_file() else None


def _write_gemini_file(path, text):
    """Keep settings symlinks, original permissions and byte-identical files."""
    if _gemini_file_text(path) == text:
        return
    target = path.resolve()
    mode = target.stat().st_mode & 0o777 if target.is_file() else 0o600
    if text is None:
        target.unlink(missing_ok=True)
    else:
        atomic_write(target, text)
        target.chmod(mode)


def _gemini_skill_preflight(spec, restore, connecting):
    directory = spec["skills_dir"]
    hub_dir = client_state.SKILLS_DIR
    backup_dir = client_state.SKILL_BACKUP_DIR / "gemini"
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise RuntimeError(f"Gemini CLI skills 目录不是独立目录，已停止修改：{directory}")
    resolved = directory.resolve()
    if resolved.is_relative_to(hub_dir.resolve()):
        raise RuntimeError(f"Gemini CLI skills 不能与权威技能库重合：{directory}")
    if connecting:
        enabled, _ = desired_skill_entries(hub_dir, client="gemini")
        restore["managed_skills"] = sorted(set(restore.get("managed_skills", [])) | set(enabled))
        pending_moves = []
        manifest = skills_hub.load_manifest()
        for slug in enabled:
            dest = directory / slug
            if is_linked_to_hub(dest, hub_dir / slug) or (dest.exists() and str(dest) in manifest):
                continue
            if dest.is_symlink():
                restore.setdefault("previous_skill_symlinks", {}).setdefault(slug, os.readlink(dest))
            elif dest.exists():
                backup = backup_dir / slug
                if backup.exists() or backup.is_symlink():
                    raise RuntimeError(f"技能备份已存在，已停止覆盖：{backup}")
                backed_up = set(restore.get("backed_up_skills", []))
                backed_up.add(slug)
                restore["backed_up_skills"] = sorted(backed_up)
                pending_moves.append(slug)
        restore["gemini_pending_skill_moves"] = pending_moves
    else:
        names = set(restore.get("backed_up_skills", [])) | set(restore.get("previous_skill_symlinks", {}))
        for slug in names:
            dest = directory / slug
            if (dest.exists() or dest.is_symlink()) and not is_linked_to_hub(dest, hub_dir / slug):
                # During an interrupted first connect the original may not have moved yet.
                backup = backup_dir / slug
                if slug in restore.get("gemini_pending_skill_moves", []) \
                        and not (backup.exists() or backup.is_symlink()):
                    continue
                if restore.get("gemini_disconnecting") and slug in restore.get("backed_up_skills", []) \
                        and not (backup.exists() or backup.is_symlink()):
                    # An earlier disconnect may have returned this original
                    # before a later move failed. Do not move/delete it again.
                    continue
                if dest.is_symlink() and os.readlink(dest) == restore.get("previous_skill_symlinks", {}).get(slug):
                    continue
                raise RuntimeError(f"Gemini CLI 技能已被修改，保留当前文件和备份，请先核对：{dest}")


def connect_gemini(spec, restore):
    """Merge one settings file, with a durable recovery record before any mutation."""
    settings_path = spec["mcp_path"]
    original_settings = _gemini_file_text(settings_path)
    data = read_json_mcp(settings_path)
    _validate_gemini_settings(data, settings_path)
    inst_path = gemini_instructions_path(settings_path, data)
    if restore.get("instructions_path") and restore["instructions_path"] != str(inst_path):
        raise RuntimeError("Gemini CLI context.fileName 已更改；请先断开旧接入，再接入新文件。")
    if restore.get("gemini_settings_target") and restore["gemini_settings_target"] != str(settings_path.resolve()):
        raise RuntimeError("Gemini CLI settings.json 的链接目标已更改，请先核对原备份。")
    if inst_path.is_symlink():
        raise RuntimeError(f"Gemini CLI 指令是符号链接，已停止修改：{inst_path}")
    original_md = _gemini_file_text(inst_path)
    parsed = extract_managed_md(original_md or "", inst_path)
    selected = restore["selection"]
    if "skill" in selected:
        _gemini_skill_preflight(spec, restore, connecting=True)

    restore.setdefault("hooks_key_existed", "hooks" in data)
    restore.setdefault("gemini_original_settings", original_settings)
    restore.setdefault("gemini_original_instructions", original_md)
    restore.setdefault("gemini_skills_dir_existed", spec["skills_dir"].exists())
    restore["instructions_path"] = str(inst_path)
    restore["gemini_settings_target"] = str(settings_path.resolve())
    desired_md = desired_agent_instructions("gemini")
    separator = "\n\n" if original_md else ""
    new_md = (parsed[0] + desired_md + parsed[2]) if parsed else (original_md or "") + separator + desired_md + "\n"
    if "gemini_instruction_separator" not in restore:
        restore["gemini_instruction_separator"] = separator if parsed is None else ""
    if "instructions" not in selected:
        new_md = original_md
        if parsed and restore.get("instructions_block_hash"):
            if sha256_text(parsed[1]) != restore["instructions_block_hash"]:
                raise RuntimeError(f"Gemini CLI 托管指令已被修改，请先核对 {inst_path}")
            new_md = remove_instruction_text(parsed, restore, original_md, gemini=True)
        restore.pop("instructions_block_hash", None)
    else:
        restore["instructions_block_hash"] = sha256_text(desired_md)
    restore["gemini_instructions_hash"] = sha256_text(new_md) if new_md is not None else None

    plan = profiles.event_plan("gemini", selected, activation_policy.skill_only())
    data = _gemini_settings_with_integration(data, spec, plan)
    entry = data["mcpServers"][spec["mcp_key"]]
    new_settings = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    restore["gemini_settings_hash"] = sha256_text(new_settings)
    restore["gemini_mcp_hash"] = sha256_text(json.dumps(entry, sort_keys=True, ensure_ascii=False))
    restore["gemini_pending_settings"] = original_settings
    restore["gemini_pending_instructions"] = original_md
    # Includes planned skill moves/symlinks: even an interrupted installation
    # can be disconnected without destroying an original or an older backup.
    save_restore("gemini", restore)
    changes = [f"wrote launcher {p}" for p in ensure_stable_shims()]
    if new_md != original_md:
        _write_gemini_file(inst_path, new_md)
        changes.append(f"configured Gemini CLI instructions in {inst_path}")
    if new_settings != original_settings:
        _write_gemini_file(settings_path, new_settings)
        changes.append(f"configured Gemini CLI MCP and hooks in {settings_path}")
    reconcile_skills("gemini", spec, restore, changes)
    restore.pop("gemini_pending_settings", None)
    restore.pop("gemini_pending_instructions", None)
    restore.pop("gemini_pending_skill_moves", None)
    restore.pop("gemini_disconnecting", None)
    restore.pop("gemini_disconnected_settings_hash", None)
    restore.pop("gemini_disconnected_instructions_hash", None)
    restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
    save_restore("gemini", restore)
    return {"id": "gemini", "state": inspect_agent("gemini", spec)["state"],
            "changes": changes or ["already up to date"]}


def disconnect_gemini(spec, restore, force=False):
    """Validate ownership first; keep unrelated edits and byte-exact originals."""
    if "gemini_original_settings" not in restore or "gemini_original_instructions" not in restore:
        # A same-name user MCP entry is not evidence that we own it.
        return {"id": "gemini", "state": "unmanaged", "changes": ["no recovery record; nothing removed"]}
    settings_path = spec["mcp_path"]
    if restore.get("gemini_settings_target") != str(settings_path.resolve()):
        raise RuntimeError("Gemini CLI settings.json 的链接目标已更改，请先核对原备份。")
    inst_path = Path(restore["instructions_path"])
    if inst_path.parent != settings_path.parent or inst_path.is_symlink():
        raise RuntimeError("Gemini CLI 指令路径已更改，请先核对原备份。")
    md = _gemini_file_text(inst_path)
    parsed = extract_managed_md(md or "", inst_path)
    data = read_json_mcp(settings_path)
    _validate_gemini_settings(data, settings_path)
    current_settings = _gemini_file_text(settings_path)
    original_text = restore["gemini_original_settings"]
    original_data = json.loads(original_text.lstrip("\ufeff")) if original_text and original_text.lstrip("\ufeff").strip() else {}
    original_md = restore["gemini_original_instructions"]
    original_block = extract_managed_md(original_md or "", inst_path)
    current = data.get("mcpServers", {}).get(spec["mcp_key"])
    settings_untouched = current_settings == restore["gemini_original_settings"] or (
        "gemini_pending_settings" in restore and current_settings == restore["gemini_pending_settings"]
    )
    md_untouched = md == restore["gemini_original_instructions"] or (
        "gemini_pending_instructions" in restore and md == restore["gemini_pending_instructions"]
    )
    if restore.get("gemini_disconnecting"):
        # Earlier steps may have restored a previous same-name server/block
        # before a later file/skill operation failed. Those are originals, not
        # edits to our installed configuration.
        settings_untouched = settings_untouched or (
            "gemini_disconnected_settings_hash" in restore
            and (sha256_text(current_settings) if current_settings is not None else None)
            == restore["gemini_disconnected_settings_hash"]
        )
        md_untouched = md_untouched or (
            "gemini_disconnected_instructions_hash" in restore
            and (sha256_text(md) if md is not None else None) == restore["gemini_disconnected_instructions_hash"]
        ) or (parsed is not None and original_block is not None and parsed[1] == original_block[1])
    mcp_returned = restore.get("gemini_disconnecting") and current == original_data.get("mcpServers", {}).get(spec["mcp_key"])
    if current is not None and not gemini_mcp_matches(current, spec, restore) \
            and not settings_untouched and not mcp_returned and not force:
        raise RuntimeError(f"Gemini CLI 同名 MCP 服务已被修改，保留所有配置，请先核对 {settings_path}")
    if restore.get("instructions_block_hash") and md is not None and sha256_text(md) != restore.get("gemini_instructions_hash") \
            and (parsed is None or sha256_text(parsed[1]) != restore.get("instructions_block_hash")) \
            and not md_untouched and not force:
        raise RuntimeError(f"Gemini CLI 托管指令已被修改，保留所有配置，请先核对 {inst_path}")
    plan = profiles.event_plan("gemini", restore.get("selection", profiles.HOOKS), activation_policy.skill_only())
    for event, want in desired_nested_hooks("gemini", plan).items():
        ours = [h for group in data.get("hooks", {}).get(event, []) for h in group["hooks"]
                if _is_our_gemini_hook(h)]
        original_ours = [
            h for group in original_data.get("hooks", {}).get(event, []) for h in group["hooks"]
            if _is_our_gemini_hook(h)
        ]
        hooks_returned = restore.get("gemini_disconnecting") and ours == original_ours
        if ours and ours != [want] and not settings_untouched and not hooks_returned and not force:
            raise RuntimeError(f"Gemini CLI 托管 hooks 已被修改，保留所有配置，请先核对 {settings_path}")
    _gemini_skill_preflight(spec, restore, connecting=False)

    if current_settings == original_text or data == _gemini_settings_with_integration(original_data, spec, plan):
        # Compare against a projection of the *first* snapshot, not the most
        # recently generated file (which may include new user-owned content).
        new_settings = original_text
    else:
        servers = data.get("mcpServers", {})
        if current is not None:
            if spec["mcp_key"] in original_data.get("mcpServers", {}):
                servers[spec["mcp_key"]] = original_data["mcpServers"][spec["mcp_key"]]
            else:
                servers.pop(spec["mcp_key"], None)
        if not servers and "mcpServers" not in original_data:
            data.pop("mcpServers", None)
        hooks = data.get("hooks", {})
        for event in GEMINI_HOOK_EVENTS:
            original_groups = original_data.get("hooks", {}).get(event, [])
            original_kept, had_original = _strip_our_nested_hooks(original_groups, _is_our_gemini_hook)
            current_groups = hooks.get(event, [])
            kept, removed = _strip_our_nested_hooks(current_groups, _is_our_gemini_hook)
            # A skill-only switch already removed our entries; the original
            # snapshot still owns the legacy entries we must restore.
            if removed or (had_original and event not in plan):
                if "hooks" not in data:
                    data["hooks"] = hooks
                if kept == original_kept:
                    # Preserve original matcher/sequential grouping when the
                    # user edited only other events or unrelated settings.
                    if event in original_data.get("hooks", {}):
                        hooks[event] = original_groups
                    else:
                        hooks.pop(event, None)
                    continue
                # Restore pre-existing named hooks too, without duplicating
                # unrelated hooks or overwriting ones added while connected.
                for group in original_data.get("hooks", {}).get(event, []):
                    original_ours = [h for h in group["hooks"] if _is_our_gemini_hook(h)]
                    if original_ours:
                        kept.append({**group, "hooks": original_ours})
                if kept or event in original_data.get("hooks", {}):
                    hooks[event] = kept
                else:
                    hooks.pop(event, None)
        if not hooks and "hooks" not in original_data:
            data.pop("hooks", None)
        # A reconnect may have incorporated new, unrelated user settings into
        # the generated file. Its whole-file hash is not an ownership boundary.
        # Restore exact bytes only when removing our parts recreates the
        # original data, otherwise keep every unrelated addition/edit.
        if data == original_data:
            new_settings = original_text
        else:
            new_settings = (json.dumps(data, ensure_ascii=False, indent=2) + "\n") if data or original_text is not None else None

    if "instructions" not in restore.get("selection", ["instructions"]):
        new_md = md
    elif md is None or md == original_md:
        new_md = original_md
    elif parsed:
        if original_block:
            new_md = parsed[0] + original_block[1] + parsed[2]
        else:
            before, after = parsed[0], parsed[2]
            separator = restore.get("gemini_instruction_separator", "")
            if separator and before.endswith(separator):
                before = before[:-len(separator)]
            if after.startswith("\n"):
                after = after[1:]
            new_md = before + after
            if not new_md and original_md is None:
                new_md = None
    else:
        new_md = original_md if force else md
    # All expected errors have been checked before removing any component.
    # Persist the phase before returning originals so a partially completed
    # disconnect can be retried, including after a crash between skill moves.
    restore["gemini_disconnecting"] = True
    restore["gemini_disconnected_settings_hash"] = sha256_text(new_settings) if new_settings is not None else None
    restore["gemini_disconnected_instructions_hash"] = sha256_text(new_md) if new_md is not None else None
    save_restore("gemini", restore)
    _write_gemini_file(settings_path, new_settings)
    _write_gemini_file(inst_path, new_md)
    changes = [f"removed Gemini CLI integration from {settings_path} and {inst_path}"]
    if "skill" in restore.get("selection", ["skill"]):
        restore_skills_dir("gemini", spec["skills_dir"], restore, changes)
    backup_dir = client_state.SKILL_BACKUP_DIR / "gemini"
    remaining = [
        slug for slug in restore.get("backed_up_skills", [])
        if (backup_dir / slug).exists() or (backup_dir / slug).is_symlink()
    ]
    unrestored_links = [
        slug for slug, target in restore.get("previous_skill_symlinks", {}).items()
        if not (spec["skills_dir"] / slug).is_symlink() or os.readlink(spec["skills_dir"] / slug) != target
    ]
    if remaining or unrestored_links:
        raise RuntimeError("Gemini CLI 技能原件尚未全部还原；已保留恢复记录和备份，请先核对。")
    if not restore.get("gemini_skills_dir_existed") and spec["skills_dir"].is_dir() \
            and not any(spec["skills_dir"].iterdir()):
        spec["skills_dir"].rmdir()
    forget_restore("gemini")
    return {"id": "gemini", "state": "unmanaged", "changes": changes}
