"""A desktop upgrade may update a clean user CLI, never a checkout or unrelated directory."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CODE / "desktop"), str(CODE / "scripts")]

import sync_cli
from package_release import CLI_FILES, CLI_STAMP, cli_fingerprint


def install(root, version):
    for name in CLI_FILES:
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(CODE / name, dest)
    (root / "VERSION").write_text(version + "\n")
    (root / CLI_STAMP).write_text(cli_fingerprint(root) + "\n")


class DesktopCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.cli = self.home / ".local/opt/unified-memory-cli"
        self.version = (CODE / "VERSION").read_text().strip()

    def sync(self):
        return sync_cli.sync_cli(self.home, CODE, self.version)

    def test_absent_is_not_installed(self):
        self.assertEqual(self.sync(), {"status": "absent"})
        self.assertEqual(list(self.home.iterdir()), [])

    def test_linked_installation_only_within_home(self):
        location = self.home / "Apps/cli"
        install(location, self.version)
        link = self.home / ".local/bin/umem"
        link.parent.mkdir(parents=True)
        link.symlink_to("../../Apps/cli/bin/umem")
        self.assertEqual(self.sync()["status"], "current")
        link.unlink()
        link.symlink_to(CODE / "bin/umem")
        self.assertEqual(self.sync()["status"], "absent")

    def test_no_downgrade_or_reinstall(self):
        install(self.cli, "99.0.0")
        with patch.object(sync_cli, "exchange") as replace:
            self.assertEqual(self.sync()["status"], "newer")
            (self.cli / "VERSION").write_text(self.version)
            self.assertEqual(self.sync()["status"], "current")
            replace.assert_not_called()

    def test_legacy_fingerprints_are_collections_of_exact_digests(self):
        for version, digests in sync_cli.LEGACY.items():
            with self.subTest(version=version):
                self.assertIsInstance(digests, tuple)
                self.assertTrue(digests)
                for digest in digests:
                    self.assertRegex(digest, r"^[0-9a-f]{64}\Z")

    def test_unstamped_legacy_cli_accepts_only_known_contents_for_its_version(self):
        install(self.cli, "0.1.37")
        # These releases predate stamps. Never use a self-supplied stamp for them.
        self.assertFalse(sync_cli.unmodified(self.cli, "0.1.37"))
        (self.cli / CLI_STAMP).unlink()
        for digest in (
            "dcfc345f6d790c1034bdfaad8a6f5eae7f8aa2880bd2b34fd547992bf786361e",
            "c93e0b3faa82fb9b60e20f3ad005389023b5a7ddeb6e1a74130f7b75970136fd",
        ):
            with patch.object(sync_cli, "cli_fingerprint", return_value=digest):
                self.assertTrue(sync_cli.unmodified(self.cli, "0.1.37"))
                self.assertFalse(sync_cli.unmodified(self.cli, "0.1.39"))
        self.assertFalse(sync_cli.unmodified(self.cli, "0.1.37"))

    def test_public_legacy_cli_rechecked_under_lock_before_exchange(self):
        install(self.cli, "0.1.37")
        (self.cli / CLI_STAMP).unlink()
        public = "c93e0b3faa82fb9b60e20f3ad005389023b5a7ddeb6e1a74130f7b75970136fd"
        for recheck, status in ((public, "updated"), ("0" * 64, "protected")):
            fingerprints = iter([public, recheck])

            def digest(root, *args):
                return next(fingerprints) if root == self.cli else cli_fingerprint(root, *args)

            with self.subTest(status=status), patch.object(sync_cli, "cli_fingerprint", side_effect=digest), \
                    patch.object(sync_cli.updater, "_verify_staged_cli"), patch.object(sync_cli, "exchange") as swap:
                self.assertEqual(self.sync()["status"], status)
                self.assertEqual(list(fingerprints), [])
                self.assertEqual(swap.call_count, int(status == "updated"))

    def test_modified_unrecognized_or_source_trees_survive(self):
        install(self.cli, "0.0.1")
        with patch.object(sync_cli, "exchange") as replace:
            for name in (".git", "MEMORY.md", "unmanaged.txt"):
                file = self.cli / name
                file.write_text("local data")
                self.assertEqual(self.sync()["status"], "protected")
                self.assertEqual(file.read_text(), "local data")
                file.unlink()
            extra = self.cli / "extra"
            extra.symlink_to(self.home, target_is_directory=True)
            self.assertEqual(self.sync()["status"], "protected")
            extra.unlink()
            (self.cli / "scripts/memoryctl.py").write_text("local edit")
            self.assertEqual(self.sync()["status"], "protected")
            (self.cli / CLI_STAMP).unlink()
            self.assertEqual(self.sync()["status"], "protected")
            replace.assert_not_called()

    def test_rechecks_target_and_files_under_lock(self):
        install(self.cli, "0.0.1")
        def edit(*args, **kw):
            (self.cli / "note.txt").write_text("concurrent")
        with patch.object(sync_cli.updater, "_verify_staged_cli", side_effect=edit), \
                patch.object(sync_cli, "exchange") as replace:
            self.assertEqual(self.sync()["status"], "protected")
            replace.assert_not_called()
            self.assertEqual((self.cli / "note.txt").read_text(), "concurrent")

    def test_concurrent_newer_upgrade_wins(self):
        install(self.cli, "0.0.1")
        with patch.object(sync_cli.updater, "_verify_staged_cli",
                          side_effect=lambda *a, **k: install(self.cli, "99.0.0")), \
                patch.object(sync_cli, "exchange") as replace:
            self.assertEqual(self.sync()["status"], "newer")
            replace.assert_not_called()

    def test_failed_probe_or_swap_does_not_modify_existing_install(self):
        install(self.cli, "0.0.1")
        before = cli_fingerprint(self.cli)
        with self.assertRaisesRegex(ValueError, "disagree"):
            sync_cli.sync_cli(self.home, CODE, "88.0.0")
        with patch.object(sync_cli.updater, "_verify_staged_cli", side_effect=ValueError("mismatch")), \
                self.assertRaisesRegex(ValueError, "mismatch"):
            self.sync()
        with patch.object(sync_cli.updater, "_verify_staged_cli"), \
                patch.object(sync_cli, "exchange", side_effect=OSError("swap failed")), \
                self.assertRaisesRegex(OSError, "swap failed"):
            self.sync()
        self.assertEqual(cli_fingerprint(self.cli), before)
        self.assertFalse(list(self.cli.parent.glob(".umem-sync-*")))

    @unittest.skipUnless(sys.platform == "darwin", "requires atomic macOS rename swap")
    def test_real_upgrade_refreshes_only_cli_from_framework(self):
        install(self.cli, "0.0.1")
        link = self.home / ".local/bin/umem"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.cli / "bin/umem")
        (self.cli / ".DS_Store").touch()
        result = self.sync()
        self.assertEqual(result, {"status": "updated", "from": "0.0.1", "version": self.version})
        self.assertEqual(link.resolve(), self.cli / "bin/umem")
        self.assertEqual(cli_fingerprint(self.cli), cli_fingerprint(CODE))
        self.assertTrue(sync_cli.unmodified(self.cli, self.version))
        self.assertEqual(self.sync()["status"], "current")
        self.assertFalse((self.home / "Library").exists())


if __name__ == "__main__":
    unittest.main()
