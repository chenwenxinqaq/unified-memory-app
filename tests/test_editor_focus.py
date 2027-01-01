"""Regression tests for editing context, unsaved drafts and save placement."""

import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
sys.path.insert(0, str(CODE / "scripts"))
from tests.native_page import selected, view
from memory_entries import Entry, TopicEntry
from unimem.app.editor import editor_state  # noqa: E402
from unimem.app.workspace import column_state  # noqa: E402
from unimem.app.browse import MemoryFilters, MemoryResults  # noqa: E402


class FocusedEditorTests(unittest.TestCase):
    def editor(self, **options):
        mode = options.get("mode", "new")
        library = SimpleNamespace(role="shared" if options.get("shared") else "personal", is_readonly=False,
                                  label="研发 <演示>", allowed_layers=options.get("allowed_layers", set(("L1","L2","L3"))),
                                  root=CODE, allow_user_managed=True)
        topic = TopicEntry(title="标题", body="正文", revision=options.get("revision",""), path="methods/demo.md")
        library.read_topic = lambda *_: topic
        library.read_index = lambda **kw: ("", {})
        library._canonical_topic_path = lambda path, _: path
        library.read_index_with_revision = lambda: ("文档", "version-1")
        library.index = "MEMORY.md"
        if mode == "edit_index":
            library.allowed_layers = set(("L0","L1","L2","L3","L4"))
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="desk-demo"), patch(
                "unimem.app.editor.mount_revision", return_value="mount"):
            data = editor_state(library, options.get("library_key","primary"), MemoryFilters(q="abc"), mode,
                                Entry(layer="L1", title="标题", description="摘要", body="正文"),
                                options.get("orig_topic", ""), retry=options.get("has_error", False))
        return view("editor", data)

    def test_empty_library_offers_one_primary_editor_link_only_when_writable(self):
        filters = MemoryFilters()
        for key, role in (("primary", "personal"), ("team", "shared")):
            with self.subTest(library=key):
                library = SimpleNamespace(role=role, is_readonly=False)
                results = MemoryResults(library, {}, [], filters)

                def empty():
                    data = column_state(key, library, filters, results, None, "", None)
                    return view("library", data, part="column")

                html = empty()
                self.assertEqual(html.count("data-new-memory"), 1)
                self.assertNotIn("btn-primary", html)
                self.assertIn(f'class="btn wb-compose" href="/?library={key}&amp;view=new"', html)
                self.assertEqual("view=clients" in html, role == "personal")
                library.is_readonly = True
                self.assertNotIn("view=new", empty())

    def test_order_and_destination(self):
        html = self.editor()
        self.assertLess(html.index('form="memory-editor"'), html.index('id="title"'))
        self.assertLess(html.index('id="title"'), html.index('id="body"'))
        self.assertLess(html.index('id="body"'), html.index('name="memory_scope"'))
        self.assertLess(html.index('id="body"'), html.index('name="layer"'))
        self.assertLess(html.index('<details class="editor-advanced">'), html.index('id="description"'))
        self.assertIn('研发 &lt;演示&gt;', html)
        self.assertIn('href="/?library=primary&amp;q=abc"', html)
        self.assertIn('data-retry="0"', html)
        self.assertIn('aria-controls="memory-scope"', html)
        self.assertEqual(html.count('name="memory_scope"'), 1)

    def test_shared_confirmation_and_saved_draft(self):
        html = self.editor(library_key="team", shared=True, allowed_layers={"L3"}, has_error=True)
        self.assertIn('name="library" value="team"', html)
        self.assertEqual(selected(html, "layer"), ["L3"])
        self.assertNotIn('<option value="L1"', html)
        self.assertIn('type="checkbox" name="memory_scope" value="global" required', html)
        self.assertIn('跨环境待确认', html)
        self.assertIn('data-retry="1"', html)
        self.assertIn('<details class="editor-advanced" open="">', html)
        self.assertNotIn('autofocus', html)

    def test_edit_and_index_retain_revisions_and_cancel_target(self):
        for html, target in (
            (self.editor(mode="edit_topic", revision="version-1", orig_topic="methods/demo.md"),
             "topic=methods%2Fdemo.md"),
            (self.editor(mode="edit_index"), "view=index"),
        ):
            self.assertIn('name="revision" value="version-1"', html)
            self.assertIn(f'href="/?library=primary&amp;q=abc&amp;{target}#detail-title"', html)
            self.assertIn('研发 &lt;演示&gt;', html)
            self.assertEqual(html.count('form="memory-editor"'), 1)
