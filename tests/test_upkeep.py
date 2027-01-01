"""Tests for Sleep-time Upkeep / Morning Note generation, application, and dismissal."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))
sys.path.insert(0, str(CODE / "manager"))

import server as mcp_server  # noqa: E402
import upkeep  # noqa: E402
from manager import Library  # noqa: E402
from tests.native_page import view
from unimem.app.upkeep_service import daily_state, suggestion_state  # noqa: E402


class UpkeepTests(unittest.TestCase):
    def test_merge_rolls_back_if_archive_raises_after_its_file_writes(self):
        keep = self.store.upsert_entry("L1", "keep", "Keep", "Keep topic", "First body.")
        source = self.store.upsert_entry("L1", "source", "Source", "Source topic", "Second body.")
        paths = [self.root / keep["path"], self.root / source["path"], self.root / "MEMORY.md"]
        original = [path.read_bytes() for path in paths]
        original_archive = self.store.archive_entry

        def fail_after_archive(**kwargs):
            original_archive(**kwargs)
            raise OSError("simulated archive failure")

        with mock.patch.object(self.store, "archive_entry", side_effect=fail_after_archive):
            with self.assertRaisesRegex(OSError, "simulated archive failure"):
                self.store.merge_and_archive(keep["path"], source["path"], "L1", "Combined entry.",
                                             keep_version=keep["updated_at"], source_version=source["updated_at"])
        self.assertEqual([path.read_bytes() for path in paths], original)
        self.assertFalse((self.root / "archive/source.md").exists())

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.root = self.base / "library"
        self.root.mkdir()
        for folder in ("constraints", "methods", "preferences", "projects", "archive", "user-managed"):
            (self.root / folder).mkdir()
        (self.root / "MEMORY.md").write_text(
            "# M\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n",
            encoding="utf-8",
        )
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.addCleanup(self._restore_home)
        self.library = Library(self.root, "个人库")
        self.store = self.library.store

    def _restore_home(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home

    def _env(self):
        return {
            **os.environ,
            "HOME": str(self.home),
            "UNIFIED_MEMORY_ROOT": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def _pair(self):
        for slug in ("first", "second"):
            self.store.upsert_entry("L1", slug, "Build workflow " + slug, "Order verify deploy cache",
                                    "Original unchanged sentence.\n" + slug)

    def test_summary_cache_and_lazy_diff_preserve_original_lines(self):
        self._pair()
        with mock.patch.object(upkeep.memory_lint, "find_duplicate_pairs",
                               wraps=upkeep.memory_lint.find_duplicate_pairs) as pairs, mock.patch.object(
                                   upkeep, "_unified_diff", wraps=upkeep._unified_diff) as diff:
            for _ in range(10):
                item, = upkeep.suggestion_summaries(self.store)
                self.assertNotIn("diff", item)
            self.assertEqual(pairs.call_count, 1)
            diff.assert_not_called()
            html = view("upkeep", {"card": suggestion_state("primary", self.library, item["id"])})
            self.assertEqual(diff.call_count, 1)
            self.assertEqual(pairs.call_count, 1)
            self.assertIn("保留篇", html)
            self.assertIn("将归档到 L4 的来源篇", html)
            self.assertIn('class="diff-line diff-ctx"> Original unchanged sentence.', html)
            for slug in ("first", "second"):
                self.assertIn("topic=methods%2F" + slug + ".md", html)
            upkeep.dismiss_reviewed(self.store, item["id"], expected_fingerprint=item["fingerprint"])
            self.assertEqual(upkeep.suggestion_summaries(self.store), [])
            with self.assertRaises(ValueError):
                upkeep.apply_suggestion(self.store, item["id"], expected_fingerprint=item["fingerprint"])

    def test_unchanged_index_cannot_hide_a_changed_selected_file(self):
        self._pair()
        item, = upkeep.suggestion_summaries(self.store)
        path = self.root / item["secondary_path"]
        path.write_text(path.read_text() + "\nexternal edit\n")
        with self.assertRaises(ValueError):
            upkeep.suggestion_detail(self.store, item["id"])
        changed, = upkeep.suggestion_summaries(self.store)
        self.assertNotEqual(item["fingerprint"], changed["fingerprint"])

    def test_recheck_same_second_edit_after_preflight_under_real_write_lock(self):
        self._pair()
        item, = upkeep.suggestion_summaries(self.store)
        source = self.root / item["secondary_path"]
        original = source.read_bytes()
        lock = self.store.write_lock

        @contextmanager
        def concurrent_edit():
            with lock():
                source.write_bytes(original + b"\nOther writer\n")
                yield
        with mock.patch.object(self.store, "write_lock", concurrent_edit):
            with self.assertRaises(ValueError):
                upkeep.apply_suggestion(self.store, item["id"], expected_fingerprint=item["fingerprint"])
        self.assertIn("Other writer", source.read_text())
        self.assertFalse(list((self.root / "archive").glob("*.md")))

    def test_rebuild_uses_bound_root_and_rechecks_index_contents(self):
        self.store.upsert_entry("L1", "orphan", "Original", "Summary", "Body")
        index = self.root / "MEMORY.md"
        index.write_text("# M\n\n## L0 操作约束\n\n## L1 可复用方法\n")
        item, = upkeep.suggestion_summaries(self.store)
        index.write_text(index.read_text().replace("# M", "# U"))
        with self.assertRaises(ValueError):
            upkeep.apply_suggestion(self.store, item["id"], expected_fingerprint=item["fingerprint"])
        fresh, = upkeep.suggestion_summaries(self.store)
        result = upkeep.apply_suggestion(self.store, fresh["id"], expected_fingerprint=fresh["fingerprint"])
        self.assertEqual(result["indexed_topics"], 1)
        records = [e for e in upkeep.audit_log.read_events() if e.get("tool") == "upkeep"]
        self.assertEqual([e["suggestion_id"] for e in records], [fresh["id"]])
        self.assertIn("methods/orphan.md", index.read_text())
        self.assertIn("# U", index.read_text())

    def test_read_counts_do_not_mix_libraries_or_environments(self):
        current = upkeep.environment_scope.current_environment_id()
        path = "methods/guide.md"
        event = dict(source="mcp", client="Codex", tool="memory_read", ok=True, t=time.time(),
                     environment_id=current, library="personal", ref=path, refs=[path, "team:" + path])
        events = [event, {**event, "environment_id": "elsewhere"},
                  {**event, "source": "cli"}, {**event, "client": "unknown"}, {**event, "ok": False},
                  {**event, "library": "team", "refs": []}]
        with mock.patch.object(upkeep.audit_log, "read_events", return_value=events):
            self.assertEqual(upkeep._recent_read_counts(library_id="personal"), {path: 1})
            self.assertEqual(upkeep._recent_read_counts(library_id="team"), {path: 2})

    def test_daily_report_distinguishes_proposals_from_upkeep(self):
        def panel():
            return view("upkeep", daily_state("primary", self.library), part="panel")

        self.assertIn("暂无整理建议", panel())
        self.assertNotIn("L0 待审批", panel())
        self._pair()
        self.assertIn("1 条整理建议", panel())
        self.assertNotIn("L0 待审批", panel())
        self.store.upsert_entry("L0", "policy", "Policy", "Policy", "Rule", require_l0_approval=True)
        self.assertIn("1 条整理建议", panel())
        pending = 'href="/?library=primary&amp;lens=attention">另有 1 条 L0 待审批</a>'
        self.assertIn(pending, panel())
        item, = upkeep.suggestion_summaries(self.store)
        upkeep.dismiss_reviewed(self.store, item["id"], expected_fingerprint=item["fingerprint"])
        self.assertIn("暂无整理建议", panel())
        self.assertNotIn("记忆整理日报", panel())
        self.assertIn(pending, panel())
        self.assertNotIn("整洁", panel())
        with mock.patch.object(self.store, "list_l0_proposals", side_effect=OSError("unavailable")):
            self.assertIn("检查未完成", panel())

    def test_duplicate_merge_stale_archive_and_oversized_trim_apply_cleanly(self):
        # 1. Duplicate pair on the same topic
        self.store.upsert_entry(
            "L1",
            "docker-cache-old",
            "Docker 构建缓存排查",
            "Docker BuildKit 构建缓存失效排查步骤",
            "2026-11-10 旧笔记：检查 COPY 顺序与锁文件。",
        )
        self.store.upsert_entry(
            "L1",
            "docker-cache-new",
            "Docker 构建缓存排查",
            "Docker BuildKit 构建缓存失效排查步骤",
            "2026-11-26 新结论：改用 --mount=type=cache 后命中率提升。",
        )

        # 2. Expired L3 snapshot
        self.store.upsert_entry(
            "L3",
            "old-migration",
            "一次性迁移快照",
            "2026-01 临时迁移计划",
            "2026-01-01 已完成的旧迁移快照。",
            verified_at="2026-01-01",
            valid_until="2026-01-15",
        )

        # 3. Oversized multi-section entry (> 6000 chars)
        long_sections = "\n\n".join(
            f"## 阶段 {i}\n\n"
            + "\n".join(
                f"- 第 {i}-{j} 条详细日志、构建耗时与参数验证记录（含中间产物校验与回滚对照），用于测试超长快照精简。"
                for j in range(1, 28)
            )
            for i in range(1, 7)
        )
        self.store.upsert_entry(
            "L3",
            "huge-project",
            "超长项目快照",
            "包含多个历史阶段的详细快照",
            f"2026-11-26 项目总览。\n\n{long_sections}",
        )

        note = upkeep.public_morning_note(self.store, audit_home=self.home)
        by_kind = {item["kind"]: item for item in note["suggestions"]}
        self.assertEqual(set(by_kind), {"merge_duplicate", "archive_stale", "trim_oversized"})
        self.assertNotIn("facts", by_kind["merge_duplicate"])
        self.assertTrue(by_kind["merge_duplicate"]["diff"])
        self.assertTrue(by_kind["trim_oversized"]["diff"])
        self.assertGreater(by_kind["trim_oversized"]["saved_chars"], 1000)

        # Desktop UI renders all suggestions with Apply / Dismiss controls.
        html = view("upkeep", daily_state("primary", self.library, agent_home=self.home))
        self.assertIn("合并重复", html)
        self.assertIn("归档过期", html)
        self.assertIn("精简超长", html)
        self.assertIn("应用", html)
        self.assertIn("忽略", html)
        english = view("upkeep", daily_state("primary", self.library, agent_home=self.home), lang="en")
        self.assertIn("Merge duplicates", english)
        self.assertIn("Apply suggestion", english)
        self.assertIn("Docker 构建缓存", english)
        self.assertIn("archive/ (L4)", english)
        self.assertNotIn("undefined", english)

        # Apply duplicate merge: folds older into newer and archives older to L4.
        merge_item = by_kind["merge_duplicate"]
        merge_res = upkeep.apply_suggestion(
            self.store, merge_item["id"], expected_fingerprint=merge_item["fingerprint"], audit_home=self.home
        )
        self.assertEqual(merge_res["path"], "methods/docker-cache-new.md")
        self.assertEqual(merge_res["archived_path"], "archive/docker-cache-old.md")
        self.assertTrue((self.root / "archive/docker-cache-old.md").is_file())
        merged_text = (self.root / "methods/docker-cache-new.md").read_text(encoding="utf-8")
        self.assertIn("改用 --mount=type=cache", merged_text)
        self.assertIn("检查 COPY 顺序与锁文件", merged_text)

        # Apply stale archive: moves expired L3 snapshot to L4.
        arch_item = by_kind["archive_stale"]
        arch_res = upkeep.apply_suggestion(
            self.store, arch_item["id"], expected_fingerprint=arch_item["fingerprint"], audit_home=self.home
        )
        self.assertEqual(arch_res["path"], "archive/old-migration.md")
        self.assertTrue((self.root / "archive/old-migration.md").is_file())

        # Apply oversized trim: shrinks body and keeps full backup in trash.
        trim_item = by_kind["trim_oversized"]
        before_len = len((self.root / "projects/huge-project.md").read_text(encoding="utf-8"))
        trim_res = upkeep.apply_suggestion(
            self.store, trim_item["id"], expected_fingerprint=trim_item["fingerprint"], audit_home=self.home
        )
        after_len = len((self.root / "projects/huge-project.md").read_text(encoding="utf-8"))
        self.assertLess(after_len, before_len)
        self.assertTrue(Path(trim_res["backup"]).is_file())
        self.assertIn("阶段 6", (self.root / "projects/huge-project.md").read_text(encoding="utf-8"))

        # Morning Note is now clean.
        clean_note = upkeep.public_morning_note(self.store, audit_home=self.home)
        self.assertEqual(clean_note["suggestions"], [])

    def test_dismiss_hides_suggestion_until_content_changes_and_cli_works(self):
        self.store.upsert_entry(
            "L3",
            "temp-note",
            "过期临时条目",
            "临时截止策略",
            "2026-01-01 临时记录。",
            verified_at="2026-01-01",
            valid_until="2026-01-10",
        )
        rep = json.loads(
            subprocess.check_output(
                [sys.executable, str(CODE / "scripts/memoryctl.py"), "upkeep", "report"],
                env=self._env(),
                text=True,
            )
        )
        self.assertEqual(len(rep["suggestions"]), 1)
        item = rep["suggestions"][0]

        subprocess.check_output(
            [
                sys.executable,
                str(CODE / "scripts/memoryctl.py"),
                "upkeep",
                "dismiss",
                item["id"],
                "--fingerprint",
                item["fingerprint"],
            ],
            env=self._env(),
            text=True,
        )
        hidden = upkeep.public_morning_note(self.store, audit_home=self.home)
        self.assertEqual(hidden["suggestions"], [])
        self.assertEqual(hidden["dismissed_count"], 1)

        # Updating the entry changes its fingerprint so the suggestion resurfaces if still expired.
        self.store.upsert_entry("L3", "temp-note", body="补充说明。", mode="append")
        resurfaced = upkeep.public_morning_note(self.store, audit_home=self.home)
        self.assertEqual(len(resurfaced["suggestions"]), 1)

        # Dismiss again then reset via CLI.
        upkeep.dismiss_suggestion(self.root, resurfaced["suggestions"][0]["id"], resurfaced["suggestions"][0]["fingerprint"])
        self.assertEqual(upkeep.public_morning_note(self.store, audit_home=self.home)["suggestions"], [])
        subprocess.check_output(
            [sys.executable, str(CODE / "scripts/memoryctl.py"), "upkeep", "reset"],
            env=self._env(),
            text=True,
        )
        self.assertEqual(len(upkeep.public_morning_note(self.store, audit_home=self.home)["suggestions"]), 1)


if __name__ == "__main__":
    unittest.main()
