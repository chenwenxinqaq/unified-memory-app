"""Regression tests for editing context, unsaved drafts and save placement."""

import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "manager"))
from ui.editor import render_index_editor_html, render_memory_editor_html  # noqa: E402
from unimem.app.workspace import column_state  # noqa: E402
from unimem.app.browse import MemoryFilters, MemoryResults  # noqa: E402


class FocusedEditorTests(unittest.TestCase):
    def editor(self, **options):
        fields = dict(
            mode="new", token="token", scope="index", layer="L1", title="标题",
            description="摘要", body="正文", library_key="primary", library_label="研发 <演示>",
            cancel_link="/?library=primary&q=abc",
        )
        with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="desk-demo"):
            return render_memory_editor_html(**{**fields, **options})

    def test_empty_library_offers_one_primary_editor_link_only_when_writable(self):
        filters = MemoryFilters()
        for key, role in (("primary", "personal"), ("team", "shared")):
            with self.subTest(library=key):
                library = SimpleNamespace(role=role, is_readonly=False)
                results = MemoryResults(library, {}, [], filters)
                from tests.native_page import view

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

    def test_shared_confirmation_and_saved_draft(self):
        html = self.editor(library_key="team", shared=True, allowed_layers={"L3"}, has_error=True)
        self.assertIn('name="library" value="team"', html)
        self.assertIn('name="layer" value="L3" checked', html)
        self.assertNotIn('name="layer" value="L1"', html)
        self.assertIn('type="checkbox" name="memory_scope" value="global" required', html)
        self.assertIn('data-retry="1"', html)
        self.assertIn('<details class="editor-advanced" open>', html)
        self.assertNotIn('autofocus', html)

    def test_edit_and_index_retain_revisions_and_cancel_target(self):
        for html in (
            self.editor(mode="edit_topic", revision="version-1", orig_topic="methods/demo.md"),
            render_index_editor_html("token", "primary", "文档", "version-1", "/?library=primary&q=abc",
                                     "MEMORY.md", library_label="研发 <演示>"),
        ):
            self.assertIn('name="revision" value="version-1"', html)
            self.assertIn('href="/?library=primary&amp;q=abc"', html)
            self.assertIn('研发 &lt;演示&gt;', html)
            self.assertEqual(html.count('form="memory-editor"'), 1)
