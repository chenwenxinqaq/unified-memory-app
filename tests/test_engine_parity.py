"""Black-box contracts for umem, MCP and the Web/Electron manager backends."""

from contextlib import contextmanager, nullcontext
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Timer
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit


CODE = Path(__file__).resolve().parents[1]


class EngineParityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "personal"
        self.cli("init")
        # Populate the read-only library before mounting it. No direct file writes.
        readonly = self.home / "team-ro"
        self.cli("init", "--shared", root=readonly)
        self.cli("write", "--layer", "L1", "--name", "manual", "--scope", "global",
                 "--title", "Parity manual", "--description", "Reference", "--body", "Manual", root=readonly)
        for mode in ("ro", "rw"):
            name = "team-" + mode
            self.cli("mount", "add", name, "--path", str(self.home / name), "--mode", mode)

    def process(self, device, root=None):
        # Explicit allowlist keeps config, state, app launchers and telemetry in the fixture.
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL") if k in os.environ}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONUTF8="1",
                   UNIFIED_MEMORY_ROOT=str(root or self.root), UNIFIED_MEMORY_ENV_ID=device,
                   UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1", GIT_CONFIG_NOSYSTEM="1")
        return dict(env=env, cwd=self.home, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def cli(self, *args, device="desk-a", root=None, reject=False):
        p = subprocess.run([sys.executable, "-B", CODE / "bin/umem", *args],
                           **self.process(device, root), timeout=15)
        if reject:
            self.assertNotEqual(p.returncode, 0, p.stdout)
            self.assertNotIn("Traceback", p.stderr)
        else:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

    def mcp(self, tool, device="desk-a", reject=False, **arguments):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": tool, "arguments": arguments}}
        p = subprocess.run([sys.executable, "-B", CODE / "mcp/server.py"],
                           input=json.dumps(request) + "\n", **self.process(device), timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        result = json.loads(p.stdout)["result"]
        self.assertEqual(bool(result.get("isError")), reject, result)
        if not reject:
            return json.loads(result["content"][0]["text"])

    def test_batch_long_reads_survive_dedup_and_missing_entries(self):
        self.cli("write", "--layer", "L1", "--name", "manual", "--title", "Long guide",
                 "--description", "Overview", "--body", "Long guide " * 1000)
        shared, personal = "team-ro:methods/manual.md", "methods/manual.md"
        missing = "methods/missing.md"
        paths = [shared, missing, shared, personal]
        batch = self.mcp("memory_read", paths=paths)
        self.assertEqual(batch, self.cli("read", *paths))
        self.assertEqual([e["ref"] for e in batch["entries"]], [shared, personal])
        self.assertTrue(batch["entries"][1]["gated"])
        self.assertEqual(batch["entries"][1]["summary"], "Overview")
        self.assertNotIn("content", batch["entries"][1])
        self.assertEqual([e["path"] for e in batch["errors"]], [missing])
        explicit = self.mcp("memory_read", paths=[missing, personal], library="personal")
        self.assertEqual(explicit["entries"], batch["entries"][1:])

    def test_list_defaults_and_vault_reference_permissions_survive_shared_dispatch(self):
        # The read-only fixture has one entry. The personal library is still empty.
        personal = self.mcp("memory_list", compact=True)
        self.assertEqual(personal, self.cli("list", "--library", "personal", "--compact"))
        all_items = self.cli("list", "--compact")
        self.assertEqual(all_items, self.mcp("memory_list", library="*", compact=True))
        self.assertIn("team-ro:methods/manual.md", [item["ref"] for item in all_items])
        self.assertNotIn("team-ro:methods/manual.md", [item["ref"] for item in personal])

        ref = "vault://offline-fixture"
        direct = self.mcp("memory_read", path=ref)
        self.assertEqual(direct, self.cli("read", ref))
        self.assertEqual(direct["kind"], "credential_reference")
        self.assertEqual(direct["library"], "personal")
        self.cli("read", ref, "--library", "team-ro", reject=True)
        self.mcp("memory_read", path=ref, library="team-ro", reject=True)
        self.mcp("memory_read", path=ref, paths=["methods/manual.md"], reject=True)

    def test_progressive_reads_match_across_cli_and_mcp(self):
        path = "methods/long.md"
        self.cli("write", "--layer", "L1", "--name", "long", "--title", "Long guide",
                 "--description", "Overview", "--body", "## Start\n" + "abcdefgh" * 900 + "\n## End\nEvidence")
        hit = self.mcp("memory_search", query="End", compact=True)[0]
        self.assertEqual(hit, self.cli("search", "End", "--compact")[0])
        self.assertEqual(hit["section"], "End")
        piece = self.mcp("memory_read", path=hit["ref"], start_line=hit["start_line"], end_line=hit["end_line"])
        self.assertEqual(piece["content"].strip(), "## End\nEvidence")
        for cli_args, opts in [((), {}), (("--full",), {"full": True}),
                               (("--section", "End"), {"section": "End"}),
                               (("--start-line", "1", "--end-line", "3"), {"start_line": 1, "end_line": 3})]:
            response = self.cli("read", path, *cli_args)
            self.assertEqual(response, self.mcp("memory_read", path=path, **opts))
            self.assertEqual("Evidence" in response["content"], "section" in opts or "full" in opts)
        self.cli("read", path, "--full", "--outline", reject=True)
        self.mcp("memory_read", path=path, start_line=1, reject=True)
        paths = [path, "team-ro:methods/manual.md"]
        batch = self.cli("read", *paths, "--start-line", "1", "--end-line", "2")
        self.assertEqual(batch, self.mcp("memory_read", paths=paths, start_line=1, end_line=2))

    @contextmanager
    def manager(self, client, device="desk-a"):
        # --desktop is the HTTP service used by Electron. Keep its parent pipe open.
        command = [sys.executable, "-B", CODE / "manager/manager.py", "--port", "0"]
        if client == "electron":
            command.append("--desktop")
        with subprocess.Popen(command, stdin=subprocess.PIPE, **self.process(device)) as p:
            try:
                base = urlsplit(p.stdout.readline().strip())
                if not base.port:
                    self.fail(p.communicate(timeout=5)[1])

                def request(path="/", *, post=None, reject=False, **params):
                    conn = HTTPConnection("127.0.0.1", base.port, timeout=8)
                    try:
                        if post is None:
                            conn.request("GET", path + "?" + urlencode(params))
                        else:
                            conn.request("POST", path, urlencode(post),
                                         {"Content-Type": "application/x-www-form-urlencoded"})
                        response = conn.getresponse()
                        data = response.read().decode()
                        if reject:
                            self.assertIn(response.status, (400, 403, 409), data[:300])
                        else:
                            self.assertEqual(response.status, 200 if post is None else 303, data[:300])
                        return data
                    finally:
                        conn.close()

                desktop = re.search(r'<body\b[^>]*class="[^"]*\bdesk\b', request())
                self.assertEqual(bool(desktop), client == "electron")
                yield request
            finally:
                if p.poll() is None:
                    p.terminate()

    def test_frontends_load_the_engine_without_importing_each_other(self):
        # Check in clean interpreters so imports by other test modules cannot hide a cycle.
        for module, forbidden in (("unimem_engine", ("manager", "server", "memoryctl")),
                                  ("memory_library", ("manager", "server", "memoryctl")),
                                  ("library_actions", ("manager", "server", "memoryctl")),
                                  ("manager", ("server",)), ("server", ("manager",)),
                                  ("memoryctl", ("manager", "server"))):
            script = (
                "import sys,importlib; "
                f"sys.path[:0] = {[str(CODE / d) for d in ('scripts', 'manager', 'mcp')]!r}; "
                f"mod = importlib.import_module({module!r}); "
                "import unimem_engine as engine; "
                f"assert not (set({forbidden!r}) & set(sys.modules)), {module!r}; "
                "assert getattr(mod, 'MemoryStore', engine.MemoryStore) is engine.MemoryStore"
            )
            with self.subTest(module=module):
                proc = subprocess.run([sys.executable, "-B", "-c", script], **self.process("desk-a"), timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_mount_disconnect_and_recovery_in_live_sessions(self):
        root = self.home / "team-ro"
        parked = self.home / "detached"
        root.rename(parked)
        with subprocess.Popen([sys.executable, "-B", CODE / "mcp/server.py"], stdin=subprocess.PIPE,
                              **self.process("desk-a")) as mcp, self.manager("web") as web, \
                self.manager("electron") as desktop:
            timeout = Timer(30, mcp.terminate)
            timeout.start()
            try:
                def check(number, online):
                    request = {"jsonrpc": "2.0", "id": number, "method": "tools/call",
                               "params": {"name": "memory_libraries", "arguments": {}}}
                    mcp.stdin.write(json.dumps(request) + "\n")
                    mcp.stdin.flush()
                    result = json.loads(mcp.stdout.readline())["result"]
                    libs = {row["id"]: row for row in json.loads(result["content"][0]["text"])}
                    self.assertTrue(libs["personal"]["available"])
                    self.assertEqual(libs["team-ro"]["available"], online)
                    for fetch in (web, desktop):
                        hits = json.loads(fetch("/quick_search", q="Parity manual"))["items"]
                        self.assertEqual(any(hit["title"] == "Parity manual" for hit in hits), online)
                        fetch(library="team-ro", reject=not online)

                check(1, False)  # absent at startup
                parked.rename(root)
                check(2, True)
                root.rename(parked)
                check(3, False)
                parked.rename(root)
                check(4, True)
                (root / "MEMORY.md").rename(root / "offline.md")
                check(5, False)
                (root / "offline.md").rename(root / "MEMORY.md")
                check(6, True)
            finally:
                timeout.cancel()
                mcp.terminate()

    def test_mount_probe_keeps_healthy_stores_across_index_rewrites(self):
        script = f"""
import sys
sys.path.insert(0, {str(CODE / 'scripts')!r})
from unimem_engine import WorkspaceStore
from memoryctl import mount_config_revision
from pathlib import Path
workspace = WorkspaceStore(Path.home() / 'personal')
try:
    original = workspace._stores.copy()
    revision = mount_config_revision()
    index = original['team-ro'].index_path
    staged = index.with_name('next.tmp')
    staged.write_bytes(index.read_bytes())
    staged.replace(index)
    workspace._load_stores()
    assert original == workspace._stores
    index.rename(index.with_name('offline.md'))
    workspace._load_stores()
    assert 'team-ro' not in workspace._stores
    assert all(workspace._stores[key] is original[key] for key in ('personal', 'team-rw'))
    assert revision == mount_config_revision()
finally:
    workspace.shutdown()
"""
        proc = subprocess.run([sys.executable, "-B", "-c", script], **self.process("desk-a"), timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_broken_team_is_reported_without_hiding_the_personal_library(self):
        self.mcp("memory_upsert", layer="L1", name="guide", title="Healthy guide",
                 description="Personal", body="Private")
        broken = self.home / "team-ro/methods/linked.md"
        external = self.home / "external.md"
        external.write_text("Hidden outside file", encoding="utf-8")
        try:
            broken.symlink_to(external)
        except OSError as exc:
            self.skipTest(str(exc))
        libs = {lib["id"]: lib for lib in self.mcp("memory_libraries")}
        self.assertTrue(libs["personal"]["available"])
        self.assertEqual(libs["personal"]["current_environment_id"], "desk-a")
        self.assertFalse(libs["team-ro"]["available"])
        self.assertTrue(libs["team-ro"]["error"])
        self.assertEqual(libs["team-ro"]["entry_count"], 0)
        for client in ("web", "electron"):
            with self.manager(client) as request:
                for q in ("", "Healthy"):
                    menu = json.loads(request("/quick_search", q=q))
                    self.assertIn("Healthy guide", [item["title"] for item in menu["items"]])
                    self.assertNotIn("Hidden outside file", str(menu))
        broken.unlink()
        self.assertTrue(next(lib for lib in self.mcp("memory_libraries") if lib["id"] == "team-ro")["available"])

    def test_mixed_case_dotted_agent_note_opens_on_both_surfaces(self):
        self.mcp("memory_upsert", layer="L1", name="Team.v2", title="Mixed case note",
                 description="Sample", body="Portable sample text", user_managed=True)
        self.assertIn("Portable sample text", self.cli("read", "user-managed/Team.v2.md")["content"])
        for client in ("web", "electron"):
            with self.subTest(client=client), self.manager(client) as request:
                self.assertIn("Mixed case note", request())
                self.assertIn("Portable sample text", request(entry="Team.v2"))
                self.assertNotIn("Portable sample text", request(env="other"))
        for reserved in ("Readme", "Draft.conflict-20261212-130000"):
            self.mcp("memory_upsert", name=reserved, layer="L1", title="Rejected",
                     description="Reserved", body="never saved", user_managed=True, reject=True)

    def test_compact_handshake_and_explicit_entry_scopes(self):
        small = self.mcp("memory_libraries")
        detailed = self.mcp("memory_libraries", compact=False)
        self.assertEqual(small[0]["current_environment_id"], "desk-a")
        self.assertEqual(small[0]["scope_version"], 1)
        self.assertEqual(small[0]["memory_root"], str(self.root))
        self.assertNotIn("async_sync", small[0])
        self.assertIn("async_sync", detailed[0])
        self.assertLess(len(json.dumps(small)), len(json.dumps(detailed)) // 2)
        self.mcp("memory_upsert", layer="L1", name="local-note", title="Sapphire local",
                 description="Sapphire", body="Sapphire", scope="local")
        for query, expected in (("Sapphire", "local"), ("Parity", "global")):
            hit = self.mcp("memory_search", query=query, compact=True)[0]
            self.assertEqual(hit["scope"], expected)
            for args in ({}, {"outline": True}):
                self.assertEqual(self.mcp("memory_read", path=hit["ref"], **args)["scope"], expected)

    def test_ai_library_routing(self):
        def inventory(**opts):
            return {row["id"]: row for row in self.mcp("memory_libraries", **opts)}

        self.assertNotIn("routing_revision", inventory()["team-rw"])
        self.cli("mount", "update", "team-ro", "--description", "Verified operations")
        self.cli("mount", "update", "team-rw", "--description", "Only GPU methods", "--layers", "L1")
        rows = inventory()
        self.assertNotIn("routing_revision", rows["team-ro"])
        self.assertEqual(rows["team-rw"]["allowed_layers"], ["L1"])
        self.assertEqual(rows["team-rw"]["description"], "Only GPU methods")
        rev = rows["team-rw"]["routing_revision"]
        self.assertEqual(rev, inventory(compact=False)["team-rw"]["routing_revision"])
        note = dict(name="gpu-method", description="GPU", layer="L1", title="GPU method",
                    body="Verified method", scope="global", routing_revision=rev, library="team-rw")
        for changes in ({"scope": "local"}, {"layer": "L3"}, {"library": "team-ro"},
                        {"library": "personal"}, {"routing_revision": ""}):
            self.mcp("memory_upsert", reject=True, **dict(note, **changes))
        self.mcp("memory_upsert", **note)
        self.mcp("memory_upsert", **dict(note, mode="append", body="Update"))
        self.assertEqual(inventory()["personal"]["entry_count"], 0)
        self.cli("mount", "update", "team-rw", "--description", "Only CPU methods")
        self.mcp("memory_upsert", reject=True, **dict(note, mode="append", body="Stale"))
        saved = self.mcp("memory_read", path="team-rw:methods/gpu-method.md")["content"]
        self.assertIn("Update", saved)
        self.assertNotIn("Stale", saved)
        self.cli("mount", "update", "team-rw", "--description", "")
        self.assertNotIn("routing_revision", inventory()["team-rw"])
        self.mcp("memory_upsert", layer="L1", name="private", title="Private",
                 description="Local", body="Uncertain destination")
        self.assertEqual(inventory()["personal"]["entry_count"], 1)

    def test_library_description_forms(self):
        from html import unescape
        from tests.native_page import rendered
        self.cli("mount", "update", "team-rw", "--description", "Only GPU methods")
        for client, key, lid in (("web", "primary", "personal"), ("electron", "team-rw", "team-rw")):
            with self.manager(client) as request:
                def form():
                    html = rendered(request(view="sync_hub"))
                    forms = re.findall(r'<form [^>]*action="/library_description#feedback"[^>]*>(.*?)</form>', html, re.S)
                    self.assertEqual(len(forms), 2)
                    data = next(f for f in forms if f'name="library" value="{key}"' in f)
                    return {k: unescape(v) for k, v in re.findall(r'name="([^"]+)" value="([^"]*)"', data)}

                initial = form()
                path = "/library_description"
                text = "Verified </textarea> & methods"
                request(path, post=dict(initial, description="x" * 401), reject=True)
                request(path, post=dict(initial, description=text))
                request(path, post=dict(initial, description="Stale"), reject=True)
                self.assertEqual(form()["previous_description"], text)
                self.assertIn("&lt;/textarea&gt; &amp; methods", rendered(request(view="sync_hub")))
                row = next(r for r in self.mcp("memory_libraries") if r["id"] == lid)
                self.assertEqual(row["description"], text)
                if lid == "team-rw":
                    self.assertEqual(row["local_description"], "Only GPU methods")
                    revision = row["routing_revision"]
                    request(path, post=dict(form(), description="Databases only"))
                    self.mcp("memory_upsert", reject=True, name="gpu", layer="L1", title="GPU",
                             body="Test", description="Test", scope="global", library=lid,
                             routing_revision=revision)
                request(path, post=dict(form(), description=""))
                self.assertEqual(form()["previous_description"], "")

    def test_invalid_description_cannot_broaden_routing(self):
        self.cli("mount", "update", "team-rw", "--description", "Verified methods")
        path = self.home / "team-rw" / "LIBRARY-DESCRIPTION.md"
        private = self.home / "private.txt"
        private.write_text("Never disclose", encoding="utf-8")
        for sample in (None, b"ab" * 1024, b"\xff", b"password=VerySecurePassword1234!"):
            if sample is None:
                path.symlink_to(private)
            else:
                path.write_bytes(sample)
            row = next(r for r in self.mcp("memory_libraries") if r["id"] == "team-rw")
            self.assertTrue(row["description_error"])
            self.assertNotIn("routing_revision", row)
            self.assertEqual(row["description"], "")
            path.unlink()

    def test_environment_switch_and_expiry(self):
        for device in ("desk-a", "desk-b"):
            self.mcp("memory_upsert", device=device, layer="L1", name=device,
                     title="Parity " + device, description="Local", body="Private to " + device)
        for name, library in (("portable", "personal"), ("expired", "personal"), ("guide", "team-rw")):
            dates = {"verified_at": "2020-01-01", "valid_until": "2021-01-01"} if name == "expired" else {}
            self.mcp("memory_upsert", layer="L1", name=name, title="Parity " + name, body=name,
                     description="Portable", library=library, scope="global", **dates)

        for device, foreign in (("desk-a", "desk-b"), ("desk-b", "desk-a")):
            visible = {f"methods/{device}.md", "methods/portable.md",
                       "team-rw:methods/guide.md", "team-ro:methods/manual.md"}
            expired = "methods/expired.md"
            hidden = f"methods/{foreign}.md"
            with self.subTest(device=device, client="cli/mcp"):
                for include in (False, True):
                    flags = ["--include-expired"] if include else []
                    cli = self.cli("search", "Parity", "--library", "*", *flags, device=device)
                    mcp = self.mcp("memory_search", device=device, query="Parity",
                                   library="*", include_expired=include)
                    for hits in (cli, mcp):
                        self.assertCountEqual([h["ref"] for h in hits], visible | ({expired} if include else set()))
                self.cli("read", hidden, device=device, reject=True)
                self.mcp("memory_read", device=device, path=hidden, reject=True)

            for client in ("web", "electron"):
                with self.subTest(device=device, client=client), self.manager(client, device) as request:
                    # Human management includes expired entries, clearly marked.
                    items = json.loads(request("/quick_search", q="Parity"))["items"]
                    refs = []
                    for item in items:
                        query = parse_qs(urlsplit(item["href"]).query)
                        lib = query.get("library", ["primary"])[0]
                        refs.append(("" if lib == "primary" else lib + ":") + query["topic"][0])
                    self.assertCountEqual(refs, visible | {expired})
                    self.assertEqual([i["ref"] for i in items if i["expired"]], [expired])
                    for library in ("team-ro", "team-rw"):
                        menu = json.loads(request("/quick_search", library=library))
                        self.assertEqual(any("view=new" in action["href"] for action in menu["actions"]),
                                         library == "team-rw")
                    self.assertNotIn("Private to " + foreign, request(topic=hidden))
                    from tests.native_page import rendered
                    other = rendered(request(topic=hidden, env="other"))
                    self.assertIn("Private to " + foreign, other)
                    self.assertIn("其他环境 · 只读", other)
                    self.assertNotRegex(other, r'action="/(save|delete|archive|share_topic|verify_topic)')

    def write(self, client, name, library, scope, reject, *, request, csrf, revision):
        fields = dict(layer="L1", title="Parity " + name, description="Test", body=client)
        if request:
            fields.update(slug=name, library="primary" if library == "personal" else library,
                          csrf=csrf, scope="index")
            if scope:
                fields["memory_scope"] = scope
            if revision:
                fields.update(orig_topic=f"methods/{name}.md", revision=revision)
            request("/save", post=fields, reject=reject)
            return

        fields.update(name=name, library=library)
        if scope:
            fields["scope"] = scope
        if client == "cli":
            args = [arg for k, v in fields.items() for arg in ("--" + k, v)]
            self.cli("write", *args, reject=reject)
        else:
            self.mcp("memory_upsert", **fields, reject=reject)

    def test_writes_are_isolated_and_shared_consent_is_required(self):
        self.mcp("memory_upsert", device="desk-b", layer="L1", name="other",
                 title="Parity other", description="Private", body="Original")
        from tests.native_page import rendered, selected
        # A valid revision ensures the attempted foreign edit is not just a stale form.
        with self.manager("web", "desk-b") as request:
            edit = rendered(request(view="edit_topic", topic="methods/other.md"))
            revision = re.search(r'name="revision" value="([^"]+)"', edit)[1]

        cases = [
            ("local", "personal", None, False),
            ("shared", "team-rw", "global", False),
            ("missing", "team-rw", None, True),
            ("restricted", "team-rw", "local", True),
            ("readonly", "team-ro", "global", True),
            ("other", "personal", None, True),
        ]
        clients = ("cli", "mcp", "web", "electron")
        for client in clients:
            manager = self.manager(client) if client in ("web", "electron") else nullcontext()
            with self.subTest(client=client), manager as request:
                csrf = None
                if request:
                    editor = rendered(request(view="new"))
                    csrf = re.search(r'name="csrf" value="([^"]+)"', editor)[1]
                    self.assertEqual(selected(editor, "memory_scope"), ["local"])
                for case, library, scope, reject in cases:
                    with self.subTest(case=case):
                        name = "other" if case == "other" else case + "-" + client
                        self.write(client, name, library, scope, reject, request=request, csrf=csrf,
                                   revision=revision if case == "other" else None)

        shared = {"team-rw:methods/shared-" + c + ".md" for c in clients}
        local = {"methods/local-" + c + ".md" for c in clients}
        for device, personal in (("desk-a", local), ("desk-b", {"methods/other.md"})):
            hits = self.cli("search", "Parity", "--library", "*", "--limit", "50", device=device)
            self.assertCountEqual([h["ref"] for h in hits], shared | personal | {"team-ro:methods/manual.md"})
        original = self.mcp("memory_read", path="methods/other.md", device="desk-b")
        self.assertIn("Original", original["content"])


if __name__ == "__main__":
    unittest.main()
