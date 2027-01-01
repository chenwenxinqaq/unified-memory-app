"""Exercise the reading pane and its scope-only POST against a disposable library."""

from dataclasses import replace
from html import unescape
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import urlopen

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
import manager  # noqa: E402
from tests.native_page import rendered, view
from unimem.app.documents import document
from unimem.app.reader import properties  # noqa: E402
from unimem.app.signals import ItemSignals  # noqa: E402


class InspectorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        env = patch.dict(os.environ, HOME=str(home), UNIFIED_MEMORY_ENV_ID="desk-a",
                         UNIFIED_MEMORY_STATE_DIR=str(home / "state"))
        env.start()
        self.addCleanup(env.stop)
        root = home / "library"
        root.mkdir()
        (root / "MEMORY.md").write_text("# Memory\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n")
        for folder in manager.engine.LAYER_DIRS.values():
            (root / folder).mkdir()
        lib = self.lib = manager.Library(root, "示例")
        self.path = lib.save_topic("", "", "L1", "测试 <标题>", "摘要 & 细节", "说明 /Users/demo",
                                   slug="guide", verified_at="2025-02-10", valid_until="2025-03-10")
        self.item = lib.read_topic(self.path)
        self.fields = dict(csrf="tok", library="primary", topic=self.path, revision=self.item.revision,
                           mount_revision=manager.library_actions.mount_revision(lib),
                           environment_id="desk-a", memory_scope="global")
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), manager.Handler)
        self.http.libraries = {"primary": lib}
        self.http.library, self.http.token, self.http.agent_home = lib, "tok", home
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.base = f"http://127.0.0.1:{self.http.server_port}"

    def request(self, path, fields=None):
        data = urlencode(fields).encode() if fields is not None else None
        with urlopen(self.base + path, data=data, timeout=5) as response:
            return dict(parse_qsl(urlsplit(response.url).query)), response.read().decode()

    def rejected(self, fields, status):
        with self.assertRaises(HTTPError) as error:
            self.request("/change_scope", fields)
        self.assertEqual(error.exception.code, status)
        error.exception.close()

    def test_inspector_escapes_attributes_and_separates_summary_from_body(self):
        signals = ItemSignals(3, "A & B", "<client>", True, "已过期", expires_in=-1, source_kind="client")
        html = view("reader", dict(properties(self.item, signals, self.lib, "primary"), title=self.item.title,
                                   path=self.item.path, current="desk-a"), part="inspector")
        self.assertEqual(html.count("<dt>"), 4)
        for text in ("2025-02-10", "已过期", "2025-03-10", "3 次", "A &amp; B", "&lt;client&gt;",
                     "测试 &lt;标题&gt;", "本机路径", "确认改为跨环境通用"):
            self.assertIn(text, html)
        self.assertNotIn("/Users/demo", html)
        content = view("reader", {"description": self.item.description,
                                  "content": document("完整内容", self.item.path, self.lib.root, {}, {})}, part="content")
        self.assertIn("AI 先读这段", content)
        self.assertLess(content.index("摘要 &amp; 细节"), content.index("完整正文"))
        self.assertIn("<p>完整内容</p>", content)

    def test_scope_roundtrip_preserves_selection_filters_and_original_content(self):
        for layout, lens, target, owner in (("time", "attention", "global", ""), ("layer", "hits", "local", "desk-a")):
            params = dict(library="primary", topic=self.path, raw="1", layout=layout, lens=lens,
                          q="测试", source="index", layer="L1", sort="updated", env="local")
            _, html = self.request("/?" + urlencode(params))
            form = rendered(html).split('class="scope-confirm"')[1].split("</form>")[0]
            fields = {k: unescape(v) for k, v in re.findall(r'name="([^"]+)" value="([^"]*)"', form)}
            self.assertEqual(fields["memory_scope"], target)
            # The shortcut takes no user-editable payload, even in a forged request.
            fields.update(body="unexpected", title="unexpected", layer="L0", verified_at="2099-01-01")
            redirect, _ = self.request("/change_scope", fields)
            self.assertEqual(redirect, dict(params, notice="scope_" + target))
            saved = self.lib.read_topic(self.path)
            self.assertEqual(saved.environment_id, owner)
            for attr in ("layer", "body", "title", "description", "created_at", "verified_at", "valid_until"):
                self.assertEqual(getattr(saved, attr), getattr(self.item, attr))

    def test_identity_confirmation_and_version_are_required(self):
        for field, value, status in (
                ("mount_revision", "", 409), ("mount_revision", "other", 409), ("environment_id", "desk-b", 409),
                ("revision", "", 409), ("revision", "outdated", 409), ("memory_scope", "", 400),
                ("memory_scope", "local", 400), ("csrf", "other", 403),
                ("return_layout", "invalid", 400), ("return_lens", "invalid", 400)):
            with self.subTest(field=field, value=value):
                self.rejected(dict(self.fields, **{field: value}), status)
        self.assertEqual(self.lib.read_topic(self.path), self.item)

    def test_fresh_editor_creation_can_switch_without_rewriting_other_fields(self):
        for layer in ("L1", "L2", "L3"):
            with self.subTest(layer=layer):
                query, _ = self.request("/save", dict(csrf="tok", library="primary", scope="index",
                                                       layer=layer, memory_scope="local", title="新建 [试用]",
                                                       description="", body="第一段\n\n  - 子条目"))
                fresh = self.lib.read_topic(query["topic"])
                self.assertEqual(fresh.environment_id, "desk-a")
                fields = dict(self.fields, topic=fresh.path, revision=fresh.revision)
                self.request("/change_scope", fields)
                changed = self.lib.read_topic(fresh.path)
                self.assertEqual(changed.environment_id, "")
                self.assertEqual((changed.title, changed.description, changed.body),
                                 (fresh.title, fresh.description, fresh.body))

    def test_no_quick_change_for_notes_other_environments_l0_l4_or_restricted_mounts(self):
        lib = self.lib
        lib.save(manager.Entry(name="memo", title="手记", body="私人内容"), scope="local")
        note = lib.read("memo")
        blocked = [note, replace(self.item, environment_id="desk-b")]
        for layer in ("L0", "L4"):
            path = lib.save_topic("", "", layer, "示例", "摘要", "正文", slug="entry-" + layer.lower())
            item = lib.read_topic(path)
            blocked.append(item)
            self.rejected(dict(self.fields, topic=item.path, revision=item.revision), 400)
            self.assertEqual(lib.read_topic(path), item)
        for item in blocked:
            html = view("reader", properties(item, ItemSignals(), lib, "primary"), part="inspector")
            self.assertNotIn("/change_scope", html)
        self.rejected(dict(self.fields, topic="user-managed/memo.md", revision=note.revision), 400)
        self.assertEqual(lib.read("memo"), note)
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="desk-b"):
            self.rejected(dict(self.fields, environment_id="desk-b"), 400)
        for options in (dict(role="shared", allow_user_managed=False), dict(mode="ro"), dict(allowed_layers=["L2"])):
            restricted = manager.Library(lib.root, "挂载库", **options)
            with patch.dict(self.http.libraries, primary=restricted):
                fields = dict(self.fields, mount_revision=manager.library_actions.mount_revision(restricted))
                self.rejected(fields, 400)
        self.assertEqual(lib.read_topic(self.path), self.item)

    def test_concurrent_edit_is_not_overwritten(self):
        save = self.lib.save_topic

        def concurrent_edit(**kwargs):
            save(self.path, self.item.revision, "L1", self.item.title, self.item.description, "另一份修订")
            return save(**kwargs)

        with patch.object(self.lib, "save_topic", side_effect=concurrent_edit):
            self.rejected(self.fields, 409)
        newest = self.lib.read_topic(self.path)
        self.assertEqual((newest.body, newest.environment_id), ("另一份修订", "desk-a"))

    def test_unreviewed_file_summary_cannot_be_made_global(self):
        index = self.lib.index
        index.write_text(index.read_text().replace(self.item.description, "简写"))
        newest = self.lib.read_topic(self.path)
        self.assertNotEqual(newest.file_description, newest.description)
        self.rejected(dict(self.fields, revision=newest.revision), 400)
        self.assertEqual(self.lib.read_topic(self.path), newest)

    def test_quick_change_never_strips_custom_metadata_or_indentation(self):
        path = self.lib.root / self.path
        for text in (self.item.markdown.replace("name: guide", "name: guide\nauthor: demo"),
                     self.item.markdown.replace(self.item.body, "    " + self.item.body)):
            path.write_text(text)
            item = self.lib.read_topic(self.path)
            self.rejected(dict(self.fields, revision=item.revision), 400)
            self.assertEqual(path.read_text(), text)
