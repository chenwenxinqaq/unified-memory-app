"""Gemini CLI integration safety checks using only synthetic, isolated homes."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CODE = Path(__file__).resolve().parent.parent
START = "<!-- unified-memory:managed:start -->"
END = "<!-- unified-memory:managed:end -->"
OWNER = "<!-- unified-memory:client:gemini -->"
EVENTS = ("SessionStart", "BeforeAgent", "AfterTool", "AfterAgent")


class GeminiIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="umem-gemini-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.library = self.base / "private library"
        self.state = self.base / "state"
        self.config = self.base / "config"
        self.gemini_dir = self.home / ".gemini"
        self.settings = self.gemini_dir / "settings.json"
        self.instructions = self.gemini_dir / "GEMINI.md"
        self.skills = self.gemini_dir / "skills"
        self.restore = self.state / "global/restore/gemini.json"
        self.cli("init")

    def environment(self):
        env = dict(os.environ)
        for key in (
            "UNIFIED_MEMORY_ROOT",
            "UNIFIED_MEMORY_STATE_DIR",
            "UNIFIED_MEMORY_CONFIG_DIR",
            "UNIFIED_MEMORY_GIT_HOME",
            "XDG_CONFIG_HOME",
            "XDG_STATE_HOME",
            "CLAUDE_DESKTOP_CONFIG",
            "CLAUDE_CONFIG_DIR",
            "CODEX_HOME",
            "DSH_HOME",
            "GEMINI_CLI_HOME",
        ):
            env.pop(key, None)
        env.update(
            {
                "HOME": str(self.home),
                "DSH_HOME": str(self.home / ".dsh"),
                "UNIFIED_MEMORY_ROOT": str(self.library),
                "UNIFIED_MEMORY_STATE_DIR": str(self.state),
                "UNIFIED_MEMORY_CONFIG_DIR": str(self.config),
                "UNIFIED_MEMORY_DISABLE_APP_FALLBACK": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "GCM_INTERACTIVE": "never",
                "PATH": os.pathsep.join((str(Path(sys.executable).parent), "/usr/bin", "/bin")),
            }
        )
        return env

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CODE / "scripts/memoryctl.py"), *args],
            env=self.environment(),
            cwd=self.home,
            text=True,
            capture_output=True,
            timeout=20,
        )

    def cli(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def agent(self, client="gemini"):
        return next(item for item in self.cli("agent", "list")["agents"] if item["id"] == client)

    def write_settings(self, data):
        self.gemini_dir.mkdir(exist_ok=True)
        self.settings.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def snapshot(*roots):
        """Compare bytes, symlink destinations and directory membership without following links."""
        result = {}
        for number, root in enumerate(roots):
            if not root.exists() and not root.is_symlink():
                result[(number, ".")] = ("absent",)
                continue
            for path in [root, *sorted(root.rglob("*"))]:
                key = (number, path.relative_to(root).as_posix())
                if path.is_symlink():
                    result[key] = ("link", os.readlink(path))
                elif path.is_file():
                    result[key] = ("file", sha256(path.read_bytes()).hexdigest())
                elif path.is_dir():
                    result[key] = ("dir",)
        return result

    def assert_preflight_preserves_home_and_library(self):
        before = self.snapshot(self.home, self.library)
        result = self.run_cli("connect", "gemini")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.snapshot(self.home, self.library), before)
        self.assertFalse(self.restore.exists())

    def fail_connect_write(self, path):
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(CODE / 'scripts')!r})\n"
            "import memoryctl\n"
            "from unimem.features.clients import gemini\n"
            "original_write = gemini.atomic_write\n"
            "def failing_write(path, text):\n"
            f"    if path.resolve() == memoryctl.Path({str(path)!r}).resolve():\n"
            "        raise OSError('synthetic client write failure')\n"
            "    return original_write(path, text)\n"
            "gemini.atomic_write = failing_write\n"
            "memoryctl.connect_agent('gemini', memoryctl.agent_specs()['gemini'], replace_existing=True)\n"
        )
        return subprocess.run(
            [sys.executable, "-c", script],
            env=self.environment(),
            cwd=self.home,
            text=True,
            capture_output=True,
            timeout=20,
        )

    def fail_disconnect_move(self, source_path):
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(CODE / 'scripts')!r})\n"
            "import memoryctl\n"
            "original_move = memoryctl.shutil.move\n"
            "def failing_move(source, destination, *args, **kwargs):\n"
            f"    if memoryctl.Path(source).resolve() == memoryctl.Path({str(source_path)!r}).resolve():\n"
            "        raise OSError('synthetic restore move failure')\n"
            "    return original_move(source, destination, *args, **kwargs)\n"
            "memoryctl.shutil.move = failing_move\n"
            "memoryctl.disconnect_agent('gemini', memoryctl.agent_specs()['gemini'])\n"
        )
        return subprocess.run(
            [sys.executable, "-c", script],
            env=self.environment(),
            cwd=self.home,
            text=True,
            capture_output=True,
            timeout=20,
        )

    def fail_disconnect_write(self, path):
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(CODE / 'scripts')!r})\n"
            "import memoryctl\n"
            "from unimem.features.clients import gemini\n"
            "original_write = gemini.atomic_write\n"
            "def failing_write(path, text):\n"
            f"    if path.resolve() == memoryctl.Path({str(path)!r}).resolve():\n"
            "        raise OSError('synthetic disconnect write failure')\n"
            "    return original_write(path, text)\n"
            "gemini.atomic_write = failing_write\n"
            "memoryctl.disconnect_agent('gemini', memoryctl.agent_specs()['gemini'])\n"
        )
        return subprocess.run(
            [sys.executable, "-c", script],
            env=self.environment(),
            cwd=self.home,
            text=True,
            capture_output=True,
            timeout=20,
        )

    def add_hub_skill(self, name="sample"):
        directory = self.library / "skills" / name
        directory.mkdir()
        (directory / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: synthetic shared skill\n---\n\n# Shared skill\n",
            encoding="utf-8",
        )
        return directory

    def test_connect_is_idempotent_and_disconnect_removes_created_files(self):
        library_before = self.snapshot(self.library)
        self.assertFalse(self.agent()["detected"])
        self.cli("connect", "gemini", "--preset", "full")
        info = self.agent()
        self.assertEqual(info["name"], "Gemini CLI")
        self.assertEqual(info["state"], "managed", info)
        self.assertEqual(set(info["components"]), {"instructions", "mcp", "skill", "hooks"})

        data = json.loads(self.settings.read_text(encoding="utf-8"))
        entry = data["mcpServers"]["unified-memory"]
        self.assertEqual(entry["env"]["UNIFIED_MEMORY_CLIENT"], "Gemini CLI")
        self.assertEqual(entry["args"], ["--memory-root", str(self.library)])
        self.assertTrue(Path(entry["command"]).is_file())
        self.assertNotIn("trust", entry)
        self.assertNotIn("unified_memory", data["mcpServers"])
        self.assertEqual(set(data["hooks"]), set(EVENTS))
        for event in EVENTS:
            groups = data["hooks"][event]
            self.assertEqual(len(groups), 1)
            self.assertEqual(len(groups[0]["hooks"]), 1)
            hook = groups[0]["hooks"][0]
            self.assertEqual(hook["type"], "command")
            self.assertEqual(hook["timeout"], 10000)
            self.assertEqual(hook["name"], "unified-memory-" + event)
            self.assertIn("--client gemini", hook["command"])
            self.assertIn(event, hook["command"])

        text = self.instructions.read_text(encoding="utf-8")
        self.assertIn(OWNER, text)
        self.assertIn(str(self.library), text)
        self.assertEqual((text.count(START), text.count(END)), (1, 1))
        self.assertTrue((self.skills / "unified-memory").is_symlink())
        self.assertTrue((self.skills / "unified-memory").samefile(self.library / "skills/unified-memory"))
        self.assertEqual(self.restore.stat().st_mode & 0o777, 0o600)

        connected = self.snapshot(self.home)
        self.cli("connect", "gemini")
        self.assertEqual(self.snapshot(self.home), connected)
        self.cli("disconnect", "gemini")
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.instructions.exists())
        self.assertFalse((self.skills / "unified-memory").is_symlink())
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.snapshot(self.library), library_before)

    def test_existing_settings_and_instructions_are_restored_byte_for_byte(self):
        foreign = {"hooks": [{"type": "command", "command": "/bin/user-hook", "timeout": 1234}]}
        old_entry = {
            "command": "/bin/previous-mcp",
            "args": ["--previous"],
            "env": {"USER_SETTING": "keep"},
            "trust": False,
        }
        original = {
            "ui": {"theme": "user-theme"},
            "mcpServers": {"foreign": {"command": "/bin/foreign"}, "unified-memory": old_entry},
            "hooks": {"AfterAgent": [foreign], "BeforeTool": [foreign], "SessionStart": []},
            "hooksConfig": {"enabled": False},
            "skills": {"enabled": False},
            "security": {"folderTrust": {"enabled": False}},
        }
        self.gemini_dir.mkdir()
        original_settings = ("\ufeff" + json.dumps(original, indent=4) + "\r\n\r\n").encode("utf-8")
        original_instructions = b"\xef\xbb\xbf# User instructions\r\n\r\nKeep every byte.\r\n\r\n"
        self.settings.write_bytes(original_settings)
        self.instructions.write_bytes(original_instructions)
        self.cli("connect", "gemini", "--replace-existing", "--preset", "full")
        connected = json.loads(self.settings.read_text(encoding="utf-8").lstrip("\ufeff"))
        self.assertEqual(connected["mcpServers"]["foreign"], original["mcpServers"]["foreign"])
        self.assertEqual(connected["mcpServers"]["unified-memory"]["trust"], False)
        self.assertEqual(connected["mcpServers"]["unified-memory"]["env"]["USER_SETTING"], "keep")
        self.assertEqual(connected["hooks"]["AfterAgent"][0], foreign)
        self.assertEqual(connected["hooks"]["BeforeTool"], [foreign])
        for key in ("ui", "hooksConfig", "skills", "security"):
            self.assertEqual(connected[key], original[key])
        self.cli("connect", "gemini")
        self.cli("disconnect", "gemini")
        self.assertEqual(self.settings.read_bytes(), original_settings)
        self.assertEqual(self.instructions.read_bytes(), original_instructions)

    def test_empty_and_bom_settings_restore_exactly(self):
        self.gemini_dir.mkdir()
        for original in (b"", b" \r\n\t", b"\xef\xbb\xbf{}", b"\xef\xbb\xbf \r\n"):
            with self.subTest(original=original):
                self.settings.write_bytes(original)
                self.cli("connect", "gemini")
                self.cli("disconnect", "gemini")
                self.assertEqual(self.settings.read_bytes(), original)
                self.assertFalse(self.instructions.exists())

    def test_original_managed_and_foreign_hooks_keep_their_group_on_disconnect(self):
        # Obtain an actual managed command for this isolated home, then use it
        # as a pre-existing user configuration in a fresh connection.
        self.cli("connect", "gemini", "--preset", "full")
        seed = json.loads(self.settings.read_text(encoding="utf-8"))
        managed = seed["hooks"]["AfterTool"][0]["hooks"][0]
        self.cli("disconnect", "gemini")
        group = {
            "matcher": "mcp_.*",
            "sequential": True,
            "hooks": [
                {"type": "command", "name": "foreign-before", "command": "/bin/user-before"},
                managed,
                {"type": "command", "name": "foreign-after", "command": "/bin/user-after"},
            ],
        }
        original = {"keep": True, "hooks": {"AfterTool": [group]}}
        original_bytes = ("\ufeff" + json.dumps(original, indent=4) + "\r\n\r\n").encode("utf-8")
        self.settings.write_bytes(original_bytes)
        self.cli("connect", "gemini", "--preset", "full")
        self.cli("disconnect", "gemini")
        self.assertEqual(self.settings.read_bytes(), original_bytes)
        self.assertFalse(self.restore.exists())

        self.cli("connect", "gemini")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["laterUserSetting"] = {"preserve": True}
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        self.cli("disconnect", "gemini")
        disconnected = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(disconnected["laterUserSetting"], {"preserve": True})
        self.assertEqual(disconnected["hooks"]["AfterTool"], [group])
        self.assertEqual(disconnected["keep"], True)
        self.assertFalse(self.restore.exists())

    def test_user_additions_outside_managed_content_survive_disconnect(self):
        self.write_settings({"ui": {"theme": "original"}})
        self.instructions.write_text("# Original instruction\n\n", encoding="utf-8")
        self.cli("connect", "gemini", "--preset", "full")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["customAfterConnect"] = {"keep": True}
        data["mcpServers"]["later"] = {"command": "/bin/later"}
        foreign = {"hooks": [{"type": "command", "command": "/bin/after-connect"}]}
        data["hooks"]["AfterAgent"].append(foreign)
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        self.instructions.write_text(
            self.instructions.read_text(encoding="utf-8") + "\n# Added while connected\nPreserve this.\n",
            encoding="utf-8",
        )
        self.cli("disconnect", "gemini")
        disconnected = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(disconnected["ui"], {"theme": "original"})
        self.assertEqual(disconnected["customAfterConnect"], {"keep": True})
        self.assertEqual(disconnected["mcpServers"], {"later": {"command": "/bin/later"}})
        self.assertEqual(disconnected["hooks"]["AfterAgent"], [foreign])
        text = self.instructions.read_text(encoding="utf-8")
        self.assertIn("# Original instruction", text)
        self.assertIn("# Added while connected\nPreserve this.", text)
        self.assertNotIn(START, text)

    def test_user_additions_survive_multiple_reconnects_before_disconnect(self):
        self.write_settings({"ui": {"theme": "original"}})
        original_md = "# Original user context\n\n"
        self.instructions.write_text(original_md, encoding="utf-8")
        self.cli("connect", "gemini", "--preset", "full")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["ui"]["theme"] = "user-edited-theme"
        data["userAfterConnect"] = {"keep": True}
        data["mcpServers"]["user-added"] = {"command": "/bin/user-added-server"}
        foreign_hook = {"hooks": [{"type": "command", "command": "/bin/user-added-hook"}]}
        data["hooks"]["AfterAgent"].append(foreign_hook)
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        prefix = "# Prefix added while connected\n\n"
        suffix = "\n# Suffix added while connected\nPreserve this.\n"
        self.instructions.write_text(
            prefix + self.instructions.read_text(encoding="utf-8") + suffix, encoding="utf-8"
        )
        library_before = self.snapshot(self.library)
        for _ in range(3):
            self.cli("connect", "gemini")
        self.cli("disconnect", "gemini")
        disconnected = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(disconnected["ui"], {"theme": "user-edited-theme"})
        self.assertEqual(disconnected["userAfterConnect"], {"keep": True})
        self.assertEqual(disconnected["mcpServers"], {"user-added": {"command": "/bin/user-added-server"}})
        self.assertEqual(disconnected["hooks"]["AfterAgent"], [foreign_hook])
        self.assertEqual(self.instructions.read_text(encoding="utf-8"), prefix + original_md + suffix)
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.snapshot(self.library), library_before)

    def test_legacy_managed_block_and_external_edits_survive_multiple_reconnects(self):
        self.write_settings({"keep": "original"})
        legacy = START + "\n## Legacy integration\nPreserve this original managed block.\n" + END
        original_md = "# Original prefix\n\n" + legacy + "\n\n# Original suffix\n"
        self.instructions.write_text(original_md, encoding="utf-8")
        self.cli("connect", "gemini")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["userAfterConnect"] = {"keep": "later value"}
        data["mcpServers"]["user-added"] = {"command": "/bin/user-added-server"}
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        prefix = "# New user prefix\n\n"
        suffix = "\n# New user suffix\nKeep this added paragraph.\n"
        self.instructions.write_text(
            prefix + self.instructions.read_text(encoding="utf-8") + suffix, encoding="utf-8"
        )
        library_before = self.snapshot(self.library)
        for _ in range(3):
            self.cli("connect", "gemini")
        self.cli("disconnect", "gemini")
        disconnected = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(disconnected["keep"], "original")
        self.assertEqual(disconnected["userAfterConnect"], {"keep": "later value"})
        self.assertEqual(disconnected["mcpServers"], {"user-added": {"command": "/bin/user-added-server"}})
        self.assertEqual(self.instructions.read_text(encoding="utf-8"), prefix + original_md + suffix)
        self.assertNotIn(OWNER, self.instructions.read_text(encoding="utf-8"))
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.snapshot(self.library), library_before)

    def test_custom_context_filenames_are_respected(self):
        cases = (
            ("TEAM.md", "TEAM.md"),
            (["TEAM.md"], "TEAM.md"),
            (["TEAM.md", "GEMINI.md"], "GEMINI.md"),
            (["FIRST.md", "SECOND.md"], "FIRST.md"),
        )
        for filenames, expected_name in cases:
            with self.subTest(filenames=filenames):
                self.write_settings({"context": {"fileName": filenames}, "keep": True})
                before_settings = self.settings.read_bytes()
                chosen = self.gemini_dir / expected_name
                chosen.write_bytes(b"# Chosen user context\n\n")
                before_chosen = chosen.read_bytes()
                self.cli("connect", "gemini")
                self.assertEqual(Path(self.agent()["components"]["instructions"]["path"]), chosen)
                self.assertIn(OWNER, chosen.read_text(encoding="utf-8"))
                self.assertEqual(
                    json.loads(self.settings.read_text(encoding="utf-8"))["context"]["fileName"], filenames
                )
                self.cli("disconnect", "gemini")
                self.assertEqual(self.settings.read_bytes(), before_settings)
                self.assertEqual(chosen.read_bytes(), before_chosen)

    def test_unsafe_context_filenames_are_rejected_before_writes(self):
        self.gemini_dir.mkdir()
        self.instructions.write_text("# Keep user instructions\n", encoding="utf-8")
        for filenames in ("../outside.md", "/tmp/outside.md", "nested/CONTEXT.md", "nested\\CONTEXT.md", []):
            with self.subTest(filenames=filenames):
                self.write_settings({"context": {"fileName": filenames}})
                self.assert_preflight_preserves_home_and_library()

    def test_invalid_settings_and_hook_shapes_are_rejected_before_writes(self):
        self.gemini_dir.mkdir()
        self.instructions.write_text("# Keep user instructions\n", encoding="utf-8")
        invalid = (
            b"{broken-json",
            b"[]",
            b'{"mcpServers": []}',
            b'{"hooks": []}',
            b'{"hooks": {"SessionStart": {}}}',
            b'{"hooks": {"AfterAgent": [{"hooks": "not-a-list"}]}}',
            b'{"hooks": {"AfterTool": [false]}}',
        )
        for raw in invalid:
            with self.subTest(raw=raw):
                self.settings.write_bytes(raw)
                self.assert_preflight_preserves_home_and_library()

    def test_unbalanced_instruction_markers_are_rejected_before_writes(self):
        self.write_settings({"keep": True})
        for text in (START + "\nUser text\n", END + "\n", START + "\n" + START + "\n" + END):
            with self.subTest(text=text):
                self.instructions.write_text(text, encoding="utf-8")
                self.assert_preflight_preserves_home_and_library()

    def test_instruction_symlink_is_rejected_without_touching_target(self):
        self.write_settings({"keep": True})
        target = self.home / "original instructions.md"
        target.write_text("# Keep symlink target\n", encoding="utf-8")
        self.instructions.symlink_to(target)
        self.assert_preflight_preserves_home_and_library()
        self.assertTrue(self.instructions.is_symlink())

    def test_settings_symlink_survives_connect_and_disconnect(self):
        self.gemini_dir.mkdir()
        target = self.home / "settings target.json"
        original = b'{\n  "ui": {"theme": "linked"},\n  "keep": true\n}\n\n'
        target.write_bytes(original)
        target.chmod(0o600)
        self.settings.symlink_to(target)
        old_link = os.readlink(self.settings)
        self.cli("connect", "gemini")
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(os.readlink(self.settings), old_link)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertIn("unified-memory", json.loads(target.read_text(encoding="utf-8"))["mcpServers"])
        self.cli("disconnect", "gemini")
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(os.readlink(self.settings), old_link)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_context_filename_cannot_alias_settings_json(self):
        self.write_settings({"context": {"fileName": "settings.json"}, "keep": True})
        self.assert_preflight_preserves_home_and_library()

    def test_context_filename_cannot_alias_settings_json_by_case(self):
        self.write_settings({"context": {"fileName": "SETTINGS.JSON"}, "keep": True})
        self.assert_preflight_preserves_home_and_library()

    def test_context_filename_cannot_be_a_hardlink_to_settings_json(self):
        self.write_settings({"context": {"fileName": "CONTEXT.md"}, "keep": True})
        alias = self.gemini_dir / "CONTEXT.md"
        os.link(self.settings, alias)
        self.assertTrue(alias.samefile(self.settings))
        self.assert_preflight_preserves_home_and_library()
        self.assertTrue(alias.samefile(self.settings))

    def test_settings_symlink_into_the_private_library_is_rejected(self):
        self.gemini_dir.mkdir()
        target = self.library / "user-managed/gemini-settings.json"
        target.write_text('{"keep": true}\n', encoding="utf-8")
        self.settings.symlink_to(target)
        self.instructions.write_text("# Keep user instructions\n", encoding="utf-8")
        self.assert_preflight_preserves_home_and_library()
        self.assertEqual(target.read_text(encoding="utf-8"), '{"keep": true}\n')

    def test_settings_symlink_cannot_modify_internal_state_or_configuration(self):
        self.gemini_dir.mkdir()
        self.instructions.write_text("# Keep user instructions\n", encoding="utf-8")
        for target in (self.state / "global/internal.json", self.config / "internal.json"):
            with self.subTest(target=target.parent.name):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'{\n  "keepInternalData": true\n}\n')
                target_before = self.snapshot(target)
                self.settings.symlink_to(target)
                self.assert_preflight_preserves_home_and_library()
                self.assertEqual(self.snapshot(target), target_before)
                self.assertTrue(self.settings.is_symlink())
                self.settings.unlink()

    def test_gemini_home_symlink_is_rejected_without_touching_its_target(self):
        target = self.home / "other gemini home"
        target.mkdir()
        (target / "settings.json").write_text('{"keep": true}\n', encoding="utf-8")
        (target / "GEMINI.md").write_text("# Keep user instructions\n", encoding="utf-8")
        self.gemini_dir.symlink_to(target, target_is_directory=True)
        self.assert_preflight_preserves_home_and_library()

    def test_settings_symlink_cannot_modify_antigravity_plugin_configuration(self):
        self.cli("connect", "antigravity")
        target = self.gemini_dir / "config/mcp_config.json"
        target_before = target.read_bytes()
        self.settings.symlink_to(target)
        self.assert_preflight_preserves_home_and_library()
        self.assertEqual(target.read_bytes(), target_before)
        self.assertEqual(self.agent("antigravity")["state"], "managed")

    def test_settings_symlink_cannot_modify_cursor_configuration(self):
        self.cli("connect", "cursor")
        self.gemini_dir.mkdir()
        target = self.home / ".cursor/mcp.json"
        target_before = target.read_bytes()
        self.settings.symlink_to(target)
        self.assert_preflight_preserves_home_and_library()
        self.assertEqual(target.read_bytes(), target_before)
        self.assertEqual(self.agent("cursor")["state"], "managed")

    def test_settings_symlink_cannot_modify_top_level_claude_configuration(self):
        self.cli("connect", "claude")
        self.gemini_dir.mkdir()
        target = self.home / ".claude.json"
        target_before = target.read_bytes()
        self.settings.symlink_to(target)
        self.assert_preflight_preserves_home_and_library()
        self.assertEqual(target.read_bytes(), target_before)
        self.assertEqual(self.agent("claude")["state"], "managed")

    def test_settings_hardlink_cannot_alias_top_level_claude_configuration(self):
        self.cli("connect", "claude")
        self.gemini_dir.mkdir()
        target = self.home / ".claude.json"
        target_before = target.read_bytes()
        os.link(target, self.settings)
        self.assertTrue(self.settings.samefile(target))
        self.assert_preflight_preserves_home_and_library()
        self.assertEqual(target.read_bytes(), target_before)
        self.assertTrue(self.settings.samefile(target))
        self.assertEqual(self.agent("claude")["state"], "managed")

    def test_skill_root_symlinks_are_rejected_without_mutating_either_directory(self):
        self.write_settings({"keep": True})
        self.instructions.write_text("# Keep user instructions\n", encoding="utf-8")
        other = self.home / "other skills"
        other.mkdir()
        (other / "user-file.txt").write_text("Never move this directory.", encoding="utf-8")
        for target in (other, self.library / "skills"):
            with self.subTest(target=target.name):
                self.skills.symlink_to(target, target_is_directory=True)
                self.assert_preflight_preserves_home_and_library()
                self.skills.unlink()

    def test_existing_skill_backup_collision_preserves_current_and_historic_copies(self):
        self.write_settings({"keep": True})
        self.instructions.write_text("# Keep user instructions\n", encoding="utf-8")
        current = self.skills / "unified-memory"
        current.mkdir(parents=True)
        (current / "SKILL.md").write_text("# Current standalone copy\n", encoding="utf-8")
        previous = self.state / "global/skill-backups/gemini/unified-memory"
        previous.mkdir(parents=True)
        (previous / "SKILL.md").write_text("# Historic backup\n", encoding="utf-8")
        backup_before = self.snapshot(previous)
        self.assert_preflight_preserves_home_and_library()
        self.assertEqual(self.snapshot(previous), backup_before)

    def test_standalone_skills_and_previous_symlinks_are_restored(self):
        self.write_settings({"keep": True})
        standalone = self.skills / "unified-memory"
        standalone.mkdir(parents=True)
        (standalone / "SKILL.md").write_text("# Standalone user skill\n", encoding="utf-8")
        standalone_before = self.snapshot(standalone)
        hub_skill = self.library / "skills/sample"
        hub_skill.mkdir()
        (hub_skill / "SKILL.md").write_text(
            "---\nname: sample\ndescription: synthetic shared skill\n---\n\n# Shared skill\n", encoding="utf-8"
        )
        previous_target = self.home / "previous sample skill"
        previous_target.mkdir()
        (previous_target / "SKILL.md").write_text("# Previous linked skill\n", encoding="utf-8")
        sample_link = self.skills / "sample"
        sample_link.symlink_to(previous_target, target_is_directory=True)
        previous_link = os.readlink(sample_link)
        library_before = self.snapshot(self.library)
        self.cli("connect", "gemini")
        self.assertTrue(standalone.is_symlink())
        self.assertTrue(sample_link.samefile(hub_skill))
        self.cli("disconnect", "gemini")
        self.assertFalse(standalone.is_symlink())
        self.assertEqual(self.snapshot(standalone), standalone_before)
        self.assertTrue(sample_link.is_symlink())
        self.assertEqual(os.readlink(sample_link), previous_link)
        self.assertEqual(self.snapshot(self.library), library_before)

    def test_backed_up_standalone_skill_is_restored_when_hub_source_disappears(self):
        hub_skill = self.add_hub_skill()
        standalone = self.skills / "sample"
        standalone.mkdir(parents=True)
        (standalone / "SKILL.md").write_text("# Original standalone skill\n", encoding="utf-8")
        (standalone / "asset.txt").write_text("Preserve this original resource.", encoding="utf-8")
        standalone_before = self.snapshot(standalone)
        self.cli("connect", "gemini")
        backup = self.state / "global/skill-backups/gemini/sample"
        self.assertTrue(backup.is_dir())
        self.assertTrue(standalone.samefile(hub_skill))

        moved_source = self.base / "moved hub source"
        hub_skill.rename(moved_source)
        self.assertTrue(standalone.is_symlink())
        self.assertFalse(standalone.exists())
        source_before = self.snapshot(self.library, moved_source)
        self.cli("disconnect", "gemini")
        self.assertFalse(standalone.is_symlink())
        self.assertEqual(self.snapshot(standalone), standalone_before)
        self.assertFalse(backup.exists() or backup.is_symlink())
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.snapshot(self.library, moved_source), source_before)

    def test_managed_skill_link_is_removed_when_unbacked_hub_source_disappears(self):
        hub_skill = self.add_hub_skill()
        self.cli("connect", "gemini")
        linked_skill = self.skills / "sample"
        self.assertTrue(linked_skill.samefile(hub_skill))
        moved_source = self.base / "moved hub source"
        hub_skill.rename(moved_source)
        self.assertTrue(linked_skill.is_symlink())
        self.assertFalse(linked_skill.exists())
        source_before = self.snapshot(self.library, moved_source)
        self.cli("disconnect", "gemini")
        self.assertFalse(linked_skill.exists() or linked_skill.is_symlink())
        self.assertFalse(self.restore.exists())
        self.assertFalse((self.state / "global/skill-backups/gemini/sample").exists())
        self.assertEqual(self.snapshot(self.library, moved_source), source_before)

    def test_interrupted_disconnect_retries_without_removing_restored_originals(self):
        self.write_settings({"keep": True})
        original_settings = self.settings.read_bytes()
        original_md = b"# Original user instruction\r\n\r\n"
        self.instructions.write_bytes(original_md)
        for name in ("alpha", "beta"):
            self.add_hub_skill(name)
            standalone = self.skills / name
            standalone.mkdir(parents=True)
            (standalone / "SKILL.md").write_text(f"# Original standalone {name}\n", encoding="utf-8")
            (standalone / "asset.txt").write_bytes(f"Original resource for {name}\r\n".encode("utf-8"))
        skills_before = self.snapshot(self.skills)
        alpha_before = self.snapshot(self.skills / "alpha")
        beta_before = self.snapshot(self.skills / "beta")
        library_before = self.snapshot(self.library)
        self.cli("connect", "gemini")
        backup_root = self.state / "global/skill-backups/gemini"
        self.assertTrue((backup_root / "alpha").is_dir())
        self.assertTrue((backup_root / "beta").is_dir())

        result = self.fail_disconnect_move(backup_root / "beta")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("synthetic restore move failure", result.stderr)
        self.assertTrue(self.restore.is_file())
        self.assertTrue(json.loads(self.restore.read_text(encoding="utf-8"))["gemini_disconnecting"])
        self.assertFalse((backup_root / "alpha").exists())
        self.assertEqual(self.snapshot(self.skills / "alpha"), alpha_before)
        self.assertFalse((self.skills / "alpha").is_symlink())
        self.assertEqual(self.snapshot(backup_root / "beta"), beta_before)
        self.assertFalse((self.skills / "beta").exists() or (self.skills / "beta").is_symlink())
        self.assertEqual(self.settings.read_bytes(), original_settings)
        self.assertEqual(self.instructions.read_bytes(), original_md)
        self.assertEqual(self.snapshot(self.library), library_before)

        already_restored = self.snapshot(self.skills / "alpha")
        self.cli("disconnect", "gemini")
        self.assertEqual(self.snapshot(self.skills / "alpha"), already_restored)
        self.assertEqual(self.snapshot(self.skills), skills_before)
        self.assertFalse(backup_root.exists() or backup_root.is_symlink())
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.settings.read_bytes(), original_settings)
        self.assertEqual(self.instructions.read_bytes(), original_md)
        self.assertEqual(self.snapshot(self.library), library_before)

    def test_disconnect_retry_accepts_restored_old_mcp_and_keeps_external_settings(self):
        old_mcp = {
            "command": "/bin/old-user-mcp",
            "args": ["--old"],
            "env": {"KEEP_USER_ENV": "original"},
        }
        self.write_settings({"keep": True, "mcpServers": {"unified-memory": old_mcp}})
        original_md = b"# Original user instruction\r\n\r\n"
        self.instructions.write_bytes(original_md)
        self.cli("connect", "gemini", "--replace-existing")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["laterUserSetting"] = {"preserve": True}
        data["mcpServers"]["later-user-server"] = {"command": "/bin/later-user-mcp"}
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        installed_md = self.instructions.read_bytes()
        library_before = self.snapshot(self.library)
        result = self.fail_disconnect_write(self.instructions)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("synthetic disconnect write failure", result.stderr)
        partial = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(partial["mcpServers"]["unified-memory"], old_mcp)
        self.assertEqual(partial["mcpServers"]["later-user-server"], {"command": "/bin/later-user-mcp"})
        self.assertEqual(partial["laterUserSetting"], {"preserve": True})
        self.assertEqual(self.instructions.read_bytes(), installed_md)
        self.assertTrue(self.restore.is_file())

        self.cli("disconnect", "gemini")
        disconnected = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(disconnected["mcpServers"]["unified-memory"], old_mcp)
        self.assertEqual(disconnected["mcpServers"]["later-user-server"], {"command": "/bin/later-user-mcp"})
        self.assertEqual(disconnected["laterUserSetting"], {"preserve": True})
        self.assertEqual(self.instructions.read_bytes(), original_md)
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.snapshot(self.library), library_before)

    def test_disconnect_retry_keeps_user_text_when_instructions_did_not_originally_exist(self):
        self.write_settings({"keep": True})
        original_settings = self.settings.read_bytes()
        self.assertFalse(self.instructions.exists())
        for name in ("alpha", "beta"):
            self.add_hub_skill(name)
            standalone = self.skills / name
            standalone.mkdir(parents=True)
            (standalone / "SKILL.md").write_text(f"# Original standalone {name}\n", encoding="utf-8")
        skills_before = self.snapshot(self.skills)
        beta_before = self.snapshot(self.skills / "beta")
        library_before = self.snapshot(self.library)
        self.cli("connect", "gemini")
        user_text = "\n# Added after connecting\nRetain this user-authored paragraph.\n"
        self.instructions.write_text(
            self.instructions.read_text(encoding="utf-8") + user_text, encoding="utf-8"
        )
        backup_root = self.state / "global/skill-backups/gemini"
        result = self.fail_disconnect_move(backup_root / "beta")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("synthetic restore move failure", result.stderr)
        self.assertEqual(self.instructions.read_text(encoding="utf-8"), user_text)
        self.assertEqual(self.settings.read_bytes(), original_settings)
        self.assertEqual(self.snapshot(backup_root / "beta"), beta_before)
        self.assertTrue(self.restore.is_file())

        self.cli("disconnect", "gemini")
        self.assertEqual(self.instructions.read_text(encoding="utf-8"), user_text)
        self.assertEqual(self.settings.read_bytes(), original_settings)
        self.assertEqual(self.snapshot(self.skills), skills_before)
        self.assertFalse(backup_root.exists() or backup_root.is_symlink())
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.snapshot(self.library), library_before)

    def _assert_coexistence(self, first, second):
        self.cli("connect", first)
        self.cli("connect", second)
        gemini_paths = (self.settings, self.instructions, self.skills)
        plugin = self.gemini_dir / "config/plugins/unified-memory"
        gemini_before = self.snapshot(*gemini_paths)
        antigravity_before = self.snapshot(plugin)
        rule = plugin / "rules/unified-memory.md"
        self.assertNotIn("# §0 记忆维护规则", rule.read_text(encoding="utf-8"))
        self.assertIn("# §0 记忆维护规则", self.instructions.read_text(encoding="utf-8"))
        self.cli("connect", "antigravity")
        self.assertEqual(self.snapshot(*gemini_paths), gemini_before)
        self.cli("disconnect", "antigravity")
        self.assertEqual(self.snapshot(*gemini_paths), gemini_before)
        self.assertEqual(self.agent()["state"], "managed")
        self.cli("connect", "antigravity")
        self.assertEqual(self.snapshot(plugin), antigravity_before)
        self.cli("disconnect", "gemini")
        self.assertIn("# §0 记忆维护规则", rule.read_text(encoding="utf-8"))
        after = self.snapshot(plugin)
        rule_key = next(key for key in after if key[-1] == "rules/unified-memory.md")
        antigravity_before[rule_key] = after[rule_key]
        self.assertEqual(after, antigravity_before)
        self.assertEqual(self.agent("antigravity")["state"], "managed")
        self.cli("disconnect", "antigravity")

    def test_gemini_then_antigravity_connect_and_disconnect_do_not_interfere(self):
        self._assert_coexistence("gemini", "antigravity")

    def test_antigravity_then_gemini_connect_and_disconnect_do_not_interfere(self):
        self._assert_coexistence("antigravity", "gemini")

    def test_antigravity_directory_alone_does_not_detect_gemini_cli(self):
        (self.gemini_dir / "antigravity").mkdir(parents=True)
        (self.gemini_dir / "config").mkdir()
        self.assertTrue(self.agent("antigravity")["detected"])
        self.assertFalse(self.agent()["detected"])
        self.write_settings({})
        self.assertTrue(self.agent()["detected"])

    def test_disconnect_checks_modified_mcp_before_changing_instructions(self):
        self.cli("connect", "gemini")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["mcpServers"]["unified-memory"]["command"] = "/bin/user-replacement"
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        before = self.snapshot(self.home, self.library)
        result = self.run_cli("disconnect", "gemini")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.snapshot(self.home, self.library), before)
        self.assertTrue(self.restore.is_file())

    def test_disconnect_checks_invalid_json_before_changing_instructions(self):
        self.cli("connect", "gemini")
        self.settings.write_text("{not-json", encoding="utf-8")
        before = self.snapshot(self.home, self.library)
        result = self.run_cli("disconnect", "gemini")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.snapshot(self.home, self.library), before)

    def test_disconnect_checks_modified_instruction_block_before_changing_settings(self):
        self.cli("connect", "gemini")
        self.instructions.write_text(
            self.instructions.read_text(encoding="utf-8").replace("统一本地记忆", "User edited managed block"),
            encoding="utf-8",
        )
        before = self.snapshot(self.home, self.library)
        result = self.run_cli("disconnect", "gemini")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.snapshot(self.home, self.library), before)

    def test_missing_restore_never_claims_foreign_same_name_mcp(self):
        self.cli("connect", "gemini")
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        data["mcpServers"]["unified-memory"] = {"command": "/bin/user-server", "args": ["--mine"]}
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        self.restore.unlink()
        before = self.snapshot(self.home, self.library)
        self.run_cli("disconnect", "gemini")
        self.assertEqual(self.snapshot(self.home, self.library), before)

    def test_failed_settings_write_keeps_originals_recoverable(self):
        self.write_settings({"keep": True})
        settings_before = self.settings.read_bytes()
        instructions_before = b"# Keep original instructions\n\n"
        self.instructions.write_bytes(instructions_before)
        result = self.fail_connect_write(self.settings)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.settings.read_bytes(), settings_before)
        if self.restore.exists():
            self.cli("disconnect", "gemini")
        self.assertEqual(self.settings.read_bytes(), settings_before)
        self.assertEqual(self.instructions.read_bytes(), instructions_before)
        self.assertFalse((self.skills / "unified-memory").is_symlink())

    def test_interrupted_settings_write_restores_original_same_name_server(self):
        self.write_settings(
            {"keep": True, "mcpServers": {"unified-memory": {"command": "/bin/original-user-server"}}}
        )
        settings_before = self.settings.read_bytes()
        instructions_before = b"# Original user instruction\n\n"
        self.instructions.write_bytes(instructions_before)
        result = self.fail_connect_write(self.settings)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.settings.read_bytes(), settings_before)
        if self.restore.exists():
            self.cli("disconnect", "gemini")
        self.assertEqual(self.settings.read_bytes(), settings_before)
        self.assertEqual(self.instructions.read_bytes(), instructions_before)

    def test_interruption_before_first_client_write_can_be_disconnected(self):
        self.write_settings({"keep": True})
        self.instructions.write_bytes(b"# Original user instruction\n\n")
        before = self.snapshot(self.gemini_dir, self.library)
        result = self.fail_connect_write(self.instructions)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.snapshot(self.gemini_dir, self.library), before)
        if self.restore.exists():
            self.cli("disconnect", "gemini")
        self.assertEqual(self.snapshot(self.gemini_dir, self.library), before)
        self.assertFalse(self.restore.exists())

    def test_interrupted_reconnect_preserves_unmoved_new_standalone_skill(self):
        self.write_settings({"keep": True})
        original_settings = self.settings.read_bytes()
        self.cli("connect", "gemini")
        self.add_hub_skill()
        standalone = self.skills / "sample"
        standalone.mkdir()
        (standalone / "SKILL.md").write_text("# New standalone user skill\n", encoding="utf-8")
        (standalone / "asset.txt").write_text("Do not move or lose this resource.", encoding="utf-8")
        standalone_before = self.snapshot(standalone)
        library_before = self.snapshot(self.library)
        # Change formatting only so reconnect attempts the settings write
        # before its newly planned skill move.
        self.settings.write_text(
            json.dumps(json.loads(self.settings.read_text(encoding="utf-8"))), encoding="utf-8"
        )
        pending_settings = self.settings.read_bytes()
        result = self.fail_connect_write(self.settings)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.settings.read_bytes(), pending_settings)
        self.assertEqual(self.snapshot(standalone), standalone_before)
        backup = self.state / "global/skill-backups/gemini/sample"
        self.assertFalse(backup.exists() or backup.is_symlink())
        self.cli("disconnect", "gemini")
        self.assertEqual(self.settings.read_bytes(), original_settings)
        self.assertEqual(self.snapshot(standalone), standalone_before)
        self.assertFalse(standalone.is_symlink())
        self.assertFalse(backup.exists() or backup.is_symlink())
        self.assertFalse(self.restore.exists())
        self.assertEqual(self.snapshot(self.library), library_before)

    def test_managed_instructions_do_not_copy_private_index_or_entry_body(self):
        self.cli(
            "write",
            "--layer", "L1",
            "--name", "private-example",
            "--title", "PRIVATE-INDEX-TITLE",
            "--description", "Private synthetic example",
            "--body", "PRIVATE-ENTRY-BODY-DO-NOT-INJECT",
        )
        before = self.snapshot(self.library)
        self.cli("connect", "gemini")
        text = self.instructions.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE-INDEX-TITLE", text)
        self.assertNotIn("PRIVATE-ENTRY-BODY-DO-NOT-INJECT", text)
        self.assertEqual(self.snapshot(self.library), before)

    def test_configured_launcher_serves_mcp_without_model_api(self):
        self.cli("connect", "gemini")
        entry = json.loads(self.settings.read_text(encoding="utf-8"))["mcpServers"]["unified-memory"]
        requests = (
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "gemini-cli"}},
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "memory_read", "arguments": {"path": "MEMORY.md"}},
            },
        )
        before = self.snapshot(self.library)
        result = subprocess.run(
            [entry["command"], *entry["args"]],
            input="".join(json.dumps(item) + "\n" for item in requests),
            env={**self.environment(), **entry.get("env", {})},
            cwd=self.home,
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = {item["id"]: item for item in map(json.loads, result.stdout.splitlines()) if "id" in item}
        self.assertIn("serverInfo", replies[1]["result"])
        self.assertIn("memory_search", {tool["name"] for tool in replies[2]["result"]["tools"]})
        self.assertFalse(replies[3]["result"].get("isError"), replies[3])
        read = json.loads(replies[3]["result"]["content"][0]["text"])
        self.assertEqual(read["ref"], "MEMORY.md")
        self.assertEqual(self.snapshot(self.library), before)
        events = [
            json.loads(line)
            for line in (self.state / "global/audit.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        self.assertTrue(any(item.get("tool") == "memory_read" and item.get("client") == "Gemini CLI" for item in events))


if __name__ == "__main__":
    unittest.main()
