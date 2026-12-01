// The sandbox: a throwaway Linux machine per agent run, on this computer.
//
// Each run that uses a Sandbox block gets its own container, created on its first step and deleted when the run ends
// (or after 15 idle minutes). On a Mac with Apple's `container` tool every container is its own lightweight virtual
// machine; Docker, OrbStack, Colima and Podman also work. The run's files live in a folder on this computer that is
// mounted at /work, so they can be opened in Finder afterwards. Folders the person shared in the app are mounted
// read-only at /mnt/<name>; nothing else of the computer is visible.
//
// Network: "none" (default) or "allowlist". With Docker-style runtimes "none" is a hard cut (--network none). Apple's
// runtime has no such switch, so "none" there turns DNS off and points web traffic at a proxy that refuses everything.
// "allowlist" sends HTTP(S) through a proxy in this app that only lets the block's allowed sites through; programs that
// ignore proxy settings are not covered by it, and the app says so.
'use strict';
const { execFile, spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const http = require('http');
const net = require('net');
const crypto = require('crypto');

const PATHS = ['/usr/local/bin', '/opt/homebrew/bin', '/usr/bin', path.join(process.env.HOME || '', '.orbstack/bin'),
  '/Applications/Docker.app/Contents/Resources/bin', '/Applications/OrbStack.app/Contents/MacOS/xbin'];
const IDLE_MS = 15 * 60 * 1000, OUT_MAX = 100000;
const IMAGE_OK = /^[a-z0-9][a-z0-9._\/:@-]{0,200}$/i;

let rt = null;          // { kind: 'apple' | 'docker' | 'podman', bin }
let root = '';          // where run folders live
let folders = () => [];
const sessions = new Map(); // runId -> session
const listeners = new Set();
let proxy = null;

function emit(ev) { for (const f of listeners) { try { f(ev); } catch { /* panel closed */ } } }
const sh = (bin, args, { timeout = 120000, input } = {}) => new Promise(res => {
  const p = execFile(bin, args, { timeout, maxBuffer: 8 * 1024 * 1024, env: { ...process.env, PATH: [...PATHS, process.env.PATH].join(':') } },
    (err, stdout, stderr) => res({ code: err ? (typeof err.code === 'number' ? err.code : 1) : 0, out: String(stdout || ''), err: String(stderr || '') + (err && err.killed ? '\n(timed out)' : '') }));
  if (input) { p.stdin.end(input); }
});
const which = name => PATHS.concat((process.env.PATH || '').split(':')).map(d => path.join(d, name)).find(f => { try { fs.accessSync(f, fs.constants.X_OK); return true; } catch { return false; } });

async function detect(prefer) {
  const order = prefer ? [prefer] : (process.platform === 'darwin' ? ['container', 'docker', 'podman'] : ['docker', 'podman']);
  for (const name of order) {
    const bin = which(name); if (!bin) continue;
    if (name === 'container') {
      const s = await sh(bin, ['system', 'status'], { timeout: 15000 });
      rt = { kind: 'apple', bin, ready: s.code === 0 && !/not running|stopped/i.test(s.out + s.err), note: s.code === 0 ? '' : (s.err || s.out).trim() };
    } else {
      const s = await sh(bin, ['info', '--format', '{{.ServerVersion}}'], { timeout: 15000 });
      rt = { kind: name, bin, ready: s.code === 0, note: s.code === 0 ? '' : (s.err || s.out).trim().split('\n')[0] };
    }
    return status();
  }
  rt = null; return status();
}

function status() {
  return { runtime: rt ? { apple: "Apple's container (a virtual machine per run)", docker: 'Docker', podman: 'Podman' }[rt.kind] : null,
    kind: rt && rt.kind, ready: !!(rt && rt.ready), note: rt ? rt.note : '', root, folders: folders(),
    sessions: [...sessions.values()].map(s => ({ run: s.run, image: s.image, network: s.network, started: s.started, steps: s.steps, dir: s.dir })) };
}

async function startApple() {
  if (!rt || rt.kind !== 'apple') return status();
  const r = await sh(rt.bin, ['system', 'start', '--enable-kernel-install'], { timeout: 300000 });
  if (r.code !== 0) { const r2 = await sh(rt.bin, ['system', 'start'], { timeout: 300000, input: 'Y\n' }); if (r2.code !== 0) rt.note = (r2.err || r2.out).trim(); }
  return detect('container');
}

// ---------------------------------------------------------------- the allowlist proxy (one for the app, per-run tokens)
function startProxy() {
  if (proxy) return proxy;
  const rules = new Map(); // token -> allowed domains ([] = refuse everything)
  const ok = (token, host) => { const d = rules.get(token); if (!d) return false; host = String(host || '').toLowerCase().replace(/:\d+$/, '');
    return d.some(x => host === x || host.endsWith('.' + x)); };
  const auth = req => { const h = req.headers['proxy-authorization'] || ''; const m = /^Basic (.+)$/.exec(h); if (!m) return '';
    const [, tok] = Buffer.from(m[1], 'base64').toString().split(':'); return tok || ''; };
  const server = http.createServer((req, res) => {
    let u; try { u = new URL(req.url); } catch { res.writeHead(400).end(); return; }
    const tok = auth(req);
    if (!ok(tok, u.hostname)) { emit({ kind: 'net', token: tok, host: u.hostname, allowed: false }); res.writeHead(403, { 'content-type': 'text/plain' }).end(`Kestrel sandbox: ${u.hostname} is not an allowed site\n`); return; }
    emit({ kind: 'net', token: tok, host: u.hostname, allowed: true });
    const headers = { ...req.headers }; delete headers['proxy-authorization']; delete headers['proxy-connection'];
    const up = http.request({ host: u.hostname, port: u.port || 80, path: u.pathname + u.search, method: req.method, headers }, r => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
    up.on('error', e => { res.writeHead(502).end(String(e.message)); }); req.pipe(up);
  });
  server.on('connect', (req, sock, head) => {
    const [host, port] = String(req.url).split(':'); const tok = auth(req);
    if (!ok(tok, host)) { emit({ kind: 'net', token: tok, host, allowed: false }); sock.end('HTTP/1.1 403 Forbidden\r\n\r\n'); return; }
    emit({ kind: 'net', token: tok, host, allowed: true });
    const up = net.connect(+port || 443, host, () => { sock.write('HTTP/1.1 200 Connection Established\r\n\r\n'); up.write(head); up.pipe(sock); sock.pipe(up); });
    up.on('error', () => sock.destroy()); sock.on('error', () => up.destroy());
  });
  const ready = new Promise(res => server.listen(0, '0.0.0.0', res));
  proxy = { server, rules, ready, port: () => server.address().port };
  return proxy;
}

// ---------------------------------------------------------------- sessions
const cname = run => 'kestrel-run-' + String(run).replace(/[^\w-]/g, '').slice(0, 40);

function inside(dir, p) {
  const rel = String(p || '.').replace(/^\/?work\/?/, '');
  const full = path.resolve(dir, rel);
  if (full !== dir && !full.startsWith(dir + path.sep)) throw new Error('Paths must stay inside /work');
  return full;
}

async function ensure(run, cfg) {
  let s = sessions.get(run);
  if (s) { s.seen = Date.now(); return s; }
  if (!rt || !rt.ready) await detect();
  if (!rt) throw new Error('No container runtime on this computer. Install Apple\'s container tool (macOS 26) or Docker / OrbStack, then open the Sandbox tab in Kestrel Desktop.');
  if (!rt.ready) throw new Error(`The container runtime is not running (${rt.note || rt.kind}). Open the Sandbox tab in Kestrel Desktop to start it.`);
  const image = String(cfg.image || 'python:3.12-slim');
  if (!IMAGE_OK.test(image)) throw new Error('That image name is not allowed');
  const dir = path.join(root, String(run)); fs.mkdirSync(path.join(dir, '.kestrel'), { recursive: true });
  const network = cfg.network === 'allowlist' ? 'allowlist' : 'none';
  const allowed = (cfg.allowed_domains || []).map(d => String(d).toLowerCase().trim().replace(/^\*\./, '')).filter(Boolean);
  const args = ['run', '-d', '--name', cname(run), '--cpus', String(Math.min(8, Math.max(1, +cfg.cpus || 2))), '--memory', `${Math.min(16, Math.max(1, +cfg.memory_gb || 2))}G`,
    '-w', '/work', '--mount', `type=bind,source=${dir},target=/work`];
  const want = cfg.folders || [], shared = folders(), missing = [];
  for (const name of want) {
    const f = shared.find(x => x.name === name);
    if (!f) { missing.push(name); continue; }
    args.push('--mount', `type=bind,source=${f.path},target=/mnt/${f.name},readonly`);
  }
  if (missing.length) throw new Error(`These folders are not shared in Kestrel Desktop: ${missing.join(', ')}. Share them in its Sandbox tab (shared now: ${shared.map(f => f.name).join(', ') || 'none'}).`);
  const token = crypto.randomBytes(12).toString('hex');
  const p = startProxy(); await p.ready; p.rules.set(token, network === 'allowlist' ? allowed : []);
  const gw = rt.kind === 'apple' ? '192.168.64.1' : 'host.docker.internal';
  if (rt.kind !== 'apple') args.push('--add-host', 'host.docker.internal:host-gateway');
  if (network === 'none' && rt.kind !== 'apple') args.push('--network', 'none');
  if (network === 'none' && rt.kind === 'apple') args.push('--no-dns');
  const purl = `http://kestrel:${token}@${gw}:${p.port()}`;
  for (const k of ['HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy']) args.push('-e', `${k}=${purl}`);
  args.push('-e', 'NO_PROXY=', '-e', 'PYTHONUNBUFFERED=1', '-e', 'HOME=/work', image, 'sleep', '86400');
  emit({ kind: 'start', run, image, network });
  await sh(rt.bin, ['rm', '-f', cname(run)], { timeout: 60000 });   // a machine left over from a crash
  const r = await sh(rt.bin, args, { timeout: 600000 });
  if (r.code !== 0) { p.rules.delete(token); throw new Error(`Could not start the sandbox: ${(r.err || r.out).trim().slice(0, 600)}`); }
  s = { run, image, network, allowed, dir, token, started: Date.now(), seen: Date.now(), steps: 0, name: cname(run),
    caveat: network === 'none' && rt.kind === 'apple' ? 'Network: DNS is off and web requests are refused, but Apple\'s runtime cannot cut the network completely.' :
      network === 'allowlist' ? `Network: only ${allowed.join(', ') || 'nothing'} through the sandbox proxy (programs that ignore proxy settings are not covered).` : 'Network: none.' };
  sessions.set(run, s);
  return s;
}

async function exec(s, cmd, timeoutS) {
  s.steps++; s.seen = Date.now();
  emit({ kind: 'cmd', run: s.run, cmd });
  const t0 = Date.now();
  const r = await sh(rt.bin, ['exec', s.name, 'sh', '-c', cmd], { timeout: Math.min(1800, Math.max(5, +timeoutS || 120)) * 1000 });
  const clip = x => x.length > OUT_MAX ? x.slice(0, OUT_MAX / 2) + `\n… (${x.length - OUT_MAX} characters cut) …\n` + x.slice(-OUT_MAX / 2) : x;
  const text = `exit code ${r.code} · ${((Date.now() - t0) / 1000).toFixed(1)} s\n` + (r.out ? `--- output ---\n${clip(r.out)}` : '') + (r.err ? `\n--- errors ---\n${clip(r.err)}` : '');
  emit({ kind: 'out', run: s.run, code: r.code, text });
  return { ok: true, text };
}

async function close(run) {
  const s = sessions.get(run); if (!s) return { ok: true, text: 'nothing to close' };
  sessions.delete(run); if (proxy) proxy.rules.delete(s.token);
  if (rt) await sh(rt.bin, ['rm', '-f', s.name], { timeout: 60000 });
  emit({ kind: 'close', run });
  prune();
  return { ok: true, text: 'sandbox removed' };
}

function prune(keep = 20) {
  try {
    const dirs = fs.readdirSync(root).map(n => ({ n, t: fs.statSync(path.join(root, n)).mtimeMs })).filter(d => !sessions.has(d.n)).sort((a, b) => b.t - a.t);
    for (const d of dirs.slice(keep)) fs.rmSync(path.join(root, d.n), { recursive: true, force: true });
  } catch { /* nothing yet */ }
}

// ---------------------------------------------------------------- the agent's steps
async function run(op, a) {
  const runId = String(a.run || '').replace(/[^\w-]/g, '');
  if (op === 'sandbox_close') return close(runId);
  if (!runId) return { ok: false, text: 'No run given' };
  let s;
  try { s = await ensure(runId, a.config || {}); } catch (e) { return { ok: false, text: e.message }; }
  try {
    if (op === 'sandbox_run') { const r = await exec(s, String(a.command || ''), a.config && a.config.timeout_s); if (s.steps === 1) r.text = s.caveat + '\n' + r.text; return r; }
    if (op === 'sandbox_python') {
      const f = `.kestrel/step_${s.steps + 1}.py`; fs.writeFileSync(path.join(s.dir, f), String(a.code || ''));
      const r = await exec(s, `python3 /work/${f}`, a.config && a.config.timeout_s); if (s.steps === 1) r.text = s.caveat + '\n' + r.text; return r;
    }
    if (op === 'sandbox_write') {
      const f = inside(s.dir, a.path); fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, String(a.content || ''));
      emit({ kind: 'file', run: runId, path: a.path, bytes: Buffer.byteLength(String(a.content || '')) });
      return { ok: true, text: `wrote ${Buffer.byteLength(String(a.content || ''))} bytes to /work/${path.relative(s.dir, f)}` };
    }
    if (op === 'sandbox_read') {
      const f = inside(s.dir, a.path); const st = fs.statSync(f);
      if (st.isDirectory()) return { ok: true, text: fs.readdirSync(f).join('\n') || '(empty folder)' };
      const b = fs.readFileSync(f); const bin = b.subarray(0, 4000).includes(0);
      return { ok: true, text: bin ? `/work/${path.relative(s.dir, f)} is a binary file of ${b.length} bytes` : b.toString('utf8').slice(0, OUT_MAX) };
    }
    if (op === 'sandbox_files') {
      const out = []; const walk = (d, depth) => { for (const n of fs.readdirSync(d)) { if (n === '.kestrel') continue; const f = path.join(d, n), st = fs.statSync(f);
        out.push(`${'  '.repeat(depth)}${n}${st.isDirectory() ? '/' : `  (${st.size} bytes)`}`); if (st.isDirectory() && depth < 3 && out.length < 400) walk(f, depth + 1); } };
      walk(inside(s.dir, a.path || '.'), 0);
      const mnt = (a.config && a.config.folders || []).map(n => `/mnt/${n} (read-only)`);
      return { ok: true, text: `/work\n${out.join('\n') || '(empty)'}${mnt.length ? '\n\nShared folders: ' + mnt.join(', ') : ''}` };
    }
    return { ok: false, text: `Kestrel Desktop does not know the step ${op}. Update the app.` };
  } catch (e) { return { ok: false, text: `${op} failed: ${e.message}` }; }
}

setInterval(() => { for (const s of sessions.values()) if (Date.now() - s.seen > IDLE_MS) close(s.run); }, 60000).unref();

module.exports = {
  init(opts) { root = opts.root; folders = opts.folders; fs.mkdirSync(root, { recursive: true }); return detect(); },
  detect, status, startApple, run, close, on: f => { listeners.add(f); return () => listeners.delete(f); },
  closeAll: () => Promise.all([...sessions.keys()].map(close)),
};
