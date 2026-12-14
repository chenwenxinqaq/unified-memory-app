"""Exercise the installed-style web entry point without opening a real browser."""

from contextlib import contextmanager
import errno
import json
import shutil
from http.client import HTTPConnection
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import urlsplit


CODE = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix", "Tests foreground SIGINT on macOS and Linux")
class WebCommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "personal"
        self.opened = self.home / "opened.txt"
        self.cli = [sys.executable, "-B", str(CODE / "bin/umem")]
        # Intercept the browser API in the subprocess. A failing or slow test
        # must never fall back to the machine's default browser.
        (self.home / "webbrowser.py").write_text(
            "from pathlib import Path\n"
            "def open(url, *args, **kwargs):\n"
            "    with (Path.home() / 'opened.txt').open('a') as out:\n"
            "        out.write(url + '\\n')\n"
            "    if (Path.home() / 'no-browser').exists():\n"
            "        raise OSError('No graphical session')\n"
            "    return True\n"
            "open_new = open_new_tab = open\n", encoding="utf-8")
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.home), PYTHONUTF8="1", BROWSER="/usr/bin/true %s",
                        PYTHONPATH=str(self.home), UNIFIED_MEMORY_ROOT=str(self.root),
                        UNIFIED_MEMORY_ENV_ID="web-tests", UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1",
                        GIT_CONFIG_NOSYSTEM="1")

    def run_cli(self, *args):
        return subprocess.run([*self.cli, *args], cwd=self.home, env=self.env, text=True,
                              capture_output=True, timeout=15)

    def init(self, root):
        result = self.run_cli("init", "--path", str(root))
        self.assertEqual(result.returncode, 0, result.stderr)

    @contextmanager
    def web(self, *args):
        with subprocess.Popen([*self.cli, "web", *args], cwd=self.home, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 15)[0], "No startup URL")
                url = proc.stdout.readline().strip()
                if not url:
                    self.fail(proc.communicate(timeout=5)[1])
                self.assertRegex(url, r"^http://127\.0\.0\.1:[1-9][0-9]*/$")
                yield url
                proc.send_signal(signal.SIGINT)
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, err)
                self.assertNotIn("Traceback", err)
            finally:
                if proc.poll() is None:
                    proc.kill()

    def page(self, url, query=""):
        conn = HTTPConnection("127.0.0.1", urlsplit(url).port, timeout=8)
        try:
            conn.request("GET", "/" + query)
            response = conn.getresponse()
            html = response.read().decode()
            self.assertEqual(response.status, 200, html[:200])
            return html
        finally:
            conn.close()

    def test_default_opens_once_and_stays_available_without_a_graphical_session(self):
        self.init(self.root)
        for headless in (False, True):
            with self.subTest(headless=headless):
                if headless:
                    (self.home / "no-browser").touch()
                self.opened.unlink(missing_ok=True)
                with self.web("--port", "0") as url:
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and not (self.opened.exists() and self.opened.stat().st_size):
                        time.sleep(0.02)
                    self.assertIn(str(self.root / "MEMORY.md"), self.page(url))
                self.assertTrue(self.opened.exists(), "The browser was never asked to open the manager")
                self.assertEqual(self.opened.read_text().splitlines(), [url])

    def test_no_open_honors_port_and_relative_roots_from_another_directory(self):
        primary = self.home / "primary library"
        other = self.home / "comparison library"
        self.init(primary)
        self.init(other)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with self.web("--no-open", "--port", str(port), "--memory-root", primary.name,
                      "--also-root", other.name) as url:
            self.assertEqual(urlsplit(url).port, port)
            self.assertIn(str(primary / "MEMORY.md"), self.page(url))
            self.assertIn(str(other / "MEMORY.md"), self.page(url, "?library=local"))
        self.assertFalse(self.opened.exists())

    def test_explicit_busy_port_does_not_open_an_unrelated_service(self):
        self.init(self.root)
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = str(busy.getsockname()[1])
            result = self.run_cli("web", "--port", port)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(port, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.opened.exists())

    def test_first_launch_creates_only_the_unconfigured_default_library(self):
        self.env.pop("UNIFIED_MEMORY_ROOT")
        default = self.home / "UnifiedMemory"
        self.assertFalse(default.exists())
        with self.web("--no-open", "--port", "0") as url:
            self.assertTrue((default / "MEMORY.md").is_file())
            self.assertIn(str(default / "MEMORY.md"), self.page(url))
        self.assertFalse(self.opened.exists())

    def test_missing_mounts_are_not_recreated(self):
        default = self.home / "UnifiedMemory"
        for source in ("argument", "environment", "broken symlink"):
            with self.subTest(source=source):
                self.env.pop("UNIFIED_MEMORY_ROOT", None)
                args = ["web", "--port", "0"]
                if source == "argument":
                    args.extend(("--memory-root", self.root.name))
                elif source == "environment":
                    self.env["UNIFIED_MEMORY_ROOT"] = str(self.root)
                else:
                    default.symlink_to(self.root, target_is_directory=True)
                result = self.run_cli(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("MEMORY.md", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse(self.root.exists())
                self.assertFalse(default.exists())
                self.assertFalse(self.opened.exists())

    def test_out_of_range_port_fails_before_initializing_anything(self):
        self.env.pop("UNIFIED_MEMORY_ROOT")
        result = self.run_cli("web", "--port", "65536")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--port", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.home / "UnifiedMemory").exists())
        self.assertFalse(self.opened.exists())

    def test_external_upgrade_keeps_web_port_and_library(self):
        self.init(self.root)
        install = self.home / "standalone"
        for folder in ("manager", "bin", "scripts", "mcp", "skills", "templates"):
            shutil.copytree(CODE / folder, install / folder, ignore=shutil.ignore_patterns("__pycache__"))
        (install / "VERSION").write_text("0.1.1")
        self.cli[-1] = str(install / "bin/umem")
        with self.web("--port", "0", "--no-open") as url:
            def version():
                return json.loads(self.page(url, "cli_update/status"))["version"]
            self.assertEqual(version(), "0.1.1")
            staged = self.home / "staged"
            shutil.copytree(install, staged)
            (staged / "VERSION").write_text("0.1.2")
            (staged / ".unimem-cli.sha256").write_text("a" * 64)
            install.rename(self.home / "old")
            staged.rename(install)
            deadline = time.monotonic() + 14
            while time.monotonic() < deadline:
                try:
                    if version() == "0.1.2":
                        break
                except OSError:
                    pass  # The re-exec briefly closes the listener.
                time.sleep(.2)
            self.assertEqual(version(), "0.1.2")
            self.assertIn(str(self.root / "MEMORY.md"), self.page(url))
        self.assertFalse(self.opened.exists())

    def test_busy_default_port_uses_a_different_local_address(self):
        self.init(self.root)
        with socket.socket() as busy:
            busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                busy.bind(("127.0.0.1", 8765))
                busy.listen()
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                # Another process already owns the port. Do not contact it;
                # exercise the fallback only if the conflict persists.
            with self.web("--no-open") as url:
                if urlsplit(url).port == 8765 and not busy.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
                    self.skipTest("The other process released port 8765 during startup")
                self.assertNotEqual(urlsplit(url).port, 8765)
                self.assertIn(str(self.root / "MEMORY.md"), self.page(url))
        self.assertFalse(self.opened.exists())


if __name__ == "__main__":
    unittest.main()
