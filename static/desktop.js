/* Kestrel v2.8: the page half of the desktop link.

   Inside Kestrel Desktop the app's preload script gives this page `window.kestrelDesktop`. Once someone is signed in,
   this script keeps a long-poll open to /api/desktop/next, hands each job to the desktop (its test browser, and later
   its sandbox), and posts the answer back. In an ordinary browser there is no kestrelDesktop and this does nothing. */
(function () {
'use strict';
const K = window.K, D = window.kestrelDesktop;
K.desktop = { on: false, app: !!D };

// Test browser and Sandbox (sidebar items): in the desktop app they open its side panel on the right;
// in an ordinary browser they explain where to get the app.
K.desktopPane = which => {
  if (D) return D.pane(which);
  K.dialog(which === 'sandbox' ? 'Sandbox' : 'Test browser', `<p>The ${which === 'sandbox' ? 'sandbox (a throwaway Linux machine per agent run)' : 'test browser that agents drive'} lives in <b>Kestrel Desktop</b>, the Mac app, in its side panel on the right.</p>
    <p><a href="/download">Download Kestrel Desktop</a></p>`, 'OK');
};
if (!D) return;
document.documentElement.classList.add('in-desktop');
let running = false, fails = 0;

async function post(body) {
  return K.api('/api/desktop/result', { method: 'POST', body });
}

async function handle(job) {
  if (job.kind === 'notify') { D.notify({ title: job.title, body: job.body, go: job.go }); return; }
  if (job.noreply) { D.run(job.op, job.args || {}).catch(() => {}); return; }
  let res;
  try { res = await D.run(job.op, job.args || {}); } catch (e) { res = { ok: false, text: String(e && e.message || e) }; }
  try { await post({ id: job.id, ok: res.ok !== false, text: String(res.text || '').slice(0, 190000), image: res.image || '', url: res.url || '', title: res.title || '' }); }
  catch (e) { console.warn('desktop result', e); }
}

async function loop() {
  if (running) return; running = true;
  const info = await D.info().catch(() => ({}));
  const qs = new URLSearchParams({ name: info.name || 'Kestrel Desktop', version: info.version || '', platform: info.platform || '' });
  let first = true;
  while (K.S.me) {
    try {
      const r = await fetch('/api/desktop/next?' + qs + (first ? '&wait=false' : ''), { credentials: 'same-origin', headers: K.S.company && K.S.me.role === 'owner' ? { 'x-kestrel-company': String(K.S.company) } : {} });
      if (r.status === 401) break;
      if (!r.ok) throw new Error(r.status);
      const v = await r.json(); fails = 0; first = false; mark(true);
      v.jobs.forEach(j => handle(j));
    } catch (e) { fails++; mark(false); await new Promise(ok => setTimeout(ok, Math.min(30000, 1000 * 2 ** fails))); }
  }
  running = false; mark(false);
}

function mark(on) {
  if (K.desktop.on === on) return;
  K.desktop.on = on; D.status({ connected: on, user: K.S.me ? K.S.me.name : '' });
  document.documentElement.classList.toggle('desk-on', on);
}

// start once signed in; S.me appears after the session check
const tick = setInterval(() => {
  if (!K.S.me) return;
  loop();
}, 1500);
D.onNavigate && D.onNavigate(go => { if (go && K.S.shell) K.S.shell.show(go); });
window.addEventListener('beforeunload', () => clearInterval(tick));
})();
