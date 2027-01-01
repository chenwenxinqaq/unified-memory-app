"""Cross-project grants, private index lifecycle, ranking and live source checks."""
import concurrent.futures
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "benchmarks")]
import session_access as access
import session_formats as formats
import session_index as index
import session_recall as recall
import session_sources as sources
import session_fixtures as fixtures


class CrossProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.a = self.home / "Project A"
        self.b = self.home / "Project B"
        self.c = self.home / "Project C"
        self.a.mkdir()
        self.b.mkdir()
        env = patch.dict(os.environ, {"UNIFIED_MEMORY_ENV_ID": "test-one", "UNIFIED_MEMORY_ORIGIN": "client"})
        env.start()
        self.addCleanup(env.stop)

    def enable(self, sources=("codex",), **kwargs):
        return access.change_all(sources, home=self.home, **kwargs)

    def seed(self, project, slug, *turns, source="codex"):
        return fixtures.seed(self.home, project, source, slug, turns or (("user", "雪山 K17"),))

    def search(self, query="雪山", **options):
        return recall.search(access.ALL, query, home=self.home, **options)

    def read(self, ref, **options):
        return recall.read(access.ALL, ref, home=self.home, **options)

    def db(self):
        return index._path(access.authorize(access.ALL, home=self.home), self.home)

    def test_adding_targeted_grant_preserves_global_index_exclusions_and_cleanup(self):
        self.enable(excluded=(str(self.c),), allow_mcp=True)
        self.seed(self.a, "log")
        index.refresh(self.home)
        db = self.db()
        self.assertTrue(db.is_file())
        access.change(str(self.b), ["claude"], home=self.home)
        self.assertEqual(access.status(self.home)["mode"], "all")
        self.assertEqual(access.status(self.home)["exclusions"], [str(self.c)])
        self.assertEqual(self.db(), db)
        self.assertEqual(access.authorize(str(self.b), home=self.home).sources, ("claude",))
        self.assertTrue(self.search()["hits"])
        access.configure("off", home=self.home)
        self.assertFalse(db.exists())

    def test_follow_connected_survives_adding_and_removing_an_independent_grant(self):
        with patch.object(access, "connected_sources", return_value=("codex",)) as connected:
            access.configure("all", excluded=[str(self.c)], home=self.home)
            access.change(str(self.a), ["claude"], home=self.home)
            connected.return_value = ()
            self.assertIsNone(access.mcp_mode(str(self.b), self.home))
            self.assertEqual(access.authorize(str(self.a), home=self.home).sources, ("claude",))
            connected.return_value = ("antigravity",)
            self.assertEqual(access.authorize(access.ALL, home=self.home).sources, ("antigravity",))
            st = access.change(str(self.a), remove=True, home=self.home)
            self.assertTrue(st["follow_connected"])
            self.assertEqual(st["exclusions"], [str(self.c)])
            self.assertEqual(st["sources"], ["antigravity"])

    def test_follow_connected_filters_counts_and_retires_only_disconnected_logs(self):
        self.seed(self.a, "first")
        self.seed(self.b, "second", source="claude")
        with patch.object(access, "connected_sources", return_value=("codex", "claude")) as connected:
            index.refresh(self.home)
            self.assertEqual(access.status(self.home)["index"]["files"], 2)
            self.search(source="codex")
            self.assertEqual(access.status(self.home)["index"]["files"], 2)
            connected.return_value = ("codex",)
            self.assertEqual(access.status(self.home)["index"], dict(files=1, projects=1, messages=1))
            self.search()
            with sqlite3.connect(self.db()) as db:
                self.assertEqual(db.execute("SELECT source FROM logs").fetchall(), [("codex",)])

    def test_no_data_discovery_on_settings_and_v1_permissions_never_expand(self):
        with patch.object(sources.Scan, "files", side_effect=AssertionError):
            v1 = access.change(str(self.a), ["codex"], allow_mcp=True, home=self.home)
            self.assertEqual(json.loads(access.config_path(self.home).read_bytes())["version"], 1)
            self.assertFalse(access.mcp_enabled(str(self.b), self.home))
            with self.assertRaises(access.SessionError):
                self.search()
            new = self.enable(revision=v1["revision"])
            self.assertNotIn("key", str(new))
            self.assertFalse(self.db().exists())
            self.assertEqual(access.mcp_target(str(self.a), self.home), str(self.a))
            self.assertFalse(access.mcp_enabled(str(self.b), self.home))
            with self.assertRaises(access.SessionError):
                self.enable(allow_mcp=True, revision=v1["revision"])
            access.change(str(self.b), ["claude"], home=self.home)
            self.assertTrue(access.authorize(access.ALL, home=self.home))
            access.change_all(home=self.home, remove=True)
            self.assertEqual(len(access.status(self.home)["projects"]), 2)
            self.assertEqual(json.loads(access.config_path(self.home).read_bytes())["version"], 1)
            self.assertTrue(access.mcp_enabled(str(self.a), self.home))

    def test_reject_untrusted_all_flag_or_malformed_exclusion(self):
        for forbidden in ([".."], ["/"], ["relative"], [str(self.a) + "/../other"], "string", [3], ["//remote/share"]):
            with self.assertRaises(access.SessionError):
                self.enable(excluded=forbidden)
        for bad in ([], None, ["other"]):
            with self.assertRaises(access.SessionError):
                self.enable(sources=bad)
        self.enable(allow_mcp=True)
        obj = json.loads(access.config_path(self.home).read_text())
        obj["version"] = 1
        access.config_path(self.home).write_text(json.dumps(obj))
        self.assertFalse(access.mcp_enabled(str(self.a), self.home))
        with self.assertRaises(access.SessionError):
            self.search()

    def test_exclusions_block_descendants_preserve_siblings_and_obey_environment(self):
        access.change(str(self.b), ["codex"], allow_mcp=True, home=self.home)
        self.enable(excluded=(str(self.b),), allow_mcp=True)
        for i, project in enumerate((self.a, self.b, self.b / "nested", str(self.b) + "-other")):
            self.seed(project, f"item{i}")
        data = self.search()
        self.assertEqual({h["project"] for h in data["hits"]}, {"Project A", "Project B-other"})
        self.assertFalse(data["partial"])
        with self.assertRaises(access.SessionError):
            recall.search(str(self.b), "雪山", home=self.home)
        for changes in ({"UNIFIED_MEMORY_ENV_ID": "test-two"}, {"UNIFIED_MEMORY_ORIGIN": "hook"}):
            with patch.dict(os.environ, changes):
                with self.assertRaises(access.SessionError):
                    self.search(mcp=True)
                self.assertFalse(access.mcp_enabled(str(self.a), self.home))

    def test_source_boundaries_conflicting_metadata_and_ambiguous_workspace(self):
        self.enable(sources=tuple(access.SOURCES), excluded=(str(self.b),))
        for source in access.SOURCES:
            self.seed(self.a, source, source=source)
            self.seed(self.b, source + "secret", source=source)
            self.assertEqual(len(self.search(source=source)["hits"]), 1)
        with self.assertRaises(access.SessionError):
            self.search(source="other")
        bad = self.seed(self.a, "mix")
        with bad.open("a") as fp:
            fp.write(json.dumps({"type":"turn_context", "payload":{"cwd":str(self.b)}}) + "\n")
        data = self.search()
        self.assertEqual(len(data["hits"]), 4)
        self.assertNotIn("Project B", str(data))
        agy = next(h for h in data["hits"] if h["source"] == "antigravity")
        companion = self.home / ".gemini/antigravity/conversations/antigravity.db"
        with sqlite3.connect(companion) as db:
            db.execute("UPDATE trajectory_metadata_blob SET data=?", (fixtures.workspace(self.b),))
        db.close()
        self.assertFalse(self.search(source="antigravity")["hits"])
        with self.assertRaises(access.SessionError):
            self.read(agy["ref"])

    def test_vetted_contentless_index_avoids_plaintext_in_database(self):
        self.enable()
        self.seed(self.a, "private-keyword", ("user", "雪山测试 extremelySpecificString123"),
                  ("user", "雪山 password=doNotInclude"), ("user", "# AGENTS.md instructions\n雪山"),
                  ("assistant", "雪山确定截止在周五"))
        result = self.search()
        self.assertEqual(result["hits"][0]["turns_hit"], 2)
        self.assertNotIn("password", str(result))
        db = self.db()
        if os.name == "posix":
            self.assertEqual(db.stat().st_mode & 0o777, 0o600)
            self.assertEqual(db.parent.stat().st_mode & 0o777, 0o700)
        for text in ("雪山", "private-keyword", "extremelySpecificString123", "doNotInclude", str(self.home),
                     "Project A", "AGENTS.md", result["hits"][0]["ref"]):
            self.assertNotIn(text.encode(), db.read_bytes())
        with sqlite3.connect(db) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM turns").fetchone()[0], 2)
        conn.close()
        self.enable(allow_mcp=True)
        self.assertFalse(db.exists())
        with self.assertRaises(access.SessionError):
            self.read(result["hits"][0]["ref"])

    def test_changed_unchanged_and_deleted_files_and_project_rebinding(self):
        self.enable()
        path = self.seed(self.a, "grow")
        self.seed(self.b, "stable", ("user", "灯塔"))
        data = self.search()
        ref = data["hits"][0]["ref"]
        self.assertEqual(data["coverage"]["updated"], 2)
        with patch.object(formats, "parse", side_effect=AssertionError):
            self.assertFalse(self.search("不存在")["hits"])
        with path.open("a") as stream:
            stream.write(json.dumps(fixtures.codex("user", "后续选择海岛", fixtures.stamp("2026-06-16"))) + "\n")
        self.assertTrue(self.read(ref)["later_user"])
        changed = self.search("海岛")
        self.assertEqual(changed["coverage"]["updated"], 1)
        self.assertTrue(changed["hits"])
        self.seed(self.b, "grow")
        with self.assertRaises(access.SessionError):
            self.read(ref)
        self.assertFalse(self.search("海岛")["hits"])
        new = self.search()["hits"][0]
        self.assertEqual(new["project"], "Project B")
        path.unlink()
        self.assertFalse(self.search()["hits"])
        with self.assertRaises(access.SessionError):
            self.read(new["ref"])
        with sqlite3.connect(self.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM logs").fetchone()[0], 1)
        db.close()

    def test_direct_dialogue_over_recent_recap_and_date_filtered_followup(self):
        self.enable()
        self.seed(self.a, "recap", ("user", "最新转述 雪山 K17 " + "材料" * 500, "2026-07-01"))
        self.seed(self.b, "discussion", ("user", "雪山 K17 时间"), ("assistant", "雪山 K17 定于周四"),
                  ("user", "改成周五", "2026-06-17"))
        self.seed(self.c, "self", ("user", "雪山 K17 是什么？", "2026-07-02"))
        data = self.search("K17")
        first = data["hits"][0]
        self.assertEqual(first["project"], "Project B")
        self.assertTrue(first["later_user"])
        self.assertIn("改成周五", str(self.read(first["ref"], after=0, follow_up=True)))
        self.assertEqual(len(self.search("K17", project_id=first["project_id"])["hits"]), 1)
        self.assertEqual(len(self.search("K17", role="assistant")["hits"]), 1)
        cutoff = self.search("K17", until="2026-06-15")["hits"][0]
        self.assertFalse(cutoff["later_user"])
        self.assertNotIn("改成周五", str(self.read(cutoff["ref"], follow_up=True)))
        with self.assertRaises(access.SessionError):
            self.search(project_id=str(self.a))

    def test_normalization_short_chinese_exact_ids_and_unusual_terms(self):
        self.enable()
        text = "在雪山选ＰＰ４，EP4/CP4 以及Ａ-Ｂ，ßß，版本 0.1.44。验收 OK！"
        self.seed(self.a, "mixed", ("assistant", text))
        for query in ("雪山", "pp4", "选PP4", "EP4 CP4", "EP4／CP4",
                      "a-b", "ßß", "版本 0.1.44", "验收", "ＯＫ"):
            self.assertTrue(self.search(query)["hits"], query)
        for query in ("pp40", "pp", "EP", "0.1.4", "验收 丢失", "Pp4-CP4"):
            self.assertFalse(self.search(query)["hits"], query)

    def test_bad_index_link_never_followed_and_no_grant_side_effect(self):
        self.enable()
        path = self.db()
        path.parent.mkdir(mode=0o700, parents=True)
        original = self.home / "unrelated"
        original.write_text("unrelated")
        path.symlink_to(original)
        with self.assertRaises(access.SessionError):
            self.search()
        access.change_all(remove=True, home=self.home)
        self.assertEqual(original.read_text(), "unrelated")

    def test_concurrent_change_rejected_even_with_cached_hits(self):
        self.enable()
        self.seed(self.a, "first")
        ref = self.search()["hits"][0]["ref"]
        original = sources.Scan.messages

        def revoke(scan, item):
            rows = original(scan, item)
            access.change_all(remove=True, home=self.home)
            return rows

        with patch.object(sources.Scan, "messages", revoke):
            with self.assertRaises(access.SessionError):
                self.search()
        with self.assertRaises(access.SessionError):
            self.read(ref)

    def test_partial_batches_make_progress_without_reprocessing_unchanged_files(self):
        self.enable()
        for i in range(5):
            self.seed(self.a, str(i))
        with patch.object(index, "MAX_FILES", 2):
            data = [self.search() for _ in range(3)]
        self.assertEqual([d["coverage"]["updated"] for d in data], [2, 2, 1])
        self.assertEqual([d["coverage"]["pending"] for d in data], [3, 1, 0])
        self.assertEqual([d["partial"] for d in data], [True, True, False])
        self.assertEqual(len(data[-1]["hits"]), 5)

    def test_warm_seek_checks_original_and_full_rebind_when_header_changes(self):
        self.enable(excluded=(str(self.b),))
        path = self.seed(self.a, "long", *(("user", f"无关行 {i}") for i in range(400)),
                         ("user", "雪山那个方案"), ("assistant", "后续答复"))
        self.search()
        original = formats._codex
        with patch.object(formats, "_codex", wraps=original) as adapter:
            hit = self.search()["hits"][0]
        self.assertLess(adapter.call_count, 5)
        self.assertIn("雪山", hit["snippet"])
        # A wrong offset is never authority, even if it points to another valid message.
        with sqlite3.connect(self.db()) as conn:
            conn.execute("UPDATE turns SET pos=(SELECT min(pos) FROM turns)")
        conn.close()
        self.assertEqual(self.search()["hits"][0]["snippet"], hit["snippet"])
        old_time = path.stat().st_mtime_ns
        path.write_text(path.read_text().replace(str(self.a), str(self.b)))
        os.utime(path, ns=(old_time, old_time))
        self.assertFalse(self.search()["hits"])

    def test_large_number_of_term_collisions_does_not_hide_literal(self):
        self.enable()
        # Both strings contain the same three bigrams but only one exact literal.
        self.seed(self.a, "literal", ("user", "春夏秋冬"), *(("user", "春夏、夏秋、秋冬") for _ in range(65)))
        self.assertEqual(self.search("春夏秋冬")["hits"][0]["snippet"], "春夏秋冬")
        self.assertFalse(self.search("春夏秋冬天")["hits"])

    def test_cross_scope_retries_concurrent_append_but_rejects_later_conflict(self):
        self.enable(excluded=(str(self.b),))
        path = self.seed(self.a, "grow")
        original = formats.parse

        def appending(*args, **kwargs):
            rows = original(*args, **kwargs)
            if not ran:
                ran.append(1)
                with path.open("a") as out:
                    out.write(json.dumps(event) + "\n")
            return rows

        ran = []
        event = fixtures.codex("user", "改成明年", fixtures.stamp("2026-06-18"))
        with patch.object(formats, "parse", appending):
            self.assertTrue(self.search()["hits"][0]["later_user"])
        event = {"type": "turn_context", "payload": {"cwd": str(self.b)}}
        ran.clear()
        with patch.object(formats, "parse", appending):
            self.assertFalse(self.search()["hits"])
        self.assertFalse(self.search()["hits"])

    def test_only_product_runtime_and_explicit_absolute_decoder_are_trusted(self):
        import plistlib
        contents = self.home / "Product.app/Contents"
        runtime = contents / "MacOS/Unified Memory"
        runtime.parent.mkdir(parents=True)
        runtime.write_bytes(b"")
        runtime.chmod(0o700)
        info = contents / "Info.plist"
        info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "local.unifiedmemory.desktop",
                                         "CFBundleExecutable": runtime.name}))
        module = contents / "Resources/framework/scripts/session_sources.py"
        with patch.object(sources.sys, "platform", "darwin"), patch.object(sources, "__file__", str(module)), \
                patch.dict(os.environ, {"UNIFIED_MEMORY_DISABLE_APP_FALLBACK": "1"}):
            os.environ.pop("UNIFIED_MEMORY_ZSTD_NODE", None)
            self.assertEqual(sources._codec_runtime(), str(runtime))
            info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "elsewhere"}))
            self.assertEqual(sources._codec_runtime(), "")
            runtime.unlink()
            self.assertEqual(sources._codec_runtime(), "")
            os.environ["UNIFIED_MEMORY_ZSTD_NODE"] = "node"
            self.assertEqual(sources._codec_runtime(), "")
            os.environ["UNIFIED_MEMORY_ZSTD_NODE"] = "/trusted/explicit"
            self.assertEqual(sources._codec_runtime(), "/trusted/explicit")

    def test_verified_append_reuses_existing_postings_but_detects_prefix_edits(self):
        self.enable(excluded=(str(self.b),))
        path = self.seed(self.a, "big", ("user", "雪山 冬季"))
        raw = {"type": "response_item", "payload": {"type": "function_call_output", "output": "X" * 300000}}

        def append(row):
            with path.open("a") as fp:
                fp.write(json.dumps(row) + "\n")

        append(raw)
        self.assertTrue(self.search()["hits"])
        # A machine event alone must not lose the previous hits.
        append({"type": "event_msg", "payload": {"type": "heartbeat"}})
        with patch.object(index, "_tokens", wraps=index._tokens) as tokens:
            data = index.refresh(self.home)
        self.assertEqual(tokens.call_count, 0)
        self.assertEqual(data["coverage"]["updated"], 1)
        self.assertTrue(self.search()["hits"])
        append(fixtures.codex("assistant", "新的海岛安排", fixtures.stamp("2026-06-20")))
        with patch.object(index, "_tokens", wraps=index._tokens) as tokens:
            index.refresh(self.home)
        self.assertEqual(tokens.call_count, 1)
        self.assertTrue(self.search("海岛")["hits"])
        self.assertTrue(self.search()["hits"])
        # It grew, but the old prefix is different. Reparse from the start.
        path.write_text(path.read_text().replace("雪山", "晨雾"))
        append(fixtures.codex("user", "再读一遍", fixtures.stamp("2026-06-21")))
        self.assertFalse(self.search()["hits"])
        self.assertTrue(self.search("晨雾")["hits"])
        append({"type": "turn_context", "payload": {"cwd": str(self.b)}})
        self.assertFalse(self.search("晨雾")["hits"])
        self.assertFalse(self.search("海岛")["hits"])

    def test_incomplete_tail_can_never_preserve_old_evidence_after_conflict(self):
        self.enable()
        path = self.seed(self.a, "big", ("user", "雪山 试验"))
        with path.open("a") as f:
            f.write(json.dumps({"type": "event_msg", "padding": "X" * 300000}) + "\n")
        self.assertTrue(self.search()["hits"])
        with path.open("a") as f:
            f.write('{"type":"turn_context","payload":')
        self.assertFalse(self.search()["hits"])
        with path.open("a") as f:
            f.write(json.dumps({"cwd": str(self.b)}) + "}\n")
        self.assertFalse(self.search()["hits"])

    def test_claude_crosses_directories_without_stitching_neighbors_or_dates(self):
        self.enable(sources=["claude"])
        path = self.seed(self.a, "work", ("user", "雪山甲"), ("assistant", "甲方向"),
                         ("user", "雪山乙"), ("assistant", "乙方向"), ("user", "雪山丙"), source="claude")
        events = [json.loads(line) for line in path.read_text().splitlines()]
        events[2]["cwd"] = events[3]["cwd"] = str(self.b)
        fixtures.write(path, events)
        result = self.search()
        self.assertEqual(result["coverage"]["projects"], 2)
        self.assertEqual(len(result["hits"]), 3)
        for hit in result["hits"]:
            data = self.read(hit["ref"], before=3, after=4, follow_up=True)
            self.assertEqual(data["project"], hit["project"])
            self.assertEqual(sum("雪山" in row["text"] for row in data["messages"]), 1)
            self.assertFalse(data["later_user"])
            self.assertFalse(data["has_earlier"])
            self.assertFalse(data["has_later"])
        b = next(h for h in result["hits"] if h["project"] == self.b.name)
        self.assertEqual(len(self.search(project_id=b["project_id"])["hits"]), 1)
        self.enable(sources=["claude"], excluded=[str(self.b)])
        self.assertFalse(self.search("乙方向")["hits"])
        self.assertEqual(len(self.search()["hits"]), 2)
        ref = self.search("雪山甲")["hits"][0]["ref"]
        self.assertNotIn("雪山丙", str(self.read(ref, follow_up=True)))
        with self.assertRaises(access.SessionError):
            self.read(b["ref"])

    def test_two_cold_readers_do_not_build_twice(self):
        self.enable()
        self.seed(self.a, "one")
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.search(), range(2)))
        self.assertEqual(sorted(r["coverage"]["updated"] for r in results), [0, 1])
        self.assertTrue(all(len(r["hits"]) == 1 for r in results))


if __name__ == "__main__":
    unittest.main()
