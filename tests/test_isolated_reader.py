"""Tests for length-gated isolated-session preprocessing of oversized memory reads."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))
sys.path.insert(0, str(CODE / "tests"))

import antigravity_hook  # noqa: E402
import cursor_hook  # noqa: E402
import isolated_reader  # noqa: E402
import server as mcp_server  # noqa: E402
from test_search_resilience import _store  # noqa: E402


def _make_long_body(section_count=6, chars_per_section=1800):
    parts = ["总览说明：这是一个很长的项目跟踪记忆。"]
    for idx in range(1, section_count + 1):
        filler = f"第{idx}节普通过程记录。" * (chars_per_section // 10)
        parts.append(f"## 阶段 {idx}（2026-12-0{idx}）\n\n关键事实 K{idx}=VAL_{idx}。\n\n{filler}")
    return "\n\n".join(parts)


def _mock_runner_script(tmp_dir: Path, *, mode="echo"):
    script = tmp_dir / f"mock_runner_{mode}.py"
    if mode == "echo":
        script.write_text(
            "import os, re, sys\n"
            "data = sys.stdin.read()\n"
            "assert os.environ.get('UNIFIED_MEMORY_ISOLATED_READER') == '1', 'missing isolated flag'\n"
            "assert os.environ.get('UNIFIED_MEMORY_DISABLE_HOOKS') == '1', 'missing hook disable flag'\n"
            "assert 'BOTMUX_SESSION_ID' not in os.environ, 'BOTMUX env leaked'\n"
            "m = re.search(r'K(\\d+)=VAL_\\1', data)\n"
            "q = re.search(r'Caller lookup request: (.+)', data)\n"
            "q_text = q.group(1).strip() if q else 'summary'\n"
            "if '<chunk_extracts>' in data:\n"
            "    found = sorted(set(re.findall(r'K\\d+=VAL_\\d+', data)))\n"
            "    print(f'REDUCED({q_text}): ' + ', '.join(found))\n"
            "elif 'K5' in q_text and 'K5=VAL_5' not in data:\n"
            "    print('NO_RELEVANT_INFO')\n"
            "else:\n"
            "    hits = sorted(set(re.findall(r'K\\d+=VAL_\\d+', data)))\n"
            "    print(f'DISTILLED({q_text}): ' + ', '.join(hits))\n",
            encoding="utf-8",
        )
    elif mode == "fail":
        script.write_text("import sys; sys.stderr.write('boom'); sys.exit(1)\n", encoding="utf-8")
    return [sys.executable, str(script)]


class IsolatedReaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.store = _store(self.base, "personal")
        self.store.upsert_entry(
            layer="L3",
            name="short-note",
            title="短条目",
            description="常规长度",
            body="这是很短的正文，直接返回即可。",
            verified_at="2026-12-30",
        )
        self.store.upsert_entry(
            layer="L3",
            name="huge-project",
            title="超长项目日志",
            description="含多个阶段的长项目记忆",
            body=_make_long_body(section_count=6, chars_per_section=1800),
            verified_at="2026-12-30",
        )
        self.orig_audit_home = mcp_server.AUDIT_HOME
        mcp_server.AUDIT_HOME = self.home
        self.addCleanup(setattr, mcp_server, "AUDIT_HOME", self.orig_audit_home)

    def test_search_and_list_expose_chars_and_oversized_flag(self):
        with patch.dict(os.environ, {"UNIFIED_MEMORY_CONFIG_DIR": str(self.home / ".config/unified-memory")}):
            hits = self.store.search("超长项目")
            self.assertEqual(hits[0]["path"], "projects/huge-project.md")
            self.assertGreater(hits[0]["chars"], isolated_reader.DEFAULT_THRESHOLD_CHARS)
            self.assertTrue(hits[0]["oversized"])
            compact = mcp_server.compact_search_hit(hits[0])
            self.assertEqual(compact["chars"], hits[0]["chars"])
            self.assertTrue(compact["oversized"])

            listed = self.store.list_entries()
            by_path = {item["path"]: item for item in listed}
            self.assertTrue(by_path["projects/huge-project.md"].get("oversized"))
            self.assertNotIn("oversized", by_path["projects/short-note.md"])
            self.assertLess(by_path["projects/short-note.md"]["chars"], 200)

    def test_short_entry_reads_verbatim_through_mcp(self):
        _, data = mcp_server._handle_tool_call(self.store, "memory_read", {"path": "projects/short-note.md"})
        self.assertFalse(data["partial"])
        self.assertNotIn("gated", data)
        self.assertIn("直接返回即可", data["content"])

    def test_oversized_entry_without_query_is_gated_with_outline_and_metadata(self):
        _, data = mcp_server._handle_tool_call(self.store, "memory_read", {"path": "projects/huge-project.md"})
        self.assertTrue(data["partial"])
        self.assertTrue(data["oversized"])
        self.assertTrue(data["gated"])
        self.assertTrue(data["needs_distill"])
        self.assertNotIn("content", data)
        self.assertGreater(data["chars"], 8000)
        self.assertEqual(data["threshold_chars"], 8000)
        overview = self.store.read_entry("projects/huge-project.md")
        self.assertEqual(data["summary"], overview["summary"])
        self.assertEqual(data["total_lines"], overview["total_lines"])
        self.assertIn("updated_at", data)
        self.assertEqual(data["verified_at"], "2026-12-30")
        self.assertTrue(len(data["sections"]) >= 6)
        self.assertIn("query=", data["notice"])

    def test_gate_keeps_bounded_author_summary_only_for_document_overviews(self):
        path = "projects/huge-project.md"
        body = "## Details\n" + "x" * 9000 + "tail-marker"
        for summary in ("", "文" * 600):
            with self.subTest(length=len(summary)):
                text = f"---\ndescription: {summary}\n---\n# Guide\n\n{body}\n"
                (self.store.root / path).write_text(text, encoding="utf-8")
                _, item = mcp_server._handle_tool_call(self.store, "memory_read", {"path": path})
                self.assertTrue(item["gated"])
                self.assertEqual(item["total_lines"], len(text.splitlines()))
                self.assertEqual(item.get("summary"), summary[:512] or None)
                self.assertNotIn("tail-marker", str(item))
                self.assertNotIn("content", item)
                self.assertLessEqual(len(item["preview"]), 512)

    def test_raw_mode_and_outline_bypass_distillation(self):
        _, raw = mcp_server._handle_tool_call(
            self.store, "memory_read", {"path": "projects/huge-project.md", "mode": "raw"}
        )
        self.assertFalse(raw["partial"])
        self.assertIn("K5=VAL_5", raw["content"])
        self.assertNotIn("gated", raw)

        _, outlined = mcp_server._handle_tool_call(
            self.store, "memory_read", {"path": "projects/huge-project.md", "outline": True}
        )
        self.assertTrue(outlined["partial"])
        self.assertNotIn("gated", outlined)
        self.assertNotIn("K5=VAL_5", outlined["content"])

    def test_oversized_single_section_is_also_gated_unless_raw(self):
        self.store.upsert_entry(
            layer="L1",
            name="huge-sec",
            title="超大单节",
            description="单节超过阈值",
            body="## 巨大章节\n\n" + ("超长单节内容。" * 1500) + "\n\n## 短节\n\n短内容。",
        )
        _, short_sec = mcp_server._handle_tool_call(
            self.store, "memory_read", {"path": "methods/huge-sec.md", "section": "短节"}
        )
        self.assertIn("短内容", short_sec["content"])
        self.assertNotIn("gated", short_sec)

        _, big_sec = mcp_server._handle_tool_call(
            self.store, "memory_read", {"path": "methods/huge-sec.md", "section": "巨大章节"}
        )
        self.assertTrue(big_sec["gated"])
        self.assertTrue(big_sec["needs_distill"])
        self.assertEqual(big_sec["section"], "巨大章节")
        self.assertNotIn("content", big_sec)
        self.assertNotIn("summary", big_sec)
        self.assertNotIn("total_lines", big_sec)

    def test_server_backend_distills_caches_and_invalidates_on_edit(self):
        cmd = _mock_runner_script(self.base, mode="echo")
        isolated_reader.save_config(
            {
                "enabled": True,
                "threshold_chars": 8000,
                "mode": "hybrid",
                "backend": "command",
                "command": cmd,
                "cache_enabled": True,
            },
            home=self.home,
        )
        with patch.dict(os.environ, {"BOTMUX_SESSION_ID": "should-be-stripped"}):
            _, first = mcp_server._handle_tool_call(
                self.store,
                "memory_read",
                {"path": "projects/huge-project.md", "query": "查找 K5 的取值"},
            )
        self.assertTrue(first["distilled"])
        self.assertFalse(first["cache_hit"])
        self.assertEqual(first["reader_backend"], "command")
        self.assertEqual(first["focus_mode"], "extract")
        self.assertIn("K5=VAL_5", first["content"])
        self.assertGreater(first["saved_tokens"], 0)
        self.assertIn("updated_at", first)

        # Second identical call hits cache immediately without running subprocess.
        with patch.object(isolated_reader, "_run_command", side_effect=AssertionError("should use cache")):
            _, second = mcp_server._handle_tool_call(
                self.store,
                "memory_read",
                {"path": "projects/huge-project.md", "query": "查找 K5 的取值"},
            )
        self.assertTrue(second["distilled"])
        self.assertTrue(second["cache_hit"])
        self.assertEqual(second["content"], first["content"])

        # Appending to the file changes content hash -> cache invalidates cleanly.
        self.store.upsert_entry(
            layer="L3",
            name="huge-project",
            body="## 阶段 7（2026-12-30）\n\n关键事实 K7=VAL_7。",
            mode="append",
        )
        _, third = mcp_server._handle_tool_call(
            self.store,
            "memory_read",
            {"path": "projects/huge-project.md", "query": "查找 K5 的取值"},
        )
        self.assertFalse(third["cache_hit"])
        self.assertTrue(third["distilled"])

    def test_mega_entry_uses_chunked_map_reduce(self):
        cmd = _mock_runner_script(self.base, mode="echo")
        isolated_reader.save_config(
            {
                "enabled": True,
                "threshold_chars": 8000,
                "mode": "hybrid",
                "backend": "command",
                "command": cmd,
                "max_single_pass_chars": 9000,
                "chunk_chars": 4500,
            },
            home=self.home,
        )
        _, res = mcp_server._handle_tool_call(
            self.store,
            "memory_read",
            {"path": "projects/huge-project.md", "query": "全量知识压缩摘要"},
        )
        self.assertTrue(res["distilled"])
        self.assertEqual(res["focus_mode"], "summary")
        self.assertGreater(res["chunks"], 1)
        self.assertIn("REDUCED", res["content"])
        self.assertIn("K5=VAL_5", res["content"])

    def test_hybrid_falls_back_to_client_delegation_on_backend_failure(self):
        cmd = _mock_runner_script(self.base, mode="fail")
        isolated_reader.save_config(
            {
                "enabled": True,
                "threshold_chars": 8000,
                "mode": "hybrid",
                "backend": "command",
                "command": cmd,
            },
            home=self.home,
        )
        _, res = mcp_server._handle_tool_call(
            self.store,
            "memory_read",
            {"path": "projects/huge-project.md", "query": "提取阶段 5 结论"},
        )
        self.assertTrue(res["gated"])
        self.assertTrue(res["needs_isolated_read"])
        self.assertNotIn("content", res)
        self.assertIn('mode="raw"', res["delegation_prompt"])
        self.assertIn("提取阶段 5 结论", res["delegation_prompt"])
        self.assertIn("boom", res["fallback_reason"])
        self.assertNotIn("file_path", res)
        self.assertNotIn(str(self.store.root), res["delegation_prompt"])

    def test_disabled_reader_never_calls_runner_or_expands_an_implicit_read(self):
        path = "projects/huge-project.md"
        for config in ({"mode": "off"}, {"enabled": False}):
            isolated_reader.save_config(dict(config, backend="command"), home=self.home)
            with patch.dict(isolated_reader.RUNNERS, {"command": unittest.mock.Mock()}) as runners:
                for opts in ({"mode": "summary"}, {"mode": "extract", "query": "K5"}, {"query": "K5"}):
                    _, entry = mcp_server._handle_tool_call(self.store, "memory_read", dict(opts, path=path))
                    self.assertTrue(entry["reader_disabled"])
                    self.assertNotIn("K5=VAL_5", entry.get("content", ""))
                runners["command"].assert_not_called()
            _, raw = mcp_server._handle_tool_call(self.store, "memory_read", {"path": path, "full": True})
            self.assertIn("K5=VAL_5", raw["content"])

    def test_disabled_query_does_not_treat_an_entire_section_as_a_preview(self):
        self.store.upsert_entry(layer="L3", name="large-section", title="长章节", description="一节",
                                body="## First\n" + "正文" * 21000 + "END\n## Second\nOther")
        isolated_reader.save_config(dict(mode="off"), home=self.home)
        args = {"path": "projects/large-section.md", "section": "First", "query": "查找事实"}
        _, entry = mcp_server._handle_tool_call(self.store, "memory_read", args)
        self.assertTrue(entry["reader_disabled"])
        self.assertNotIn("END", entry.get("content", ""))
        _, combined = mcp_server._handle_tool_call(self.store, "memory_read", dict(args, outline=True))
        self.assertTrue(combined["reader_disabled"])
        self.assertNotIn("content", combined)
        _, raw = mcp_server._handle_tool_call(self.store, "memory_read", dict(args, mode="raw"))
        self.assertIn("END", raw["content"])
        self.assertNotIn("Other", raw["content"])
        isolated_reader.save_config(dict(mode="client"), home=self.home)
        _, gated = mcp_server._handle_tool_call(self.store, "memory_read", dict(args, outline=True))
        self.assertTrue(gated["gated"])
        self.assertIn('section="First"', gated["delegation_prompt"])

    def test_server_failure_is_local_to_the_failed_batch_entry(self):
        isolated_reader.save_config(dict(mode="server", backend="command", cache_enabled=False), home=self.home)
        large, small = "projects/huge-project.md", "projects/short-note.md"
        with patch.dict(isolated_reader.RUNNERS, {"command": unittest.mock.Mock(side_effect=RuntimeError("offline"))}):
            _, batch = mcp_server._handle_tool_call(self.store, "memory_read",
                                                    {"paths": [large, small], "query": "K5"})
            self.assertEqual([entry["ref"] for entry in batch["entries"]], [small])
            self.assertEqual([err["path"] for err in batch["errors"]], [large])
            self.assertIn("offline", batch["errors"][0]["error"])
            with self.assertRaisesRegex(RuntimeError, "offline"):
                mcp_server._handle_tool_call(self.store, "memory_read", {"path": large, "query": "K5"})

    def test_delegation_retains_qualified_reference_and_exact_section(self):
        entry = {"ref": "team:methods/example.md", "section": '题目 "一"', "content": "文" * 9000}
        result = isolated_reader.process_read_result(entry, query="find", config={"mode": "client"})
        prompt = result["delegation_prompt"]
        self.assertIn('path="team:methods/example.md"', prompt)
        self.assertIn("section=" + json.dumps(entry["section"], ensure_ascii=False), prompt)
        self.assertNotIn("file_path", result)

    def test_cache_binds_origin_and_limits_for_hits_and_misses(self):
        cfg = {"backend": "command", "max_output_chars": 2000}
        def run(ref):
            return isolated_reader.process_read_result(
                {"ref": ref, "content": "entry" * 2000}, home=self.home, config=cfg, mode="summary")
        runner = unittest.mock.Mock(return_value=("x" * 1500, "stub"))
        with patch.dict(isolated_reader.RUNNERS, {"command": runner}):
            self.assertFalse(run("a")["cache_hit"])
            self.assertTrue(run("a")["cache_hit"])
            self.assertFalse(run("b")["cache_hit"])
            cfg["max_output_chars"] = 400
            self.assertLessEqual(len(run("b")["content"]), 400)
            self.assertEqual(runner.call_count, 3)
            with patch.object(isolated_reader, "_read_cache", return_value={"content": "x" * 401}):
                self.assertLessEqual(len(run("b")["content"]), 400)

    def test_max_chunks_reports_unread_tail_and_does_not_cache_it(self):
        runner = unittest.mock.Mock(return_value=("NO_RELEVANT_INFO", "stub"))
        with patch.dict(isolated_reader.RUNNERS, {"command": runner}):
            for prefix in ("", "## Log\n"):
                entry = {"ref": "a", "content": prefix + "x" * 900000 + "TAIL"}
                result = isolated_reader.process_read_result(entry, query="target", home=self.home,
                                                             config={"backend": "command"})
                self.assertTrue(result["truncated"])
                self.assertLess(result["covered_chars"], len(entry["content"]))
                self.assertEqual(result["next_char"], result["covered_chars"] + 1)
                self.assertIn("未覆盖", result["notice"])
                self.assertNotIn("未在", result["content"])
            self.assertFalse(isolated_reader.reader_cache_dir(self.home).exists())

    def test_agy_uses_encoded_prompt_budget_for_map_and_reduce(self):
        prompts = []
        def fake(prompt, cfg):
            prompts.append(prompt)
            return ("长" * 1900, "stub")
        for body in ("字" * 34000, "## Mixed\n" + "汉字🐈A" * 25000):
            prompts.clear()
            with patch.dict(isolated_reader.RUNNERS, {"agy": fake}):
                result = isolated_reader.process_read_result(
                    {"ref": "a", "content": body + "TAIL"}, query="查询" * 1000,
                    config={"mode": "server", "backend": "agy", "cache_enabled": False})
            self.assertGreater(result["chunks"], 1)
            self.assertTrue(all(len(p.encode("utf-8")) <= 95000 for p in prompts))
            self.assertTrue(any("TAIL" in p for p in prompts))
            self.assertIn("<chunk_extracts>", prompts[-1])

    def test_batch_read_gates_only_oversized_entries(self):
        _, batch = mcp_server._handle_tool_call(
            self.store,
            "memory_read",
            {"paths": ["projects/short-note.md", "projects/huge-project.md"]},
        )
        self.assertEqual(batch["count"], 2)
        short_item, huge_item = batch["entries"]
        self.assertFalse(short_item["partial"])
        self.assertIn("直接返回即可", short_item["content"])
        self.assertTrue(huge_item["gated"])
        self.assertTrue(huge_item["needs_distill"])
        self.assertNotIn("content", huge_item)

    def test_recursion_guard_blocks_nested_reader_and_hooks(self):
        with patch.dict(os.environ, {"UNIFIED_MEMORY_ISOLATED_READER": "1"}):
            # Hooks immediately no-op inside isolated reader subprocesses.
            self.assertEqual(
                antigravity_hook.handle({"hookEventName": "PreInvocation", "lastUserInput": "之前说过什么"}, "umem", str(self.store.root)),
                {},
            )
            self.assertEqual(
                antigravity_hook.handle({"hookEventName": "Stop", "lastUserInput": "记住这个"}, "umem", str(self.store.root)),
                {"decision": "allow"},
            )
            self.assertEqual(
                cursor_hook.handle("beforeSubmitPrompt", {"prompt": "test"}, str(self.store.root)),
                {},
            )
            # Isolated reader itself refuses nested spawn.
            _, res = mcp_server._handle_tool_call(
                self.store,
                "memory_read",
                {"path": "projects/huge-project.md", "query": "找 K5"},
            )
            self.assertTrue(res["needs_isolated_read"])
            self.assertIn("recursion guard", res["fallback_reason"])

    def test_cli_reader_status_config_and_clear_cache(self):
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["UNIFIED_MEMORY_ROOT"] = str(self.store.root)
        env["UNIFIED_MEMORY_CONFIG_DIR"] = str(self.home / ".config/unified-memory")
        env["UNIFIED_MEMORY_STATE_DIR"] = str(self.home / ".local/state/unified-memory")

        def run_cli(*args):
            out = subprocess.check_output(
                [sys.executable, str(CODE / "scripts/memoryctl.py"), *args],
                env=env,
                text=True,
            )
            return json.loads(out)

        st = run_cli("reader", "status")
        self.assertEqual(st["config"]["threshold_chars"], 8000)
        self.assertEqual(st["config"]["mode"], "hybrid")

        updated = run_cli("reader", "config", "--threshold", "6000", "--mode", "client", "--backend", "codex")
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["config"]["threshold_chars"], 6000)
        self.assertEqual(updated["config"]["mode"], "client")
        self.assertEqual(updated["config"]["backend"], "codex")

        cleared = run_cli("reader", "clear-cache")
        self.assertTrue(cleared["ok"])


if __name__ == "__main__":
    unittest.main()
