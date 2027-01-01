#!/usr/bin/env python3
"""Unified Memory & Skills Web Console: browse, create, and edit memories, manage skills, and control agents."""

import argparse
from concurrent.futures import Future
from contextlib import ExitStack
from dataclasses import dataclass, replace
import errno
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
from socketserver import TCPServer
from string import Template
import subprocess
import sys
import tarfile
import time
import threading
from urllib.parse import parse_qs, urlencode, urlsplit


SCOPE_CONTRACT_VERSION = 1
APP = Path(__file__).resolve().parent
ROOT_DIR = APP.parent
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
if str(ROOT_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "scripts"))

from library_paths import (  # noqa: E402
    ALL_LAYERS,
    config_signature,
    data_root,
    library_state_dir,
    library_unavailable_reason,
    mount_availability,
    resolve_libraries,
    unavailable_issue,
)
import agent_quota  # noqa: E402
import audit_log  # noqa: E402
import cli_updater  # noqa: E402
import entry_fields  # noqa: E402
import environment_scope  # noqa: E402
import library_actions  # noqa: E402
import memory_import  # noqa: E402
import secret_guard  # noqa: E402
import session_access  # noqa: E402
import unimem_engine as engine  # noqa: E402
import sync_git  # noqa: E402
import vault_view  # noqa: E402
import upkeep  # noqa: E402
from async_sync import AsyncSyncScheduler, record_external_result  # noqa: E402
from markdown_render import (  # noqa: E402
    INLINE_TOKEN_RE,
    ORDERED_ITEM_RE,
    TABLE_SEP_RE,
    UNORDERED_ITEM_RE,
    _resolve_internal_md_url,
    format_inline_md,
    hidden,
    query,
    render_markdown_html,
    render_md_link,
    split_table_row,
)

# Retain the console's original import surface for callers and extensions.
from memory_entries import (  # noqa: E402
    ALLOWED_LAYER_TYPES,
    INDEX_LAYER,
    INDEX_LINK,
    LAYERS,
    MAX_BODY_CHARS,
    MAX_DESC_CHARS,
    MAX_MARKDOWN_SIZE,
    MAX_TITLE_CHARS,
    STATES,
    VALID_TOPIC_TYPES,
    Entry,
    IndexedTopic,
    InvalidEntry,
    StaleEntry,
    TopicEntry,
    parse_index_markdown,
    validate_common_fields,
)
from memory_library import ASCII_TOKEN_RE, ENTRY_NAME, TOPIC_SLUG_RE, Library  # noqa: E402
from browse import MemoryFilters, SOURCES, VisibleTopicLinks  # noqa: E402
from ui.chrome import BRAND, glyph  # noqa: E402
from ui.clients import can_batch_connect  # noqa: E402
from ui.review_actions import review_proposal  # noqa: E402
from ui.inspector import scope_target  # noqa: E402
from ui.listing import STARTERS  # noqa: E402
import views as manager_views  # noqa: E402
from views import (  # noqa: E402
    CUR_ATTR,
    IMPORT_INSTRUCTIONS,
    LAYER_SHORT,
    SKILL_CATS,
    VERSION_REASONS,
    _LINT_CHECK_LABELS,
    _TOOL_LABELS,
    _ago_zh,
    _daily_trend_section,
    _lint_edit_href,
    _lint_section,
    _ref_link,
    _usage_section,
    configure_ui,
    desktop_navigation,
    desktop_results,
    desktop_status_strip,
    display_remote_url,
    entry_link,
    filter_and_score,
    filter_skills,
    format_comp_chip,
    library_nav_html,
    load_script,
    load_style,
    load_template,
    query_plan,
    render,
    render_activity_panel,
    render_agent_panel,
    render_card_time_html,
    render_conflicts_view_html,
    render_delete_dialog_html,
    render_detail_timestamps_html,
    render_index_editor_html,
    render_l0_review,
    render_layer_checkboxes,
    render_layer_radios,
    render_library_sync_bar,
    render_memory_editor_html,
    render_memory_import,
    render_native_import_button,
    render_overview,
    render_scope_radios,
    render_share_dialog_html,
    render_skills_overview,
    render_skills_tab,
    render_sync_hub_html,
    render_topic_links_html,
    render_topic_versions_html,
    render_upkeep_panel,
    skill_entry_link,
    top_hit_citations,
    topic_read_error,
    topic_search_fields,
)

MASKED_REMOTE_URL_RE = re.compile(r"^(?:https?|ssh)://\*\*\*@", re.IGNORECASE)
IMPORT_PROVENANCE_RE = re.compile(r"^> 来源：.+，原日期 .+$")

MAX_POST = MAX_MARKDOWN_SIZE

DESKTOP = False
PAGE_TEMPLATE = manager_views.PAGE_TEMPLATE


@dataclass(frozen=True)
class SyncJob:
    identifier: str
    outcome: Future
    action: str
    interactive: bool
    inline: bool
    created_at: float = 0.0


def _strip_import_provenance(body):
    lines = body.rstrip().split("\n")
    while lines and IMPORT_PROVENANCE_RE.match(lines[-1].strip()):
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
    cleaned = "\n".join(lines)
    return cleaned if cleaned.strip() else body.strip()


def selected_agent_targets(fields, home):
    """Check every submitted ID before changing any configuration. Never expand the selection."""
    import memoryctl

    chosen = {key.removeprefix("include_") for key, value in fields.items()
              if key.startswith("include_") and value == "1"}
    if not chosen:
        raise InvalidEntry("请至少选择一个要接入的客户端。")
    specs = memoryctl.agent_specs(home=home)
    if not chosen.issubset(specs):
        raise InvalidEntry("客户端列表已变化，请刷新后重新选择。")
    targets = [(aid, spec) for aid, spec in specs.items() if aid in chosen]
    for aid, spec in targets:
        if not can_batch_connect(memoryctl.inspect_agent(aid, spec)):
            raise InvalidEntry(f"{spec['name']} 的接入状态已变化，请刷新后重新选择。")
    return targets


def connect_with_defaults(fields, home):
    """Only eligible checked clients receive a snapshot. Never accept client-supplied components."""
    import memoryctl
    import client_components as profiles

    defaults = memoryctl.client_defaults(home)
    if fields.get("defaults_revision") != defaults["revision"]:
        raise InvalidEntry("全局配置已变化，请刷新后重新接入。")
    choices = {}
    for aid, spec in selected_agent_targets(fields, home):
        items = profiles.project(defaults["selection"], profiles.capabilities(aid, spec))
        if not items:
            raise InvalidEntry(f"{spec['name']} 不支持当前全局配置，请单独选择接入项。")
        choices[aid] = {"selection": items, "revision": fields.get("revision_" + aid)}
    return configure_clients({"choices": json.dumps(choices)}, home)


def configure_clients(fields, home):
    import memoryctl

    requests = json.loads(fields.get("choices", "{}"))
    specs = memoryctl.agent_specs(home=home)
    if not isinstance(requests, dict) or not requests or not requests.keys() <= specs.keys():
        raise InvalidEntry("请选择要配置的客户端。")
    for aid, request in requests.items():
        spec = specs[aid]
        if not isinstance(request, dict) or not isinstance(request.get("selection"), list) or not request.get("revision"):
            raise InvalidEntry("请刷新后重新选择接入项。")
        memoryctl.check_revision(aid, spec, request["revision"])
        if request["selection"]:
            memoryctl.client_plan(aid, spec, request["selection"])
        elif not memoryctl.inspect_agent(aid, spec)["enrolled"]:
            raise InvalidEntry("不能断开尚未接入的客户端。")
    applied, failures = [], []
    for aid, request in requests.items():
        spec = specs[aid]
        try:
            if request["selection"]:
                result = memoryctl.connect_agent(aid, spec, components=request["selection"], revision=request["revision"])
                if result["state"] != "managed":
                    raise RuntimeError("已保存，配置仍待检查。" + "；".join(result.get("issues", [])))
            else:
                memoryctl.disconnect_agent(aid, spec, revision=request["revision"])
            applied.append(spec["name"])
        except (ValueError, RuntimeError, OSError) as exc:
            failures.append(f"{spec['name']} · {exc}")
    if failures:
        done = ("已完成 " + "、".join(applied) + "。") if applied else ""
        raise RuntimeError(done + "；".join(failures))
    return "connected" if any(r["selection"] for r in requests.values()) else "disconnected"


def approve_import(library, client, import_id, revision, draft, merge_target=""):
    """File one reviewed candidate into the library, record its receipt, return the topic path."""
    if library.role == "shared":
        raise InvalidEntry("导入候选只能归入个人库。")
    with memory_import.review_lock(library.root, client):
        item = memory_import.read_candidate(library.root, client, import_id)
        if revision != memory_import.revision(item):
            raise InvalidEntry("导入原文已更新，请重新核对。")
        environment_id = environment_scope.current_environment_id()

        def local_target(path):
            target = library.read_topic(path, index)
            if target.environment_id != environment_id:
                raise InvalidEntry("导入候选只能合并或更新当前环境专属的条目。")
            return target

        # Browsers submit textarea content with CRLF line endings.
        normalized_body = _strip_import_provenance(draft["body"].replace("\r\n", "\n").replace("\r", "\n"))
        terms = {k: item[k] for k in entry_fields.LIMITS if k in item}
        unchanged = (draft["title"] == item["title"] and draft["description"] == item.get("description", "")
                     and normalized_body == item["body"].strip())
        writer = "import" if unchanged else "user"
        merge_target = str(merge_target or "").strip()
        original_date = item["source_date"] or "未知"
        session = f'，会话 {item["thread_id"]}' if item["thread_id"] else ""
        provenance = f'> 来源：{item["source"]}，原日期 {original_date}{session}'
        if "environment_id" in item:
            # Separate pasted drafts and files with identical modification times.
            provenance += f'，导入编号 {import_id}'
        _, index = library.read_index(enrich=False)
        prior = item.get("previously_approved")
        separate = merge_target == ":new:"
        if merge_target and not separate:
            if merge_target not in index:
                raise InvalidEntry("所选合并目标已不在索引中，请刷新后重试。")
            current = local_target(merge_target)
            validate_common_fields(
                current.layer,
                current.title,
                current.description,
                normalized_body,
                body_limit=MAX_BODY_CHARS,
            )
            merged_body = current.body
            if provenance not in merged_body.splitlines():
                addition = f"## 导入补充 · {draft['title'] or item['title']}\n\n{normalized_body}\n\n{provenance}"
                merged_body = f"{merged_body.rstrip()}\n\n{addition}"
            saved = library.save_topic(
                current.path,
                current.revision,
                current.layer,
                current.title,
                current.description,
                merged_body,
                entry_type=current.entry_type,
                verified_at=current.verified_at,
                valid_until=current.valid_until,
                body_limit=max(MAX_BODY_CHARS, len(merged_body) + 16),
                **entry_fields.merged_terms(entry_fields.from_entry(current), terms), _writer=writer,
            )
            # This topic now holds multiple sources. The receipt must never
            # authorize replacing it on a subsequent source refresh.
            memory_import.mark_approved(library.root, client, item, saved)
            return saved
        draft = dict(draft, body=normalized_body)
        validate_common_fields(**draft)
        body = f'{draft["body"]}\n\n{provenance}'
        # A separate copy gets a deterministic slug for retries. Only an exact
        # match can recover a completed write with a missing receipt. A provenance
        # line alone may also belong to a later manual edit or merged article.
        slug = Path(prior).stem if prior else item["id"]
        if separate:
            slug = f'{item["id"]}-{revision[:12]}'
        target = f'{engine.LAYER_DIRS[draft["layer"]]}/{slug}.md'
        existing = local_target(target) if target in index else None
        if (existing and existing.body == body.strip() and existing.title == draft["title"]
                and existing.description == (draft["description"].strip() or draft["title"])
                and all(getattr(existing, k) == tuple(v) for k, v in terms.items())):
            saved, saved_revision = target, existing.revision
        elif prior and not separate:
            current = local_target(prior) if prior in index else None
            if not current or item.get("target_revision") != current.revision:
                raise InvalidEntry("原条目已变化或缺少上次归层版本。请核对后选择追加或另存，原内容已保留。")
            saved, saved_revision = library.save_topic(
                prior, current.revision, draft["layer"], draft["title"], draft["description"],
                body, body_limit=MAX_BODY_CHARS + len(provenance) + 2, with_revision=True,
                **terms, _writer=writer,
            )
        else:
            # The same stop can also leave the file without its index line.
            library.discard_unindexed_topic(slug, expected_body=body, expected_layer=draft["layer"])
            # The draft was checked against the normal limit; the source line is added on top of it.
            saved, saved_revision = library.save_topic(
                "", "", draft["layer"], draft["title"], draft["description"], body,
                slug=slug, scope="local", body_limit=MAX_BODY_CHARS + len(provenance) + 2, with_revision=True,
                **terms, _writer=writer,
            )
        memory_import.mark_approved(library.root, client, item, saved, target_revision=saved_revision)
    return saved


def reject_masked_remote_url(remote_url):
    """Do not persist the UI's redacted placeholder as a real Git remote."""
    if MASKED_REMOTE_URL_RE.match(str(remote_url or "").strip()):
        raise InvalidEntry("远端地址中的凭据已隐藏，请重新填写不带 token 的仓库地址。")


class ManagerServer(ThreadingHTTPServer):
    """Serve each request on its own thread so a slow one cannot stall the rest.

    Library writes are serialized by the per-library file lock, the sync job
    registry and mount reloads by their own locks.
    """

    # Let requests that are still writing finish before the process exits.
    daemon_threads = False
    block_on_close = True

    def server_bind(self):
        # HTTPServer.server_bind() performs blocking reverse DNS even for
        # loopback. Use the bound address: the manager never needs an FQDN.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def service_actions(self):
        """After another installer swaps a complete CLI, drain and re-exec this server."""
        super().service_actions()
        now = time.monotonic()
        if (DESKTOP or getattr(self, "restart_requested", True)
                or now < getattr(self, "_next_version_check", 0)):
            return
        self._next_version_check = now + 2
        if not self.cli_update_lock.acquire(blocking=False):
            return
        try:
            if not self.external_upgrade_ready():
                return
            with self.sync_jobs_lock:
                if self.cli_installing or any(not job.outcome.done() for job in self.sync_jobs.values()):
                    return
                self.cli_installing = True
                self.restart_requested = True
            # shutdown waits for serve_forever, so never call it on its own thread.
            threading.Thread(target=self.shutdown, daemon=True).start()
        finally:
            self.cli_update_lock.release()

    def external_upgrade_ready(self):
        try:
            installed = cli_updater.current_version(ROOT_DIR)
            if not cli_updater.is_newer_version(installed, self.running_version):
                return False
            if not cli_updater.inspect_install_target(ROOT_DIR)["can_replace"]:
                return False
            stamp = ROOT_DIR / ".unimem-cli.sha256"
            if (stamp.is_symlink() or not stamp.is_file() or stamp.stat().st_size > 66
                    or not re.fullmatch(r"[0-9a-f]{64}", stamp.read_text().strip())):
                return False
            # Both supported installers stage a complete tree before replacement.
            cli_updater.verify_scope_runtime(ROOT_DIR)
            return installed == cli_updater.current_version(ROOT_DIR)
        except (OSError, ValueError, RuntimeError):
            return False

    def server_close(self):
        super().server_close()
        scheduler = getattr(self, "async_scheduler", None)
        if scheduler is not None:
            scheduler.shutdown()


class Handler(BaseHTTPRequestHandler):
    # Request threads and sync workers observe this registry concurrently.
    SYNC_JOB_TTL_SECONDS = 15 * 60

    @property
    def libraries(self):
        """The mounted libraries as this request first saw them.

        Another request may reload the mounts at any time; one request must not
        see two different maps.
        """
        snapshot = self.__dict__.get("_libraries")
        if snapshot is None:
            snapshot = self.__dict__["_libraries"] = self.server.libraries
        return snapshot

    def _sync_jobs_lock(self):
        lock = getattr(self.server, "sync_jobs_lock", None)
        if lock is None:
            lock = threading.RLock()
            self.server.sync_jobs_lock = lock
        return lock

    def _sync_jobs_snapshot(self):
        jobs = self.server.sync_jobs
        now = time.time()
        with self._sync_jobs_lock():
            # Keep completed jobs long enough for a redirect/poll, then evict
            # them so a long-running manager cannot grow this map forever.
            for key, job in list(jobs.items()):
                if (
                    job.outcome.done()
                    and job.created_at
                    and now - job.created_at > self.SYNC_JOB_TTL_SECONDS
                ):
                    jobs.pop(key, None)
            return list(jobs.items())

    def log_message(self, format_string, *args):
        pass

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def wants_editor_reply(self):
        return (getattr(self, "path", "") in {"/save", "/save_index", "/memory_import", "/l0_review",
                                              "/resolve_conflict", "/upkeep", "/verify_topic", "/verify_note"}
                and getattr(self, "command", "") == "POST"
                and self.headers.get("Accept") == "application/json")

    def respond(self, status, content, mime="text/html; charset=utf-8", location=None):
        if status == HTTPStatus.SEE_OTHER and location and self.wants_editor_reply():
            # Acknowledge the write exactly once. The browser follows this with a GET.
            return self.respond_json(HTTPStatus.OK, {"location": location})
        data = content.encode("utf-8") if isinstance(content, str) else content
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'",
        )
        if location:
            self.send_header("Location", location)
        try:
            self.end_headers()
            if data:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            # A newer keystroke can cancel the previous in-flight preview.
            if self.command != "GET":
                raise
            self.close_connection = True

    def known_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    _return_filters = MemoryFilters()
    _draft_memory_scope = ""

    def _quota_service(self):
        agent_home = getattr(self.server, "agent_home", None)
        svc = getattr(self.server, "quota_service", None)
        if svc is None or svc.home != agent_home:
            svc = agent_quota.QuotaService(home=agent_home)
            self.server.quota_service = svc
        return svc

    def page(self, code=HTTPStatus.OK, entry=Entry(), key="primary", **kwargs):
        if self.wants_editor_reply() and code >= 400:
            return self.respond_json(code, {"error": kwargs.get("error") or "保存失败，请检查输入。"})
        if getattr(self, "command", "") == "POST":
            kwargs = {**self._return_filters.page_args(), "draft_memory_scope": self._draft_memory_scope, **kwargs}
        agent_home = getattr(self.server, "agent_home", None)
        self.respond(
            code,
            render(
                self.libraries,
                key,
                self.server.token,
                entry=entry,
                agent_home=agent_home,
                quota_service=self._quota_service(),
                **kwargs,
            ),
        )

    def _refresh_mounts(self, force=False):
        loader = getattr(self.server, "reload_mounts", None)
        if loader is not None:
            loader(force=force)
        self.__dict__.pop("_libraries", None)

    def _run_for_environment(self, handler, *args):
        # A form opened before a state restore must not save under a new ID.
        # Keep the identity fixed throughout rendering, validation and writing.
        with ExitStack() as stack:
            try:
                expected = getattr(self.server, "environment_id", None)
                stack.enter_context(environment_scope.request_environment(expected))
            except (OSError, ValueError):
                self.respond(HTTPStatus.SERVICE_UNAVAILABLE,
                             f"环境编号无效或已变化，已暂停记忆读写。请检查 {environment_scope.identity_source()} 后重启管理端。",
                             "text/plain; charset=utf-8")
                return
            self._refresh_mounts()
            handler(*args)

    def do_GET(self):
        if not self.known_host():
            self.respond(HTTPStatus.FORBIDDEN, "地址无效。", "text/plain; charset=utf-8")
            return
        url = urlsplit(self.path)
        if url.path == '/vault':
            self.respond(HTTPStatus.FOUND, '', location='/?library=primary&view=vault')
            return
        if url.path == "/cli_update/status" and not DESKTOP:
            self.respond_json(HTTPStatus.OK, {"version": self.server.running_version})
            return
        if url.path == "/sync_jobs":
            self.show_inline_sync_jobs()
            return
        if url.path == "/api/quotas":
            self.respond_json(HTTPStatus.OK, self._quota_service().status_payload())
            return
        self._run_for_environment(self._get, url)

    def _get(self, url):
        if url.path == "/quick_search":
            self.handle_quick_search(parse_qs(url.query, max_num_fields=8))
            return
        if url.path == "/version_diff":
            self.handle_version_diff(parse_qs(url.query, max_num_fields=6))
            return
        if url.path == "/sync_progress":
            self.show_sync_progress(parse_qs(url.query).get("job", [""])[0])
            return
        if url.path == "/style.css":
            self.respond(HTTPStatus.OK, load_style(), "text/css; charset=utf-8")
            return
        if url.path == "/appearance.js":
            self.respond(HTTPStatus.OK, (APP / "js" / "appearance.js").read_bytes(),
                         "application/javascript; charset=utf-8")
            return
        if url.path == "/app.js":
            self.respond(HTTPStatus.OK, load_script(), "application/javascript; charset=utf-8")
            return
        if url.path != "/":
            self.respond(HTTPStatus.NOT_FOUND, "", "text/plain; charset=utf-8")
            return
        key = "primary"
        try:
            params = parse_qs(url.query, max_num_fields=18)
            requested_key = params.get("library", ["primary"])[0]
            if requested_key not in self.libraries:
                self.respond(HTTPStatus.BAD_REQUEST, "记忆库不存在或已解除挂载，请重新选择。", "text/plain; charset=utf-8")
                return
            key = requested_key
            tab = "skills" if params.get("tab", [""])[0] == "skills" else "memory"
            filters = MemoryFilters.parse({k: v[0] for k, v in params.items()})
            cat = params.get("cat", [""])[0]
            sk_state = params.get("sk_state", ["all"])[0]
            skill_slug = params.get("skill", [""])[0]
            sub_doc = params.get("doc", [""])[0]
            view = params.get("view", [""])[0]
            topic_path = params.get("topic", [""])[0]
            reviews = [(field, value) for field in ("proposal", "upkeep", "sync_issue")
                       for value in params.get(field, ())]
            if reviews and (len(reviews) != 1 or filters.lens != "attention" or filters.env == "other"
                            or tab != "memory" or view or topic_path or "entry" in params or "raw" in params
                            or len(params.get("library", ())) > 1 or len(reviews[0][1]) > 160
                            or (reviews[0][0] == "proposal" and key != "primary")
                            or (reviews[0][0] == "sync_issue" and reviews[0][1] != "1")):
                raise InvalidEntry("请从待我关注重新选择一项。")
            import_client = params.get("client", ["codex"])[0]
            raw_mode = params.get("raw", [""])[0] == "1"
            if view == "sessions":
                if key != "primary" or self.libraries[key].role != "personal":
                    raise InvalidEntry("筛选条件无效。")
                self.respond(HTTPStatus.SEE_OTHER, "", location=query(library=key, view="clients") + "#session-search-settings")
                return
            if (
                (cat and cat not in SKILL_CATS)
                or sk_state not in {"all", "enabled", "disabled"}
                or view not in {"", "new", "edit", "edit_topic", "index", "edit_index", "sync_hub", "conflicts",
                                "clients", "memory_import", "l0_review", "upkeep", "activity", "quotas", "vault"}
                or (view == 'vault' and (key != 'primary' or self.libraries[key].role != 'personal' or tab != 'memory' or topic_path or 'entry' in params))
                or (view == "memory_import" and (key != "primary" or tab != "memory" or import_client not in memory_import.CLIENTS))
                or (view == "l0_review" and (key != "primary" or tab != "memory"))
            ):
                raise InvalidEntry("筛选条件无效。")
            name = params.get("entry", [""])[0]
            library = self.libraries[key]
            starter = params.get("starter", [""])[0]
            if starter:
                # A template only seeds a new GET. POST retries keep the user's edited draft.
                template = STARTERS.get(starter)
                if (not template or template.layer not in library.allowed_layers or library.is_readonly
                        or view != "new" or tab != "memory" or name or topic_path
                        or filters.source == "user" or filters.env == "other"):
                    raise InvalidEntry("当前记忆库不支持此模板。")
                entry = Entry(layer=template.layer, body=template.body)
            else:
                entry = library.read(name) if (name and tab == "memory") else Entry(layer=filters.layer or "L2")
        except (ValueError, OSError):
            self.page(HTTPStatus.BAD_REQUEST, key=key, error="无法打开条目，请重新选择。")
            return
        notices = {
            "saved": "个人手记已保存。",
            "topic_saved": "记忆已保存并同步更新 MEMORY.md 索引。",
            "topic_verified": "已将该记忆标记为今日核实。",
            "scope_local": "已设为仅本环境适用。",
            "scope_global": "已设为跨环境通用。",
            "topic_archived": "记忆已移入 L4 事故归档并同步更新索引。",
            "index_saved": "MEMORY.md 规范与索引已保存。",
            "deleted": "记忆条目已移除（已在本机回收站保留安全备份）。",
            "archived": "手记已归档。",
            "restored": "手记已恢复生效。",
            "version_restored": "历史版本已恢复为当前内容（原内容已另存为新备份）。",
            "connected": "客户端配置已保存。请重启对应客户端，在读写动态中查看实际调用。",
            "claude-desktop_connected": "Claude Desktop 配置已保存。请重启 Claude Desktop 并在新会话中试用 Unified Memory。",
            "workbuddy_connected": "WorkBuddy 配置已保存。如果当前会话还看不到记忆工具，请重新打开 WorkBuddy 会话。",
            "gemini_connected": "Gemini CLI 配置已保存。请重新打开 Gemini CLI，用 gemini mcp list 核对 unified-memory。已有信任、MCP 启用状态、Skills 与 Hooks 禁用设置均保留；需要使用时请按自己的选择启用。",
            "deepseek_connected": "DeepSeek Harness 配置已保存。重启 Harness 后，在新会话中试用 Unified Memory。",
            "defaults_saved": "全局配置已保存。已接入的客户端保持原有配置。",
            "activation_saved": "记忆启用方式已保存并同步到已接入客户端。请重启客户端或打开新会话，使规则与 MCP 提示生效。",
            "session_saved": "历史会话回查设置已保存。新会话或重连 MCP 后立即生效。",
            "session_indexed": "历史会话索引已更新。",
            "disconnected": "客户端接入已干净移除，原备份已还原。",
            "doctored": "自检完成，所有可自动修复项已同步对齐。",
            "skill_enabled": "技能已启用并同步到已连通客户端。",
            "skill_disabled": "技能已停用并从已连通客户端卸载。",
            "synced": "Git 同步完成。",
            "synced_conflicts": "已合并远端更新，发现正文冲突副本，请前往冲突对比页合并后再推送。",
            "index_rebuilt": "MEMORY.md 索引已按磁盘条目重新生成。",
            "remote_readable": "读取连接成功。远端仓库可访问，本次测试未上传记忆。",
            "sync_setup_saved": "地址、分支和自动同步设置已保存。本次没有发起同步。",
            "mount_added": "共享记忆库已挂载生效，顶栏可直接切换。",
            "description_saved": "记忆库描述已保存。",
            "mount_updated": "共享库挂载设置已更新。",
            "mount_removed": "已解除挂载（本地目录与文件已完整保留）。",
            "conflict_resolved": "冲突已解决并清理冲突副本。",
            "topic_shared": "已将该个人记忆分享到目标共享库。",
            "memory_import_approved": "已将确认后的记忆归入个人记忆库。",
            "import_pending": "已加入待确认列表，请核对内容和类别后再归入记忆库。",
            "import_unchanged": "已找到相同内容，本次没有新增待确认记忆。",
            "l0_approved": "L0 操作约束已确认生效并写入 constraints/。",
            "l0_rejected": "已拒绝并丢弃该条 L0 约束提案，现有约束未改动。",
            "upkeep_applied": "整理建议已应用（原内容已在本机回收站保留历史版本备份）。",
            "upkeep_dismissed": "已忽略该条整理建议（条目内容变化后会重新评估）。",
            "upkeep_reset": "已恢复所有被忽略的整理建议。",
            "quotas_saved": "Agent 用量设置已保存。",
            "quotas_cleared": "本地 Agent 用量扫描缓存已清除。",
            "quotas_refreshed": "已重新扫描本机各 Agent 日志。",
        }
        notice = notices.get(params.get("notice", [""])[0], "")
        self.page(
            entry=entry,
            key=key,
            tab=tab,
            **filters.page_args(),
            cat=cat,
            sk_state=sk_state,
            skill_slug=skill_slug,
            sub_doc=sub_doc,
            view=view,
            topic_path=topic_path,
            review=reviews[0] if reviews else None,
            raw_mode=raw_mode,
            notice=notice,
            import_client=import_client,
        )

    def do_POST(self):
        origin = self.headers.get("Origin")
        expected_origin = f"http://127.0.0.1:{self.server.server_port}"
        if not self.known_host() or (origin and origin != expected_origin):
            self.respond(HTTPStatus.FORBIDDEN, "请求来源无效。", "text/plain; charset=utf-8")
            return
        allowed_routes = {
            "/vault",
            "/save",
            "/save_index",
            "/archive_topic",
            "/verify_topic",
            "/verify_note",
            "/change_scope",
            "/preview_markdown",
            "/delete",
            "/archive",
            "/restore",
            "/agent",
            "/doctor",
            "/skill",
            "/sync",
            "/sync_test",
            "/rebuild_index",
            "/sync_setup",
            "/mount_add",
            "/mount_update",
            "/library_description",
            "/mount_remove",
            "/resolve_conflict",
            "/restore_version",
            "/share_topic",
            "/memory_import",
            "/l0_review",
            "/upkeep",
            "/cli_update",
            "/api/quotas/refresh",
            "/api/quotas/agy",
            "/api/quotas/config",
            "/api/quotas/clear",
        }
        if self.path not in allowed_routes:
            self.respond(HTTPStatus.NOT_FOUND, "", "text/plain; charset=utf-8")
            return
        self._run_for_environment(self._post)

    def _post(self):
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.page(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, error="请使用页面上的表单。")
            return
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 < size <= MAX_POST:
                raise ValueError
            params = parse_qs(
                self.rfile.read(size).decode("utf-8"),
                keep_blank_values=True,
                max_num_fields=32,
                errors="strict",
            )
            if any(len(values) != 1 for values in params.values()):
                raise ValueError
            fields = {k: v[0] for k, v in params.items()}
        except (ValueError, TimeoutError):
            self.page(HTTPStatus.BAD_REQUEST, error="表单无效或超出大小限制。")
            return
        if not secrets.compare_digest(
            fields.get("csrf", "").encode("utf-8"), self.server.token.encode("ascii")
        ):
            if self.wants_editor_reply():
                self.respond_json(HTTPStatus.FORBIDDEN, {"error": "请刷新页面后重试。"})
            else:
                self.respond(HTTPStatus.FORBIDDEN, "请刷新页面后重试。", "text/plain; charset=utf-8")
            return

        if self.path in {"/l0_review", "/upkeep", "/verify_topic", "/verify_note"}:
            library = self.libraries.get(fields.get("library"))
            if (not library or not fields.get("mount_revision")
                    or fields.get("environment_id") != environment_scope.current_environment_id()):
                self.page(HTTPStatus.CONFLICT, error="请刷新后重新核对记忆库和环境编号。")
                return
            if library.is_readonly or library.store.mode != "rw":
                self.page(HTTPStatus.CONFLICT, key=fields["library"], error="记忆库为只读挂载，不能执行此操作。")
                return
        if "library" in fields:
            library = self.libraries.get(fields["library"])
            if library is None or ("mount_revision" in fields and
                                   fields["mount_revision"] != library_actions.mount_revision(library)):
                message = "记忆库不存在或挂载已变化，请刷新后重新选择。"
                if self.wants_inline_sync() or self.wants_editor_reply() or self.path == "/preview_markdown":
                    self.respond_json(HTTPStatus.CONFLICT, {"error": message})
                else:
                    self.respond(HTTPStatus.CONFLICT, message, "text/plain; charset=utf-8")
                return
        try:
            self._return_filters = MemoryFilters.parse({
                k[7:]: v for k, v in fields.items() if k.startswith("return_")
            })
        except InvalidEntry as exc:
            self.page(HTTPStatus.BAD_REQUEST, error=str(exc))
            return
        self._draft_memory_scope = fields.get("memory_scope", "")
        if self.path == '/vault':
            key = fields.get('library', 'primary')
            if key != 'primary' or getattr(self.libraries.get(key), 'role', '') != 'personal':
                self.respond(HTTPStatus.FORBIDDEN, '密钥箱仅在个人统一记忆中使用。', 'text/plain; charset=utf-8')
                return
            target = 'sync_hub' if fields.get('op') in ('configure', 'disable') else 'vault'
            try:
                result = vault_view.action(fields)
                self.page(key=key, view=target, vault_result=result, notice='密钥箱操作完成，密码未缓存。')
            except (ValueError, OSError, subprocess.SubprocessError):
                self.page(HTTPStatus.BAD_REQUEST, key=key, view=target, error='密钥箱操作未完成。请检查密码、条目 ID、JSON 内容及同步状态；远端若有更新，先保留本地修改再处理冲突。')
            return
        if self.path == "/memory_import":
            self.handle_memory_import(fields)
            return
        if self.path == "/cli_update":
            self.handle_cli_update(fields)
            return
        if self.path == "/api/quotas/agy":
            # A dedicated request thread keeps file polling and navigation responsive.
            result = agent_quota.refresh_agy(home=getattr(self.server, "agent_home", None),
                                             manual=fields.get("manual") == "1")
            self.respond_json(HTTPStatus.OK, {"refresh": result,
                                             "state": self._quota_service().status_payload(chart_period=True, scan=False)})
            return
        if self.path == "/api/quotas/refresh":
            self.handle_quota_refresh(fields)
            return
        if self.path == "/api/quotas/config":
            self.handle_quota_config(fields)
            return
        if self.path == "/api/quotas/clear":
            self.handle_quota_clear(fields)
            return
        if self.path == "/l0_review":
            self.handle_l0_review(fields)
            return
        if self.path == "/upkeep":
            self.handle_upkeep(fields)
            return
        if self.path == "/skill":
            self.handle_skill(fields)
            return
        if self.path in {
            "/agent",
            "/doctor",
            "/sync",
            "/sync_test",
            "/rebuild_index",
            "/sync_setup",
            "/mount_add",
            "/mount_update",
            "/library_description",
            "/mount_remove",
            "/resolve_conflict",
            "/share_topic",
        }:
            self.handle_control_action(fields)
            return
        if self.path == "/save_index":
            self.handle_save_index(fields)
            return
        if self.path == "/archive_topic":
            self.handle_archive_topic(fields)
            return
        if self.path == "/verify_note":
            key = fields.get("library", "primary")
            name = fields.get("name", "")
            try:
                self.libraries[key].verify_note(name, fields.get("revision", ""))
            except StaleEntry:
                self.page(HTTPStatus.CONFLICT, key=key, error="手记已变化，请刷新后重新核实。")
                return
            except (ValueError, OSError) as exc:
                self.page(HTTPStatus.BAD_REQUEST, key=key, error=str(exc))
                return
            if fields.get("return_review") == "1":
                self.respond(HTTPStatus.SEE_OTHER, "", location=self._review_location(key, "topic_verified"))
                return
            location = query(library=key, entry=name, notice="topic_verified", **self._return_filters.params())
            self.respond(HTTPStatus.SEE_OTHER, "", location=location + "#feedback")
            return
        if self.path == "/verify_topic":
            self.handle_verify_topic(fields)
            return
        if self.path == "/change_scope":
            self.handle_change_scope(fields)
            return
        if self.path == "/preview_markdown":
            self.handle_preview_markdown(fields)
            return
        if self.path == "/restore_version":
            self.handle_restore_version(fields)
            return
        if self.path == "/delete":
            self.handle_delete(fields)
            return
        self.update_entry(fields)

    def handle_memory_import(self, fields):
        library = self.libraries["primary"]
        selected = fields.get("import_id", "")
        client = fields.get("client", "codex")
        if client not in memory_import.CLIENTS:
            self.page(HTTPStatus.BAD_REQUEST, view="clients", error="不支持的客户端。")
            return
        draft = None
        op = fields.get("op")
        try:
            if op in {"import", "text"}:
                if op == "import":
                    report = memory_import.import_memories(library.root, client, home=self.server.agent_home)
                else:
                    report = memory_import.import_text(library.root, client, fields.get("title", ""), fields.get("body", ""))
                    if self.wants_editor_reply():
                        notice = "import_pending" if report["added"] or report["updated"] else "import_unchanged"
                        target = query(view="memory_import", client=client, notice=notice) + "#feedback"
                        self.respond(HTTPStatus.SEE_OTHER, "", location=target)
                        return
                name = memory_import.CLIENTS[client]
                if report["found"]:
                    notice = f'找到 {report["found"]} 条 {name} 记忆，新增 {report["added"]} 条，更新 {report["updated"]} 条。'
                else:
                    notice = f"未发现可直接导入的 {name} 记忆。可选择文件或粘贴原文。"
                self.page(view="memory_import", import_client=client, notice=notice, error=" ".join(report["warnings"]))
                return
            if op != "approve":
                raise InvalidEntry("未知的记忆导入操作。")
            draft = {name: fields.get(name, "").strip() for name in ("layer", "title", "description", "body", "merge_target")}
            saved = approve_import(
                library,
                client,
                selected,
                fields.get("revision", ""),
                {k: v for k, v in draft.items() if k != "merge_target"},
                merge_target=draft.get("merge_target", ""),
            )
            target = query(topic=saved, notice="memory_import_approved") + "#detail-title"
            self.respond(HTTPStatus.SEE_OTHER, "", location=target)
        except (ValueError, OSError, StaleEntry) as exc:
            message = "目标条目已变化，请重新核对后导入。" if isinstance(exc, StaleEntry) else str(exc)
            self.page(HTTPStatus.CONFLICT, view="memory_import", topic_path=selected, error=message,
                      import_draft=draft, import_client=client)

    def _review_location(self, key, notice):
        return query(library=key, notice=notice, **self._return_filters.params()) + "#feedback"

    def handle_l0_review(self, fields):
        key = fields["library"]
        library = self.libraries[key]
        in_queue = fields.get("return_review") == "1"
        return_fields = ""
        if in_queue:
            return_fields = hidden("mount_revision", fields["mount_revision"]) + "".join(
                hidden("return_" + k, v) for k, v in self._return_filters.params().items())
        try:
            result = review_proposal(self.server.token, key, library, fields, return_fields=return_fields)
            if fields.get("op") == "preview":
                html, digest = result
                if self.wants_editor_reply():
                    self.respond_json(HTTPStatus.OK, {"preview_html": html, "preview_digest": digest})
                else:
                    back_url = escape(query(library=key, view="l0_review"))
                    self.respond(HTTPStatus.OK, f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>修订预览 · Unified Memory</title><script src="/appearance.js"></script>
  <link rel="stylesheet" href="/style.css"></head>
<body class="standalone-task">
  <main class="l0-review-panel revision-page">
    <header class="task-heading"><div>{BRAND}<h1>修订预览</h1></div>
      <a class="btn btn-secondary" href="{back_url}">返回待审批</a></header>
    <p class="task-caption">本次修订尚未生效。请先核对下方差异，再决定是否批准。</p>
    {html}
  </main>
</body></html>""")
                return
            if fields["op"] == "approve":
                notice = "l0_approved"
                target = query(library=key, topic=result["path"], notice=notice) + "#detail-title"
            else:
                notice = "l0_rejected"
                target = query(library=key, view="l0_review", notice=notice) + "#feedback"
            self.respond(HTTPStatus.SEE_OTHER, "", location=self._review_location(key, notice) if in_queue else target)
        except (ValueError, OSError, RuntimeError) as exc:
            self.page(HTTPStatus.CONFLICT, key=key, view="l0_review", error=f"操作未完成：{exc}")

    def handle_upkeep(self, fields):
        key = fields["library"]
        library = self.libraries[key]
        op = fields.get("op", "")
        sid = fields.get("suggestion_id", "").strip()
        fingerprint = fields.get("fingerprint", "").strip()
        agent_home = getattr(self.server, "agent_home", None)
        try:
            if op in {"apply", "dismiss"}:
                if not sid or not fingerprint:
                    raise InvalidEntry("缺少建议编号或版本，请刷新后重试。")
                action = upkeep.apply_suggestion if op == "apply" else upkeep.dismiss_reviewed
                action(library.store, sid, expected_fingerprint=fingerprint, audit_home=agent_home)
                notice = "upkeep_applied" if op == "apply" else "upkeep_dismissed"
            elif op == "reset_dismissed":
                upkeep.reset_dismissed(library.root, sid)
                notice = "upkeep_reset"
            else:
                raise InvalidEntry("未知的整理日报操作。")
            target = query(library=key, view="upkeep", notice=notice) + "#feedback"
            if fields.get("return_review") == "1":
                target = self._review_location(key, notice)
            self.respond(HTTPStatus.SEE_OTHER, "", location=target)
        except (ValueError, OSError, RuntimeError) as exc:
            self.page(HTTPStatus.CONFLICT, key=key, view="upkeep", error=f"操作未完成：{exc}")

    def start_sync_action(self, key, read_only, tab, return_view):
        library = self.libraries[key]
        cfg = library.sync_config or {}
        remote = cfg.get("remote") or "origin"
        remote_url = sync_git.git_status(library.root, remote=remote).get("remote_url") or ""
        interactive = sync_git.github_browser_login(remote_url)

        def perform():
            if read_only:
                sync_git.test_remote_access(library.root, remote, browser_login=interactive)
                return query(library=key, view="sync_hub", notice="remote_readable")
            result = sync_git.sync(library.root, remote=remote, branch=cfg.get("branch") or "", mode=library.mode)
            if cfg.get("auto_push") and library.mode == "rw":
                record_external_result(library.root, result=result, reason="manual sync")
            if result.get("status") == "scope_conflict":
                raise InvalidEntry(result.get("error") or "环境范围冲突，已停止同步。")
            if result.get("status") == "needs_manual_merge":
                return query(library=key, view="conflicts", notice="synced_conflicts")
            return query(library=key, tab=tab, view=return_view, notice="synced")

        self.run_sync_job(key, "验证连接" if read_only else "同步", interactive, perform)

    def wants_inline_sync(self):
        return self.path in {"/sync", "/sync_setup"} and self.headers.get("Accept") == "application/json"

    def respond_json(self, status, data):
        self.respond(status, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    def _wants_json(self):
        return "application/json" in (self.headers.get("Accept") or "")

    def handle_quota_refresh(self, fields):
        svc = self._quota_service()
        result = svc.trigger_refresh(manual=fields.get("auto", "") != "1")
        state = svc.status_payload(chart_period=True, scan=False)
        if self._wants_json():
            self.respond_json(HTTPStatus.OK, {"ok": True, "refresh": result, "state": state})
            return
        key = fields.get("library", "primary")
        self.respond(HTTPStatus.SEE_OTHER, "", location=query(library=key, view="quotas", notice="quotas_refreshed") + "#feedback")

    def handle_quota_config(self, fields):
        svc = self._quota_service()
        agent_home = getattr(self.server, "agent_home", None)
        enabled_raw = fields.get("enabled")
        enabled = None if enabled_raw is None else (enabled_raw in {"1", "true", "on"})
        poll_sec = None
        if "poll_interval_sec" in fields and fields["poll_interval_sec"] != "":
            try:
                poll_sec = int(fields["poll_interval_sec"])
            except ValueError:
                poll_sec = agent_quota.DEFAULT_POLL_INTERVAL_SEC
        lookback_days = None
        if "lookback_days" in fields and fields["lookback_days"] != "":
            try:
                lookback_days = int(fields["lookback_days"])
            except ValueError:
                lookback_days = agent_quota.DEFAULT_LOOKBACK_DAYS
        warn_pct = None
        if "warn_used_percent" in fields and fields["warn_used_percent"] != "":
            try:
                warn_pct = int(fields["warn_used_percent"])
            except ValueError:
                warn_pct = agent_quota.DEFAULT_WARN_USED_PERCENT
        metric = fields.get("display_metric") or None
        providers = None
        if fields.get("providers_present") == "1":
            providers = {
                pid: (fields.get(f"provider_{pid}") in {"1", "true", "on"})
                for pid in agent_quota.PROVIDER_ORDER
            }
        cfg = agent_quota.update_config(
            enabled=enabled,
            agy_usage_enabled=(fields.get("agy_usage_enabled") == "1" if providers is not None else None),
            poll_interval_sec=poll_sec,
            lookback_days=lookback_days,
            warn_used_percent=warn_pct,
            display_metric=metric,
            providers=providers,
            home=agent_home,
        )
        state = svc.status_payload(chart_period=True, scan=bool(cfg["enabled"]))
        if self._wants_json():
            self.respond_json(HTTPStatus.OK, {"ok": True, "config": cfg, "state": state})
            return
        key = fields.get("library", "primary")
        self.respond(HTTPStatus.SEE_OTHER, "", location=query(library=key, view="quotas", notice="quotas_saved") + "#feedback")

    def handle_quota_clear(self, fields):
        agent_home = getattr(self.server, "agent_home", None)
        cleared = agent_quota.clear_cache(home=agent_home)
        if self._wants_json():
            self.respond_json(HTTPStatus.OK, {"ok": True, "cleared": cleared, "state": self._quota_service().status_payload(chart_period=True, scan=False)})
            return
        key = fields.get("library", "primary")
        self.respond(HTTPStatus.SEE_OTHER, "", location=query(library=key, view="quotas", notice="quotas_cleared") + "#feedback")

    def handle_cli_update(self, fields):
        action = fields.get("action")
        version = fields.get("version", "")
        if DESKTOP:
            self.respond_json(HTTPStatus.FORBIDDEN, {"error": "请在桌面应用菜单中检查更新。"})
            return
        if action not in {"check", "install"} or (action == "install" and not cli_updater.parse_version(version)):
            self.respond_json(HTTPStatus.BAD_REQUEST, {"error": "请先检查更新并选择版本。"})
            return

        lock = self.server.cli_update_lock
        if not lock.acquire(blocking=False):
            self.respond_json(HTTPStatus.CONFLICT, {"error": "已有更新操作正在运行，请稍后重试。"})
            return
        restart = installing = False
        try:
            if self.server.restart_requested:
                self.respond_json(HTTPStatus.CONFLICT, {"error": "网页管理端正在重启。"})
                return
            if action == "install":
                target = cli_updater.inspect_install_target(ROOT_DIR)
                if not target["can_replace"]:
                    self.respond_json(HTTPStatus.FORBIDDEN, {"error": target["reason"]})
                    return
                with self._sync_jobs_lock():
                    installing = all(job.outcome.done() for job in self.server.sync_jobs.values())
                    self.server.cli_installing = installing
                if not installing:
                    self.respond_json(HTTPStatus.CONFLICT, {"error": "正在同步记忆库，请在同步结束后更新。"})
                    return
            report = cli_updater.check_or_upgrade(
                framework_root=ROOT_DIR, apply=action == "install", expected_version=version,
                verify_manager=True,
            )
            installed = report.get("to_version", report["current_version"])
            restart_required = report["can_replace"] and installed != self.server.running_version
            restart = action == "install" and restart_required
            if restart:
                self.server.restart_requested = True
            self.respond_json(HTTPStatus.OK, {
                **{key: report[key] for key in ("current_version", "latest_version", "update_available", "can_replace", "reason")},
                "restart_required": restart_required,
                "restart_version": installed if restart else "",
                "warning": report.get("warning", ""),
            })
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
            if not restart:
                self.respond_json(HTTPStatus.CONFLICT, {"error": str(exc)})
        finally:
            if installing and not restart:
                with self._sync_jobs_lock():
                    self.server.cli_installing = False
            lock.release()
            if restart:
                self.server.shutdown()

    def run_sync_job(self, key, action, interactive, perform):
        inline = self.wants_inline_sync()
        jobs = self.server.sync_jobs
        with self._sync_jobs_lock():
            if getattr(self.server, "cli_installing", False):
                raise InvalidEntry("正在更新 CLI，网页恢复后可重新同步。")
            now = time.time()
            for old_key, old_job in list(jobs.items()):
                if (
                    old_job.outcome.done()
                    and old_job.created_at
                    and now - old_job.created_at > self.SYNC_JOB_TTL_SECONDS
                ):
                    jobs.pop(old_key, None)
            previous = jobs.get(key)
            if previous and not previous.outcome.done():
                if previous.action != action:
                    raise InvalidEntry("这个库正在验证连接或同步，请待当前操作完成后重试。")
                job = replace(previous, inline=True) if inline else previous
                jobs[key] = job
                start_thread = False
                run_direct = False
            elif not interactive and not inline:
                job = None
                start_thread = False
                run_direct = True
            else:
                job = SyncJob(secrets.token_hex(16), Future(), action, interactive, inline, now)
                jobs[key] = job
                start_thread = True
                run_direct = False
        if run_direct:
            self.respond(HTTPStatus.SEE_OTHER, "", location=perform() + "#feedback")
            return
        if start_thread:
            def run():
                try:
                    job.outcome.set_result(perform())
                except Exception as exc:
                    job.outcome.set_exception(exc)

            threading.Thread(target=run, daemon=True, name="library-sync").start()
        if inline:
            self.respond_json(HTTPStatus.ACCEPTED, {"id": job.identifier})
        else:
            self.respond(HTTPStatus.SEE_OTHER, "", location="/sync_progress?job=" + job.identifier)

    def show_inline_sync_jobs(self):
        jobs = []
        for key, job in self._sync_jobs_snapshot():
            if not job.inline:
                continue
            library = self.libraries.get(key)
            destination = query(library=key if library else "primary", view="sync_hub")
            status = {"id": job.identifier, "label": library.label if library else "记忆库"}
            if not job.outcome.done():
                message = "如果浏览器打开了 GitHub 授权页，请在浏览器中完成。" if job.interactive else "可以继续使用记忆库。"
                status.update(state="running", title="正在同步", message=message)
            elif job.outcome.exception() is not None:
                status.update(state="error", title="同步未完成", message=str(job.outcome.exception()),
                              link=destination, link_text="返回同步")
            else:
                result = job.outcome.result()
                if parse_qs(urlsplit(result).query).get("notice") == ["synced_conflicts"]:
                    status.update(state="conflict", title="同步有冲突", link=result + "#feedback", link_text="处理冲突")
                else:
                    status.update(state="success", title="同步完成", link=destination, link_text="查看同步")
            jobs.append(status)
        self.respond_json(HTTPStatus.OK, jobs)

    def handle_quick_search(self, params):
        q = (params.get("q", [""])[0] or "").strip()[:120]
        active_key = params.get("library", ["primary"])[0]
        if active_key not in self.libraries:
            self.respond_json(HTTPStatus.NOT_FOUND, {"error": "记忆库已变化，请刷新后重新选择。"})
            return
        items = []
        active_lib = self.libraries[active_key]
        # Use the current request's libraries. Reloading mounts halfway through
        # a search could direct a result or a command to a different library.
        stores = [lib.store for lib in self.libraries.values()]
        labels = {lib.library_id: (key, lib.label) for key, lib in self.libraries.items()}
        try:
            if q:
                hits = engine.WorkspaceStore.search_stores(
                    stores, q, limit=12, include_archived=True, include_expired=True,
                )
            else:
                hits = engine.WorkspaceStore.list_stores(stores, limit=10, include_expired=True)
        except (OSError, ValueError):
            self.respond_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "暂时无法检索记忆库，请检查挂载状态。"})
            return
        for hit in hits:
            lib_key, lib_label = labels[hit["library"]]
            rel_path = hit["path"]
            target = ({"entry": Path(rel_path).stem} if rel_path.startswith("user-managed/")
                      else {"topic": rel_path})
            items.append({
                "title": hit.get("title") or rel_path,
                "description": hit.get("description") or hit.get("snippet") or "",
                "layer": hit.get("layer") or "",
                "library": lib_label,
                "ref": rel_path,
                "href": query(library=lib_key, **target) + "#detail-title",
                "expired": bool(hit.get("expired")),
                "fuzzy": hit.get("match") == "fuzzy",
            })
        actions = []
        if not active_lib.is_readonly:
            actions.append({"title": "新建记忆", "subtitle": f"写入 {active_lib.label}", "href": query(library=active_key, view="new") + "#detail-title", "shortcut": "⌘N"})
        actions.append({"title": "读写动态与体检", "subtitle": "查看 AI 调用、7 天趋势与一键修复", "href": query(library=active_key, view="activity")})
        actions.extend(
            [
                {"title": "客户端接入", "subtitle": "管理 Claude / Codex / Cursor / Claude Desktop", "href": query(library=active_key, view="clients")},
                {"title": "共享与 Git 同步", "subtitle": "查看个人同步与团队共享记忆库", "href": query(library=active_key, view="sync_hub")},
                {"title": "Skills 技能中心", "subtitle": "启用或停用跨客户端共享技能", "href": query(library=active_key, tab="skills")},
                {"title": "查看 MEMORY.md 规范与索引", "subtitle": active_lib.label, "href": query(library=active_key, view="index") + "#detail-title"},
            ]
        )
        # A localized command palette filters the same permitted actions by translated label.
        if q and params.get("all_actions") != ["1"]:
            ql = q.casefold()
            actions = [a for a in actions if ql in a["title"].casefold() or ql in a["subtitle"].casefold()]
        self.respond_json(HTTPStatus.OK, {"query": q, "library": active_key, "items": items, "actions": actions})

    def handle_version_diff(self, params):
        key = params.get("library", ["primary"])[0]
        version = (params.get("version", [""])[0] or "").strip()
        library = self.libraries.get(key)
        if library is None:
            self.respond_json(HTTPStatus.NOT_FOUND, {"error": "记忆库不存在。"})
            return
        try:
            payload = library.version_diff(version)
        except (ValueError, OSError) as exc:
            self.respond_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        self.respond_json(HTTPStatus.OK, payload)

    def show_sync_progress(self, job_id):
        for key, job in self._sync_jobs_snapshot():
            if job.identifier != job_id:
                continue
            if not job.outcome.done():
                # A POST redirect inherits the form's #feedback. Poll a fragment-free URL
                # so Chromium requests the job result instead of scrolling the same page.
                progress_url = "/sync_progress?" + urlencode({"job": job.identifier})
                title = escape(f"正在{job.action}")
                back_url = escape(query(library=key if key in self.libraries else "primary", view="sync_hub"))
                content = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="refresh" content="2;url={progress_url}">
  <script src="/appearance.js"></script>
  <link rel="stylesheet" href="/style.css">
  <title>{title} · Unified Memory</title>
</head>
<body>
  <main class="sync-progress">
    <section class="sync-progress-card" aria-labelledby="sync-progress-title">
      <header class="sync-progress-header">
        <span class="sync-progress-icon">{glyph('sync', 23)}</span>
        <div>
          <h1 id="sync-progress-title">{title}</h1>
          <p class="task-caption">正在连接远端仓库，本页会自动刷新。</p>
        </div>
      </header>
      <div class="sync-progress-track" role="progressbar" aria-labelledby="sync-progress-title"></div>
      <aside class="sync-progress-help" aria-labelledby="sync-auth-title">
        <h2 id="sync-auth-title">{glyph('shield', 18)} GitHub 授权</h2>
        <p>如果浏览器打开了授权页，请在该页面完成确认。返回工作台后可以继续查看同步状态。</p>
      </aside>
      <div class="sync-progress-actions">
        <a class="btn btn-ghost" href="{progress_url}">查看最新状态</a>
        <a class="btn btn-secondary" href="{back_url}">返回共享与同步</a>
      </div>
    </section>
  </main>
</body>
</html>"""
                self.respond(HTTPStatus.OK, content)
            else:
                try:
                    location = job.outcome.result()
                except Exception as exc:
                    self.page(HTTPStatus.CONFLICT, key=key if key in self.libraries else "primary",
                              view="sync_hub", error=f"操作未完成：{exc}")
                else:
                    self.respond(HTTPStatus.SEE_OTHER, "", location=location + "#feedback")
            return
        self.respond(HTTPStatus.SEE_OTHER, "", location=query(view="sync_hub"))

    def handle_skill(self, fields):
        import memoryctl

        key = fields.get("library", "primary")
        folder = fields.get("folder", "")
        op = fields.get("op", "")
        cat, state = fields.get("cat", ""), fields.get("sk_state", "all")
        if (key not in self.libraries or (cat and cat not in SKILL_CATS)
                or state not in {"all", "enabled", "disabled"} or op not in {"enable", "disable"}):
            self.page(HTTPStatus.BAD_REQUEST, tab="skills", error="技能操作或筛选条件无效。")
            return
        slug = "" if folder == "all" else folder
        q = fields.get("q", "").strip()[:120]
        doc = fields.get("doc", "") if slug else ""
        raw = fields.get("raw") == "1"
        try:
            if key != "primary":
                raise InvalidEntry("请在个人库管理本机技能的启用状态。")
            memoryctl.set_skill_enabled(folder, op == "enable", home=getattr(self.server, "agent_home", None))
        except (RuntimeError, ValueError, OSError, SystemExit) as exc:
            self.page(HTTPStatus.CONFLICT, key=key, tab="skills", q=q, cat=cat, sk_state=state,
                      skill_slug=slug, sub_doc=doc, raw_mode=raw, error=f"操作未完成：{exc}")
            return
        loc = query(library=key, tab="skills", skill=slug, q=q, cat=cat, sk_state="" if state == "all" else state,
                    doc=doc, raw="1" if raw else "", notice="skill_enabled" if op == "enable" else "skill_disabled")
        self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")

    def handle_control_action(self, fields):
        import memoryctl

        key = fields.get("library", "primary")
        return_tab = "skills" if fields.get("tab") == "skills" else ""
        agent_home = getattr(self.server, "agent_home", None)
        try:
            if self.path in {"/sync_setup", "/mount_add", "/mount_update", "/mount_remove", "/library_description"}:
                target = fields.get("target_library") or fields.get("mount_id")
                target = "primary" if target == "personal" else target
                if self.path == "/library_description":
                    target = key
                for job_key, job in self._sync_jobs_snapshot():
                    if not job.outcome.done() and (job.action == "挂载共享库" or job_key == target):
                        raise InvalidEntry("正在连接或同步，请完成后再修改仓库配置。")
            if self.path == "/library_description":
                if (not fields.get("mount_revision") or "library" not in fields
                        or "description" not in fields or "previous_description" not in fields):
                    raise InvalidEntry("请刷新页面后重试。")
                self.libraries[key].store.save_library_description(
                    fields["description"], fields["previous_description"])
                loc = query(library=key, view="sync_hub", notice="description_saved")
                self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
                return
            if self.path == "/rebuild_index":
                lib_obj = self.libraries[key]
                lib_obj._ensure_writable()
                sync_git.rebuild_index(lib_obj.root)
                return_view = fields.get("return_view", "")
                loc = query(library=key, tab=return_tab, view=return_view, notice="index_rebuilt")
                self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
                return
            if self.path in {"/sync", "/sync_test"}:
                self.start_sync_action(key, self.path == "/sync_test", return_tab, fields.get("return_view", ""))
                return
            if self.path == "/sync_setup":
                target_lib = fields.get("target_library", "personal").strip() or "personal"
                remote_url = fields.get("remote_url", "").strip()
                if not remote_url:
                    raise InvalidEntry("请填写 Git 仓库地址。")
                reject_masked_remote_url(remote_url)
                branch = fields.get("branch", "main").strip() or "main"
                auto_commit = fields.get("auto_commit") == "1"
                auto_push = fields.get("auto_push") == "1"
                memoryctl.setup_library_sync(
                    target_lib,
                    remote_url=remote_url,
                    branch=branch,
                    auto_commit=auto_commit,
                    auto_push=auto_push,
                    home=agent_home,
                )
                self._refresh_mounts(force=True)
                if fields.get("after_save") == "sync":
                    sync_key = "primary" if target_lib == "personal" else target_lib
                    self.start_sync_action(sync_key, False, return_tab, "sync_hub")
                    return
                loc = query(library=key, view="sync_hub", notice="sync_setup_saved")
                self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
                return
            if self.path == "/mount_add":
                mount_id = fields.get("mount_id", "").strip()
                label = fields.get("label", "").strip()
                path_val = fields.get("path", "").strip()
                mode_val = fields.get("mode", "ro").strip()
                git_url = fields.get("git_url", "").strip()
                branch = fields.get("branch", "").strip()
                if git_url:
                    reject_masked_remote_url(git_url)
                repo_name = git_url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
                if not git_url and not (path_val and mount_id):
                    raise InvalidEntry("请填写团队仓库地址。挂载本地库时，请在目录设置中填写库标识和路径。")
                if not mount_id:
                    slug = re.sub(r"[^a-z0-9_-]+", "-", repo_name.lower()).strip("-_")
                    mount_id = "team-" + (slug or "repo")[:35]
                if not path_val:
                    default_dir = Path.home() / "UnifiedMemory-Shared" / memoryctl.validate_mount_id(mount_id)
                    if default_dir.exists() and (not default_dir.is_dir() or any(default_dir.iterdir())):
                        raise InvalidEntry("默认保存目录已被使用。请在目录设置中选择一个空目录。")
                    path_val = str(default_dir)
                auto_commit = fields.get("auto_commit") == "1"
                auto_push = fields.get("auto_push") == "1"
                selected_layers = [lyr for lyr in ALL_LAYERS if fields.get(f"layer_{lyr}") == "1"]
                if not selected_layers:
                    raise InvalidEntry("请至少勾选一个允许生效的记忆层级。")
                def mount():
                    memoryctl.mount_add(mount_id, path_val, label=label or repo_name or mount_id,
                                        description=fields.get("description", ""),
                                        mode=mode_val, layers=selected_layers, git_url=git_url, branch=branch,
                                        auto_commit=auto_commit, auto_push=auto_push, home=agent_home)
                    return query(library=key, view="sync_hub", notice="mount_added")

                self.run_sync_job(mount_id, "挂载共享库", sync_git.github_browser_login(git_url), mount)
                return
            if self.path == "/mount_update":
                mount_id = fields.get("mount_id", "").strip()
                label = fields.get("label", "").strip()
                mode_val = fields.get("mode", "ro").strip()
                remote_url = fields.get("remote_url", "").strip()
                if remote_url:
                    reject_masked_remote_url(remote_url)
                branch = fields.get("branch", "main").strip()
                enabled = fields.get("enabled") == "1"
                auto_commit = fields.get("auto_commit") == "1"
                auto_push = fields.get("auto_push") == "1"
                selected_layers = [lyr for lyr in ALL_LAYERS if fields.get(f"layer_{lyr}") == "1"]
                if not selected_layers:
                    raise InvalidEntry("请至少勾选一个允许生效的记忆层级。")
                memoryctl.mount_update(
                    mount_id,
                    label=label,
                    description=fields.get("description"),
                    mode=mode_val,
                    layers=selected_layers,
                    enabled=enabled,
                    remote_url=remote_url if remote_url else None,
                    branch=branch if remote_url else None,
                    auto_commit=auto_commit if remote_url else None,
                    auto_push=auto_push if remote_url else None,
                    home=agent_home,
                    expected_signature=fields.get("config_revision"),
                )
                self._refresh_mounts(force=True)
                dest_key = key if key in self.libraries else "primary"
                loc = query(library=dest_key, view="sync_hub", notice="mount_updated")
                self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
                return
            if self.path == "/mount_remove":
                mount_id = fields.get("mount_id", "").strip()
                memoryctl.mount_remove(mount_id, home=agent_home, expected_signature=fields.get("config_revision"))
                self._refresh_mounts(force=True)
                dest_key = key if key in self.libraries else "primary"
                loc = query(library=dest_key, view="sync_hub", notice="mount_removed")
                self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
                return
            if self.path == "/resolve_conflict":
                res = library_actions.resolve_conflict(self.libraries[key], fields)
                next_view = "conflicts" if res.get("remaining_conflicts") else ""
                loc = query(library=key, view=next_view, notice="conflict_resolved")
                self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
                return
            if self.path == "/share_topic":
                target_key = fields.get("target_library", "").strip()
                if target_key not in self.libraries:
                    raise InvalidEntry("目标共享库不存在或未启用。")
                saved = library_actions.share_topic(self.libraries[key], self.libraries[target_key], fields)
                loc = query(library=target_key, topic=saved, notice="topic_shared")
                self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
                return
            if self.path == "/doctor":
                report = memoryctl.run_doctor(fix=True, home=agent_home)
                errs = [f["detail"] for f in report["findings"] if f["severity"] == "error"]
                if errs:
                    self.page(
                        HTTPStatus.UNPROCESSABLE_ENTITY,
                        key=key,
                        tab=return_tab or "memory",
                        error="自检发现异常：" + "；".join(errs),
                    )
                    return
                notice = "doctored"
            else:
                target = fields.get("target", "")
                op = fields.get("op", "")
                if op == "connect" and target == "selected":
                    targets = selected_agent_targets(fields, agent_home)
                elif op in {"connect", "disconnect"}:
                    if target in {"", "all", "detected", "selected"}:
                        raise InvalidEntry("请刷新页面并明确选择要修改的客户端。")
                    targets = memoryctl.resolve_targets(target, home=agent_home)
                if op == "save-defaults":
                    memoryctl.save_client_defaults(json.loads(fields.get("selection", "null")),
                                                   fields.get("defaults_revision"), agent_home)
                    notice = "defaults_saved"
                elif op == "apply-defaults":
                    notice = connect_with_defaults(fields, agent_home)
                elif op == "configure":
                    notice = configure_clients(fields, agent_home)
                elif op == "activation":
                    result = memoryctl.set_activation_mode(fields.get("activation_mode", ""), home=agent_home)
                    if result["errors"]:
                        raise RuntimeError("启用方式已保存，部分客户端配置待检查。" + "、".join(item["id"] + " " + item["error"] for item in result["errors"]))
                    notice = "activation_saved"
                elif op == "session-search":
                    if key != "primary" or self.libraries["primary"].role != "personal":
                        raise InvalidEntry("历史会话回查仅在个人工作台可用。")
                    mode = fields.get("session_mode", "").strip()
                    rev = fields.get("session_revision", "")
                    if fields.get("session_advanced") == "1":
                        sources = [s for s in session_access.SOURCES if fields.get(f"source_{s}") == "1"]
                        excluded = fields.get("session_excluded", "").splitlines()
                        session_access.configure(mode, sources=sources, excluded=excluded,
                                                 follow_connected=fields.get("session_sources") == "connected",
                                                 filters_only=True, revision=rev, home=agent_home)
                    else:
                        session_access.configure(mode, allow_mcp=(mode != "off"), revision=rev, home=agent_home)
                    notice = "session_saved"
                elif op == "session-index":
                    if key != "primary" or self.libraries["primary"].role != "personal":
                        raise InvalidEntry("历史会话回查仅在个人工作台可用。")
                    import session_index
                    session_index.refresh(agent_home)
                    notice = "session_indexed"
                elif op == "connect":
                    for aid, spec in targets:
                        try:
                            memoryctl.connect_agent(aid, spec)
                        except (RuntimeError, ValueError, OSError) as exc:
                            msg = str(exc)
                            if spec["name"] not in msg:
                                raise RuntimeError(f"{spec['name']}：{msg}") from exc
                            raise
                    notice = f"{target}_connected" if target in {"claude-desktop", "workbuddy", "gemini", "deepseek"} else "connected"
                elif op == "disconnect":
                    for aid, spec in targets:
                        try:
                            memoryctl.disconnect_agent(aid, spec)
                        except (RuntimeError, ValueError, OSError) as exc:
                            msg = str(exc)
                            if spec["name"] not in msg:
                                raise RuntimeError(f"{spec['name']}：{msg}") from exc
                            raise
                    notice = "disconnected"
                else:
                    raise InvalidEntry("不支持的控制操作。")
        except (RuntimeError, ValueError, OSError, SystemExit, StaleEntry) as exc:
            if isinstance(exc, StaleEntry):
                exc = InvalidEntry("目标条目已变化，请重新核对后分享。")
            if self.wants_inline_sync():
                self.respond_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            err_view = "clients" if self.path == "/agent" and not return_tab else ""
            err_topic = ""
            if self.path in {"/sync", "/sync_test", "/sync_setup", "/mount_add", "/mount_update", "/mount_remove", "/library_description"}:
                err_view = "sync_hub"
            elif self.path == "/resolve_conflict":
                err_view = "conflicts"
            elif self.path == "/share_topic":
                err_topic = fields.get("topic", "").strip()
            self.page(
                HTTPStatus.CONFLICT,
                key=key,
                tab=return_tab or "memory",
                view=err_view,
                topic_path=err_topic,
                error=f"操作未完成：{exc}",
            )
            return
        view = "clients" if self.path == "/agent" and not return_tab else ""
        location = query(library=key, tab=return_tab, view=view, notice=notice)
        self.respond(HTTPStatus.SEE_OTHER, "", location=location + "#feedback")

    def handle_save_index(self, fields):
        key = fields.get("library", "primary")
        if key not in self.libraries:
            self.page(HTTPStatus.BAD_REQUEST, error="记忆库不存在。")
            return
        library = self.libraries[key]
        body = fields.get("body", "")
        revision = fields.get("revision", "")
        try:
            library.save_index_markdown(body, revision)
        except StaleEntry:
            self.page(
                HTTPStatus.CONFLICT,
                key=key,
                view="edit_index",
                index_draft=(body, revision),
                error="保存冲突：MEMORY.md 已被其他进程更新，请先复制当前内容再刷新重开。",
            )
            return
        except InvalidEntry as exc:
            self.page(
                HTTPStatus.BAD_REQUEST,
                key=key,
                view="edit_index",
                index_draft=(body, revision),
                error=str(exc),
            )
            return
        except OSError:
            self.page(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                key=key,
                view="edit_index",
                index_draft=(body, revision),
                error="写入 MEMORY.md 失败，请检查文件权限。",
            )
            return
        loc = query(library=key, view="index", notice="index_saved", **self._return_filters.params())
        self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")

    def handle_archive_topic(self, fields):
        key = fields.get("library", "primary")
        if key not in self.libraries:
            self.page(HTTPStatus.BAD_REQUEST, error="记忆库不存在。")
            return
        library = self.libraries[key]
        topic_path = fields.get("topic", "")
        revision = fields.get("revision", "")
        try:
            new_rel = library.archive_topic(topic_path, revision)
        except StaleEntry:
            self.page(
                HTTPStatus.CONFLICT,
                key=key,
                topic_path=topic_path,
                error="归档冲突：该条目内容或索引刚发生变化，请刷新后再试。",
            )
            return
        except (InvalidEntry, OSError) as exc:
            self.page(HTTPStatus.BAD_REQUEST, key=key, topic_path=topic_path, error=str(exc))
            return
        loc = query(library=key, topic=new_rel, notice="topic_archived", **self._return_filters.params())
        self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")

    def handle_verify_topic(self, fields):
        key = fields.get("library", "primary")
        if key not in self.libraries:
            self.page(HTTPStatus.BAD_REQUEST, error="记忆库不存在。")
            return
        library = self.libraries[key]
        topic_path = fields.get("topic", "")
        revision = fields.get("revision", "")
        return_view = fields.get("return_view", "")
        try:
            if not revision:
                raise StaleEntry
            new_rel = library.verify_topic(topic_path, revision)
        except StaleEntry:
            self.page(
                HTTPStatus.CONFLICT,
                key=key,
                topic_path="" if return_view else topic_path,
                view=return_view,
                error="核实冲突：该条目内容或索引刚发生变化，请刷新后再试。",
            )
            return
        except (InvalidEntry, OSError) as exc:
            self.page(
                HTTPStatus.BAD_REQUEST,
                key=key,
                topic_path="" if return_view else topic_path,
                view=return_view,
                error=str(exc),
            )
            return
        if fields.get("return_review") == "1":
            self.respond(HTTPStatus.SEE_OTHER, "", location=self._review_location(key, "topic_verified"))
            return
        if return_view:
            loc = query(library=key, view=return_view, notice="topic_verified", **self._return_filters.params())
        else:
            loc = query(library=key, topic=new_rel, notice="topic_verified", **self._return_filters.params())
        self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")

    def handle_change_scope(self, fields):
        """Change applicability only, never trust replacement text or layer from the browser."""
        key = fields.get("library")
        library = self.libraries.get(key)
        if (not library or not fields.get("mount_revision")
                or fields.get("environment_id") != environment_scope.current_environment_id()):
            # _post already validated the submitted mount revision, but old
            # endpoints allow omission. This action requires both identities.
            self.page(HTTPStatus.CONFLICT, error="请刷新后重新核对记忆库和环境编号。")
            return
        topic = fields.get("topic", "")
        target = fields.get("memory_scope", "")
        raw = fields.get("raw") == "1"
        try:
            _, topics = library.read_index(enrich=False)
            item = library.read_topic(topic, topics)
            if not fields.get("revision") or item.revision != fields["revision"]:
                raise StaleEntry
            if item.path != topic or scope_target(item, library, key) != target:
                raise InvalidEntry("无法切换此条记忆的适用范围。")
            # save_topic writes canonical Markdown. Keep hand-authored fields
            # and meaningful indentation out of this shortcut's rewrite path.
            meta, _ = engine.parse_frontmatter(item.markdown)
            standard = {"name", "title", "description", "type", "created_at", "updated_at",
                        "verified_at", "valid_until", "environment_id", *entry_fields.KEYS}
            if meta.keys() - standard or item.entry_type not in VALID_TOPIC_TYPES or item.body != item.body.strip():
                raise InvalidEntry("文件含特殊字段或首尾空格，请先核对源码后再编辑适用范围。")
            # Index-only edits must not be lost, or silently expose a different
            # file summary to other environments when promoting a local entry.
            row = topics[topic]
            if ((meta.get("title") and meta["title"] != item.title)
                    or (item.file_description and item.file_description != item.description)
                    or row.title != item.title or row.description != item.description):
                raise InvalidEntry("文件与索引中的标题或摘要不同，请先编辑并核对两处内容。")
            # save_topic rechecks the revision, ownership and pending conflicts
            # under the same write lock used for regular editor submissions.
            saved = library.save_topic(
                orig_path=item.path, expected_revision=item.revision, layer=item.layer,
                title=item.title, description=item.description, body=item.body,
                entry_type=item.entry_type, scope=target,
            )
        except StaleEntry:
            self.page(HTTPStatus.CONFLICT, key=key, topic_path=topic, raw_mode=raw,
                      error="条目或索引已更新，请重新核对后再切换范围。")
            return
        except (OSError, ValueError) as exc:
            self.page(HTTPStatus.BAD_REQUEST, key=key, topic_path=topic, raw_mode=raw,
                      error=str(exc) if isinstance(exc, InvalidEntry) else "无法切换范围，请重新核对记忆。")
            return
        loc = query(library=key, topic=saved, raw="1" if raw else "", notice="scope_" + target,
                    **self._return_filters.params())
        self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")

    def handle_preview_markdown(self, fields):
        """Render Markdown editor draft safely and flag suspected plaintext secrets before save."""
        key = fields.get("library", "primary")
        library = self.libraries[key]
        body = fields.get("body", "")
        title = fields.get("title", "").strip()
        description = fields.get("description", "").strip()
        try:
            _, topics = library.read_index(enrich=False)
        except (InvalidEntry, OSError):
            topics = {}
        html_out = (
            render_markdown_html(
                body,
                fields.get("orig_topic", "") or "MEMORY.md",
                library.root,
                VisibleTopicLinks(library, topics, MemoryFilters(), environment_scope.current_environment_id()),
                dict(library=key),
                skip_h1=title,
                include_toc=False,
            )
            if body.strip()
            else '<p class="empty">正文为空，输入 Markdown 内容后即可实时预览。</p>'
        )
        findings = secret_guard.find_secrets(title, description, body)
        secret_warning = (
            f"检测到疑似明文凭据（{secret_guard.format_findings(findings)}），保存前请先脱敏或改写为凭据位置说明。"
            if findings
            else ""
        )
        self.respond_json(
            HTTPStatus.OK,
            {
                "html": html_out,
                "chars": len(body),
                "tokens": audit_log.estimate_tokens(body),
                "secret_warning": secret_warning,
            },
        )

    def handle_restore_version(self, fields):
        """Put one saved version back as the current entry."""
        key = fields.get("library", "primary")
        if key not in self.libraries:
            self.page(HTTPStatus.BAD_REQUEST, error="记忆库不存在。")
            return
        library = self.libraries[key]
        slug = fields.get("slug", "")
        topic_path = ""
        try:
            topic_path = library.restore_version(fields.get("version", ""), slug=slug,
                                                 expected_revision=fields.get("revision", ""))
        except StaleEntry:
            self.page(HTTPStatus.CONFLICT, key=key, topic_path=self._slug_topic_path(library, slug),
                      error="记忆已变化，请刷新并重新核对后恢复。")
            return
        except (InvalidEntry, ValueError, OSError) as exc:
            self.page(
                HTTPStatus.BAD_REQUEST,
                key=key,
                topic_path=self._slug_topic_path(library, slug),
                error=f"恢复失败：{exc}",
            )
            return
        loc = query(library=key, topic=topic_path, notice="version_restored", **self._return_filters.params())
        self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")

    @staticmethod
    def _slug_topic_path(library, slug):
        """Best-effort current path of an entry slug, for error redirects."""
        if not engine.NAME_RE.fullmatch(slug or ""):
            return ""
        for folder in engine.LAYER_DIRS.values():
            if (library.root / folder / f"{slug}.md").is_file():
                return f"{folder}/{slug}.md"
        return ""

    def handle_delete(self, fields):
        key = fields.get("library", "primary")
        if key not in self.libraries:
            self.page(HTTPStatus.BAD_REQUEST, error="记忆库不存在。")
            return
        library = self.libraries[key]
        scope = fields.get("scope", "")
        target = fields.get("target", "")
        revision = fields.get("revision", "")
        try:
            if scope == "index":
                library.delete_topic(target, revision)
            elif scope == "user":
                library.delete_user_entry(target, revision)
            else:
                raise InvalidEntry("未知的删除目标类型。")
        except StaleEntry:
            self.page(
                HTTPStatus.CONFLICT,
                key=key,
                error="删除冲突：该记忆刚刚被修改或已不存在，请刷新后重试。",
            )
            return
        except (InvalidEntry, OSError) as exc:
            self.page(HTTPStatus.BAD_REQUEST, key=key, error=str(exc))
            return
        loc = query(library=key, notice="deleted", **self._return_filters.params())
        self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")

    def update_entry(self, fields):
        key = fields.get("library", "primary")
        if key not in self.libraries:
            self.page(HTTPStatus.BAD_REQUEST, error="记忆库不存在。")
            return
        library = self.libraries[key]
        saving = self.path == "/save"
        scope = fields.get("scope", "user") if saving else "user"

        terms = {key: tuple(fields[key].replace("\r\n", "\n").split("\n")) if fields[key] else ()
                 for key in entry_fields.LIMITS if key in fields} if saving else {}
        if saving and scope == "index":
            orig_topic = fields.get("orig_topic", "").strip()
            revision = fields.get("revision", "")
            layer = fields.get("layer", "L1")
            title = fields.get("title", "").strip()
            description = fields.get("description", "").strip()
            body = fields.get("body", "").replace("\r\n", "\n").replace("\r", "\n")
            slug = fields.get("slug", "").strip()
            entry_type = fields.get("entry_type", "").strip()
            verified_at = fields.get("verified_at", "").strip()
            valid_until = fields.get("valid_until", "").strip()
            draft = TopicEntry(
                **terms, path=orig_topic,
                slug=Path(orig_topic).stem if orig_topic else slug,
                title=title,
                description=description,
                layer=layer if layer in LAYERS else "L1",
                entry_type=entry_type or LAYERS.get(layer, ("", "reference", ""))[1],
                verified_at=verified_at,
                valid_until=valid_until,
                body=body,
                revision=revision,
            )
            err_view = "edit_topic" if orig_topic else "new"
            try:
                saved_rel = library.save_topic(
                    **terms, orig_path=orig_topic,
                    scope=fields.get("memory_scope") or None,
                    expected_revision=revision,
                    layer=layer,
                    title=title,
                    description=description,
                    body=body,
                    slug=slug,
                    entry_type=entry_type,
                    verified_at=verified_at,
                    valid_until=valid_until,
                )
            except StaleEntry:
                self.page(
                    HTTPStatus.CONFLICT,
                    key=key,
                    view=err_view,
                    topic_path=orig_topic,
                    topic_draft=draft,
                    draft_scope="index",
                    draft_slug=slug,
                    error="保存冲突：该记忆或 MEMORY.md 索引刚刚被更新。请先复制你编辑的内容，刷新条目后再粘贴保存。",
                )
                return
            except InvalidEntry as exc:
                self.page(
                    HTTPStatus.BAD_REQUEST,
                    key=key,
                    view=err_view,
                    topic_path=orig_topic,
                    topic_draft=draft,
                    draft_scope="index",
                    draft_slug=slug,
                    error=str(exc),
                )
                return
            except OSError:
                self.page(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    key=key,
                    view=err_view,
                    topic_path=orig_topic,
                    topic_draft=draft,
                    draft_scope="index",
                    draft_slug=slug,
                    error="写入失败，请检查目录权限或磁盘空间。",
                )
                return
            loc = query(library=key, topic=saved_rel, notice="topic_saved", **self._return_filters.params())
            self.respond(HTTPStatus.SEE_OTHER, "", location=loc + "#feedback")
            return

        name = fields.get("name", "")
        revision = fields.get("revision", "")
        entry = Entry()
        view = "edit" if (saving and name) else ("new" if saving else "")
        if saving:
            entry = Entry(
                **terms, name=name,
                revision=revision,
                title=fields.get("title", "").strip(),
                description=fields.get("description", "").strip(),
                layer=fields.get("layer", ""),
                body=fields.get("body", "").replace("\r\n", "\n").replace("\r", "\n"),
                verified_at=fields.get("verified_at", "").strip(),
                valid_until=fields.get("valid_until", "").strip(),
            )
        try:
            current = library.read(name) if name else Entry()
            if saving:
                preserved_type = (
                    current.entry_type
                    if current.entry_type in ALLOWED_LAYER_TYPES.get(entry.layer, set())
                    else ""
                )
                entry = replace(
                    entry,
                    entry_type=preserved_type,
                    environment_id=current.environment_id,
                    status=current.status,
                    updated_at=current.updated_at,
                )
            if current.revision != revision:
                raise StaleEntry
            if saving:
                validate_common_fields(
                    entry.layer,
                    entry.title,
                    entry.description,
                    entry.body,
                    verified_at=entry.verified_at,
                    valid_until=entry.valid_until,
                )
                new_name = fields.get("create_id", "")
                if not name and not re.fullmatch(r"entry-[a-f0-9]{20}", new_name):
                    raise InvalidEntry("无法识别新条目，请刷新页面后重试。")
                entry = replace(entry, name=name or new_name, created_at=current.created_at)
                notice = "saved"
            else:
                if not name:
                    raise InvalidEntry("请选择一条记忆。")
                state = "archived" if self.path == "/archive" else "active"
                entry = replace(current, status=state)
                notice = "archived" if state == "archived" else "restored"
            library.save(entry, scope=(fields.get("memory_scope") or None) if saving else None, **terms)
        except (StaleEntry, FileNotFoundError, FileExistsError):
            self.page(
                HTTPStatus.CONFLICT,
                entry=entry,
                key=key,
                view=view,
                draft_scope="user",
                error="保存冲突：条目已变化或表单已提交。可复制当前输入，再从列表重新打开条目。",
            )
            return
        except InvalidEntry as exc:
            if entry.layer not in LAYERS:
                entry = replace(entry, layer="L2")
            self.page(
                HTTPStatus.BAD_REQUEST,
                entry=entry,
                key=key,
                view=view,
                draft_scope="user",
                error=str(exc),
            )
            return
        except (OSError, ValueError):
            self.page(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                entry=entry,
                key=key,
                view=view,
                draft_scope="user",
                error="写入失败。请检查目录权限或 Markdown 文件格式。",
            )
            return
        location = query(library=key, entry=entry.name, notice=notice, **self._return_filters.params(status=entry.status))
        self.respond(HTTPStatus.SEE_OTHER, "", location=location + "#feedback")


def build_libraries_map(primary_root, also_root=None, home=None, issues=None, async_scheduler=None,
                        *, mount_states=None, previous=None):
    """Build ordered mapping of key -> Library from primary root, mounts.json, and optional --also-root.

    Invalid or unavailable shared mounts are reported through ``issues`` instead of silently
    disappearing from the web console.  The personal library remains fatal because the console
    cannot operate without its primary index.
    """
    mount_issues = issues if issues is not None else []
    descriptors = resolve_libraries(primary_root=primary_root, home=home, issues=mount_issues)
    states = mount_availability(d["path"] for d in descriptors if d["id"] != "personal")
    libraries = {}
    for desc in descriptors:
        key = "primary" if desc["id"] == "personal" else desc["id"]
        old = (previous or {}).get(key)
        if (old is not None and mount_states is not None and old.root == desc["path"]
                and mount_states.get(old.root) == states.get(old.root)):
            libraries[key] = old
            continue
        try:
            libraries[key] = Library(
                desc["path"],
                desc["label"],
                library_id=desc["id"],
                role=desc["role"],
                mode=desc["mode"],
                allowed_layers=desc["layers"],
                allow_user_managed=desc["allow_user_managed"],
                sync_config=desc.get("sync"),
                async_scheduler=async_scheduler,
            )
        except (InvalidEntry, ValueError, OSError) as exc:
            if key == "primary":
                raise
            reason = library_unavailable_reason(desc["path"]) or str(exc) or exc.__class__.__name__
            mount_issues.append(unavailable_issue(desc, reason))
            continue
    if also_root:
        alternate = Library(also_root, "对照记忆库", library_id="local", async_scheduler=async_scheduler)
        if all(lib.root != alternate.root for lib in libraries.values()):
            libraries["local"] = alternate
    if mount_states is not None:
        mount_states.clear()
        mount_states.update(states)
    return libraries


def open_browser(url):
    """Opening the user's browser is optional, including in headless sessions."""
    try:
        import webbrowser
        if webbrowser.open(url):
            return
    except Exception:
        # Browser backends may raise platform-specific errors.
        pass
    print(f"未能自动打开浏览器，请手动访问 {url}", file=sys.stderr, flush=True)


def main():
    global DESKTOP, PAGE_TEMPLATE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory-root", type=Path, help="记忆库目录，默认读取 UNIFIED_MEMORY_ROOT 或 ~/UnifiedMemory")
    parser.add_argument("--also-root", type=Path, help="同一页面可切换到的本机记忆库")
    parser.add_argument("--port", type=int, help="默认使用 8765，繁忙时自动选择。指定 0 可随机分配端口")
    parser.add_argument("--open-browser", action="store_true", help="服务启动后打开浏览器")
    parser.add_argument("--desktop", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port 必须在 0 到 65535 之间。")
    launch_dir = Path.cwd()
    # A local UI preview runs alongside the installed app. User-initiated form
    # submissions still use the selected library, including its normal policies.
    preview = os.environ.get("UNIFIED_MEMORY_UI_PREVIEW") == "1"
    also_root = args.also_root.resolve() if args.also_root else None
    if args.desktop:
        DESKTOP = True
        PAGE_TEMPLATE = Template((APP / "desktop.html").read_text(encoding="utf-8"))
        configure_ui(desktop=True, template=PAGE_TEMPLATE)
        os.environ["UNIFIED_MEMORY_ROOT"] = str(data_root(args.memory_root))
        if not preview:
            import memoryctl
            memoryctl.initialize_library()
            memoryctl.ensure_stable_shims()  # keep client launchers pointing at this app's runtime
    try:
        primary = data_root(args.memory_root).resolve(strict=True)
        os.environ["UNIFIED_MEMORY_ROOT"] = str(primary)
        initial_config_signature = config_signature()
        mount_states = {}
        mount_issues = []
        async_scheduler = AsyncSyncScheduler()
        libraries = build_libraries_map(
            primary,
            also_root=args.also_root,
            issues=mount_issues,
            async_scheduler=async_scheduler,
            mount_states=mount_states,
        )
        if not preview:
            for lib in libraries.values():
                if lib.mode == "rw" and (lib.sync_config or {}).get("auto_push"):
                    async_scheduler.recover_stale(lib.root, sync_config=lib.sync_config, mode=lib.mode)
        try:
            server = ManagerServer(("127.0.0.1", 8765 if args.port is None else args.port), Handler)
        except OSError as exc:
            if args.port is not None or exc.errno != errno.EADDRINUSE:
                raise
            server = ManagerServer(("127.0.0.1", 0), Handler)
            print(f"端口 8765 已占用，已改用 {server.server_port}。", file=sys.stderr, flush=True)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            parser.exit(2, f"端口 {args.port} 已占用。运行 umem web --port 0 可自动选择空闲端口。\n")
        parser.exit(2, f"{exc}\n")
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    with server:
        try:
            server.environment_id = environment_scope.current_environment_id()
        except (OSError, ValueError):
            # Still serve diagnostics. An invalid startup identity cannot be used for memory requests.
            server.environment_id = ""
        server.libraries = libraries
        server.async_scheduler = async_scheduler
        server.mount_issues = mount_issues
        server.sync_jobs = {}
        server.sync_jobs_lock = threading.RLock()
        server.cli_update_lock = threading.Lock()
        server.cli_installing = False
        server.running_version = cli_updater.current_version(ROOT_DIR)
        server.restart_requested = False
        server.token = secrets.token_urlsafe(32)
        server.agent_home = None
        # Capture the pre-build signature so a config rewrite during library construction
        # is observed on the first request instead of being mistaken for the initial state.
        state_holder = {"signature": initial_config_signature}
        reload_lock = threading.Lock()

        def reload_mounts(force=False):
            with reload_lock:
                cur_signature = config_signature()
                reuse = not force and cur_signature == state_holder["signature"]
                if not reuse or mount_availability(mount_states) != mount_states:
                    issues = []
                    server.libraries = build_libraries_map(
                        primary,
                        also_root=args.also_root,
                        issues=issues,
                        async_scheduler=server.async_scheduler,
                        mount_states=mount_states,
                        previous=server.libraries if reuse else None,
                    )
                    server.mount_issues = issues
                    state_holder["signature"] = cur_signature

        if DESKTOP:
            # The native window owns the write end. EOF also covers a parent crash.
            def watch_parent():
                sys.stdin.buffer.read()
                server.shutdown()
            threading.Thread(target=watch_parent, daemon=True).start()
        server.reload_mounts = reload_mounts
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        for library in libraries.values():
            print(f"{library.label}: {library.index}", flush=True)
        try:
            if not DESKTOP:
                print("按 Ctrl+C 停止网页管理器。", file=sys.stderr, flush=True)
                if args.open_browser:
                    threading.Thread(target=open_browser, args=(url,), daemon=True).start()
            server.serve_forever()
        except KeyboardInterrupt:
            pass

    if server.restart_requested:
        os.chdir(launch_dir if launch_dir.is_dir() else ROOT_DIR)
        command = [sys.executable, "-B", str(APP / "manager.py"), "--memory-root", str(primary),
                   "--port", str(server.server_port)]
        if also_root is not None:
            command.extend(("--also-root", str(also_root)))
        os.execv(sys.executable, command)


if __name__ == "__main__":
    main()
