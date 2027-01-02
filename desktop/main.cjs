'use strict';

const { app, BrowserWindow, Menu, Tray, clipboard, dialog, ipcMain, nativeImage, nativeTheme, net, screen, session, shell } = require('electron');
const { execFile, spawn } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const {
  RELEASES_URL,
  REPO_URL,
  consumeUpdateResult,
  createUpdateController,
  isNewerVersion,
  syncStandaloneCli,
  postUpgradeNotice,
  postUpgradeState,
  pruneOldUpdateDirs,
  readJsonSafe,
  verifyScopeRuntime,
  writeJsonAtomic,
} = require('./updater.cjs');

app.setName('Unified Memory');
const UPDATE_CHECK_POLL_MS = 6 * 60 * 60 * 1000;
let win;
let backend;
let origin;
let quitting = false;
let tray;
let rebuildTrayMenu = () => {};
let openedAtLogin = false;
let updater;
let lastMenuKey = '';

function prefsFile() { return path.join(app.getPath('userData'), 'prefs.json'); }
function updateCacheRoot() { return path.join(app.getPath('userData'), 'updates'); }
function updateResultFile() { return path.join(app.getPath('userData'), 'update-result.json'); }
function updateLogFile() { return path.join(app.getPath('userData'), 'updater.log'); }

function readPrefs() {
  return readJsonSafe(prefsFile(), {});
}

function writePrefs(patch) {
  writeJsonAtomic(prefsFile(), { ...readPrefs(), ...patch });
}

function messageBox(options) {
  return win?.isVisible() ? dialog.showMessageBox(win, options) : dialog.showMessageBox(options);
}

function autoUpdateCheckEnabled() { return readPrefs().autoUpdateCheck !== false; }

function openSafeExternal(targetUrl) {
  const isRepo = typeof targetUrl === 'string' && (targetUrl === REPO_URL || targetUrl.startsWith(REPO_URL + '/'));
  const url = isRepo ? targetUrl : RELEASES_URL;
  return shell.openExternal(url);
}

let language = 'zh-CN';

function localized(chinese, english) {
  const useEnglish = language === 'en' || (language === 'auto' && !/^zh(?:-|$)/i.test(app.getLocale()));
  return useEnglish ? english : chinese;
}

function formatUpdateMenuLabel(state) {
  if (!state) return localized('检查更新…', 'Check for Updates…');
  if (state.status === 'checking') return localized('正在检查更新…', 'Checking for Updates…');
  if (state.status === 'downloading') return localized('正在下载更新…', 'Downloading Update…');
  if (state.status === 'verifying') return localized('正在校验更新包…', 'Verifying Update…');
  if (state.status === 'ready') return localized(`重启并安装 ${state.latestVersion}…`, `Restart and Install ${state.latestVersion}…`);
  if (state.status === 'installing') return localized('正在安装更新…', 'Installing Update…');
  if (state.status === 'available' && state.latestVersion) return localized(`发现新版本 ${state.latestVersion}…`, `Version ${state.latestVersion} Available…`);
  return localized('检查更新…', 'Check for Updates…');
}

function syncUpdateChrome(state) {
  if (win && !win.isDestroyed()) {
    win.webContents.send('umem:update-state', state);
  }
  if (tray) {
    if (state.status === 'downloading' && typeof state.progress?.percent === 'number') {
      tray.setToolTip(localized(`Unified Memory · 正在下载 ${state.latestVersion} (${state.progress.percent}%)`, `Unified Memory · Downloading ${state.latestVersion} (${state.progress.percent}%)`));
    } else if (state.status === 'ready' && state.latestVersion) {
      tray.setToolTip(localized(`Unified Memory · 新版本 ${state.latestVersion} 已就绪，点击重启安装`, `Unified Memory · ${state.latestVersion} ready. Click to restart and install.`));
    } else if (state.status === 'available' && state.latestVersion) {
      tray.setToolTip(localized(`Unified Memory · 发现新版本 ${state.latestVersion}`, `Unified Memory · ${state.latestVersion} available`));
    } else {
      tray.setToolTip('Unified Memory');
    }
  }
  const label = formatUpdateMenuLabel(state);
  const key = `${language}|${label}|${state.autoCheck ? 1 : 0}`;
  if (key !== lastMenuKey) {
    lastMenuKey = key;
    if (origin) {
      installMenu();
      rebuildTrayMenu();
    }
  }
}

function ensureUpdater() {
  if (updater) return updater;
  updater = createUpdateController({
    currentVersion: app.getVersion(),
    arch: process.arch,
    platform: process.platform,
    isPackaged: app.isPackaged,
    execPath: process.execPath,
    cacheRoot: updateCacheRoot(),
    logFile: updateLogFile(),
    resultFile: updateResultFile(),
    readPrefs,
    writePrefs,
    fetchImpl: (url, opts) => net.fetch(url, opts),
    onStateChange: syncUpdateChrome,
  });
  return updater;
}

function formatReleaseNotesExcerpt(notes) {
  const clean = String(notes || '').trim();
  if (!clean) return '';
  const lines = clean.split(/\r?\n/).filter(Boolean).slice(0, 8).join('\n');
  return lines.length > 420 ? `${lines.slice(0, 420)}…` : lines;
}

async function triggerInstallFromUi() {
  const ctrl = ensureUpdater();
  const state = ctrl.getState();
  if (state.status !== 'ready') return state;
  try {
    // The installer starts an external helper and enforces a shutdown timeout.
    // Refuse to start it until the user has explicitly saved or discarded edits.
    if (win && await win.webContents.executeJavaScript('window.__umemUi?.hasDraft?.()')) {
      await messageBox({
        type: 'info', message: localized('还有未保存的记忆', 'Unsaved memories'),
        detail: localized('请先保存或取消编辑，再安装更新。', 'Save or discard your changes before installing the update.'), buttons: [localized('继续编辑', 'Keep Editing')]
      });
      return ctrl.getState();
    }
    ctrl.beginInstall({ oldPid: process.pid, backendPid: backend?.pid || '' });
    quitting = true;
    try { backend?.stdin.end(); } catch {}
    setTimeout(() => app.quit(), 120);
    const forceExit = setTimeout(() => {
      try { if (backend && backend.exitCode === null) backend.kill('SIGKILL'); } catch {}
      app.exit(0);
    }, 5000);
    forceExit.unref?.();
    return ctrl.getState();
  } catch (error) {
    const msg = String(error?.message || error || localized('启动安装程序失败', 'Could not start the installer'));
    await messageBox({
      type: 'warning',
      message: localized('无法自动替换应用', 'Could not replace the app automatically'),
      detail: localized(`${msg}\n\n你也可以前往 GitHub 发布页手动下载安装，记忆库数据不受影响。`,
        `${msg}\n\nYou can install manually from GitHub Releases. Your library stays intact.`),
      buttons: [localized('前往发布页', 'Open Releases'), localized('关闭', 'Close')],
      defaultId: 0,
      cancelId: 1,
    }).then(({ response }) => {
      if (response === 0) openSafeExternal(state.releaseUrl);
    });
    return ctrl.getState();
  }
}

async function handleUpdateMenuClick() {
  const ctrl = ensureUpdater();
  const current = ctrl.getState();
  if (current.status === 'ready') {
    const { response } = await messageBox({
      type: 'info',
      buttons: [localized('立即重启并安装', 'Restart and Install'), localized('稍后', 'Later')],
      defaultId: 0,
      cancelId: 1,
      message: localized(`Unified Memory ${current.latestVersion} 已校验就绪`, `Unified Memory ${current.latestVersion} verified`),
      detail: localized('应用将自动退出、原子替换程序包并重新打开。记忆库数据不会受任何影响；若替换失败会自动回滚到当前版本。', 'The app will quit, replace the current version and reopen. Your library stays intact. If installation fails, the current version is restored.'),
    });
    if (response === 0) await triggerInstallFromUi();
    return;
  }
  if (current.status === 'downloading' || current.status === 'verifying' || current.status === 'installing') {
    showWindow();
    return;
  }
  await checkForUpdates(true);
}

// Only release metadata is requested from GitHub; memory content never leaves the machine here.
async function checkForUpdates(manual) {
  const ctrl = ensureUpdater();
  const result = await ctrl.checkForUpdates({ manual: Boolean(manual) });
  const state = result.snapshot;
  if (!manual) {
    return result;
  }
  if (result.error) {
    const { response } = await messageBox({
      type: 'warning',
      buttons: [localized('重试', 'Retry'), localized('打开发布页', 'Open Releases'), localized('关闭', 'Close')],
      defaultId: 0,
      cancelId: 2,
      message: localized('暂时无法检查更新', 'Could not check for updates'),
      detail: localized(`${result.error}\n\n如果当前网络受限，可以直接打开发布页或检查系统代理设置。`,
        `${result.error}\n\nOpen Releases or check your proxy settings if network access is restricted.`),
    });
    if (response === 0) return checkForUpdates(true);
    if (response === 1) openSafeExternal(RELEASES_URL);
    return result;
  }
  if (!result.newer) {
    await messageBox({
      type: 'info',
      message: localized('已是最新版本', 'You’re up to date'),
      detail: localized(`当前版本 ${state.currentVersion}。`, `Current version ${state.currentVersion}.`),
    });
    return result;
  }
  const notes = formatReleaseNotesExcerpt(state.releaseNotes);
  if (state.status === 'ready') {
    const { response } = await messageBox({
      type: 'info',
      buttons: [localized('立即重启并安装', 'Restart and Install'), localized('稍后', 'Later')],
      defaultId: 0,
      cancelId: 1,
      message: localized(`Unified Memory ${state.latestVersion} 已下载就绪`, `Unified Memory ${state.latestVersion} downloaded`),
      detail: localized(`当前版本 ${state.currentVersion}。${notes ? '\n\n' + notes : ''}`,
        `Current version ${state.currentVersion}. ${notes ? '\n\n' + notes : ''}`),
    });
    if (response === 0) await triggerInstallFromUi();
    return result;
  }
  if (state.canAutoInstall) {
    const { response } = await messageBox({
      type: 'info',
      buttons: [localized('立即下载并更新', 'Download and Update'), localized('查看发布页', 'View Releases'), localized('跳过此版本', 'Skip This Version'), localized('稍后', 'Later')],
      defaultId: 0,
      cancelId: 3,
      message: localized(`Unified Memory ${state.latestVersion} 已发布`, `Unified Memory ${state.latestVersion} is available`),
      detail: localized(`当前版本 ${state.currentVersion}。应用将校验下载包及签名，重启时同步已安装的官方独立 CLI。${notes ? '\n\n' + notes : ''}`,
        `Current version ${state.currentVersion}. The app will verify the package and signature, then update the official standalone CLI at restart if installed.${notes ? '\n\n' + notes : ''}`),
    });
    if (response === 0) {
      await showWindow();
      const done = await ctrl.downloadUpdate();
      if (done.status === 'ready') {
        const prompt = await messageBox({
          type: 'info',
          buttons: [localized('立即重启并安装', 'Restart and Install'), localized('稍后', 'Later')],
          defaultId: 0,
          cancelId: 1,
          message: localized(`Unified Memory ${done.latestVersion} 已校验完成`, `Unified Memory ${done.latestVersion} verified`),
          detail: localized('重启后将同步已安装的官方独立 CLI，记忆库不受影响。', 'Restarting also updates the official standalone CLI if installed. Your library stays intact.'),
        });
        if (prompt.response === 0) await triggerInstallFromUi();
      }
    } else if (response === 1) {
      openSafeExternal(state.releaseUrl);
    } else if (response === 2) {
      ctrl.skipVersion(state.latestTag);
    }
    return result;
  }
  const { response } = await messageBox({
    type: 'info',
    buttons: [localized('前往发布页下载', 'Download from Releases'), localized('跳过此版本', 'Skip This Version'), localized('稍后', 'Later')],
    defaultId: 0,
    cancelId: 2,
    message: localized(`Unified Memory ${state.latestVersion} 已发布`, `Unified Memory ${state.latestVersion} is available`),
    detail: localized(`当前版本 ${state.currentVersion}。${state.installBlockDetail}${notes ? '\n\n' + notes : ''}`,
        `Current version ${state.currentVersion}. ${state.installBlockDetail}${notes ? '\n\n' + notes : ''}`),
  });
  if (response === 0) openSafeExternal(state.releaseUrl);
  if (response === 1) ctrl.skipVersion(state.latestTag);
  return result;
}

function scheduleUpdateChecks() {
  if (!app.isPackaged) return;
  const ctrl = ensureUpdater();
  const run = () => {
    if (ctrl.shouldRunScheduledCheck()) {
      checkForUpdates(false).catch(() => {});
    }
  };
  setTimeout(run, 15000);
  setInterval(run, UPDATE_CHECK_POLL_MS);
}

function runPostUpgradeSync(current, previous, cli, selected) {
  const ctrl = ensureUpdater();
  const warn = () => ctrl.setNotice(postUpgradeNotice(current, previous, 'error', cli));
  try {
    const { framework, python } = selected;
    verifyScopeRuntime(framework);
    const script = path.join(framework, 'scripts', 'memoryctl.py');
    if (!fs.existsSync(script)) return warn();
    execFile(python, ['-B', script, 'doctor', '--fix', '--json'], {
      cwd: framework,
      timeout: 30000,
      env: {
        ...process.env,
        ...(app.isPackaged ? { UNIFIED_MEMORY_GIT_HOME: path.join(process.resourcesPath, 'git') } : {}),
        PYTHONDONTWRITEBYTECODE: '1',
      },
    }, (error, stdout) => {
      if (error) return warn();
      try {
        const report = JSON.parse(stdout);
        if (!report.ok || report.findings.some(f => f.area === 'launcher' || f.area.startsWith('agent:'))) {
          return warn();
        }
        // Respect dismissal during verification, but always report a failure.
        if (ctrl.getState().notice) ctrl.setNotice(postUpgradeNotice(current, previous, 'verified', cli));
      } catch {
        warn();
      }
    });
  } catch {
    warn();
  }
}

async function preparePostUpdate() {
  const ctrl = ensureUpdater();
  const current = app.getVersion();
  const prefs = readPrefs();
  const previous = typeof prefs.lastInstalledVersion === 'string' ? prefs.lastInstalledVersion : '';
  const result = readJsonSafe(updateResultFile(), null);
  const { check, from, notice } = postUpgradeState(current, app.isPackaged ? previous : '', result);
  let cli = 'absent';
  if (check && app.isPackaged && process.platform === 'darwin' && isNewerVersion(current, from)) {
    // Keep the receipt and old version until the swap finishes. An interrupted
    // startup can resume on relaunch without reinstalling a completed upgrade.
    try {
      cli = await syncStandaloneCli(process.resourcesPath, current);
    } catch {
      cli = 'error';
    }
    try {
      fs.appendFileSync(updateLogFile(), `[updater] standalone CLI ${current} ${cli}\n`);
    } catch { /* An unwritable log must not block application startup. */ }
  }
  // Keep the receipt if the user declines recovery or the manager never listens.
  return selected => {
    if (notice) ctrl.setNotice(check ? postUpgradeNotice(current, from, 'checking', cli) : notice);
    if (app.isPackaged && (previous !== current || prefs.fallbackBackendConfig !== selected.rememberConfig)) {
      writePrefs({ lastInstalledVersion: current, fallbackBackendConfig: selected.rememberConfig });
    }
    consumeUpdateResult(updateResultFile());
    if (check) {
      pruneOldUpdateDirs(updateCacheRoot(), '');
      runPostUpgradeSync(current, from, cli, selected);
    }
  };
}

function registerUpdateIpc() {
  const guardSender = event => {
    try {
      return Boolean(origin && event?.senderFrame?.url && new URL(event.senderFrame.url).origin === origin);
    } catch {
      return false;
    }
  };
  const wrap = handler => async (event, ...args) => {
    if (!guardSender(event)) throw new Error('Forbidden');
    return handler(...args);
  };
  ipcMain.handle('umem:update-state', wrap(() => ensureUpdater().getState()));
  ipcMain.handle('umem:update-check', wrap(async () => (await ensureUpdater().checkForUpdates({ manual: true })).snapshot));
  ipcMain.handle('umem:update-download', wrap(() => ensureUpdater().downloadUpdate()));
  ipcMain.handle('umem:update-cancel', wrap(() => {
    ensureUpdater().cancelDownload();
    return ensureUpdater().getState();
  }));
  ipcMain.handle('umem:update-install', wrap(() => triggerInstallFromUi()));
  ipcMain.handle('umem:update-skip', wrap(version => ensureUpdater().skipVersion(version)));
  ipcMain.handle('umem:update-open-page', wrap(url => {
    openSafeExternal(url);
    return true;
  }));
  ipcMain.handle('umem:update-open-log', wrap(() => {
    const file = updateLogFile();
    if (fs.existsSync(file)) shell.showItemInFolder(file);
    else shell.openPath(app.getPath('userData'));
    return true;
  }));
  ipcMain.handle('umem:update-dismiss-notice', wrap(() => ensureUpdater().setNotice(null)));
  ipcMain.handle('umem:choose-session-project', wrap(async () => {
    const result = await dialog.showOpenDialog(win, { title: localized('选择查证项目', 'Choose a Project to Search'), properties: ['openDirectory'] });
    return result.canceled ? '' : (result.filePaths[0] || '');
  }));
  ipcMain.handle('umem:copy-text', wrap((text) => {
    clipboard.writeText(String(text ?? ''));
    return true;
  }));
}

// Each desktop launch has a new loopback origin. Only these visual choices
// may cross sessions. Keep the ephemeral browser partition for all other data.
const appearanceChoices = new Map([
  ['umem-ui-language', ['zh-CN', 'en', 'auto']],
  ['umem-ui-theme', ['classic', 'bento']],
  ['umem-ui-tone', ['light', 'dark', 'auto']],
  ['umem-ui-density', ['regular', 'dense']],
  ['umem-ui-rail', ['full', 'small']],
  ['umem-ui-reduce', ['0', '1']],
  ['umem-quota-kind', ['line', 'bars']],
  ['umem-skill-view', ['grid', 'list']],
]);

function loadAppearance() {
  const values = {};
  try {
    const saved = readPrefs().appearance;
    for (const [key, choices] of appearanceChoices) {
      if (choices.includes(saved?.[key])) values[key] = saved[key];
    }
  } catch { /* Starting with the defaults is always safe. */ }
  return values;
}

function registerAppearanceIpc() {
  ipcMain.handle('umem:appearance', (event, key, value) => {
    if (!origin || event.sender !== win?.webContents || !appearanceChoices.get(key)?.includes(value)) return false;
    try {
      if (new URL(event.senderFrame.url).origin !== origin) return false;
      const appearance = loadAppearance();
      if (appearance[key] !== value) writePrefs({ appearance: { ...appearance, [key]: value } });
      if (key === 'umem-ui-language' && language !== value) {
        language = value;
        syncUpdateChrome(ensureUpdater().getState());
      }
      return true;
    } catch { return false; }
  });
}

function backendSettings(config = {}) {
  if (!config || typeof config !== 'object' || Array.isArray(config)) throw Error('Invalid backend.json');
  for (const key of ['framework', 'python']) {
    if (config[key] != null && (typeof config[key] !== 'string' || !path.isAbsolute(config[key]))) {
      throw Error(`Invalid backend.json (${key})`);
    }
  }
  const framework = path.resolve(config.framework || (app.isPackaged
    ? path.join(process.resourcesPath, 'framework') : path.resolve(__dirname, '..')));
  const bundledPython = path.join(process.resourcesPath, 'umem-python');
  const candidates = [
    bundledPython,
    '/opt/homebrew/bin/python3', '/usr/local/bin/python3',
    '/Library/Developer/CommandLineTools/usr/bin/python3', '/usr/bin/python3'
  ];
  const executable = p => {
    try { fs.accessSync(p, fs.constants.X_OK); return fs.statSync(p).isFile(); }
    catch { return false; }
  };
  const python = config.python || (app.isPackaged ? bundledPython : candidates.find(executable));
  if (!python || !executable(python) || !fs.existsSync(path.join(framework, 'manager', 'desktop.html')))
    throw new Error(localized('未找到桌面后端或可用的 Python 3.9+。请检查程序安装。', 'Desktop backend or Python 3.9+ missing. Check your installation.'));
  verifyScopeRuntime(framework);
  return { framework, python };
}

async function selectBackend() {
  const file = path.join(app.getPath('userData'), 'backend.json');
  if (!fs.existsSync(file)) return backendSettings();
  let raw;
  try {
    raw = fs.readFileSync(file, 'utf8');
    return backendSettings(JSON.parse(raw));
  } catch (error) {
    if (!app.isPackaged) throw error;
  }
  // Never mix an external interpreter with the recovery framework. Check the
  // installed contract before offering recovery, even for a remembered choice.
  const bundled = backendSettings();
  const key = raw === undefined ? null : createHash('sha256').update(raw).digest('hex');
  if (key && readPrefs().fallbackBackendConfig === key) return { ...bundled, rememberConfig: key };
  const { response, checkboxChecked } = await messageBox({
    type: 'warning',
    message: localized('自定义后端不可用，要用内置版本打开吗？',
      'The custom backend is unavailable. Open with the built-in version?'),
    detail: localized(
      'backend.json 无法读取，或指定的后端不完整、与当前版本不兼容。内置版本会刷新本机启动器，自定义扩展可能不可用。原配置和自定义后端会保留，修复后重启即可重新使用。',
      'The app cannot read backend.json or use the configured runtime. The built-in version refreshes local launchers. Custom extensions may be unavailable. Your configuration and custom backend are preserved. Restart after fixing them to use them again.'),
    buttons: [localized('使用内置版本', 'Use Built-in Version'), localized('退出', 'Quit')],
    defaultId: 0, cancelId: 1,
    ...(key ? { checkboxLabel: localized('这份配置仍不可用时记住选择',
      'Remember this choice while this configuration is unavailable') } : {}),
  });
  if (response !== 0) return null;
  return key && checkboxChecked ? { ...bundled, rememberConfig: key } : bundled;
}

function startBackend({ framework, python }) {
  // A recovery dialog may have been left open while the installation changed.
  verifyScopeRuntime(framework);
  const child = spawn(python, [path.join(framework, 'manager', 'manager.py'), '--desktop', '--port', '0'], {
    cwd: framework, env: { ...process.env,
      ...(app.isPackaged ? { UNIFIED_MEMORY_GIT_HOME: path.join(process.resourcesPath, 'git') } : {}),
      UNIFIED_MEMORY_ZSTD_NODE: process.execPath,
      PYTHONDONTWRITEBYTECODE: '1', PYTHONUNBUFFERED: '1' },
    stdio: ['pipe', 'pipe', 'pipe']
  });
  backend = child;
  let diagnostic = '';
  child.stderr.on('data', chunk => { diagnostic = (diagnostic + chunk.toString()).slice(-1600); });
  const lines = readline.createInterface({ input: child.stdout });
  child.on('exit', () => {
    if (origin && !quitting) {
      dialog.showErrorBox(localized('本地记忆服务已退出', 'Local memory service stopped'), diagnostic.trim() || localized('请重新打开应用。', 'Reopen the application.'));
      app.quit();
    }
  });
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { child.kill(); reject(new Error(localized('本地服务启动超时。', 'Local service startup timed out.'))); }, 20000);
    child.once('error', error => { clearTimeout(timer); reject(error); });
    child.once('exit', () => { clearTimeout(timer); reject(new Error(diagnostic || localized('启动本地服务失败。', 'Could not start the local service.'))); });
    lines.once('line', line => {
      clearTimeout(timer);
      if (!/^http:\/\/127\.0\.0\.1:\d+\/$/.test(line)) {
        reject(new Error(localized('本地服务地址无效。', 'Invalid local service address.')));
      } else {
        resolve(new URL(line).origin);
      }
    });
  });
}

function createWindow() {
  // Use the previous compact size until the display service has a work area.
  const area = screen?.getDisplayNearestPoint(screen.getCursorScreenPoint())?.workAreaSize
    ?? { width: 1172, height: 822 };
  const width = Math.max(730, Math.min(1280, area.width - 32));
  const height = Math.max(505, Math.min(850, area.height - 32));
  const background = () => nativeTheme.shouldUseDarkColors ? '#151821' : '#f6f7fa';
  const macChrome = process.platform === 'darwin'
    ? { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 16, y: 18 } }
    : {};
  win = new BrowserWindow({
    title: 'Unified Memory', width, height, minWidth: 730, minHeight: 505,
    backgroundColor: background(), show: false, ...macChrome,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      partition: 'memory-workspace',
      additionalArguments: ['--umem-appearance=' + encodeURIComponent(JSON.stringify(loadAppearance()))],
    }
  });
  const wc = win.webContents;
  const allowed = address => { try { return new URL(address).origin === origin; } catch { return false; } };
  wc.on('will-navigate', (event, address) => { if (!allowed(address)) event.preventDefault(); });
  wc.on('will-redirect', (event, address) => { if (!allowed(address)) event.preventDefault(); });
  wc.on('will-prevent-unload', event => {
    // A tray quit can arrive after macOS hid the window. Keep both the
    // confirmation and the draft visible if the user chooses to stay.
    if (!win.isVisible() || win.isMinimized()) showWindow();
    const choice = dialog.showMessageBoxSync(win, {
      type: 'warning',
      message: localized('离开会丢失未保存的修改', 'Leave and lose unsaved changes?'),
      buttons: [localized('继续编辑', 'Keep Editing'), localized('放弃修改并离开', 'Discard Changes and Leave')],
      defaultId: 0,
      cancelId: 0,
    });
    // Electron overrides a renderer's beforeunload veto only on preventDefault.
    if (choice === 1) event.preventDefault();
    else quitting = false;
  });
  wc.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.once('ready-to-show', () => { if (!openedAtLogin) win?.show(); });
  const updateBackground = () => win.setBackgroundColor(background());
  nativeTheme.on('updated', updateBackground);
  win.on('close', event => {
    // Closing the window keeps the app in the menu bar; use the tray menu or Cmd+Q to quit.
    if (!quitting && process.platform === 'darwin') { event.preventDefault(); win.hide(); }
  });
  win.on('closed', () => {
    nativeTheme.off('updated', updateBackground);
    win = null;
  });
  return win.loadURL(origin + '/');
}

function installMenu() {
  const go = dir => {
    const history = win?.webContents.navigationHistory;
    if (dir < 0 && history?.canGoBack()) history.goBack();
    if (dir > 0 && history?.canGoForward()) history.goForward();
  };
  const appMenu = { label: app.name, submenu: [
    { role: 'about' },
    { label: formatUpdateMenuLabel(ensureUpdater().getState()), click: () => handleUpdateMenuClick().catch(() => {}) },
    { label: localized('自动检查更新', 'Check for Updates Automatically'), type: 'checkbox', checked: autoUpdateCheckEnabled(),
      click: item => ensureUpdater().setAutoCheck(item.checked) },
    { label: localized('在 GitHub 上查看', 'View on GitHub'), click: () => shell.openExternal(REPO_URL) },
    { type: 'separator' }, { role: 'services' },
    { type: 'separator' }, { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' },
    { type: 'separator' }, { role: 'quit' }
  ] };
  const menu = [
    ...(process.platform === 'darwin' ? [appMenu] : []),
    { role: 'editMenu' },
    { label: localized('工作空间', 'Workspace'), submenu: [
      { label: localized('快速跳转与搜索', 'Quick Search'), accelerator: 'CmdOrCtrl+K', click: () =>
        win?.webContents.executeJavaScript("window.__openQuickPalette?.()").catch(() => {}) },
      { label: localized('新建记忆', 'New Memory'), accelerator: 'CmdOrCtrl+N', click: () => {
        showWindow();
        win?.webContents.executeJavaScript('window.__umemUi?.newMemory?.()').catch(() => {});
      } },
      { label: localized('搜索当前列表或打开快速搜索', 'Find in List or Open Quick Search'), accelerator: 'CmdOrCtrl+F', click: () =>
        win?.webContents.executeJavaScript("window.__umemUi?.focusSearch?.()").catch(() => {}) },
      { label: localized('后退', 'Back'), accelerator: 'CmdOrCtrl+[', click: () => go(-1) },
      { label: localized('前进', 'Forward'), accelerator: 'CmdOrCtrl+]', click: () => go(1) },
      { type: 'separator' }, { role: 'reload' }, { role: 'togglefullscreen' }
    ] }, { role: 'windowMenu' },
    { role: 'help', submenu: [
      { label: localized('GitHub 仓库', 'GitHub Repository'), click: () => shell.openExternal(REPO_URL) },
      { label: localized('版本发布页', 'Releases'), click: () => shell.openExternal(RELEASES_URL) },
      { label: localized('反馈问题', 'Report an Issue'), click: () => shell.openExternal(REPO_URL + '/issues') }
    ] }
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(menu));
}

function showWindow(route) {
  if (!win) return createWindow().then(() => win?.show());
  if (win.isMinimized()) win.restore();
  if (route) win.loadURL(origin + route).catch(error => {
    if (error.code !== 'ERR_ABORTED') console.error('Navigation failed', error.code);
  });
  win.show();
  win.focus();
}

function setLoginItem(enabled) {
  app.setLoginItemSettings({ openAtLogin: enabled, openAsHidden: true });
  writePrefs({ loginItemAsked: true });
}

function installTray() {
  const base = path.join(__dirname, 'trayTemplate.png');
  const image = nativeImage.createFromPath(base);
  if (image.isEmpty()) return;
  image.setTemplateImage(true);
  tray = new Tray(image);
  tray.setToolTip('Unified Memory');
  const rebuild = () => tray.setContextMenu(Menu.buildFromTemplate([
    { label: localized('打开 Unified Memory', 'Open Unified Memory'), click: () => showWindow() },
    { label: localized('读写动态', 'Activity'), click: () => showWindow('/?view=activity') },
    { label: localized('共享与同步', 'Sharing & Sync'), click: () => showWindow('/?view=sync_hub') },
    { type: 'separator' },
    { label: formatUpdateMenuLabel(ensureUpdater().getState()), click: () => handleUpdateMenuClick().catch(() => {}) },
    { label: localized('开机自动启动', 'Open at Login'), type: 'checkbox', checked: app.getLoginItemSettings().openAtLogin,
      click: item => { setLoginItem(item.checked); rebuild(); } },
    { type: 'separator' },
    { label: localized('退出 Unified Memory', 'Quit Unified Memory'), click: () => app.quit() }
  ]));
  rebuildTrayMenu = rebuild;
  rebuild();
  tray.on('click', () => showWindow());
}

async function askLoginItemOnce() {
  if (readPrefs().loginItemAsked || !app.isPackaged) return;
  const { response } = await dialog.showMessageBox(win, {
    type: 'question', buttons: [localized('开机自动启动', 'Open at Login'), localized('暂不', 'Not Now')], defaultId: 0, cancelId: 1,
    message: localized('让 Unified Memory 常驻菜单栏？', 'Keep Unified Memory in the menu bar?'),
    detail: localized('常驻后可随时查看 AI 读写动态与同步状态，关闭窗口不会退出。之后可在菜单栏图标里修改。', 'Check AI activity and sync status even after closing the window. You can change this later from the menu bar.')
  });
  setLoginItem(response === 0);
}

async function launch() {
  language = loadAppearance()['umem-ui-language'] || 'zh-CN';
  openedAtLogin = app.getLoginItemSettings().wasOpenedAtLogin;
  app.setAboutPanelOptions({ applicationName: 'Unified Memory', applicationVersion: app.getVersion(),
    credits: REPO_URL, website: REPO_URL });
  const isolated = session.fromPartition('memory-workspace');
  const allowClipboardWrite = (permission, requestingOrigin) => {
    if (permission !== 'clipboard-sanitized-write') return false;
    if (!origin || !requestingOrigin) return false;
    try { return new URL(requestingOrigin).origin === origin; } catch { return false; }
  };
  isolated.setPermissionRequestHandler((wc, permission, callback, details) => {
    const reqOrigin = (details && details.requestingUrl) || (wc && wc.getURL ? wc.getURL() : '');
    callback(allowClipboardWrite(permission, reqOrigin));
  });
  isolated.setPermissionCheckHandler((_wc, permission, requestingOrigin) => (
    allowClipboardWrite(permission, requestingOrigin)
  ));
  // A custom backend can point at the standalone installation.
  const finishUpdate = await preparePostUpdate();
  const selected = await selectBackend();
  if (!selected) return app.quit();
  origin = await startBackend(selected);
  // The renderer only needs resources from this instance's loopback port.
  isolated.webRequest.onBeforeRequest({ urls: ['http://*/*','https://*/*'] }, (details, callback) => {
    callback({ cancel: new URL(details.url).origin !== origin });
  });
  registerAppearanceIpc();
  finishUpdate(selected);
  registerUpdateIpc();
  installMenu();
  installTray();
  await createWindow();
  askLoginItemOnce().catch(() => {});
  scheduleUpdateChecks();
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => { if (origin) showWindow(); });
  app.on('activate', () => { if (origin) showWindow(); });
  app.whenReady().then(launch).catch(error => {
    dialog.showErrorBox(localized('无法打开 Unified Memory', 'Could not open Unified Memory'), String(error.message));
    app.quit();
  });
  // A dirty editor can cancel quitting. Keep its backend alive until confirmed.
  app.on('before-quit', () => { quitting = true; });
  app.on('will-quit', () => {
    backend?.stdin.end();
    if (backend && backend.exitCode === null) backend.kill();
  });
  app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
}
