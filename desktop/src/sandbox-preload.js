'use strict';
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('sb', {
  status: () => ipcRenderer.invoke('sb:status'), detect: () => ipcRenderer.invoke('sb:detect'), start: () => ipcRenderer.invoke('sb:start'),
  share: () => ipcRenderer.invoke('sb:share'), unshare: n => ipcRenderer.invoke('sb:unshare', String(n)),
  open: d => ipcRenderer.invoke('sb:open', String(d)), stop: r => ipcRenderer.invoke('sb:stop', String(r)),
  on: (ev, cb) => ipcRenderer.on(ev, (_e, v) => cb(v)),
});
