"""Review only conflict pairs readable under the active mount and environment."""

from difflib import unified_diff

from library_actions import conflict_preview
import sync_git

SCOPE_CONTRACT_VERSION = 1


def conflict_state(key, library):
    pairs = []
    skipped = 0
    for path in sync_git.find_conflict_files(library.root):
        pair = conflict_preview(library, path)
        if not pair:
            # Do not disclose even the filename of a filtered pair.
            skipped += 1
            continue
        original, local, remote, revision = pair
        moved = original != sync_git.original_path_for_conflict(path)
        pairs.append({
            "path": path, "original": original, "local": local, "remote": remote,
            "diff": list(unified_diff(local.splitlines(), remote.splitlines(),
                                      fromfile="local", tofile="remote", lineterm="")),
            "moved": moved, "revision": revision if not library.is_readonly else "",
            "can_replace": not (library.is_readonly or moved),
        })
    return {"key": key, "label": library.label, "pairs": pairs, "skipped": skipped, "readonly": library.is_readonly}
