'use strict';
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('bar', {
  cmd: (c, a) => ipcRenderer.send('bar:cmd', c, a),
  state: () => ipcRenderer.invoke('bar:state'),
  on: (ev, cb) => ipcRenderer.on(ev, (_e, v) => cb(v)),
});
