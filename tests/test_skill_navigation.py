"""Exercise the skill browser across filtered lists, Markdown links and mounts."""

from html import unescape
import json
import os
from pathlib import Path
import re
from string import Template
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit


CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))

import manager  # noqa: E402
from unimem.app import control  # noqa: E402
from unimem.features.clients import skills as client_skills, state as client_state  # noqa: E402
from tests.native_page import rendered, state
from unimem.app import skills_service
from ui import assets, skills  # noqa: E402


class SkillNavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "personal"
        self.filters = dict(q="trace", cat="general", sk_state="disabled")
        self.base = dict(library="primary", tab="skills", **self.filters)
        self.addCleanup(manager.configure_ui, desktop=assets.DESKTOP, template=assets.PAGE_TEMPLATE)
        for p in (
            patch.dict(os.environ, UNIFIED_MEMORY_STATE_DIR=str(self.home / "state")),
            patch.object(client_state, "SKILLS_DIR", self.root / "skills"),
            patch.object(client_state, "SKILL_BACKUP_DIR", self.home / "backups"),
            patch.object(control, "agent_specs", return_value={}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.root.mkdir()
        (self.root / "MEMORY.md").write_text("# Memory\n\n## L1\n", encoding="utf-8")
        self.libraries = {"primary": manager.Library(self.root, "个人库")}

        hub = self.root / "skills"
        for name, content in (
            ("debug/SKILL.md", "# Trace\n[read](notes.md) and `../guides/demo.md`\n[other](methods/doc.md)"),
            ("debug/notes.md", "## nested\n[back](SKILL.md)"),
            ("guides/demo.md", "Shared resource"),
            ("unified-memory/SKILL.md", "Trace"),
            ("other/SKILL.md", "Something else"),
            ("resources.json", '{"debug":["guides"]}'),
            ("disabled.json", '{"disabled":["debug"]}'),
        ):
            path = hub / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        (self.root / "methods").mkdir()
        (self.root / "methods/doc.md").write_text("A memory", encoding="utf-8")

    def render(self, *, desktop=True, key="primary", **params):
        template = CODE / "manager" / ("desktop.html" if desktop else "page.html")
        manager.configure_ui(desktop=desktop, template=Template(template.read_text(encoding="utf-8")))
        return rendered(skills.render_skills_tab(
            self.libraries, key, "test", {"methods/doc.md": None}, agent_home=self.home, **params,
        ))

    def assert_link(self, html, **params):
        links = [
            dict(parse_qsl(urlsplit(unescape(href)).query))
            for href in re.findall(r'<a [^>]*href="([^"]+)"', html)
        ]
        self.assertIn(params, links)

    def test_filtered_list_uses_counts_for_the_other_active_filters(self):
        with patch("unimem.app.client_service.panel_state") as panel, patch.object(
            skills_service, "filter_skills", wraps=skills_service.filter_skills
        ) as score:
            page = self.render(**self.filters)
            panel.assert_not_called()
            score.assert_called_once()
        self.assertIn("技能 · 1", page)
        self.assertIn('核心/基建 <span class="pill-count">0</span>', page)
        self.assertIn("已启用 (0)", page)
        self.assertIn("已停用 (1)", page)
        self.assertNotIn("全部启用", page)
        self.assert_link(page, **self.base, skill="debug")
        self.assert_link(page, library="primary", tab="skills", q="trace", cat="general", sk_state="enabled")

    def test_detail_subdocuments_raw_view_and_return_keep_filtered_list(self):
        detail = self.render(**self.filters, skill_slug="debug")
        self.assert_link(detail, **self.base)
        self.assert_link(detail, **self.base, skill="debug", doc="notes.md")
        self.assert_link(detail, **self.base, skill="debug", doc="../guides/demo.md")
        self.assert_link(detail, library="primary", topic="methods/doc.md")
        sub = self.render(**self.filters, skill_slug="debug", sub_doc="notes.md")
        self.assert_link(sub, **self.base, skill="debug")
        self.assert_link(sub, **self.base, skill="debug", doc="notes.md", raw="1")
        raw = self.render(**self.filters, skill_slug="debug", sub_doc="notes.md", raw_mode=True)
        self.assertIn("[back](SKILL.md)", raw)
        self.assert_link(raw, **self.base, skill="debug", doc="notes.md")
        self.assert_link(raw, **self.base)
        for field, value in dict(self.filters, doc="notes.md", raw="1", folder="debug", op="enable").items():
            self.assertIn(f'name="{field}" value="{value}"', raw)

    def test_missing_skill_or_doc_and_empty_search_allow_recovery(self):
        missing = self.render(**self.filters, skill_slug="missing")
        self.assertIn('role="alert"', missing)
        self.assert_link(missing, **self.base)
        unavailable = self.render(**self.filters, skill_slug="debug", sub_doc="missing.md")
        self.assert_link(unavailable, **self.base, skill="debug")
        self.assertNotIn('action="/skill', unavailable)
        empty = self.render(q="nonexistent", sk_state="enabled")
        self.assertIn("没有匹配的技能", empty)
        self.assertIn("清除筛选", empty)
        self.assert_link(empty, library="primary", tab="skills")
        self.assertNotIn("全部启用", empty)

    def test_snapshot_is_scoped_and_markdown_is_text(self):
        source = self.root / "skills" / "debug" / "SKILL.md"
        source.write_text("# New\n\n[bad](javascript:alert) [good](https://example.org) <script>opaque</script>\n"
                          "## More\n\n| Left | Right |\n| --- | --- |\n| A | B |\n"
                          "## End\n\n```html\n</template>\n```\n", encoding="utf-8")
        html = manager.render(self.libraries, "primary", "sensitive-token", tab="skills", skill_slug="debug",
                              agent_home=self.home)
        snapshot = manager.render(self.libraries, "primary", "sensitive-token", tab="skills", skill_slug="debug",
                                  agent_home=self.home, data_only=True)
        self.assertEqual(snapshot, state(html))
        encoded = json.dumps(snapshot)
        self.assertNotIn(str(self.home), encoded)
        self.assertNotIn("sensitive-token", encoded)
        self.assertNotIn("source_path", encoded)
        doc = rendered(html, lang="en")
        self.assertIn("Table of contents", doc)
        self.assertIn("<td>B</td>", doc)
        self.assertIn("&lt;script&gt;opaque", doc)
        self.assertNotIn('href="javascript:', doc)
        self.assertIn('rel="noopener noreferrer"', doc)
        self.assertIn("&lt;/template&gt;", doc)

    def test_skill_request_errors_follow_language_and_preserve_unknown_details(self):
        for error, expected in (
            ("技能操作或筛选条件无效。", "Invalid skill action or filter."),
            ("操作未完成：请在个人库管理本机技能的启用状态。", "Action incomplete. Manage local skills from the personal library."),
            ("操作未完成：演示 <example>", "Action incomplete. 演示 &lt;example&gt;"),
        ):
            html = manager.render(self.libraries, "primary", "tok", tab="skills", error=error, agent_home=self.home)
            self.assertIn(expected, rendered(html, lang="en"))

    def test_local_state_notice_and_document_boundary(self):
        self.assertIn("自行用 Git", self.render())
        outside = self.home / "external"
        outside.mkdir()
        (outside / "SKILL.md").write_text("private text")
        (self.root / "skills/escaped").symlink_to(outside)
        self.assertNotIn("escaped", [item["folder"] for item in control.discover_hub_skills()])
        self.assertIn("无法读取技能文档", self.render(skill_slug="debug", sub_doc="../../methods/doc.md"))
        self.assertIn("Shared resource", self.render(skill_slug="debug", sub_doc="../guides/demo.md"))

    def test_toggle_and_connected_client_sync_use_the_same_hub(self):
        target = self.home / "codex" / "skills"
        spec = {"skills_dir": target}
        restore = {"selection": ["mcp", "skill"]}
        components = {"skill": {"state": "managed"}, "mcp": {"state": "managed"}}

        def sync(aid, client):
            client_skills.reconcile_skills(aid, client, restore, [])

        with patch.object(control, "agent_specs", return_value={"codex": spec}), \
                patch.object(control, "inspect_agent", return_value={"components": components}), \
                patch.object(control, "restore_record_paths", return_value=()), \
                patch.object(control, "connect_agent", side_effect=sync):
            for enabled in (True, False):
                result = control.set_skill_enabled("debug", enabled, self.home, client="codex")
                self.assertEqual(result["synced_agents"], ["codex"])
                self.assertEqual((target / "debug/SKILL.md").is_file(), enabled)
                self.assertEqual((target / "guides/demo.md").is_file(), enabled)
                self.assertEqual(client_skills.inspect_skills_dir(target, "codex")[0], "managed")
                row = next(r for r in control.inspect_skills_matrix() if r["folder"] == "debug")
                self.assertEqual(row["enabled_by_client"]["codex"], enabled)
                self.assertEqual(row["agents"]["codex"], "linked" if enabled else "absent")

    def test_web_overview_respects_search_and_enabled_state(self):
        with patch("unimem.app.client_service.panel_state", return_value=""):
            page = self.render(desktop=False, **self.filters)
        overview = page.split('class="overview-grid"', 1)[1]
        self.assert_link(overview, **self.base)
        self.assertIn('class="overview-num">0</span>', overview)
        self.assertIn('class="overview-num">1</span>', overview)
        self.assertIn("清除筛选", page)

    def test_shared_skills_have_their_own_documents_and_no_personal_controls(self):
        team = self.home / "team"
        (team / "skills/debug").mkdir(parents=True)
        (team / "MEMORY.md").write_text("# Team", encoding="utf-8")
        (team / "skills/debug/SKILL.md").write_text("Shared copy", encoding="utf-8")
        self.libraries["team"] = manager.Library(
            team, "团队库", library_id="team", role="shared", mode="ro", allow_user_managed=False,
        )
        with patch.object(control, "inspect_skills_matrix") as inspect:
            listing = self.render(key="team")
            detail = self.render(key="team", skill_slug="debug")
            inspect.assert_not_called()
        self.assertIn("已启用 (1)", listing)
        self.assertIn("已停用 (0)", listing)
        self.assertNotIn("unified-memory", listing)
        self.assert_link(listing, library="team", tab="skills", skill="debug")
        self.assertIn("Shared copy", detail)
        self.assertIn("仅浏览当前库", detail)
        self.assertNotIn('action="/skill', detail)


class SkillToggleTests(unittest.TestCase):
    def test_toggle_preserves_filters_on_success_and_failure_and_rejects_other_libraries(self):
        from unittest.mock import Mock
        handler = manager.Handler.__new__(manager.Handler)
        handler.server = Mock(libraries={"primary": Mock(role="personal"), "team": Mock(role="shared")})
        handler.respond, handler.page = Mock(), Mock()
        fields = dict(folder="demo", op="enable", q="a & b", cat="general", sk_state="disabled",
                      doc="docs/note.md", raw="1")
        with patch.object(control, "set_skill_enabled") as toggle:
            handler.handle_skill(fields)
            url = handler.respond.call_args.kwargs["location"]
            self.assertEqual(dict(parse_qsl(urlsplit(url).query)),
                             dict(library="primary", tab="skills", skill="demo", q="a & b", cat="general",
                                  sk_state="disabled", doc="docs/note.md", raw="1", notice="skill_enabled"))
            toggle.side_effect = ValueError("failed")
            handler.handle_skill(fields)
            self.assertEqual(handler.page.call_args.kwargs["sub_doc"], "docs/note.md")
            self.assertEqual(handler.page.call_args.kwargs["q"], "a & b")
            toggle.reset_mock()
            for key in ("team", "unknown"):
                handler.handle_skill(dict(fields, library=key))
            toggle.assert_not_called()
