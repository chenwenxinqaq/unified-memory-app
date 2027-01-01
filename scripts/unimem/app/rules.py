"""Rules and index projection. A restricted mount never exposes the original file."""

from library_paths import ALL_LAYERS
from .documents import document

SCOPE_CONTRACT_VERSION = 1


def rules_state(library, source, links, params, *, raw=False, failed=False):
    limited = library.allowed_layers != set(ALL_LAYERS)
    state = {"limited": limited, "params": params, "file": str(library.index), "raw": raw,
             "can_create": not library.is_readonly and params.get("env") != "other"}
    if limited:
        try:
            source = library.store.read_entry("MEMORY.md", full=True)["content"]
        except (OSError, ValueError):
            return {**state, "failed": True}
    elif failed:
        return {**state, "failed": True}
    return {
        **state, "can_edit": not (library.is_readonly or limited),
        "content": {"raw": source} if raw else document(source, "MEMORY.md", library.root, links, params),
    }
