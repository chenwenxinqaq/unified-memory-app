"""Tests for standalone CLI version reporting, release checking, and verified upgrades."""

from __future__ import annotations

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / "scripts"))

import cli_updater  # noqa: E402
from package_release import PUBLIC_FILES  # noqa: E402


def _make_cli_tarball(dest_tar: Path, version: str, *, extra_member: tuple[str, bytes] | None = None) -> str:
    """Build a valid unified-memory-cli.tar.gz from current PUBLIC_FILES with a custom VERSION."""
    with tarfile.open(dest_tar, "w:gz") as archive:
        for name in PUBLIC_FILES:
            if name.startswith(("desktop/", "tests/")) or name in {".gitignore", "scripts/package_release.py"}:
                continue
            arcname = "unified-memory-cli/" + name
            if name == "VERSION":
                payload = (version + "\n").encode("utf-8")
                info = tarfile.TarInfo(arcname)
                info.size = len(payload)
                info.mode = 0o644
                archive.addfile(info, io.BytesIO(payload))
            else:
                archive.add(CODE / name, arcname=arcname, recursive=False)
        if extra_member is not None:
            name, payload = extra_member
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(payload))
    return sha256(dest_tar.read_bytes()).hexdigest()


def _stage_cli_dir(dest: Path, version: str) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in PUBLIC_FILES:
        if name.startswith(("desktop/", "tests/")) or name in {".gitignore", "scripts/package_release.py"}:
            continue
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == "VERSION":
            target.write_text(version + "\n", encoding="utf-8")
        else:
            shutil.copy2(CODE / name, target)


class CliUpdaterTests(unittest.TestCase):
    def test_incomplete_new_package_fails_both_current_and_legacy_upgrade_probes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            root = home / "candidate"
            _stage_cli_dir(root, "0.1.51")
            # This module is only needed when opening the client settings page.
            # Merely starting the CLI would miss the incomplete package.
            module = "scripts/unimem/app/client_service.py"
            (root / module).unlink()
            with self.assertRaisesRegex(ValueError, "client_service"):
                cli_updater._verify_staged_cli(root, "0.1.51")
            # Older installers know only runtime_scope.json and this interface probe.
            result = subprocess.run(
                [sys.executable, "-B", root / "scripts/memoryctl.py", "interface"],
                cwd=root, capture_output=True, text=True, timeout=15,
                env={"HOME": str(home), "USERPROFILE": str(home), "PATH": os.defpath, "PYTHONUTF8": "1"},
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(module, result.stderr)
            self.assertFalse(result.stdout)

    def test_candidate_runtime_checked_before_executing_same_version_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _stage_cli_dir(root, "0.1.37")
            cli = root / "scripts/memoryctl.py"
            original_cli = cli.read_bytes()
            sentinel = root / "executed"
            original = (root / "mcp/server.py").read_bytes()
            (root / "mcp/server.py").write_text("SCOPE_CONTRACT_VERSION = 10\n")
            cli.write_text(f'SCOPE_CONTRACT_VERSION = 1\nopen({str(sentinel)!r}, "w").close()\n'
                           'print(\'{"protocol_version": 1}\')\n')
            with self.assertRaisesRegex(ValueError, "mcp/server.py"):
                cli_updater._verify_staged_cli(root, "0.1.37")
            self.assertFalse(sentinel.exists())
            (root / "mcp/server.py").write_bytes(original)
            with self.assertRaisesRegex(ValueError, "范围契约"):
                cli_updater._verify_staged_cli(root, "0.1.37")
            self.assertTrue(sentinel.exists())
            cli.write_bytes(original_cli)
            (root / "mcp/server.py").write_text('SCOPE_CONTRACT_VERSION = 1\nprint("{}")\n')
            with self.assertRaisesRegex(ValueError, "MCP.*握手"):
                cli_updater._verify_staged_cli(root, "0.1.37")

    def test_web_manager_binds_without_reverse_dns(self):
        import importlib.util
        from unittest.mock import patch

        spec = importlib.util.spec_from_file_location("web_updater_test_manager", CODE / "manager/manager.py")
        manager = importlib.util.module_from_spec(spec)
        # The dataclass definitions require the dynamically loaded module to be registered.
        with patch.dict(sys.modules, {spec.name: manager}):
            spec.loader.exec_module(manager)
            with patch("socket.getfqdn", side_effect=AssertionError("The local manager must not use DNS")):
                with manager.ManagerServer(("127.0.0.1", 0), manager.Handler) as server:
                    self.assertEqual(server.server_name, "127.0.0.1")
                    self.assertEqual(server.server_port, server.server_address[1])
                    self.assertGreater(server.server_port, 0)

    def test_web_upgrade_checks_confirmation_and_restarts_on_the_same_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            install = base / "unified-memory-cli"
            _stage_cli_dir(install, "0.1.32")
            package = base / "new.tar.gz"
            digest = _make_cli_tarball(package, "0.1.33")
            home = base / "home"
            home.mkdir()
            primary, alternate = base / "primary", base / "alternate"
            for root in (primary, alternate):
                root.mkdir()
                (root / "MEMORY.md").write_bytes((CODE / "templates/library.md").read_bytes())

            # Exercise the real updater, substituting the two GitHub responses.
            launch = """
import json
from pathlib import Path
import runpy
import shutil
import sys

entry, package, digest, home, primary = sys.argv[1:]
sys.path.insert(0, str(Path(entry).parent.parent / 'scripts'))
import cli_updater
original = cli_updater.check_or_upgrade
download_url = cli_updater.RELEASES_URL + '/download/v0.1.33/' + cli_updater.CLI_ASSET_NAME

def get(url, headers, timeout, destination):
    if url == cli_updater.LATEST_RELEASE_API:
        release = {'tag_name': 'v0.1.33', 'assets': [{
            'name': cli_updater.CLI_ASSET_NAME, 'browser_download_url': download_url, 'digest': 'sha256:' + digest,
        }]}
        return 200, {}, json.dumps(release).encode(), url
    assert url == download_url and destination is not None
    shutil.copyfile(package, destination)
    return 200, {}, b'', url

def upgrade(**kwargs):
    return original(**kwargs, http_get=get, home=home)

cli_updater.check_or_upgrade = upgrade
sys.argv = [entry, '--memory-root', primary, '--also-root', '../alternate', '--port', '0']
runpy.run_path(entry, run_name='__main__')
"""
            env = {**os.environ, "UNIFIED_MEMORY_STATE_DIR": str(base / "state"),
                   "UNIFIED_MEMORY_CONFIG_DIR": str(base / "config"), "PYTHONDONTWRITEBYTECODE": "1"}
            entry = install / "manager/manager.py"
            with subprocess.Popen([sys.executable, "-B", "-c", launch, str(entry), str(package), digest,
                                   str(home), str(primary)], env=env, cwd=install, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as manager:
                try:
                    origin = manager.stdout.readline().strip().rstrip("/")
                    self.assertTrue(origin.startswith("http://127.0.0.1:"), origin)
                    with urlopen(origin, timeout=8) as response:
                        token = re.search(r'data-csrf="([^"]+)"', response.read().decode()).group(1)

                    def post(action, version="", csrf=token, headers=None):
                        request = Request(origin + "/cli_update", headers=headers or {},
                                          data=urlencode(dict(action=action, version=version, csrf=csrf)).encode())
                        with urlopen(request, timeout=12) as response:
                            return json.load(response)

                    with self.assertRaises(HTTPError) as bad_csrf:
                        post("install", "0.1.33", csrf="wrong")
                    self.assertEqual(bad_csrf.exception.code, 403)
                    with self.assertRaises(HTTPError) as bad_origin:
                        post("install", "0.1.33", headers={"Origin": "https://example.org"})
                    self.assertEqual(bad_origin.exception.code, 403)
                    check = post("check")
                    self.assertTrue(check["can_replace"] and check["update_available"])
                    self.assertEqual(check["latest_version"], "0.1.33")
                    (install / ".git").mkdir()
                    with self.assertRaises(HTTPError) as protected_checkout:
                        post("install", "0.1.33")
                    self.assertEqual(protected_checkout.exception.code, 403)
                    (install / ".git").rmdir()
                    with self.assertRaises(HTTPError) as wrong_version:
                        post("install", "0.1.34")
                    self.assertEqual(wrong_version.exception.code, 409)
                    self.assertEqual((install / "VERSION").read_text().strip(), "0.1.32")
                    self.assertEqual(post("install", "0.1.33")["restart_version"], "0.1.33")

                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline and manager.poll() is None:
                        try:
                            with urlopen(origin + "/cli_update/status", timeout=2) as response:
                                if json.load(response)["version"] == "0.1.33":
                                    break
                        except (OSError, URLError):
                            pass
                        time.sleep(0.1)
                    else:
                        self.fail("The updated manager did not restart on the original port")
                    with urlopen(origin + "/?library=local", timeout=8) as response:
                        self.assertIn(str(alternate / "MEMORY.md"), response.read().decode())
                    self.assertEqual((primary / "MEMORY.md").read_bytes(), (CODE / "templates/library.md").read_bytes())
                finally:
                    if manager.poll() is None:
                        manager.terminate()
                    manager.communicate(timeout=10)

    def test_version_parsing_and_url_allowlist(self):
        self.assertTrue(cli_updater.is_newer_version("v0.1.23", "0.1.22"))
        self.assertFalse(cli_updater.is_newer_version("0.1.22", "0.1.22"))
        self.assertFalse(cli_updater.is_newer_version("0.1.21", "0.1.22"))
        self.assertTrue(cli_updater.is_allowed_download_url("https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/unified-memory-cli.tar.gz"))
        self.assertTrue(cli_updater.is_allowed_download_url("https://release-assets.githubusercontent.com/abc"))
        self.assertFalse(cli_updater.is_allowed_download_url("http://github.com/a/b"))
        self.assertFalse(cli_updater.is_allowed_download_url("https://evil.example.com/unified-memory-cli.tar.gz"))

    def test_fetch_latest_uses_etag_cache_and_falls_back_on_api_403(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            calls = []
            api_body = json.dumps({
                "tag_name": "v0.1.23",
                "html_url": "https://github.com/chenwenxinqaq/unified-memory-app/releases/tag/v0.1.23",
                "assets": [
                    {
                        "name": "unified-memory-cli.tar.gz",
                        "browser_download_url": "https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/unified-memory-cli.tar.gz",
                        "digest": "sha256:" + ("a" * 64),
                        "size": 12345,
                    }
                ],
            }).encode("utf-8")

            def http_ok(url, headers, timeout, dest):
                calls.append((url, dict(headers or {})))
                if len(calls) == 1:
                    return 200, {"etag": '"etag-v23"'}, api_body, url
                self.assertEqual((headers or {}).get("If-None-Match"), '"etag-v23"')
                return 304, {"etag": '"etag-v23"'}, b"", url

            first = cli_updater.fetch_latest_release(http_get=http_ok, home=home)
            self.assertEqual(first["version"], "0.1.23")
            self.assertFalse(first["from_cache"])
            second = cli_updater.fetch_latest_release(http_get=http_ok, home=home)
            self.assertEqual(second["version"], "0.1.23")
            self.assertTrue(second["from_cache"])

            def http_fallback(url, headers, timeout, dest):
                if url == cli_updater.LATEST_RELEASE_API:
                    return 403, {}, b'{"message":"rate limit"}', url
                self.assertEqual(url, cli_updater.LATEST_RELEASE_WEB)
                return 200, {}, json.dumps({"tag_name": "v0.1.24"}).encode("utf-8"), url

            fb = cli_updater.fetch_latest_release(http_get=http_fallback, home=home)
            self.assertEqual(fb["version"], "0.1.24")
            self.assertEqual(fb["source"], "github-web")
            self.assertTrue(fb["sha256_url"].endswith(".tar.gz.sha256"))

    def test_inspect_install_target_guards_git_and_desktop_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            git_dir = base / "repo"
            (git_dir / ".git").mkdir(parents=True)
            self.assertFalse(cli_updater.inspect_install_target(git_dir)["can_replace"])
            self.assertEqual(cli_updater.inspect_install_target(git_dir)["install_kind"], "git-checkout")

            bundle_dir = base / "Unified Memory.app" / "Contents" / "Resources" / "framework"
            bundle_dir.mkdir(parents=True)
            self.assertFalse(cli_updater.inspect_install_target(bundle_dir)["can_replace"])
            self.assertEqual(cli_updater.inspect_install_target(bundle_dir)["install_kind"], "desktop-bundle")

            cli_dir = base / "unified-memory-cli"
            cli_dir.mkdir()
            self.assertTrue(cli_updater.inspect_install_target(cli_dir)["can_replace"])
            self.assertEqual(cli_updater.inspect_install_target(cli_dir)["install_kind"], "cli-standalone")

    def test_verified_in_place_upgrade_and_rejects_tampered_or_traversal_tarball(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / "home"
            home.mkdir()
            install_dir = base / "unified-memory-cli"
            _stage_cli_dir(install_dir, "0.1.22")
            self.assertEqual(cli_updater.current_version(install_dir), "0.1.22")

            good_tar = base / "good.tar.gz"
            good_sha = _make_cli_tarball(good_tar, "0.1.23")
            bad_tar = base / "bad.tar.gz"
            bad_sha = _make_cli_tarball(bad_tar, "0.1.23", extra_member=("../escape.txt", b"boom"))

            def make_http(tar_path: Path, digest_hex: str, final_dl_url: str | None = None):
                dl_url = "https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/unified-memory-cli.tar.gz"
                api_payload = json.dumps({
                    "tag_name": "v0.1.23",
                    "html_url": "https://github.com/chenwenxinqaq/unified-memory-app/releases/tag/v0.1.23",
                    "assets": [{
                        "name": "unified-memory-cli.tar.gz",
                        "browser_download_url": dl_url,
                        "digest": "sha256:" + digest_hex,
                        "size": tar_path.stat().st_size,
                    }],
                }).encode("utf-8")

                def getter(url, headers, timeout, dest):
                    if url == cli_updater.LATEST_RELEASE_API:
                        return 200, {}, api_payload, url
                    if url == dl_url and dest is not None:
                        shutil.copy2(tar_path, dest)
                        return 200, {}, b"", final_dl_url or "https://objects.githubusercontent.com/cli.tar.gz"
                    raise AssertionError(f"Unexpected URL: {url}")

                return getter

            # 1. Wrong SHA-256 is rejected without modifying install_dir.
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                cli_updater.check_or_upgrade(
                    framework_root=install_dir,
                    apply=True,
                    http_get=make_http(good_tar, "0" * 64),
                    home=home,
                    refresh_shims=False,
                )
            self.assertEqual(cli_updater.current_version(install_dir), "0.1.22")

            # 2. Untrusted redirect target is rejected.
            with self.assertRaisesRegex(ValueError, "非信任域名"):
                cli_updater.check_or_upgrade(
                    framework_root=install_dir,
                    apply=True,
                    http_get=make_http(good_tar, good_sha, final_dl_url="https://evil.example.com/cli.tar.gz"),
                    home=home,
                    refresh_shims=False,
                )

            # 3. Path traversal member inside tarball is rejected.
            with self.assertRaisesRegex(ValueError, "非法路径"):
                cli_updater.check_or_upgrade(
                    framework_root=install_dir,
                    apply=True,
                    http_get=make_http(bad_tar, bad_sha),
                    home=home,
                    refresh_shims=False,
                )
            self.assertFalse((base / "escape.txt").exists())

            # 4. Valid signed-by-SHA tarball upgrades cleanly and refreshes shims.
            result = cli_updater.check_or_upgrade(
                framework_root=install_dir,
                apply=True,
                http_get=make_http(good_tar, good_sha),
                home=home,
                refresh_shims=True,
            )
            self.assertEqual(result["status"], "upgraded")
            self.assertEqual(result["from_version"], "0.1.22")
            self.assertEqual(result["to_version"], "0.1.23")
            self.assertEqual(cli_updater.current_version(install_dir), "0.1.23")
            self.assertTrue(len(result["refreshed_shims"]) >= 3)


if __name__ == "__main__":
    unittest.main()
