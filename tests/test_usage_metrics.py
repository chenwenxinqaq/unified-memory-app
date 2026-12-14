"""Context-cost metrics: tool results record their size, and usage_stats measures read-through."""

from pathlib import Path
import json
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE / "scripts"))
sys.path.insert(0, str(CODE / "mcp"))

import audit_log  # noqa: E402
import server as mcp_server  # noqa: E402


class HookUsageTests(unittest.TestCase):
    def test_history_query_keeps_topic(self):
        import antigravity_hook
        prompt = "根据最新的对话，看看当前我们这个Aurora 最近的迭代怎么样"
        self.assertTrue(antigravity_hook.HISTORY_CUE.search(prompt))
        self.assertEqual(antigravity_hook.recall_query(prompt), "Aurora")

    def test_count_injection_only_if_context_returned(self):
        event = dict(source="hook", client="Antigravity", event="PreInvocation")
        usage = audit_log.usage_stats([dict(event, outcome="no_match"),
                                       dict(event, outcome="injected", tokens=45)])
        self.assertEqual(usage["session_injections"], 1)
        self.assertEqual(usage["session_injection_tokens"], 45)
        self.assertEqual(usage["pre_invocation_outcomes"], {"no_match": 1, "injected": 1})

    def test_busy_audit_log_drops_only_the_event(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.object(audit_log, "_try_lock", return_value=False):
            self.assertFalse(audit_log.record({"source": "transport"}, home=home))


class EstimateTokensTests(unittest.TestCase):
    def test_cjk_counts_per_character_and_ascii_per_four_chars(self):
        self.assertEqual(audit_log.estimate_tokens(""), 0)
        self.assertEqual(audit_log.estimate_tokens("中文记忆"), 4)
        self.assertEqual(audit_log.estimate_tokens("abcdefgh"), 2)
        self.assertEqual(audit_log.estimate_tokens("记忆 abcd"), 2 + 2)


class UsageStatsTests(unittest.TestCase):
    def ev(self, t, tool, client="Codex", **extra):
        return {"t": t, "source": "mcp", "ok": True, "client": client, "tool": tool, **extra}

    def test_read_rate_ranks_and_unused_searches(self):
        events = [
            self.ev(0, "memory_search", hits=3, refs=["a.md", "b.md", "c.md"], tokens=300, bytes=900),
            self.ev(1, "memory_read", ref="b.md", tokens=500, bytes=1500),
            self.ev(2, "memory_read", ref="b.md", tokens=500, bytes=1500),  # same ref twice counts once
            self.ev(3, "memory_read", ref="other.md", tokens=100, bytes=300),  # not from the search
            self.ev(4, "memory_search", hits=2, refs=["d.md", "e.md"], tokens=200, bytes=600),
            self.ev(5, "memory_read", ref="d.md", client="Cursor"),  # other client does not count
            self.ev(6, "memory_search", hits=1, refs=["f.md"], tokens=100, bytes=300),
            self.ev(6 + audit_log.FOLLOW_WINDOW_SECONDS + 1, "memory_read", ref="f.md"),  # too late
            {"t": 7, "source": "hook", "event": "sessionStart", "tokens": 400},
            self.ev(8, "memory_search", hits=0, refs=[]),  # old line without tokens
        ]
        stats = audit_log.usage_stats(events)
        self.assertEqual(stats["searches"], 4)
        self.assertEqual(stats["results_returned"], 6)
        self.assertEqual(stats["results_read"], 1)
        self.assertEqual(stats["read_rate"], round(1 / 6, 3))
        self.assertEqual(stats["searches_without_read"], 3)
        self.assertEqual(stats["read_ranks"], {"2": 1})
        self.assertEqual(stats["by_tool"]["memory_search"], {"calls": 3, "tokens": 600, "bytes": 1800, "avg_tokens": 200})
        self.assertEqual(stats["by_tool"]["memory_read"]["calls"], 3)
        self.assertEqual(stats["tokens_total"], 600 + 1100)
        self.assertEqual((stats["session_injections"], stats["session_injection_tokens"]), (1, 400))

    def test_empty_log(self):
        stats = audit_log.usage_stats([])
        self.assertEqual(stats["tokens_total"], 0)
        self.assertIsNone(stats["read_rate"])
        self.assertEqual(set(stats["by_layer"]), {"L0", "L1", "L2", "L3", "L4"})
        for counts in stats["by_layer"].values():
            self.assertEqual(counts, {"returned": 0, "tracked": 0, "promoted": 0, "opened": 0, "upserts": 0})

    def test_layer_metrics_match_for_cli_and_compact_mcp_without_text(self):
        import memoryctl

        hits = [
            {"ref": "projects/x.md", "layer": "L3"},
            {"ref": "team:methods/y.md", "layer": "L1", "promoted": True, "snippet": "机密摘要"},
        ]
        mcp = mcp_server._audit_event(
            "memory_search", {"query": "x"}, [mcp_server.compact_search_hit(h) for h in hits], True, 7,
        )
        with mock.patch.object(audit_log, "record") as record:
            memoryctl._record_cli_audit("search", SimpleNamespace(query="x", library="*"), hits, True, 7)
        cli = record.call_args.args[0]
        for event in (mcp, cli):
            self.assertEqual(event["layer_counts"], {"L3": 1, "L1": 1})
            self.assertEqual(event["promoted_counts"], {"L1": 1})
            self.assertEqual(event["promoted_indexes"], [1])
            self.assertNotIn("机密摘要", json.dumps(event, ensure_ascii=False))
        layers = audit_log.usage_stats([cli, mcp])["by_layer"]
        self.assertEqual(layers["L1"], {"returned": 2, "tracked": 2, "promoted": 2, "opened": 0, "upserts": 0})
        self.assertEqual(layers["L3"]["tracked"], 2)
        self.assertEqual(layers["L3"]["promoted"], 0)

    def test_layer_metrics_scope_uses_only_capped_joinable_refs(self):
        cap = audit_log.MAX_AUDIT_REFS
        hits = [{"ref": f"projects/{i}.md", "layer": "L3"} for i in range(cap)]
        hits.extend({"ref": f"methods/extra-{i}.md", "layer": "L1", "promoted": True} for i in range(2))
        event = mcp_server._audit_event("memory_search", {}, hits, True, 7)
        self.assertEqual(len(event["refs"]), cap)
        self.assertEqual(len(event["ref_layers"]), cap)
        self.assertNotIn("extra-", json.dumps(event))
        self.assertEqual(audit_log.usage_stats([event])["by_layer"]["L1"]["promoted"], 2)
        visible = {("personal", row["ref"]): row["layer"] for row in hits}
        layers = audit_log.usage_stats([event], visible_layers=visible)["by_layer"]
        self.assertEqual(layers["L1"]["returned"], 0)
        self.assertEqual(layers["L3"]["returned"], cap)

    def test_optional_layer_metrics_tolerate_missing_fields_without_misaligning_refs(self):
        event = mcp_server._audit_event("memory_search", {}, [
            {"layer": "L3"}, {"ref": "methods/a.md", "layer": "L1", "promoted": True},
        ], True, 7)
        self.assertEqual(event["refs"], ["methods/a.md"])
        self.assertEqual(event["ref_layers"], ["L1"])
        self.assertEqual(event["promoted_indexes"], [0])
        bad_event = self.ev(1, "memory_read", ref="MEMORY.md")
        audit_log.add_layer_metrics(bad_event, {"entries": None})
        self.assertNotIn("layer_counts", bad_event)

    def test_old_qualified_refs_without_promotion_info_and_unconfirmed_writes(self):
        events = [
            self.ev(1, "memory_search", library="*", refs=["methods/a.md", "team:methods/a.md"]),
            self.ev(2, "memory_read", library="team", ref="methods/a.md"),
            self.ev(3, "memory_read", library="team", ref="other:methods/a.md"),
            self.ev(4, "memory_upsert", library="team", ref="methods/a.md", mode="append"),
            self.ev(5, "memory_upsert", library="team", ref="methods/a.md", ok=False),
            self.ev(6, "memory_upsert", ref="constraints/rule.md", mode="replace", action="pending_approval"),
            self.ev(7, "memory_read", refs=["MEMORY.md", "methods/README.md", "methods/subfolder/info.md"]),
            mcp_server._audit_event("memory_search", {"library": "team"}, [
                {"ref": "methods/a.md", "layer": "L1", "promoted": True},
            ], True, 7),
            mcp_server._audit_event("memory_upsert", {"layer": "L0"}, {
                "status": "pending_approval", "ref": "constraints/rule.md", "mode": "replace", "updated_at": "now",
            }, True, 7),
            mcp_server._audit_event("memory_read", {}, {"ref": "MEMORY.md"}, True, 7),
        ]
        layers = audit_log.usage_stats(events, visible_layers={("team", "methods/a.md"): "L1"})["by_layer"]
        self.assertEqual(layers["L1"], {"returned": 2, "tracked": 1, "promoted": 1, "opened": 1, "upserts": 1})
        all_layers = audit_log.usage_stats(events)["by_layer"]
        self.assertEqual(all_layers["L0"]["upserts"], 0)
        self.assertEqual(sum(layer["opened"] for layer in all_layers.values()), 2)

    def test_batch_memory_read_counts_all_read_refs(self):
        events = [
            self.ev(0, "memory_search", hits=3, refs=["a.md", "b.md", "c.md"], tokens=300, bytes=900),
            self.ev(1, "memory_read", refs=["a.md", "c.md"], hits=2, tokens=400, bytes=1200),
        ]
        stats = audit_log.usage_stats(events)
        self.assertEqual(stats["results_read"], 2)
        self.assertEqual(stats["read_rate"], round(2 / 3, 3))
        self.assertEqual(stats["read_ranks"], {"1": 1, "3": 1})
        self.assertEqual(stats["searches_without_read"], 0)

    def test_batch_memory_read_audit_event_records_refs_without_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            root.mkdir()
            (root / "MEMORY.md").write_text("# Unified Memory\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n", encoding="utf-8")
            for folder in ("constraints", "methods", "preferences", "projects", "archive", "user-managed"):
                (root / folder).mkdir()
            events = []
            with mock.patch.dict(os.environ, {"UNIFIED_MEMORY_STATE_DIR": str(Path(tmp) / "state")}), mock.patch.object(
                mcp_server.audit_log, "record", side_effect=lambda event, **_: events.append(event) or True
            ):
                store = mcp_server.MemoryStore(root)
                store.upsert_entry("L1", "one", "条目一", "摘要一", "机密正文一")
                store.upsert_entry("L1", "two", "条目二", "摘要二", "机密正文二")
                mcp_server.handle_tool_call(store, "memory_read", {"paths": ["methods/one.md", "methods/two.md"]})
            read_ev = events[-1]
            self.assertEqual(read_ev["tool"], "memory_read")
            self.assertEqual(read_ev["refs"], ["methods/one.md", "methods/two.md"])
            self.assertEqual(read_ev["hits"], 2)
            self.assertEqual(read_ev["layer_counts"], {"L1": 2})
            self.assertEqual(read_ev["ref_layers"], ["L1", "L1"])
            self.assertNotIn("机密正文", json.dumps(events, ensure_ascii=False))


class ToolCallAuditSizeTests(unittest.TestCase):
    def test_tool_call_records_size_of_returned_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            root.mkdir()
            (root / "MEMORY.md").write_text("# Unified Memory\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n", encoding="utf-8")
            for folder in ("constraints", "methods", "preferences", "projects", "archive", "user-managed"):
                (root / folder).mkdir()
            events = []
            with mock.patch.dict(os.environ, {"UNIFIED_MEMORY_STATE_DIR": str(Path(tmp) / "state")}), mock.patch.object(
                mcp_server.audit_log, "record", side_effect=lambda event, **_: events.append(event) or True
            ):
                store = mcp_server.MemoryStore(root)
                store.upsert_entry("L1", "csv-report", "周报用 CSV", "周报一律用 CSV", "正文内容")
                result = mcp_server.handle_tool_call(store, "memory_search", {"query": "CSV"})
            text = result["content"][0]["text"]
            search = events[-1]
            self.assertEqual(search["tool"], "memory_search")
            self.assertEqual(search["bytes"], len(text.encode("utf-8")))
            self.assertEqual(search["tokens"], audit_log.estimate_tokens(text))
            self.assertEqual(search["refs"], [h["ref"] for h in json.loads(text)])
            self.assertNotIn("正文内容", json.dumps(events, ensure_ascii=False))

    def test_summarize_includes_seven_day_daily_read_write_buckets(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = 1_764_100_000.0
            events = [
                {"t": now - 60, "source": "mcp", "client": "Codex", "tool": "memory_upsert", "ok": True, "ref": "projects/a.md"},
                {"t": now - 30, "source": "mcp", "client": "Codex", "tool": "memory_search", "ok": True, "hits": 2},
                {"t": now - 86400 - 30, "source": "mcp", "client": "Claude Code", "tool": "memory_upsert", "ok": True, "ref": "methods/b.md"},
                {"t": now - 86400 - 20, "source": "hook", "client": "Claude Code", "event": "nudge", "ok": True},
            ]
            with mock.patch.object(audit_log, "read_events", return_value=events):
                summary = audit_log.summarize(now=now, home=tmp, days=7)
            daily = summary["daily"]
            self.assertEqual(len(daily), 7)
            self.assertEqual(daily[-1]["writes"], 1)
            self.assertEqual(daily[-1]["reads"], 1)
            self.assertEqual(daily[-2]["writes"], 1)
            self.assertEqual(daily[-2]["nudges"], 1)

    def test_write_pipeline_telemetry_tracks_append_mode_conversions_and_latency(self):
        events = [
            {"t": 100.0, "source": "hook", "client": "Codex", "event": "checkpoint", "tool_calls": 12},
            {"t": 200.0, "source": "hook", "client": "Codex", "event": "nudge", "turn_seconds": 120},
            {"t": 260.0, "source": "mcp", "client": "Codex", "tool": "memory_upsert", "mode": "append", "ok": True, "ms": 42},
            {"t": 500.0, "source": "hook", "client": "Codex", "event": "nudge", "turn_seconds": 150},
            {"t": 900.0, "source": "mcp", "client": "Claude Code", "tool": "memory_upsert", "mode": "replace", "ok": True, "ms": 2500},
        ]
        stats = audit_log.usage_stats(events)
        pipeline = stats["write_pipeline"]
        self.assertEqual(pipeline["writes"], 2)
        self.assertEqual(pipeline["append_writes"], 1)
        self.assertEqual(pipeline["checkpoints"], 1)
        self.assertEqual(pipeline["nudges"], 2)
        self.assertEqual(pipeline["nudge_conversions"], 1)
        self.assertEqual(pipeline["nudge_conversion_rate"], 0.5)
        self.assertEqual(pipeline["write_p95_ms"], 2500)
        self.assertEqual(pipeline["slow_writes"], 1)

    def test_memory_upsert_audit_event_records_append_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            root.mkdir()
            (root / "MEMORY.md").write_text("# Unified Memory\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n", encoding="utf-8")
            for folder in ("constraints", "methods", "preferences", "projects", "archive", "user-managed"):
                (root / folder).mkdir()
            events = []
            with mock.patch.dict(os.environ, {"UNIFIED_MEMORY_STATE_DIR": str(Path(tmp) / "state")}), mock.patch.object(
                mcp_server.audit_log, "record", side_effect=lambda event, **_: events.append(event) or True
            ):
                store = mcp_server.MemoryStore(root)
                mcp_server.handle_tool_call(
                    store,
                    "memory_upsert",
                    {"layer": "L3", "name": "proj", "title": "项目进展", "description": "摘要", "body": "初始正文"},
                )
                mcp_server.handle_tool_call(
                    store,
                    "memory_upsert",
                    {"layer": "L3", "name": "proj", "body": "- 2026-11-26：追加记录", "mode": "append"},
                )
            self.assertEqual(events[-2]["mode"], "replace")
            self.assertEqual(events[-1]["mode"], "append")
            self.assertEqual(events[-1]["layer_counts"], {"L3": 1})

    def test_cli_source_events_count_in_usage_stats_and_summarize(self):
        now = 1_800_000_000.0
        events = [
            {"t": now - 60, "source": "cli", "client": "Codex", "tool": "memory_search", "ok": True,
             "query": "发版", "hits": 1, "refs": ["projects/release.md"], "tokens": 60, "bytes": 180},
            {"t": now - 50, "source": "cli", "client": "Codex", "tool": "memory_read", "ok": True,
             "ref": "projects/release.md", "tokens": 120, "bytes": 360},
            {"t": now - 40, "source": "cli", "client": "Codex", "tool": "memory_upsert", "ok": True,
             "ref": "projects/release.md", "mode": "append", "ms": 38, "tokens": 45, "bytes": 135},
        ]
        stats = audit_log.usage_stats(events)
        self.assertEqual(stats["searches"], 1)
        self.assertEqual(stats["read_rate"], 1.0)
        self.assertEqual(stats["write_pipeline"]["writes"], 1)
        self.assertEqual(stats["write_pipeline"]["append_writes"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(audit_log, "read_events", return_value=events):
                summary = audit_log.summarize(now=now, home=tmp, days=7)
        self.assertEqual(summary["writes_today"], 1)
        self.assertEqual(summary["reads_today"], 2)
        self.assertEqual(summary["daily"][-1]["writes"], 1)
        self.assertEqual(summary["daily"][-1]["reads"], 2)

    def test_failed_attempts_count_as_errors_only_in_today_and_trend(self):
        now = 1_800_000_000.0
        events = [
            dict(t=now, source="mcp", client="Codex", environment_id="A", tool=tool, ok=False)
            for tool in ("memory_search", "memory_upsert")
        ]
        with mock.patch.object(audit_log, "read_events", return_value=events):
            summary = audit_log.summarize(now=now, environment_id="A", include_legacy=True)
        client, day = summary["clients"][0], summary["daily"][-1]
        self.assertEqual(client["calls_7d"], 2)
        self.assertEqual(client["errors_today"], 2)
        self.assertEqual(day["errors"], 2)
        for metric in ("reads", "writes"):
            self.assertEqual(summary[metric + "_today"], 0)
            self.assertEqual(client[metric + "_today"], day[metric])
            self.assertEqual(day[metric], 0)


if __name__ == "__main__":
    unittest.main()
