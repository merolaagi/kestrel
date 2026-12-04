// Kestrel Desktop: your Kestrel server in its own window, with a test browser that agents can drive.
//
// One window, three views: the Kestrel app (left), and the test browser (right) with its own toolbar. The app view is
// the server's normal web UI; its preload gives the page `window.kestrelDesktop`, which the page uses to receive
// agent steps from the server (static/desktop.js) and run them here. The test browser keeps its own cookies and
// sign-ins, separate from the app and from the user's own browsers, and has no access to Node or to Kestrel.
'use strict';
const { app, BaseWindow, WebContentsView, ipcMain, Menu, Tray, Notification, shell, session, nativeImage, dialog } = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const ops = require('./ops');
const sandbox = require('./sandbox');

const DEFAULT_SERVER = process.env.KESTREL_SERVER || 'https://kestrel.fueldeskpro.com';
const CFG_FILE = () => path.join(app.getPath('userData'), 'config.json');
let cfg = { server: '', paneWidth: 0.42, folders: [] };
let win = null, appView = null, barView = null, pageView = null, sbView = null, divView = null, tray = null, tab = 'browser', dragging = false;
const DIV = 6, MIN_APP = 520, MIN_PANE = 360;
let paneOpen = false, status = { connected: false, user: '' }, setupMode = false;

function loadCfg() { try { cfg = { ...cfg, ...JSON.parse(fs.readFileSync(CFG_FILE(), 'utf8')) }; } catch { /* first run */ } if (process.env.KESTREL_SERVER) cfg.server = process.env.KESTREL_SERVER; }
function saveCfg() { fs.mkdirSync(path.dirname(CFG_FILE()), { recursive: true }); fs.writeFileSync(CFG_FILE(), JSON.stringify(cfg, null, 2)); }
const origin = () => { try { return new URL(cfg.server).origin; } catch { return ''; } };

if (!app.requestSingleInstanceLock()) app.quit();
app.on('second-instance', () => { if (win) { win.show(); win.focus(); } });
app.setName('Kestrel');

function layout() {
  if (!win) return;
  const [w, h] = win.getContentSize();
  const pw = paneOpen && !setupMode ? Math.min(Math.max(MIN_PANE, Math.round(w * cfg.paneWidth)), Math.max(MIN_PANE, w - MIN_APP)) : 0, bar = 44;
  appView.setBounds({ x: 0, y: 0, width: w - pw, height: h });
  if (divView && !dragging) { divView.setBounds(pw ? { x: w - pw - DIV / 2, y: 0, width: DIV, height: h } : { x: 0, y: 0, width: 0, height: 0 }); divView.setVisible(!!pw); }
  const none = { x: 0, y: 0, width: 0, height: 0 }, body = { x: w - pw, y: bar, width: pw, height: h - bar };
  barView.setBounds(pw ? { x: w - pw, y: 0, width: pw, height: bar } : none);
  pageView.setBounds(pw && tab === 'browser' ? body : none); sbView.setBounds(pw && tab === 'sandbox' ? body : none);
  barView.setVisible(!!pw); pageView.setVisible(!!pw && tab === 'browser'); sbView.setVisible(!!pw && tab === 'sandbox');
}

function setPane(open, which) {
  paneOpen = open; if (which) tab = which; layout(); buildMenu();
  if (barView) barView.webContents.send('pane', { open, tab, ...pageState() });
}
function pageState() {
  const wc = pageView && pageView.webContents;
  return wc ? { tab, url: wc.getURL(), title: wc.getTitle(), back: wc.navigationHistory.canGoBack(), forward: wc.navigationHistory.canGoForward(), loading: wc.isLoading() } : {};
}

function createWindow() {
  win = new BaseWindow({ width: 1440, height: 920, minWidth: 900, minHeight: 600, title: 'Kestrel', show: false,
    titleBarStyle: 'default', backgroundColor: '#f6f6f4',
    icon: path.join(__dirname, 'icon.png') });

  // the Kestrel app
  appView = new WebContentsView({ webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true,
    nodeIntegration: false, partition: 'persist:kestrel-app' } });
  // the test browser toolbar (local page) and the test browser itself (its own cookies, no preload)
  barView = new WebContentsView({ webPreferences: { preload: path.join(__dirname, 'toolbar-preload.js'), contextIsolation: true, sandbox: true } });
  pageView = new WebContentsView({ webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, partition: 'persist:kestrel-test-browser' } });
  sbView = new WebContentsView({ webPreferences: { preload: path.join(__dirname, 'sandbox-preload.js'), contextIsolation: true, sandbox: true } });
  divView = new WebContentsView({ webPreferences: { preload: path.join(__dirname, 'divider-preload.js'), contextIsolation: true, sandbox: true } });
  divView.setBackgroundColor('#00000000');
  for (const v of [appView, barView, pageView, sbView, divView]) win.contentView.addChildView(v);
  divView.webContents.loadFile(path.join(__dirname, 'divider.html'));
  sbView.webContents.loadFile(path.join(__dirname, 'sandbox.html'));
  sandbox.on(ev => { if (sbView && !sbView.webContents.isDestroyed()) sbView.webContents.send('sb:event', ev); });
  barView.webContents.loadFile(path.join(__dirname, 'toolbar.html'));
  pageView.webContents.loadURL('about:blank');
  guardApp(appView.webContents); guardPage(pageView.webContents);

  win.on('resize', layout);
  win.on('close', e => { if (process.platform === 'darwin' && !app.isQuitting) { e.preventDefault(); win.hide(); } });
  layout();
  openServer();
  win.show();
}

function openServer() {
  setupMode = !cfg.server; layout();
  if (setupMode) {
    appView.webContents.loadFile(path.join(__dirname, 'setup.html'), { query: { server: DEFAULT_SERVER } });
  } else {
    appView.webContents.loadURL(cfg.server);
  }
  buildMenu();
}

// The app view stays on the Kestrel server; sign-in pages (SSO) may open in it, anything else goes to the user's browser.
function guardApp(wc) {
  wc.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(origin())) { wc.loadURL(url); } else if (/^https?:/.test(url)) { shell.openExternal(url); }
    return { action: 'deny' };
  });
  wc.on('will-navigate', (e, url) => { if (!url.startsWith(origin()) && !url.startsWith('file:') && !/^https:\/\/(accounts\.google\.com|login\.microsoftonline\.com)\//.test(url)) { e.preventDefault(); if (/^https?:/.test(url)) shell.openExternal(url); } });
  // Kestrel may notify, copy, and use the microphone (voice input), nothing else; the camera stays off.
  const ok = (perm, d) => perm === 'notifications' || perm === 'clipboard-sanitized-write' ||
    (perm === 'media' && (!d || !d.mediaTypes || d.mediaTypes.every(t => t === 'audio')) && String((d && (d.requestingUrl || d.securityOrigin)) || '').startsWith(origin()));
  wc.session.setPermissionRequestHandler((_wc, perm, cb, d) => cb(ok(perm, d)));
  wc.session.setPermissionCheckHandler((_wc, perm, org, d) => perm === 'media' ? String(org || '').startsWith(origin()) && (!d || !d.mediaType || d.mediaType === 'audio') : ok(perm, d));
  wc.on('did-fail-load', (_e, code, desc, url, main) => {
    if (main && code !== -3 && !setupMode) appView.webContents.loadFile(path.join(__dirname, 'offline.html'), { query: { server: cfg.server, error: desc } });
  });
}

// The test browser: popups open in place, no permissions, downloads are refused (an agent must not save files here).
function guardPage(wc) {
  wc.setWindowOpenHandler(({ url }) => { if (/^https?:/.test(url)) wc.loadURL(url); return { action: 'deny' }; });
  const s = wc.session;
  s.setPermissionRequestHandler((_wc, _perm, cb) => cb(false));
  s.on('will-download', (e, item) => { e.preventDefault(); notify({ title: 'Download refused', body: `The test browser does not save files (${item.getFilename()}).` }); });
  const push = () => barView && barView.webContents.send('state', pageState());
  for (const ev of ['did-navigate', 'did-navigate-in-page', 'page-title-updated', 'did-start-loading', 'did-stop-loading']) wc.on(ev, push);
}

function notify({ title, body, go }) {
  if (!Notification.isSupported()) return;
  const n = new Notification({ title: title || 'Kestrel', body: body || '', silent: false });
  n.on('click', () => { win.show(); win.focus(); if (go) appView.webContents.send('navigate', go); });
  n.show();
}

// ---------------------------------------------------------------- IPC from the Kestrel page
const fromApp = e => e.sender === appView.webContents && e.senderFrame && e.senderFrame.url.startsWith(origin());
ipcMain.handle('kd:info', e => fromApp(e) ? { name: os.hostname().replace(/\.local$/, ''), version: app.getVersion(), platform: `${process.platform}-${process.arch}` } : null);
ipcMain.handle('kd:run', async (e, op, args) => {
  if (!fromApp(e)) return { ok: false, text: 'Refused' };
  if (String(op).startsWith('sandbox_')) {
    if (op !== 'sandbox_close' && (!paneOpen || tab !== 'sandbox')) setPane(true, 'sandbox');
    const r = await sandbox.run(op, args || {});
    sbView.webContents.send('sb:status', sandbox.status());
    return r;
  }
  if (!paneOpen || tab !== 'browser') setPane(true, 'browser');
  const r = await ops.run(pageView.webContents, op, args || {});
  barView.webContents.send('agent', { op, at: Date.now() });
  return r;
});
ipcMain.on('kd:pane', (e, which) => { if (fromApp(e)) setPane(true, which === 'sandbox' ? 'sandbox' : 'browser'); });
ipcMain.on('kd:notify', (e, n) => { if (fromApp(e)) notify(n || {}); });
ipcMain.on('kd:status', (e, s) => { if (fromApp(e)) { status = s || status; updateTray(); } });
// setup screen
ipcMain.on('kd:origin', e => { e.returnValue = e.sender === (appView && appView.webContents) ? origin() : ''; });
ipcMain.handle('setup:save', async (e, server) => {
  if (e.sender !== appView.webContents) return { ok: false };
  let u; try { u = new URL(String(server).trim()); } catch { return { ok: false, error: 'That is not a web address' }; }
  if (!/^https?:$/.test(u.protocol)) return { ok: false, error: 'Use an https:// address' };
  if (u.protocol === 'http:' && !['localhost', '127.0.0.1'].includes(u.hostname)) return { ok: false, error: 'Use https:// (plain http only for localhost)' };
  cfg.server = u.origin; saveCfg(); relaunchApp(); return { ok: true };
});
// toolbar of the test browser
ipcMain.on('bar:cmd', (e, cmd, arg) => {
  if (e.sender !== barView.webContents) return;
  const wc = pageView.webContents;
  if (cmd === 'back' && wc.navigationHistory.canGoBack()) wc.navigationHistory.goBack();
  else if (cmd === 'forward' && wc.navigationHistory.canGoForward()) wc.navigationHistory.goForward();
  else if (cmd === 'reload') wc.reload();
  else if (cmd === 'go' && arg) { const url = /^[a-z]+:\/\//i.test(arg) ? arg : (/^[\w-]+(\.[\w-]+)+|^localhost/.test(arg) ? 'https://' + arg : 'https://duckduckgo.com/?q=' + encodeURIComponent(arg)); if (/^https?:/.test(url)) wc.loadURL(url).catch(() => {}); }
  else if (cmd === 'devtools') wc.openDevTools({ mode: 'detach' });
  else if (cmd === 'close') setPane(false);
  else if (cmd === 'tab' && ['browser', 'sandbox'].includes(arg)) setPane(true, arg);
  else if (cmd === 'clear') session.fromPartition('persist:kestrel-test-browser').clearStorageData().then(() => notify({ title: 'Test browser cleared', body: 'Cookies and sign-ins in the test browser were removed.' }));
});
// the line between Kestrel and the side panel: drag to resize, double-click to reset.
// While dragging, the divider view covers the whole window so it keeps getting the pointer over the other views.
ipcMain.on('div:start', e => {
  if (!divView || e.sender !== divView.webContents || !paneOpen) return;
  dragging = true; const [w, h] = win.getContentSize();
  win.contentView.addChildView(divView); divView.setBounds({ x: 0, y: 0, width: w, height: h });
  divView.webContents.send('div:mode', 'drag');
});
ipcMain.on('div:move', (e, x) => {
  if (!dragging || e.sender !== divView.webContents) return;
  const [w] = win.getContentSize();
  cfg.paneWidth = Math.min(Math.max((w - x) / w, MIN_PANE / w), Math.max(MIN_PANE, w - MIN_APP) / w);
  layout();
});
ipcMain.on('div:end', e => {
  if (!dragging || e.sender !== divView.webContents) return;
  dragging = false; saveCfg(); layout(); divView.webContents.send('div:mode', 'line');
});
ipcMain.on('div:reset', e => { if (divView && e.sender === divView.webContents) { cfg.paneWidth = 0.42; saveCfg(); layout(); } });
ipcMain.handle('bar:state', () => ({ open: paneOpen, ...pageState() }));
// the Sandbox tab
const fromSb = e => sbView && e.sender === sbView.webContents;
ipcMain.handle('sb:status', e => fromSb(e) ? sandbox.status() : null);
ipcMain.handle('sb:detect', e => fromSb(e) ? sandbox.detect() : null);
ipcMain.handle('sb:start', e => fromSb(e) ? sandbox.startApple() : null);
ipcMain.handle('sb:share', async e => {
  if (!fromSb(e)) return null;
  const r = await dialog.showOpenDialog(win, { title: 'Share a folder with sandboxes (read-only)', properties: ['openDirectory'] });
  if (r.canceled || !r.filePaths[0]) return sandbox.status();
  const p = r.filePaths[0]; let name = path.basename(p).toLowerCase().replace(/[^a-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '') || 'folder';
  for (let i = 2; cfg.folders.some(f => f.name === name); i++) name = name.replace(/-\d+$/, '') + '-' + i;
  if (!cfg.folders.some(f => f.path === p)) { cfg.folders.push({ name, path: p }); saveCfg(); }
  return sandbox.status();
});
ipcMain.handle('sb:unshare', (e, name) => { if (!fromSb(e)) return null; cfg.folders = cfg.folders.filter(f => f.name !== name); saveCfg(); return sandbox.status(); });
ipcMain.handle('sb:open', (e, dir) => { if (fromSb(e) && dir && dir.startsWith(path.join(app.getPath('userData'), 'sandbox'))) shell.openPath(dir); });
ipcMain.handle('sb:stop', (e, run) => fromSb(e) ? sandbox.close(String(run)).then(() => sandbox.status()) : null);

function relaunchApp() { appView.webContents.loadURL('about:blank'); appView.webContents.session.clearCache().finally(() => { setupMode = false; openServer(); }); }

async function changeServer() {
  const r = await dialog.showMessageBox(win, { type: 'question', buttons: ['Change server', 'Cancel'], defaultId: 0, cancelId: 1,
    message: 'Connect to a different Kestrel server?', detail: `Now: ${cfg.server || 'none'}` });
  if (r.response === 0) { cfg.server = ''; saveCfg(); openServer(); }
}

function buildMenu() {
  const isMac = process.platform === 'darwin';
  const t = [
    ...(isMac ? [{ label: 'Kestrel', submenu: [{ role: 'about' }, { type: 'separator' }, { label: 'Change server…', click: changeServer }, { type: 'separator' }, { role: 'hide' }, { role: 'hideOthers' }, { type: 'separator' }, { role: 'quit' }] }] : []),
    { label: 'File', submenu: [...(isMac ? [] : [{ label: 'Change server…', click: changeServer }]), { role: isMac ? 'close' : 'quit' }] },
    { role: 'editMenu' },
    { label: 'View', submenu: [
      { label: paneOpen ? 'Hide the side pane' : 'Show the test browser', accelerator: 'CmdOrCtrl+Shift+B', click: () => setPane(!paneOpen, 'browser') },
      { label: 'Show the sandbox', accelerator: 'CmdOrCtrl+Shift+X', click: () => setPane(true, 'sandbox') },
      { label: 'Reload Kestrel', accelerator: 'CmdOrCtrl+R', click: () => appView.webContents.reload() },
      { type: 'separator' },
      { label: 'Developer tools: Kestrel', accelerator: 'Alt+CmdOrCtrl+I', click: () => appView.webContents.openDevTools({ mode: 'detach' }) },
      { label: 'Developer tools: test browser', click: () => pageView.webContents.openDevTools({ mode: 'detach' }) },
      { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' }, { role: 'togglefullscreen' }] },
    { role: 'windowMenu' },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(t));
}

function updateTray() {
  if (!tray) return;
  tray.setToolTip(status.connected ? `Kestrel: connected as ${status.user}` : 'Kestrel: not connected');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: status.connected ? `Connected as ${status.user}` : 'Not connected', enabled: false },
    { label: cfg.server || 'No server', enabled: false },
    { type: 'separator' },
    { label: 'Open Kestrel', click: () => { win.show(); win.focus(); } },
    { label: 'Show the test browser', click: () => { win.show(); setPane(true); } },
    { label: 'Change server…', click: changeServer },
    { type: 'separator' },
    { label: 'Quit Kestrel', click: () => { app.isQuitting = true; app.quit(); } },
  ]));
}

app.whenReady().then(() => {
  loadCfg();
  sandbox.init({ root: path.join(app.getPath('userData'), 'sandbox'), folders: () => cfg.folders.filter(f => fs.existsSync(f.path)) });
  if (process.platform === 'darwin' && app.dock) app.dock.setIcon(nativeImage.createFromPath(path.join(__dirname, 'icon.png')));
  createWindow();
  const ti = nativeImage.createFromPath(path.join(__dirname, 'trayTemplate.png')); ti.setTemplateImage(true);
  tray = new Tray(ti); tray.on('click', () => { win.show(); win.focus(); }); updateTray();
  app.on('activate', () => { if (win) win.show(); });
});
app.on('before-quit', e => {
  app.isQuitting = true;
  if (!app.sandboxClosed) { e.preventDefault(); app.sandboxClosed = true; sandbox.closeAll().finally(() => app.quit()); }
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
