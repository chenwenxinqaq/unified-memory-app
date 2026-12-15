'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// Seed only an empty session. Reloading after an edit must keep the latest preference.
const prefix = '--umem-appearance=';
try {
  const encoded = process.argv.find(arg => arg.startsWith(prefix))?.slice(prefix.length);
  if (encoded) {
    const choices = JSON.parse(decodeURIComponent(encoded));
    for (const [key, value] of Object.entries(choices)) {
      if (key.startsWith('umem-') && localStorage.getItem(key) === null) localStorage.setItem(key, value);
    }
  }
} catch { /* localStorage may be unavailable for an error document. */ }

contextBridge.exposeInMainWorld('umemDesktop', {
  saveAppearance: (key, value) => ipcRenderer.invoke('umem:appearance', key, value),
  getUpdateState: () => ipcRenderer.invoke('umem:update-state'),
  checkForUpdates: () => ipcRenderer.invoke('umem:update-check'),
  downloadUpdate: () => ipcRenderer.invoke('umem:update-download'),
  cancelDownload: () => ipcRenderer.invoke('umem:update-cancel'),
  installUpdate: () => ipcRenderer.invoke('umem:update-install'),
  skipUpdate: version => ipcRenderer.invoke('umem:update-skip', version),
  openReleasePage: url => ipcRenderer.invoke('umem:update-open-page', url),
  openUpdateLog: () => ipcRenderer.invoke('umem:update-open-log'),
  dismissNotice: () => ipcRenderer.invoke('umem:update-dismiss-notice'),
  chooseSessionProject: () => ipcRenderer.invoke('umem:choose-session-project'),
  copyText: text => ipcRenderer.invoke('umem:copy-text', String(text ?? '')),
  onUpdateState: listener => {
    if (typeof listener !== 'function') return () => {};
    const wrapped = (_event, state) => listener(state);
    ipcRenderer.on('umem:update-state', wrapped);
    return () => ipcRenderer.removeListener('umem:update-state', wrapped);
  },
});
