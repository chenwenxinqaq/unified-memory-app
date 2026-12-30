"""Two processes using the same Markdown files must recall only applicable entries."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("mcp", "scripts", "tests")]
import server
import upkeep
from test_search_resilience import _store


class EnvironmentRecallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        env = patch.dict(os.environ, HOME=str(self.base), UNIFIED_MEMORY_ENV_ID="machine-a",
                         UNIFIED_MEMORY_STATE_DIR=str(self.base / "state"),
                         UNIFIED_MEMORY_ROOT=str(self.base / "personal"))
        env.start()
        self.addCleanup(env.stop)
        self.store = _store(self.base, "personal")
        self.lib = self.store.root
        self.store.upsert_entry("L1", "general", "测试指南", "通用案例", "参考 projects/install.md", scope="global")
        self.store.upsert_entry("L3", "install", "测试 Bluejay", "Bluejay 配置", "## 分段\n\n驱动降到 540 即可。methods/general.md")
        self.store.upsert_entry("L2", "note", "测试 Bluejay 手记", "Bluejay", "私人内容", user_managed=True)
        self.store.upsert_entry("L1", "old", "Bluejay 历史", "不再适用", "历史", valid_until="2000-01-01")

    def cli(self, machine, *args, check=True):
        result = subprocess.run([sys.executable, "-B", str(CODE / "scripts/memoryctl.py"), *args],
                                cwd=self.base, env=dict(os.environ, UNIFIED_MEMORY_ENV_ID=machine),
                                capture_output=True, text=True, timeout=15, check=check)
        return json.loads(result.stdout) if check else result

    def test_filter_before_scoring_limits_links_and_index_projection(self):
        store = self.store
        original = store.index_path.read_bytes()
        self.assertEqual(store.search("Bluejay")[0]["environment_id"], "machine-a")
        self.assertTrue(store.read_entry("methods/general.md")["backlinks"])
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="machine-b"):
            for query in ("Bluejay", "最近工作", "测试", ""):
                for ranker in ("legacy", "bm25f", "hybrid"):
                    hits = store.search(query, include_expired=True, include_archived=True, ranker=ranker)
                    self.assertNotIn("Bluejay", str(hits))
                    self.assertNotIn("see_also", str(hits))
            self.assertEqual([x["path"] for x in store.list_entries()], ["methods/general.md"])
            for kw in ({}, {"section": "L3"}, {"outline": True}, {"full": True},
                       {"start_line": 1, "end_line": 9999}):
                result = store.read_entry("MEMORY.md", **kw)
                self.assertNotIn("Bluejay", str(result))
                self.assertNotIn("expired_refs", result)
                with self.assertRaises(ValueError):
                    store.read_entry("projects/install.md", **kw)
            batch = store.read_entries(["projects/install.md", "user-managed/note.md", "methods/general.md"])
            self.assertEqual(batch["count"], 1)
            self.assertNotIn("links", batch["entries"][0])
            self.assertNotIn("backlinks", batch["entries"][0])
            self.assertNotIn("Bluejay", str(batch))
            self.assertNotIn("index-orphan", str(store.lint()))
            self.assertNotIn("Bluejay", str(upkeep.build_morning_note(store)))
        self.assertEqual(original, store.index_path.read_bytes())

    def test_broken_bindings_and_conflict_copies_cannot_be_legacy_records(self):
        for i, head in enumerate(('environment_id: ""\n---', 'environment_id: wrong\nenvironment_id: machine-a\n---',
                                 'environment_id: machine-a', 'environment_id: ../invalid\n---')):
            path = self.lib / "methods" / f"bad{i}.md"
            path.write_text("---\n" + head + "\n# Redfin\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.store.read_entry("methods/" + path.name)
        conflict = self.lib / "MEMORY.conflict-20261212-123456.md"
        conflict.write_text("# Redfin\n")
        with self.assertRaises(ValueError):
            self.store.read_entry(conflict.name)
        with self.store.index_path.open("a") as fh:
            fh.write("- Redfin\n- [Redfin](methods/bad0.md)\n- [Redfin](methods/missing.md)\n")
        self.assertNotIn("Redfin", self.store.read_entry("MEMORY.md")["content"])
        self.assertFalse(self.store.search("Redfin"))

    def test_unknown_sections_misplaced_rows_and_expired_notes(self):
        store = self.store
        store.upsert_entry("L2", "memo", "机内备忘", "已过期", "备忘", user_managed=True, valid_until="2001-01-01")
        index = store.index_path.read_text()
        store.index_path.write_text("# §0\n## Projects L3\n- [PRIVATE](projects/install.md) — marker\n" +
                                   index.replace("## L0", "## L0\n- [Redfin](methods/general.md)"))
        result = store.read_entry("MEMORY.md")
        self.assertNotIn("PRIVATE", str(result))
        self.assertNotIn("Redfin", str(result))
        self.assertEqual(result["expired_refs"], ["methods/old.md"])
        self.assertNotIn("expired_refs", store.read_entry("MEMORY.md", section="L2"))
        store.allowed_layers = {"L1"}
        store.role = "shared"
        self.assertEqual([it["layer"] for it in store.list_entries()], ["L1"])
        self.assertNotIn("marker", str(store.read_entry("MEMORY.md")))

    def test_aliases_do_not_bypass_index_and_layer_checks(self):
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="machine-b"):
            for alias in ("Memory.md", "memory.md", "MEMORY.MD"):
                with self.assertRaises(ValueError):
                    self.store.read_entry(alias)
        self.store.allowed_layers = {"L3"}
        self.store.allow_user_managed = False
        for path in ("Methods/general.md", "User-Managed/note.md"):
            with self.assertRaises(ValueError):
                self.store.read_entry(path)

    def test_horizontal_rule_body_is_not_an_unclosed_metadata_loop(self):
        for body in ("---\n这是正文", "# 示例\n---\n这是正文"):
            self.assertEqual(server.strip_generated_header(body), body)

    def test_handshake_binds_reads_and_writes_until_reconnect(self):
        def rpc(method, **params):
            return server.process_one_message(self.store, dict(id=1, method=method, params=params))

        self.assertIn("result", rpc("initialize"))
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="machine-b"):
            self.assertIn("error", rpc("initialize"))
            for tool, args in (("memory_list", {}), ("memory_upsert", dict(
                    layer="L1", name="other", title="Example", description="demo", body="body"))):
                result = rpc("tools/call", name=tool, arguments=args)["result"]
                self.assertTrue(result["isError"])
                self.assertIn("重新连接", str(result))
        self.assertFalse((self.lib / "methods/other.md").exists())
        self.assertNotIn("isError", rpc("tools/call", name="memory_list")["result"])

    def test_contract_and_cross_library_search(self):
        workspace = server.WorkspaceStore(self.lib, home=self.base)
        self.addCleanup(workspace.shutdown)
        other = _store(self.base, "second")
        other.upsert_entry("L3", "release", "测试 Bluejay", "步骤", "内容")
        workspace._stores["second"] = other
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="machine-b"):
            expected = dict(scope_version=1, current_environment_id="machine-b", memory_root=str(self.lib.resolve()))
            init = server.process_one_message(workspace, {"id": 1, "method": "initialize", "params": {}})
            self.assertEqual(init["result"]["capabilities"]["experimental"]["unified_memory"], expected)
            self.assertTrue(expected.items() <= workspace.list_libraries()[0].items())
            for tool in ("memory_search", "memory_list"):
                _, data = server._handle_tool_call(workspace, tool, dict(query="测试", library="*", compact=True))
                self.assertEqual([hit["ref"] for hit in data], ["methods/general.md"])

    def test_cli_review_does_not_modify_files_and_old_version_allows_intentional_rebinding(self):
        file = self.lib / "methods/legacy.md"
        file.write_text("# Legacy\n\n项目在/Users/demo/folder。\n", encoding="utf-8")
        original = file.read_bytes()
        review = self.cli("machine-b", "environment", "--review")
        self.assertEqual(review["current_environment_id"], "machine-b")
        self.assertEqual([x["path"] for x in review["review"]], ["methods/legacy.md"])
        self.assertEqual(original, file.read_bytes())
        old = self.cli("machine-a", "read", "methods/legacy.md")
        write = ("write", "--layer", "L1", "--name", "legacy", "--title", "Legacy", "--body", "new")
        self.assertNotEqual(self.cli("machine-a", *write, "--scope", "local", check=False).returncode, 0)
        self.assertEqual(original, file.read_bytes())
        receipt = self.cli("machine-a", *write, "--scope", "local", "--expected-updated-at", old["updated_at"])
        self.assertEqual(receipt["environment_id"], "machine-a")
        self.assertNotEqual(self.cli("machine-b", "read", "methods/legacy.md", check=False).returncode, 0)
        self.assertEqual(self.cli("machine-b", "search", "Bluejay"), [])

    def test_contending_writers_cannot_overwrite_another_environment(self):
        def create(machine):
            return self.cli(machine, "write", "--layer", "L1", "--name", "parallel", "--title", "Test",
                            "--body", machine, check=False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(create, ["machine-a", "machine-b"]))
        self.assertEqual(sum(result.returncode == 0 for result in outcomes), 1, outcomes)
        self.assertEqual(self.store.index_path.read_text().count("(methods/parallel.md)"), 1)
