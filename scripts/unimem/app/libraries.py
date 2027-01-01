"""Library initialization, mounting, integrity checks and synchronization."""

import os
import re
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import async_sync
import sync_git
import vault
from entry_metadata import INDEX_LAYER_RE, INDEX_LINK_RE
from library_paths import (
    ALL_LAYERS, DEFAULT_SHARED_LAYERS, config_signature, data_root, library_descriptions, library_seed_files,
    library_unavailable_reason, load_mounts_config, normalize_description, normalize_layers,
    resolve_libraries, update_mounts_config, validate_library_path, validate_mount_id,
)

SCOPE_CONTRACT_VERSION = 1
MEMORY_ROOT = data_root()


BULLET_LINK_PREFIX_RE = re.compile(r"^\s*[-*+]\s+\[")


def initialize_library(target_root=None, shared=False):
    """Create missing directories and seed files while preserving existing data."""
    root = validate_library_path(target_root) if target_root is not None else MEMORY_ROOT
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    folders = ("constraints", "methods", "preferences", "projects", "archive")
    if not shared:
        folders = folders + ("user-managed",)
    for folder in folders:
        (root / folder).mkdir(exist_ok=True, mode=0o700)
    for relative, source in library_seed_files(shared=shared).items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent) as staged:
            staged.write(source.read_bytes())
            staged.flush()
            try:
                os.link(staged.name, destination)
            except FileExistsError:
                pass
    return {"memory_root": str(root), "shared": shared}


def check_library_integrity(memory_root=MEMORY_ROOT, allow_user_managed=True, library_id="personal"):
    """Run bidirectional index <-> disk and syntax checks on a memory library."""
    from memory_library import Library

    root = Path(memory_root).expanduser().resolve()
    findings = []
    area_prefix = "" if library_id == "personal" else f"{library_id}:"
    lib = Library(root, library_id, allow_user_managed=allow_user_managed, library_id=library_id,
                  role="personal" if library_id == "personal" else "shared")
    raw_index, topics = lib.read_index(enrich=False)

    missing_topics = [p for p in topics if not (root / p).is_file()]
    if missing_topics:
        findings.append(
            {"area": f"{area_prefix}index", "severity": "error", "detail": f"Missing indexed files: {missing_topics}"}
        )

    disk_files = sorted(
        p.relative_to(root).as_posix()
        for folder in ("constraints", "methods", "preferences", "projects", "archive")
        if (root / folder).is_dir()
        for p in (root / folder).glob("*.md")
        if p.name != "README.md" and not sync_git.is_conflict_filename(p.name)
    )
    orphan_files = [p for p in disk_files if p not in topics]
    if orphan_files:
        findings.append(
            {"area": f"{area_prefix}index", "severity": "error", "detail": f"Unindexed disk files: {orphan_files}"}
        )

    unparsed_bullets = []
    current_layer = ""
    for lineno, line in enumerate(raw_index.splitlines(), start=1):
        if line.startswith("#"):
            m = INDEX_LAYER_RE.match(line)
            current_layer = m.group(1) if m else ""
            continue
        if current_layer and BULLET_LINK_PREFIX_RE.match(line) and not INDEX_LINK_RE.match(line):
            unparsed_bullets.append(f"L{lineno}: {line.strip()[:80]}")
    if unparsed_bullets:
        findings.append(
            {"area": f"{area_prefix}index", "severity": "error", "detail": f"Malformed index bullets: {unparsed_bullets}"}
        )

    if allow_user_managed:
        _, unreadable = lib.list()
        if unreadable:
            findings.append(
                {"area": f"{area_prefix}user-managed", "severity": "error", "detail": f"Unreadable entries: {unreadable}"}
            )

    conflicts = sync_git.find_conflict_files(root)
    if conflicts:
        findings.append(
            {
                "area": f"{area_prefix}sync-conflict",
                "severity": "warn",
                "detail": f"Unresolved sync conflict copies: {conflicts}",
            }
        )

    return len(topics), len(disk_files), findings


def mount_list(home=None):
    """List personal library and all configured mounted libraries with Git sync status."""
    issues = []
    libs = resolve_libraries(primary_root=MEMORY_ROOT, home=home, include_disabled=True, issues=issues)
    out = []
    for lib in libs:
        path = lib["path"]
        exists = path.is_dir() and (path / "MEMORY.md").is_file()
        sync_cfg = lib.get("sync") or {}
        st = sync_git.git_status(
            path,
            remote=sync_cfg.get("remote") or "origin",
            branch=sync_cfg.get("branch") or "",
        ) if path.is_dir() else {"is_repo": False, "conflicts": []}
        item = {
            "id": lib["id"],
            "label": lib["label"],
            **(library_descriptions(lib) if exists else {"description": ""}),
            "path": str(path),
            "role": lib["role"],
            "mode": lib["mode"],
            "layers": list(lib["layers"]),
            "allow_user_managed": bool(lib["allow_user_managed"]),
            "enabled": bool(lib["enabled"]),
            "available": exists,
            "sync": sync_cfg or None,
            "git": st,
        }
        if not exists:
            item["issue"] = {
                "code": "unavailable",
                "message": library_unavailable_reason(path) or "library is unavailable",
            }
        out.append(item)
    # Entries that could not be resolved stay visible instead of silently disappearing.
    for issue in issues:
        out.append(
            {
                "id": issue["id"],
                "path": issue["path"],
                "available": False,
                "issue": {"code": issue["code"], "message": issue["message"]},
            }
        )
    return out


def mount_add(
    mount_id,
    path,
    *,
    label="",
    description="",
    mode="ro",
    layers=None,
    git_url="",
    remote="origin",
    branch="",
    auto_commit=True,
    auto_push=False,
    role="shared",
    home=None,
):
    """Mount an existing or remote Git shared memory library."""
    mid = validate_mount_id(mount_id)
    description = normalize_description(description)
    mpath = validate_library_path(path)
    mode = str(mode or "ro").strip().lower()
    if mode not in {"ro", "rw"}:
        raise ValueError("mode must be 'ro' or 'rw'.")
    role = str(role or "shared").strip().lower()
    if role not in {"shared", "personal"}:
        raise ValueError("role must be 'shared' or 'personal'.")
    resolved_layers = normalize_layers(
        layers,
        default=ALL_LAYERS if role == "personal" else DEFAULT_SHARED_LAYERS,
    )

    def check_mount_free(cfg):
        if any(item.get("id") == mid for item in cfg["mounts"]):
            raise ValueError(f"Mount '{mid}' already exists. Use 'mount update' or remove it first.")
        if mpath == MEMORY_ROOT:
            raise ValueError("Mount path cannot be the same as the personal memory root.")
        for item in cfg["mounts"]:
            try:
                taken = validate_library_path(item["path"]) if item.get("path") else None
            except (ValueError, TypeError, OSError):
                continue
            if taken == mpath:
                raise ValueError(f"Path already mounted: {mpath}")

    check_mount_free(load_mounts_config(home=home))

    cloned = False
    if git_url and (not mpath.exists() or not any(mpath.iterdir())):
        clone_info = sync_git.clone_repo(git_url, mpath, branch=branch)
        branch = branch or clone_info["branch"]
        cloned = True

    if not (mpath / "MEMORY.md").is_file():
        if mode == "ro" and not git_url and mpath.exists() and any(mpath.iterdir()):
            raise ValueError(f"MEMORY.md not found in read-only directory: {mpath}")
        initialize_library(target_root=mpath, shared=(role == "shared"))

    sync_cfg = None
    if git_url or sync_git.is_git_repo(mpath):
        info = sync_git.ensure_repo(
            mpath,
            remote_url=git_url,
            remote=remote or "origin",
            branch=branch or "main",
            writable=mode == "rw",
        )
        sync_cfg = {
            "driver": "git",
            "remote": info["remote"],
            "branch": branch or info["branch"],
            "remote_url": info["remote_url"],
            "auto_commit": bool(auto_commit and mode == "rw"),
            "auto_push": bool(auto_push and mode == "rw"),
        }

    entry = {
        "id": mid,
        "label": (label or mid).strip(),
        "description": description,
        "path": str(mpath),
        "role": role,
        "mode": mode,
        "layers": resolved_layers,
        "enabled": True,
        "sync": sync_cfg,
    }
    def append_entry(cfg):
        check_mount_free(cfg)  # re-check: another process may have mounted while we cloned
        cfg["mounts"].append(entry)

    update_mounts_config(append_entry, home=home)
    return {"mounted": entry, "cloned": cloned}


def mount_config_revision(home=None):
    """Identify the exact mount settings reviewed by a manager form."""
    return sha256(repr(config_signature(home=home)).encode()).hexdigest()


def _check_mount_revision(expected_signature, home):
    if expected_signature is not None and expected_signature != mount_config_revision(home):
        raise ValueError("挂载设置已变化，请刷新后重新核对。")


def mount_update(
    mount_id,
    *,
    label=None,
    description=None,
    mode=None,
    layers=None,
    enabled=None,
    remote_url=None,
    remote=None,
    branch=None,
    auto_commit=None,
    auto_push=None,
    home=None,
    expected_signature=None,
):
    """Update settings of an existing mounted shared library."""
    mid = validate_mount_id(mount_id)

    def apply(cfg):
        _check_mount_revision(expected_signature, home)
        target = None
        for item in cfg["mounts"]:
            if item.get("id") == mid:
                target = item
                break
        if target is None:
            raise ValueError(f"Mount '{mid}' not found.")

        if label is not None:
            target["label"] = label.strip() or mid
        if description is not None:
            target["description"] = normalize_description(description)
        if mode is not None:
            m = mode.strip().lower()
            if m not in {"ro", "rw"}:
                raise ValueError("mode must be 'ro' or 'rw'.")
            target["mode"] = m
        if layers is not None:
            target["layers"] = normalize_layers(layers)
        if enabled is not None:
            target["enabled"] = bool(enabled)

        if any(v is not None for v in (remote_url, remote, branch, auto_commit, auto_push)):
            cur_sync = dict(target.get("sync") or {"driver": "git", "remote": "origin", "branch": "main", "auto_commit": True, "auto_push": False})
            if remote is not None:
                cur_sync["remote"] = remote.strip() or "origin"
            if branch is not None:
                cur_sync["branch"] = branch.strip()
            if remote_url is not None:
                cur_sync["remote_url"] = remote_url.strip()
            if auto_commit is not None:
                cur_sync["auto_commit"] = bool(auto_commit)
            if auto_push is not None:
                cur_sync["auto_push"] = bool(auto_push)
            info = sync_git.ensure_repo(
                Path(target["path"]),
                remote_url=cur_sync.get("remote_url") or "",
                remote=cur_sync.get("remote") or "origin",
                branch=cur_sync.get("branch") or "main",
                writable=target["mode"] == "rw",
            )
            cur_sync["branch"] = cur_sync.get("branch") or info["branch"]
            cur_sync["remote_url"] = info["remote_url"]
            target["sync"] = cur_sync

        return {"updated": target}

    return update_mounts_config(apply, home=home)


def mount_remove(mount_id, home=None, *, expected_signature=None):
    """Unmount a shared library from mounts.json without deleting local files."""
    mid = validate_mount_id(mount_id)

    def apply(cfg):
        _check_mount_revision(expected_signature, home)
        before = len(cfg["mounts"])
        cfg["mounts"] = [item for item in cfg["mounts"] if item.get("id") != mid]
        if len(cfg["mounts"]) == before:
            raise ValueError(f"Mount '{mid}' not found.")

    update_mounts_config(apply, home=home)
    return {"removed": mid, "files_preserved": True}


def setup_library_sync(
    library_id="personal",
    *,
    remote_url="",
    remote="origin",
    branch="main",
    auto_commit=True,
    auto_push=False,
    home=None,
):
    """Initialize Git and configure remote sync settings for personal or a mounted library."""
    libs = {lib["id"]: lib for lib in resolve_libraries(primary_root=MEMORY_ROOT, home=home, include_disabled=True)}
    if library_id not in libs:
        raise ValueError(f"Unknown library '{library_id}'. Available: {', '.join(libs)}")
    lib = libs[library_id]
    info = sync_git.ensure_repo(
        lib["path"],
        remote_url=remote_url,
        remote=remote or "origin",
        branch=branch or "main",
        writable=lib["mode"] == "rw",
    )
    sync_cfg = {
        "driver": "git",
        "remote": info["remote"],
        "branch": branch or info["branch"],
        "remote_url": info["remote_url"],
        "auto_commit": bool(auto_commit and lib["mode"] == "rw"),
        "auto_push": bool(auto_push and lib["mode"] == "rw"),
    }
    def apply(cfg):
        if library_id == "personal":
            cfg["personal_sync"] = sync_cfg
        else:
            for item in cfg["mounts"]:
                if item.get("id") == library_id:
                    item["sync"] = sync_cfg
                    break

    update_mounts_config(apply, home=home)
    return {"library": library_id, "repo": info, "sync": sync_cfg}


def rebuild_library_index(target="personal", home=None):
    """Deterministically rebuild MEMORY.md for one library or all enabled libraries."""
    libs = resolve_libraries(primary_root=MEMORY_ROOT, home=home)
    if target == "all":
        selected = libs
    else:
        selected = [lib for lib in libs if lib["id"] == target]
        if not selected:
            raise ValueError(f"Unknown library '{target}'. Available: all, {', '.join(l['id'] for l in libs)}")
    results = []
    for lib in selected:
        res = sync_git.rebuild_index(lib["path"])
        results.append({"library": lib["id"], **res})
    return {"results": results}


def sync_libraries(target="all", *, pull_only=False, push_only=False, status_only=False, home=None):
    """Inspect or execute Git synchronization for personal and/or mounted libraries."""
    libs = resolve_libraries(primary_root=MEMORY_ROOT, home=home)
    if target == "all":
        selected = libs
    else:
        selected = [lib for lib in libs if lib["id"] == target]
        if not selected:
            raise ValueError(f"Unknown library '{target}'. Available: all, {', '.join(l['id'] for l in libs)}")

    results = []
    for lib in selected:
        sync_cfg = lib.get("sync") or {}
        remote = sync_cfg.get("remote") or "origin"
        branch = sync_cfg.get("branch") or ""
        if status_only:
            st = sync_git.git_status(lib["path"], remote=remote, branch=branch)
            results.append({"library": lib["id"], "mode": lib["mode"], "status": st})
            continue
        try:
            if not sync_git.is_git_repo(lib["path"]):
                results.append({"library": lib["id"], "skipped": True, "reason": "not_a_git_repo"})
                continue
            st = sync_git.git_status(lib["path"], remote=remote, branch=branch)
            if not st.get("remote_url"):
                results.append({"library": lib["id"], "skipped": True, "reason": "no_remote_configured"})
                continue
            res = sync_git.sync(
                lib["path"],
                remote=remote,
                branch=branch,
                mode=lib["mode"],
                pull_only=pull_only,
                push_only=push_only,
            )
        except (sync_git.GitSyncError, ValueError, OSError) as exc:
            res = {"status": "error", "error": sync_git._redact_remote_urls(str(exc))}
        if lib["mode"] == "rw" and sync_cfg.get("auto_push"):
            try:
                async_sync.record_external_result(lib["path"], result=res, reason="cli sync")
            except OSError as exc:
                res["status_warning"] = f"未能更新本地同步状态：{exc}"
        results.append({"library": lib["id"], **res})
    payload = {"results": results}
    if target in ("all", "personal"):
        try:
            v = vault.Vault()
            if v.auto_sync_enabled():
                payload["vault"] = (
                    v.status()
                    if status_only
                    else v.sync_if_auto(pull_only=pull_only, push_only=push_only)
                )
        except (vault.VaultError, ValueError, OSError) as exc:
            payload["vault"] = {"status": "error", "error": str(exc)}
    return payload
