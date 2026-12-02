'use strict';
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('div', {
  start: () => ipcRenderer.send('div:start'), move: x => ipcRenderer.send('div:move', +x), end: () => ipcRenderer.send('div:end'),
  reset: () => ipcRenderer.send('div:reset'), on: cb => ipcRenderer.on('div:mode', (_e, m) => cb(m)),
});
