'use strict';
const $ = id => document.getElementById(id);
const E = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const t = () => new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

function draw(s) {
  if (!s) return;
  const r = $('rt');
  if (!s.runtime) {
    r.innerHTML = `<h2><span class="dot"></span> No container runtime found</h2>
      <p>Agents' Sandbox blocks need one of these on this Mac:</p>
      <p><b>Apple's container</b> (macOS 26, Apple silicon): every run gets its own small virtual machine. Install it from <code>github.com/apple/container/releases</code>.</p>
      <p><b>Docker Desktop</b>, <b>OrbStack</b> or <b>Colima</b> also work.</p><button id="again">Look again</button>`;
  } else if (!s.ready) {
    r.innerHTML = `<h2><span class="dot"></span> ${E(s.runtime)} is installed but not running</h2><p class="warn">${E(s.note)}</p>
      ${s.kind === 'apple' ? '<button id="start">Start it</button>' : '<p>Start Docker, OrbStack or Colima, then look again.</p>'}<button id="again">Look again</button>`;
  } else {
    r.innerHTML = `<h2><span class="dot on"></span> Ready: ${E(s.runtime)}</h2>
      <p class="muted">Each agent run gets a fresh machine with its own folder at /work. It is removed when the run ends, or after 15 idle minutes.
      ${s.kind === 'apple' ? 'Note: Apple\'s runtime has no full network switch; with network "none" Kestrel turns DNS off and refuses web requests.' : 'Network "none" fully disconnects the machine.'}</p>
      <button id="again">Check again</button>`;
  }
  $('folders').innerHTML = s.folders.length ? s.folders.map(f => `<div class="row"><code>/mnt/${E(f.name)}</code><span class="grow muted" title="${E(f.path)}">${E(f.path)}</span><button data-un="${E(f.name)}">Stop sharing</button></div>`).join('')
    : '<p class="muted">None. Agents only see their own /work folder.</p>';
  $('sessions').innerHTML = s.sessions.length ? s.sessions.map(x => `<div class="row"><span class="dot on"></span><span class="grow">Run ${E(x.run)} · <code>${E(x.image)}</code> · network ${E(x.network)} · ${x.steps} steps</span><button data-open="${E(x.dir)}">Files</button><button data-stop="${E(x.run)}">Stop</button></div>`).join('')
    : '<p class="muted">Nothing running.</p>';
  const a = $('again'); if (a) a.onclick = async () => { a.disabled = true; draw(await sb.detect()); };
  const st = $('start'); if (st) st.onclick = async () => { st.disabled = true; st.textContent = 'Starting (the first time downloads a kernel)…'; draw(await sb.start()); };
  document.querySelectorAll('[data-un]').forEach(b => b.onclick = async () => draw(await sb.unshare(b.dataset.un)));
  document.querySelectorAll('[data-open]').forEach(b => b.onclick = () => sb.open(b.dataset.open));
  document.querySelectorAll('[data-stop]').forEach(b => b.onclick = async () => draw(await sb.stop(b.dataset.stop)));
}
function log(html, cls = '') { const d = document.createElement('div'); d.className = 'ev ' + cls; d.innerHTML = `<span class="t">${t()}</span>${html}`; $('log').append(d); $('log').scrollTop = 1e9; while ($('log').children.length > 300) $('log').firstChild.remove(); }
sb.on('sb:event', ev => {
  if (ev.kind === 'start') log(`Run ${E(ev.run)}: starting <code>${E(ev.image)}</code>, network ${E(ev.network)}…`);
  else if (ev.kind === 'cmd') log(`<span class="cmd">$ ${E(ev.cmd.length > 600 ? ev.cmd.slice(0, 600) + '…' : ev.cmd)}</span>`);
  else if (ev.kind === 'out') log(E(ev.text.length > 4000 ? ev.text.slice(0, 4000) + '\n…' : ev.text), ev.code ? 'err' : '');
  else if (ev.kind === 'file') log(`wrote /work/${E(String(ev.path).replace(/^\/?work\/?/, ''))} (${ev.bytes} bytes)`);
  else if (ev.kind === 'net') log(`${ev.allowed ? 'allowed' : 'refused'} ${E(ev.host)}`, 'net');
  else if (ev.kind === 'close') log(`Run ${E(ev.run)}: machine removed`);
  sb.status().then(draw);
});
sb.on('sb:status', draw);
$('share').onclick = async () => draw(await sb.share());
$('clear').onclick = () => { $('log').innerHTML = ''; };
sb.status().then(draw);
