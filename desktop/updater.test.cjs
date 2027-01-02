'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const { execFileSync, spawn } = require('node:child_process');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const updater = require('./updater.cjs');

function makeHeaders(map = {}) {
  const lower = new Map(Object.entries(map).map(([k, v]) => [k.toLowerCase(), String(v)]));
  return {
    get(name) {
      return lower.get(String(name).toLowerCase()) ?? null;
    },
  };
}

function makeByteStream(chunks) {
  let index = 0;
  return {
    getReader() {
      return {
        async read() {
          if (index >= chunks.length) return { done: true, value: undefined };
          const value = chunks[index++];
          return { done: false, value };
        },
        releaseLock() {},
      };
    },
  };
}

function makeFakeAppBundle(parentDir, version, { sign = true, bundleId = updater.EXPECTED_BUNDLE_ID } = {}) {
  const appPath = path.join(parentDir, updater.APP_BUNDLE_NAME);
  const macosDir = path.join(appPath, 'Contents', 'MacOS');
  const resDir = path.join(appPath, 'Contents', 'Resources');
  const mgrDir = path.join(resDir, 'framework', 'manager');
  fs.mkdirSync(macosDir, { recursive: true });
  fs.mkdirSync(mgrDir, { recursive: true });

  const plist = `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>Unified Memory</string>
  <key>CFBundleIdentifier</key><string>${bundleId}</string>
  <key>CFBundleName</key><string>Unified Memory</string>
  <key>CFBundleShortVersionString</key><string>${version}</string>
  <key>CFBundleVersion</key><string>${version}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
</dict></plist>
`;
  fs.writeFileSync(path.join(appPath, 'Contents', 'Info.plist'), plist, 'utf8');
  const binPath = path.join(macosDir, 'Unified Memory');
  fs.writeFileSync(binPath, '#!/bin/sh\nexit 0\n', { mode: 0o755 });
  fs.writeFileSync(path.join(resDir, 'umem-python'), '#!/bin/sh\nexit 0\n', { mode: 0o755 });
  const files = require('../scripts/runtime_scope.json');
  const modules = require('../scripts/runtime_packages.json');
  for (const file of [...files, ...modules]) {
    const target = path.join(resDir, 'framework', file);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, '# marker ' + version + '\nSCOPE_CONTRACT_VERSION = 1\n', 'utf8');
  }
  fs.writeFileSync(path.join(resDir, 'framework/scripts/runtime_scope.json'), JSON.stringify(files));
  fs.writeFileSync(path.join(resDir, 'framework/scripts/runtime_packages.json'), JSON.stringify(modules));
  if (sign && process.platform === 'darwin') {
    execFileSync('/usr/bin/codesign', ['--force', '--deep', '--sign', '-', appPath]);
  }
  return appPath;
}

test('reject old or mixed external backends before starting a manager or doctor', async t => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'unimem-backend-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const app = makeFakeAppBundle(base, '0.1.99', { sign: false });
  const framework = path.join(app, 'Contents/Resources/framework');
  updater.verifyScopeRuntime(framework);
  for (const file of ['scripts/unimem_engine.py', 'scripts/memory_query.py', 'scripts/memory_entries.py',
                      'scripts/memory_library.py', 'scripts/library_actions.py',
                      'scripts/unimem/features/clients/enrollment.py', 'scripts/unimem/app/session_service.py']) {
    const target = path.join(framework, file);
    const content = fs.readFileSync(target);
    fs.unlinkSync(target);
    assert.throws(() => updater.verifyScopeRuntime(framework), /环境隔离/);
    fs.writeFileSync(target, content);
  }
  const manager = path.join(framework, 'manager/manager.py');
  fs.writeFileSync(manager, 'SCOPE_CONTRACT_VERSION = 10\n');
  assert.throws(() => updater.verifyScopeRuntime(framework), /manager\.py/);
  // Run both real startup paths with a synthetic Electron userData directory.
  // A stray spawn would rewrite the sentinel just like the old backend did.
  const config = JSON.stringify({ framework, python: path.join(app, 'Contents/Resources/umem-python') });
  fs.writeFileSync(path.join(base, 'backend.json'), config);
  fs.writeFileSync(path.join(framework, 'manager/desktop.html'), '');
  const shim = path.join(base, 'umem-mcp');
  fs.writeFileSync(shim, 'current');
  const launch = () => { fs.writeFileSync(shim, 'replaced'); throw new Error('unexpected backend'); };
  const desktop = vm.createContext({
    __dirname, process: { resourcesPath: path.join(app, 'Contents/Resources') },
    require(name) {
      if (name === 'electron') return { app: {
        getPath: () => base, setName() {}, requestSingleInstanceLock: () => false, quit() {},
      } };
      if (name === 'node:child_process') return { spawn: launch, execFile: launch };
      return require(name);
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'main.cjs'), 'utf8'), desktop);
  await assert.rejects(desktop.selectBackend(), /manager\.py/);
  const invalid = JSON.parse(config);
  assert.throws(() => desktop.startBackend(invalid), /manager\.py/);
  vm.runInContext('updater = { setNotice() {} }', desktop);
  desktop.runPostUpgradeSync('0.1.52', '0.1.51', 'absent', invalid);
  assert.equal(fs.readFileSync(shim, 'utf8'), 'current');
  assert.equal(fs.readFileSync(path.join(base, 'backend.json'), 'utf8'), config);
  const manifest = path.join(framework, 'scripts/runtime_scope.json');
  fs.writeFileSync(manifest, '["scripts/environment_scope.py"]');
  assert.throws(() => updater.verifyScopeRuntime(framework), /环境隔离/);
  fs.unlinkSync(manifest);
  assert.throws(() => updater.verifyScopeRuntime(framework), /环境隔离/);
});

function recoveryFixture(t) {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'umem backend recovery '));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const resources = path.join(makeFakeAppBundle(base, '0.1.52', { sign: false }), 'Contents/Resources');
  const bundled = path.join(resources, 'framework');
  const custom = path.join(base, 'custom');
  const file = path.join(base, 'backend.json');
  const executable = path.join(resources, 'umem-python');
  const customPython = path.join(base, 'private-python');
  fs.writeFileSync(path.join(bundled, 'manager/desktop.html'), '');
  fs.cpSync(bundled, custom, { recursive: true });
  fs.copyFileSync(executable, customPython);
  const config = JSON.stringify({ framework: custom, python: customPython });
  const manifest = path.join(custom, 'scripts/runtime_packages.json');
  const receipt = path.join(base, 'update-result.json');
  const prefs = path.join(base, 'prefs.json');
  const calls = [];
  const prompts = [];
  const app = { isPackaged: true, getVersion: () => '0.1.52', getPath: () => base,
    setName() {}, requestSingleInstanceLock: () => false, quit() {}, setAboutPanelOptions() {},
    getLoginItemSettings: () => ({}), getLocale: () => 'zh-CN' };
  const dialog = { showMessageBox: async options => { prompts.push(options); return { response: 0 }; } };
  const session = { fromPartition: () => ({
    setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, webRequest: { onBeforeRequest() {} },
  }) };
  const processes = {
    address: 'http://127.0.0.1:43210/',
    spawn(python, args) {
      calls.push(['manager', python, args[0]]);
      const { PassThrough } = require('node:stream');
      const child = Object.assign(new EventEmitter(), {
        stdout: new PassThrough(), stderr: new PassThrough(), kill() {},
      });
      setImmediate(() => child.stdout.end(processes.address + '\n'));
      return child;
    },
    execFile(python, args) { calls.push(['doctor', python, args[1]]); },
  };
  const desktop = vm.createContext({
    __dirname, URL, setTimeout, clearTimeout, AbortController,
    fetch(url) { calls.push(['unexpected probe', url]); throw Error('unexpected network request'); },
    process: { platform: 'darwin', resourcesPath: resources, env: {} },
    require(name) {
      if (name === 'electron') return { app, dialog, session };
      if (name === 'node:child_process') return processes;
      if (name === './updater.cjs') return { ...updater, syncStandaloneCli: async () => 'absent' };
      return require(name);
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'main.cjs'), 'utf8'), desktop);
  vm.runInContext(`
    updater = { setNotice() {} };
    registerAppearanceIpc = registerUpdateIpc = installMenu = installTray = createWindow =
      scheduleUpdateChecks = askLoginItemOnce = async () => {};
  `, desktop);
  fs.writeFileSync(file, config);
  fs.writeFileSync(receipt, JSON.stringify({ status:'updated', from:'0.1.51', to:'0.1.52' }));
  return { desktop, file, config, bundled, executable, custom, customPython, manifest, prefs, receipt,
    calls, prompts, dialog, processes };
}

test('packaged upgrade offers the verified bundle for a pre-package backend and pins doctor to it', async t => {
  const f = recoveryFixture(t);
  fs.unlinkSync(f.manifest);
  await f.desktop.launch();
  assert.equal(f.prompts.length, 1);
  assert.equal(f.prompts[0].cancelId, 1);
  assert.match(f.prompts[0].buttons[0], /内置版本/);
  assert.deepEqual(f.calls, [
    ['manager', f.executable, path.join(f.bundled, 'manager/manager.py')],
    ['doctor', f.executable, path.join(f.bundled, 'scripts/memoryctl.py')],
  ]);
  assert.equal(fs.readFileSync(f.file, 'utf8'), f.config);
  assert.equal(fs.existsSync(f.manifest), false);
  assert.equal(fs.existsSync(f.receipt), false);
  assert.equal(JSON.parse(fs.readFileSync(f.prefs)).fallbackBackendConfig, undefined);
});

test('malformed backend paths never silently mix a private runtime with bundled defaults', async t => {
  const f = recoveryFixture(t);
  for (const key of ['python', 'framework']) {
    for (const value of [false, 0, '', './relative', ['path']]) {
      const config = JSON.stringify({ ...JSON.parse(f.config), [key]: value });
      fs.writeFileSync(f.file, config);
      const selected = await f.desktop.selectBackend();
      assert.equal(selected.framework, f.bundled);
      assert.equal(selected.python, f.executable);
      assert.equal(fs.readFileSync(f.file, 'utf8'), config);
    }
  }
  assert.equal(f.prompts.length, 10);
  assert.deepEqual(f.calls, []);
});

test('declining recovery starts nothing, preserves receipt and next launch can retry', async t => {
  const f = recoveryFixture(t);
  fs.writeFileSync(f.file, '{broken');
  f.dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: true });
  await f.desktop.launch();
  assert.equal(fs.existsSync(f.prefs), false);
  assert.equal(fs.existsSync(f.receipt), true);
  assert.equal(fs.readFileSync(f.file, 'utf8'), '{broken');
  assert.deepEqual(f.calls, []);
  fs.writeFileSync(f.file, f.config);
  await f.desktop.launch();
  assert.deepEqual(f.calls, [
    ['manager', f.customPython, path.join(f.custom, 'manager/manager.py')],
    ['doctor', f.customPython, path.join(f.custom, 'scripts/memoryctl.py')],
  ]);
});

test('remembered fallback rechecks the custom runtime and never accepts a broken bundle', async t => {
  const f = recoveryFixture(t);
  fs.unlinkSync(f.customPython);
  f.dialog.showMessageBox = async () => ({ response: 0, checkboxChecked: true });
  await f.desktop.launch();
  f.dialog.showMessageBox = async () => { throw Error('unexpected prompt'); };
  const saved = JSON.parse(fs.readFileSync(f.prefs)).fallbackBackendConfig;
  assert.match(saved, /^[a-f0-9]{64}$/);
  if (process.platform !== 'win32') assert.equal(fs.statSync(f.prefs).mode & 0o777, 0o600);
  assert.equal(fs.readFileSync(f.prefs, 'utf8').includes(f.custom), false);
  await f.desktop.launch();
  assert.equal(JSON.parse(fs.readFileSync(f.prefs)).fallbackBackendConfig, saved);
  assert.equal((await f.desktop.selectBackend()).framework, f.bundled);
  fs.writeFileSync(f.file, JSON.stringify({ framework: f.custom + '-missing' }));
  await assert.rejects(f.desktop.selectBackend(), /unexpected prompt/);
  fs.writeFileSync(f.file, f.config);
  const manifest = path.join(f.bundled, 'scripts/runtime_packages.json');
  fs.renameSync(manifest, manifest + '.bak');
  await assert.rejects(f.desktop.selectBackend(), /环境隔离/);
  fs.renameSync(manifest + '.bak', manifest);
  fs.copyFileSync(f.executable, f.customPython);
  await f.desktop.launch();
  assert.equal((await f.desktop.selectBackend()).framework, f.custom);
  assert.equal(JSON.parse(fs.readFileSync(f.prefs)).fallbackBackendConfig, undefined);
  fs.unlinkSync(f.customPython);
  await assert.rejects(f.desktop.selectBackend(), /unexpected prompt/);
  fs.unlinkSync(f.file);
  fs.unlinkSync(manifest);
  await assert.rejects(f.desktop.selectBackend(), /环境隔离/);
});

test('a normal packaged startup uses the bundle without prompting and keeps a failed launch pending', async t => {
  const f = recoveryFixture(t);
  fs.unlinkSync(f.file);
  f.processes.address = 'unavailable';
  await assert.rejects(f.desktop.launch(), /本地服务地址无效/);
  assert.equal(fs.existsSync(f.prefs), false);
  assert.equal(fs.existsSync(f.receipt), true);
  assert.equal((await f.desktop.selectBackend()).python, f.executable);
  assert.equal(f.prompts.length, 0);
  assert.deepEqual(f.calls, [['manager', f.executable, path.join(f.bundled, 'manager/manager.py')]]);
});

test('package contract rejects omitted, duplicate, redirected and non-package modules', t => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'unimem-package-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const app = makeFakeAppBundle(base, '0.1.99', { sign: false });
  const framework = path.join(app, 'Contents/Resources/framework');
  const manifest = path.join(framework, 'scripts/runtime_packages.json');
  const files = JSON.parse(fs.readFileSync(manifest, 'utf8'));
  for (const bad of [files.slice(1), [...files, files[0]], [...files, 'scripts/unimem/../other.py']]) {
    fs.writeFileSync(manifest, JSON.stringify(bad));
    assert.throws(() => updater.verifyScopeRuntime(framework), /环境隔离/);
  }
  fs.unlinkSync(manifest);
  assert.throws(() => updater.verifyScopeRuntime(framework), /环境隔离/);
  fs.symlinkSync(path.join(__dirname, '../scripts/runtime_packages.json'), manifest);
  assert.throws(() => updater.verifyScopeRuntime(framework), /环境隔离/);
});

test('only allowlisted display settings survive a desktop port change', async t => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'umem-look-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const file = path.join(base, 'prefs.json');
  fs.writeFileSync(file, JSON.stringify({ autoUpdateCheck: false,
    appearance: { 'umem-ui-tone': 'light', 'umem-skill-view': 'invalid', topic: 'ignored' } }));
  const app = { getPath: () => base, setName() {}, requestSingleInstanceLock: () => false, quit() {} };
  const handlers = new Map();
  const ipcMain = { handle: (name, fun) => handlers.set(name, fun) };
  const sender = {};
  const desktop = vm.createContext({
    __dirname, URL, sender,
    require: name => name === 'electron' ? { app, ipcMain } : require(name),
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'main.cjs'), 'utf8'), desktop);
  vm.runInContext("origin = 'http://127.0.0.1:1234'; win = { webContents: sender }; registerAppearanceIpc()", desktop);
  assert.deepEqual({ ...desktop.loadAppearance() }, { 'umem-ui-tone': 'light' });
  const save = handlers.get('umem:appearance');
  const event = { sender, senderFrame: { url: 'http://127.0.0.1:1234/?view=quotas' } };
  assert.equal(await save({ ...event, sender: {} }, 'umem-ui-tone', 'dark'), false);
  assert.equal(await save({ sender, senderFrame: { url: 'http://127.0.0.1:2345/' } }, 'umem-ui-tone', 'dark'), false);
  assert.equal(await save(event, 'umem-ui-tone', 'arbitrary'), false);
  assert.equal(await save(event, 'umem-ui-theme', 'arbitrary'), false);
  assert.equal(await save(event, 'umem-ui-theme', 'classic'), true);
  assert.equal(await save(event, 'umem-ui-query', 'arbitrary'), false);
  assert.equal(await save(event, '__proto__', 'dark'), false);
  assert.equal(await save(event, 'umem-ui-tone', ['dark']), false);
  assert.equal(await save(event, 'umem-ui-language', 'arbitrary'), false);
  vm.runInContext(`
    updater = { getState: () => ({ status: 'idle' }) };
    win.isDestroyed = () => false;
    sender.send = () => {};
    installMenu = () => { sender.menu = formatUpdateMenuLabel(null); };
    rebuildTrayMenu = () => { sender.tray = formatUpdateMenuLabel(null); };
  `, desktop);
  const selected = {
    'umem-ui-language': 'en', 'umem-ui-theme': 'bento', 'umem-ui-tone': 'dark', 'umem-ui-density': 'dense', 'umem-ui-rail': 'small',
    'umem-ui-reduce': '1', 'umem-quota-kind': 'bars', 'umem-skill-view': 'list',
  };
  for (const [key, choice] of Object.entries(selected)) assert.equal(await save(event, key, choice), true);
  assert.equal(sender.menu, 'Check for Updates…');
  assert.equal(sender.tray, 'Check for Updates…');
  assert.deepEqual(JSON.parse(fs.readFileSync(file)), { autoUpdateCheck: false, appearance: selected });
  const store = new Map();
  const launch = () => vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'preload.cjs'), 'utf8'), {
    process: { argv: ['--umem-appearance=' + encodeURIComponent(JSON.stringify(desktop.loadAppearance()))] },
    localStorage: { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) },
    require: () => ({ contextBridge: { exposeInMainWorld() {} }, ipcRenderer: {} }),
  });
  launch();
  assert.deepEqual(Object.fromEntries(store), selected);
  store.set('umem-ui-tone', 'auto');
  launch();
  assert.equal(store.get('umem-ui-tone'), 'auto');
});

test('a hidden draft survives reopening, cancelled quit and attempted update installation', async () => {
  const app = Object.assign(new EventEmitter(), {
    setName() {}, requestSingleInstanceLock: () => true, whenReady: () => new Promise(() => {}),
    getLoginItemSettings: () => ({}),
  });
  const pages = [];
  let visible = false, response = 0, stopped = false, installing = false;
  const wc = Object.assign(new EventEmitter(), {
    setWindowOpenHandler() {}, executeJavaScript: async code => code.includes('hasDraft'),
  });
  const win = Object.assign(new EventEmitter(), {
    webContents: wc, isVisible: () => visible, isMinimized: () => false,
    show() { visible = true; }, hide() { visible = false; }, focus() {},
    loadURL: async url => { pages.push(url); },
  });
  const tray = Object.assign(new EventEmitter(), { setToolTip() {}, setContextMenu() {} });
  const electron = {
    app, BrowserWindow: function () { return win; }, nativeTheme: new EventEmitter(),
    Tray: function () { return tray; }, Menu: { buildFromTemplate: items => items },
    nativeImage: { createFromPath: () => ({ isEmpty: () => false, setTemplateImage() {} }) },
    dialog: {
      showMessageBox: async () => ({ response: 1 }),
      showMessageBoxSync(parent, options) {
        assert.ok(parent.isVisible());
        assert.equal(options.cancelId, 0);
        return response;
      },
    },
  };
  const desktop = vm.createContext({
    __dirname, process: { platform: 'darwin' },
    require: name => name === 'electron' ? electron : require(name),
    service: { stdin: { end() { stopped = true; } } },
    update: { getState: () => ({ status: 'ready' }), beginInstall() { installing = true; } },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'main.cjs'), 'utf8'), desktop);
  vm.runInContext("origin = 'http://127.0.0.1:1234'; backend = service; updater = update", desktop);
  await desktop.createWindow();
  desktop.installTray();
  tray.emit('click');
  assert.equal(visible, true);
  assert.equal(pages.length, 1, 'opening the tray must not navigate away from the editor');
  await desktop.triggerInstallFromUi();
  assert.equal(installing, false);
  const close = () => {
    let prevented = false;
    win.emit('close', { preventDefault() { prevented = true; } });
    assert.ok(prevented && !visible);
  };
  close();
  app.emit('before-quit');
  let discard = false;
  const veto = { preventDefault() { discard = true; } };
  wc.emit('will-prevent-unload', veto);
  assert.equal(discard, false);
  assert.equal(stopped, false);
  close(); // Cancelling quit must restore hide-on-close.
  response = 1;
  app.emit('before-quit');
  wc.emit('will-prevent-unload', veto);
  assert.equal(discard, true);
  app.emit('will-quit');
  assert.equal(stopped, true);
});

test('version parsing, SHA-256 parsing, and URL allowlist', () => {
  assert.equal(updater.isNewerVersion('v0.1.23', '0.1.22'), true);
  assert.equal(updater.isNewerVersion('0.2.0', '0.1.99'), true);
  assert.equal(updater.isNewerVersion('v0.1.22', '0.1.22'), false);
  assert.equal(updater.isNewerVersion('0.1.21', '0.1.22'), false);
  assert.equal(updater.isNewerVersion('invalid', '0.1.22'), false);

  const hex = 'a'.repeat(64);
  assert.equal(updater.parseSha256Digest(`sha256:${hex.toUpperCase()}`), hex);
  assert.equal(updater.parseSha256Digest(`${hex}  Unified-Memory-macOS-arm64.zip\n`), hex);
  assert.equal(updater.parseSha256Digest('not-a-hash'), '');

  assert.equal(updater.isAllowedReleaseUrl('https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.22/a.zip'), true);
  assert.equal(updater.isAllowedReleaseUrl('https://release-assets.githubusercontent.com/some/path'), true);
  assert.equal(updater.isAllowedReleaseUrl('http://github.com/chenwenxinqaq/unified-memory-app'), false);
  assert.equal(updater.isAllowedReleaseUrl('https://evil.example.com/a.zip'), false);
});

test('fetchLatestRelease uses ETag 304 cache and falls back to github web JSON on API 403 rate limit', async () => {
  const cachedRelease = {
    tag: 'v0.1.23',
    version: '0.1.23',
    name: 'Unified Memory 0.1.23',
    notes: 'Cached notes',
    publishedAt: '2026-11-26T00:00:00Z',
    htmlUrl: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/tag/v0.1.23',
    assetName: 'Unified-Memory-macOS-arm64.zip',
    hasAsset: true,
    downloadUrl: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/Unified-Memory-macOS-arm64.zip',
    sha256: 'b'.repeat(64),
    sha256Url: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/Unified-Memory-macOS-arm64.zip.sha256',
    size: 12345,
    source: 'github-api',
  };

  let seenIfNoneMatch = '';
  const cachedRes = await updater.fetchLatestRelease({
    currentVersion: '0.1.22',
    arch: 'arm64',
    cache: { etag: 'W/"abc"', arch: 'arm64', release: cachedRelease },
    fetchImpl: async (_url, opts) => {
      seenIfNoneMatch = opts.headers['If-None-Match'] || '';
      return { status: 304, ok: false, headers: makeHeaders({ etag: 'W/"abc"' }) };
    },
  });
  assert.equal(seenIfNoneMatch, 'W/"abc"');
  assert.equal(cachedRes.fromCache, true);
  assert.equal(cachedRes.release.version, '0.1.23');

  const sha = 'c'.repeat(64);
  const fallbackRes = await updater.fetchLatestRelease({
    currentVersion: '0.1.22',
    arch: 'arm64',
    fetchImpl: async (url) => {
      if (url === updater.LATEST_RELEASE_API) {
        return { status: 403, ok: false, headers: makeHeaders({ 'x-ratelimit-remaining': '0' }) };
      }
      if (url === updater.RELEASES_URL) {
        return {
          status: 200,
          ok: true,
          url: '',
          headers: makeHeaders({}),
          text: async () => JSON.stringify({ id: 1, tag_name: 'v0.1.24' }),
        };
      }
      if (url.endsWith('.sha256')) {
        return {
          status: 200,
          ok: true,
          headers: makeHeaders({}),
          text: async () => `${sha}  Unified-Memory-macOS-arm64.zip\n`,
        };
      }
      throw new Error(`unexpected url ${url}`);
    },
  });
  assert.equal(fallbackRes.release.version, '0.1.24');
  assert.equal(fallbackRes.release.source, 'github-web');
  assert.equal(fallbackRes.release.sha256, sha);
});

test('downloadAsset streams, verifies SHA-256, reuses valid cache, and rejects bad digest or untrusted redirect', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'umem-dl-test-'));
  try {
    const payload = Buffer.from('hello unified memory update zip payload');
    const digest = crypto.createHash('sha256').update(payload).digest('hex');
    const dest = path.join(tmp, 'Unified-Memory-macOS-arm64.zip');
    let fetchCalls = 0;
    const progressEvents = [];

    const fakeFetch = async () => {
      fetchCalls++;
      return {
        ok: true,
        status: 200,
        url: 'https://release-assets.githubusercontent.com/asset.zip',
        headers: makeHeaders({ 'content-length': payload.length }),
        body: makeByteStream([payload.subarray(0, 12), payload.subarray(12)]),
      };
    };

    const res1 = await updater.downloadAsset({
      url: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/Unified-Memory-macOS-arm64.zip',
      destPath: dest,
      expectedSha256: digest,
      expectedSize: payload.length,
      fetchImpl: fakeFetch,
      onProgress: p => progressEvents.push(p),
    });
    assert.equal(res1.reused, false);
    assert.equal(res1.sha256, digest);
    assert.equal(fetchCalls, 1);
    assert.ok(progressEvents.some(p => p.percent === 100));

    const res2 = await updater.downloadAsset({
      url: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/Unified-Memory-macOS-arm64.zip',
      destPath: dest,
      expectedSha256: digest,
      expectedSize: payload.length,
      fetchImpl: fakeFetch,
    });
    assert.equal(res2.reused, true);
    assert.equal(fetchCalls, 1);

    const badDest = path.join(tmp, 'bad.zip');
    await assert.rejects(
      updater.downloadAsset({
        url: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/Unified-Memory-macOS-arm64.zip',
        destPath: badDest,
        expectedSha256: '0'.repeat(64),
        fetchImpl: fakeFetch,
        maxRetries: 0,
      }),
      /SHA-256 校验失败/
    );
    assert.equal(fs.existsSync(badDest), false);

    await assert.rejects(
      updater.downloadAsset({
        url: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/Unified-Memory-macOS-arm64.zip',
        destPath: path.join(tmp, 'evil.zip'),
        fetchImpl: async () => ({
          ok: true,
          status: 200,
          url: 'https://evil.example.com/payload.zip',
          headers: makeHeaders({}),
          body: makeByteStream([payload]),
        }),
        maxRetries: 0,
      }),
      /重定向到非官方地址/
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('inspectInstallTarget detects AppTranslocation, Volumes, dev-mode, and permission issues', () => {
  assert.equal(
    updater.inspectInstallTarget({
      execPath: '/Applications/Unified Memory.app/Contents/MacOS/Unified Memory',
      platform: 'darwin',
      isPackaged: true,
      accessCheck: () => {},
    }).canReplaceInPlace,
    true
  );
  assert.equal(
    updater.inspectInstallTarget({
      execPath: '/private/var/folders/x/AppTranslocation/ABC/d/Unified Memory.app/Contents/MacOS/Unified Memory',
      platform: 'darwin',
      isPackaged: true,
      accessCheck: () => {},
    }).reason,
    'translocated'
  );
  assert.equal(
    updater.inspectInstallTarget({
      execPath: '/Volumes/Unified Memory/Unified Memory.app/Contents/MacOS/Unified Memory',
      platform: 'darwin',
      isPackaged: true,
      accessCheck: () => {},
    }).reason,
    'readonly-volume'
  );
  assert.equal(
    updater.inspectInstallTarget({
      execPath: '/Applications/Unified Memory.app/Contents/MacOS/Unified Memory',
      platform: 'darwin',
      isPackaged: true,
      accessCheck: () => { throw new Error('EACCES'); },
    }).reason,
    'permission-denied'
  );
  assert.equal(
    updater.inspectInstallTarget({
      execPath: '/usr/local/bin/electron',
      platform: 'darwin',
      isPackaged: false,
      accessCheck: () => {},
    }).reason,
    'dev-mode'
  );
});

test('update controller coalesces checks, keeps silent failures quiet, and respects skip/backoff', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'umem-ctrl-test-'));
  try {
    const prefsPath = path.join(tmp, 'prefs.json');
    let now = 1_700_000_000_000;
    let apiCalls = 0;
    let failMode = false;
    const ctrl = updater.createUpdateController({
      currentVersion: '0.1.22',
      arch: 'arm64',
      platform: 'darwin',
      isPackaged: true,
      execPath: '/Applications/Unified Memory.app/Contents/MacOS/Unified Memory',
      cacheRoot: path.join(tmp, 'updates'),
      logFile: path.join(tmp, 'updater.log'),
      resultFile: path.join(tmp, 'update-result.json'),
      readPrefs: () => updater.readJsonSafe(prefsPath, {}),
      writePrefs: patch => updater.writeJsonAtomic(prefsPath, { ...updater.readJsonSafe(prefsPath, {}), ...patch }),
      nowFn: () => now,
      fetchImpl: async () => {
        apiCalls++;
        await new Promise(r => setTimeout(r, 20));
        if (failMode) throw new Error('offline');
        return {
          ok: true,
          status: 200,
          headers: makeHeaders({ etag: 'W/"v23"' }),
          json: async () => ({
            tag_name: 'v0.1.23',
            name: 'Unified Memory 0.1.23',
            body: 'Fixes auto-updater',
            html_url: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/tag/v0.1.23',
            assets: [{
              name: 'Unified-Memory-macOS-arm64.zip',
              size: 100,
              digest: 'sha256:' + 'd'.repeat(64),
              browser_download_url: 'https://github.com/chenwenxinqaq/unified-memory-app/releases/download/v0.1.23/Unified-Memory-macOS-arm64.zip',
            }],
          }),
        };
      },
    });

    const [r1, r2] = await Promise.all([
      ctrl.checkForUpdates({ manual: false }),
      ctrl.checkForUpdates({ manual: false }),
    ]);
    assert.equal(apiCalls, 1);
    assert.equal(r1.newer, true);
    assert.equal(r2.snapshot.latestVersion, '0.1.23');

    ctrl.skipVersion('v0.1.23');
    const skippedCheck = await ctrl.checkForUpdates({ manual: false });
    assert.equal(skippedCheck.skipped, true);

    // Manual check clears skippedVersion for the same version.
    const manualCheck = await ctrl.checkForUpdates({ manual: true });
    assert.equal(manualCheck.skipped, false);
    assert.equal(manualCheck.snapshot.skippedVersion, '');

    // Background failure must not surface an error banner; error retry backoff kicks in.
    failMode = true;
    now += 25 * 60 * 60 * 1000;
    assert.equal(ctrl.shouldRunScheduledCheck(), true);
    const silentErr = await ctrl.checkForUpdates({ manual: false });
    assert.ok(silentErr.error);
    assert.notEqual(ctrl.getState().status, 'error');
    assert.equal(ctrl.shouldRunScheduledCheck(), false);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('macOS stageMacApp + atomic installer swap and automatic rollback on bad signature', { skip: process.platform !== 'darwin' }, async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'umem-swap-test-'));
  try {
    const targetDir = path.join(tmp, 'Apps');
    const buildDir = path.join(tmp, 'Build');
    fs.mkdirSync(targetDir, { recursive: true });
    fs.mkdirSync(buildDir, { recursive: true });

    const targetApp = makeFakeAppBundle(targetDir, '0.1.22');
    const newApp = makeFakeAppBundle(buildDir, '0.1.99');
    const zipPath = path.join(tmp, 'Unified-Memory-macOS-arm64.zip');
    execFileSync('/usr/bin/ditto', ['-c', '-k', '--sequesterRsrc', '--keepParent', newApp, zipPath]);

    // Wrong expected version fails and cleans up staging dir.
    const badStageDir = path.join(tmp, 'stage-bad');
    await assert.rejects(
      updater.stageMacApp({ zipPath, stagingDir: badStageDir, expectedVersion: '0.1.98' }),
      /版本不匹配/
    );
    assert.equal(fs.existsSync(badStageDir), false);

    // Valid staging succeeds.
    const stageDir = path.join(tmp, 'stage-ok');
    const staged = await updater.stageMacApp({ zipPath, stagingDir: stageDir, expectedVersion: '0.1.99' });
    assert.equal(staged.bundleVersion, '0.1.99');

    // Spawn a short-lived dummy process to simulate the exiting app PID.
    const sleeper = spawn('/bin/sleep', ['0.4']);
    const resultFile = path.join(tmp, 'update-result.json');
    const logFile = path.join(tmp, 'updater.log');
    const { child } = updater.launchMacInstaller({
      stagedApp: staged.stagedApp,
      targetApp,
      oldPid: sleeper.pid,
      resultFile,
      logFile,
      scriptDir: tmp,
      fromVersion: '0.1.22',
      toVersion: '0.1.99',
      verifyCodesign: true,
      relaunch: false,
    });
    child.ref();
    await new Promise(resolve => child.once('exit', resolve));
    const res = updater.consumeUpdateResult(resultFile);
    assert.equal(res.status, 'updated');
    assert.equal(res.to, '0.1.99');
    assert.equal(fs.existsSync(resultFile), false);
    assert.match(
      fs.readFileSync(path.join(targetApp, 'Contents', 'Resources', 'framework', 'manager', 'manager.py'), 'utf8'),
      /# marker 0\.1\.99/
    );

    // Now test rollback: tamper with staged app after staging so post-swap codesign fails.
    const stageDir2 = path.join(tmp, 'stage-tampered');
    const staged2 = await updater.stageMacApp({ zipPath, stagingDir: stageDir2, expectedVersion: '0.1.99' });
    fs.writeFileSync(
      path.join(staged2.stagedApp, 'Contents', 'Resources', 'framework', 'manager', 'manager.py'),
      '# tampered after signing\n',
      'utf8'
    );
    const sleeper2 = spawn('/bin/sleep', ['0.2']);
    const { child: child2 } = updater.launchMacInstaller({
      stagedApp: staged2.stagedApp,
      targetApp,
      oldPid: sleeper2.pid,
      resultFile,
      logFile,
      scriptDir: tmp,
      fromVersion: '0.1.99',
      toVersion: '0.2.0',
      verifyCodesign: true,
      relaunch: false,
    });
    child2.ref();
    await new Promise(resolve => child2.once('exit', resolve));
    const rollbackRes = updater.consumeUpdateResult(resultFile);
    assert.equal(rollbackRes.status, 'rolled_back');
    // Target app must still be intact v0.1.99!
    assert.match(
      fs.readFileSync(path.join(targetApp, 'Contents', 'Resources', 'framework', 'manager', 'manager.py'), 'utf8'),
      /# marker 0\.1\.99/
    );
    execFileSync('/usr/bin/codesign', ['--verify', '--deep', '--strict', targetApp]);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('post-update notice keeps installed version and local highlights across configuration checks', () => {
  const notices = ['checking', 'verified', 'error'].map(stage =>
    updater.postUpgradeNotice('0.1.39', '0.1.38', stage));
  for (const item of notices) {
    assert.equal(item.receipt.title, 'updated');
    assert.equal(item.receipt.release, '0.1.39');
    assert.match(item.message, /v0\.1\.38 → v0\.1\.39/);
    assert.match(item.highlight, /恢复旧版读写趋势/);
  }
  assert.match(notices[0].detail, /正在核对/);
  assert.match(notices[1].detail, /重启.*重连 MCP/);
  assert.equal(notices[2].kind, 'error');
  assert.match(notices[2].detail, /尚未核实/);
  const bento = updater.postUpgradeNotice('0.1.51', '0.1.50', 'verified');
  assert.equal(bento.receipt.release, '0.1.51');
  assert.match(bento.highlight, /显示与快捷键.*经典.*Bento.*未设置过历史会话回查.*升级后默认跨项目.*客户端接入/);
  const passages = updater.postUpgradeNotice('0.1.50', '0.1.49', 'verified');
  assert.match(passages.highlight, /行号.*4,000.*full=true/);
  const components = updater.postUpgradeNotice('0.1.49', '0.1.48', 'verified');
  assert.match(components.highlight, /全局配置.*静默复盘.*Codex/);
  const routing = updater.postUpgradeNotice('0.1.48', '0.1.47', 'verified');
  assert.match(routing.message, /v0\.1\.47 → v0\.1\.48/);
  assert.match(routing.highlight, /共享与同步.*记忆库描述.*个人库/);
  const languages = updater.postUpgradeNotice('0.1.47', '0.1.46', 'verified');
  assert.match(languages.message, /v0\.1\.46 → v0\.1\.47/);
  assert.match(languages.highlight, /显示与快捷键.*简体中文.*English.*跟随系统/);
  const cross = updater.postUpgradeNotice('0.1.46', '0.1.45', 'verified');
  assert.match(cross.message, /v0\.1\.45 → v0\.1\.46/);
  assert.match(cross.highlight, /Agent.*跨项目.*默认关闭.*排除目录/);
  const evidence = updater.postUpgradeNotice('0.1.45', '0.1.44', 'verified');
  assert.match(evidence.message, /v0\.1\.44 → v0\.1\.45/);
  assert.match(evidence.highlight, /会话查证.*默认关闭.*项目.*来源/);
  const refresh = updater.postUpgradeNotice('0.1.44', '0.1.43', 'verified');
  assert.match(refresh.message, /v0\.1\.43 → v0\.1\.44/);
  assert.match(refresh.highlight, /并排.*分栏编辑.*套餐额度/);
  const unknown = updater.postUpgradeNotice('1.2.3', 'bad', 'verified');
  assert.equal(unknown.message, '更新完成 · v1.2.3');
  assert.equal(unknown.highlight, '');
  assert.match(updater.postUpgradeNotice('0.1.38', '0.1.39', 'verified').message, /^当前版本/);
});

test('the running app version takes precedence over stale installer receipts', () => {
  const result = { from: '0.1.37', to: '0.1.38', status: 'updated' };
  const startup = (current, previous, receipt) => updater.postUpgradeState(current, previous, receipt);
  assert.equal(startup('0.1.38', '', result).check, true);
  assert.equal(startup('0.1.39', '0.1.39', result).notice, undefined);
  for (const receipt of [{}, null, result, {...result, status:'rolled_back'}, {...result, status:'failed'}]) {
    const state = startup('0.1.39', '0.1.38', receipt);
    assert.equal(state.check, true);
    assert.match(state.notice.message, /v0\.1\.38 → v0\.1\.39/);
  }
  const rollback = startup('0.1.37', '0.1.37', {...result, status:'rolled_back'});
  assert.equal(rollback.check, false);
  assert.match(rollback.notice.message, /回滚/);
  assert.equal(rollback.notice.receipt.title, 'rolled_back');
  assert.equal(startup('0.1.38', '', undefined).notice, undefined);
});

test('post-update CLI uses only the installed helper and validates its receipt', async () => {
  const run = async (program, argv, options) => {
    assert.equal(program, '/bundle/umem-python');
    assert.deepEqual(argv, ['-I', '-B', '/bundle/sync_cli.py', '0.1.41']);
    assert.equal(options.cwd, '/bundle');
    return { stdout: JSON.stringify({status: 'updated', version: '0.1.41'}) };
  };
  assert.equal(await updater.syncStandaloneCli('/bundle', '0.1.41', run), 'updated');
  for (const payload of [{status:'updated'}, {status:'current', version:'0.1.40'},
                         {status:'newer', version:'0.1.39'}, {status:'unknown'}]) {
    await assert.rejects(updater.syncStandaloneCli('/bundle', '0.1.41',
      async () => ({stdout:JSON.stringify(payload)})), /版本未核实/);
  }
  const notice = (cli, phase='verified') => updater.postUpgradeNotice('0.1.41', '0.1.40', phase, cli);
  assert.match(notice('updated').detail, /CLI 已同步/);
  assert.match(notice('newer').detail, /较新/);
  assert.doesNotMatch(notice('absent').detail, /CLI/);
  assert.equal(notice('protected').kind, 'error');
  assert.match(notice('protected').detail, /保留/);
  assert.match(notice('error').message, /CLI 待核对/);
  assert.equal(notice('error', 'checking').kind, 'error');
  assert.equal(notice('updated', 'error').kind, 'error');
});

test('startup syncs once on upgrade, retains the receipt until done and never follows a rollback', async t => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'unimem-cli-sync-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const current = '0.1.41';
  const resources = path.join(makeFakeAppBundle(base, current, { sign:false }), 'Contents/Resources');
  const selected = { framework:path.join(resources, 'framework'), python:path.join(resources, 'umem-python') };
  const prefs = path.join(base, 'prefs.json');
  const receipt = path.join(base, 'update-result.json');
  const app = { isPackaged:true, getVersion:()=>current, getPath:()=>base, setName(){},
    requestSingleInstanceLock:()=>false, quit(){} };
  const notices = [];
  let calls = 0;
  let fail = false;
  const desktop = vm.createContext({
    __dirname, process:{ platform:'darwin', resourcesPath:'/installed/resources' },
    ctrl:{ setNotice:n=>notices.push(n), getState:()=>({notice:notices.at(-1)}) },
    require(name) {
      if (name === 'electron') return {app};
      if (name === 'node:child_process') return {
        execFile(_python, _args, _options, done) { done(null, JSON.stringify({ok:true, findings:[]})); },
      };
      if (name === './updater.cjs') return {...updater, syncStandaloneCli:async (root, target) => {
        calls++;
        assert.equal(root, '/installed/resources');
        assert.equal(target, current);
        if (fail) throw new Error('failed probe');
        assert.equal(fs.existsSync(receipt), true);
        return 'updated';
      }};
      return require(name);
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'main.cjs'), 'utf8'), desktop);
  vm.runInContext('updater = ctrl', desktop);
  const start = async () => {
    const finish = await desktop.preparePostUpdate();
    finish(selected);
  };
  await start();
  assert.equal(calls, 0, 'first launch is not an upgrade');
  fs.writeFileSync(prefs, JSON.stringify({lastInstalledVersion:'0.1.40'}));
  fs.writeFileSync(receipt, JSON.stringify({status:'updated',from:'0.1.40',to:current}));
  const finish = await desktop.preparePostUpdate();
  assert.equal(calls, 1);
  assert.equal(fs.existsSync(receipt), true, 'keep receipt until a manager starts');
  assert.equal(JSON.parse(fs.readFileSync(prefs)).lastInstalledVersion, '0.1.40');
  finish(selected);
  assert.equal(notices.at(-1).kind, 'success');
  assert.equal(notices.at(-1).receipt.phase, 'verified');
  assert.match(notices.at(-1).detail, /CLI 已同步/);
  assert.equal(fs.existsSync(receipt), false);
  await start();
  assert.equal(calls, 1);
  fs.writeFileSync(prefs, JSON.stringify({lastInstalledVersion:'0.1.42'}));
  await start();
  fs.writeFileSync(receipt, JSON.stringify({status:'rolled_back',from:current}));
  await start();
  assert.equal(calls, 1);
  fail = true;
  fs.writeFileSync(prefs, JSON.stringify({lastInstalledVersion:'0.1.39'}));
  await start();
  assert.equal(calls, 2, 'manual app replacement also syncs the CLI');
  assert.equal(notices.at(-1).kind, 'error');
  assert.match(notices.at(-1).detail, /umem version/);
});
