"""Compatibility exports. New callers import unimem.app.browse directly."""

from pathlib import Path
import sys

# This module can be the first import, before either manager or ui.
_SCRIPTS = str(Path(__file__).resolve().parents[1] / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from unimem.app.browse import (  # noqa: E402
    MemoryFilters, MemoryResults, VisibleTopicLinks, SOURCES,
    filter_and_score, query_plan, topic_search_fields, top_hit_citations,
)  # noqa: F401

SCOPE_CONTRACT_VERSION = 1
