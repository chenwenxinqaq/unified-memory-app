"""Automatic memory suggestions should only surface entries visible to a normal search."""

from datetime import date, timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_search_resilience import _store, mcp_server  # noqa: E402


class RetrievalVisibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        environment = mock.patch.dict(os.environ, {"UNIFIED_MEMORY_STATE_DIR": str(self.base / "state")})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = _store(self.base, "personal")
        self.yesterday = (date.today() - timedelta(days=1)).isoformat()

    def test_history_flags_require_boolean_true_across_libraries(self):
        team = _store(self.base, "team")
        self.store.upsert_entry("L1", "current", "Windrose guide", "Now", "Current instructions.")
        team.upsert_entry("L1", "previous", "Windrose draft", "Then", "Old.", valid_until=self.yesterday)
        team.upsert_entry("L4", "history", "Windrose postmortem", "History", "Past.")
        workspace = mcp_server.WorkspaceStore(self.store.root, home=self.base)
        self.addCleanup(workspace.shutdown)
        workspace._stores["team"] = team

        for tool, query in (("memory_list", {}), ("memory_search", {"query": "Windrose"})):
            for value, expected in ((False, 1), ("false", 1), (True, 3)):
                with self.subTest(tool=tool, flag=value):
                    _, results = mcp_server._handle_tool_call(workspace, tool, dict(
                        query, library="*", compact=True, include_archived=value, include_expired=value,
                    ))
                    self.assertEqual(len(results), expected)
                    self.assertIn("methods/current.md", [item["ref"] for item in results])

    def test_read_keeps_requested_text_but_only_suggests_current_links(self):
        store = _store(self.base, "team")
        guide = "methods/guide.md"
        cited = ["projects/expired.md", "archive/retired.md", "user-managed/note.md", "methods/current.md"]
        store.upsert_entry("L3", "expired", "Former rule", "Obsolete", guide, valid_until=self.yesterday)
        store.upsert_entry("L4", "retired", "Old issue", "Resolved", guide)
        store.upsert_entry("L2", "note", "Personal note", "Old", guide, user_managed=True)
        store.archive_entry("note", user_managed=True)
        store.upsert_entry("L1", "current", "Current rule", "In force", guide)
        store.upsert_entry("L1", "guide", "Windrose overview", "Start here", " ".join(cited))

        expected = [{"ref": "team:methods/current.md", "title": "Current rule"}]
        self.assertEqual(store.search("Windrose")[0]["see_also"], expected)
        result = store.read_entries([guide, *cited])["entries"]
        self.assertEqual(len(result), 5)
        self.assertEqual(result[0]["links"], expected)
        self.assertEqual(result[0]["backlinks"], expected)
        self.assertEqual(result[0]["content"], (store.root / guide).read_text(encoding="utf-8"))
        self.assertTrue(result[1]["expired"])
        self.assertTrue(result[2]["archived"])
        self.assertTrue(result[3]["archived"])

        # The manager asks for the complete link graph when browsing historical data.
        links, backlinks = store.entry_links(guide, " ".join(cited))
        for edges in (links, backlinks):
            self.assertEqual({edge["ref"] for edge in edges}, {f"team:{ref}" for ref in cited})

    def test_misfiled_archive_never_reenters_active_search_or_startup(self):
        import cursor_hook

        self.store.upsert_entry("L4", "retired", "Obsolete guidance", "Archived", "Former rule.")
        self.store.upsert_entry("L1", "guide", "Windrose guide", "Current", "See archive/retired.md")
        index = self.store.index_path
        index.write_text(index.read_text().replace("## L4", "## L1"), encoding="utf-8")
        self.assertNotIn("retired.md", "\n".join(cursor_hook.index_digest(self.store.root)))
        self.assertEqual(self.store.search("Obsolete"), [])
        self.assertNotIn("see_also", self.store.search("Windrose")[0])
        self.assertEqual([row["path"] for row in self.store.list_entries()], ["methods/guide.md"])
        self.assertEqual(self.store.search("Obsolete", layer="L4")[0]["path"], "archive/retired.md")

    def test_startup_checks_titles_with_brackets_and_archived_user_notes(self):
        import cursor_hook

        self.store.upsert_entry("L1", "old", "[CLI] Old policy", "Old", "Then.", valid_until=self.yesterday)
        self.store.upsert_entry("L1", "new", "[CLI] Current policy", "New", "Now.")
        self.store.upsert_entry("L2", "note", "Personal note", "Old", "Then.", user_managed=True)
        self.store.archive_entry("note", user_managed=True)
        index = self.store.index_path
        index.write_text(index.read_text().replace("## L2", "## L2\n- [Note](user-managed/note.md)"))
        digest = "\n".join(cursor_hook.index_digest(self.store.root))
        self.assertIn("Current policy", digest)
        self.assertNotIn("Old policy", digest)
        self.assertNotIn("note.md", digest)

    def test_antigravity_drops_archived_hits_from_older_mcp(self):
        import antigravity_hook

        payload = {"hookEventName": "PreInvocation", "conversationId": "past", "lastUserInput": "之前 CI"}
        hits = [
            {"ref": "team:archive/retired.md", "layer": "L4", "status": "active", "match": "full"},
            {"ref": "user-managed/note.md", "layer": "L2", "status": "archived", "match": "partial"},
            {"ref": "methods/current.md", "layer": "L1", "status": "active", "match": "full"},
        ]
        with mock.patch.dict(os.environ, {"UNIFIED_MEMORY_CONFIG_DIR": str(self.base / "config"),
                                          "PLUGIN_DATA": str(self.base / "plugin")}), \
                mock.patch.object(antigravity_hook, "call_mcp_tool", return_value=hits):
            response = antigravity_hook.handle(payload, "test", self.store.root)
        message = response["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("methods/current.md", message)
        self.assertNotIn("retired.md", message)
        self.assertNotIn("note.md", message)

    def test_copying_a_legacy_snapshot_does_not_refresh_its_verification(self):
        import cursor_hook

        old = (date.today() - timedelta(days=45)).isoformat()
        self.store.upsert_entry("L3", "rollout", "Deployment status", "Project", "Old.", verified_at=old)
        path = self.store.root / "projects/rollout.md"
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(line for line in lines if not line.startswith("updated_at:")), encoding="utf-8")
        self.assertNotIn("rollout.md", "\n".join(cursor_hook.index_digest(self.store.root)))
        self.assertTrue(self.store.search("Deployment")[0].get("stale"))
        self.assertTrue(self.store.list_entries()[0].get("stale"))
        self.assertTrue(self.store.read_entry("projects/rollout.md").get("stale"))


if __name__ == "__main__":
    unittest.main()
