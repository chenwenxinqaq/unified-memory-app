import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from http.server import ThreadingHTTPServer
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'mcp'), str(ROOT / 'manager')]
import vault
from unimem.app import vault_service
from unimem.app.vault_service import settings, panel_state
from tests.native_page import rendered, view

PASSWORD = 'synthetic-test-password'
SECRET = 'synthetic-mail-secret-not-real'


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(self.remote)], check=True, capture_output=True)
        subprocess.run(['git', '--git-dir=' + str(self.remote), 'symbolic-ref', 'HEAD', 'refs/heads/main'], check=True, capture_output=True)
        self.v = self.client('first')

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, name):
        v = vault.Vault(self.root / (name + '-config.json'))
        v.configure(str(self.remote), str(self.root / name))
        return v

    def initialized(self):
        self.v.initialize(PASSWORD)
        self.v.put(PASSWORD, 'qq-mail', {'password': SECRET}, 'methods/mail.md')

    def git(self, *args):
        return subprocess.check_output(['git', '--git-dir=' + str(self.remote), *args], text=True).strip()

    def test_disabled_without_configuration(self):
        v = vault.Vault(self.root / 'missing.json')
        self.assertFalse(v.status()['enabled'])
        with self.assertRaises(vault.VaultError):
            v.read(PASSWORD, 'x')

    def test_encrypt_whole_document_and_reference(self):
        self.initialized()
        disk = (self.v.root() / 'vault.json').read_text()
        self.assertNotIn(PASSWORD, disk)
        self.assertNotIn(SECRET, disk)
        self.assertNotIn('qq-mail', disk)
        self.assertNotIn('methods/mail.md', disk)
        self.assertEqual(self.v.read(PASSWORD, 'qq-mail')['value']['password'], SECRET)
        self.assertEqual(self.v.list_entries(PASSWORD)[0]['entry_ref'], 'methods/mail.md')
        self.assertNotIn('value', self.v.list_entries(PASSWORD)[0])

    def test_wrong_password_leaves_file_untouched(self):
        self.initialized()
        before = (self.v.root() / 'vault.json').read_bytes()
        with self.assertRaises(vault.VaultError):
            self.v.put('wrong', 'qq-mail', 'changed')
        self.assertEqual(before, (self.v.root() / 'vault.json').read_bytes())

    def test_master_password_rotation(self):
        self.initialized()
        self.v.rekey(PASSWORD, 'new-synthetic-password')
        with self.assertRaises(vault.VaultError):
            self.v.read(PASSWORD, 'qq-mail')
        self.assertEqual(self.v.read('new-synthetic-password', 'qq-mail')['value']['password'], SECRET)

    def test_delete_is_encrypted_and_persistent(self):
        self.initialized()
        self.v.delete(PASSWORD, 'qq-mail')
        self.assertEqual(self.v.list_entries(PASSWORD), [])

    def test_snapshots_have_one_root_and_only_encrypted_files(self):
        self.initialized()
        first = self.v.push()['commit']
        second = self.client('second')
        self.assertEqual(second.read(PASSWORD, 'qq-mail')['value']['password'], SECRET)
        self.v.put(PASSWORD, 'qq-mail', {'password': 'updated-synthetic-secret'})
        second_oid = self.v.push()['commit']
        self.assertNotEqual(first, second_oid)
        self.assertEqual(self.git('rev-list', '--count', 'main'), '1')
        self.assertNotIn('\nparent ', '\n' + self.git('cat-file', '-p', 'main').split('\n\n')[0])
        self.assertEqual(set(self.git('ls-tree', '--name-only', 'main').splitlines()), {'vault.json', 'README.md'})
        self.assertNotIn(SECRET, self.git('show', 'main:vault.json'))
        self.assertNotIn(PASSWORD, self.git('show', 'main:vault.json'))
        second.pull()
        self.assertEqual(second.read(PASSWORD, 'qq-mail')['value']['password'], 'updated-synthetic-secret')
        self.assertEqual(subprocess.check_output(['git', '-C', str(second.root()), 'rev-list', '--all', '--count'], text=True).strip(), '1')

    def test_concurrent_update_is_not_overwritten(self):
        self.initialized()
        self.v.push()
        second = self.client('second')
        self.v.put(PASSWORD, 'new', 'first-device')
        self.v.push()
        second.put(PASSWORD, 'new', 'second-device')
        with self.assertRaises(vault.VaultError):
            second.push()
        with self.assertRaises(vault.VaultError):
            second.pull()
        self.assertEqual(second.read(PASSWORD, 'new')['value'], 'second-device')

    def test_repeated_push_without_changes_is_noop(self):
        self.initialized()
        self.v.push()
        self.assertFalse(self.v.push()['pushed'])

    def test_plaintext_disguised_as_envelope_is_not_pushed(self):
        self.initialized()
        p = self.v.root() / 'vault.json'
        data = json.loads(p.read_text())
        data['plaintext'] = SECRET
        p.write_text(json.dumps(data))
        with self.assertRaises(vault.VaultError):
            self.v.push()
        self.assertEqual(self.v._remote_oid(), '')

    def test_refuses_to_use_existing_nonempty_directory(self):
        p = self.root / 'ordinary-project'
        p.mkdir()
        (p / 'important.txt').write_text('keep')
        v = vault.Vault(self.root / 'bad-config.json')
        with self.assertRaises(vault.VaultError):
            v.configure(str(self.remote), str(p))
        self.assertEqual((p / 'important.txt').read_text(), 'keep')

    def test_first_configuration_failure_can_be_corrected_in_place(self):
        for existing in (False, True):
            dest = self.root / ('existing' if existing else 'fresh')
            v = vault.Vault(dest.with_suffix('.json'))
            if existing:
                dest.mkdir()
            with self.assertRaises(vault.VaultError):
                v.configure(str(self.root / 'no-remote.git'), str(dest), auto_sync=True)
            self.assertFalse(v.config(False))
            self.assertEqual(dest.exists(), existing)
            self.assertFalse((dest / '.git').exists())
            self.assertTrue(v.configure(str(self.remote), str(dest))['enabled'])

    def test_reenable_after_directory_was_emptied_and_preserve_populated_destination(self):
        root = self.v.root()
        self.v.disable()
        root.rename(self.root / 'retired')
        root.mkdir()
        marker = root / 'unrelated.txt'
        marker.write_text('keep')
        with self.assertRaises(vault.VaultError):
            self.v.configure(str(self.remote), str(root))
        self.assertEqual(marker.read_text(), 'keep')
        marker.unlink()
        self.assertTrue(self.v.configure(str(self.remote), str(root))['enabled'])
        self.assertTrue((root / '.git').is_dir())

    def test_first_setup_does_not_replace_an_existing_directory(self):
        dest = self.root / 'pre-created'
        dest.mkdir()
        v = vault.Vault(self.root / 'pre-created.json')
        move = os.replace

        def no_directory_overwrite(src, dst):
            if Path(dst) == dest and dest.exists():
                raise PermissionError('cannot replace an existing directory')
            move(src, dst)

        with patch.object(os, 'replace', side_effect=no_directory_overwrite):
            self.assertTrue(v.configure(str(self.remote), str(dest))['enabled'])

    def test_config_publish_error_after_pull_does_not_block_a_retry(self):
        v = vault.Vault(self.root / 'publish.json')
        dest = self.root / 'publish'
        write = vault._atomic

        def fail_publish(path, raw):
            if path == v.config_path:
                raise vault.VaultError('config rejected')
            write(path, raw)

        with patch.object(vault, '_atomic', side_effect=fail_publish):
            with self.assertRaisesRegex(vault.VaultError, 'config rejected'):
                v.configure(str(self.remote), str(dest))
        self.assertFalse(v.config_path.exists())
        self.assertFalse(dest.exists())
        self.assertTrue(v.configure(str(self.remote), str(dest))['enabled'])

    def test_failed_reenable_preserves_configuration_and_existing_data(self):
        self.initialized()
        self.v.push()
        p = self.v.root()
        self.v.disable()
        before = self.v.config(False)
        with patch.object(vault.Vault, '_pull', side_effect=vault.VaultError('offline')):
            with self.assertRaises(vault.VaultError):
                self.v.configure(str(self.remote), str(p), auto_sync=True)
        self.assertEqual(self.v.config(False), before)
        with self.assertRaises(vault.VaultError):
            self.v.configure(str(self.root / 'wrong.git'), str(p))
        self.v.configure(str(self.remote), str(p))
        self.assertEqual(self.v.read(PASSWORD, 'qq-mail')['value']['password'], SECRET)

    def test_symlink_vault_is_not_overwritten(self):
        self.initialized()
        p = self.v.root() / 'vault.json'
        protected = self.root / 'protected'
        p.rename(protected)
        p.symlink_to(protected)
        with self.assertRaises(vault.VaultError):
            self.v.put(PASSWORD, 'x', 'y')

    def test_mcp_values_do_not_enter_audit(self):
        server = importlib.import_module('server')
        self.initialized()
        with patch('vault.Vault', return_value=self.v), patch.object(server.audit_log, 'record') as record:
            result = server.handle_tool_call(None, 'vault_read', {'master_password': PASSWORD, 'id': 'qq-mail'})
            self.assertIn(SECRET, result['content'][0]['text'])
            record.assert_not_called()
        with patch('vault.Vault', return_value=self.v), self.assertRaises(vault.VaultError):
            vault.mcp_call('vault_read', {'id': 'qq-mail'})

    def test_ui_does_not_echo_master_password_and_escapes_secret(self):
        self.initialized()
        with patch('vault.Vault', return_value=self.v):
            html = view('vault', panel_state(), 'csrf-test')
        self.assertNotIn(PASSWORD, html)
        self.assertNotIn(SECRET, html)
        self.assertIn('autocomplete="new-password"', html)
        self.assertIn('id="vault-receipt" hidden', html)
        self.assertIn('type="password"', html)

    def test_cli_status_and_help_do_not_load_crypto(self):
        env = dict(os.environ, UNIFIED_MEMORY_CONFIG_DIR=str(self.root / 'unused-config'))
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/memoryctl.py'), 'vault', 'status'], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)['enabled'])
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/memoryctl.py'), 'vault', 'get', 'x'], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(PASSWORD, result.stderr)

    def test_direct_render_outside_personal_vault_cannot_show_controls_or_receipts(self):
        import manager
        from tests.native_page import state
        root = self.root / "team"
        root.mkdir()
        (root / "MEMORY.md").write_text("# Test memory\n", encoding="utf-8")
        team = manager.Library(root, "Test team", role="shared", library_id="team")
        with patch.object(vault_service, "panel_state", side_effect=AssertionError("private state")):
            for key in ("team", "primary"):
                kwargs = dict(view="vault", agent_home=self.root, vault_result={"secret": SECRET})
                html = manager.render({key: team}, key, "csrf-test", **kwargs)
                self.assertIsNone(manager.render({key: team}, key, "csrf-test", **kwargs, data_only=True))
                self.assertNotIn(SECRET, html)
                self.assertNotIn('id="vault-response"', html)
                snapshot = state(html)
                self.assertTrue(snapshot["data"]["denied"])
                panel = view("vault", snapshot["data"], lang="en")
                self.assertIn("personal library", panel)
                self.assertNotIn("<form", panel)

    def test_http_vault_requires_csrf_and_same_origin(self):
        import manager
        self.initialized()
        memory = self.root / 'test-memory'
        memory.mkdir()
        (memory / 'MEMORY.md').write_text('# Test memory\n\n## L1 methods\n', encoding='utf-8')
        server = ThreadingHTTPServer(('127.0.0.1', 0), manager.Handler)
        server.token = 'test-csrf'
        server.libraries = {'primary': manager.Library(memory, 'Test memory')}
        server.agent_home = self.root / 'test-agent-home'
        server.reload_mounts = lambda force=False: None
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:' + str(server.server_port)
        try:
            with patch('vault.Vault', return_value=self.v):
                with urlopen(base + '/vault') as response:
                    html = response.read().decode()
                    self.assertEqual(response.headers['Cache-Control'], 'no-store')
                    self.assertNotIn(SECRET, html)
                    self.assertIn('Unified Memory', html)
                    self.assertIn('view=sync_hub', html)
                    self.assertNotIn('/vault.css', html)
                    self.assertIn('view=vault', response.url)
                    if (ROOT / 'manager/ui/workbench.py').exists():
                        self.assertIn('id="wb-rail"', html)
                        self.assertIn('data-screen="vault"', html)
                with urlopen(base + '/?library=primary&view=sync_hub') as response:
                    html = rendered(response.read().decode())
                    self.assertIn('id="vault-settings"', html)
                    self.assertIn('管理密钥箱', html)
                for fields, headers in [({'op': 'use'}, {}), ({'csrf': server.token, 'op': 'disable'}, {'Origin': 'https://example.com'})]:
                    request = Request(base + '/vault', data=urlencode(fields).encode(), headers=headers)
                    with self.assertRaises(HTTPError) as caught:
                        urlopen(request)
                    self.assertEqual(caught.exception.code, 403)
                fields = {'csrf': server.token, 'library': 'primary', 'op': 'use', 'action': 'list', 'master_password': PASSWORD}
                with urlopen(Request(base + '/vault', data=urlencode(fields).encode())) as response:
                    html = response.read().decode()
                    self.assertIn('qq-mail', html)
                    self.assertNotIn(PASSWORD, html)
                    self.assertNotIn(SECRET, html)
                from tests.native_page import state
                with urlopen(base + '/api/page?view=vault') as response:
                    page = json.load(response)
                    self.assertEqual(page["page"], "vault")
                    self.assertEqual(set(page["data"]), {"desktop", "enabled", "auto_sync", "dirty", "initialized"})
                    self.assertTrue(page["data"]["initialized"])
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(state(html), page)
                self.assertNotIn("qq-mail", json.dumps(page))
                self.v.put(PASSWORD, 'special', {'secret': '</template><script>test</script>'})
                fields.update(action="read", id="special")
                with urlopen(Request(base + '/vault', data=urlencode(fields).encode())) as response:
                    html = response.read().decode()
                    self.assertNotIn('<script>test</script>', html)
                    self.assertIn('&lt;/template&gt;&lt;script&gt;', html)
                    self.assertNotIn('test</script>', json.dumps(state(html)))
                headers = {"Accept": "application/json", "Origin": base}
                fields.update(id="qq-mail")
                with urlopen(Request(base + '/vault', data=urlencode(fields).encode(), headers=headers)) as response:
                    receipt = json.load(response)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertNotIn(PASSWORD, json.dumps(receipt))
                    self.assertIn(SECRET, json.dumps(receipt["result"]))
                    self.assertNotIn(SECRET, json.dumps(receipt["state"]))
                    self.assertNotIn("discovery", receipt["state"])
                for route in ("/?view=vault", "/api/page?view=vault", "/api/page?view=sync_hub"):
                    with urlopen(base + route) as response:
                        fresh = response.read().decode()
                        for marker in (SECRET, PASSWORD, "qq-mail", "vault-response"):
                            self.assertNotIn(marker, fresh)
                for bad, status in ((dict(master_password="wrong"), 400), (dict(csrf="invalid"), 403),
                                    (dict(library="missing"), 409)):
                    request = Request(base + "/vault", data=urlencode({**fields, **bad}).encode(), headers=headers)
                    with self.assertRaises(HTTPError) as caught:
                        urlopen(request)
                    self.assertEqual(caught.exception.code, status)
                    error = caught.exception.read().decode()
                    self.assertNotIn(SECRET, error)
                    self.assertNotIn(PASSWORD, error)
                    self.assertNotIn("wrong", error)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_vault_is_a_fragment_and_disabled_config_is_in_sync_settings(self):
        self.initialized()
        with patch('vault.Vault', return_value=self.v):
            panel = view('vault', panel_state(), 'csrf-test')
            self.assertNotIn('<html', panel)
            self.assertNotIn('<head', panel)
            self.assertNotIn('<style', panel)
            self.assertIn('hub-section', panel)
            self.v.disable()
            self.assertFalse(vault_service.enabled())
            self.assertIn('配置', view('vault', panel_state(), 'csrf-test'))
            setup = view("sync", settings(), "csrf-test", part="settings")
            self.assertIn('连接仓库并启用密钥箱', setup)
            self.assertNotIn('master_password', setup)

    def test_discovery_states_do_not_require_password_or_crypto(self):
        with patch('vault._crypto', side_effect=AssertionError('Discovery must not decrypt')):
            self.assertEqual(self.v.lookup(entry_id='qq-mail')['state'], 'uninitialized')
            self.assertFalse(self.v.lookup(entry_id='qq-mail')['ask_for_master_password'])
            with patch('vault.Vault', return_value=self.v):
                self.assertEqual(vault.mcp_call('vault_read', {'id': 'qq-mail'})['state'], 'uninitialized')
            self.v.disable()
            self.assertEqual(self.v.lookup(entry_id='qq-mail')['state'], 'disabled')
            self.assertFalse(self.v.lookup(entry_id='qq-mail')['ask_for_master_password'])
            with patch('vault.Vault', return_value=self.v):
                self.assertEqual(vault.mcp_call('vault_read', {'id': 'qq-mail'})['state'], 'disabled')

    def test_locked_reference_and_missing_entry_are_distinct(self):
        self.v.initialize(PASSWORD)
        self.v.put(PASSWORD, 'qq-mail', {'password': SECRET}, 'methods/mail.md', title='QQ 邮箱凭据', aliases=['QQ邮箱'])
        with patch('vault._crypto', side_effect=AssertionError('Lookup must not decrypt')):
            found = self.v.lookup('QQ 邮箱')
            self.assertEqual(found['state'], 'locked')
            self.assertTrue(found['ask_for_master_password'])
            self.assertEqual(found['matches'][0]['ref'], 'vault://qq-mail')
            missing = self.v.lookup(entry_id='not-there')
            self.assertEqual(missing['state'], 'entry_missing')
            self.assertFalse(missing['ask_for_master_password'])
            self.assertFalse(missing['plaintext_fallback'])
            with patch('vault.Vault', return_value=self.v):
                self.assertEqual(vault.mcp_call('vault_read', {'id': 'not-there'})['state'], 'entry_missing')
        self.assertNotIn(SECRET, (self.v.root() / 'README.md').read_text())
        self.assertNotIn(PASSWORD, (self.v.root() / 'README.md').read_text())

    def test_memory_discovery_and_link_overlay(self):
        server = importlib.import_module('server')
        self.v.initialize(PASSWORD)
        self.v.put(PASSWORD, 'qq-mail', {'password': SECRET}, 'methods/mail.md', title='QQ 邮箱凭据')
        class Store:
            def list_libraries(self):
                return [{'id': 'personal', 'role': 'personal'}]
            def search(self, **kwargs):
                return []
            def read_entry(self, path, **kwargs):
                return {'path': path, 'ref': path, 'content': 'Legacy note mentions a local credentials file.'}
        with patch('vault.Vault', return_value=self.v), patch.object(server.audit_log, 'record'), patch('vault._crypto', side_effect=AssertionError('Memory discovery must not decrypt')):
            inventory = json.loads(server.handle_tool_call(Store(), 'memory_libraries', {})['content'][0]['text'])
            self.assertEqual(inventory[0]['vault']['lookup_tool'], 'vault_lookup')
            self.assertEqual(set(inventory[0]['vault']), {'enabled', 'state', 'lookup_tool'})
            detailed = vault.augment_memory_result('memory_libraries', {'compact': False}, [{'id': 'personal'}])
            self.assertIn('plaintext_fallback', detailed[0]['vault'])
            hits = json.loads(server.handle_tool_call(Store(), 'memory_search', {'query': 'QQ 邮箱', 'compact': True})['content'][0]['text'])
            self.assertEqual(hits[0]['ref'], 'vault://qq-mail')
            reference = json.loads(server.handle_tool_call(Store(), 'memory_read', {'path': 'vault://qq-mail'})['content'][0]['text'])
            self.assertTrue(reference['credential_access']['ask_for_master_password'])
            legacy = json.loads(server.handle_tool_call(Store(), 'memory_read', {'path': 'methods/mail.md'})['content'][0]['text'])
            self.assertEqual(legacy['credential_access']['matches'][0]['credential_source'], 'vault')
            private_hits = json.loads(server.handle_tool_call(Store(), 'memory_search', {'query': 'QQ 邮箱', 'library': 'team'})['content'][0]['text'])
            self.assertEqual(private_hits, [])
            with self.assertRaises(vault.VaultError):
                server.handle_tool_call(Store(), 'memory_read', {'path': 'vault://qq-mail', 'library': 'team'})

    def test_discovery_preserves_library_and_non_latin_query_scope(self):
        self.initialized()
        self.v.register_reference('example', 'methods/other.md', 'Только русский')
        path = 'methods/mail.md'
        team = {'library': 'team', 'ref': 'team:' + path, 'path': path}
        personal = {'library': 'personal', 'path': path}
        with patch('vault.Vault', return_value=self.v):
            for item in (team, {'ref': 'team:' + path, 'path': path}, {'library_role': 'shared', 'path': path}):
                vault.augment_memory_result('memory_read', {'path': 'team:' + path}, item)
                self.assertNotIn('credential_access', item)
            vault.augment_memory_result('memory_read', {'paths': [path, 'team:' + path]},
                                        {'entries': [personal, team]})
            self.assertIn('credential_access', personal)
            self.assertNotIn('credential_access', team)
            for term in ('🚀', 'журнал', '!!!', 'qq журнал'):
                hits = [{'ref': 'matches.md'}]
                result = vault.augment_memory_result('memory_search', {'query': term, 'limit': 1}, hits)
                self.assertEqual(result, hits)
        self.assertEqual([r['id'] for r in self.v.lookup('РУССКИЙ')['matches']], ['example'])
        self.assertEqual(len(self.v.lookup()['matches']), 2)

    def test_reference_only_migration_syncs_without_decrypting(self):
        self.initialized()
        (self.v.root() / 'README.md').write_text(vault.README)
        self.v.push()
        other = self.client('second')
        self.assertEqual(other.discovery()['state'], 'reference_index_missing')
        before = (self.v.root() / 'vault.json').read_bytes()
        with patch('vault._crypto', side_effect=AssertionError('Reference registration must not decrypt')):
            self.v.register_reference('qq-mail', 'methods/mail.md', 'QQ 邮箱凭据')
            self.assertTrue(self.v.status()['dirty'])
            self.v.push()
            other.pull()
            self.assertTrue(other.lookup('QQ 邮箱')['ask_for_master_password'])
        self.assertEqual(before, (self.v.root() / 'vault.json').read_bytes())
        self.assertEqual(before, (other.root() / 'vault.json').read_bytes())
        self.assertEqual(self.git('rev-list', '--count', 'main'), '1')

    def test_malformed_reference_directory_fails_closed(self):
        self.initialized()
        raw = (self.v.root() / 'README.md').read_text()
        (self.v.root() / 'README.md').write_text(raw.replace('"title": "qq-mail"', '"title": "qq-mail", "password": "not-allowed"'))
        info = self.v.lookup(entry_id='qq-mail')
        self.assertEqual(info['state'], 'unavailable')
        self.assertFalse(info['ask_for_master_password'])
        with self.assertRaises(vault.VaultError):
            self.v.push()

    def test_readonly_cli_fallback_can_discover_vault_references(self):
        self.v.initialize(PASSWORD)
        self.v.put(PASSWORD, 'qq-mail', {'password': SECRET}, 'methods/mail.md', title='QQ 邮箱凭据')
        config = self.root / 'cli-config';config.mkdir()
        (config / 'vault.json').write_bytes(self.v.config_path.read_bytes())
        memory = self.root / 'cli-memory';memory.mkdir()
        (memory / 'MEMORY.md').write_text('# Synthetic memory\n\n## L1\n', encoding='utf-8')
        env = dict(os.environ, UNIFIED_MEMORY_CONFIG_DIR=str(config), UNIFIED_MEMORY_ROOT=str(memory), UNIFIED_MEMORY_STATE_DIR=str(self.root / 'cli-state'))
        for arguments in [('search', 'QQ 邮箱', '--compact'), ('read', 'vault://qq-mail')]:
            result = subprocess.run([sys.executable, str(ROOT / 'scripts/memoryctl.py'), *arguments], env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            if isinstance(payload, list):
                self.assertEqual(payload[0]['ref'], 'vault://qq-mail')
            else:
                self.assertTrue(payload['credential_access']['ask_for_master_password'])
            self.assertNotIn(SECRET, result.stdout)
            self.assertNotIn(PASSWORD, result.stdout)

    def test_current_conversation_password_reuse_policy_and_no_persistence(self):
        server = importlib.import_module('server')
        self.initialized()
        self.assertIn('current conversation', vault.AGENT_POLICY)
        self.assertIn('reused', vault.AGENT_POLICY)
        self.assertIn('past/other sessions', vault.AGENT_POLICY)
        self.assertNotIn('from memory, conversation history', vault.AGENT_POLICY)
        self.assertFalse(self.v.status()['password_cached'])
        self.assertIn('current conversation', self.v.status()['unlock'])
        self.assertIn('current conversation', self.v.lookup('qq-mail')['next_action'])
        by_name = {tool['name']: tool for tool in vault.MCP_TOOLS}
        for name in ('vault_list', 'vault_read', 'vault_put', 'vault_delete'):
            self.assertIn('current conversation', by_name[name]['description'])
            self.assertIn('reusable within the same conversation', by_name[name]['description'])
            self.assertIn('past sessions', by_name[name]['inputSchema']['properties']['master_password']['description'])
        with patch('vault.Vault', return_value=self.v), patch.object(server.audit_log, 'record') as record:
            read_res = server.handle_tool_call(None, 'vault_read', {'master_password': PASSWORD, 'id': 'qq-mail'})
            put_res = server.handle_tool_call(None, 'vault_put', {'master_password': PASSWORD, 'id': 'second-cred', 'value': {'k': 'v'}, 'title': 'Second'})
            self.assertIn(SECRET, read_res['content'][0]['text'])
            self.assertTrue(json.loads(put_res['content'][0]['text'])['saved'])
            record.assert_not_called()

    def test_auto_sync_defaults_off_and_can_toggle(self):
        self.assertFalse(self.v.status()['auto_sync'])
        self.assertFalse(self.v.auto_sync_enabled())
        self.initialized()
        # With auto_sync off (default), put does not push to remote.
        self.assertEqual(self.v._remote_oid(), '')
        self.assertTrue(self.v.status()['dirty'])
        # Toggle on and back off.
        st_on = self.v.set_auto_sync(True)
        self.assertTrue(st_on['auto_sync'])
        self.assertTrue(self.v.auto_sync_enabled())
        st_off = self.v.set_auto_sync(False)
        self.assertFalse(st_off['auto_sync'])
        self.assertFalse(self.v.auto_sync_enabled())

    def test_auto_sync_multi_device_push_and_pull(self):
        self.v.set_auto_sync(True)
        init_res = self.v.initialize(PASSWORD)
        self.assertTrue(init_res['auto_sync']['pushed'])
        self.assertFalse(init_res['sync_required'])

        second = self.client('second')
        second.set_auto_sync(True)

        # Device 1 writes entry-a -> auto-pushed immediately.
        put_a = self.v.put(PASSWORD, 'entry-a', {'k': 'val-a'}, 'methods/a.md', title='Alpha Cred', aliases=['alpha'])
        self.assertTrue(put_a['auto_sync']['pushed'])
        self.assertFalse(put_a['sync_required'])
        self.assertFalse(self.v.status()['dirty'])

        # Device 2 lookup immediately discovers entry-a via auto-pull (no manual sync needed).
        with patch.object(vault, 'AUTO_PULL_COOLDOWN_SECONDS', 0.0), patch.object(vault, 'AUTO_PULL_MISSING_COOLDOWN_SECONDS', 0.0):
            found = second.lookup('alpha')
            self.assertEqual(found['state'], 'locked')
            self.assertEqual(found['matches'][0]['id'], 'entry-a')
            self.assertEqual(second.read(PASSWORD, 'entry-a')['value']['k'], 'val-a')

            # Device 2 writes entry-b -> pre-write auto-pull + auto-push preserves both entries.
            put_b = second.put(PASSWORD, 'entry-b', {'k': 'val-b'}, 'methods/b.md', title='Beta Cred', aliases=['beta'])
            self.assertTrue(put_b['auto_sync']['pushed'])
            self.assertFalse(put_b['sync_required'])

            # Device 1 sees both entries automatically on lookup & list.
            found_b = self.v.lookup('beta')
            self.assertEqual(found_b['state'], 'locked')
            self.assertEqual(found_b['matches'][0]['id'], 'entry-b')
            self.assertEqual([e['id'] for e in self.v.list_entries(PASSWORD)], ['entry-a', 'entry-b'])

    def test_auto_sync_preserves_local_write_on_offline_or_conflict(self):
        self.v.set_auto_sync(True)
        self.v.initialize(PASSWORD)
        self.v.put(PASSWORD, 'entry-a', {'k': 'v1'}, title='Alpha')
        second = self.client('second')
        second.set_auto_sync(True)

        # Simulate Device 2 offline during write: local write must still succeed and stay dirty.
        with patch.object(second, '_push', side_effect=vault.VaultError('offline')):
            res = second.put(PASSWORD, 'entry-local', {'k': 'local-only'}, title='Local')
        self.assertTrue(res['saved'])
        self.assertTrue(res['sync_required'])
        self.assertFalse(res['auto_sync']['pushed'])
        self.assertTrue(second.status()['dirty'])
        self.assertEqual(second.read(PASSWORD, 'entry-local')['value']['k'], 'local-only')

        # Meanwhile Device 1 pushes a concurrent change; Device 2 auto-push must refuse to overwrite remote.
        self.v.put(PASSWORD, 'entry-remote', {'k': 'remote-only'}, title='Remote')
        res2 = second.put(PASSWORD, 'entry-local-2', {'k': 'local-2'}, title='Local2')
        self.assertTrue(res2['saved'])
        self.assertTrue(res2['sync_required'])
        self.assertFalse(res2['auto_sync']['pushed'])
        self.assertIn('Another device changed the remote', res2['auto_sync']['error'])
        # Remote still has Device 1's entry intact.
        self.assertEqual(self.v.read(PASSWORD, 'entry-remote')['value']['k'], 'remote-only')

    def test_cli_and_umem_sync_respect_auto_sync(self):
        from unimem.app import libraries
        self.initialized()
        self.v.push()
        config_dir = self.root / 'sync-cfg'
        config_dir.mkdir()
        (config_dir / 'vault.json').write_bytes(self.v.config_path.read_bytes())
        mem_dir = self.root / 'sync-mem'
        mem_dir.mkdir()
        (mem_dir / 'MEMORY.md').write_text('# Sync mem\n\n## L1\n', encoding='utf-8')
        env = dict(os.environ, UNIFIED_MEMORY_CONFIG_DIR=str(config_dir), UNIFIED_MEMORY_ROOT=str(mem_dir),
                   UNIFIED_MEMORY_STATE_DIR=str(self.root / 'sync-state'))

        # CLI auto-sync status defaults off.
        st = subprocess.run([sys.executable, str(ROOT / 'scripts/memoryctl.py'), 'vault', 'auto-sync', 'status'],
                            env=env, text=True, capture_output=True)
        self.assertEqual(st.returncode, 0, st.stderr)
        self.assertFalse(json.loads(st.stdout)['auto_sync'])

        # With auto_sync off, sync_libraries does not attach vault key.
        with patch.object(libraries, 'MEMORY_ROOT', mem_dir), patch.dict(os.environ, env):
            res_off = libraries.sync_libraries(target='personal', status_only=True)
        self.assertNotIn('vault', res_off)

        # CLI auto-sync on enables it, and sync_libraries includes vault sync.
        on = subprocess.run([sys.executable, str(ROOT / 'scripts/memoryctl.py'), 'vault', 'auto-sync', 'on'],
                            env=env, text=True, capture_output=True)
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertTrue(json.loads(on.stdout)['auto_sync'])
        with patch.object(libraries, 'MEMORY_ROOT', mem_dir), patch.dict(os.environ, env):
            res_on = libraries.sync_libraries(target='personal')
        self.assertIn('vault', res_on)
        self.assertTrue(res_on['vault']['auto_sync'])
        self.assertFalse(res_on['vault']['dirty'])

    def test_ui_toggle_auto_sync(self):
        self.initialized()
        with patch('vault.Vault', return_value=self.v):
            self.assertIn('自动同步：已关闭（默认）', view("sync", settings(), "csrf-test", part="settings"))
            self.assertIn('自动同步：已关闭（默认）', view('vault', panel_state(), 'csrf-test'))
            res = vault_service.action({'op': 'auto_sync', 'auto_sync': 'true'})
            self.assertTrue(res['auto_sync'])
            self.assertIn('自动同步：已开启', view("sync", settings(), "csrf-test", part="settings"))
            self.assertIn('自动同步：已开启', view('vault', panel_state(), 'csrf-test'))


if __name__ == '__main__':
    unittest.main()
