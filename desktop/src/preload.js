// Gives the Kestrel page (and only the Kestrel page, on the configured server) a small API to the desktop.
'use strict';
const { contextBridge, ipcRenderer } = require('electron');
const arg = (process.argv || []).find(a => a.startsWith('--kestrel-origin='));
const ORIGIN = arg ? arg.slice('--kestrel-origin='.length) : '';

if (ORIGIN && location.origin === ORIGIN) {
  contextBridge.exposeInMainWorld('kestrelDesktop', {
    info: () => ipcRenderer.invoke('kd:info'),
    run: (op, args) => ipcRenderer.invoke('kd:run', String(op), args || {}),
    notify: n => ipcRenderer.send('kd:notify', { title: String(n.title || ''), body: String(n.body || ''), go: String(n.go || '') }),
    status: s => ipcRenderer.send('kd:status', { connected: !!s.connected, user: String(s.user || '') }),
    pane: which => ipcRenderer.send('kd:pane', String(which || 'browser')),
    onNavigate: cb => ipcRenderer.on('navigate', (_e, go) => cb(String(go))),
  });
}
if (location.protocol === 'file:') {
  contextBridge.exposeInMainWorld('kestrelSetup', { save: server => ipcRenderer.invoke('setup:save', String(server)) });
}
