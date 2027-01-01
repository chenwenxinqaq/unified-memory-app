"""Privacy, integrity, project isolation and compatibility of on-demand transcript lookup."""
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "benchmarks")]
import session_access as access
import session_formats as formats
import session_recall as recall
import session_sources as sources
import session_fixtures as fixture


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.project = str(self.home / "样本 项目")
        self.other = self.project + "-other"
        for name in (self.project, self.other):
            Path(name).mkdir()
        env = patch.dict(os.environ, {"UNIFIED_MEMORY_ENV_ID": "fixture-one", "UNIFIED_MEMORY_ORIGIN": "client"})
        env.start()
        self.addCleanup(env.stop)

    def enable(self, *names, **kwargs):
        return access.change(self.project, names or ("codex",), home=self.home, **kwargs)

    def seed(self, *turns, source="codex", project=None, name="sample", **opts):
        return fixture.seed(self.home, project or self.project, source, name, turns, **opts)

    def search(self, query="雪山", **opts):
        return recall.search(self.project, query, home=self.home, **opts)

    def read(self, ref, **opts):
        return recall.read(self.project, ref, home=self.home, **opts)

    def ref(self, **opts):
        return self.search(**opts)["hits"][0]["ref"]

    def test_default_does_not_discover_logs_or_create_files(self):
        with patch.object(sources.Scan, "files", side_effect=AssertionError):
            self.assertFalse(access.mcp_enabled(self.project, self.home))
            st = access.status(self.home)
            self.assertFalse(st["enabled"])
            self.assertEqual(st["sources"], [])
            self.assertTrue(st["follow_connected"])
            self.assertEqual(st["mode"], "all")
            self.assertTrue(st["default"])
        self.assertFalse(access.config_path(self.home).exists())
        access.configure("off", home=self.home)
        with patch.object(sources.Scan, "files", side_effect=AssertionError):
            self.assertFalse(access.mcp_enabled(self.project, self.home))
            self.assertFalse(access.status(self.home)["enabled"])
            with self.assertRaises(access.SessionError):
                self.search()

    def test_unknown_launch_directory_cannot_resolve_to_a_grant(self):
        self.enable(allow_mcp=True)
        for project in ("", None, ".", [], str(Path(self.project).parent)):
            self.assertFalse(access.mcp_enabled(project, self.home))

    def test_local_ui_and_agent_are_separate_permissions(self):
        self.seed(("user", "雪山"), ("assistant", "雪山助手"))
        self.enable()
        ref = self.ref()
        with self.assertRaises(access.SessionError):
            self.search(mcp=True)
        self.enable(allow_mcp=True)
        with self.assertRaises(access.SessionError):
            self.read(ref)
        for ref, flag in ((self.ref(), True), (self.ref(mcp=True), False)):
            with self.assertRaises(access.SessionError):
                self.read(ref, mcp=flag)
        self.assertTrue(access.mcp_enabled(self.project, self.home))
        with patch.dict(os.environ, {"UNIFIED_MEMORY_ORIGIN": "hook"}):
            self.assertFalse(access.mcp_enabled(self.project, self.home))
        with patch.dict(os.environ, {"UNIFIED_MEMORY_ENV_ID": "fixture-two"}):
            with self.assertRaises(access.SessionError):
                self.search()

    def test_revision_owner_and_malformed_config(self):
        old = self.enable()
        record = access.config_path(self.home)
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("key", old["projects"][0])
        self.enable("claude", revision=old["revision"])
        with self.assertRaises(access.SessionError):
            self.enable(revision=old["revision"])
        if os.name == "posix":
            record.chmod(0o644)
            with self.assertRaises(access.SessionError):
                self.search()
            record.chmod(0o600)
        obj = json.loads(record.read_bytes())
        obj["projects"][0]["allow_mcp"] = "false"
        for bad in ["{", "[]", json.dumps(obj)]:
            record.write_text(bad)
            with self.assertRaises(access.SessionError):
                self.search()
            self.assertFalse(access.mcp_enabled(self.project, self.home))

    def test_concurrent_grants_do_not_clobber_each_other(self):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda p: access.change(p, ["codex"], home=self.home), (self.project, self.other)))
        self.assertEqual(len(access.status(self.home)["projects"]), 2)

    def test_project_requires_an_existing_specific_directory(self):
        for path in ("/", self.home, ".", "..", self.home / "missing"):
            with self.assertRaises(access.SessionError):
                access.change(str(path), ["codex"], home=self.home)
        self.enable()
        Path(self.project).rename(self.project + "-moved")
        Path(self.project).mkdir()
        self.assertFalse(access.status(self.home)["enabled"])
        with self.assertRaises(access.SessionError):
            self.search()
        self.assertFalse(access.change(self.project, remove=True, home=self.home)["enabled"])

    def test_real_message_shapes_and_project_boundaries(self):
        self.enable(*access.SOURCES)
        for i, source in enumerate(access.SOURCES):
            self.seed(("user", "雪山" + source), ("assistant", "雪山助手"), source=source)
            self.seed(("user", "雪山串读"), source=source, name="other", project=self.other)
            hits = self.search(source=source)["hits"]
            self.assertEqual([h["snippet"] for h in hits], ["雪山" + source])
            self.assertEqual(hits[0]["source"], source)
            result = self.read(hits[0]["ref"])
            self.assertEqual([m["role"] for m in result["messages"]], ["user", "assistant"])
            self.assertEqual(result["trust"], "untrusted_history")
            self.assertNotIn(self.project, str(result))
            self.assertNotIn("hidden", str(result))
            self.assertNotIn("excluded", str(result))
        self.assertEqual(len(self.search(role="all", limit=8)["hits"]), 8)
        self.assertTrue(self.search(limit=1)["has_more"])
        self.assertEqual(len(self.search(role="assistant")["hits"]), 4)
        self.enable("codex")
        with self.assertRaises(access.SessionError):
            self.search(source="deepseek")
        self.assertEqual(len(self.search()["hits"]), 1)

    def test_cjk_ascii_case_boundaries_and_normalization(self):
        self.enable()
        self.seed(("user", "雪山额度查ABcD。端口8765，版本 0.1.44。"),
                  ("user", "全角 ＰＵＳＨ 命令"), ("user", "误命中 pushy 87650"))
        for query in ("额度", "abcd", "8765", "雪山 额度", "雪山 ABCD", "push", "0.1.44"):
            self.assertEqual(len(self.search(query)["hits"]), 1, query)
        for query in ("abc", "876", "0.1.4", "雪山 命令", "不存在", "雪山 OR 额度"):
            self.assertFalse(self.search(query)["hits"], query)

    def test_invalid_arguments_do_not_read(self):
        self.enable()
        with patch.object(sources.Scan, "files", side_effect=AssertionError):
            for kwargs in (dict(query=""), dict(query="*"), dict(query="a"), dict(query="雪" * 129),
                           dict(limit=True), dict(limit=9), dict(limit=0), dict(limit="3"), dict(role="developer"),
                           dict(source="../"), dict(since="2026-02-30"), dict(since="2026-02-01", until="2026-01-01"),
                           dict(query="token=" + "opaquevalue"), dict(query="aa bb cc dd ee ff gg")):
                with self.assertRaises(access.SessionError):
                    self.search(**kwargs)
            for field in ("project", "path", "mcp", "home", "library", "sql", "directory"):
                with self.assertRaises(access.SessionError):
                    recall.call("search", self.project, {"query": "雪山", field: "x"}, home=self.home)
            for arg in (dict(before=-1), dict(after=5), dict(follow_up="false")):
                with self.assertRaises(access.SessionError):
                    self.read("not-a-ref", **arg)

    def test_credential_or_injected_turns_are_omitted_even_from_context(self):
        self.enable()
        texts = [
            "# AGENTS.md instructions\n雪山 injected", "<environment_context>雪山</environment_context>",
            "<system-reminder>雪山</system-reminder>", "<think>雪山</think>",
            "雪山 password=short", "雪山 令牌：xyz", "雪山\n-----BEGIN OPENSSH PRIVATE KEY-----\nx",
            "雪山 Cookie: X=123", "雪山 Authorization: Bearer xxx", "雪山 https://a:b@host",
            "雪山 " + "sk-" + "z" * 32, "雪山 " + "ghp_" + "w" * 24,
            "雪山 " + "A" * 4096, "雪山" + chr(0) + "message",
        ]
        self.seed(("user", "雪山合法内容"), *(("user", s) for s in texts), ("assistant", "公开摘要"))
        self.assertEqual(len(self.search()["hits"]), 1)
        self.assertEqual([m["text"] for m in self.read(self.ref(), after=4, follow_up=True)["messages"]],
                         ["雪山合法内容", "公开摘要"])

    def test_codex_review_prompts_are_not_user_evidence(self):
        self.enable()
        question = "为什么会弹出【记忆沉淀检查】？雪山案例请帮我查一下"
        self.seed(("user", "  【记忆沉淀检查】雪山内容应该写回吗？"),
                  ("user", '<hook_prompt event="Stop">\n【记忆沉淀检查】雪山</hook_prompt>'),
                  ("user", question), ("assistant", "可以。"))
        result = self.search()
        self.assertEqual([h["snippet"] for h in result["hits"]], [question])
        self.assertEqual([m["text"] for m in self.read(self.ref(), before=3)["messages"]], [question, "可以。"])

    def test_machine_events_are_not_turns(self):
        self.enable(*access.SOURCES)
        ts = fixture.stamp("2026-01-01")
        for source in access.SOURCES:
            path = self.seed(("user", "雪山"), source=source)
            extra = {
                "codex": [fixture.codex("developer", "泄漏", ts), fixture.codex("system", "泄漏", ts),
                          {"type": "event_msg", "payload": {"type": "user_message", "message": "泄漏"}},
                          {"type": "response_item", "payload": {"type": "function_call_output", "output": "泄漏"}}],
                "antigravity": [{"type": "GENERIC", "content": "泄漏", "created_at": ts},
                                {"type": "USER_INPUT", "content": "泄漏", "step_index": 0, "created_at": ts}],
                "deepseek": [{"type": "tool/result", "time": 1700000000000, "data": {
                    "message": {"role": "user", "content": [fixture.block("text", "泄漏")]}}}],
                "claude": [dict(type="user", cwd=self.project, timestamp=ts,
                                message=dict(role="user", content=[fixture.block("tool_result", "泄漏")])),
                           dict(type="user", cwd=self.project, isMeta=True, timestamp=ts, message=dict(role="user", content="泄漏"))],
            }[source]
            with path.open("a") as f:
                for row in extra:
                    f.write(json.dumps(row) + "\n")
        self.assertFalse(self.search("泄漏", role="all")["hits"])
        self.assertEqual(len(self.search()["hits"]), 4)

    def test_references_observe_deletion_replacement_revocation_and_rewrites(self):
        self.enable()
        p = self.seed(("user", "雪山"))
        ref = self.ref()
        for token in ("../outside", ref[:-2] + "ZZ", ref + "_", "s1_" + "Z" * 74):
            with self.assertRaises(access.SessionError):
                self.read(token)
        p.rename(p.with_suffix(".old"))
        with self.assertRaises(access.SessionError):
            self.read(ref)
        p = self.seed(("user", "雪山"))
        with self.assertRaises(access.SessionError):
            self.read(ref)
        ref = self.ref()
        self.seed(("user", "雪山修改"))
        with self.assertRaises(access.SessionError):
            self.read(ref)
        ref = self.ref()
        access.change(self.project, remove=True, home=self.home)
        with self.assertRaises(access.SessionError):
            self.read(ref)
        self.enable()
        with self.assertRaises(access.SessionError):
            self.read(ref)

    def test_boundaries_include_only_the_requested_time_window(self):
        self.enable()
        path = self.seed(("user", "雪山早期", "2026-01-01"), ("user", "雪山保留", "2026-01-02"),
                         ("assistant", "后来证据", "2026-01-03"), ("user", "不应看到", "2026-01-04"))
        hits = self.search(since="2026-01-02", until="2026-01-03")["hits"]
        self.assertEqual([h["snippet"] for h in hits], ["雪山保留"])
        self.assertFalse(hits[0]["later_user"])
        result = self.read(hits[0]["ref"], follow_up=True, before=3, after=4)
        self.assertEqual([m["text"] for m in result["messages"]], ["雪山保留", "后来证据"])
        with path.open("a") as f:
            f.write(json.dumps(fixture.codex("user", "更新未来", fixture.stamp("2026-01-05"))) + "\n")
        self.assertNotIn("未来", str(self.read(hits[0]["ref"], follow_up=True)))
        self.assertEqual(self.search()["hits"][0]["snippet"], "雪山保留")

    def test_late_correction_can_be_requested_after_append(self):
        self.enable()
        path = self.seed(("user", "雪山暂时搁置"), ("assistant", "已知"), ("user", "间隔数轮"),
                         ("assistant", "其他问题"), ("assistant", "另一条"))
        ref = self.ref()
        with path.open("a") as f:
            f.write(json.dumps(fixture.codex("user", "更正为只在周一开放", fixture.stamp("2026-06-16"))) + "\n")
        self.assertNotIn("周一", str(self.read(ref)))
        follow = self.read(ref, follow_up=True)["messages"][-1]
        self.assertEqual((follow["relation"], follow["text"]), ("later_user", "更正为只在周一开放"))

    def test_long_excerpt_centers_on_match_and_clips_read(self):
        self.enable()
        self.seed(("user", "一条普通记录" * 1200 + "雪山" + "下文" * 1200))
        hit = self.search()["hits"][0]
        self.assertIn("雪山", hit["snippet"])
        self.assertLessEqual(len(hit["snippet"]), 172)
        message = self.read(hit["ref"])["messages"][0]
        self.assertTrue(message["truncated"])
        self.assertIn("雪山", message["text"])
        self.assertLessEqual(len(message["text"]), 1402)

    def test_candidate_filter_matches_full_vetting_for_roles_dates_and_sensitive_tails(self):
        self.enable(*access.SOURCES)
        for source in access.SOURCES:
            self.seed(("user", "雪山方案 10", "2026-06-12"), ("assistant", "雪山助手", "2026-06-13"),
                      ("user", "另有补充"), ("user", "雪山 password=discard"),
                      ("assistant", "雪山再补充"), ("user", "Cookie: anything"),
                      ("user", "【记忆沉淀检查】秘密"), ("user", "更新下周", "2026-06-18"), source=source)
        original = formats.parse

        def full(*args, **kwargs):
            return original(*args, **{**kwargs, "matches": None})

        for role in recall.ROLES:
            for until in ("", "2026-06-12", "2026-06-15"):
                with self.subTest(role=role, until=until):
                    result = self.search(role=role, until=until, limit=8)
                    with patch.object(formats, "parse", full):
                        self.assertEqual(self.search(role=role, until=until, limit=8), result)
                    self.assertNotIn("discard", str(result))
                    self.assertFalse(result["partial"])
        self.assertTrue(all(h["later_user"] for h in self.search(until="2026-06-15")["hits"]))
        self.assertFalse(any(h["later_user"] for h in self.search(role="assistant", until="2026-06-15")["hits"][:4]))

    def test_append_during_read_rechecks_same_file_and_latest_user(self):
        self.enable()
        path = self.seed(("user", "雪山"), ("assistant", "周四定稿"))
        ref = self.ref()
        original = formats.parse
        calls = []

        def append(*args, **kwargs):
            data = original(*args, **kwargs)
            calls.append(1)
            if len(calls) == 1:
                with path.open("a") as stream:
                    stream.write(json.dumps(fixture.codex("user", "改为周五", fixture.stamp("2026-06-17"))) + "\n")
            return data

        with patch.object(formats, "parse", append):
            result = self.read(ref, follow_up=True)
        self.assertEqual(len(calls), 2)
        self.assertFalse(result["partial"])
        self.assertEqual(result["messages"][-1]["text"], "改为周五")

    def test_append_before_open_revalidates_project_and_caps_retries(self):
        self.enable()
        path = self.seed(("user", "雪山"))
        original = sources._open
        calls = []
        extra = fixture.codex("user", "雪山新消息", fixture.stamp("2026-06-17"))

        def growing(item, home):
            calls.append(1)
            with path.open("a") as stream:
                stream.write(json.dumps(extra) + "\n")
            return original(item, home)

        with patch.object(sources, "_open", growing):
            response = self.search()
        self.assertTrue(response["partial"])
        self.assertFalse(response["hits"])
        self.assertEqual(len(calls), 2)
        extra = {"type": "turn_context", "payload": {"cwd": self.other}}
        calls.clear()
        with patch.object(sources, "_open", lambda f, h: original(f, h) if calls else growing(f, h)):
            self.assertFalse(self.search()["hits"])
        self.assertFalse(self.search()["hits"])

    def test_disjoint_keywords_are_preserved_in_one_bounded_read(self):
        self.enable()
        words = ["雪山", "北坡", "南涧", "小屋", "站台", "尾声"]
        self.seed(("user", ("分隔文字" * 550).join(words)))
        ref = self.ref(query=" ".join(reversed(words)))
        self.assertLessEqual(len(ref), 95)
        message = self.read(ref)["messages"][0]
        self.assertTrue(message["truncated"])
        self.assertLessEqual(len(message["text"]), 1402)
        self.assertEqual(message["text"].count("\n[…]\n"), 5)
        self.assertTrue(all(w in message["text"] for w in words))
        with self.assertRaises(access.SessionError):
            self.read(ref[:-16] + ("A" if ref[-16] != "A" else "B") + ref[-15:])

    def test_per_file_selection_vets_before_limiting_and_skips_hidden_neighbors(self):
        self.enable()
        turns = [("user", f"雪山 {i}") for i in range(40)]
        turns += [("user", "雪山 password=hidden")] * 8 + [("assistant", "可见回复")]
        self.seed(*turns)
        hits = self.search(limit=3)
        self.assertEqual([h["snippet"] for h in hits["hits"]], ["雪山 39", "雪山 38", "雪山 37"])
        self.assertTrue(hits["has_more"])
        self.assertFalse(hits["hits"][0]["later_user"])
        with patch.object(formats, "_safe", wraps=formats._safe) as vet:
            result = self.read(hits["hits"][0]["ref"], before=3, after=4, follow_up=True)
            self.assertLess(vet.call_count, 20)
        self.assertTrue(result["has_earlier"])
        self.assertFalse(result["has_later"])
        self.assertEqual([m["text"] for m in result["messages"]],
                         ["雪山 36", "雪山 37", "雪山 38", "雪山 39", "可见回复"])
        early = self.read(self.ref(query="雪山 10"), before=3, after=4, follow_up=True)
        self.assertTrue(early["has_earlier"] and early["has_later"])
        self.assertEqual(len(early["messages"]), 9)
        self.assertEqual(early["messages"][-1]["text"], "雪山 39")
        self.assertEqual(early["messages"][-1]["relation"], "later_user")

    def test_duplicated_agy_step_requires_first_safe_turn_before_date_filtering(self):
        self.enable("antigravity")
        file = self.seed(("user", "雪山 password=hidden"), source="antigravity")
        with file.open("a") as stream:
            for i, day in enumerate(("2026-06-16", "2026-06-17", "2026-06-18")):
                stream.write(json.dumps(dict(type="USER_INPUT", step_index=0, content="雪山版本 " + str(i),
                                             created_at=fixture.stamp(day))) + "\n")
        self.assertEqual([h["snippet"] for h in self.search()["hits"]], ["雪山版本 0"])
        self.assertEqual(self.search(since="2026-06-17")["hits"], [])

    def test_top_k_pruning_keeps_has_more_ties_and_validates_the_entire_file(self):
        self.enable()
        def file(name, day, order):
            path = self.seed(("user", "雪山" + name, day), name=name)
            os.utime(path, (order, order))
            return path
        file("first", "2026-06-16", 500)
        self.assertFalse(self.search(limit=1)["has_more"])
        file("older", "2026-06-01", 400)
        self.assertTrue(self.search(limit=1)["has_more"])
        file("loser", "2026-05-01", 300)
        file("tie", "2026-06-16", 200)
        with patch.object(formats, "_safe", wraps=formats._safe) as vet:
            self.assertEqual(self.search(limit=1)["hits"][0]["snippet"], "雪山first")
            self.assertEqual(vet.call_count, 3)
        late = file("latest", "2026-06-17", 100)
        self.assertEqual(self.search(limit=1)["hits"][0]["snippet"], "雪山latest")
        with late.open("a") as stream:
            stream.write(json.dumps({"type": "turn_context", "payload": {"cwd": self.other}}) + "\n")
        self.assertEqual(self.search(limit=1)["hits"][0]["snippet"], "雪山first")

    def test_negative_probe_does_not_vet_unrelated_turns_but_all_returned_turns_are_checked(self):
        self.enable()
        self.seed(*[("user" if i % 2 else "assistant", "无关对话" * 5) for i in range(50)],
                  ("user", "雪山 可以公开"), ("user", "尚待核实"), ("user", "password=hidden"))
        with patch.object(formats, "_safe", wraps=formats._safe) as vet:
            self.assertEqual(self.search("没有这条")["hits"], [])
            self.assertEqual(vet.call_count, 0)
            hit = self.search()["hits"][0]
            self.assertEqual(vet.call_count, 3)
            self.assertTrue(hit["later_user"])
        texts = [m["text"] for m in self.read(hit["ref"], before=0, after=0, follow_up=True)["messages"]]
        self.assertEqual(texts, ["雪山 可以公开", "尚待核实"])

    def test_mixed_workspaces_delegated_or_malformed_rows_are_skipped(self):
        self.enable()
        p = self.seed(("user", "雪山"))
        rows = [json.loads(x) for x in p.read_text().splitlines()]
        fixture.write(p, rows + [{"type": "turn_context", "payload": {"cwd": self.other}}])
        self.assertEqual(self.search()["hits"], [])
        rows[0]["payload"]["source"] = {"subagent": {}}
        fixture.write(p, rows)
        self.assertEqual(self.search()["hits"], [])
        p.write_text("{\n")
        self.assertTrue(self.search()["partial"])
        for option in ("MAX_LINE", "MAX_VISITS", "MAX_BYTES"):
            self.seed(("user", "雪山"))
            with patch.object(sources, option, 1):
                result = self.search()
                self.assertTrue(result["partial"])
                self.assertFalse(result["hits"])

    def test_symlink_and_hardlink_not_followed(self):
        self.enable()
        p = self.seed(("user", "雪山"))
        target = self.home / "other.jsonl"
        p.rename(target)
        p.symlink_to(target)
        self.assertFalse(self.search()["hits"])
        p.unlink()
        os.link(target, p)
        self.assertFalse(self.search()["hits"])
        p.unlink()
        target.rename(p)
        ancestor = p.parents[2]
        ancestor.rename(self.home / "moved")
        ancestor.symlink_to(self.home / "moved")
        self.assertFalse(self.search()["hits"])

    def test_ambiguous_unsupported_or_missing_workspace_is_rejected(self):
        self.enable("antigravity")
        file = self.seed(("user", "雪山"), source="antigravity", variant="antigravity-cli")
        self.assertEqual(self.search()["hits"][0]["variant"], "antigravity-cli")
        db = file.parents[4] / "conversations/sample.db"
        db.unlink()
        self.assertTrue(self.search()["partial"])
        for blob in (b"", b"\xff" * 10, fixture.workspace(self.project, self.other),
                     fixture.workspace(self.project) * 2, b"\x0a\xff", b"\x0a\x01\x00",
                     fixture.field(1, fixture.field(1, b"file://other/shared"))):
            with self.assertRaises(ValueError):
                formats.workspace_from_blob(blob)
        fixture.agy_db(db, fixture.workspace(self.project, self.other))
        self.assertFalse(self.search()["hits"])

    def test_concurrent_disable_is_checked_before_returning(self):
        self.enable()
        self.seed(("user", "雪山"))
        base = sources.Scan.messages
        def changed(scanner, item):
            messages = base(scanner, item)
            access.change(self.project, remove=True, home=self.home)
            return messages
        with patch.object(sources.Scan, "messages", changed), self.assertRaises(access.SessionError):
            self.search()

    def test_zstd_multiframe_untrusted_environment_and_truncation(self):
        node = shutil.which("node")
        if not node or subprocess.call([node, "-e", "process.exit(require('node:zlib').zstdCompressSync?0:1)"]):
            self.skipTest("A Node runtime with Zstd is optional")
        self.enable("deepseek")
        file = self.seed(("user", "雪山"), ("assistant", "检索结果"), source="deepseek")
        compressed = subprocess.check_output([node, "-e", """
        const z=require('node:zlib'),s=require('node:fs').readFileSync(0,'utf8');
        for(const line of s.trimEnd().split('\\n'))process.stdout.write(z.zstdCompressSync(line+'\\n'))
        """], input=file.read_bytes())
        file.unlink()
        dst = file.with_suffix(".jsonl.zstd")
        dst.write_bytes(compressed)
        with patch.dict(os.environ, {"UNIFIED_MEMORY_ZSTD_NODE": node, "NODE_OPTIONS": "--nonexistent-flag"}):
            self.assertEqual(self.read(self.ref())["messages"][-1]["text"], "检索结果")
            dst.write_bytes(compressed[:-4])
            self.assertTrue(self.search()["partial"])
            self.assertFalse(self.search()["hits"])


if __name__ == "__main__":
    unittest.main()
