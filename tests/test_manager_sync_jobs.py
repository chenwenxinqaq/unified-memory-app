"""Concurrency and lifecycle checks for the manager's browser sync jobs."""

from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import sys
import threading
import time
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "scripts"))

from manager import Handler, SyncJob  # noqa: E402


class ManagerSyncJobsTests(unittest.TestCase):
    def make_handler(self):
        handler = object.__new__(Handler)
        handler.server = SimpleNamespace(
            sync_jobs={},
            sync_jobs_lock=threading.RLock(),
            libraries={},
        )
        handler.path = "/sync"
        handler.headers = {"Accept": "application/json"}
        handler.responses = []
        handler.respond_json = lambda status, data: handler.responses.append((status, data))
        handler.respond = lambda *args, **kwargs: handler.responses.append((args, kwargs))
        return handler

    def test_completed_jobs_are_evicted_after_poll_window(self):
        handler = self.make_handler()
        old_outcome = Future()
        old_outcome.set_result("/sync_hub")
        current_outcome = Future()
        current_outcome.set_result("/sync_hub")
        now = time.time()
        handler.server.sync_jobs.update(
            old=SyncJob("old-id", old_outcome, "同步", False, True, now - Handler.SYNC_JOB_TTL_SECONDS - 1),
            current=SyncJob("current-id", current_outcome, "同步", False, True, now),
        )

        snapshot = handler._sync_jobs_snapshot()

        self.assertEqual([key for key, _ in snapshot], ["current"])
        self.assertEqual(list(handler.server.sync_jobs), ["current"])

    def test_standalone_progress_uses_the_same_local_job_without_inheriting_fragments(self):
        from tests.native_page import rendered, state
        handler = self.make_handler()
        handler.server.sync_jobs["team"] = SyncJob("ab34", Future(), "验证连接", True, False, time.time())
        handler.show_sync_progress("ab34")
        (status, html), _ = handler.responses[-1]
        self.assertEqual(status, 200)
        self.assertIn('content="2;url=/sync_progress?job=ab34"', html)
        self.assertNotIn("#feedback", html)
        self.assertEqual(state(html)["data"], dict(action="test", library="primary", url="/sync_progress?job=ab34",
                                                   interactive=True))
        self.assertIn("正在验证连接", rendered(html))
        en = rendered(html, lang="en")
        self.assertIn("Checking connection", en)
        self.assertIn("GitHub authorization", en)
        self.assertIn('href="/?library=primary&amp;view=sync_hub"', en)
        handler.show_sync_progress("other")
        self.assertEqual(handler.responses[-1][1]["location"], "/?view=sync_hub")

    def test_preflight_failure_redacts_remote_details_in_both_reply_modes(self):
        from unittest.mock import patch
        handler = self.make_handler()
        handler.page = lambda status, **kwargs: handler.responses.append((status, kwargs))
        failure = ValueError("Remote https://sample:private@example.invalid/repo")
        with patch.object(handler, "start_sync_action", side_effect=failure):
            for accept in ("application/json", "text/html"):
                handler.headers["Accept"] = accept
                handler.handle_control_action({})
                status, data = handler.responses[-1]
                self.assertEqual(status, 409)
                self.assertNotIn("private", str(data))
                self.assertIn("example.invalid/repo", str(data))

    def test_new_sync_actions_use_generic_progress(self):
        from tests.native_page import state, rendered
        handler = self.make_handler()
        handler.server.sync_jobs["team"] = SyncJob("ab99", Future(), "额外操作", False, False, time.time())
        handler.show_sync_progress("ab99")
        (status, html), _ = handler.responses[-1]
        self.assertEqual(status, 200)
        self.assertEqual(state(html)["data"]["action"], "sync")
        self.assertIn("Syncing", rendered(html, lang="en"))

    def test_sync_notices_do_not_expose_credentials_or_interpret_library_names(self):
        from tests.native_page import view
        handler = self.make_handler()
        handler.server.libraries["team"] = SimpleNamespace(label="<img> 项目")
        outcome = Future()
        handler.server.sync_jobs["team"] = SyncJob("ab34", outcome, "同步", True, True, time.time())
        handler.show_inline_sync_jobs()
        running = handler.responses[-1][1][0]
        self.assertEqual(running["state"], "running")
        en = view("progress", running, part="notice", lang="en")
        self.assertIn("Syncing · &lt;img&gt; 项目", en)
        self.assertNotIn("<button", en)
        outcome.set_exception(RuntimeError("https://name:private@example.org/team"))
        handler.show_inline_sync_jobs()
        row = handler.responses[-1][1][0]
        self.assertNotIn("private", str(row))
        self.assertEqual(row["state"], "error")
        en = view("progress", row, part="notice", lang="en")
        self.assertIn("Back to sync", en)
        self.assertIn('aria-label="Dismiss notice (Sync incomplete · &lt;img&gt; 项目)"', en)

    def test_concurrent_requests_share_one_active_job(self):
        handler_a = self.make_handler()
        handler_b = self.make_handler()
        # Both handlers represent requests handled by the same server.
        handler_b.server = handler_a.server
        handler_b.path = handler_a.path
        handler_b.headers = handler_a.headers
        started = threading.Event()
        release = threading.Event()
        calls = []

        def perform():
            calls.append(threading.current_thread().name)
            started.set()
            release.wait(timeout=2)
            return "/sync_hub"

        errors = []

        def invoke(handler):
            try:
                handler.run_sync_job("team", "同步", True, perform)
            except Exception as exc:  # pragma: no cover - surfaced below
                errors.append(exc)

        first = threading.Thread(target=invoke, args=(handler_a,), name="request-0")
        first.start()
        self.assertTrue(started.wait(timeout=2))
        second = threading.Thread(target=invoke, args=(handler_b,), name="request-1")
        second.start()
        second.join(timeout=2)
        release.set()
        first.join(timeout=3)

        self.assertFalse(errors)
        self.assertEqual(len(handler_a.server.sync_jobs), 1)
        job = handler_a.server.sync_jobs["team"]
        job.outcome.result(timeout=2)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
