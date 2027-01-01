"""Inspect, reconcile and restore client skill directories."""

import os
import shutil

import skills_hub

from unimem.features.clients import state as client_state
from unimem.features.clients.state import desired_skill_entries

SCOPE_CONTRACT_VERSION = 1


is_linked_to_hub = skills_hub._is_linked_to


def inspect_skills_dir(target_skills_dir, agent_id, *, memory=True):
    """Inspect how well target_skills_dir matches enabled/disabled hub skills."""
    hub_dir = client_state.SKILLS_DIR
    enabled_folders, disabled_folders = desired_skill_entries(hub_dir, client=agent_id, memory=memory)
    if not target_skills_dir.exists():
        return "unmanaged", 0, len(enabled_folders), []

    manifest = skills_hub.load_manifest()
    linked_ok = 0
    unlinked = []
    stale_disabled = []
    for slug in enabled_folders:
        src = hub_dir / slug
        dest = target_skills_dir / slug
        state = skills_hub.inspect_entry(dest, src, manifest)
        if state == "linked" or (state == "managed_copy" and manifest[str(dest)]["source"] == str(src)):
            linked_ok += 1
        else:
            unlinked.append(slug)

    for slug in disabled_folders:
        src = hub_dir / slug
        dest = target_skills_dir / slug
        if manifest.get(str(dest), {}).get("independent"):
            continue
        if is_linked_to_hub(dest, src) or (dest.is_dir() and manifest.get(str(dest), {}).get("source") == str(src)):
            stale_disabled.append(slug)

    issues = []
    if linked_ok == len(enabled_folders) and not stale_disabled:
        return "managed", linked_ok, len(enabled_folders), issues
    if linked_ok == 0 and not stale_disabled:
        return "unmanaged", 0, len(enabled_folders), issues
    if unlinked:
        preview = ", ".join(unlinked[:4]) + ("…" if len(unlinked) > 4 else "")
        issues.append(f"待同步技能 ({len(unlinked)}): {preview}")
    if stale_disabled:
        issues.append(f"已停用技能仍挂载: {', '.join(stale_disabled)}")
    return "drifted", linked_ok, len(enabled_folders), issues


def sync_skills_into_dir(agent_id, target_skills_dir, restore, changes):
    with skills_hub.skill_lock():
        _sync_skills_into_dir(agent_id, target_skills_dir, restore, changes)


def _sync_skills_into_dir(agent_id, target_skills_dir, restore, changes):
    hub_dir = client_state.SKILLS_DIR
    if target_skills_dir.is_symlink() or target_skills_dir.resolve().is_relative_to(hub_dir.resolve()):
        raise ValueError(f"Unsafe client skill directory: {target_skills_dir}")
    manifest = skills_hub.load_manifest()
    if (hub_dir / "disabled.json").exists() and not skills_hub.disabled_path(hub_dir).exists():
        skills_hub.set_enabled(hub_dir, [], True)
    enabled_folders, disabled_folders = desired_skill_entries(
        hub_dir, client=agent_id, memory="mcp" in restore.get("selection", ["mcp"]),
    )
    target_skills_dir.mkdir(parents=True, exist_ok=True)
    backed_up = set(restore.get("backed_up_skills", []))
    if agent_id == "antigravity":
        loose = target_skills_dir.parents[2] / "skills"
        for name in list(enabled_folders):
            legacy = loose / name
            if legacy.exists() and not (name == "unified-memory" and is_linked_to_hub(legacy, hub_dir / name)):
                changes.append(f"skipped duplicate Antigravity skill; check {legacy}")
                enabled_folders.remove(name)
    managed = set(restore.get("managed_skills", [])) | set(enabled_folders)
    backup_root = client_state.SKILL_BACKUP_DIR / agent_id

    for slug in enabled_folders:
        src = hub_dir / slug
        dest = target_skills_dir / slug
        if is_linked_to_hub(dest, src) or (dest.exists() and str(dest) in manifest):
            continue
        if dest.is_symlink():
            # Repoint existing symlink
            prev_links = restore.setdefault("previous_skill_symlinks", {})
            if slug not in prev_links:
                prev_links[slug] = os.readlink(dest)
            dest.unlink()
        elif dest.exists():
            # Move standalone folder/file safely to .state/skill-backups/<agent>/<slug>
            backup_dest = backup_root / slug
            backup_dest.parent.mkdir(parents=True, exist_ok=True)
            if backup_dest.exists() or backup_dest.is_symlink():
                raise RuntimeError(f"技能备份已存在，已停止覆盖：{backup_dest}。请先核对或恢复旧备份。")
            shutil.move(str(dest), str(backup_dest))
            backed_up.add(slug)
            changes.append(f"backed up standalone skill {dest} -> {backup_dest}")
    applied = skills_hub.sync_client_entries(hub_dir, target_skills_dir, agent_id,
                                             enabled_folders, disabled_folders)
    for slug, record in applied.items():
        changes.append(f"{record['mode'] if record else 'unlinked disabled'} skill {target_skills_dir / slug}")

    restore["backed_up_skills"] = sorted(backed_up)
    restore["managed_skills"] = sorted(managed)


def restore_skills_dir(agent_id, target_skills_dir, restore, changes):
    """Remove hub symlinks and restore any backed-up standalone skills."""
    hub_dir = client_state.SKILLS_DIR
    enabled, disabled = desired_skill_entries(hub_dir, client=agent_id)
    # A skill can be removed from the hub while a client is connected. Its
    # broken managed symlink must still be removed before restoring an original.
    all_hub_names = sorted(
        set(enabled + disabled)
        | set(restore.get("managed_skills", []))
        | set(restore.get("backed_up_skills", []))
        | set(restore.get("previous_skill_symlinks", {}))
    )
    if target_skills_dir.is_symlink():
        raise ValueError(f"Unsafe client skill directory: {target_skills_dir}")
    with skills_hub.skill_lock():
        applied = skills_hub.sync_client_entries(hub_dir, target_skills_dir, agent_id,
                                                 [], all_hub_names, disconnect=True)
        changes.extend(f"unlinked skill {target_skills_dir / slug}" for slug in applied)

    # Restore previous symlinks if any
    for slug, old_target in (restore.get("previous_skill_symlinks") or {}).items():
        dest = target_skills_dir / slug
        if not dest.exists() and not dest.is_symlink():
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(old_target, dest)
            changes.append(f"restored previous symlink {dest} -> {old_target}")

    # Restore backed-up standalone directories
    backup_root = client_state.SKILL_BACKUP_DIR / agent_id
    for slug in restore.get("backed_up_skills") or []:
        bpath = backup_root / slug
        dest = target_skills_dir / slug
        if (bpath.exists() or bpath.is_symlink()) and not dest.exists() and not dest.is_symlink():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(bpath), str(dest))
            changes.append(f"restored standalone skill {dest}")
    if backup_root.is_dir() and not any(backup_root.iterdir()):
        backup_root.rmdir()


def reconcile_skills(agent_id, spec, restore, changes):
    if "skills_dir" not in spec:
        return
    if "skill" in restore["selection"]:
        sync_skills_into_dir(agent_id, spec["skills_dir"], restore, changes)
    elif "managed_skills" in restore:
        restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)
        for key in ("managed_skills", "previous_skill_symlinks", "backed_up_skills"):
            restore.pop(key, None)
