"""Tests for local logs and optional AGY quota tracking (Codex, Antigravity, Claude Code)."""

from functools import partial
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import subprocess
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "manager"))

import agent_quota  # noqa: E402
import manager  # noqa: E402
from ui import assets  # noqa: E402
import unimem_engine as engine  # noqa: E402


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


class AgentQuotaLocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        self.today_utc = self.now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        self.yesterday_utc = (self.now - timedelta(days=1)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        self.future_reset = int((self.now + timedelta(days=5)).timestamp())
        self.past_reset = int((self.now - timedelta(hours=2)).timestamp())

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_all_three_logs(self):
        # 1. Codex rollout with duplicate token_count heartbeat + local rate_limits
        codex_log = self.home / ".codex" / "sessions" / "2026" / "12" / "15" / "rollout-demo.jsonl"
        _write_jsonl(codex_log, [
            {"timestamp": self.today_utc, "type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
            {
                "timestamp": self.today_utc,
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 10000,
                            "cached_input_tokens": 6000,
                            "output_tokens": 200,
                            "reasoning_output_tokens": 50,
                            "total_tokens": 10200,
                        },
                        "last_token_usage": {
                            "input_tokens": 10000,
                            "cached_input_tokens": 6000,
                            "output_tokens": 200,
                            "total_tokens": 10200,
                        },
                    },
                    "rate_limits": {
                        "limit_id": "codex",
                        "primary": {"used_percent": 11.0, "window_minutes": 10080, "resets_at": self.future_reset},
                        "secondary": None,
                        "plan_type": "prolite",
                    },
                },
            },
            # Exact duplicate heartbeat with unchanged total_token_usage must NOT double count!
            {
                "timestamp": self.today_utc,
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 10000,
                            "cached_input_tokens": 6000,
                            "output_tokens": 200,
                            "reasoning_output_tokens": 50,
                            "total_tokens": 10200,
                        },
                        "last_token_usage": {
                            "input_tokens": 10000,
                            "cached_input_tokens": 6000,
                            "output_tokens": 200,
                            "total_tokens": 10200,
                        },
                    },
                    "rate_limits": {
                        "limit_id": "codex",
                        "primary": {"used_percent": 82.0, "window_minutes": 10080, "resets_at": self.future_reset},
                        "secondary": None,
                        "plan_type": "prolite",
                    },
                },
            },
            # Second real turn
            {
                "timestamp": self.today_utc,
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 15000,
                            "cached_input_tokens": 10000,
                            "output_tokens": 500,
                            "reasoning_output_tokens": 80,
                            "total_tokens": 15500,
                        },
                    },
                    "rate_limits": {
                        "limit_id": "codex",
                        "primary": {"used_percent": 82.0, "window_minutes": 10080, "resets_at": self.future_reset},
                        "secondary": None,
                        "plan_type": "prolite",
                    },
                },
            },
        ])

        # 2. Antigravity brain transcript with duplicate step_index update
        agy_log = self.home / ".gemini" / "antigravity" / "brain" / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
        _write_jsonl(agy_log, [
            {
                "step_index": 2,
                "model": "gemini-4-neon-high",
                "created_at": self.today_utc,
                "input_tokens": 3000,
                "cache_read_tokens": 20000,
                "output_tokens": 400,
            },
            # Rewritten step_index=2 should overwrite, not double count
            {
                "step_index": 2,
                "model": "gemini-4-neon-high",
                "created_at": self.today_utc,
                "input_tokens": 3500,
                "cache_read_tokens": 21000,
                "output_tokens": 500,
            },
            {
                "step_index": 5,
                "model": "gemini-4-neon-high",
                "created_at": self.yesterday_utc,
                "input_tokens": 1000,
                "cache_read_tokens": 0,
                "output_tokens": 100,
            },
        ])

        # 2b. Antigravity CLI transcript (~/.gemini/antigravity-cli/brain/...)
        agy_cli_log = self.home / ".gemini" / "antigravity-cli" / "brain" / "cli-1" / ".system_generated" / "logs" / "transcript.jsonl"
        _write_jsonl(agy_cli_log, [
            {
                "step_index": 1,
                "model": None,
                "created_at": self.today_utc,
                "input_tokens": 1000,
                "cache_read_tokens": 500,
                "output_tokens": 200,
            },
        ])

        # 3. Claude Code project jsonl with 3 streaming/content blocks sharing one message.id
        claude_log = self.home / ".claude" / "projects" / "demo-proj" / "sess-1.jsonl"
        _write_jsonl(claude_log, [
            {
                "timestamp": self.today_utc,
                "message": {
                    "id": "msg-abc",
                    "model": "claude-sonnet-5",
                    "usage": {
                        "input_tokens": 500,
                        "cache_read_input_tokens": 4000,
                        "cache_creation_input_tokens": 1000,
                        "output_tokens": 120,
                    },
                },
            },
            {
                "timestamp": self.today_utc,
                "message": {
                    "id": "msg-abc",
                    "model": "claude-sonnet-5",
                    "usage": {
                        "input_tokens": 500,
                        "cache_read_input_tokens": 4000,
                        "cache_creation_input_tokens": 1000,
                        "output_tokens": 300,
                    },
                },
            },
            {
                "timestamp": self.today_utc,
                "message": {
                    "id": "msg-abc",
                    "model": "claude-sonnet-5",
                    "usage": {
                        "input_tokens": 500,
                        "cache_read_input_tokens": 4000,
                        "cache_creation_input_tokens": 1000,
                        "output_tokens": 300,
                    },
                },
            },
        ])
        # 4. DeepSeek Harness session_projcache JSON
        dsh_log = self.home / ".dsh" / "storages" / "session_projcache" / "sessions" / "session-dsh-1.json"
        dsh_log.parent.mkdir(parents=True, exist_ok=True)
        dsh_log.write_text(json.dumps({
            "version": 7,
            "record": {
                "identity": {"createdAt": int(self.now.timestamp() * 1000)},
                "rows": {
                    "modelSelection": {"val": {"lastUsed": {"model": "deepseek-flash"}}},
                    "sessionStats": {"val": {"turns": 1, "steps": 4}},
                    "timeContext": {"val": {"lastMessageTime": int(self.now.timestamp() * 1000)}},
                    "tokenUsage": {
                        "val": {
                            "totals": {
                                "uncachedInputTokens": 4000,
                                "cacheReadTokens": 9000,
                                "cacheWriteTokens": 0,
                                "outputTokens": 1000,
                            },
                        },
                    },
                },
            },
        }), encoding="utf-8")

        # Ensure file mtime is aligned with self.now so lookback filter includes them regardless of host clock.
        ts = self.now.timestamp()
        for p in (codex_log, agy_log, agy_cli_log, claude_log, dsh_log):
            os.utime(p, (ts, ts))
        return codex_log, agy_log, claude_log, dsh_log

    def test_opt_in_default_off_and_permissions(self):
        cfg = agent_quota.load_config(home=self.home)
        self.assertFalse(cfg["enabled"])
        self.assertFalse(agent_quota.quota_config_path(home=self.home).exists())
        agent_quota.update_config(enabled=True, home=self.home)
        cfg_path = agent_quota.quota_config_path(home=self.home)
        self.assertTrue(cfg_path.is_file())
        if os.name == "posix":
            self.assertEqual(cfg_path.stat().st_mode & 0o777, 0o600)

    def test_parsers_deduplicate_and_aggregate_all_three_agents(self):
        self._seed_all_three_logs()
        agent_quota.update_config(enabled=True, home=self.home)
        svc = agent_quota.QuotaService(home=self.home)

        first = svc.status_payload(now_dt=self.now, scan=True)
        self.assertEqual(first["mode"], "local_only")
        self.assertEqual(first["scan"]["parsed_files"], 5)
        self.assertEqual(first["scan"]["cached_files"], 0)

        by_id = {p["provider"]: p for p in first["providers"]}

        # Codex: 15000 input (10000 cached + 5000 uncached), 500 output, 2 turns, 82% used -> warn
        codex = by_id["codex"]
        self.assertEqual(codex["today"]["input_tokens"], 15000)
        self.assertEqual(codex["today"]["cached_input_tokens"], 10000)
        self.assertEqual(codex["today"]["uncached_input_tokens"], 5000)
        self.assertEqual(codex["today"]["output_tokens"], 500)
        self.assertEqual(codex["today"]["total_tokens"], 15500)
        self.assertEqual(codex["today"]["turns"], 2)
        self.assertEqual(codex["by_model"][0]["model"], "gpt-6.3-astra")
        self.assertEqual(codex["quota"]["plan"], "Pro Lite")
        win = codex["quota"]["groups"][0]["windows"][0]
        self.assertEqual(win["label"], "每周")
        self.assertEqual(win["remaining_percent"], 18.0)
        self.assertEqual(win["used_percent"], 82.0)
        self.assertEqual(win["severity"], "warn")
        self.assertFalse(win["passed_reset"])

        # Antigravity: desktop (3500+21000+500=25000 today + 1100 yesterday) + cli (1000+500+200=1700 today)
        agy = by_id["antigravity"]
        self.assertEqual(agy["today"]["input_tokens"], 26000)
        self.assertEqual(agy["today"]["cached_input_tokens"], 21500)
        self.assertEqual(agy["today"]["uncached_input_tokens"], 4500)
        self.assertEqual(agy["today"]["output_tokens"], 700)
        self.assertEqual(agy["today"]["total_tokens"], 26700)
        self.assertEqual(agy["period"]["total_tokens"], 27800)
        self.assertEqual(agy["sessions_today"], 2)
        self.assertIsNone(agy["quota"])

        # DeepSeek Harness: 4000 uncached + 9000 cached + 1000 output = 14000, model deepseek-flash
        dsh = by_id["deepseek"]
        self.assertEqual(dsh["today"]["input_tokens"], 13000)
        self.assertEqual(dsh["today"]["cached_input_tokens"], 9000)
        self.assertEqual(dsh["today"]["output_tokens"], 1000)
        self.assertEqual(dsh["today"]["total_tokens"], 14000)
        self.assertEqual(dsh["today"]["turns"], 4)
        self.assertEqual(dsh["by_model"][0]["model"], "deepseek-flash")

        # Claude: 3 lines with same message.id deduplicated to max output=300 (500 + 4000 + 1000 + 300 = 5800)
        claude = by_id["claude"]
        self.assertEqual(claude["today"]["turns"], 1)
        self.assertEqual(claude["today"]["input_tokens"], 5500)
        self.assertEqual(claude["today"]["cached_input_tokens"], 4000)
        self.assertEqual(claude["today"]["cache_write_tokens"], 1000)
        self.assertEqual(claude["today"]["output_tokens"], 300)
        self.assertEqual(claude["today"]["total_tokens"], 5800)

        # Second scan hits cache for all 5 unchanged files!
        second = svc.status_payload(now_dt=self.now, scan=True)
        self.assertEqual(second["scan"]["parsed_files"], 0)
        self.assertEqual(second["scan"]["cached_files"], 5)

        # Sidebar badge reflects Codex warn (>= 80%)
        # Keep the cached warning and sidebar on the same side of the fixture reset.
        with patch.object(agent_quota, "datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now
            badge = agent_quota.sidebar_alert_badge(home=self.home)
            self.assertEqual(svc.web_payload(scan=False)["alert_badge"], {"count": 1, "tone": "warn"})
        self.assertNotIn("alert_badge", second)
        self.assertEqual(badge, (1, "warn"))

        # Clear cache removes file_cache.json
        self.assertTrue(agent_quota.clear_cache(home=self.home))
        self.assertFalse(agent_quota.quota_cache_path(home=self.home).exists())

    def test_codex_passed_reset_clears_warning(self):
        codex_log = self.home / ".codex" / "sessions" / "2026" / "12" / "15" / "rollout-old.jsonl"
        _write_jsonl(codex_log, [{
            "timestamp": self.yesterday_utc,
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}},
                "rate_limits": {
                    "limit_id": "codex",
                    "primary": {"used_percent": 98.0, "window_minutes": 10080, "resets_at": self.past_reset},
                    "plan_type": "prolite",
                },
            },
        }])
        os.utime(codex_log, (self.now.timestamp(), self.now.timestamp()))
        agent_quota.update_config(enabled=True, home=self.home)
        data = agent_quota.QuotaService(home=self.home).status_payload(now_dt=self.now, scan=True)
        codex = next(p for p in data["providers"] if p["provider"] == "codex")
        win = codex["quota"]["groups"][0]["windows"][0]
        self.assertTrue(win["passed_reset"])
        self.assertEqual(win["severity"], "ok")
        self.assertIsNone(data["summary"]["tightest_quota"])

    def _save_snapshot(self, pid, raw, age=0):
        path = agent_quota.snapshot_path(pid, self.home)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(raw))
        stamp = self.now.timestamp() - age
        os.utime(path, (stamp, stamp))
        return path

    def test_file_only_snapshots_are_independent_of_session_cache(self):
        self._seed_all_three_logs()
        agent_quota.update_config(enabled=True, home=self.home)
        svc = agent_quota.QuotaService(home=self.home)
        start = svc.status_payload(now_dt=self.now)
        self._save_snapshot("antigravity", {
            "command": {"name": "usage", "data": {"groups": [
                {"name": "Gemini Models", "buckets": [
                    {"window": "weekly", "remaining_fraction": 0.55},
                    {"window": "5h", "remaining_fraction": 0.02, "reset_time": self.future_reset}]},
                {"name": "Claude and GPT models", "buckets": [
                    {"window": "weekly", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"},
                    {"window": "5h", "remaining_fraction": 0, "reset_time": self.past_reset}]}]}},
            "response": "private-response"})
        self._save_snapshot("claude", {"rate_limits": {
            "five_hour": {"used_percentage": 86, "resets_at": self.future_reset},
            "seven_day": {"used_percentage": 0}},
            "email": "private-email", "context_window": {"used_percentage": 99}})
        self._save_snapshot("deepseek", {"balance_infos": [{"currency": "CNY", "total_balance": "8.00"}]})
        data = svc.status_payload(now_dt=self.now, scan=False)
        self.assertEqual(start["summary"]["period_tokens"], data["summary"]["period_tokens"])
        self.assertNotIn("private-", json.dumps(data))
        self.assertNotIn("private-", agent_quota.quota_cache_path(self.home).read_text())
        by_id = {row["provider"]: row for row in data["providers"]}
        agy = by_id["antigravity"]["quota"]
        self.assertEqual(len(agy["groups"]), 2)
        self.assertEqual(agy["tightest"]["remaining_percent"], 2)
        self.assertIsNone(agy["groups"][1]["windows"][0]["reset_at"])
        self.assertTrue(agy["groups"][1]["windows"][1]["passed_reset"])
        self.assertEqual(data["summary"]["tightest_quota"]["group"], "Gemini Models")
        self.assertEqual(by_id["claude"]["quota"]["tightest"]["remaining_percent"], 14)
        self.assertEqual(by_id["deepseek"]["quota_status"], "API 余额 CNY 8.00")
        agent_quota.update_config(home=self.home, providers={"antigravity": False, "codex": False})
        self.assertEqual(svc.status_payload(now_dt=self.now)["summary"]["tightest_quota"]["provider"], "claude")

    def test_agy_status_only_reads_quota_buckets(self):
        agent_quota.update_config(enabled=True, home=self.home)
        self._save_snapshot("antigravity", {
            "quota": {"bucket-A": {"remaining_fraction": 0.21},
                      "bucket-B": {"remaining_fraction": 0, "disabled": True}},
            "email": "private-email", "context_window": {"used_percentage": 100}})
        data = agent_quota.QuotaService(home=self.home).status_payload(now_dt=self.now)
        self.assertEqual(data["summary"]["tightest_quota"]["window"], "bucket-A")
        self.assertEqual(data["summary"]["tightest_quota"]["remaining_percent"], 21)
        self.assertNotIn("private-email", json.dumps(data))

    def test_invalid_or_stale_file_is_not_a_quota(self):
        agent_quota.update_config(enabled=True, home=self.home)
        (self.home / ".claude").mkdir()
        svc = agent_quota.QuotaService(home=self.home)
        def read():
            data = svc.status_payload(now_dt=self.now)
            return next(x for x in data["providers"] if x["provider"] == "claude")
        for bad in (None, True, 101, -2, "90", float("nan")):
            self._save_snapshot("claude", {"rate_limits": {"five_hour": {"used_percentage": bad}}})
            self.assertIsNone(read()["quota"])
        raw = {"rate_limits": {"five_hour": {"used_percentage": 97}}}
        path = self._save_snapshot("claude", raw, 86401)
        self.assertEqual(read()["quota_status"], "快照已过期")
        path.write_text("{")
        self.assertIsNone(read()["quota"])
        self._save_snapshot("claude", raw)
        self.assertEqual(read()["severity"], "critical")
        other = path.rename(path.with_suffix(".old"))
        path.symlink_to(other)
        self.assertIsNone(read()["quota"])

    @staticmethod
    def _agy_reply():
        return json.dumps({"status": "SUCCESS", "num_turns": 0, "response": "secret-raw",
                           "command": {"name": "usage", "data": {"email": "secret-account", "groups": [
                               {"name": "Gemini", "description": "secret-details", "buckets": [
                                   {"window": "5h", "remaining_fraction": .41},
                                   {"window": "weekly", "remaining_fraction": .76}]}]}}}).encode()

    def test_agy_only_explicit_foreground_query_can_launch_cli(self):
        agent_quota.update_config(enabled=True, home=self.home)
        service = agent_quota.QuotaService(home=self.home)
        with patch("agent_quota._query_agy") as query:
            self.assertEqual(agent_quota.refresh_agy(home=self.home)["status"], "disabled")
            agent_quota.update_config(agy_usage_enabled=True, home=self.home)
            service.status_payload()
            service.trigger_refresh(manual=True)
            agent_quota.sidebar_alert_badge(home=self.home)
            agent_quota.update_config(providers={"antigravity": False}, home=self.home)
            self.assertEqual(agent_quota.refresh_agy(manual=True, home=self.home)["status"], "disabled")
            agent_quota.update_config(providers={"antigravity": True}, enabled=False, home=self.home)
            self.assertEqual(agent_quota.refresh_agy(home=self.home)["status"], "disabled")
            query.assert_not_called()

    def test_agy_cooldowns_and_pruned_cache(self):
        agent_quota.update_config(enabled=True, agy_usage_enabled=True, home=self.home)
        with patch("agent_quota.shutil.which", return_value="/path/agy"), patch("agent_quota.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, self._agy_reply())
            def check(manual=False):
                return agent_quota.refresh_agy(home=self.home, manual=manual)["status"]
            self.assertEqual(check(), "ok")
            self.assertEqual(run.call_args.args[0], ["/path/agy", "usage", "--json"])
            self.assertEqual(run.call_args.kwargs["timeout"], 25)
            self.assertEqual(check(), "cached")
            self.assertEqual(check(True), "cached")
            cache = agent_quota._agy_cache_path(self.home)
            self.assertNotIn("secret-", cache.read_text())
            if os.name == "posix":
                self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
            def age(seconds):
                d = json.loads(cache.read_text())
                d["attempted_at"] = (datetime.now().astimezone() - timedelta(seconds=seconds)).isoformat()
                cache.write_text(json.dumps(d))
            age(31)
            self.assertEqual(check(), "cached")
            self.assertEqual(check(True), "ok")
            age(899)
            self.assertEqual(check(), "cached")
            age(901)
            self.assertEqual(check(), "ok")
            self.assertEqual(run.call_count, 3)
            state = agent_quota.QuotaService(home=self.home).status_payload()
            self.assertEqual(state["summary"]["tightest_quota"]["remaining_percent"], 41)
            self.assertNotIn("secret-", json.dumps(state))
            self.assertTrue(agent_quota.clear_cache(home=self.home))
            self.assertFalse(cache.exists())

    def test_agy_timeout_keeps_previous_reading_and_backoff(self):
        agent_quota.update_config(enabled=True, agy_usage_enabled=True, home=self.home)
        svc = agent_quota.QuotaService(home=self.home)
        path = agent_quota._agy_cache_path(self.home)
        with patch("agent_quota.shutil.which", return_value="/path/agy"), patch("agent_quota.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, self._agy_reply())
            agent_quota.refresh_agy(home=self.home)
            saved = json.loads(path.read_text())
            saved.pop("attempted_at")
            path.write_text(json.dumps(saved))
            run.side_effect = subprocess.TimeoutExpired(["agy"], 25)
            self.assertEqual(agent_quota.refresh_agy(home=self.home)["status"], "failed")
            self.assertEqual(agent_quota.refresh_agy(home=self.home)["status"], "cached")
            row = next(x for x in svc.status_payload()["providers"] if x["provider"] == "antigravity")
            self.assertIn("超时", row["quota_hint"])
            self.assertEqual(row["quota"]["observed_at"], saved["observed_at"])
            self.assertEqual(row["quota"]["tightest"]["remaining_percent"], 41)
            self.assertEqual(run.call_count, 2)
            run.side_effect = None
            for bad in [b"not-json", b"{}", b'{"status":"ERROR","command":{"name":"usage"}}']:
                run.return_value = subprocess.CompletedProcess([], 0, bad)
                self.assertEqual(agent_quota._query_agy(self.home), (None, "invalid"))

    def test_clear_during_agy_lookup_discards_the_inflight_result(self):
        agent_quota.update_config(enabled=True, agy_usage_enabled=True, home=self.home)
        path = agent_quota._agy_cache_path(self.home)

        def clear_while_checking(home):
            agent_quota.clear_cache(home=home)
            return [{"name": "Pro", "windows": [{"id": "weekly", "used_percent": 33}]}], None

        with patch("agent_quota._query_agy", side_effect=clear_while_checking):
            response = agent_quota.refresh_agy(home=self.home)
        self.assertFalse(path.exists())
        self.assertEqual(response["status"], "cleared")
        self.assertFalse(path.with_suffix(".pending").exists())
        with patch("agent_quota._query_agy", return_value=(None, "timeout")):
            self.assertEqual(agent_quota.refresh_agy(home=self.home, manual=True)["status"], "failed")
        self.assertTrue(path.exists())
        self.assertFalse(path.with_suffix(".pending").exists())

    def test_agy_inflight_does_not_block_local_scan_or_allow_duplicate(self):
        agent_quota.update_config(enabled=True, agy_usage_enabled=True, home=self.home)
        entered, release = threading.Event(), threading.Event()
        def pending(home):
            entered.set()
            release.wait(5)
            return None, "timeout"
        with patch("agent_quota._query_agy", side_effect=pending) as query:
            thread = threading.Thread(target=agent_quota.refresh_agy, kwargs={"home": self.home})
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(agent_quota.refresh_agy(home=self.home, manual=True)["status"], "busy")
                self.assertEqual(agent_quota.QuotaService(home=self.home).status_payload()["mode"], "local_with_agy")
                agent_quota.update_config(agy_usage_enabled=False, home=self.home)
            finally:
                release.set()
                thread.join(3)
            query.assert_called_once()
            self.assertFalse(agent_quota._agy_cache_path(self.home).exists())

    def test_mcp_server_has_zero_quota_dependency(self):
        mcp_src = (ROOT / "mcp" / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("agent_quota", mcp_src)
        self.assertNotIn("codex app-server", mcp_src)
        self.assertNotIn("agy usage", mcp_src)

    def test_manager_http_routes_and_csrf(self):
        self._seed_all_three_logs()
        mem_root = Path(self.tmp.name) / "mem"
        mem_root.mkdir()
        (mem_root / "MEMORY.md").write_text("# 记忆索引\n", encoding="utf-8")
        (mem_root / "user-managed").mkdir()
        lib = manager.Library(mem_root, "测试库", role="personal")
        server = manager.ManagerServer(("127.0.0.1", 0), manager.Handler)
        server.libraries = {"primary": lib}
        server.token = "test-csrf-token"
        server.agent_home = self.home
        # Keep the fixture inside its seven-day window regardless of the run date.
        server.quota_service = agent_quota.QuotaService(home=self.home)
        service = server.quota_service
        service.status_payload = partial(service.status_payload, now_dt=self.now)
        server.environment_id = None
        server.sync_jobs = {}
        server.sync_jobs_lock = threading.RLock()
        server.cli_update_lock = threading.Lock()
        server.cli_installing = False
        server.running_version = "0.1.42"
        server.restart_requested = False
        server.mount_issues = []

        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            port = server.server_port
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            # 1. Only a public module mount, independent of opt-in or usage data.
            conn.request("GET", "/?library=primary&view=quotas")
            res = conn.getresponse()
            html = res.read().decode("utf-8")
            self.assertEqual(res.status, 200)
            self.assertEqual(res.getheader("Cache-Control"), "no-store")
            prefix = assets.asset_prefix()
            self.assertIn(f'src="{prefix}/js/quotas/main.js"', html)
            for suffix in ("/js/quotas/main.js", "/js/shared/dom.js", "/style.css", "/appearance.js"):
                conn.request("GET", prefix + suffix)
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                self.assertEqual(res.getheader("Cache-Control"), "private, max-age=86400, immutable")
                self.assertEqual(res.read(), assets.static_asset(prefix + suffix)[0])
            for path, status in (("/static/older/js/quotas/main.js", 404), (prefix + "/api/page", 404),
                                 (prefix + "/appearance.js?q=query", 200)):
                conn.request("GET", path)
                res = conn.getresponse()
                self.assertEqual(res.status, status)
                self.assertEqual(res.getheader("Cache-Control"), "no-store")
                res.read()
            self.assertIn('data-csrf="test-csrf-token"', html)
            self.assertNotIn('data-chart=', html)
            for relative in ("/js/quotas/main.js", "/js/quotas/view.js"):
                conn.request("GET", relative)
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                self.assertEqual(res.getheader("Cache-Control"), "no-store")
                self.assertEqual(res.getheader("Content-Type").split(";")[0], "application/javascript")
                self.assertIn("script-src 'self'", res.getheader("Content-Security-Policy"))
                self.assertEqual(res.read(), (ROOT / "manager" / relative[1:]).read_bytes())
            for relative in ("/js/quotas/../platform.js", "/js/quotas/foo.js", "/js/quotas/%2e%2e%2fplatform.js"):
                conn.request("GET", relative)
                res = conn.getresponse()
                res.read()
                self.assertEqual(res.status, 404)
            conn.request("GET", "/api/quotas")
            initial = json.loads(conn.getresponse().read())
            self.assertFalse(initial["config"]["enabled"])
            self.assertFalse(initial["config"]["agy_usage_enabled"])

            # 2. POST without valid CSRF is rejected
            body = urlencode({"csrf": "wrong", "enabled": "1"})
            conn.request("POST", "/api/quotas/config", body=body, headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            })
            res = conn.getresponse()
            res.read()
            self.assertEqual(res.status, 403)

            # 3. Enable via POST JSON API
            body = urlencode({
                "csrf": "test-csrf-token",
                "library": "primary",
                "enabled": "1",
                "providers_present": "1",
                "provider_codex": "1",
                "provider_antigravity": "1",
                "provider_claude": "1",
                "provider_deepseek": "1",
            })
            conn.request("POST", "/api/quotas/config", body=body, headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            })
            res = conn.getresponse()
            payload = json.loads(res.read().decode("utf-8"))
            self.assertEqual(res.status, 200)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["config"]["enabled"])

            # 4. GET /api/quotas returns JSON state
            conn.request("GET", "/api/quotas", headers={"Accept": "application/json"})
            res = conn.getresponse()
            state = json.loads(res.read().decode("utf-8"))
            self.assertEqual(res.status, 200)
            self.assertEqual(state["mode"], "local_only")
            self.assertEqual(len(state["providers"]), 4)

            # 5. Usage data is read via JSON, once. All update paths use the same window.
            self.assertNotIn("period_trend", state)
            items = {p["provider"]: p for p in state["providers"]}
            self.assertEqual(items["deepseek"]["display_name"], "DeepSeek Harness")
            self.assertEqual(items["codex"]["quota"]["plan"], "Pro Lite")
            for pid, code in (("antigravity", "missing_quota"), ("claude", "missing_status"),
                              ("deepseek", "missing_balance")):
                self.assertEqual(items[pid]["notice"]["status"], code)
            with patch.object(service, "_scan_incremental", wraps=service._scan_incremental) as scan:
                conn.request("GET", "/?library=primary&view=quotas")
                res = conn.getresponse()
                html = res.read().decode("utf-8")
                self.assertEqual(res.status, 200)
                self.assertNotIn("Pro Lite", html)
                from tests.native_page import framed, shell_state
                self.assertIsNone(shell_state(html)["quota"])
                with self.subTest(native="usage navigation"):
                    self.assertIn("data-quota-nav", framed(html))
                self.assertNotIn("quota-inline-bar", html)
                scan.assert_not_called()
                headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
                def post(action, **fields):
                    body = urlencode({"csrf": server.token, "library": "primary", **fields})
                    conn.request("POST", "/api/quotas/" + action, body=body, headers=headers)
                    res = conn.getresponse()
                    self.assertEqual(res.status, 200)
                    return json.loads(res.read())["state"]

                for days in (30, 0, 7):
                    configured = post("config", lookback_days=days)
                    scan.reset_mock()
                    conn.request("GET", "/api/quotas")
                    current = json.loads(conn.getresponse().read())
                    scan.assert_called_once()
                    scan.reset_mock()
                    refreshed = post("refresh")
                    scan.assert_called_once()
                    scan.reset_mock()
                    conn.request("GET", "/api/quotas?scan=0")
                    cached = json.loads(conn.getresponse().read())
                    scan.assert_not_called()
                    self.assertEqual(len(current["daily_trend"]), 7)
                    if days == 30:
                        self.assertEqual(len(current["period_trend"]), 30)
                    elif not days:
                        self.assertTrue(current["period_trend"])
                        self.assertTrue(all(len(r["date"]) == 7 for r in current["period_trend"]))
                    else:
                        self.assertNotIn("period_trend", current)
                    for sample in (configured, refreshed, cached):
                        for key in ("config", "options", "summary", "providers", "daily_trend", "period_trend"):
                            self.assertEqual(current.get(key), sample.get(key))
                post("config", lookback_days=30)
            agent_quota.update_config(home=self.home, agy_usage_enabled=True)
            with patch("agent_quota._query_agy", return_value=(None, "missing")) as query:
                headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
                conn.request("POST", "/api/quotas/agy", body="csrf=wrong", headers=headers)
                res = conn.getresponse()
                res.read()
                self.assertEqual(res.status, 403)
                conn.request("GET", "/api/quotas")
                conn.getresponse().read()
                query.assert_not_called()
                conn.request("POST", "/api/quotas/agy", body="csrf=test-csrf-token", headers=headers)
                data = json.loads(conn.getresponse().read())
                self.assertEqual(data["refresh"]["status"], "failed")
                self.assertEqual(data["state"]["mode"], "local_with_agy")
                self.assertEqual(len(data["state"]["period_trend"]), 30)
                agy = next(p for p in data["state"]["providers"] if p["provider"] == "antigravity")
                self.assertEqual(agy["notice"]["hint"], "agy_missing")
                self.assertEqual(agy["notice"]["status"], "query_failed")
                cleared = post("clear")
                self.assertEqual(cleared["summary"]["today_tokens"], 0)
                self.assertEqual(len(cleared["period_trend"]), 30)
                query.assert_called_once()
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
