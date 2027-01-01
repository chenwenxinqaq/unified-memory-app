"""Compatibility exports. New callers import unimem.app.signals directly."""

from unimem.app.signals import (
    ItemSignals, WorkspaceSignals, environment_label, ranked_hits,
)  # noqa: F401

SCOPE_CONTRACT_VERSION = 1
