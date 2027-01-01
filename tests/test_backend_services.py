"""Regression boundaries for the packaged backend and legacy launchers."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))

import library_paths  # noqa: E402
from package_release import CLI_FILES, PUBLIC_FILES  # noqa: E402


class BackendServicesTests(unittest.TestCase):
    def test_legacy_helpers_resolve_to_their_owners(self):
        import memoryctl
        import unimem_engine
        from unimem.app import control, libraries
        from unimem.core import markdown, results
        from unimem.features.clients import enrollment, launchers, state, writers
        from unimem.interfaces import cli

        self.assertIs(memoryctl.main, cli.main)
        self.assertEqual(memoryctl.WRITING_POLICY, state.WRITING_POLICY)
        self.assertIs(memoryctl.connect_agent, control.connect_agent)
        self.assertIs(memoryctl.mount_add, libraries.mount_add)
        self.assertIs(memoryctl.session_mcp_connected, enrollment.session_mcp_connected)
        self.assertIs(memoryctl.render_shim, launchers.render_shim)
        self.assertIs(memoryctl.dsh_mcp_block, writers.dsh_mcp_block)
        self.assertIs(unimem_engine.split_sections, markdown.split_sections)
        self.assertIs(unimem_engine.compact_search_hit, results.compact_search_hit)

    def test_live_enrollment_does_not_import_the_cli_or_installer(self):
        script = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import session_access
from library_paths import global_state_dir
from unimem.features.clients.catalog import agent_specs, shim_path

home = Path.home()
restore = global_state_dir(home) / "restore" / "claude.json"
restore.parent.mkdir(parents=True)
restore.write_text('{"selection": ["mcp"]}')
config = agent_specs(home)["claude"]["mcp_path"]
config.parent.mkdir(parents=True, exist_ok=True)
entry = {"command": str(shim_path("umem-mcp", home)), "args": []}
config.write_text(json.dumps({"mcpServers": {"unified-memory": entry}}))
assert session_access.connected_sources(home) == ("claude",)
config.unlink()
assert not session_access.connected_sources(home)
print(json.dumps(sorted(sys.modules)))
"""
        with tempfile.TemporaryDirectory() as home:
            loaded = json.loads(subprocess.check_output(
                [sys.executable, "-B", "-c", script, str(CODE / "scripts")],
                cwd=home, text=True, timeout=10,
                env={"HOME": home, "USERPROFILE": home, "PATH": os.defpath, "PYTHONUTF8": "1"},
            ))
        self.assertNotIn("memoryctl", loaded)
        self.assertNotIn("unimem.app.control", loaded)
        self.assertNotIn("unimem.interfaces.cli", loaded)
        self.assertNotIn("unimem.features.clients.writers", loaded)
        self.assertNotIn("unimem.features.clients.state", loaded)
        self.assertNotIn("unimem.features.clients.inspection", loaded)

    def test_release_contains_every_package_module_and_keeps_legacy_scope_paths_flat(self):
        legacy = json.loads((CODE / "scripts/runtime_scope.json").read_text(encoding="utf-8"))
        self.assertTrue(all(re.fullmatch(r"(mcp|manager|scripts)/[a-z0-9_]+\.py", f) for f in legacy))
        modules = library_paths.package_runtime_files(CODE)
        source = {p.relative_to(CODE).as_posix() for p in (CODE / "scripts/unimem").rglob("*.py")}
        self.assertEqual(set(modules), source)
        for files in (PUBLIC_FILES, CLI_FILES):
            self.assertTrue(set(legacy).issubset(files))
            self.assertTrue(source.issubset(files))
            self.assertIn("scripts/runtime_packages.json", files)
            self.assertIn("scripts/runtime_scope.json", files)
        library_paths.verify_scope_runtime(CODE)

    def test_candidate_cannot_drop_a_module_or_redirect_the_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            scripts = root / "scripts"
            scripts.mkdir()
            shutil.copyfile(CODE / "scripts/runtime_scope.json", scripts / "runtime_scope.json")
            manifest = scripts / "runtime_packages.json"
            modules = list(library_paths.package_runtime_files(CODE))
            for invalid in (modules[:-1], modules + ["scripts/unimem/../other.py"],
                            modules + ["scripts/unimem/.private.py"], modules + [modules[0]]):
                with self.subTest(last=invalid[-1]):
                    manifest.write_text(json.dumps(invalid), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "清单"):
                        library_paths.verify_scope_runtime(root)
            manifest.unlink()
            manifest.symlink_to(CODE / "scripts/runtime_packages.json")
            with self.assertRaisesRegex(ValueError, "清单"):
                library_paths.package_runtime_files(root)


if __name__ == "__main__":
    unittest.main()
