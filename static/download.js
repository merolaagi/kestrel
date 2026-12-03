'use strict';
(async () => {
  const el = document.getElementById('dl'), E = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  document.getElementById('srv').textContent = location.origin;
  let r;
  try { r = await fetch('/api/desktop/downloads', { credentials: 'same-origin' }); } catch (e) { el.innerHTML = '<p class="err">Could not reach the server.</p>'; return; }
  if (r.status === 401) { el.innerHTML = `<div class="card"><p>Sign in to Kestrel first, then come back to this page.</p><p><a class="btn primary" href="/">Sign in</a></p></div>`; return; }
  const v = await r.json();
  if (!v.files.length) { el.innerHTML = '<div class="card"><p>No build has been published here yet. Whoever runs this server publishes one with <code>./scripts/publish-desktop.sh</code>.</p></div>'; return; }
  const [f, ...older] = v.files.filter(x => x.name.endsWith('.dmg')).concat(v.files.filter(x => !x.name.endsWith('.dmg')));
  const mb = b => (b / 1048576).toFixed(0) + ' MB';
  el.innerHTML = `<div class="card dl-card"><a class="btn primary dl-btn" href="${E(f.url)}" download>Download ${E(f.name)}</a>
    <p class="muted small">${mb(f.bytes)} · built ${E(f.built)}</p>${f.sha256 ? `<p class="small">SHA-256: <code class="dl-sha">${E(f.sha256)}</code><br><span class="muted">To check the file: <code>shasum -a 256 ~/Downloads/${E(f.name)}</code> should print the same.</span></p>` : ''}</div>
    ${older.length ? `<details><summary>Other files</summary><ul>${older.map(o => `<li><a href="${E(o.url)}" download>${E(o.name)}</a> · ${mb(o.bytes)} · ${E(o.built)}</li>`).join('')}</ul></details>` : ''}`;
})();
