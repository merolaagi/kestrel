/* Kestrel v2.7 drill-down: every name, number, bar and row opens what is behind it.

   Mark anything with data-drill="<dim>" data-key="<key>" (a table row, a cell, a chip) and a click opens the drill
   panel: totals, trend, what it splits into and the latest calls. Inside the panel every split, day and call opens
   further, narrowing the slice step by step (department → model → a day), with breadcrumbs to step back.
   Charts call K.drill() from Ink's onPick. Uses window.K helpers. */
(function () {
'use strict';
const { A, S, api, E, $, toast, dialog, money, num, tok, when, drawScope } = window.K;
const NAMES = { company: 'Company', department: 'Department', person: 'Person', model: 'Model', provider: 'Provider', platform: 'Platform',
  task_type: 'Kind of work', build: 'Project', key: 'Key', status: 'Call outcome', day: 'Day', all: 'Everything' };
const SPLITS = [['department', 'Departments'], ['model', 'Models'], ['build', 'Projects'], ['task_type', 'Kinds of work'], ['platform', 'Platforms'], ['person', 'People'], ['status', 'Call outcomes']];
const D = { path: [], stack: [], reason: '' };

/* attribute helper for templates: `<tr${K.dr('model', m)}>` */
const dr = (dim, key) => key == null || key === '' ? '' : ` data-drill="${E(dim)}" data-key="${E(String(key))}" tabindex="0"`;
const namesOn = () => !!(S.named && S.named.key === JSON.stringify([S.company, S.dept, S.days]));

function panel() {
  let p = $('#drill');
  if (!p) {
    p = document.createElement('aside'); p.id = 'drill'; p.className = 'drill'; p.setAttribute('role', 'dialog'); p.setAttribute('aria-modal', 'false'); p.hidden = true;
    const sh = document.createElement('div'); sh.id = 'drillShade'; sh.className = 'drill-shade'; sh.hidden = true; sh.onclick = close;
    document.body.append(sh, p);
  }
  return p;
}
function close() { const p = $('#drill'); if (p) p.hidden = true; const s = $('#drillShade'); if (s) s.hidden = true; D.path = []; D.stack = []; }

/* open a slice. fresh=true starts a new path; otherwise it narrows the current one. */
async function open(dim, key, label, fresh = true) {
  if (dim === 'person' && !namesOn() && String(key) !== String(S.me.id) && !D.reason) {
    const v = await dialog('Open one person’s usage', `<p>Looking at one person's AI use is written to the audit log with your reason, the same as revealing names on People.</p><label class="f">Reason<input name="reason" required minlength="4" maxlength="300" placeholder="e.g. budget review for Finance"></label>`, 'Open');
    if (!v) return; D.reason = v.reason;
  }
  if (fresh) D.path = [];
  if (D.path.length && D.path[D.path.length - 1][0] === dim) D.path.pop();
  D.path.push([dim, String(key), label || '']);
  await load();
}

async function load() {
  const p = panel(); p.hidden = false; $('#drillShade').hidden = false; p.scrollTop = 0;
  const [dim, key] = D.path[D.path.length - 1];
  const within = D.path.slice(0, -1).map(([d, k]) => d + ':' + k).join(',');
  const qs = new URLSearchParams({ dim, key, days: S.days || 30 });
  if (S.company && !D.path.some(x => x[0] === 'company')) qs.set('company_id', S.company);
  if (S.dept && !D.path.some(x => x[0] === 'department')) qs.set('dept_id', S.dept);
  if (within) qs.set('within', within);
  const naming = namesOn() || !!D.reason; if (naming) qs.set('names', 'true'); if (D.reason) qs.set('reason', D.reason);
  if (!p.innerHTML) p.innerHTML = '<div class="empty">Loading…</div>';
  p.classList.add('busy');
  let v;
  try { v = await api('/api/drill?' + qs); } catch (e) { p.classList.remove('busy'); p.innerHTML = head(null) + `<p class="err">${E(e.message)}</p>`; wire(p, null); if (D.path.length > 1) D.path.pop(); return; }
  p.classList.remove('busy');
  D.path[D.path.length - 1][2] = v.title;
  const k = v.kpis, scope = `last ${v.days} days`;
  p.innerHTML = head(v) + `
    ${v.links.length ? `<div class="drill-links">${v.links.map((l, i) => `<button class="btn" data-dl="${i}">${E(l.label)} ›</button>`).join('')}</div>` : ''}
    <div class="drill-kpis">${[[money(k.cost), 'Spend'], [tok(k.tokens), 'Tokens'], [num(k.calls), 'Calls'], [k.people, 'People'], [k.models, 'Models'], [k.projects, 'Projects'],
      [k.calls ? (k.errors / k.calls * 100).toFixed(1) + '%' : '—', 'Failed or blocked'], [k.avg_latency_ms ? (k.avg_latency_ms / 1000).toFixed(1) + ' s' : '—', 'Avg latency']]
      .concat(k.value != null ? [[money(k.value), 'Value logged'], [k.cost ? (k.value / k.cost).toFixed(1) + '×' : '—', 'Value per $1']] : [])
      .map(([a, b]) => `<div><b>${a}</b><span>${b}</span></div>`).join('')}</div>
    ${k.calls ? `<h4>${v.trend.unit === 'hour' ? 'Spend by hour' : 'Spend by day'} <span class="muted small">${v.trend.unit === 'hour' ? 'click an hour to see its calls' : 'click a day to open it'}</span></h4><div id="drTrend" class="drill-chart"></div>` : `<p class="note">No usage in this slice, ${scope}.</p>`}
    ${SPLITS.filter(([s]) => v.splits[s]).map(([s, t]) => split(s, t, v.splits[s], k.cost)).join('')}
    ${v.names_hidden && v.splits.person ? `<p class="note">People are anonymous. ${v.can_reveal ? 'Reveal names on <a href="#people" data-go="people">People</a> (with a reason) to open individuals.' : ''}</p>` : ''}
    ${v.recent.length ? `<h4>Latest calls <span class="muted small">${v.recent.length} shown · click one for every detail</span></h4>
      <div class="tw"><table class="drill-calls"><tr><th>When</th><th>Model</th><th>Department</th><th>Project</th><th>Work</th><th class="n">Tokens</th><th class="n">Cost</th><th></th></tr>
      ${v.recent.map((c, i) => `<tr data-call="${i}" tabindex="0"><td class="small">${when(c.ts)}</td><td class="mono small"><a href="#" data-nar="model" data-k="${E(c.model)}">${E(c.model)}</a></td>
        <td>${c.department.id ? `<a href="#" data-nar="department" data-k="${c.department.id}">${E(c.department.name)}</a>` : E(c.department.name || '—')}</td>
        <td>${c.project.id ? `<a href="#" data-nar="build" data-k="${c.project.id}">${E(c.project.name)}</a>` : `<span class="muted">${E(c.project.name || '—')}</span>`}</td>
        <td><a href="#" data-nar="task_type" data-k="${E(c.task_type)}">${E(c.task_type.replace(/_/g, ' '))}</a></td><td class="n">${tok(c.tokens)}</td><td class="n">${money(c.cost)}</td>
        <td>${c.status !== 'ok' ? `<span class="chip ${c.status === 'blocked' ? 'warn' : 'bad'}">${E(c.status)}</span>` : ''}</td></tr>
        <tr class="drill-call" data-callx="${i}" hidden><td colspan="8">${callDetail(c)}</td></tr>`).join('')}</table></div>` : ''}`;
  if (k.calls) Ink.line($('#drTrend'), { x: v.trend.x, series: [{ name: 'Spend', values: v.trend.cost }, { name: 'Tokens (M)', values: v.trend.tokens.map(t => +(t / 1e6).toFixed(2)) }] },
    { zero: true, height: 190, format: x => x >= 1000 ? (x / 1000).toFixed(1) + 'k' : x, onPick: i => v.trend.unit === 'hour' ? hour(p, v.trend.x[i]) : open('day', v.trend.keys[i], '', false), pickLabel: 'Trend. Click a point to open it.' });
  wire(p, v);
}

function head(v) {
  const crumbs = D.path.map(([d, , l], i) => `<button class="drill-crumb${i === D.path.length - 1 ? ' on' : ''}" data-crumb="${i}"><span>${E(NAMES[d] || d)}</span>${E(l || '…')}</button>`).join('<span class="drill-sep">›</span>');
  return `<div class="drill-head"><div class="drill-crumbs">${crumbs}</div><span class="spacer"></span><button class="ink-tool" data-dclose aria-label="Close">✕</button></div>
    ${v ? `<h3>${E(v.title)}</h3><p class="muted small">${E(v.sub)}${D.path.length > 1 ? ' · within ' + D.path.slice(0, -1).map(x => E(x[2])).join(' › ') : ''}${v.trend.unit === 'day' ? ` · last ${v.days} days` : ''}</p>` : ''}`;
}

function split(s, title, rows, total) {
  const max = Math.max(...rows.map(r => r.cost), 0.0001);
  return `<h4>${title}</h4><ul class="drill-split">${rows.map(r => `<li${r.open ? ` data-nar="${s}" data-k="${E(r.key)}" tabindex="0" class="open"` : ' title="Not something you can open"'}>
    <span class="lab">${E(r.label)}</span><span class="bar"><i style="width:${(r.cost / max * 100).toFixed(1)}%"></i></span>
    <span class="n">${money(r.cost)}</span><span class="n muted small">${total ? (r.cost / total * 100).toFixed(0) + '%' : ''} · ${num(r.calls)} calls</span></li>`).join('')}</ul>`;
}

function callDetail(c) {
  const f = [['When', new Date(c.ts).toLocaleString()], ['Model', c.model + (c.provider ? ' · ' + c.provider : '')], ['Asked for', c.routed_from ? c.routed_from + ' (routed by FinOps)' : ''],
    ['Platform', c.platform], ['Source', c.source], ['Person', c.person.name || 'anonymous'], ['Input tokens', num(c.input_tokens)], ['Output tokens', num(c.output_tokens)],
    ['Cost', '$' + c.cost.toFixed(4)], ['Latency', (c.latency_ms / 1000).toFixed(2) + ' s'], ['Outcome', c.status], ['Error', c.error], ['Request id', c.request_id]].filter(x => x[1]);
  return `<dl class="drill-dl">${f.map(([a, b]) => `<dt>${a}</dt><dd>${E(b)}</dd>`).join('')}</dl>
    <div class="row">${c.person.id ? `<button class="btn" data-nar="person" data-k="${c.person.id}">This person</button>` : ''}<button class="btn" data-day="${c.ts.slice(0, 10)}">That whole day</button><button class="btn" data-nar="platform" data-k="${E(c.platform)}">${E(c.platform)} calls</button></div>`;
}

function hour(p, h) {
  const hh = h.slice(0, 2); let first = null;
  p.querySelectorAll('tr[data-call]').forEach(tr => tr.classList.remove('hit'));
  const rows = [...p.querySelectorAll('tr[data-call]')];
  const v = rows.filter(tr => { const c = D.last && D.last.recent[+tr.dataset.call]; return c && new Date(c.ts).getUTCHours() === +hh; });
  v.forEach(tr => { tr.classList.add('hit'); first = first || tr; });
  if (first) first.scrollIntoView({ behavior: 'smooth', block: 'center' }); else toast(`No calls at ${h} among the latest shown`);
}

function wire(p, v) {
  D.last = v;
  p.querySelector('[data-dclose]').onclick = close;
  p.querySelectorAll('[data-crumb]').forEach(b => b.onclick = () => { D.path = D.path.slice(0, +b.dataset.crumb + 1); load(); });
  if (!v) return;
  const nar = el => { open(el.dataset.nar, el.dataset.k, el.textContent.trim(), false); };
  p.querySelectorAll('[data-nar]').forEach(el => { el.onclick = e => { e.preventDefault(); e.stopPropagation(); nar(el); }; el.onkeydown = e => { if (e.key === 'Enter') nar(el); }; });
  p.querySelectorAll('[data-day]').forEach(el => el.onclick = e => { e.stopPropagation(); open('day', el.dataset.day, '', false); });
  p.querySelectorAll('tr[data-call]').forEach(tr => { const t = () => { const x = p.querySelector(`[data-callx="${tr.dataset.call}"]`); x.hidden = !x.hidden; tr.classList.toggle('on', !x.hidden); };
    tr.onclick = t; tr.onkeydown = e => { if (e.key === 'Enter') t(); }; });
  p.querySelectorAll('[data-dl]').forEach(b => b.onclick = () => follow(v.links[+b.dataset.dl]));
}

function follow(l) {
  if (l.drill) return open(l.drill[0], l.drill[1], '', true);
  close();
  if (l.scope_company) { if (S.me.role === 'owner') { S.company = l.scope_company; S.dept = null; drawScope(); } S.shell.show('spend'); return; }
  if (l.build) { S.build = l.build; S.shell.show('studio'); return; }
  if (l.dept) { if (S.me.role === 'owner' && l.company) S.company = l.company; if (!['dept_head', 'member'].includes(S.me.role)) S.dept = l.dept; drawScope(); }
  if (l.go) S.shell.show(l.go);
}

// any element marked data-drill opens it; buttons, links and form fields inside a row keep their own behaviour
const SKIP = 'button,a,select,input,textarea,label,[data-act],[data-go],.drill';
document.addEventListener('click', e => {
  const t = e.target.closest('[data-drill]'); if (!t || !S.shell) return;
  const inner = e.target.closest(SKIP); if (inner && t.contains(inner) && inner !== t) return;
  e.preventDefault(); open(t.dataset.drill, t.dataset.key, t.dataset.label || t.textContent.trim().split('\n')[0].slice(0, 60), true);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && $('#drill') && !$('#drill').hidden && !document.querySelector('dialog[open]')) { close(); return; }
  if (e.key !== 'Enter') return; const t = e.target.closest && e.target.closest('[data-drill]'); if (t && e.target === t) { e.preventDefault(); t.click(); }
});
window.addEventListener('hashchange', close);

Object.assign(window.K, { drill: (dim, key, label) => open(dim, key, label, true), dr });
A.drillAll = () => open('all', '', 'Everything in view', true);
})();
