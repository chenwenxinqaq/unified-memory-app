"""Consolidation checks must find real mess and stay quiet about the rest."""

from datetime import date, timedelta
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "tests"))

import memory_lint  # noqa: E402
from test_search_resilience import _store  # noqa: E402

NOW = 1764000000.0


def _entry(path, **over):
    item = {
        "path": path,
        "source": "index",
        "layer": "L1",
        "name": Path(path).stem,
        "title": "Docker 构建缓存排查",
        "description": "缓存失效的根因是 BuildKit 的挂载顺序",
        "status": "active",
        "updated_at": "2026-11-20",
        "updated_epoch": NOW - 86400,
        "body": "2026-11-20 验证：改挂载顺序后缓存命中。",
    }
    item.update(over)
    return item


def _checks(findings):
    return {f["check"] for f in findings}


class LintEntryTests(unittest.TestCase):
    def test_clean_library_has_no_findings(self):
        entries = [_entry("methods/docker-cache.md")]
        index = {"methods/docker-cache.md": {"layer": "L1", "title": "t", "description": "d"}}
        self.assertEqual(memory_lint.lint_entries(entries, index, now=NOW), [])

    def test_index_and_body_problems_are_reported(self):
        entries = [
            _entry("methods/docker-cache.md", body="---\nname: x\n---\n正文 2026-11-20。"),
            _entry("methods/no-summary.md", title="另一个主题", description="", body="2026-11-20 结论。"),
        ]
        index = {"methods/docker-cache.md": {"layer": "L1", "title": "t", "description": "d"},
                 "methods/gone.md": {"layer": "L1", "title": "删掉的条目", "description": "d"}}
        findings = memory_lint.lint_entries(entries, index, now=NOW)
        self.assertEqual(
            _checks(findings),
            {"duplicate-frontmatter", "missing-description", "index-missing", "index-orphan"},
        )
        orphan = [f for f in findings if f["check"] == "index-orphan"][0]
        self.assertEqual(orphan["ref"], "methods/gone.md")
        self.assertEqual(orphan["severity"], "warning")

    def test_stale_snapshots_and_missing_dates(self):
        entries = [_entry(
            "projects/demo-status.md",
            layer="L3",
            title="demo 项目进展",
            description="当前卡在构建",
            body="当前卡在构建，没写日期。",
            updated_epoch=NOW - 200 * 86400,
            updated_at="2026-05-08",
        )]
        index = {"projects/demo-status.md": {"layer": "L3", "title": "t", "description": "d"}}
        findings = memory_lint.lint_entries(entries, index, now=NOW, stale_days=90)
        self.assertEqual(_checks(findings), {"stale-snapshot", "missing-date"})
        self.assertIn("2026-05-08", [f["detail"] for f in findings if f["check"] == "stale-snapshot"][0])

    def test_long_entry_is_flagged_once(self):
        entries = [_entry("methods/docker-cache.md", body="2026-11-20。" + "细节。" * 3000)]
        index = {"methods/docker-cache.md": {"layer": "L1", "title": "t", "description": "d"}}
        findings = memory_lint.lint_entries(entries, index, now=NOW)
        self.assertEqual([f["check"] for f in findings], ["oversized"])

    def test_two_entries_on_one_topic_are_paired(self):
        entries = [
            _entry("methods/docker-cache-a.md"),
            _entry("methods/docker-cache-b.md"),
        ]
        index = {p["path"]: {"layer": "L1", "title": "t", "description": "d"} for p in entries}
        findings = memory_lint.lint_entries(entries, index, now=NOW)
        pairs = [f for f in findings if f["check"] == "duplicate-topic"]
        self.assertEqual(len(pairs), 1)
        self.assertIn("methods/docker-cache-b.md", pairs[0]["detail"])

    def test_archived_entries_are_not_paired(self):
        entries = [
            _entry("archive/docker-cache-a.md", layer="L4"),
            _entry("archive/docker-cache-b.md", layer="L4"),
        ]
        index = {p["path"]: {"layer": "L4", "title": "t", "description": "d"} for p in entries}
        findings = memory_lint.lint_entries(entries, index, now=NOW)
        self.assertNotIn("duplicate-topic", _checks(findings))

    def test_summary_counts_by_check_and_severity(self):
        findings = [
            {"check": "oversized", "severity": "info"},
            {"check": "oversized", "severity": "info"},
            {"check": "duplicate-frontmatter", "severity": "error"},
        ]
        self.assertEqual(
            memory_lint.summarize(findings),
            {"total": 3, "by_check": {"oversized": 2, "duplicate-frontmatter": 1},
             "by_severity": {"info": 2, "error": 1}},
        )


class LintStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        environment = mock.patch.dict(os.environ, {"UNIFIED_MEMORY_STATE_DIR": str(Path(tmp.name) / "local-state")})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = _store(Path(tmp.name), "personal")

    def test_fresh_entry_passes_and_stale_snapshot_is_caught(self):
        self.store.upsert_entry("L1", "docker-cache", "Docker 构建缓存排查",
                                "缓存失效的根因", "2026-11-20 验证：改挂载顺序后缓存命中。")
        clean = self.store.lint()
        self.assertEqual(clean["findings"], [])
        self.assertEqual(clean["entries"], 1)
        self.assertIn("notice", clean)

        self.store.upsert_entry("L3", "demo-status", "demo 项目进展",
                                "当前卡在构建", "2026-11-20 当前卡在构建。")
        aged = self.store.lint(stale_days=0)
        self.assertEqual({f["check"] for f in aged["findings"]}, {"stale-snapshot"})
        self.assertEqual(aged["summary"]["by_check"], {"stale-snapshot": 1})
        self.assertEqual(aged["library"], "personal")

    def test_leftover_frontmatter_in_a_file_is_reported(self):
        self.store.upsert_entry("L1", "docker-cache", "Docker 构建缓存排查",
                                "缓存失效的根因", "2026-11-20 验证通过。")
        target = self.store.root / "methods" / "docker-cache.md"
        raw = target.read_text(encoding="utf-8")
        target.write_text(raw + "\n---\nname: stray\n---\n", encoding="utf-8")
        findings = self.store.lint()["findings"]
        self.assertEqual([f["check"] for f in findings], ["duplicate-frontmatter"])
        self.assertEqual(findings[0]["ref"], "methods/docker-cache.md")

    def test_verified_at_and_valid_until_drive_lint_search_and_manager_roundtrip(self):
        import manager

        # Frontmatter verified_at satisfies dated-layer requirement without inline date in body.
        self.store.upsert_entry(
            "L1",
            "release-steps",
            "发版操作指南",
            "本地发版核心步骤",
            "运行单测后再打包。",
            verified_at="2026-11-20",
        )
        self.assertEqual(self.store.lint()["findings"], [])

        # Expired entry is flagged by lint and gently ranked below an active match.
        self.store.upsert_entry(
            "L3",
            "temp-token-policy",
            "临时发版令牌策略",
            "临时发版令牌有效期说明",
            "2026-01-01 确认的临时策略。",
            verified_at="2026-01-01",
            valid_until="2026-01-15",
        )
        self.store.upsert_entry(
            "L3",
            "current-token-policy",
            "临时发版令牌策略",
            "临时发版令牌有效期说明",
            "2026-11-20 确认的最新策略。",
            verified_at="2026-11-20",
            valid_until="2099-12-31",
        )
        read_exp = self.store.read_entry("projects/temp-token-policy.md")
        self.assertEqual(read_exp["verified_at"], "2026-01-01")
        self.assertEqual(read_exp["valid_until"], "2026-01-15")
        self.assertTrue(read_exp["expired"])

        # Default search & list exclude expired entries to prevent context pollution.
        for query in ("临时发版令牌策略", "最近工作", ""):
            with self.subTest(default_query=query):
                default_hits = self.store.search(query, limit=50)
                self.assertIn("projects/current-token-policy.md", [hit["path"] for hit in default_hits])
                self.assertNotIn("projects/temp-token-policy.md", [hit["path"] for hit in default_hits])

        # Explicit include_expired=True keeps historical expired entries discoverable and demoted.
        hits = self.store.search("临时发版令牌策略", limit=5, include_expired=True)
        self.assertEqual(hits[0]["path"], "projects/current-token-policy.md")
        self.assertFalse(hits[0].get("expired"))
        self.assertEqual(hits[1]["path"], "projects/temp-token-policy.md")
        self.assertTrue(hits[1]["expired"])

        recent = {hit["path"]: hit for hit in self.store.search("最近工作", limit=50, include_expired=True)}
        self.assertEqual(recent["projects/temp-token-policy.md"]["valid_until"], "2026-01-15")
        self.assertTrue(recent["projects/temp-token-policy.md"]["expired"])
        self.assertGreater(recent["projects/current-token-policy.md"]["score"],
                           recent["projects/temp-token-policy.md"]["score"])

        # Reading MEMORY.md surfaces expired_refs so agents do not treat expired index rows as active.
        index_read = self.store.read_entry("MEMORY.md")
        self.assertIn("projects/temp-token-policy.md", index_read.get("expired_refs", []))

        # Archived L4 entries are excluded by default unless include_archived=True or layer="L4".
        self.store.upsert_entry(
            "L4",
            "old-token-incident",
            "历史临时发版令牌事故复盘",
            "旧版临时发版令牌策略导致的事故归档。",
            "历史复盘内容。",
            verified_at="2026-01-01",
        )
        default_l4_check = [h["path"] for h in self.store.search("临时发版令牌", limit=10)]
        self.assertNotIn("archive/old-token-incident.md", default_l4_check)
        explicit_l4 = [h["path"] for h in self.store.search("临时发版令牌", limit=10, include_archived=True)]
        self.assertIn("archive/old-token-incident.md", explicit_l4)
        layer_l4 = [h["path"] for h in self.store.search("临时发版令牌", layer="L4", limit=10)]
        self.assertIn("archive/old-token-incident.md", layer_l4)

        # Stale (>30 days) L3 snapshots without valid_until are marked stale and excluded from SessionStart digest.
        self.store.upsert_entry(
            "L3",
            "stale-release-snapshot",
            "陈旧发版快照",
            "很久未更新的发版进度快照。",
            "旧状态。",
            verified_at="2025-01-01",
        )
        stale_file = self.store.root / "projects/stale-release-snapshot.md"
        stale_text = stale_file.read_text(encoding="utf-8")
        stale_file.write_text(
            re.sub(r'updated_at: "[^"]+"', 'updated_at: "2025-01-01T00:00:00+08:00"', stale_text),
            encoding="utf-8",
        )
        stale_hits = self.store.search("陈旧发版快照", limit=5)
        self.assertTrue(stale_hits and stale_hits[0].get("stale"))
        self.assertTrue(self.store.read_entry("projects/stale-release-snapshot.md").get("stale"))
        import cursor_hook
        digest = "\n".join(cursor_hook.index_digest(self.store.root))
        self.assertNotIn("stale-release-snapshot.md", digest)
        self.assertIn("current-token-policy.md", digest)

        lint_res = self.store.lint()
        expired_findings = [f for f in lint_res["findings"] if f["check"] == "expired-entry"]
        self.assertEqual(len(expired_findings), 1)
        self.assertEqual(expired_findings[0]["ref"], "projects/temp-token-policy.md")

        # Updating body without passing dates preserves existing dates; invalid range is rejected.
        self.store.upsert_entry(
            "L3",
            "current-token-policy",
            body="补充说明。",
            mode="append",
        )
        read_cur = self.store.read_entry("projects/current-token-policy.md")
        self.assertEqual(read_cur["verified_at"], "2026-11-20")
        self.assertEqual(read_cur["valid_until"], "2099-12-31")
        with self.assertRaises(ValueError):
            self.store.upsert_entry(
                "L3",
                "bad-dates",
                "错误日期",
                "测试",
                "正文",
                verified_at="2026-11-25",
                valid_until="2026-11-01",
            )

        # Manager Library preserves verified_at / valid_until across topic edits and user-managed saves.
        lib = manager.Library(self.store.root, "personal")
        topic = lib.read_topic("projects/current-token-policy.md")
        self.assertEqual(topic.verified_at, "2026-11-20")
        self.assertEqual(topic.valid_until, "2099-12-31")
        lib.save_topic(
            orig_path=topic.path,
            expected_revision=topic.revision,
            layer="L3",
            title=topic.title,
            description=topic.description,
            body=topic.body + "\n补充人工确认。",
            verified_at="2026-11-26",
            valid_until="2099-12-31",
        )
        topic2 = lib.read_topic("projects/current-token-policy.md")
        self.assertEqual(topic2.verified_at, "2026-11-26")
        self.assertEqual(topic2.valid_until, "2099-12-31")
        # read_index enriches verified_at/valid_until so entry cards can show expired badges.
        _, indexed = lib.read_index()
        self.assertEqual(indexed["projects/current-token-policy.md"].verified_at, "2026-11-26")
        self.assertEqual(indexed["projects/current-token-policy.md"].valid_until, "2099-12-31")
        self.assertEqual(indexed["projects/temp-token-policy.md"].valid_until, "2026-01-15")
        from tests.native_page import entry_card
        expired_card = entry_card(lib, indexed["projects/temp-token-policy.md"])
        self.assertIn("memory-signal attention", expired_card)
        self.assertIn("已过期", expired_card)
        # Restoring an earlier backup restores its own verified_at/valid_until instead of keeping the overwritten dates.
        versions = self.store.entry_history("current-token-policy")["versions"]
        oldest_ver = versions[-1]["version"]
        restored = self.store.restore_entry(oldest_ver)
        self.assertEqual(restored["verified_at"], "2026-11-20")
        self.assertEqual(restored["valid_until"], "2099-12-31")

        um = manager.Entry(
            name="entry-0123456789abcdef0123",
            title="手记测试",
            description="个人手记带有效期",
            layer="L2",
            body="只用于测试。",
            verified_at="2026-11-26",
            valid_until="2099-01-01",
        )
        lib.save(um)
        um_read = lib.read(um.name)
        self.assertEqual(um_read.verified_at, "2026-11-26")
        self.assertEqual(um_read.valid_until, "2099-01-01")

    def test_startup_excludes_expired_entries_before_limits(self):
        import cursor_hook

        today = date.today()
        yesterday = (today - timedelta(days=1)).isoformat()
        for layer in ("L0", "L1", "L2", "L3"):
            self.store.upsert_entry(
                layer, f"expired-{layer.lower()}", f"Expired {layer}", "Former guidance",
                "Historical text.", valid_until=yesterday,
            )
            self.store.upsert_entry(
                layer, f"current-{layer.lower()}", f"Current {layer}", "Current guidance",
                f"Historical example in the body\n\nvalid_until: {yesterday}", valid_until=today.isoformat(),
            )
        for idx in range(5):
            self.store.upsert_entry(
                "L0", f"former-rule-{idx}", f"Former rule {idx}", "Historical rule",
                "Historical text.", valid_until=yesterday,
            )
        legacy = self.store.root / "preferences/expired-l2.md"
        legacy.write_bytes(legacy.read_text().replace(f'"{yesterday}"', f"'{yesterday}'").replace("\n", "\r\n").encode())

        startup = cursor_hook.handle("SessionStart", {"session_id": "expiry"}, self.store.root, client="codex")
        context = startup["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(len(cursor_hook.index_digest(self.store.root, max_lines_per_layer=1)), 4)
        for layer in ("L0", "L1", "L2", "L3"):
            with self.subTest(layer=layer):
                self.assertIn(f"Current {layer}", context)
                self.assertNotIn(f"Expired {layer}", context)
        self.assertNotIn("Former rule", context)
        self.assertTrue(self.store.read_entry("preferences/expired-l2.md")["expired"])


if __name__ == "__main__":
    unittest.main()
