"""The full reader and cheap Hook header reader agree about damaged scope data."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / folder) for folder in ("scripts", "tests")]

import cursor_hook
import sync_git
from entry_metadata import indexed_entry_metadata, parse_frontmatter
import environment_scope
from test_search_resilience import _store


class EnvironmentMetadataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        env = patch.dict(os.environ, HOME=tmp.name, UNIFIED_MEMORY_STATE_DIR=str(base / "state"),
                         UNIFIED_MEMORY_ROOT=str(base / "personal"), UNIFIED_MEMORY_ENV_ID="work")
        env.start()
        self.addCleanup(env.stop)
        self.store = _store(base, "personal")
        self.root = self.store.root

    def test_legacy_and_valid_bindings(self):
        ref = "methods/valid.md"
        for header, expected in (
            ("", {}),
            ("---\n---\n", {}),
            ("---\n# environment_id: lab\ndescription: environment_id: lab\n---\n",
             {"description": "environment_id: lab"}),
            ("---\nenvironment_id_hint: lab\n---\n", {"environment_id_hint": "lab"}),
            ("---\nenvironment_id: work\n---\n", {"environment_id": "work"}),
            ('\ufeff---\r\nenvironment_id: "Lab.A_4"\r\n---\r\n', {"environment_id": "Lab.A_4"}),
        ):
            with self.subTest(header=header):
                body = "# Guide\n\nenvironment_id: example\n"
                text = header + body
                (self.root / ref).write_bytes(text.encode("utf-8"))
                self.assertEqual(parse_frontmatter(text), (expected, body))
                self.assertEqual(indexed_entry_metadata(self.root, ref), (self.root / ref, expected))

    def test_a_second_link_cannot_validate_an_invisible_index_row(self):
        self.store.upsert_entry("L1", "private", "Markhor", "Lab only", "Details")
        self.store.upsert_entry("L1", "manual", "[CLI] Guide", "Common", "Use CLI", scope="global")
        with self.store.index_path.open("a", encoding="utf-8") as index:
            index.write("\n## L1\n- [Markhor](methods/private.md) [Guide](methods/manual.md) — broken\n")
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="lab"):
            projected = self.store.read_entry("MEMORY.md")["content"]
            startup = "\n".join(cursor_hook.index_digest(self.root))
            for text in (projected, startup, str(self.store.list_entries())):
                self.assertNotIn("Markhor", text)
                self.assertIn("[CLI] Guide", text)

    def test_index_uses_primary_target_across_edits_and_sync_rebuild(self):
        store = self.store
        title = "部署 [指南](methods/guide.md) — work"
        store.upsert_entry("L1", "custom", title, "Work-only", "work")
        store.upsert_entry("L1", "guide", "[CLI] Guide", "See [ref](methods/custom.md)", "v1", scope="global")
        store.upsert_entry("L1", "custom", title, "Work-only", "v2")
        for rebuild in (False, True):
            if rebuild:
                sync_git.rebuild_index(self.root)
            self.assertEqual(set(store.parse_index()), {"methods/guide.md", "methods/custom.md"})
            self.assertIn("Work-only", str(cursor_hook.index_digest(self.root)))
            with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="other"):
                self.assertNotIn("Work-only", store.read_entry("MEMORY.md")["content"])
                self.assertNotIn("Work-only", str(cursor_hook.index_digest(self.root)))
                self.assertEqual([row["title"] for row in store.list_entries()], ["[CLI] Guide"])
        store.delete_entry("methods/custom.md")
        self.assertEqual(set(store.parse_index()), {"methods/guide.md"})

    def test_public_fields_come_from_the_promoted_file_after_an_interrupt(self):
        store = self.store
        old = store.upsert_entry("L1", "guide", "Private heading", "Private summary", "Private body")
        with patch.object(store, "_upsert_index_line", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            store.upsert_entry("L1", "guide", "Guide", "Safe", "Text", scope="global",
                               expected_updated_at=old["updated_at"])
        self.assertIn("Private", store.index_path.read_text())
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="other"):
            for output in (store.read_entry("MEMORY.md", section="L1"), store.list_entries(),
                           store.search("Guide"), cursor_hook.index_digest(self.root)):
                self.assertNotIn("Private", str(output))
                self.assertIn("Guide", str(output))
            self.assertFalse(store.search("Private"))

    def test_reader_crossing_a_scope_change_cannot_join_two_snapshots(self):
        store = self.store
        old = store.upsert_entry("L1", "guide", "Private heading", "Private summary", "Private body")
        collect = store.collect_entries

        def promote_before_scan(*args, **kwargs):
            with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="work"), patch.object(store, "collect_entries", collect):
                store.upsert_entry("L1", "guide", "Guide", "Safe", "Text", scope="global",
                                   expected_updated_at=old["updated_at"])
            return collect(*args, **kwargs)

        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="other"), \
                patch.object(store, "collect_entries", side_effect=promote_before_scan):
            result = store.read_entry("MEMORY.md", section="L1")["content"]
        self.assertIn("Safe", result)
        self.assertNotIn("Private", result)

    def test_broken_headers_never_become_visible_to_full_or_index_readers(self):
        bad_fields = (
            "environment_id", "environment_id lab", "environment_id=lab", "environment_id：lab",
            '"environment_id": lab', "'environment_id': lab", "Environment_ID: lab", "environment-id: lab",
            "environment id: lab", "environment_id:", 'environment_id: ""', "environment_id: /lab",
            'environment_id: "   "', 'environment_id: " work"', 'environment_id: "work "', 'environment_id: "work\\t"',
            'environment_id: "work', "environment_id: work\nenvironment_id: work",
            "environment_id=lab\nenvironment_id: work", "environment_id: work\nenvironment_id=lab",
            "<<<<<<< HEAD\nenvironment_id: work\n=======\n>>>>>>> incoming",
        )
        headers = [f"---\nname: damaged\n{field}\n---\n" for field in bad_fields]
        headers.extend((
            "---\nname: torn\nenvironment_id: work\n",
            "--- \nenvironment_id: lab\n---\n",
            "\n---\nenvironment_id: lab\n---\n",
            "<<<<<<< HEAD\n---\nenvironment_id: lab\n---\n",
        ))
        index = ["# Memory", "## L1"]
        for i, header in enumerate(headers):
            with self.subTest(header=header):
                text = header + "# Markhor\n"
                ref = f"methods/damaged{i}.md"
                (self.root / ref).write_text(text, encoding="utf-8")
                index.append(f"- [Markhor]({ref}) — damaged")
                fields, _ = parse_frontmatter(text)
                self.assertFalse(environment_scope.is_visible(fields.get("environment_id", "")))
                self.assertFalse(environment_scope.is_visible(fields["environment_id"].strip()))
                entry = indexed_entry_metadata(self.root, ref)
                if entry is not None:
                    self.assertFalse(environment_scope.is_visible(entry[1].get("environment_id", "")))
                with self.assertRaises(ValueError):
                    self.store.read_entry(ref)
        self.store.index_path.write_text("\n".join(index), encoding="utf-8")
        self.assertFalse(cursor_hook.index_digest(self.root))
        self.assertFalse(self.store.search("Markhor", include_archived=True, include_expired=True))
        self.assertNotIn("Markhor", self.store.read_entry("MEMORY.md")["content"])


if __name__ == "__main__":
    unittest.main()
