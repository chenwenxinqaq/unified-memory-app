"""Open manager forms against disposable libraries, then change their targets."""

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from string import Template
import sys
import tempfile
import threading
import unittest
from tests.native_page import rendered
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
import manager
import library_paths
import memoryctl
from ui import assets


class LibraryActionTests(unittest.TestCase):
    path = "methods/guide.md"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, HOME=str(self.home), UNIFIED_MEMORY_ENV_ID="desk-a",
                         UNIFIED_MEMORY_STATE_DIR=str(self.home / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(manager.configure_ui, desktop=assets.DESKTOP, template=assets.PAGE_TEMPLATE)
        manager.configure_ui(desktop=True, template=Template((CODE / "manager/desktop.html").read_text()))
        self.personal = manager.Library(self.make_root("personal"), "personal")
        self.team = manager.Library(self.make_root("team"), "team", role="shared", library_id="team",
                                    allowed_layers=["L1"], allow_user_managed=False)
        self.personal.store.upsert_entry("L1", "guide", "Personal guide", "steps", "Source body", scope="global")
        self.libs = {"primary": self.personal, "team": self.team}
        http = ThreadingHTTPServer(("127.0.0.1", 0), manager.Handler)
        http.libraries, http.library, http.token, http.agent_home = self.libs, self.personal, "tok", self.home
        threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        self.base = f"http://127.0.0.1:{http.server_port}"

    def make_root(self, name):
        root = self.home / name
        root.mkdir()
        (root / "MEMORY.md").write_text("# §0\n\n## L0\n\n## L1\n\n## L2\n\n## L3\n\n## L4\n")
        for folder in manager.sync_git.SYNC_ENTRY_DIRS:
            (root / folder).mkdir()
        return root

    def request(self, path, **fields):
        data = urlencode(dict(csrf="tok", **fields)).encode() if fields else None
        with urlopen(Request(self.base + path, data=data), timeout=5) as response:
            return response.read().decode()

    def json_post(self, path, **fields):
        data = urlencode(dict(csrf="tok", library="primary", **fields)).encode()
        req = Request(self.base + path, data=data, headers={"Accept": "application/json"})
        with urlopen(req, timeout=5) as response:
            self.assertEqual(response.url, self.base + path)
            self.assertEqual(response.headers.get_content_type(), "application/json")
            return json.load(response)

    def editor_post(self, path, **fields):
        return self.json_post(path, **fields)["location"]

    def review_fields(self, **extra):
        return dict(mount_revision=manager.library_actions.mount_revision(self.personal),
                    environment_id="desk-a", return_review="1", return_lens="attention", **extra)


    def test_manual_merge_receipt_follows_successful_write(self):
        rel = "methods/guide.conflict-20261212-100000.md"
        original = self.personal.root / self.path
        remote = self.personal.root / rel
        remote.write_text(original.read_text().replace("Source body", "Remote body"))
        html = rendered(self.request("/?view=conflicts"))
        loc = self.editor_post("/resolve_conflict", strategy="custom_merge", conflict_file=rel,
                               conflict_revision=re.search(r'name="conflict_revision" value="([^"]+)"', html)[1],
                               merged_content=original.read_text().replace("Source body", "Combined body"))
        self.assertIn("notice=conflict_resolved", loc)
        self.assertIn("Combined body", original.read_text())
        self.assertFalse(remote.exists())

    def test_l0_review_receipt_and_edited_body(self):
        self.personal.store.upsert_entry("L0", "policy", "Action policy", "Original", "Ask first",
                                         require_l0_approval=True)
        proposal, = self.personal.store.list_l0_proposals()
        fields = self.review_fields(proposal_id=proposal["id"], revision=proposal["revision"],
                                    title="Action policy", description="Revised", body="Ask before sending")
        self.rejected("/l0_review", library="primary", op="approve", **fields)
        preview = self.json_post("/l0_review", op="preview", **fields)
        self.assertNotIn("preview_html", preview)
        self.assertEqual(preview["preview"]["edit"]["body"], "Ask before sending")
        self.assertEqual(preview["preview"]["preview_digest"], preview["preview_digest"])
        self.assertEqual(preview["preview"]["fields"]["return_review"], "1")
        self.assertNotIn("csrf", preview["preview"]["fields"])
        self.assertEqual(len(preview["preview_digest"]), 64)
        self.assertFalse((self.personal.root / "constraints/policy.md").exists())
        fields["preview_digest"] = preview["preview_digest"]
        for name, value in (("body", "tampered"), ("title", "different"), ("description", "changed")):
            self.rejected("/l0_review", library="primary", op="approve", **{**fields, name: value})
        loc = self.editor_post("/l0_review", op="approve", **fields)
        self.assertIn("lens=attention", loc)
        self.rejected("/l0_review", library="primary", op="approve", **fields)
        self.assertIn("notice=l0_approved", loc)
        self.assertIn("Ask before sending", self.personal.read_topic("constraints/policy.md").body)

    def test_review_snapshots_exclude_unrelated_fields_and_render_only_proposal_text(self):
        from tests.native_page import state, view
        title = "返回记忆库"
        self.personal.store.upsert_entry("L0", "policy", title, "说明", "检查 <img src=x> & </template>",
                                         require_l0_approval=True)
        shell = self.request("/?view=l0_review")
        expected = state(shell)
        self.assertEqual(expected, json.loads(self.request("/api/page?view=l0_review")))
        first, = expected["data"]["cards"]
        self.assertNotIn("csrf", first["fields"])
        self.assertNotIn("base_digest", first)
        self.assertNotIn("body", first["after"])
        embedded = state(self.request("/?lens=attention&proposal=" + first["id"]))
        self.assertEqual(embedded["data"]["card"]["fields"]["return_lens"], "attention")
        html = view("review", {**expected["data"], "desktop": False}, lang="en")
        self.assertIn("Back to library", html)
        desktop = {**expected["data"], "desktop": True}
        self.assertNotIn("Back to library", view("review", desktop, lang="en"))
        self.assertIn("Back to pending proposals", view("review", {**desktop, "preview": True}, lang="en"))
        self.assertIn("<h2>" + title + "</h2>", html)
        self.assertIn("&lt;img src=x&gt;", html)
        self.assertNotIn("<img src=x>", html)
        blocked = view("review", {"card": {**first, "stale": True}})
        self.assertIn('value="reject"', blocked)
        self.assertNotIn('value="approve"', blocked)
        self.assertNotIn("textarea", blocked)

    def test_review_binds_scope_dates_and_version_in_json_and_html(self):
        store = self.personal.store
        old = store.upsert_entry("L0", "policy", "Policy", "Brief", "Shared line", scope="local",
                                 valid_until="2099-05-31")
        store.upsert_entry("L0", "policy", "Policy", "New brief", "Shared line\nExtra line", scope="global",
                           valid_until="2099-12-31", require_l0_approval=True, expected_updated_at=old["updated_at"])
        proposal, = store.list_l0_proposals()
        page = rendered(self.request("/?view=l0_review"))
        self.assertIn("仅本机", page)
        self.assertIn("跨环境通用", page)
        self.assertIn('class="changed"', page)
        self.assertLess(page.index("2099-05-31"), page.index('class="diff-view"'))
        self.assertIn("2099-12-31", page)
        self.assertIn('class="diff-line diff-ctx"> Shared line', page)
        fields = self.review_fields(proposal_id=proposal["id"], revision=proposal["revision"])
        preview = self.request("/l0_review", library="primary", op="preview", title="Policy", description="Brief",
                               body="Compared", **fields)
        self.assertIn("批准修订并生效", rendered(preview))
        for op in ("approve", "reject"):
            for name in ("mount_revision", "environment_id", "revision", "proposal_id"):
                self.rejected("/l0_review", library="primary", op=op, **{**fields, name: "invalid"})
                self.rejected("/l0_review", library="primary", op=op,
                              **{k: v for k, v in fields.items() if k != name})
        self.assertEqual(store.list_l0_proposals(), [proposal])
        self.assertIn("l0_rejected", self.editor_post("/l0_review", op="reject", **fields))
        self.assertFalse(store.list_l0_proposals())

    def test_verify_and_upkeep_require_reviewed_current_versions(self):
        item = self.personal.read_topic(self.path)
        fields = self.review_fields(topic=self.path, revision=item.revision)
        for key in ("environment_id", "mount_revision", "revision"):
            self.rejected("/verify_topic", library="primary", **{**fields, key: ""})
        loc = self.editor_post("/verify_topic", **fields)
        self.assertIn("topic_verified", loc)
        self.assertIn("lens=attention", loc)
        self.rejected("/verify_topic", library="primary", **fields)
        self.personal.store.upsert_entry("L3", "temp", "Past record", "Summary", "Text", valid_until="2020-01-01")
        suggestion, = manager.upkeep.suggestion_summaries(self.personal.store)
        fields = self.review_fields(suggestion_id=suggestion["id"], fingerprint=suggestion["fingerprint"])
        for op in ("dismiss", "apply"):
            for key in ("environment_id", "mount_revision", "suggestion_id", "fingerprint"):
                self.rejected("/upkeep", library="primary", op=op, **{**fields, key: ""})
        self.assertIn("upkeep_dismissed", self.editor_post("/upkeep", op="dismiss", **fields))
        self.rejected("/upkeep", library="primary", op="apply", **fields)
        self.assertIn("upkeep_reset", self.editor_post("/upkeep", op="reset_dismissed", **self.review_fields()))
        self.assertIn("upkeep_applied", self.editor_post("/upkeep", op="apply", **fields))
        self.assertTrue((self.personal.root / "archive/temp.md").is_file())

    def rejected(self, path, **fields):
        with self.assertRaises(HTTPError) as err:
            self.request(path, **fields)
        self.assertIn(err.exception.code, (400, 404, 409))
        return err.exception.read().decode()

    def share_fields(self):
        html = rendered(self.request("/?topic=" + self.path)).split('class="share-form">')[1]
        inputs = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', html))
        return dict(library="primary", target_library="team", target_layer="L1", topic=self.path,
                    revision=inputs["revision"], target_mount=inputs["target_mount"],
                    target_revision=inputs["target_revision"])

    def test_shared_preview_does_not_offer_personal_or_blocked_content(self):
        from unimem.app.sharing import share_state
        from tests.native_page import view

        entry = self.personal.read_topic(self.path)
        self.assertIsNone(share_state(self.libs, "team", entry))
        self.personal.store.upsert_entry("L1", "local", "Here", "steps", "Only here", scope="local")
        local = self.personal.read_topic("methods/local.md")
        self.assertIsNone(share_state(self.libs, "primary", local))
        with patch("unimem.app.sharing.share_target", return_value={"blocked": True}):
            share = share_state(self.libs, "primary", entry)
        self.assertNotIn("Source body", json.dumps(share))
        self.assertEqual([item["key"] for item in share["targets"]], ["team"])
        doc = view("share", share, lang="en")
        self.assertIn("Choose another library", doc)
        self.assertIn('type="submit" disabled', doc)

    def test_share_overwrite_binds_the_reviewed_version_and_destination(self):
        create = self.share_fields()
        self.request("/share_topic", **create)
        self.rejected("/share_topic", **create, overwrite="1")
        self.team.store.upsert_entry("L1", "guide", "Team guide", "steps", "Team body", scope="global")
        update = dict(self.share_fields(), overwrite="1")
        self.request("/share_topic", **update)
        self.assertIn("Source body", self.team.read_topic(self.path).body)
        self.team.store.upsert_entry("L1", "guide", "Team guide", "steps", "New edit", scope="global")
        self.rejected("/share_topic", **update)
        self.assertIn("New edit", self.team.read_topic(self.path).body)
        other = manager.Library(self.make_root("other"), "replacement", role="shared", library_id="team")
        self.libs["team"] = other
        self.rejected("/share_topic", **create)
        self.assertFalse((other.root / self.path).exists())

    def test_replacement_at_the_same_path_rejects_stale_forms_and_store(self):
        pending = self.share_fields()
        self.team.root.rename(self.home / "disconnected")
        replacement = manager.Library(self.make_root("team"), "team", role="shared", library_id="team",
                                      allowed_layers=["L1"], allow_user_managed=False)
        self.libs["team"] = replacement
        self.rejected("/share_topic", **pending)
        with self.assertRaises(ValueError):
            self.team.store.upsert_entry("L1", "guide", "Stale", "Stale", "Stale", scope="global")
        self.assertFalse((replacement.root / self.path).exists())
        self.request("/share_topic", **self.share_fields())
        self.assertIn("Source body", replacement.read_topic(self.path).body)

    def test_missing_mount_never_redirects_to_personal(self):
        del self.libs["team"]
        with patch.object(manager.sync_git, "rebuild_index") as rebuild, \
             patch.object(manager.Handler, "start_sync_action") as sync:
            for path in ("/rebuild_index", "/sync", "/sync_test", "/resolve_conflict", "/preview_markdown"):
                error = self.rejected(path, library="team", body="See methods/guide.md")
                self.assertNotIn("Personal guide", error)
            rebuild.assert_not_called()
            sync.assert_not_called()
        for path in ("/?library=team", "/quick_search?library=team", "/quick_search?library=team&q=guide"):
            self.assertNotIn("Personal guide", self.rejected(path))

    def test_unavailable_conflict_does_not_show_paths_or_contents_or_allow_writes(self):
        for folder, owner in (("projects", ""), ("user-managed", ""), ("methods", "desk-b")):
            with self.subTest(folder=folder):
                rel = folder + "/hidden.conflict-20261212-100000.md"
                original = self.team.root / folder / "hidden.md"
                private = ("---\nenvironment_id: " + owner + "\n---\n") if owner else ""
                original.write_text(private + "Local secret")
                (self.team.root / rel).write_text(private + "Remote secret")
                for html in (self.request("/?library=team&view=conflicts"),
                             self.rejected("/resolve_conflict", library="team", conflict_file=rel,
                                           conflict_revision="bogus", strategy="use_remote")):
                    self.assertNotIn("hidden.md", html)
                    self.assertNotIn("Local secret", html)
                    self.assertNotIn("Remote secret", html)
                self.assertEqual(original.read_text(), private + "Local secret")
                self.assertTrue((self.team.root / rel).exists())

    def test_conflict_snapshot_blocks_replacement_after_moves_and_all_readonly_writes(self):
        from unittest.mock import patch
        from unimem.app import conflicts
        from tests.native_page import view
        from types import SimpleNamespace

        name = "methods/guide.conflict-20261212-100000.md"
        library = SimpleNamespace(label="测试", root=Path("."), is_readonly=True)
        pair = ("projects/guide.md", "original", "incoming <script>", "test-version")
        with patch.object(conflicts.sync_git, "find_conflict_files", return_value=[name, "private"]), \
                patch.object(conflicts, "conflict_preview", side_effect=[pair, None, pair, None]):
            readonly = conflicts.conflict_state("team", library)
            library.is_readonly = False
            moved = conflicts.conflict_state("team", library)
        self.assertEqual(readonly["skipped"], 1)
        self.assertNotIn("private", str(readonly))
        self.assertNotIn("test-version", str(readonly))
        doc = view("conflicts", readonly, lang="en")
        self.assertNotIn("/resolve_conflict", doc)
        self.assertIn("incoming &lt;script&gt;", doc)
        doc = view("conflicts", moved)
        self.assertIn("keep_local", doc)
        self.assertNotIn("use_remote", doc)
        self.assertNotIn("custom_merge", doc)

    def test_conflict_revision_depends_on_both_files(self):
        rel = "methods/guide.conflict-20261212-100000.md"
        original = self.personal.root / self.path
        remote = self.personal.root / rel
        remote.write_text(original.read_text().replace("Source body", "Remote body"))

        def form():
            html = rendered(self.request("/?view=conflicts"))
            return dict(library="primary", strategy="use_remote", conflict_file=rel,
                        conflict_revision=re.search(r'name="conflict_revision" value="([^"]+)"', html)[1])

        for changed in (original, remote):
            stale = form()
            changed.write_text(changed.read_text() + "\nNew edit\n")
            self.rejected("/resolve_conflict", **stale)
            self.assertTrue(remote.exists())
            self.assertIn("Source body", original.read_text())
        self.request("/resolve_conflict", **form())
        self.assertIn("Remote body", original.read_text())
        self.assertFalse(remote.exists())

    def test_restore_and_delete_recheck_live_topic(self):
        self.personal.store.upsert_entry("L1", "guide", "V2", "steps", "second", scope="global")
        html = rendered(self.request("/?topic=" + self.path)).split('action="/restore_version#feedback"')[1]
        fields = dict(library="primary", slug="guide", version=re.search(r'name="version" value="([^"]+)"', html)[1],
                      revision=re.search(r'name="revision" value="([^"]+)"', html)[1])
        self.personal.store.upsert_entry("L1", "guide", "V3", "steps", "third", scope="global")
        self.rejected("/restore_version", **fields)
        self.rejected("/delete", scope="index", target=self.path, revision=fields["revision"])
        self.assertIn("third", self.personal.read_topic(self.path).body)
        fields["revision"] = self.personal.read_topic(self.path).revision
        self.request("/restore_version", **fields)
        self.assertIn("Source body", self.personal.read_topic(self.path).body)

    def test_old_mount_forms_cannot_remove_or_update_a_new_mount(self):
        def save(folder):
            library_paths.save_mounts_config({"mounts": [{"id": "team", "path": str(folder)}]}, home=self.home)
        save(self.team.root)
        revision = memoryctl.mount_config_revision(self.home)
        save(self.make_root("replacement"))
        for action in (memoryctl.mount_remove, memoryctl.mount_update):
            with self.assertRaisesRegex(ValueError, "挂载设置已变化"):
                action("team", home=self.home, expected_signature=revision)
        self.assertIn("replacement", library_paths.load_mounts_config(home=self.home)["mounts"][0]["path"])
