"""Exercise environment-aware navigation, form round trips and permission checks."""

from html import unescape
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from string import Template
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request, urlopen

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
import manager
from tests.native_page import framed, selected, rendered, state
import unimem_engine as engine
import memory_query
from ui import assets


class EnvironmentNavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name)
        env = patch.dict(os.environ, HOME=str(home), UNIFIED_MEMORY_ENV_ID="desk-a",
                         UNIFIED_MEMORY_STATE_DIR=str(home / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(manager.configure_ui, desktop=assets.DESKTOP, template=assets.PAGE_TEMPLATE)
        self.configure(True)

        def library(name, **options):
            root = home / name
            root.mkdir()
            (root / "MEMORY.md").write_text("# §0\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n")
            for folder in (*engine.LAYER_DIRS.values(), "user-managed"):
                (root / folder).mkdir()
            return manager.Library(root, name, **options)

        self.lib = library("personal")
        self.team = library("team", role="shared", library_id="team", allowed_layers=["L1"], allow_user_managed=False)
        self.libs = {"primary": self.lib, "team": self.team}
        self.filters = dict(q="case", source="index", layer="L1", window="expired", sort="created", env="local")
        self.lib.store.upsert_entry("L1", "guide", "Case portable", "流程", "通用步骤",
                                    scope="global", verified_at="2022-01-01", valid_until="2099-01-01")
        self.lib.store.upsert_entry("L1", "driver", "Case driver", "驱动", "alpha 内容", valid_until="2023-01-01")
        self.lib.store.upsert_entry("L2", "note", "Case note", "本地", "手记", user_managed=True)
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="desk-b"):
            self.lib.store.upsert_entry("L1", "other", "Case Beta", "环境二", "Beta 内容")
            self.lib.store.upsert_entry("L2", "memo", "Case B-note", "环境二", "Beta 手记", user_managed=True)

    def configure(self, desktop):
        path = CODE / "manager" / ("desktop.html" if desktop else "page.html")
        manager.configure_ui(desktop=desktop, template=Template(path.read_text()))

    def render(self, **kw):
        from tests.native_page import rendered
        return rendered(manager.render(self.libs, "primary", "tok", agent_home=self.home, **kw))

    def start(self):
        http = ThreadingHTTPServer(("127.0.0.1", 0), manager.Handler)
        http.libraries, http.library, http.token, http.agent_home = self.libs, self.lib, "tok", self.home
        threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        self.base = f"http://127.0.0.1:{http.server_port}"

    def fetch(self, path="/", **fields):
        from tests.native_page import rendered
        data = urlencode(dict(csrf="tok", **fields)).encode() if fields else None
        with urlopen(Request(self.base + path, data=data), timeout=5) as response:
            return dict(parse_qsl(urlsplit(response.geturl()).query)), rendered(response.read().decode())

    @staticmethod
    def links(html):
        return [dict(parse_qsl(urlsplit(unescape(link)).query)) for link in re.findall(r'href="([^"]+)"', html)]

    def test_markdown_note_links_respect_the_selected_scope_and_mount(self):
        text = ("[本地](user-managed/note.md) · `user-managed/./note.md` · "
                "[另一台](user-managed/memo.md) · `user-managed/missing.md`")

        def links(env):
            with patch.object(self.lib, "read_index", return_value=(text, {})):
                page = manager.render(self.libs, "primary", "tok", agent_home=self.home,
                                      view="index", env=env, data_only=True)
            content = json.dumps(page["data"]["content"], ensure_ascii=False)
            self.assertIn("另一台", content)
            self.assertIn("user-managed/missing.md", content)
            self.assertNotIn("entry=missing", content)
            self.assertNotIn("Beta 手记", content)
            return content

        with patch.object(self.lib, "read", wraps=self.lib.read) as read:
            default = links("")
            self.assertEqual(default.count("entry=note"), 2)
            self.assertNotIn("entry=memo", default)
            self.assertEqual(read.call_count, 2)
        other = links("other")
        self.assertIn("entry=memo", other)
        self.assertIn("env=other", other)
        self.assertNotIn("entry=note", other)
        self.assertNotIn("entry=", links("global"))
        with patch.object(self.lib, "allow_user_managed", False):
            self.assertNotIn("entry=", links(""))

    def test_legacy_note_links_with_a_plain_topic_map(self):
        href, _ = manager._resolve_internal_md_url(
            "user-managed/note.md", ".", self.lib.root, {}, {"library": "primary"})
        self.assertEqual(href, "/?library=primary&entry=note#detail-title")

    def test_skill_links_keep_the_environment_but_not_skill_filters(self):
        from unimem.app import control
        from unimem.features.clients import state as clients

        demo = self.lib.root / "skills" / "demo"
        demo.mkdir(parents=True)
        (demo / "SKILL.md").write_text(
            "# Demo\n\n[other](user-managed/memo.md) and [local](user-managed/note.md) and [guide](methods/other.md)",
            encoding="utf-8",
        )
        with patch.object(clients, "SKILLS_DIR", demo.parent), patch.object(control, "agent_specs", return_value={}):
            page = dict(tab="skills", q="demo", skill_slug="demo")
            current = self.links(self.render(**page))
            other = self.links(self.render(**page, env="other"))
        self.assertIn({"library": "primary", "entry": "note"}, current)
        self.assertFalse(any(p.get("entry") == "memo" or "topic" in p for p in current))
        self.assertIn({"library": "primary", "entry": "memo", "env": "other"}, other)
        self.assertIn({"library": "primary", "topic": "methods/other.md", "env": "other"}, other)
        self.assertFalse(any(p.get("entry") == "note" for p in other))

    def test_web_and_desktop_explicit_foreign_view_is_read_only(self):
        for desktop in (True, False):
            self.configure(desktop)
            with self.subTest(desktop=desktop):
                default = self.render()
                self.assertIn("desk-a", default)
                self.assertIn("Case portable", default)
                self.assertIn("Case driver", default)
                self.assertNotIn("Case Beta", default)
                self.assertNotIn("Case B-note", default)
                self.assertNotIn("Case driver", self.render(env="global"))
                self.assertNotIn("Case portable", self.render(env="local"))
                other = self.render(env="other")
                self.assertIn("Case Beta", other)
                self.assertIn("Case B-note", other)
                self.assertNotIn("Case driver", other)
                for selection in [dict(topic_path="methods/other.md"), dict(entry=self.lib.read("memo"))]:
                    self.assertNotIn("Beta ", self.render(**selection))
                    detail = self.render(env="other", **selection)
                    self.assertIn("Beta ", detail)
                    self.assertIn("其他环境 · 只读", detail)
                    self.assertNotIn('action="/delete', detail)
                    self.assertNotIn('action="/verify_topic', detail)
                    self.assertNotIn('action="/share_topic', detail)
                    self.assertNotIn('action="/archive', detail)

    def test_reader_api_never_returns_other_environment_content_without_explicit_readonly_selection(self):
        self.start()
        from tests.native_page import state, view
        for target in ("topic=methods/other.md", "entry=memo"):
            blocked = json.loads(self.fetch("/api/page?raw=1&" + target)[1])
            self.assertEqual(blocked["page"], "reader")
            self.assertEqual(blocked["data"]["kind"], "restricted")
            self.assertNotIn("Beta", json.dumps(blocked))
            self.assertNotIn("content", blocked["data"])
            other = json.loads(self.fetch("/api/page?raw=1&env=other&" + target)[1])
            self.assertIn("Beta", other["data"]["content"]["raw"])
            for key in ("fields", "versions", "share", "links", "verify", "archive"):
                self.assertNotIn(key, other["data"])
            self.assertNotIn("<form", view("reader", other["data"], lang="en"))
        sel = "?topic=methods/driver.md&q=case"
        with urlopen(self.base + "/" + sel, timeout=5) as response:
            initial = state(response.read().decode())
        with patch("unimem.app.workspace.MemoryResults", side_effect=AssertionError("ranked detail")):
            payload = json.loads(self.fetch("/api/page" + sel)[1])
        self.assertEqual(initial, payload)
        self.assertNotIn("csrf", json.dumps(payload))
        self.assertNotIn("groups", payload["data"])
        self.assertEqual(payload["data"]["fields"]["return_q"], "case")
        self.assertFalse(payload["data"]["verify"])
        for path in ("/api/page" + sel + "&entry=memo", "/api/page?topic=x&topic=y",
                     "/version_diff?version=x&library=team&library=primary"):
            with self.assertRaises(HTTPError) as fault:
                self.fetch(path)
            self.assertEqual(fault.exception.code, 400)

    def test_unknown_view_rejected_before_mount_with_library_shell(self):
        from tests.native_page import shell_state
        self.start()
        with self.assertRaises(HTTPError) as error:
            self.fetch("/?view=old_screen")
        self.assertEqual(error.exception.code, 400)
        self.assertEqual(shell_state(error.exception.read().decode())["screen"], "library")
        self.assertIn('class="trail-current">记忆库</span>', self.render(view="old_screen"))
        self.assertIsNone(manager.render(self.libs, "primary", "tok", view="old_screen", data_only=True))

    def test_blocked_editor_title_and_chrome_follow_access(self):
        for desktop in (True, False):
            self.configure(desktop)
            normal = self.render(view="new")
            self.assertIn("<title>新建记忆 · ", normal)
            self.assertRegex(normal, r'<body [^>]*\bediting-memory\b')
            blocked = [
                (self.render(view="edit_topic", topic_path="methods/other.md", env="other"),
                 "这条记忆属于其他环境"),
                (self.render(view="edit_topic", topic_path="methods/missing.md"), "无法编辑条目"),
                (rendered(manager.render(self.libs, "team", "tok", view="edit_index", agent_home=self.home)),
                 "当前挂载仅开放部分层级，无法编辑全库索引。"),
            ]
            with patch.object(self.lib, "mode", "ro"):
                blocked.append((self.render(view="new"), "无法编辑条目"))
            for html, heading in blocked:
                with self.subTest(desktop=desktop, heading=heading):
                    self.assertIn(f"<title>{heading} · ", html)
                    self.assertIn(f'class="trail-current">{heading}</span>', html)
                    self.assertNotRegex(html, r'<body [^>]*\bediting-memory\b')
                    self.assertNotIn('id="memory-editor"', html)

    def test_editor_api_guards_live_contents_and_form_versions(self):
        self.start()
        from tests.native_page import view

        def get(**kw):
            snapshot = json.loads(self.fetch("/api/page?" + urlencode(kw))[1])
            self.assertEqual(snapshot["page"], "editor")
            self.assertNotIn("csrf", json.dumps(snapshot))
            return snapshot["data"]

        new = get(view="new", starter="method")
        self.assertIn("## 操作步骤", new["body"])
        self.assertRegex(new["fields"]["create_id"], r"^entry-[a-f0-9]{20}$")
        self.assertEqual(new["memory_scope"], "local")
        for target in (dict(view="edit", entry="memo"), dict(view="edit_topic", topic="methods/other.md")):
            other = get(env="other", **target)
            self.assertEqual(other["blocked"], "foreign")
            self.assertNotIn("fields", other)
            self.assertNotIn("Beta", json.dumps(other))
            self.assertNotIn("memory-editor", view("editor", other))
        restricted = get(view="edit_index", library="team")
        self.assertEqual(restricted["blocked"], "partial")
        self.assertNotIn("body", restricted)
        fields = get(view="edit_index")["fields"]
        self.assertTrue(fields["mount_revision"] and fields["revision"])
        saved = self.lib.read_topic("methods/driver.md")
        item = get(view="edit_topic", topic="personal:methods/driver.md", q="case")
        self.assertEqual(item["fields"]["return_q"], "case")
        self.assertEqual(item["fields"]["orig_topic"], saved.path)
        self.assertEqual(item["fields"]["revision"], saved.revision)
        self.assertIn("alpha 内容", item["body"])
        english = view("editor", item, lang="en")
        self.assertIn("Edit memory", english)
        self.assertIn("alpha 内容", english)
        self.assertEqual(selected(english, "memory_scope"), ["local"])
        with patch.object(self.lib, "mode", "ro"):
            readonly = get(view="edit_topic", topic=saved.path)
        self.assertEqual(readonly["blocked"], "readonly")
        self.assertNotIn("body", readonly)
        self.assertNotIn("fields", readonly)

    def test_shared_editor_and_invalid_current_identity(self):
        self.start()
        html = self.fetch("/?view=new&library=team")[1]
        self.assertIn('name="memory_scope" value="global" required', html)
        self.assertEqual(selected(html, "layer"), ["L1"])
        self.assertNotIn('<option value="L0"', html)
        self.assertNotIn('name="scope" value="user"', html)
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="not an id"):
            for request in (lambda: self.fetch("/"), lambda: self.fetch("/save", scope="index", body="err")):
                with self.assertRaises(HTTPError) as fault:
                    request()
                self.assertEqual(fault.exception.code, 503)
                self.assertIn("UNIFIED_MEMORY_ENV_ID", fault.exception.read().decode())

    def test_editor_queues_same_mount_activity_without_eager_scans_or_false_zero(self):
        self.team.store.upsert_entry("L1", "guide", "Team guide", "团队流程", "说明", scope="global")
        event = dict(source="mcp", client="Codex", tool="memory_read", ok=True, t=time.time(),
                     ref="methods/guide.md", environment_id="desk-a")
        events = [event, {**event, "client": "Cursor", "environment_id": "desk-b"},
                  {**event, "client": "Gemini", "ref": "methods/other.md"}]
        for desktop in (True, False):
            self.configure(desktop)
            for key, expected in (("primary", 1), ("team", 0)):
                library = self.libs[key]
                with self.subTest(desktop=desktop, key=key), patch("audit_log.read_events", return_value=events):
                    with patch.object(library, "list", side_effect=AssertionError("scanned notes")), \
                         patch.object(library, "read_index", wraps=library.read_index) as index:
                        editor = framed(manager.render(self.libs, key, "tok", view="new", agent_home=self.home))
                        index.assert_not_called()
                    self.assertIn('class="wb-device" aria-busy="true"', editor)
                    self.assertIn("desk-a</span> · 7 天活跃 …", editor)
                    self.assertIn(f'data-summary-url="/?view=overview&amp;library={key}"', editor)
                    summary = manager.render(self.libs, key, "tok", agent_home=self.home)
                    self.assertEqual(state(summary)["data"]["overview"]["clients"], expected)
                    self.assertNotIn('data-summary-url=', framed(summary))

    def test_missing_topic_is_not_global(self):
        (self.lib.root / "methods/other.md").unlink()
        for desktop in (False, True):
            self.configure(desktop)
            for env in ("", "global", "other"):
                with self.subTest(desktop=desktop, env=env):
                    page = self.render(env=env)
                    self.assertNotIn("Case Beta", page)
                    self.assertIn("无法读取", page)

    def test_tooltip_does_not_recover_foreign_title(self):
        body = "查看 `methods/other.md` 和 `methods/guide.md`，另有 `user-managed/note.md` 和 `user-managed/memo.md`"
        path = self.lib.save_topic("", "", "L1", "入口", "说明", body, scope="global")
        for desktop in (False, True):
            self.configure(desktop)
            with self.subTest(desktop=desktop):
                html = self.render(topic_path=path)
                self.assertNotIn("Case Beta", html)
                self.assertIn("打开 Case portable", html)
                self.assertNotIn("topic=methods%2Fother.md", html)
                self.assertIn("entry=note", html)
                self.assertNotIn("entry=memo", html)
        self.start()
        _, preview = self.fetch("/preview_markdown", body=body)
        self.assertNotIn("Case Beta", preview)
        self.assertIn("Case portable", preview)
        self.assertIn("entry=note", preview)
        self.assertNotIn("entry=memo", preview)

    def test_detail_and_search_use_the_same_snapshot_as_the_scope(self):
        original_read = self.lib.read_topic

        def interleave(path, topics=None):
            old = original_read(path, topics)
            if path == "methods/guide.md":
                with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="desk-b"):
                    self.lib.store.upsert_entry("L1", "guide", "B private", "B private", "B-only marker",
                                                scope="local", expected_updated_at=old.updated_at)
            return old

        _, topics = self.lib.read_index()
        with patch.object(self.lib, "read_topic", side_effect=interleave):
            page = self.render(topic_path="methods/guide.md", raw_mode=True)
        self.assertNotIn("B-only marker", page)
        self.assertIn("通用步骤", page)
        self.assertEqual(manager.filter_and_score(self.lib, topics, [], "marker", "", "active", ""), [])

    def test_version_diff_rechecks_live_scope_after_preview(self):
        path = "methods/guide.md"
        self.lib.store.upsert_entry("L1", "guide", "Later", "public", "v2", scope="global")
        version = self.lib.topic_versions("guide")[0]["version"]
        restore = self.lib.store.restore_entry

        def interleave(*args, **kwargs):
            preview = restore(*args, **kwargs)
            with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="desk-b"):
                old = self.lib.read_topic(path)
                self.lib.save_topic(path, old.revision, "L1", "B", "private", "B only", scope="local")
            return preview

        with patch.object(self.lib.store, "restore_entry", side_effect=interleave), self.assertRaises(ValueError):
            self.lib.version_diff(version)

    def test_cleaned_public_file_does_not_reuse_an_old_private_index_row(self):
        path = "methods/other.md"
        stale = self.lib.index.read_bytes()
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="desk-b"):
            current = self.lib.read_topic(path)
            self.lib.save_topic(path, current.revision, "L1", "新版", "公开版", "通用内容", scope="global")
        self.lib.index.write_bytes(stale)
        for page in (self.render(), self.render(topic_path=path)):
            self.assertNotIn("Case Beta", page)
            self.assertNotIn("环境二", page)
            self.assertIn("新版", page)
            self.assertIn("公开版", page)

    def test_native_commands_match_legacy_visibility_and_reject_ambiguous_libraries(self):
        self.start()
        from tests.native_page import view
        menu = json.loads(self.fetch("/api/commands?q=Case")[1])
        old = json.loads(self.fetch("/quick_search?q=Case&all_actions=1")[1])
        self.assertEqual([{k: v for k, v in hit.items() if k != "library_key"} for hit in menu["items"]],
                         old["items"])
        self.assertTrue(all(hit["library_key"] == "primary" for hit in menu["items"]))
        self.assertNotIn("Case Beta", json.dumps(menu))
        self.assertNotIn("Case B-note", json.dumps(menu))
        self.assertIn("Case portable", json.dumps(menu))
        self.assertIn("Case driver", json.dumps(menu))
        self.assertIn("entry=note", json.dumps(menu))
        self.assertEqual([row["href"] for row in menu["actions"]], [row["href"] for row in old["actions"]])
        self.assertEqual([a["name"] for a in menu["actions"]], ["new", "activity", "clients", "sync_hub", "skills", "index"])
        self.assertEqual(json.loads(self.fetch("/quick_search?q=Case")[1])["actions"], [])
        default = dict(menu, label="统一本地记忆", items=[], query="Local library")
        self.assertEqual(view("commands", default, lang="en").count('data-kind="action"'), 2)
        self.assertNotIn('data-kind="action"', view("commands", dict(default, library="team"), lang="en"))
        hits = [dict(menu["items"][0], library="统一本地记忆", library_key=key) for key in ("primary", "team")]
        en = view("commands", dict(menu, items=hits), lang="en")
        self.assertIn('class="cmdk-item-meta">Local library</span>', en)
        self.assertIn('class="cmdk-item-meta">统一本地记忆</span>', en)
        menu["items"][0]["title"] = "<img> Case"
        html = view("commands", menu)
        self.assertIn("&lt;img&gt;", html)
        self.assertNotIn("<img>", html)
        self.assertIn('class="search-mark">Case</mark>', html)
        self.assertNotIn('data-kind="action"', html)
        for suffix, status in (("?library=unknown", 404), ("?library=primary&library=team", 400),
                               ("?q=&q=a", 400), ("?" + "&".join(["field=x"] * 9), 400)):
            with self.subTest(suffix=suffix), self.assertRaises(HTTPError) as caught:
                self.fetch("/api/commands"+suffix)
            self.assertEqual(caught.exception.code, status)
        for header, reason in (("Origin", "origin"), ("Host", "host")):
            with self.assertRaises(HTTPError) as caught:
                urlopen(Request(self.base + "/api/commands", headers={header: "example.invalid"}), timeout=5)
            self.assertEqual(caught.exception.code, 403)
            self.assertEqual(json.load(caught.exception), {"error": reason})
        with patch("environment_scope.request_environment", side_effect=ValueError("unavailable")):
            for path in ("/api/commands", "/sync_jobs"):
                with self.assertRaises(HTTPError) as caught:
                    self.fetch(path)
                self.assertEqual(caught.exception.code, 503)
                self.assertEqual(json.load(caught.exception), {"error": "environment"})

    def test_native_page_rejects_mixed_empty_and_duplicate_targets(self):
        self.start()
        for params in ("library=&library=team", "view=&view=clients", "q=x&q=", "topic=&topic=methods/guide.md"):
            with self.subTest(params=params), self.assertRaises(HTTPError) as caught:
                self.fetch("/api/page?" + params)
            self.assertEqual(caught.exception.code, 400)
        default = json.loads(self.fetch("/api/page?layer=&q=&source=")[1])
        self.assertEqual(default["page"], "library")
        self.assertEqual(default["data"]["library"], "primary")

    def test_list_json_and_background_overview_do_not_expose_bodies_or_out_of_scope_entries(self):
        self.start()
        from tests.native_page import state, view
        with urlopen(self.base + "/?q=case", timeout=5) as response:
            initial = state(response.read().decode())
        with urlopen(self.base + "/api/page?q=case", timeout=5) as response:
            results = json.load(response)
        self.assertEqual(results, initial)
        self.assertEqual(results["page"], "library")
        self.assertEqual(results["data"]["total"], 3)
        payload = json.dumps(results, ensure_ascii=False)
        for text in ("Case Beta", "Case B-note", "alpha 内容", "通用步骤", "csrf", "content_digest"):
            self.assertNotIn(text, payload)
        with patch("unimem.app.workspace.MemoryResults", side_effect=AssertionError("ranked overview")):
            summary = json.loads(self.fetch("/api/page?view=overview")[1])
        self.assertEqual(summary["data"], results["data"]["overview"])
        self.assertNotIn("groups", summary["data"])
        self.assertNotIn("Case portable", json.dumps(summary))
        with self.assertRaises(HTTPError):
            self.fetch("/api/page?view=overview&entry=note")
        remote = json.loads(self.fetch("/api/page?env=other")[1])
        self.assertFalse(remote["data"]["can_create"])
        self.assertNotIn("Case driver", json.dumps(remote))
        english = view("library", remote["data"], lang="en")
        self.assertIn("Case Beta", english)
        self.assertIn("read-only", english)
        self.assertNotIn("data-new-memory", english)

    def test_one_score_per_candidate_and_no_detail_rescan(self):
        with patch.object(memory_query, "relevance", wraps=memory_query.relevance) as score, \
             patch.object(self.lib.store, "lint", wraps=self.lib.store.lint) as lint:
            self.render(q="case")
            self.assertEqual(score.call_count, 3)
            with patch.object(self.lib, "list", side_effect=AssertionError("unexpected note scan")):
                self.render(q="case", topic_path="methods/driver.md")
            self.assertEqual(score.call_count, 3)
            lint.assert_not_called()
        html = self.render()
        self.assertIn('aria-label="待处理事项"', html)
        self.assertEqual(state(manager.render(self.libs, "primary", "tok"))["data"]["overview"]["expired"], 1)
        self.assertIn(dict(library="primary", window="expired"), self.links(html))

    def test_web_reader_renders_only_the_open_item_and_restores_filtered_results(self):
        self.configure(False)
        self.start()
        with patch.object(self.lib, "list", side_effect=AssertionError("unexpected note scan")), \
             patch.object(memory_query, "relevance", side_effect=AssertionError("unexpected reranking")):
            _, page = self.fetch("/?" + urlencode(dict(self.filters, topic="methods/driver.md")))
        self.assertIn("alpha 内容", page)
        self.assertNotIn('class="entry-link"', page)
        self.assertNotIn('id="filter-q"', page)
        back = re.search(r'class="reading-back" href="([^"]+)"', page)
        self.assertIsNotNone(back)
        params = dict(parse_qsl(urlsplit(unescape(back.group(1))).query))
        self.assertEqual(params, dict(self.filters, library="primary"))

    def test_facets_save_retry_and_redirect_keep_the_same_filters(self):
        self.start()
        _, html = self.fetch("/?" + urlencode(self.filters))
        self.assertIn(dict(self.filters, library="primary", topic="methods/driver.md"), self.links(html))
        self.assertIn(dict(self.filters, library="primary", source="user"), self.links(html))
        self.assertIn(dict(self.filters, library="primary", sort="updated"), self.links(html))
        _, edit = self.fetch("/?" + urlencode(dict(self.filters, topic="methods/driver.md", view="edit_topic")))
        self.assertEqual(selected(edit, "memory_scope"), ["local"])
        fields = {k: unescape(v) for k, v in re.findall(r'type="hidden" name="(return_[^"]+)" value="([^"]*)"', edit)}
        self.assertEqual(fields, {"return_" + k: v for k, v in self.filters.items()})
        draft = dict(fields, orig_topic="methods/driver.md", scope="index", title="Case driver", description="驱动",
                     revision=self.lib.read_topic("methods/driver.md").revision, memory_scope="global", layer="L1")
        with self.assertRaises(HTTPError) as failure:
            self.fetch("/save", body="", **draft)
        self.assertEqual(selected(rendered(failure.exception.read().decode()), "memory_scope"), ["global"])
        redirect, html = self.fetch("/save", body="新版", **draft)
        self.assertTrue(self.filters.items() <= redirect.items())
        self.assertIn(dict(self.filters, library="primary"), self.links(html))
        self.assertIn("跨环境通用", html)
        self.assertFalse(self.lib.read_topic("methods/driver.md").environment_id)
        with self.assertRaises(HTTPError):
            self.fetch("/?env=any")
        with self.assertRaises(HTTPError):
            self.fetch("/save", return_env="invalid", body="不允许", title="拦截")

    def test_inline_save_receipt_and_stale_draft_do_not_redirect(self):
        self.start()
        revision = self.lib.read_topic("methods/driver.md").revision
        fields = dict(csrf="tok", library="primary", orig_topic="methods/driver.md", scope="index",
                      layer="L1", title="Updated Driver", body="Version two", revision=revision,
                      memory_scope="local", return_q="case", return_env="local")

        def save(**updates):
            request = Request(self.base + "/save", data=urlencode({**fields, **updates}).encode(),
                              headers={"Accept": "application/json"})
            return urlopen(request, timeout=5)

        with save() as reply:
            self.assertEqual(reply.status, 200)
            location = json.load(reply)["location"]
            params = dict(parse_qsl(urlsplit(location).query))
            self.assertEqual(params["topic"], "methods/driver.md")
            self.assertEqual(params["env"], "local")
            self.assertEqual(params["q"], "case")
        with self.assertRaises(HTTPError) as stale:
            save(body="Unsaved content")
        self.assertEqual(stale.exception.code, 409)
        error = json.load(stale.exception)["error"]
        self.assertIn("冲突", error)
        self.assertNotIn("Unsaved content", error)
        self.assertIn("Version two", self.lib.read_topic("methods/driver.md").markdown)

    def test_first_run_filters_and_alerts_on_both_surfaces(self):
        from tests.native_page import rendered
        for desktop in (False, True):
            self.configure(desktop)
            html = self.render(q="portable", env="local", layer="L1", sort_by="created")
            self.assertIn('aria-label="当前可用，移除筛选 仅此环境专属"', html)
            self.assertIn('没有匹配的本环境专属记忆', html)
            self.assertIn(dict(q="portable", library="primary", layer="L1", sort="created"), self.links(html))
            self.assertIn(dict(q="portable", library="primary", sort="created"), self.links(html))
            self.assertNotIn("data-new-memory", self.render(env="other"))
            with patch("views.activity_state", side_effect=AssertionError("eager activity")), \
                 patch("views.clients_page", side_effect=AssertionError("eager clients")):
                home = self.render()
                self.assertIn('view=activity', home)
                self.assertEqual(home.count('data-count="attention"'), 1)
                empty = rendered(manager.render(self.libs, "team", "tok", agent_home=self.home))
                self.assertIn("新建第一条记忆", empty)
                with patch.object(self.team, "mode", "ro"):
                    readonly = rendered(manager.render(self.libs, "team", "tok", agent_home=self.home))
                    self.assertNotIn("data-new-memory", readonly)
                    self.assertNotIn("新建第一条记忆", readonly)
                    self.assertIn("只读库", readonly)

    def test_starters_only_seed_allowed_drafts_and_keep_scope_confirmation(self):
        self.start()
        for desktop in (True, False):
            self.configure(desktop)
            with self.subTest(desktop=desktop):
                _, empty = self.fetch("/?library=team")
                self.assertEqual(empty.count("data-new-memory"), 1)
                self.assertIn("starter=method", empty)
                self.assertNotIn("starter=project", empty)
                self.assertNotIn("选择一条记忆", empty)
                _, draft = self.fetch("/?library=team&view=new&starter=method")
                self.assertEqual(selected(draft, "layer"), ["L1"])
                self.assertIn("## 操作步骤", draft)
                self.assertIn('name="memory_scope" value="global" required', draft)
                self.assertNotIn("导出周报前怎样核对数据", draft)
                self.assertEqual(self.team.read_index()[1], {})
                _, project = self.fetch("/?view=new&starter=project")
                self.assertEqual(selected(project, "layer"), ["L3"])
                self.assertIn("## 依据与确认日期", project)
                self.assertEqual(selected(project, "memory_scope"), ["local"])
        for options in ("starter=wrong", "library=team&starter=project", "env=other&starter=project",
                        "source=user&starter=method", "topic=methods/driver.md&starter=method"):
            with self.assertRaises(HTTPError) as failure:
                self.fetch("/?view=new&" + options)
            self.assertEqual(failure.exception.code, 400)
        with patch.object(self.team, "mode", "ro"), self.assertRaises(HTTPError):
            self.fetch("/?library=team&view=new&starter=method")
        with self.assertRaises(HTTPError) as failure:
            self.fetch("/save", library="team", layer="L1", scope="index", title="edited", body="changed draft")
        retry = failure.exception.read().decode()
        self.assertIn("changed draft", retry)
        self.assertNotIn("## 操作步骤", retry)

    def test_empty_read_errors_override_search_and_completion_hints(self):
        from tests.native_page import rendered
        for target in ("list", "read_index"):
            for fields in ({}, {"q": "无结果"}, {"lens": "attention"}, {"lens": "hits"}, {"env": "global"}):
                with self.subTest(target=target, fields=fields), patch.object(self.team, target, side_effect=OSError):
                    html = rendered(manager.render(self.libs, "team", "tok", agent_home=self.home, **fields))
                    self.assertIn("重新读取", html)
                    self.assertIn("读取未完成", html)
                    self.assertIn(dict(library="team", **fields), self.links(html))
                    for text in ("选择一条记忆", "已处理完毕", "暂无命中记录", "data-new-memory", "starter="):
                        self.assertNotIn(text, html)

    def test_share_never_implicitly_changes_a_category(self):
        self.lib.store.upsert_entry("L0", "policy", "Release", "人工确认", "值班负责人确认", scope="global")
        item = self.lib.read_topic("constraints/policy.md")
        self.start()
        from tests.native_page import rendered
        html = rendered(self.fetch("/?topic=constraints/policy.md")[1])
        select = html.split('id="share-target-layer"')[1].split("</select>")[0]
        self.assertIn('<option value="">', select)
        self.assertIn('<option value="L1">', select)
        self.assertNotIn(" selected", select)
        self.assertNotIn('<option value="L0"', select)
        fields = dict(topic=item.path, revision=item.revision, target_library="team")
        for target in ("", "L0", "L1"):
            with self.assertRaises(HTTPError) as failure:
                self.fetch("/share_topic", target_layer=target, **fields)
            self.assertEqual(failure.exception.code, 409)
        self.assertFalse((self.team.root / "methods/policy.md").exists())
        self.fetch("/share_topic", target_layer="L1", confirm_layer_change="1", **fields)
        self.assertEqual(self.team.read_topic("methods/policy.md").layer, "L1")
        self.assertEqual(self.lib.read_topic("constraints/policy.md"), item)

    def test_forged_share_and_foreign_edits_fail_and_portable_dates_survive(self):
        self.start()
        for slug in ("driver", "other", "guide"):
            current = self.lib.read_topic(f"methods/{slug}.md")
            revision = "obsolete" if slug == "guide" else current.revision
            with self.assertRaises(HTTPError) as error:
                self.fetch("/share_topic", topic=current.path, target_library="team", target_layer="L1", revision=revision)
            self.assertEqual(error.exception.code, 409)
            self.assertFalse((self.team.root / current.path).exists())
        other = self.lib.read_topic("methods/other.md")
        with self.assertRaises(HTTPError):
            self.fetch("/save", orig_topic=other.path, revision=other.revision, scope="index", layer="L1",
                       memory_scope="global", body="changed", title="changed", description="changed")
        self.assertEqual(self.lib.read_topic(other.path), other)
        guide = self.lib.read_topic("methods/guide.md")
        self.fetch("/share_topic", topic=guide.path, target_library="team", target_layer="L1", revision=guide.revision)
        shared = self.team.read_topic(guide.path)
        self.assertEqual((shared.verified_at, shared.valid_until), ("2022-01-01", "2099-01-01"))
        self.assertNotIn("全库原始索引", self.fetch("/?view=index&library=team")[1])
