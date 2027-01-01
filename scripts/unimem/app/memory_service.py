"""Shared read operations. Adapters own authentication, audit and wire formatting."""

import unimem_engine as engine
import vault
from unimem.core.results import compact_list_entry, compact_search_hit

SCOPE_CONTRACT_VERSION = 1


def libraries(store, args):
    if isinstance(store, engine.WorkspaceStore):
        items = store.list_libraries(compact=args.get("compact") is not False)
    else:
        items = store.list_libraries() if hasattr(store, "list_libraries") else []
    return vault.augment_memory_result("memory_libraries", args, items)


def _filters(store, args, default_library):
    options = {
        "layer": args.get("layer", ""),
        "include_archived": args.get("include_archived") is True,
        "include_expired": args.get("include_expired") is True,
    }
    if isinstance(store, engine.WorkspaceStore):
        options["library"] = args.get("library", default_library)
    return options


def list_entries(store, args):
    items = store.list_entries(
        **_filters(store, args, "personal"),
        sort=args.get("sort", "updated"), limit=int(args.get("limit", 0) or 0),
    )
    if args.get("compact") is True:
        return [compact_list_entry(item) for item in items]
    return items


def search(store, args):
    hits = store.search(
        **_filters(store, args, engine.DEFAULT_SEARCH_LIBRARY),
        query=args.get("query", ""), limit=args.get("limit", 10),
    )
    if args.get("compact") is True:
        hits = [compact_search_hit(hit) for hit in hits]
    return vault.augment_memory_result("memory_search", args, hits)


def read(store, args, *, client_name="", home=None):
    """Resolve an explicit reference once. For Markdown, only enrich visible entries."""
    reference = vault.reference_read(args)
    if reference is not None:
        return reference
    data = engine.read_for_client(store, args, client_name=client_name, home=home)
    return vault.augment_memory_result("memory_read", args, data)
