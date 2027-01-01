"""Prepare a reviewed copy of a portable personal entry for writable team libraries."""

from library_actions import mount_revision, share_target
from library_paths import ALL_LAYERS

SCOPE_CONTRACT_VERSION = 1


def share_state(libraries, key, entry):
    source = libraries[key]
    if source.role != "personal" or source.is_readonly or entry.environment_id:
        return None
    targets = [
        {"key": name, "label": lib.label, "mount": mount_revision(lib),
         "layers": [k for k in ALL_LAYERS if k in lib.allowed_layers],
         "existing": share_target(lib, entry.slug)}
        for name, lib in libraries.items()
        if lib.role == "shared" and not lib.is_readonly and lib.root != source.root
    ]
    if not targets:
        return None
    return {
        "library": key, "topic": entry.path, "revision": entry.revision,
        "title": entry.title, "layer": entry.layer, "targets": targets,
        "aliases": list(entry.aliases), "keywords": list(entry.keywords),
    }
