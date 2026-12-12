"""Regression tests for the manager's Markdown reader."""

from pathlib import Path
import subprocess
import sys
import unittest


class MarkdownRenderTests(unittest.TestCase):
    def test_non_heading_hashes_are_paragraphs_and_do_not_stall_the_reader(self):
        # Bound the regression case, since a stuck parser would hang discovery.
        result = subprocess.run(
            [sys.executable, "-B", "-c", """
from pathlib import Path
from markdown_render import render_markdown_html

text = '''#tag
###### deep

#
## Valid heading
End'''
print(render_markdown_html(text, "SKILL.md", Path.cwd(), {}, {}))
"""],
            cwd=Path(__file__).resolve().parents[1] / "manager",
            capture_output=True, text=True, check=True, timeout=10,
        )
        self.assertIn("<p>#tag ###### deep</p>", result.stdout)
        self.assertIn("<p>#</p>", result.stdout)
        self.assertIn('<h2 id="sec-1">Valid heading</h2>', result.stdout)
        self.assertIn("<p>End</p>", result.stdout)
