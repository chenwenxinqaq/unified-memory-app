"""Library identity, sharing and conflict checks shared by manager views and writes."""

from hashlib import sha256
import json
from pathlib import PurePosixPath

from entry_metadata import parse_frontmatter
from library_paths import ALL_LAYERS, mount_identity
from memory_entries import InvalidEntry, StaleEntry
import entry_fields
import sync_git
import sync_scope


SCOPE_CONTRACT_VERSION = 1

def _digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def mount_revision(library):
    """A reused mount ID must not redirect an open form to another directory."""
    return _digest(library.library_id, library.role, str(library.root), mount_identity(library.root))


def share_target(library, slug):
    """Return only a shareable target's display metadata, never a hidden path or title."""
    try:
        path, layer, _ = library.store._current_entry_path(slug, user_managed=False)
        if not path:
            return {}
        if layer in library.allowed_layers:
            existing = library.read_topic(path)
            if not existing.environment_id and existing.path == path:
                return dict(path=path, layer=layer, title=existing.title, updated=existing.updated_at,
                            revision=existing.revision)
    except (ValueError, OSError):
        pass
    return {"blocked": True}


def share_topic(source, destination, fields):
    if source.role != "personal" or destination.role != "shared" or source.root == destination.root:
        raise InvalidEntry("只能从个人库分享到另一个共享库。")
    layer = fields.get("target_layer", "").strip()
    if layer not in ALL_LAYERS:
        raise InvalidEntry("请为共享副本选择目标库允许的类别。")
    destination._ensure_writable(layer=layer)
    if "target_mount" in fields and fields["target_mount"] != mount_revision(destination):
        raise InvalidEntry("目标共享库已变化，请刷新后核对。")
    with source.write_lock():
        entry = source.read_topic(fields.get("topic", "").strip())
        shared_fields = entry_fields.preserved(parse_frontmatter(entry.markdown)[0])
        if entry.environment_id:
            raise InvalidEntry("只能分享已核实为跨环境通用的记忆。")
        if source.store._current_entry_path(entry.slug, user_managed=False)[0] != entry.path:
            raise InvalidEntry("源条目的类别或路径不一致，请检查索引。")
        if entry.revision != fields.get("revision"):
            raise InvalidEntry("源记忆已变化，请重新核对后分享。")
        if layer != entry.layer and fields.get("confirm_layer_change") != "1":
            raise InvalidEntry("副本类别与原文不同，请先核对并确认更改。")

    original = revision = ""
    current = share_target(destination, entry.slug)
    if current and (current.get("blocked") or current["layer"] != layer):
        raise InvalidEntry("该名称无法用于此类别，请检查目标库或为原文另选名称。")
    if fields.get("overwrite") == "1":
        # Pass the *reviewed* revision through to the store's locked write check.
        revision = fields.get("target_revision", "")
        if not revision or revision != current.get("revision") or not fields.get("target_mount"):
            raise StaleEntry
        original = current["path"]
    elif current or fields.get("target_revision"):
        raise InvalidEntry("目标库中的同名条目已变化，请刷新后核对并确认是否覆盖。")
    return destination.save_topic(
        original, revision, layer, entry.title, entry.description or entry.file_description or entry.title,
        entry.body, slug=entry.slug, entry_type=entry.entry_type, scope="global",
        verified_at=entry.verified_at, valid_until=entry.valid_until, _shared_fields=shared_fields,
    )


_FOLDER_LAYERS = {folder: layer for layer, folder, _ in sync_git.LAYER_HEADINGS}


def conflict_revision(library, conflict_file, original, local, remote):
    """Check both sides, including any moved original, before showing or resolving a conflict."""
    for path in (sync_git.original_path_for_conflict(conflict_file), original):
        folder = PurePosixPath(path).parts[0]
        if path == sync_git.LIBRARY_DESCRIPTION_FILE:
            allowed = True
        elif folder in _FOLDER_LAYERS:
            allowed = _FOLDER_LAYERS[folder] in library.allowed_layers
        elif folder == "user-managed":
            meta, _ = parse_frontmatter(local)
            allowed = library.allow_user_managed and meta.get("layer", "L2") in library.allowed_layers
        else:
            allowed = library.allowed_layers == set(ALL_LAYERS)
        if not allowed:
            raise InvalidEntry("请在有权访问相应类别的记忆库中处理冲突。")
    if original not in {"MEMORY.md", sync_git.LIBRARY_DESCRIPTION_FILE}:
        sync_scope.check_resolution(
            local, None if remote.strip() == sync_git.REMOTE_DELETED_TEXT.strip() else remote, None,
            shared=library.role == "shared", note=original.startswith("user-managed/"),
        )
    return _digest(mount_revision(library), conflict_file, original, local, remote)


def conflict_preview(library, conflict_file):
    try:
        path, _, local, remote = sync_git.read_conflict_pair(library.root, conflict_file, allow_moved=True)
        original = path.relative_to(library.root).as_posix()
        revision = conflict_revision(library, conflict_file, original, local, remote)
        return original, local, remote, revision
    except (ValueError, OSError):
        return None


def resolve_conflict(library, fields):
    library._ensure_writable()
    conflict_file = fields.get("conflict_file", "").strip()
    revision = fields.get("conflict_revision", "")
    stale = "冲突内容或可用范围已变化，请刷新并重新核对。"

    def verify(original, local, remote):
        if conflict_revision(library, conflict_file, original, local, remote) != revision:
            raise InvalidEntry(stale)

    if not revision or conflict_file not in sync_git.find_conflict_files(library.root):
        raise InvalidEntry(stale)
    sync_cfg = library.sync_config or {}
    try:
        return sync_git.resolve_conflict(
            library.root, conflict_file, fields.get("strategy", "").strip(),
            merged_content=fields.get("merged_content", ""),
            auto_commit_enabled=bool(sync_cfg.get("driver") == "git" and sync_cfg.get("auto_commit", True)),
            library_id=library.library_id, library_role=library.role, verify_snapshot=verify,
        )
    except (ValueError, OSError) as exc:
        raise InvalidEntry(stale) from exc
