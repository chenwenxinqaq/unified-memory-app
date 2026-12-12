"""Revision-aware library operations backed by the shared MemoryStore."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
import difflib
from hashlib import sha256
import os
from pathlib import Path
import re
import secrets
import stat

from library_paths import ALL_LAYERS, data_root, library_state_dir
from memory_entries import (
    INDEX_LAYER,
    LAYERS,
    MAX_BODY_CHARS,
    MAX_MARKDOWN_SIZE,
    VALID_TOPIC_TYPES,
    Entry,
    IndexedTopic,
    InvalidEntry,
    StaleEntry,
    TopicEntry,
    parse_index_markdown,
    validate_common_fields,
)
import entry_fields
import environment_scope
import secret_guard
import unimem_engine as engine
import sync_git

SCOPE_CONTRACT_VERSION = 1

ENTRY_NAME = engine.NAME_RE
TOPIC_SLUG_RE = engine.NAME_RE
ASCII_TOKEN_RE = re.compile(r"[a-z0-9]+")


class Library:
    def __init__(
        self,
        root,
        label,
        *,
        library_id="personal",
        role="personal",
        mode="rw",
        allowed_layers=None,
        allow_user_managed=True,
        sync_config=None,
        async_scheduler=None,
    ):
        root = data_root(root).resolve(strict=True)
        self.root = root
        self.library_id = library_id
        self.role = role
        self.mode = mode
        self.allowed_layers = frozenset(allowed_layers if allowed_layers is not None else ALL_LAYERS)
        self.allow_user_managed = bool(allow_user_managed)
        self.sync_config = sync_config
        # One scheduler is shared by all libraries in a manager process.  Keeping
        # this injectable preserves the lightweight Library API used by tests and
        # lets the process owner control worker shutdown.
        self.async_scheduler = async_scheduler
        self.index = root / "MEMORY.md"
        if root.name.casefold() in {"memories", "memories_v2"} or not self.index.is_file():
            raise InvalidEntry("请选择包含 MEMORY.md 的手工记忆库目录。")
        self.folder = root / "user-managed"
        if self.allow_user_managed:
            self.folder.mkdir(mode=0o700, exist_ok=True)
            if self.folder.is_symlink() or not self.folder.is_dir():
                raise InvalidEntry("用户管理目录必须是普通目录。")
        self.state_dir = library_state_dir(root)
        self.lock_path = self.state_dir / "library.lock"
        self.trash_dir = self.state_dir / "trash"
        self.label = label
        self.store = engine.MemoryStore(
            root,
            library_id=library_id,
            label=label,
            role=role,
            mode=mode,
            allowed_layers=self.allowed_layers,
            allow_user_managed=self.allow_user_managed,
            sync_config=sync_config,
            async_scheduler=async_scheduler,
            audit_source="manager",
            audit_client="Unified Memory Web",
            log_sync_warnings=True,
        )
        # The web UI keeps the primary write API stable (save_topic still returns a path), while
        # retaining the latest non-fatal Git snapshot outcome for notices and diagnostics.

    @property
    def last_sync_status(self):
        return self.store.last_sync_status

    @last_sync_status.setter
    def last_sync_status(self, value):
        self.store.last_sync_status = value

    def _enqueue_async_sync(self, message):
        """Queue a debounced remote Git sync via the shared MemoryStore."""
        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        return self.store._enqueue_async_sync(message)

    def async_sync_status(self):
        """Return the latest persisted/in-process asynchronous sync status."""
        self.store.async_scheduler = self.async_scheduler
        return self.store.async_sync_status()

    @property
    def is_readonly(self):
        return self.mode == "ro"

    def _ensure_writable(self, layer=None, user_managed=False):
        if self.is_readonly:
            raise InvalidEntry(f"记忆库「{self.label}」为只读挂载，不支持写入或删除。")
        if user_managed and not self.allow_user_managed:
            raise InvalidEntry(f"共享记忆库「{self.label}」不支持保存个人手记。")
        if layer is not None and layer not in self.allowed_layers:
            allowed_str = " / ".join(sorted(self.allowed_layers))
            raise InvalidEntry(f"记忆库「{self.label}」未启用层级 {layer}（允许：{allowed_str}）。")

    def _maybe_auto_commit(self, message):
        """Auto-commit to Git via the shared MemoryStore."""
        self.store.sync_config = self.sync_config
        return self.store._maybe_auto_commit(message)

    @contextmanager
    def write_lock(self):
        """Serialize concurrent writes with MCP servers."""
        with self.store.write_lock():
            yield

    def _backup_to_trash(self, src_path, slug_hint):
        """Save a safety backup copy into .state/trash/ before deleting a memory."""
        return self.store._backup_to_trash(src_path, slug_hint)

    def topic_versions(self, slug, limit=8):
        """List saved previous versions of one entry.

        The MCP server and this UI share one trash directory per library
        (``library_state_dir``), so both see every backup the other made.
        """
        if not engine.NAME_RE.fullmatch(slug or ""):
            return []
        try:
            return self.store.entry_history(slug, limit=limit, user_managed=False).get("versions", [])
        except (ValueError, OSError):
            return []

    def topic_links(self, topic_path, body):
        """Return (outgoing links, incoming backlinks) for one topic."""
        try:
            return self.store.entry_links(topic_path, body)
        except (ValueError, OSError):
            return [], []

    def verify_topic(self, topic_path, expected_revision=""):
        """Mark a current topic as verified, preserving the confirmed expiry date."""
        # Quick verification may start without a revision. save_topic always
        # checks the revision we read here again under the store's write lock.
        cur = self._topic_for_write(topic_path, expected_revision, require_revision=False)
        today = datetime.now().astimezone().strftime("%Y-%m-%d")
        if engine.is_date_expired(cur.valid_until):
            raise InvalidEntry("该记忆已过期，请打开编辑并明确调整有效期后再核实。")
        return self.save_topic(
            _verified=True, orig_path=cur.path,
            expected_revision=cur.revision,
            layer=cur.layer,
            title=cur.title,
            description=cur.description,
            body=cur.body,
            slug=cur.slug,
            entry_type=cur.entry_type,
            verified_at=today,
            valid_until=cur.valid_until,
            scope="global" if self.role == "shared" and not cur.environment_id else None,
        )

    def verify_note(self, name, expected_revision):
        """Re-read by name and require the exact revision again at save time."""
        current = self._user_entry_for_write(name, expected_revision)
        today = datetime.now().astimezone().date().isoformat()
        if current.status != "active" or current.layer == "L4":
            raise InvalidEntry("历史手记无法核实。")
        if engine.is_date_expired(current.valid_until):
            raise InvalidEntry("手记已过期，请先更新有效期、取消期限或归档。")
        self.save(replace(current, verified_at=today), _verified=True)

    def restore_version(self, version, *, slug="", expected_revision=None):
        """Put a saved version back as the current entry; returns its path."""
        if self.is_readonly:
            raise InvalidEntry("该库为只读挂载，无法恢复历史版本。")
        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        def verify_current(path, user_managed):
            # The history pane shows topics, never notes or deleted entries.
            if not path or user_managed or not slug or not expected_revision:
                raise InvalidEntry("请刷新当前记忆后再恢复历史版本。")
            self._topic_for_write(path, expected_revision)

        # restore_entry takes the shared write lock itself, so do not wrap it.
        if expected_revision is None:
            result = self.store.restore_entry(version)
        else:
            result = self.store.restore_entry(version, name=slug, before_restore=verify_current)
        return result.get("path", "")

    def version_diff(self, version):
        """Return a unified diff between one saved backup version and the live entry."""
        preview = self.store.restore_entry(version, dry_run=True)
        backup_meta, backup_body = engine.parse_frontmatter(preview.get("content") or "")
        current_meta = {}
        backup_lines = backup_body.strip().splitlines()
        current_rel = preview.get("would_replace") or ""
        current_body = ""
        if current_rel:
            cur_path = (self.root / current_rel).resolve()
            if cur_path.is_relative_to(self.root) and cur_path.is_file():
                current_meta, current_body = engine.parse_frontmatter(cur_path.read_text(encoding="utf-8"))
                # The preview lock was released before the diff read the live file.
                self.store._check_owner(current_meta, user_managed=current_rel.startswith("user-managed/"))
                if current_meta.get("environment_id", "") != preview.get("environment_id", ""):
                    raise InvalidEntry("当前条目的适用范围已变化，请刷新后重新核对。")
        current_lines = current_body.strip().splitlines()
        for key in reversed(entry_fields.KEYS):
            if current_meta.get(key) != backup_meta.get(key):
                backup_lines.insert(0, f"{key} · {backup_meta.get(key, '未设置')}")
                current_lines.insert(0, f"{key} · {current_meta.get(key, '未设置')}")
        diff_lines = list(
            difflib.unified_diff(
                backup_lines,
                current_lines,
                fromfile=f"历史备份 ({preview.get('version') or version})",
                tofile=f"当前版本 ({current_rel or preview.get('name') or ''})",
                lineterm="",
                n=3,
            )
        )
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        max_lines = 300
        return {
            "version": preview.get("version") or version,
            "title": preview.get("title") or "",
            "layer": preview.get("layer") or "",
            "chars": preview.get("chars") or len(backup_body),
            "verified_at": preview.get("verified_at") or "",
            "valid_until": preview.get("valid_until") or "",
            "added": added,
            "removed": removed,
            "identical": not diff_lines,
            "diff_lines": diff_lines[:max_lines],
            "truncated": len(diff_lines) > max_lines,
        }

    def read_markdown(self, path, resource_roots=()):
        resolved = path.resolve(strict=True)
        allowed = resolved.is_relative_to(self.root) or any(resolved.is_relative_to(r) for r in resource_roots)
        if not allowed or resolved.suffix.lower() != ".md" or not resolved.is_file():
            raise InvalidEntry("只能读取当前库或技能目录中的 Markdown。")
        with resolved.open(encoding="utf-8") as stream:
            content = stream.read(MAX_MARKDOWN_SIZE + 1)
        if len(content) > MAX_MARKDOWN_SIZE:
            raise InvalidEntry("Markdown 超过可预览的大小。")
        return content

    def _display_fields(self, row, meta, body, current):
        # The owner may have edited only the index via the console. For
        # portable and foreign topics prefer the same snapshot as their scope.
        title, description = row.index_fields or (row.title, row.description)
        if self.role == "personal" and meta.get("environment_id") == current:
            return title, description
        file_title = meta.get("title") or engine.extract_title(body, "")
        # Legacy editor files may only have an index title.
        return file_title or title, meta.get("description", "" if file_title else description)

    def read_index(self, *, enrich=True, unreadable=None):
        """Only expose a row for browsing after reading its backing file."""
        markdown = self.read_markdown(self.index)
        parsed = {
            path: t for path, t in parse_index_markdown(markdown).items()
            if t.layer in self.allowed_layers and Path(path).parent == Path(engine.LAYER_DIRS[t.layer])
            and not sync_git.is_conflict_filename(Path(path).name)
            and not (self.root / path).is_symlink() and not (self.root / path).parent.is_symlink()
        }
        if not enrich:
            return markdown, parsed
        enriched = {}
        current = environment_scope.current_environment_id()
        for rel_path, t in parsed.items():
            md_file = self.root / rel_path
            try:
                if not md_file.is_file():
                    raise FileNotFoundError
                meta, body = engine.load_entry(md_file)
                cre_at, upd_at, cre_ep, upd_ep = engine.file_timestamps(md_file, meta)
            except (OSError, ValueError):
                if unreadable is not None:
                    unreadable.append(rel_path)
                continue
            title, description = self._display_fields(t, meta, body, current)
            enriched[rel_path] = replace(
                t, title=title, description=description,
                index_fields=(t.title, t.description),
                search_fields=(meta.get("name") or md_file.stem, meta.get("description") or description, body),
                created_at=cre_at, updated_at=upd_at, created_epoch=cre_ep, updated_epoch=upd_ep,
                verified_at=str(meta.get("verified_at") or "").strip(),
                valid_until=str(meta.get("valid_until") or "").strip(),
                **entry_fields.from_meta(meta),
                environment_id=str(meta.get("environment_id") or "").strip(),
            )
        return markdown, enriched

    def read_index_with_revision(self):
        raw = self.index.read_bytes()
        text = raw.decode("utf-8").replace("\r\n", "\n")
        return text, sha256(raw).hexdigest()

    def save_index_markdown(self, new_markdown, expected_revision):
        self._ensure_writable()
        if self.allowed_layers != set(ALL_LAYERS):
            raise InvalidEntry("挂载仅开放部分层级，无法编辑全库索引。")
        normalized = new_markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized or len(normalized) > MAX_BODY_CHARS:
            raise InvalidEntry("MEMORY.md 内容不能为空且须在长度上限内。")
        found_layers = []
        for line in normalized.splitlines():
            m = INDEX_LAYER.match(line)
            if m:
                found_layers.append(m.group(1))
        for req_layer in ("L0", "L1", "L2", "L3", "L4"):
            if req_layer not in found_layers:
                raise InvalidEntry(f"MEMORY.md 必须保留完整分层标题，缺少 ## {req_layer}。")
        parsed_topics = parse_index_markdown(normalized)
        for rel_path in parsed_topics:
            candidate = (self.root / rel_path).resolve()
            if not candidate.is_relative_to(self.root) or not candidate.is_file():
                raise InvalidEntry(f"索引引用的文件不存在：{rel_path}")

        def verify_revision():
            cur_rev = sha256(self.index.read_bytes()).hexdigest()
            if cur_rev != expected_revision:
                raise StaleEntry

        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        self.store.save_index_text(normalized, before_write=verify_revision)

    @staticmethod
    def _topic_revision(raw_bytes, topic):
        title, description = topic.index_fields or (topic.title, topic.description)
        meta_sig = f"\n{topic.layer}\n{title}\n{description}".encode("utf-8")
        return sha256(raw_bytes + meta_sig).hexdigest()

    @staticmethod
    def _canonical_topic_path(topic_path, topics):
        """Resolve a topic URL against the current library's indexed paths only."""
        if not isinstance(topic_path, str):
            raise InvalidEntry("条目路径无效。")
        topic_path = topic_path.strip()
        if (
            not topic_path
            or "\x00" in topic_path
            or "\\" in topic_path
            or topic_path.startswith("/")
            or any(part in {"", ".", ".."} for part in topic_path.split("/"))
        ):
            raise InvalidEntry("条目路径无效。")
        if topic_path in topics:
            return topic_path
        if not topic_path.endswith(".md"):
            with_suffix = f"{topic_path}.md"
            if with_suffix in topics:
                return with_suffix
        raise InvalidEntry("条目不在索引中。")

    def read_topic(self, topic_path, topics=None):
        if topics is None:
            _, topics = self.read_index(enrich=False)
        canonical_path = self._canonical_topic_path(topic_path, topics)
        topic = topics[canonical_path]
        if topic.layer not in self.allowed_layers or Path(topic.path).parent != Path(engine.LAYER_DIRS[topic.layer]):
            raise InvalidEntry("条目层级不在可用范围内。")
        detail_path = (self.root / topic.path).resolve(strict=True)
        if not detail_path.is_relative_to(self.root) or not detail_path.is_file():
            raise InvalidEntry("找不到对应的记忆 Markdown 文件。")
        raw_bytes = detail_path.read_bytes()
        if len(raw_bytes) > MAX_MARKDOWN_SIZE:
            raise InvalidEntry("条目超过大小限制。")
        detail = raw_bytes.decode("utf-8").replace("\r\n", "\n")
        meta, body = engine.parse_frontmatter(detail)
        cre_at, upd_at, _, _ = engine.file_timestamps(detail_path, meta)
        stem = Path(topic.path).stem
        title, description = self._display_fields(topic, meta, body, environment_scope.current_environment_id())
        return TopicEntry(
            path=topic.path,
            slug=stem,
            meta_name=meta.get("name", stem),
            title=title,
            description=description,
            file_description=meta.get("description", ""),
            layer=topic.layer,
            entry_type=meta.get("type", LAYERS[topic.layer][1]),
            created_at=cre_at,
            updated_at=upd_at,
            verified_at=(meta.get("verified_at") or "").strip(),
            valid_until=(meta.get("valid_until") or "").strip(),
            environment_id=str(meta.get("environment_id") or "").strip(),
            **entry_fields.from_meta(meta),
            body=body.rstrip("\n"),
            markdown=detail,
            revision=self._topic_revision(raw_bytes, topic),
        )

    def _topic_for_write(self, topic_path, expected_revision, *, require_revision=True):
        """Re-read the current index row and topic body for optimistic concurrency."""
        _, topics = self.read_index(enrich=False)
        try:
            current = self.read_topic(topic_path, topics)
        except (FileNotFoundError, InvalidEntry) as exc:
            raise StaleEntry from exc
        if (require_revision or expected_revision) and current.revision != expected_revision:
            raise StaleEntry
        return current

    def _generate_unique_slug(self, title, preferred_slug=""):
        slug = preferred_slug.strip()
        if slug:
            if not engine.valid_entry_name(slug):
                raise InvalidEntry("文件标识仅支持英文字母、数字、点、下划线或连字符（且不能为 readme）。")
            for folder in engine.LAYER_DIRS.values():
                if (self.root / folder / f"{slug}.md").exists():
                    raise InvalidEntry(f"已存在同名文件 {folder}/{slug}.md，请更换文件标识或直接编辑原条目。")
            return slug

        tokens = ASCII_TOKEN_RE.findall(title.casefold())
        prefix = "-".join(tokens)[:42].strip("-") if tokens else "mem"
        if not prefix:
            prefix = "mem"
        stamp = date.today().strftime("%Y%m%d")
        candidate = f"{prefix}-{stamp}-{secrets.token_hex(5)}"
        while any((self.root / folder / f"{candidate}.md").exists() for folder in engine.LAYER_DIRS.values()):
            candidate = f"{prefix}-{stamp}-{secrets.token_hex(5)}"
        return candidate

    def discard_unindexed_topic(self, slug, *, expected_body, expected_layer):
        """Move aside a topic file that a stopped save left on disk without an index line.

        ``save_topic`` writes the file before the index, so a process that dies in
        between leaves a file that every later save with the same slug collides with.
        The file goes to the trash backups first, so nothing is lost.
        """
        return self.store.discard_unindexed_topic(slug, expected_body=expected_body, expected_layer=expected_layer)

    def save_topic(self, orig_path, expected_revision, layer, title, description, body, slug="", entry_type="",
                   verified_at=None, valid_until=None, body_limit=MAX_BODY_CHARS, *, scope=None, with_revision=False,
                   aliases=None, keywords=None, _writer="user", _shared_fields=None, _verified=False):
        self._ensure_writable(layer=layer)
        validate_common_fields(layer, title, description, body, verified_at=verified_at, valid_until=valid_until,
                               body_limit=body_limit)
        norm_verified = None if verified_at is None else str(verified_at).strip()
        norm_valid_until = None if valid_until is None else str(valid_until).strip()

        def prepare_topic():
            if orig_path:
                cur = self._topic_for_write(orig_path, expected_revision)
                stem = cur.slug
                fm_name = cur.meta_name or stem
                if description.strip() == cur.description.strip() and cur.file_description:
                    fm_desc = cur.file_description
                else:
                    fm_desc = description.strip() or title

                if entry_type in VALID_TOPIC_TYPES:
                    fm_type = entry_type
                elif layer == cur.layer and cur.entry_type in VALID_TOPIC_TYPES:
                    fm_type = cur.entry_type
                else:
                    fm_type = LAYERS[layer][1]

                eff_verified = cur.verified_at if norm_verified is None else norm_verified
                eff_valid_until = cur.valid_until if norm_valid_until is None else norm_valid_until
                if eff_verified and eff_valid_until and eff_valid_until < eff_verified:
                    raise InvalidEntry("有效期截止日期不能早于核实日期。")
                return {
                    "orig_rel": cur.path,
                    "slug": stem,
                    "entry_type": fm_type,
                    "frontmatter_name": fm_name,
                    "file_description": fm_desc,
                    "created_at": cur.created_at,
                    "previous_updated_at": cur.updated_at,
                    "verified_at": eff_verified,
                    "valid_until": eff_valid_until,
                }

            final_slug = self._generate_unique_slug(title, slug)
            fm_type = entry_type if entry_type in VALID_TOPIC_TYPES else LAYERS[layer][1]
            return {
                "orig_rel": "",
                "slug": final_slug,
                "entry_type": fm_type,
                "frontmatter_name": final_slug,
                "file_description": None,
                "created_at": "",
                "previous_updated_at": "",
                "verified_at": norm_verified or "",
                "valid_until": norm_valid_until or "",
            }

        # Snapshot the exact bytes under the write lock. Reading the path after
        # the save could silently include another writer's edit in an import receipt.
        saved_revision = ""

        def remember_saved_version(path, content):
            nonlocal saved_revision
            row = IndexedTopic(title.strip(), description.strip() or title, layer, path)
            saved_revision = self._topic_revision(content.encode("utf-8"), row)

        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        try:
            path = self.store.save_topic_entry(
                layer=layer,
                title=title,
                description=description,
                body=body,
                scope=scope,
                aliases=aliases, keywords=keywords, _writer=_writer, _shared_fields=_shared_fields,
                before_write=prepare_topic, _verified=_verified,
                after_write=remember_saved_version if with_revision else None,
            )
            return (path, saved_revision) if with_revision else path
        except InvalidEntry:
            raise
        except ValueError as exc:
            raise InvalidEntry(str(exc)) from exc

    def archive_topic(self, topic_path, expected_revision):
        self._ensure_writable(layer="L4")

        def prepare_archive():
            cur = self._topic_for_write(topic_path, expected_revision)
            if cur.layer == "L4":
                return {"already_archived": True, "orig_rel": cur.path, "slug": cur.slug}
            return {"orig_rel": cur.path, "slug": cur.slug}

        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        try:
            result = self.store.archive_entry(before_archive=prepare_archive)
        except InvalidEntry:
            raise
        except ValueError as exc:
            msg = str(exc)
            if msg.startswith("Archive file already exists: "):
                raise InvalidEntry(f"归档目录已存在同名文件：{msg.split(': ', 1)[1]}") from exc
            raise InvalidEntry(msg) from exc
        return result.get("to", "")

    def delete_topic(self, topic_path, expected_revision):
        self._ensure_writable()

        def prepare_delete():
            cur = self._topic_for_write(topic_path, expected_revision)
            return {"rel_path": cur.path, "slug_hint": cur.slug}

        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        try:
            self.store.delete_entry(user_managed=False, before_delete=prepare_delete)
        except InvalidEntry:
            raise
        except ValueError as exc:
            raise InvalidEntry(str(exc)) from exc

    def path(self, name):
        if not self.allow_user_managed:
            raise InvalidEntry("共享记忆库不支持个人手记。")
        if not engine.valid_entry_name(name):
            raise InvalidEntry("条目名称无效。")
        return self.folder / f"{name}.md"

    def read(self, name):
        path = self.path(name)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise InvalidEntry("条目必须是普通 Markdown 文件。")
            raw = stream.read(MAX_MARKDOWN_SIZE + 1)
        if len(raw) > MAX_MARKDOWN_SIZE:
            raise InvalidEntry("条目超过大小限制。")
        entry = Entry.from_file(name, raw)
        if not self.allow_user_managed or entry.layer not in self.allowed_layers:
            raise InvalidEntry("该挂载未开放此手记。")
        return entry

    def _user_entry_for_write(self, name, expected_revision):
        try:
            current = self.read(name)
        except (FileNotFoundError, ValueError) as exc:
            raise StaleEntry from exc
        if current.revision != expected_revision:
            raise StaleEntry
        return current

    def list(self):
        if not self.allow_user_managed or not self.folder.is_dir():
            return [], []
        entries, unreadable = [], []
        for path in sorted(self.folder.glob("*.md")):
            if path.name == "README.md" or sync_git.is_conflict_filename(path.name):
                continue
            try:
                entries.append(self.read(path.stem))
            except (ValueError, OSError):
                unreadable.append(path.name)
        entries.sort(key=lambda entry: (entry.updated_at, entry.title.casefold()), reverse=True)
        return entries, unreadable

    def save(self, entry, *, scope=None, aliases=None, keywords=None, _verified=False):
        self._ensure_writable(layer=entry.layer, user_managed=True)
        try:
            secret_guard.ensure_no_secrets(entry.title, entry.description, entry.body)
            norm_v = engine.normalize_iso_date(entry.verified_at, "verified_at") if entry.verified_at else ""
            norm_u = engine.normalize_iso_date(entry.valid_until, "valid_until") if entry.valid_until else ""
        except ValueError as exc:
            raise InvalidEntry(str(exc)) from exc
        if norm_v and norm_u and norm_u < norm_v:
            raise InvalidEntry("有效期截止日期不能早于核实日期。")
        entry = replace(entry, verified_at=norm_v, valid_until=norm_u)
        self.path(entry.name)

        def prepare_user():
            if entry.revision:
                current = self._user_entry_for_write(entry.name, entry.revision)
                return {
                    "previous_updated_at": current.updated_at,
                    "created_at": entry.created_at or current.created_at,
                }
            return {"previous_updated_at": "", "created_at": entry.created_at}

        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        try:
            self.store.save_user_entry(
                name=entry.name,
                title=entry.title,
                description=entry.description,
                body=entry.body,
                layer=entry.layer,
                entry_type=entry.resolved_type(),
                status=entry.status,
                created_at=entry.created_at,
                verified_at=entry.verified_at,
                valid_until=entry.valid_until,
                exclusive_create=not entry.revision,
                scope=scope,
                aliases=aliases, keywords=keywords,
                before_write=prepare_user, _verified=_verified,
            )
        except InvalidEntry:
            raise
        except ValueError as exc:
            raise InvalidEntry(str(exc)) from exc

    def delete_user_entry(self, name, expected_revision):
        self._ensure_writable(user_managed=True)
        self.path(name)

        def prepare_delete():
            self._user_entry_for_write(name, expected_revision)
            return {"rel_path": f"user-managed/{name}.md", "slug_hint": name}

        self.store.sync_config = self.sync_config
        self.store.async_scheduler = self.async_scheduler
        try:
            self.store.delete_entry(
                rel_path=f"user-managed/{name}.md",
                user_managed=True,
                slug_hint=name,
                before_delete=prepare_delete,
            )
        except InvalidEntry:
            raise
        except ValueError as exc:
            raise InvalidEntry(str(exc)) from exc
