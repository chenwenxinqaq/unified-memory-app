"""Update an existing personal CLI from the newly installed macOS bundle.

Run only on a desktop version increase. Never execute the old CLI, consult the
network, repair shims, or initialize a real library. All paths are local.
"""
import ctypes
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

# In a packaged app this script lives next to the signed framework.
FRAMEWORK = Path(__file__).resolve().parent / "framework"
if __name__ == "__main__":
    sys.path.insert(0, str(FRAMEWORK / "scripts"))

import cli_updater as updater
from package_release import CLI_FILES, CLI_STAMP, cli_fingerprint


# The first releases without a local integrity stamp can be identified by
# content, including file names. Unknown or modified builds need manual review.
LEGACY = {
    "0.1.37": (
        # Original v0.1.41 allowlist entry. Keep compatibility with that build.
        "dcfc345f6d790c1034bdfaad8a6f5eae7f8aa2880bd2b34fd547992bf786361e",
        # Public v0.1.37 CLI tarball (34 files), also reproduced from tag 639977e.
        "c93e0b3faa82fb9b60e20f3ad005389023b5a7ddeb6e1a74130f7b75970136fd",
    ),
    "0.1.38": ("dae4376bf1198d7ad0a1bf4b4f0e5e969c20941b0a52d9052b098acbbcb3be85",),
    "0.1.39": ("6d68f92bc804e5361c62fce9923156a322280f27357ccc5a7fd16be4f140125b",),
    "0.1.40": ("da54314be5aec28fcd96ea9f1fd2e659eaa2b63654ae2e926a5e13c7ecabe0f5",),
}


def target(home):
    """Prefer the user's actual launcher. Never follow a link out of their home."""
    for link in (home / ".local/bin/umem", home / "bin/umem"):
        if link.is_symlink():
            program = link.resolve(strict=True)
            if program.parts[-2:] != ("bin", "umem") or not program.is_relative_to(home):
                return None
            root = program.parent.parent
            return root if root != home else None
    root = home / ".local/opt/unified-memory-cli"
    return root if root.exists() or root.is_symlink() else None


def installed_version(root):
    version_file = root / "VERSION"
    if (not root.is_dir() or root.resolve() != root or root.stat().st_uid != os.getuid()
            or not updater.inspect_install_target(root)["can_replace"]
            or any((root / f).exists() for f in (".git", "MEMORY.md", "desktop"))
            or not version_file.is_file() or version_file.is_symlink() or version_file.stat().st_size > 64):
        raise ValueError("protected installation")
    version = version_file.read_text(encoding="utf-8").strip()
    if not updater.parse_version(version):
        raise ValueError("unknown installation version")
    return version


def unmodified(root, version):
    """A file added by the user is as important to preserve as a changed file."""
    stamp = root / CLI_STAMP
    if stamp.is_symlink():
        return False
    expected = LEGACY.get(version)
    if not expected and stamp.is_file() and stamp.stat().st_size <= 66:
        expected = (stamp.read_text(encoding="ascii").strip(),)
    if not expected:
        return False
    # Don't silently drop unreadable directories or follow a symlink.
    names = []
    directories = set()
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            if path.is_symlink() or path.stat().st_uid != os.getuid():
                return False
            if path.is_dir():
                if path.name.startswith("."):
                    return False
                if path.name != "__pycache__":
                    directories.add(path)
                pending.append(path)
                continue
            if not path.is_file():
                return False
            if path == stamp or path.name == ".DS_Store" or (
                path.parent.name == "__pycache__" and path.suffix == ".pyc"
            ):
                continue
            names.append(path.relative_to(root).as_posix())
    if not directories.issubset({parent for name in names for parent in (root / name).parents}):
        return False
    return cli_fingerprint(root, names) in expected


def exchange(root, candidate):
    # macOS <sys/stdio.h> RENAME_SWAP. Unlike two successive renames this
    # leaves a runnable CLI at the stable path even if the process is killed.
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(os.fsencode(root), os.fsencode(candidate), 0x00000002) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def sync_cli(home, framework, version):
    home = home.resolve(strict=True)
    root = target(home)
    if root is None:
        return {"status": "absent"}
    if not updater.parse_version(version) or updater.current_version(framework) != version:
        raise ValueError("desktop and framework versions disagree")
    try:
        old = installed_version(root)
    except ValueError:
        return {"status": "protected"}
    if not updater.is_newer_version(version, old):
        return {"status": "current" if old == version else "newer", "version": old}
    if not unmodified(root, old):
        return {"status": "protected", "version": old}
    digest = cli_fingerprint(framework)
    with tempfile.TemporaryDirectory(prefix=".umem-sync-", dir=root.parent) as tmp:
        candidate = Path(tmp) / "cli"
        for name in CLI_FILES:
            file = candidate / name
            file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(framework / name, file)
        if cli_fingerprint(candidate) != digest or not os.access(candidate / "bin/umem", os.X_OK):
            raise ValueError("incomplete CLI payload")
        (candidate / CLI_STAMP).write_text(digest + "\n", encoding="ascii")
        updater._verify_staged_cli(candidate, version, verify_manager=True)
        with updater._upgrade_lock(root):
            if target(home) != root:
                raise ValueError("CLI launcher changed during upgrade")
            latest = installed_version(root)
            if not updater.is_newer_version(version, latest):
                return {"status": "current" if latest == version else "newer", "version": latest}
            if latest != old or not unmodified(root, old):
                return {"status": "protected", "version": latest}
            exchange(root, candidate)
    return {"status": "updated", "from": old, "version": version}


if __name__ == "__main__":
    print(json.dumps(sync_cli(Path.home(), FRAMEWORK, sys.argv[1])))
