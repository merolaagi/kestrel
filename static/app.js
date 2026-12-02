/* Kestrel dashboard. Plain JS on the Ink kit. No inline handlers (strict CSP): everything is delegated. */
(function () {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const E = s => Ink.esc(s).replace(/'/g, '&#39;');
const S = { me: null, scope: null, company: null, dept: null, days: 30, shell: null, page: null, named: null };

const PAGES = {
  fleet: ['owner', 'company_admin', 'analyst'],
  departments: ['owner', 'company_admin', 'dept_head', 'analyst'],
  people: ['owner', 'company_admin', 'dept_head', 'analyst'],
  scout: ['owner', 'company_admin', 'dept_head', 'analyst'],
  findings: ['owner', 'company_admin', 'dept_head', 'analyst'],
  audit: ['owner', 'company_admin'],
  policies: ['owner', 'company_admin'],
  import: ['owner', 'company_admin'],
  directory: ['owner', 'company_admin', 'dept_head'],
  settings: ['owner'],
  integrations: ['owner', 'company_admin'],
  finops: ['owner', 'company_admin', 'dept_head', 'analyst'],
  compliance: ['owner', 'company_admin', 'analyst'],
  shadow: ['owner', 'company_admin'],
  connectors: ['owner', 'company_admin'],
};
const ADMIN = r => r === 'owner' || r === 'company_admin';
const MANAGER = r => ADMIN(r) || r === 'dept_head';

// ------------------------------------------------------------------ formatting
const money = v => v == null ? '—' : '$' + Number(v).toLocaleString(undefined, { minimumFractionDigits: v < 100 ? 2 : 0, maximumFractionDigits: v < 100 ? 2 : 0 });
const num = v => v == null ? '—' : Number(v).toLocaleString();
const tok = v => v == null ? '—' : v >= 1e9 ? (v / 1e9).toFixed(2) + 'B' : v >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : v >= 1e3 ? (v / 1e3).toFixed(1) + 'k' : String(v);
const bytes = v => v >= 1e9 ? (v / 1e9).toFixed(2) + ' GB' : v >= 1e6 ? (v / 1e6).toFixed(1) + ' MB' : v >= 1e3 ? (v / 1e3).toFixed(0) + ' kB' : (v || 0) + ' B';
const when = iso => { if (!iso) return '—'; const d = new Date(iso + (iso.endsWith('Z') ? '' : 'Z')); const s = (Date.now() - d) / 1000;
  return s < 90 ? 'just now' : s < 3600 ? Math.round(s / 60) + ' min ago' : s < 86400 ? Math.round(s / 3600) + ' h ago' : s < 86400 * 30 ? Math.round(s / 86400) + ' d ago' : d.toLocaleDateString(); };
const pctCls = p => p == null ? '' : p >= 100 ? 'bad' : p >= 80 ? 'warn' : 'ok';
const meter = (p, cls) => `<div class="meter ${cls || ''}" title="${p == null ? '' : p.toFixed(0) + '%'}"><i style="width:${Math.max(0, Math.min(100, p || 0))}%"></i></div>`;
const stage = s => `<span class="stage ${E(s)}">${E(s)}</span>`;
const sev = s => `<span class="chip ${s === 'bad' ? 'bad' : s === 'warn' ? 'warn' : 'info'}">${E(s)}</span>`;
const delta = (d, upIsBad = true) => d == null ? '' : `<div class="d ${d > 0 === upIsBad ? 'up' : 'down'}">${d > 0 ? '▲' : '▼'} ${Math.abs(d)}% vs prior</div>`;
const dr = (dim, key) => key == null || key === '' && dim !== 'all' ? '' : ` data-drill="${E(dim)}" data-key="${E(String(key))}" tabindex="0"`;
const kpi = (v, l, d = '', o = null) => `<div class="kpi"${o ? dr(o[0], o[1]) + ` title="Open what makes up this number"` : ''}><div class="v">${v}</div><div class="l">${E(l)}</div>${d}</div>`;
const ALL = ['all', ''];
const empty = t => `<div class="empty">${E(t)}</div>`;

// ------------------------------------------------------------------ api
async function api(path, opt = {}) {
  const o = { method: opt.method || 'GET', headers: {}, credentials: 'same-origin' };
  if (o.method !== 'GET' && S.me) o.headers['x-csrf-token'] = S.me.csrf;
  if (S.me && S.me.role === 'owner' && S.company) o.headers['x-kestrel-company'] = String(S.company);
  if (opt.form) o.body = opt.form;
  else if (opt.body !== undefined) { o.headers['content-type'] = 'application/json'; o.body = JSON.stringify(opt.body); }
  const r = await fetch(path, o);
  if (r.status === 401 && !path.startsWith('/api/auth')) { showLogin(); throw new Error('Signed out'); }
  let j = null; try { j = await r.json(); } catch (_) { /* empty body */ }
  if (!r.ok) { const d = j && j.detail; const err = new Error(d && typeof d === 'object' ? (d.message || JSON.stringify(d)) : (d || (j && j.error && j.error.message) || r.statusText)); err.status = r.status; err.data = d; throw err; }
  return j;
}
const q = (extra = {}) => { const p = new URLSearchParams(); p.set('days', S.days);
  if (S.company) p.set('company_id', S.company); if (S.dept) p.set('dept_id', S.dept);
  for (const [k, v] of Object.entries(extra)) { if (v === null) p.delete(k); else p.set(k, v); } return '?' + p; };

function toast(msg, bad) { const t = $('#toast'); t.textContent = msg; t.className = 'toast' + (bad ? ' bad' : ''); t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => t.hidden = true, bad ? 6000 : 3000); }

function dialog(title, html, okLabel = 'Save') {
  return new Promise(res => { const d = $('#dlg'); $('#dlgTitle').textContent = title; $('#dlgBody').innerHTML = html; $('#dlgOk').textContent = okLabel;
    d.onclose = () => { if (d.returnValue !== 'ok') return res(null); const fd = new FormData($('#dlgForm')); const o = {};
      for (const [k, v] of fd.entries()) o[k] = v; $('#dlgForm').querySelectorAll('input[type=checkbox]').forEach(c => o[c.name] = c.checked); res(o); };
    d.returnValue = ''; d.showModal(); const f = d.querySelector('#dlgBody input,#dlgBody select,#dlgBody textarea'); if (f) f.focus(); });
}

async function guard(el, fn) { try { el.innerHTML = '<div class="empty">Loading…</div>'; await fn(); } catch (e) { if (e.message !== 'Signed out') el.innerHTML = `<p class="err">${E(e.message)}</p>`; } }

// ------------------------------------------------------------------ scope bar
function companyName(id) { const c = (S.scope.companies || []).find(c => c.id === id); return c ? c.name : ''; }
function deptsOf(cid) { return cid ? ((S.scope.companies.find(c => c.id === cid) || {}).departments || []) : S.scope.companies.flatMap(c => c.departments.map(d => ({ ...d, company: c.name }))); }
function drawScope() {
  const cs = $('#scCompany'), ds = $('#scDept'); const cos = S.scope.companies;
  if (S.me.role === 'owner') cs.innerHTML = '<option value="">All companies</option>' + cos.map(c => `<option value="${c.id}">${E(c.name)}</option>`).join('');
  else cs.innerHTML = cos.map(c => `<option value="${c.id}">${E(c.name)}</option>`).join('');
  cs.hidden = S.me.role !== 'owner';
  cs.value = S.company || '';
  const dl = deptsOf(S.company);
  ds.innerHTML = '<option value="">All departments</option>' + dl.map(d => `<option value="${d.id}">${E(d.name)}${d.company ? ' · ' + E(d.company) : ''}</option>`).join('');
  ds.hidden = ['dept_head', 'member'].includes(S.me.role) || !S.company;
  ds.value = S.dept || '';
}
function bindScope() {
  $('#scCompany').onchange = e => { S.company = +e.target.value || null; S.dept = null; drawScope(); refresh(); };
  $('#scDept').onchange = e => { S.dept = +e.target.value || null; refresh(); };
  $('#scDays').onchange = e => { S.days = +e.target.value; refresh(); };
}
function refresh() { if (S.page && R[S.page]) R[S.page](); Bystander.nudges(); }
function needCompany(el, what) {
  el.innerHTML = `<div class="card"><p>${E(what)} works on one company at a time. Pick one:</p><div class="row">${S.scope.companies.map(c => `<button class="btn" data-act="pickCompany" data-id="${c.id}">${E(c.name)}</button>`).join('')}</div></div>`;
}

// ------------------------------------------------------------------ pages
const R = {};

R.fleet = () => guard($('#fleetBody'), async () => {
  const cos = await api('/api/companies' + q({ company_id: null, dept_id: null }));
  const el = $('#fleetBody');
  if (!cos.length) return el.innerHTML = empty('No companies yet. Add one in Directory.');
  cos.sort((a, b) => (b.new_to_ai - a.new_to_ai) || (a.score - b.score));
  const tot = cos.reduce((s, c) => s + c.cost, 0), act = cos.reduce((s, c) => s + c.active_people, 0), hc = cos.reduce((s, c) => s + c.headcount, 0);
  el.innerHTML = `<div class="kpis">${kpi(cos.length, 'Companies', '', ALL)}${kpi(cos.filter(c => c.new_to_ai).length, 'New to AI')}${kpi(money(tot), `Spend, ${S.days} days`)}${kpi(hc ? Math.round(act / hc * 100) + '%' : '—', 'People active')}</div>
  <h2>Who needs a start</h2>
  <div class="tw"><table><tr><th>Company</th><th>Stage</th><th>Maturity</th><th class="n">Days on AI</th><th class="n">Active / people</th><th class="n">Spend</th><th class="n">Tokens</th><th></th></tr>
  ${cos.map(c => `<tr${dr('company', c.id)}><td><b>${E(c.name)}</b><span class="sub">${E(c.industry)} · ${E(c.size_band)} · ${c.departments} departments</span></td><td>${stage(c.stage)}${c.new_to_ai ? ' <span class="chip info">new to AI</span>' : ''}</td>
   <td><div class="row">${meter(c.score)}<span class="small">${c.score}</span></div></td><td class="n">${c.days_on_ai}</td><td class="n">${c.active_people} / ${c.headcount}</td>
   <td class="n">${money(c.cost)}</td><td class="n">${tok(c.tokens)}</td><td class="c"><button class="btn" data-act="openCompany" data-id="${c.id}">Open</button></td></tr>`).join('')}</table></div>
  <h2>Maturity signals</h2><figure class="ink-figure"><div id="fleetRadar"></div><figcaption><b>Figure 1:</b> each spoke is 0–100, further out is better. Scored from the last 30 days of usage, goals, budgets and policy.</figcaption></figure>
  <h2>Spend by company</h2><div class="card"><div id="fleetBar"></div></div>`;
  const spokes = [['adoption', 'Adoption'], ['depth', 'Depth'], ['breadth', 'Breadth'], ['value', 'Value'], ['governance', 'Governance'], ['efficiency', 'Efficiency']]
    .map(([key, label]) => ({ key, label, short: label }));
  Ink.radar($('#fleetRadar'), { spokes, series: cos.slice(0, 6).map(c => ({ name: c.name, values: c.signals })) });
  const bySpend = [...cos].sort((a, b) => b.cost - a.cost);
  Ink.bar($('#fleetBar'), { x: bySpend.map(c => c.name.split(' ')[0]), series: [{ name: 'Spend', values: bySpend.map(c => c.cost) }] }, { format: v => '$' + Math.round(v).toLocaleString(), height: 260, onPick: i => K.drill('company', bySpend[i].id, bySpend[i].name) });
});

R.spend = () => guard($('#spendBody'), async () => {
  const [s, d, plat, task, prov] = await Promise.all([api('/api/summary' + q()), api('/api/daily' + q()), api('/api/breakdown' + q({ by: 'platform' })),
    api('/api/breakdown' + q({ by: 'task_type' })), api('/api/breakdown' + q({ by: 'provider' }))]);
  const scopeTxt = S.dept ? deptsOf(S.company).find(x => x.id === S.dept)?.name : S.company ? companyName(S.company) : (S.me.role === 'owner' ? 'All companies' : S.me.company?.name || '');
  $('#spendBody').innerHTML = `<p class="lede">${E(scopeTxt)} · last ${S.days} days</p>
  <div class="kpis">${kpi(money(s.cost), 'Spend', delta(s.delta.cost), ALL)}${kpi(tok(s.tokens), 'Tokens', delta(s.delta.tokens), ALL)}${kpi(num(s.calls), 'Calls', delta(s.delta.calls), ALL)}
  ${kpi(num(s.active_people), 'Active people', delta(s.delta.active_people, false), ALL)}${kpi(s.models, 'Models used', '', ALL)}${kpi(bytes(s.bytes), 'Bandwidth', '', ALL)}
  ${kpi(s.calls ? (s.errors / s.calls * 100).toFixed(1) + '%' : '—', 'Failed or blocked', '', s.errors ? ['status', 'error'] : null)}${kpi(s.avg_latency_ms ? (s.avg_latency_ms / 1000).toFixed(1) + ' s' : '—', 'Avg latency', '', ALL)}</div>
  <h2>Daily spend</h2><figure class="ink-figure"><div id="spLine"></div><figcaption><b>Figure 1:</b> spend per day in USD, all platforms. Click a day to see what it went to.</figcaption></figure>
  <h2>Daily tokens</h2><figure class="ink-figure"><div id="spTok"></div><figcaption><b>Figure 2:</b> input plus output tokens per day. Click a day to open it.</figcaption></figure>
  <div class="grid"><div><h3>By platform</h3><div class="card"><div id="spPlat"></div></div></div><div><h3>By kind of work</h3><div class="card"><div id="spTask"></div></div></div></div>
  <h2>By provider</h2>${table(prov, 'Provider', 'provider')}`;
  const dayKey = i => { const t = new Date(); t.setUTCDate(t.getUTCDate() - (d.x.length - 1 - i)); return t.toISOString().slice(0, 10); };
  Ink.line($('#spLine'), { x: d.x, series: [{ name: 'Spend', values: d.cost }] }, { format: v => '$' + v.toLocaleString(), zero: true, height: 260, onPick: i => K.drill('day', dayKey(i)) });
  Ink.line($('#spTok'), { x: d.x, series: [{ name: 'Tokens', values: d.tokens }] }, { format: tok, zero: true, height: 220, onPick: i => K.drill('day', dayKey(i)) });
  Ink.bar($('#spPlat'), { x: plat.map(r => r.key.replace('_', ' ')), series: [{ name: 'Spend', values: plat.map(r => r.cost) }] }, { format: v => '$' + Math.round(v), height: 240, onPick: i => K.drill('platform', plat[i].key) });
  Ink.bar($('#spTask'), { x: task.map(r => r.key.replace('_', ' ')), series: [{ name: 'Spend', values: task.map(r => r.cost) }] }, { format: v => '$' + Math.round(v), height: 240, onPick: i => K.drill('task_type', task[i].key) });
  if (prov.length || plat.length) $('#spendBody').insertAdjacentHTML('beforeend', `<div class="grid"><div><h3>Platforms</h3>${table(plat, 'Platform', 'platform')}</div><div><h3>Kinds of work</h3>${table(task, 'Kind of work', 'task_type')}</div></div>`);
});

function table(rows, label, dim = 'model') {
  if (!rows.length) return empty('No usage in this period.');
  const tot = rows.reduce((s, r) => s + r.cost, 0);
  return `<div class="tw"><table class="hl1"><tr><th>${label}</th><th class="n">Spend</th><th class="n">Share</th><th class="n">Calls</th><th class="n">People</th><th class="n">Input</th><th class="n">Output</th><th class="n">Latency</th></tr>
  ${rows.map(r => `<tr${dr(dim, r.key === '—' ? '' : r.key)}><td>${E(r.key)}${r.tier ? ` <span class="chip">${E(r.tier)}</span>` : ''}${r.provider ? `<span class="sub">${E(r.provider)}</span>` : ''}</td><td class="n">${money(r.cost)}</td><td class="n">${tot ? (r.cost / tot * 100).toFixed(1) + '%' : '—'}</td>
  <td class="n">${num(r.calls)}</td><td class="n">${num(r.people)}</td><td class="n">${tok(r.input_tokens)}</td><td class="n">${tok(r.output_tokens)}</td><td class="n">${r.avg_latency_ms ? (r.avg_latency_ms / 1000).toFixed(1) + ' s' : '—'}</td></tr>`).join('')}
  <tr class="tot"><td>Total</td><td class="n">${money(tot)}</td><td class="n">100%</td><td class="n">${num(rows.reduce((s, r) => s + r.calls, 0))}</td><td></td><td class="n">${tok(rows.reduce((s, r) => s + r.input_tokens, 0))}</td><td class="n">${tok(rows.reduce((s, r) => s + r.output_tokens, 0))}</td><td></td></tr></table></div>`;
}

R.models = () => guard($('#modelsBody'), async () => {
  const [use, cat] = await Promise.all([api('/api/breakdown' + q({ by: 'model' })), api('/api/models')]);
  const owner = S.me.role === 'owner';
  $('#modelsBody').innerHTML = `<h2>Which models were used</h2>${table(use, 'Model', 'model')}
  <h2>Catalog and prices</h2><p class="note">Prices are USD per million tokens and drive every cost figure. Seed values are starting points: check them against each vendor's price sheet.</p>
  ${owner ? '<div class="row end"><button class="btn primary" data-act="editModel">Add model</button></div>' : ''}
  <div class="tw"><table><tr><th>Model</th><th>Provider</th><th>Tier</th><th class="n">Input $/M</th><th class="n">Output $/M</th><th>Gateway</th>${owner ? '<th></th>' : ''}</tr>
  ${cat.map(m => `<tr${dr('model', m.model)}><td>${E(m.model)}${m.upstream_model && m.upstream_model !== m.model ? `<span class="sub mono">${E(m.upstream_model)}</span>` : ''}</td><td>${E(m.provider)}</td><td><span class="chip">${E(m.tier)}</span></td>
  <td class="n">${m.input_per_m.toFixed(2)}</td><td class="n">${m.output_per_m.toFixed(2)}</td>
  <td>${!m.enabled ? '<span class="chip">disabled</span>' : m.configured ? '<span class="chip ok">live</span>' : '<span class="chip warn">no provider key</span>'}</td>
  ${owner ? `<td class="c"><button class="btn" data-act="editModel" data-m='${E(JSON.stringify(m))}'>Edit</button></td>` : ''}</tr>`).join('')}</table></div>`;
});

R.mine = () => guard($('#mineBody'), async () => {
  const rows = await api('/api/me/usage?days=' + S.days);
  const c = rows.reduce((s, r) => s + r.cost, 0), t = rows.reduce((s, r) => s + r.tokens, 0), n = rows.reduce((s, r) => s + r.calls, 0);
  $('#mineBody').innerHTML = `<div class="kpis">${kpi(money(c), 'My spend', '', ['person', S.me.id])}${kpi(tok(t), 'My tokens', '', ['person', S.me.id])}${kpi(num(n), 'My calls', '', ['person', S.me.id])}</div>
  <h2>By model</h2>${rows.length ? `<div class="tw"><table><tr><th>Model</th><th class="n">Calls</th><th class="n">Tokens</th><th class="n">Spend</th></tr>${rows.sort((a, b) => b.cost - a.cost).map(r => `<tr${dr('model', r.model)}><td>${E(r.model)}</td><td class="n">${num(r.calls)}</td><td class="n">${tok(r.tokens)}</td><td class="n">${money(r.cost)}</td></tr>`).join('')}</table></div>` : empty('No usage yet. Create a key on Gateway → Keys to get started.')}`;
});

R.departments = () => guard($('#deptBody'), async () => {
  const rows = await api('/api/departments' + q({ dept_id: null }));
  if (!rows.length) return $('#deptBody').innerHTML = empty('No departments in this view.');
  const multi = new Set(rows.map(r => r.company_id)).size > 1, mg = MANAGER(S.me.role);
  let last = null;
  const body = rows.map(d => { let sec = ''; if (multi && d.company !== last) { last = d.company; sec = `<tr class="sec"${dr('company', d.company_id)}><td colspan="8">${E(d.company)}</td></tr>`; }
    return sec + `<tr${dr('department', d.id)}><td><b>${E(d.name)}</b><span class="sub">${E(d.kind)}</span></td><td class="n">${d.active_people} / ${d.headcount}</td><td class="n">${money(d.cost)}</td><td class="n">${money(d.mtd_cost)}</td>
    <td>${d.budget == null ? '<span class="muted small">no budget</span>' : `<div class="row">${meter(d.budget_pct, pctCls(d.budget_pct))}<span class="small">${d.budget_pct}% of ${money(d.budget)}</span>${d.hard_cap ? ' <span class="chip">hard cap</span>' : ''}</div>`}</td>
    <td>${d.goal ? `<div class="row">${meter(d.goal.pct, d.goal.pct >= 100 ? 'ok' : '')}<span class="small">${E(d.goal.name)}: ${(+d.goal.actual).toFixed(1)} / ${d.goal.target}</span></div>` : '<span class="muted small">no goal</span>'}</td>
    <td class="n">${money(d.mtd_value)}</td><td class="c">${mg ? `<button class="btn" data-act="budget" data-id="${d.id}" data-b="${d.budget ?? ''}" data-h="${d.hard_cap}">Budget</button> ` : ''}<button class="btn" data-act="openRoi" data-id="${d.id}" data-c="${d.company_id}">ROI</button></td></tr>`; }).join('');
  const over = rows.filter(r => r.budget_pct >= 80).length, nb = rows.filter(r => r.budget == null).length;
  $('#deptBody').innerHTML = `<div class="kpis">${kpi(rows.length, 'Departments')}${kpi(money(rows.reduce((s, r) => s + r.mtd_cost, 0)), 'Spend this month')}${kpi(over, 'At 80%+ of budget')}${kpi(nb, 'Without a budget')}</div>
  <h2>Budgets and goals, this month</h2><div class="tw"><table><tr><th>Department</th><th class="n">Active / people</th><th class="n">Spend ${S.days}d</th><th class="n">Spend MTD</th><th>Budget</th><th>ROI goal</th><th class="n">Value MTD</th><th></th></tr>${body}</table></div>
  <p class="note">A hard cap makes the gateway refuse calls once the month's budget is used. A soft cap only alerts.</p>`;
});

R.roi = () => guard($('#roiBody'), async () => {
  const el = $('#roiBody');
  const opts = deptsOf(S.company || (S.me.role !== 'owner' ? S.me.company?.id : null));
  let did = S.dept || S.me.department?.id || (opts[0] && opts[0].id);
  if (!did) return el.innerHTML = empty('Pick a company to see its departments.');
  const [g, outs] = await Promise.all([api(`/api/departments/${did}/goals`), api(`/api/outcomes?dept_id=${did}`)]);
  const mg = MANAGER(S.me.role), canLog = S.me.role !== 'analyst';
  const goal = g.goals.find(x => x.current) || g.goals[0];
  const metricTxt = { value_per_dollar: 'dollars of value per $1 of AI spend', hours_saved: 'hours saved', value_per_mtok: 'dollars of value per million tokens' };
  el.innerHTML = `<div class="row"><label class="f" style="margin:0">Department<select id="roiDept">${opts.map(d => `<option value="${d.id}" ${d.id === did ? 'selected' : ''}>${E(d.name)}${d.company ? ' · ' + E(d.company) : ''}</option>`).join('')}</select></label>
   <span class="spacer"></span>${mg ? `<button class="btn" data-act="setGoal" data-id="${did}">Set goal</button>` : ''}${canLog ? ` <button class="btn primary" data-act="logOutcome" data-id="${did}">Log an outcome</button>` : ''}</div>
  <div class="kpis" style="margin-top:14px">${kpi(money(g.mtd_spend), 'AI spend this month', '', ['department', did])}${kpi(money(g.mtd_value), 'Value logged this month')}${kpi(g.mtd_spend ? (g.mtd_value / g.mtd_spend).toFixed(1) + '×' : '—', 'Value per $1')}${kpi(tok(g.mtd_tokens), 'Tokens this month', '', ['department', did])}</div>
  <h2>Goal</h2>${goal ? `<div class="card"><h4>${E(goal.name)}</h4><p class="muted small">Target: ${goal.target} ${metricTxt[goal.metric] || ''} · set for ${E(goal.month)}${goal.metric === 'hours_saved' ? ` · hours valued at ${money(goal.hourly_rate_usd)}/h` : ''}</p>
     <div class="row">${meter(goal.pct, goal.pct >= 100 ? 'ok' : goal.pct >= 60 ? '' : 'warn')}<b>${goal.actual}</b><span class="muted">of ${goal.target} (${goal.pct ?? 0}%)</span></div></div>`
    : `<div class="card"><p>No ROI goal yet. ${mg ? 'Set one metric with a target so this department can tell whether its AI spend pays off.' : 'Ask your department head to set one.'}</p></div>`}
  <h2>Outcomes</h2><p class="note">Each outcome is tagged with where it came from: self-reported, from a KPI system, or an estimate.</p>
  ${outs.length ? `<div class="tw"><table><tr><th>When</th><th>Kind</th><th class="n">Quantity</th><th class="n">Value</th><th>Source</th><th>Note</th></tr>${outs.map(o => `<tr data-drill="day" data-key="${E(o.ts.slice(0, 10))}" tabindex="0" title="Open that day's AI use"><td>${when(o.ts)}</td><td>${E(o.kind.replace(/_/g, ' '))}</td><td class="n">${num(o.quantity)}</td><td class="n">${money(o.value_usd)}</td><td><span class="chip">${E(o.source)}</span></td><td class="small">${E(o.note)}</td></tr>`).join('')}</table></div>` : empty('No outcomes logged yet.')}`;
  $('#roiDept').onchange = e => { S.dept = +e.target.value; if (!['dept_head', 'member'].includes(S.me.role)) drawScope(); R.roi(); };
});

R.people = () => guard($('#peopleBody'), async () => {
  const el = $('#peopleBody');
  const named = S.named && S.named.key === JSON.stringify([S.company, S.dept, S.days]) ? S.named.rows : null;
  const rows = named || await api('/api/people' + q());
  const can = S.me.can.name_individuals;
  el.innerHTML = `<div class="row"><p class="note" style="margin:0">${named ? 'Names shown. This reveal was written to the audit log.' : 'Rows are anonymous by default. Revealing names needs a reason, and every reveal is logged.'}</p><span class="spacer"></span>
   ${named ? '<button class="btn" data-act="hideNames">Hide names</button>' : can ? '<button class="btn primary" data-act="reveal">Reveal names</button>' : ''}</div>
  ${rows.length ? `<h2>Spend per person</h2><div class="card"><div id="pplBar"></div></div>
  <h2>Usage and value</h2><div class="tw"><table><tr><th>Person</th><th class="n">Calls</th><th class="n">Tokens</th><th class="n">Spend</th><th class="n">Models</th><th class="n">Kinds of work</th><th class="n">Value logged</th><th class="n">Value per $1</th><th>Last seen</th></tr>
  ${rows.map(r => `<tr${r.id ? dr('person', r.id) : ' title="Reveal names to open one person"'}><td>${r.name ? `<b>${E(r.name)}</b><span class="sub">${E(r.title || r.email)}</span>` : E(r.label)}</td><td class="n">${num(r.calls)}</td><td class="n">${tok(r.tokens)}</td><td class="n">${money(r.cost)}</td><td class="n">${r.models}</td><td class="n">${r.task_types}</td><td class="n">${money(r.value)}</td><td class="n">${r.value_per_dollar == null ? '—' : r.value_per_dollar + '×'}</td><td>${when(r.last_seen)}</td></tr>`).join('')}</table></div>` : empty('No individual usage in this view.')}`;
  if (rows.length) { const top = rows.slice(0, 25); Ink.bar($('#pplBar'), { x: top.map(r => r.name ? r.name.split(' ')[0] : '#' + r.rank), series: [{ name: 'Spend', values: top.map(r => r.cost) }] }, { format: v => '$' + v.toFixed(0), height: 220, onPick: i => top[i].id ? K.drill('person', top[i].id, top[i].name) : toast('Reveal names to open one person') }); }
});

R.scout = () => guard($('#scoutBody'), async () => {
  const el = $('#scoutBody'), admin = ADMIN(S.me.role);
  const cid = S.company || (S.me.role !== 'owner' ? S.me.company?.id : null);
  const [runs, ks] = await Promise.all([admin || S.me.role === 'analyst' ? api('/api/agents/runs') : Promise.resolve([]),
    api('/api/findings' + q({ kind: 'kickstart,new_company,low_adoption', days: null, dept_id: null }))]);
  let mat = '';
  if (cid) {
    const m = await api('/api/maturity?company_id=' + cid);
    const spokes = Object.keys(m.weights).map(k => ({ key: k, label: k[0].toUpperCase() + k.slice(1), short: k.slice(0, 5), how: m.help[k] }));
    mat = `<h2${dr('company', cid)}>${E(m.company)}: ${m.score}/100 ${stage(m.stage)}</h2>
    <div class="grid"><div class="card">${Object.entries(m.signals).map(([k, v]) => `<div class="sig" title="${E(m.help[k])}"><span>${k[0].toUpperCase() + k.slice(1)} <span class="muted small">×${m.weights[k]}</span></span>${meter(v)}<span class="small">${v}</span></div>`).join('')}
      <p class="note">${m.days_on_ai} days on AI. Hover a signal to see how it is measured.</p></div>
      <figure class="ink-figure" style="margin:0"><div id="scRadar"></div><figcaption><b>Figure 1:</b> department signals, 0–100, further out is better.</figcaption></figure></div>
    <h3>Departments</h3><div class="tw"><table><tr><th>Department</th><th>Stage</th><th class="n">Score</th>${spokes.map(s => `<th class="n">${s.label}</th>`).join('')}<th class="n">Days on AI</th></tr>
    ${m.departments.sort((a, b) => a.score - b.score).map(d => `<tr${dr('department', d.department_id)}><td><b>${E(d.department)}</b><span class="sub">${d.active_people}/${d.headcount} active · ${E(d.kind)}</span></td><td>${stage(d.stage)}</td><td class="n">${d.score}</td>${spokes.map(s => `<td class="n">${d.signals[s.key]}</td>`).join('')}<td class="n">${d.days_on_ai}</td></tr>`).join('')}</table></div>`;
    setTimeout(() => { const r = $('#scRadar'); if (r) Ink.radar(r, { spokes, series: m.departments.slice(0, 6).map(d => ({ name: d.department, values: d.signals })) }); });
  } else mat = `<div class="card"><p>Pick a company in the header to see its maturity breakdown, or open <a href="#fleet" data-go="fleet">Fleet</a> for the hawk-eye view.</p></div>`;
  el.innerHTML = `${admin ? `<div class="row"><button class="btn primary run" data-act="runScout">Run the governance swarm</button><span class="note">${runs[0] ? `Last run ${when(runs[0].finished_at || runs[0].started_at)}: ${E(runs[0].summary)}` : 'Scout also runs on a schedule.'}</span></div>` : ''}
  ${mat}<h2>Kick-start plans</h2>${ks.length ? ks.map(findingCard).join('') : empty('No open kick-start findings. Run Scout to refresh.')}`;
});

function findingCard(f) {
  const mg = MANAGER(S.me.role) && f.status === 'open';
  return `<div class="finding" data-fid="${f.id}"><div class="row">${sev(f.severity)}<span class="chip">${E(f.kind.replace(/_/g, ' '))}</span><span class="meta"><span${dr('company', f.company_id)}>${E(f.company)}</span>${f.department ? ` · <span${dr('department', f.department_id)}>${E(f.department)}</span>` : ''} · <span${dr('day', f.ts.slice(0, 10))}>${when(f.ts)}</span> · ${E(f.agent)}</span><span class="spacer"></span>${f.status !== 'open' ? `<span class="chip ${f.status === 'dismissed' ? '' : 'ok'}">${E(f.status)}</span>` : ''}</div>
  <h4>${E(f.title)}</h4><pre>${E(f.body)}</pre>
  ${mg ? `<div class="row"><button class="btn primary" data-act="decide" data-d="approve" data-id="${f.id}">${f.action ? 'Approve and apply' : 'Acknowledge'}</button><button class="btn" data-act="decide" data-d="dismiss" data-id="${f.id}">Dismiss</button></div>` : ''}</div>`;
}

R.findings = () => guard($('#findingsBody'), async () => {
  const st = R.findings.status || 'open';
  const rows = await api('/api/findings' + q({ status: st, days: null, dept_id: null }));
  $('#findingsBody').innerHTML = `<div class="row"><div class="seg">${['open', 'applied', 'approved', 'dismissed', 'all'].map(s => `<button class="${s === st ? 'on' : ''}" data-act="fStatus" data-s="${s}">${s}</button>`).join('')}</div><span class="note">${rows.length} finding(s)</span></div>
  ${rows.length ? rows.map(findingCard).join('') : empty('Nothing here.')}`;
});

R.audit = () => guard($('#auditBody'), async () => {
  const rows = await api('/api/audit' + q({ days: null, dept_id: null }));
  R.audit.rows = rows;
  $('#auditBody').innerHTML = `<p class="note">Click an entry for every detail. Every sign-in, reveal of names, budget, goal, policy, key and approval is recorded here.</p>
  ${rows.length ? `<div class="tw"><table><tr><th>When</th><th>Who</th><th>Action</th><th>Target</th><th>Detail</th><th>IP</th></tr>${rows.map((a, i) => `<tr data-act="auditRow" data-i="${i}" tabindex="0" class="clickrow"><td>${when(a.ts)}</td><td>${E(a.actor)}</td><td><span class="chip ${a.action.includes('failed') ? 'bad' : a.action === 'people.reveal' ? 'warn' : ''}">${E(a.action)}</span></td><td class="small">${E(a.target_type)} ${E(a.target_id)}</td><td class="small mono">${E(JSON.stringify(a.detail || {})).slice(0, 160)}</td><td class="small">${E(a.ip)}</td></tr>`).join('')}</table></div>` : empty('No audit entries yet.')}`;
});

R.keys = () => guard($('#keysBody'), async () => {
  const [keys, ppl] = await Promise.all([api('/api/keys'), MANAGER(S.me.role) ? api('/api/directory/people' + (S.company ? '?company_id=' + S.company : '')) : Promise.resolve([])]);
  const owners = ppl.filter(p => p.company_id && p.active);
  $('#keysBody').innerHTML = `<p class="lede">A key belongs to one person, so every call through the gateway rolls up to their department and company.</p>
  <div class="card"><h4>New key</h4><form id="keyForm" class="fgrid"><label class="f">Name<input name="name" value="laptop" required maxlength="120"></label>
   ${owners.length ? `<label class="f">For<select name="person_id"><option value="">Me (${E(S.me.name)})</option>${owners.map(p => `<option value="${p.id}">${E(p.name)} · ${E(p.department || '')}</option>`).join('')}</select></label>` : ''}
   <label class="f">Requests per minute<input name="rpm_limit" type="number" min="1" max="100000" placeholder="default"></label>
   <label class="f">&nbsp;<button class="btn primary" type="submit">Create key</button></label></form><div id="newKey"></div></div>
  <h2>Keys</h2>${keys.length ? `<div class="tw"><table><tr><th>Name</th><th>Key</th><th>Owner</th><th class="n">RPM</th><th>Created</th><th>Last used</th><th>Status</th><th></th></tr>${keys.map(k => `<tr${dr('key', k.id)}><td>${E(k.name)}</td><td class="mono">${E(k.prefix)}…</td><td>${E(k.owner)}</td><td class="n">${k.rpm_limit || 'default'}</td><td>${when(k.created_at)}</td><td>${when(k.last_used_at)}</td><td>${k.revoked ? '<span class="chip">revoked</span>' : '<span class="chip ok">active</span>'}</td><td class="c">${k.revoked ? '' : `<button class="btn" data-act="revoke" data-id="${k.id}">Revoke</button>`}</td></tr>`).join('')}</table></div>` : empty('No keys yet.')}`;
  $('#keyForm').onsubmit = async e => { e.preventDefault(); const f = Object.fromEntries(new FormData(e.target));
    const body = { name: f.name }; if (f.person_id) body.person_id = +f.person_id; if (f.rpm_limit) body.rpm_limit = +f.rpm_limit;
    try { const r = await api('/api/keys', { method: 'POST', body }); await R.keys();
      $('#newKey').innerHTML = `<p class="small"><b>Copy this key now.</b> Kestrel keeps only a hash, so it cannot be shown again.</p><div class="keybox">${E(r.key)}</div>`; } catch (er) { toast(er.message, true); } };
});

R.quickstart = () => guard($('#qsBody'), async () => {
  const cat = (await api('/api/models')).filter(m => m.enabled && m.configured);
  const base = location.origin + '/v1', ex = (cat.find(m => m.provider !== 'simulated') || cat[0] || { model: 'kestrel-sim-small' }).model;
  $('#qsBody').innerHTML = `<p class="lede">Kestrel speaks the OpenAI chat-completions API, so most tools and SDKs work by changing the base URL and key.</p>
  <h2>1. Get a key</h2><p>Create one on <a href="#keys" data-go="keys">Keys</a>. It starts with <span class="mono">kst_</span>.</p>
  <h2>2. Point your client here</h2><pre class="code">export OPENAI_BASE_URL=${E(base)}
export OPENAI_API_KEY=kst_your_key</pre>
  <h3>curl</h3><pre class="code">curl ${E(base)}/chat/completions \\
  -H "Authorization: Bearer $OPENAI_API_KEY" \\
  -H "Content-Type: application/json" \\
  -H "X-Kestrel-Task: summarize" \\
  -d '{"model":"${E(ex)}","messages":[{"role":"user","content":"Summarize our Q3 notes"}]}'</pre>
  <h3>Python</h3><pre class="code">from openai import OpenAI
client = OpenAI(base_url="${E(base)}", api_key="kst_your_key")
r = client.chat.completions.create(
    model="${E(ex)}",
    messages=[{"role": "user", "content": "Draft a follow-up email"}],
    extra_headers={"X-Kestrel-Task": "drafting"},
)
print(r.choices[0].message.content)</pre>
  <h2>3. Tag the kind of work</h2><p>Send <span class="mono">X-Kestrel-Task</span> with one of: ${S.scope.task_types.map(t => `<span class="chip">${E(t)}</span>`).join(' ')}. Tags power the "kind of work" charts, ROI per task and Scout's checks for simple work sent to frontier models.</p>
  <h2>Models you can call now</h2>${cat.length ? `<div class="tw"><table><tr><th>Model</th><th>Provider</th><th>Tier</th><th class="n">Input $/M</th><th class="n">Output $/M</th></tr>${cat.map(m => `<tr${dr('model', m.model)}><td class="mono">${E(m.model)}</td><td>${E(m.provider)}</td><td><span class="chip">${E(m.tier)}</span></td><td class="n">${m.input_per_m.toFixed(2)}</td><td class="n">${m.output_per_m.toFixed(2)}</td></tr>`).join('')}</table></div>` : empty('No provider keys configured on the server yet.')}
  <p class="note">Streaming (<span class="mono">"stream": true</span>) works for every provider. Errors use OpenAI's error format: 402 means the department's hard budget cap is used, 403 a policy block, 429 the key's rate limit.</p>`;
});

R.policies = () => guard($('#polBody'), async () => {
  const cid = S.company || (S.me.role !== 'owner' ? S.me.company?.id : null);
  if (!cid) return needCompany($('#polBody'), 'Policy');
  const [p, cat] = await Promise.all([api('/api/policies/' + cid), api('/api/models')]);
  const ck = (name, list) => `<div class="checks">${cat.map(m => `<label><input type="checkbox" name="${name}" value="${E(m.model)}" ${list.includes(m.model) ? 'checked' : ''}> ${E(m.model)} <span class="muted small">${E(m.tier)}</span></label>`).join('')}</div>`;
  $('#polBody').innerHTML = `<p class="lede">${E(companyName(cid))}. The gateway enforces this on every call.</p>
  <form id="polForm"><div class="fgrid"><label class="f">Highest model tier allowed<select name="max_tier">${['local', 'economy', 'standard', 'frontier'].map(t => `<option ${p.max_tier === t ? 'selected' : ''}>${t}</option>`).join('')}</select></label></div>
  <label class="cb"><input type="checkbox" name="require_task_tag" ${p.require_task_tag ? 'checked' : ''}> Require an X-Kestrel-Task tag on every call</label>
  <h2>Allowed models</h2><p class="note">Leave all unticked to allow every enabled model.</p>${ck('allowed_models', p.allowed_models)}
  <h2>Blocked models</h2><p class="note">Blocked always wins over allowed.</p>${ck('blocked_models', p.blocked_models)}
  <div class="row end" style="margin-top:16px"><button class="btn primary" type="submit">Save policy</button></div></form>`;
  $('#polForm').onsubmit = async e => { e.preventDefault(); const f = e.target;
    const body = { max_tier: f.max_tier.value, require_task_tag: f.require_task_tag.checked,
      allowed_models: [...f.querySelectorAll('[name=allowed_models]:checked')].map(c => c.value), blocked_models: [...f.querySelectorAll('[name=blocked_models]:checked')].map(c => c.value) };
    try { await api('/api/policies/' + cid, { method: 'PUT', body }); toast('Policy saved'); } catch (er) { toast(er.message, true); } };
});

R.import = () => guard($('#importBody'), async () => {
  const cid = S.company || (S.me.role !== 'owner' ? S.me.company?.id : null);
  if (!cid) return needCompany($('#importBody'), 'Import');
  $('#importBody').innerHTML = `<p class="lede">Count usage that never went through the gateway: vendor console exports from ChatGPT Enterprise, Copilot, Claude, Gemini and others.</p>
  <h2>CSV format</h2><pre class="code">date,email,model,input_tokens,output_tokens,cost_usd,task_type
2026-11-20,ava.shah@company.com,gpt-5,120000,30000,,drafting</pre>
  <p class="note">Required: date, email, model, input_tokens, output_tokens. If cost_usd is blank, Kestrel prices it from the catalog. Emails must match people in the Directory; other rows are skipped and reported.</p>
  <div class="card"><form id="impForm" class="fgrid"><label class="f">Company<input value="${E(companyName(cid))}" disabled></label>
  <label class="f">Platform<select name="platform">${S.scope.platforms.filter(p => p !== 'gateway').map(p => `<option>${p}</option>`).join('')}</select></label>
  <label class="f">CSV file<input type="file" name="file" accept=".csv,text/csv" required></label><label class="f">&nbsp;<button class="btn primary">Import</button></label></form><div id="impRes"></div></div>`;
  $('#impForm').onsubmit = async e => { e.preventDefault(); const fd = new FormData(); const f = e.target; fd.append('file', f.file.files[0]);
    try { const r = await api(`/api/import/usage?company_id=${cid}&platform=${encodeURIComponent(f.platform.value)}`, { method: 'POST', form: fd });
      $('#impRes').innerHTML = `<p><b>${r.imported}</b> rows imported, <b>${r.skipped}</b> skipped.</p>${r.errors.length ? `<pre class="code">${E(r.errors.join('\n'))}</pre>` : ''}`; } catch (er) { toast(er.message, true); } };
});

R.directory = () => guard($('#dirBody'), async () => {
  const ppl = await api('/api/directory/people' + (S.company ? '?company_id=' + S.company : ''));
  const admin = ADMIN(S.me.role);
  $('#dirBody').innerHTML = `${admin ? `<div class="row end">${S.me.role === 'owner' ? '<button class="btn" data-act="addCompany">Add company</button>' : ''}<button class="btn" data-act="addDept">Add department</button><button class="btn primary" data-act="addPerson">Add person</button></div>` : ''}
  <div class="tw"><table><tr><th>Name</th><th>Department</th><th>Role</th><th>Sign-in</th><th>Last sign-in</th><th>Status</th>${admin ? '<th></th>' : ''}</tr>
  ${ppl.map(p => `<tr${dr('person', p.id)}><td><b>${E(p.name)}</b><span class="sub">${E(p.email)}${p.title ? ' · ' + E(p.title) : ''}</span></td><td>${E(p.department || '—')}</td><td><span class="chip">${E(p.role.replace('_', ' '))}</span></td><td>${p.can_sign_in ? 'yes' : '<span class="muted">key only</span>'}</td><td>${when(p.last_login_at)}</td><td>${p.active ? '<span class="chip ok">active</span>' : '<span class="chip">inactive</span>'}</td>
  ${admin ? `<td class="c">${p.role === 'owner' ? '' : `<button class="btn" data-act="editPerson" data-p='${E(JSON.stringify(p))}'>Edit</button>`}</td>` : ''}</tr>`).join('')}</table></div>`;
});

R.account = () => guard($('#acctBody'), async () => {
  const m = S.me;
  $('#acctBody').innerHTML = `<div class="card"><h4>${E(m.name)}</h4><p class="muted">${E(m.email)} · ${E(m.role.replace('_', ' '))}${m.company ? ' · ' + E(m.company.name) : ''}${m.department ? ' · ' + E(m.department.name) : ''}</p></div>
  <h2>Change email</h2><form id="emForm" class="fgrid"><label class="f">New email<input type="email" name="email" required autocomplete="email"></label>
  <label class="f">Current password<input type="password" name="password" required autocomplete="current-password"></label><label class="f">&nbsp;<button class="btn primary">Change email</button></label></form>
  <h2>Change password</h2><form id="pwForm" class="fgrid"><label class="f">Current password<input type="password" name="current" required autocomplete="current-password"></label>
  <label class="f">New password (10+ characters)<input type="password" name="new" minlength="10" required autocomplete="new-password"></label><label class="f">&nbsp;<button class="btn primary">Change password</button></label></form>
  ${m.role === 'owner' ? `<p class="note">Provider keys, email, sign-up and gateway limits are on <a href="#settings" data-go="settings">Settings</a>.</p>` : ''}
  <h2>Session</h2><button class="btn" data-act="logout">Sign out</button>`;
  $('#emForm').onsubmit = async e => { e.preventDefault(); try { await api('/api/me/email', { method: 'POST', body: Object.fromEntries(new FormData(e.target)) }); S.me = await api('/api/me'); toast('Email changed. Use it to sign in from now on.'); R.account(); } catch (er) { toast(er.message, true); } };
  $('#pwForm').onsubmit = async e => { e.preventDefault(); try { await api('/api/me/password', { method: 'POST', body: Object.fromEntries(new FormData(e.target)) }); e.target.reset(); toast('Password changed. Other sessions were signed out.'); } catch (er) { toast(er.message, true); } };
});

const TESTS = { anthropic_api_key: 'anthropic', openai_api_key: 'openai', google_api_key: 'google', openrouter_api_key: 'openrouter', ollama_url: 'ollama', allow_simulated: 'simulated', smtp_from: 'email' };
const SRC = { app: 'saved here', env: 'from server .env', default: 'default' };
function settingInput(x) {
  const id = 'set-' + x.key;
  if (x.kind === 'secret') return `<div class="sec"><input id="${id}" name="${x.key}" type="password" autocomplete="new-password" placeholder="${x.is_set ? 'Saved (' + E(x.hint) + '). Type to replace' : 'Not set'}">${x.is_set && x.source === 'app' ? `<button class="btn" type="button" data-act="clearSetting" data-k="${x.key}">Remove</button>` : ''}</div>`;
  if (x.kind === 'bool') return `<label class="cb" style="margin:4px 0"><input id="${id}" name="${x.key}" type="checkbox" ${x.value ? 'checked' : ''} data-orig="${x.value ? 1 : 0}"> On</label>`;
  if (x.kind === 'select') return `<select id="${id}" name="${x.key}" data-orig="${E(x.value)}">${x.options.map(([v, l]) => `<option value="${E(v)}" ${v === x.value ? 'selected' : ''}>${E(l)}</option>`).join('')}</select>`;
  const t = x.kind === 'int' || x.kind === 'float' ? 'number' : x.kind === 'url' ? 'url' : 'text';
  return `<input id="${id}" name="${x.key}" type="${t}" ${x.min != null ? `min="${x.min}"` : ''} ${x.max != null ? `max="${x.max}"` : ''} ${x.kind === 'float' ? 'step="any"' : ''} value="${E(x.value)}" data-orig="${E(x.value)}" autocomplete="off">`;
}
R.settings = () => guard($('#setBody'), async () => {
  const d = await api('/api/settings');
  const groups = [...new Set(d.settings.map(x => x.group))];
  const intro = { Providers: 'Keys for the model providers the gateway routes to. A model only works once its provider is set up.',
    Gateway: 'Limits and behaviour of the OpenAI-compatible endpoint at /v1.', Agents: 'How Scout and Bystander run.',
    Accounts: 'Who can create an account and how sessions behave.', Email: 'Used for sign-up confirmation, password resets and invitations.' };
  const pv = Object.entries(d.providers).map(([k, v]) => `<span class="chip ${v ? 'ok' : ''}">${E(k)}${v ? '' : ' · off'}</span>`).join(' ');
  $('#setBody').innerHTML = `<form id="setForm">${groups.map(g => `<h2>${E(g)}</h2><p class="note">${E(intro[g] || '')}</p>${g === 'Providers' ? `<p>${pv}</p>` : ''}${g === 'Email' ? `<p><span class="chip ${d.email ? 'ok' : 'warn'}">${d.email ? 'email ready' : 'email not set up'}</span></p>` : ''}
    ${d.settings.filter(x => x.group === g).map(x => `<div class="set-row"><div class="lbl"><b>${E(x.label)}</b>${x.help ? `<small>${E(x.help)}</small>` : ''}</div>
      <div>${settingInput(x)}${TESTS[x.key] ? ` <button class="btn" type="button" data-act="testSetting" data-t="${TESTS[x.key]}">${TESTS[x.key] === 'email' ? 'Send test email' : 'Test'}</button><span class="test-res" id="tr-${TESTS[x.key]}"></span>` : ''}</div>
      <div class="src" title="${x.env ? 'Environment variable: ' + E(x.env) : ''}">${SRC[x.source]}</div></div>`).join('')}`).join('')}
    <div class="save-bar"><span class="note">Tests use the saved values: save first.</span><button class="btn primary" type="submit">Save changes</button></div></form>
  <h2>Demo fleet</h2><div class="card"><p>Five sample companies with 60 days of simulated usage, so every screen has something to show. Real companies are never touched.</p>
    <div class="row"><button class="btn" data-act="demoLoad">Load demo fleet</button><button class="btn" data-act="demoWipe">Remove demo fleet</button></div></div>`;
  $('#setForm').onsubmit = async e => {
    e.preventDefault(); const values = {};
    e.target.querySelectorAll('[name]').forEach(el => {
      if (el.type === 'password') { if (el.value) values[el.name] = el.value; return; }
      if (el.type === 'checkbox') { if ((el.checked ? '1' : '0') !== el.dataset.orig) values[el.name] = el.checked; return; }
      if (el.value !== el.dataset.orig) values[el.name] = el.type === 'number' ? (el.value === '' ? null : +el.value) : el.value;
    });
    if (!Object.keys(values).length) return toast('Nothing changed');
    try { const r = await api('/api/settings', { method: 'PUT', body: { values } }); toast('Saved: ' + r.changed.join(', ')); S.me = await api('/api/me'); R.settings(); }
    catch (er) { toast(er.message, true); }
  };
});

// ------------------------------------------------------------------ actions (delegated)
const A = {
  pickCompany: el => { S.company = +el.dataset.id; S.dept = null; drawScope(); refresh(); },
  auditRow: async el => {
    const a = (R.audit.rows || [])[+el.dataset.i]; if (!a) return;
    const tgt = { person: 'person', key: 'key', build: 'build', department: 'department', company: 'company' }[a.target_type];
    const v = await dialog(a.action, `<dl class="drill-dl"><dt>When</dt><dd>${E(new Date(a.ts).toLocaleString())}</dd><dt>Who</dt><dd>${E(a.actor)}</dd><dt>Action</dt><dd>${E(a.action)}</dd>
      <dt>Target</dt><dd>${E(a.target_type)} ${E(a.target_id)}</dd><dt>From</dt><dd>${E(a.ip || '—')}</dd></dl><pre class="code">${E(JSON.stringify(a.detail || {}, null, 2))}</pre>`, tgt && a.target_id ? `Open the ${a.target_type}` : 'Close');
    if (v && tgt && a.target_id) { if (tgt === 'build') { S.build = +a.target_id; S.shell.show('studio'); } else K.drill(tgt, a.target_id); }
  },
  openCompany: el => { if (S.me.role === 'owner') { S.company = +el.dataset.id; S.dept = null; drawScope(); } S.shell.show('scout'); },
  openRoi: el => { if (S.me.role === 'owner') S.company = +el.dataset.c; S.dept = +el.dataset.id; drawScope(); S.shell.show('roi'); },
  async budget(el) {
    const v = await dialog('Monthly budget', `<label class="f">Limit in USD for this month<input name="limit_usd" type="number" min="0" step="1" required value="${E(el.dataset.b)}"></label>
      <label class="cb"><input type="checkbox" name="hard_cap" ${el.dataset.h === 'true' ? 'checked' : ''}> Hard cap: refuse gateway calls once the budget is used</label>
      <label class="f">Alert at % of budget<input name="alert_pct" type="number" min="1" max="100" value="80"></label>`);
    if (!v) return; try { await api(`/api/departments/${el.dataset.id}/budget`, { method: 'PUT', body: { limit_usd: +v.limit_usd, hard_cap: v.hard_cap, alert_pct: +v.alert_pct } }); toast('Budget saved'); refresh(); } catch (e) { toast(e.message, true); }
  },
  async setGoal(el) {
    const v = await dialog('ROI goal for this month', `<label class="f">Name<input name="name" required minlength="3" value="Value per $1 of AI spend"></label>
      <label class="f">Metric<select name="metric"><option value="value_per_dollar">Dollars of value per $1 of AI spend</option><option value="hours_saved">Hours saved</option><option value="value_per_mtok">Dollars of value per million tokens</option></select></label>
      <label class="f">Target<input name="target" type="number" min="0.01" step="any" required value="5"></label>
      <label class="f">Value of one hour saved, USD<input name="hourly_rate_usd" type="number" min="0" step="any" value="60"></label>
      <p class="note">Setting a goal replaces the department's current one.</p>`);
    if (!v) return; try { await api(`/api/departments/${el.dataset.id}/goals`, { method: 'POST', body: { name: v.name, metric: v.metric, target: +v.target, hourly_rate_usd: +v.hourly_rate_usd } }); toast('Goal set'); R.roi(); } catch (e) { toast(e.message, true); }
  },
  async logOutcome(el) {
    const v = await dialog('Log an outcome', `<label class="f">Kind<select name="kind">${S.scope.outcome_kinds.map(k => `<option value="${k}">${k.replace(/_/g, ' ')}</option>`).join('')}</select></label>
      <label class="f">Quantity (hours, tickets, deals…)<input name="quantity" type="number" min="0" step="any" required></label>
      <label class="f">Value in USD (blank for hours: uses the goal's hourly rate)<input name="value_usd" type="number" min="0" step="any"></label>
      <label class="f">Source<select name="source"><option value="self">Self-reported</option><option value="kpi">From a KPI system</option><option value="estimate">Estimate</option></select></label>
      <label class="f">Note<input name="note" maxlength="400"></label>`, 'Log');
    if (!v) return; const body = { department_id: +el.dataset.id, kind: v.kind, quantity: +v.quantity, source: v.source, note: v.note };
    if (v.value_usd !== '') body.value_usd = +v.value_usd;
    try { await api('/api/outcomes', { method: 'POST', body }); toast('Outcome logged'); R.roi(); } catch (e) { toast(e.message, true); }
  },
  async reveal() {
    const v = await dialog('Reveal names', `<p>Names of individuals will be shown and this reveal will be written to the audit log with your reason.</p><label class="f">Reason<input name="reason" required minlength="8" maxlength="300" placeholder="e.g. monthly enablement review with the team"></label>`, 'Reveal');
    if (!v) return; try { const rows = await api('/api/people/reveal', { method: 'POST', body: { company_id: S.company, dept_id: S.dept, days: S.days, reason: v.reason } });
      S.named = { key: JSON.stringify([S.company, S.dept, S.days]), rows }; R.people(); } catch (e) { toast(e.message, true); }
  },
  hideNames: () => { S.named = null; R.people(); },
  async runScout(el) { el.disabled = true; try { const r = await api('/api/agents/sweep', { method: 'POST' }); toast(Object.entries(r).map(([k, v]) => k + ': ' + v).join(' · ')); R.scout(); Bystander.nudges(); } catch (e) { toast(e.message, true); } finally { el.disabled = false; } },
  async decide(el) { el.disabled = true; try { const r = await api(`/api/findings/${el.dataset.id}/decide`, { method: 'POST', body: { decision: el.dataset.d } }); toast(r.result[0].toUpperCase() + r.result.slice(1)); refresh(); } catch (e) { toast(e.message, true); el.disabled = false; } },
  fStatus: el => { R.findings.status = el.dataset.s; R.findings(); },
  async revoke(el) { const v = await dialog('Revoke key', '<p>Apps using this key will stop working immediately. This cannot be undone.</p>', 'Revoke'); if (!v) return;
    try { await api('/api/keys/' + el.dataset.id, { method: 'DELETE' }); toast('Key revoked'); R.keys(); } catch (e) { toast(e.message, true); } },
  async editModel(el) {
    const m = el.dataset.m ? JSON.parse(el.dataset.m) : { model: '', provider: 'openrouter', family: '', tier: 'standard', input_per_m: 0, output_per_m: 0, upstream_model: '', enabled: true };
    const v = await dialog(m.model ? 'Edit ' + m.model : 'Add model', `<div class="fgrid"><label class="f">Model id<input name="model" required value="${E(m.model)}" ${m.model ? 'readonly' : ''}></label>
      <label class="f">Provider<select name="provider">${['anthropic', 'openai', 'google', 'openrouter', 'ollama', 'simulated'].map(p => `<option ${p === m.provider ? 'selected' : ''}>${p}</option>`).join('')}</select></label>
      <label class="f">Tier<select name="tier">${['frontier', 'standard', 'economy', 'local'].map(p => `<option ${p === m.tier ? 'selected' : ''}>${p}</option>`).join('')}</select></label>
      <label class="f">Family<input name="family" value="${E(m.family)}"></label>
      <label class="f">Input $/M tokens<input name="input_per_m" type="number" step="any" min="0" value="${m.input_per_m}"></label>
      <label class="f">Output $/M tokens<input name="output_per_m" type="number" step="any" min="0" value="${m.output_per_m}"></label></div>
      <label class="f">Upstream model id (what the provider calls it)<input name="upstream_model" value="${E(m.upstream_model)}"></label>
      <label class="cb"><input type="checkbox" name="enabled" ${m.enabled ? 'checked' : ''}> Enabled on the gateway</label>`);
    if (!v) return; try { await api('/api/models', { method: 'POST', body: { ...v, input_per_m: +v.input_per_m, output_per_m: +v.output_per_m } }); toast('Model saved'); R.models(); } catch (e) { toast(e.message, true); }
  },
  async addCompany() {
    const v = await dialog('Add company', `<label class="f">Name<input name="name" required minlength="2"></label><label class="f">Industry<input name="industry"></label><label class="f">Size<input name="size_band" placeholder="e.g. 50-200"></label>`, 'Add');
    if (!v) return; try { await api('/api/companies', { method: 'POST', body: v }); await loadScope(); toast('Company added'); R.directory(); } catch (e) { toast(e.message, true); }
  },
  async addDept() {
    const cid = S.company || S.me.company?.id; if (!cid) return toast('Pick a company in the header first', true);
    const v = await dialog('Add department to ' + companyName(cid), `<label class="f">Name<input name="name" required minlength="2"></label><label class="f">Kind<select name="kind">${['sales', 'support', 'engineering', 'marketing', 'finance', 'hr', 'operations', 'legal', 'other'].map(k => `<option>${k}</option>`).join('')}</select></label>
      <p class="note">The kind picks Scout's kick-start playbook.</p>`, 'Add');
    if (!v) return; try { await api(`/api/companies/${cid}/departments`, { method: 'POST', body: v }); await loadScope(); toast('Department added'); } catch (e) { toast(e.message, true); }
  },
  async addPerson() {
    const cid = S.company || S.me.company?.id; if (!cid) return toast('Pick a company in the header first', true);
    const v = await dialog('Add person to ' + companyName(cid), `<div class="fgrid"><label class="f">Name<input name="name" required minlength="2"></label><label class="f">Email<input name="email" type="email" required></label>
      <label class="f">Title<input name="title"></label><label class="f">Department<select name="department_id"><option value="">—</option>${deptsOf(cid).map(d => `<option value="${d.id}">${E(d.name)}</option>`).join('')}</select></label>
      <label class="f">Role<select name="role">${['member', 'analyst', 'dept_head', 'company_admin'].map(r => `<option value="${r}">${r.replace('_', ' ')}</option>`).join('')}</select></label>
      <label class="f">Password (optional)<input name="password" type="password" minlength="10" autocomplete="new-password"></label></div>
      <p class="note">${S.me.email_enabled ? 'Leave the password blank and they get an email invitation to choose their own.' : 'Leave the password blank for a key-only person. Set up Email in Settings to send invitations.'}</p>`, 'Add');
    if (!v) return; const body = { ...v, company_id: cid, department_id: v.department_id ? +v.department_id : null }; if (!body.password) delete body.password;
    try { const r = await api('/api/directory/people', { method: 'POST', body }); toast(r.invited ? 'Person added and invitation emailed' : 'Person added'); R.directory(); } catch (e) { toast(e.message, true); }
  },
  async editPerson(el) {
    const p = JSON.parse(el.dataset.p);
    const v = await dialog('Edit ' + p.name, `<div class="fgrid"><label class="f">Role<select name="role">${['member', 'analyst', 'dept_head', 'company_admin'].map(r => `<option value="${r}" ${r === p.role ? 'selected' : ''}>${r.replace('_', ' ')}</option>`).join('')}</select></label>
      <label class="f">Department<select name="department_id">${deptsOf(p.company_id).map(d => `<option value="${d.id}" ${d.id === p.department_id ? 'selected' : ''}>${E(d.name)}</option>`).join('')}</select></label></div>
      <label class="cb"><input type="checkbox" name="active" ${p.active ? 'checked' : ''}> Active (unticking signs them out and stops their keys' owner checks)</label>
      <label class="f">Reset password (blank = unchanged)<input name="password" type="password" minlength="10" autocomplete="new-password"></label>`);
    if (!v) return; const body = { role: v.role, active: v.active }; if (v.department_id) body.department_id = +v.department_id; if (v.password) body.password = v.password;
    try { await api('/api/directory/people/' + p.id, { method: 'PATCH', body }); toast('Saved'); R.directory(); } catch (e) { toast(e.message, true); }
  },
  async testSetting(el) {
    const t = el.dataset.t, out = $('#tr-' + t); out.className = 'test-res'; out.textContent = 'testing…'; el.disabled = true;
    try { const r = await api('/api/settings/test', { method: 'POST', body: { target: t } }); out.className = 'test-res ' + (r.ok ? 'ok' : 'bad'); out.textContent = (r.ok ? '✓ ' : '✗ ') + r.detail; }
    catch (e) { out.className = 'test-res bad'; out.textContent = e.message; } finally { el.disabled = false; }
  },
  async clearSetting(el) {
    const v = await dialog('Remove saved value', '<p>The saved value is deleted. If the server\'s .env sets this, that value applies again.</p>', 'Remove'); if (!v) return;
    try { await api('/api/settings', { method: 'PUT', body: { clear: [el.dataset.k] } }); toast('Removed'); S.me = await api('/api/me'); R.settings(); } catch (e) { toast(e.message, true); }
  },
  async demoLoad(el) {
    el.disabled = true; try { const r = await api('/api/admin/demo', { method: 'POST' }); if (!r.loaded) toast(r.detail); else { await loadScope(); showDemoAccounts(r.accounts); } }
    catch (e) { toast(e.message, true); } finally { el.disabled = false; }
  },
  async demoWipe() {
    const v = await dialog('Remove demo fleet', '<p>Deletes the sample companies, their people, keys, usage and findings. Your own companies are not touched.</p>', 'Remove'); if (!v) return;
    try { await api('/api/admin/demo', { method: 'DELETE' }); S.company = null; S.dept = null; await loadScope(); toast('Demo fleet removed'); } catch (e) { toast(e.message, true); }
  },
  async logout() { try { await api('/api/auth/logout', { method: 'POST' }); } catch (_) { /* already out */ } location.hash = ''; location.reload(); },
};
document.addEventListener('click', e => {
  const av = e.target.closest('[data-view-go]'); if (av) { e.preventDefault(); AUTH.view = av.dataset.viewGo; authView(AUTH.view); return; }
  const g = e.target.closest('[data-go]'); if (g && S.shell) { e.preventDefault(); if (g.dataset.build) S.build = +g.dataset.build; S.shell.show(g.dataset.go); $('#byPanel').hidden = true; return; }
  const t = e.target.closest('[data-act]'); if (t && A[t.dataset.act]) { e.preventDefault(); A[t.dataset.act](t); }
});

// ------------------------------------------------------------------ Bystander
const Bystander = {
  init() {
    $('#byBtn').innerHTML = Ink.icon('idea') + 'Bystander <span class="n" hidden></span>';
    $('#byBtn').onclick = () => { const p = $('#byPanel'); p.hidden = !p.hidden; $('#byBtn').setAttribute('aria-expanded', !p.hidden); if (!p.hidden) $('#byQ').focus(); };
    $('#byClose').onclick = () => { $('#byPanel').hidden = true; };
    $('#bySrc').textContent = S.me.helper_llm ? 'answers with Claude' : 'rule-based answers';
    $('#byForm').onsubmit = async e => { e.preventDefault(); const qv = $('#byQ').value.trim(); if (!qv) return; $('#byQ').value = '';
      const log = $('#byLog'); log.insertAdjacentHTML('beforeend', `<div class="q">${E(qv)}</div>`); const a = document.createElement('div'); a.className = 'a'; a.textContent = '…'; log.appendChild(a); log.scrollTop = log.scrollHeight;
      try { const r = await api('/api/helper/ask', { method: 'POST', body: { question: qv, page: S.page || '', company_id: S.company, dept_id: S.dept } }); a.textContent = r.answer; }
      catch (er) { a.textContent = er.message; } log.scrollTop = log.scrollHeight; };
    if (!$('#byLog').children.length) $('#byLog').innerHTML = `<div class="a">I'm Bystander. I watch the page you are on and flag what needs attention. Ask me anything about spend, models, budgets or ROI.</div>`;
  },
  async nudges() {
    try { const ns = await api('/api/helper/nudges' + q({ page: S.page || '', days: null }));
      $('#byNudges').innerHTML = ns.map(n => `<div class="nudge ${E(n.severity)}">${E(n.text)}${n.go && PAGE_OK(n.go) ? ` <a href="#${E(n.go)}" data-go="${E(n.go)}">Open</a>` : ''}</div>`).join('');
      const c = $('#byBtn .n'); const hot = ns.filter(n => n.severity !== 'info' || n.go).length; c.hidden = !hot; c.textContent = hot;
    } catch (_) { /* helper is best-effort */ }
  },
};
const PAGE_OK = p => !PAGES[p] || PAGES[p].includes(S.me.role);

// ------------------------------------------------------------------ sign-in, sign-up, setup, reset
const AUTH = { state: null, view: null };
function authView(v, msg, cls) {
  document.querySelectorAll('.auth').forEach(f => f.hidden = f.dataset.view !== v);
  const m = $('#authMsg'); m.hidden = !msg; m.textContent = msg || ''; m.className = 'auth-msg ' + (cls || '');
  $('#loginErr').textContent = '';
  const f = document.querySelector(`.auth[data-view="${v}"] input`); if (f) setTimeout(() => f.focus());
}
async function showLogin() {
  $('#app').hidden = true; $('#login').hidden = false;
  if (!AUTH.state) AUTH.state = await api('/api/auth/state').catch(() => ({ needs_setup: false, signup_mode: 'open', email: false }));
  $('#toSignup').hidden = AUTH.state.signup_mode === 'closed';
  const h = location.hash;
  if (AUTH.state.needs_setup) return authView('setup');
  if (h.startsWith('#reset=')) return authView('reset');
  if (h === '#link-expired') return authView('signin', 'That link has expired or was already used. Sign in, or ask for a new one.', 'bad');
  if (h === '#welcome') return authView('signin', 'Email confirmed. Sign in to continue.', 'ok');
  if (h === '#sso-failed') return authView('signin', 'Single sign-on did not complete. Try again, or ask your administrator.', 'bad');
  if (h === '#sso-no-account') return authView('signin', 'Your company has not given you a Kestrel account yet. Ask your administrator.', 'bad');
  authView(AUTH.view || 'signin');
}
function authForm(id, fn) {
  $(id).onsubmit = async e => { e.preventDefault(); const btn = e.target.querySelector('button[type=submit]'); btn.disabled = true; $('#loginErr').textContent = '';
    const f = Object.fromEntries(new FormData(e.target)); e.target.querySelectorAll('input[type=checkbox]').forEach(c => f[c.name] = c.checked);
    try { await fn(f, e.target); } catch (er) { $('#loginErr').textContent = er.message; } finally { btn.disabled = false; } };
}
const enter = () => { history.replaceState(null, '', location.pathname); location.reload(); };
authForm('#fSignin', async f => {
  try { await api('/api/auth/login', { method: 'POST', body: f }); enter(); }
  catch (e) { if (e.data && e.data.needs_2fa) { $('#codeRow').hidden = false; $('#codeRow input').focus(); } if (e.data && e.data.sso) $('#ssoBtn').classList.add('primary'); throw e; } });
$('#ssoBtn').onclick = async () => {
  const email = ($('#fSignin [name=email]').value || '').trim();
  if (!email.includes('@')) { $('#loginErr').textContent = 'Enter your work email first, then choose Sign in with SSO.'; return; }
  try { const r = await api('/api/auth/sso/check?email=' + encodeURIComponent(email)); if (!r.sso) { $('#loginErr').textContent = 'Single sign-on is not set up for that email domain.'; return; }
    location.href = '/api/auth/sso/start?email=' + encodeURIComponent(email); } catch (e) { $('#loginErr').textContent = e.message; } };
authForm('#fSetup', async f => { const r = await api('/api/auth/setup', { method: 'POST', body: f });
  if (r.demo && r.demo.accounts) try { sessionStorage.setItem('kestrel.demo', JSON.stringify(r.demo.accounts)); } catch (_) { /* private mode */ }
  enter(); });
authForm('#fSignup', async (f, form) => { const r = await api('/api/auth/signup', { method: 'POST', body: f });
  if (r.status === 'signed_in') return enter();
  form.reset(); AUTH.view = 'signin'; authView('signin', `Check your inbox at ${f.email}. Click the link in the email to confirm your account.`, 'ok'); });
authForm('#fForgot', async f => { const r = await api('/api/auth/forgot', { method: 'POST', body: f });
  authView('signin', r.email ? 'If that email has an account, a reset link is on its way. It works for one hour.' : "Email isn't set up on this server yet. Ask your administrator to reset your password.", r.email ? 'ok' : 'bad'); });
authForm('#fReset', async f => { await api('/api/auth/reset', { method: 'POST', body: { token: location.hash.slice(7), password: f.password } }); enter(); });

async function loadScope() { S.scope = await api('/api/scope'); drawScope(); }

async function boot() {
  if (location.hash.startsWith('#reset=')) return showLogin();
  try { const ss = await api('/api/session'); if (!ss.signed_in) return showLogin(); S.me = await api('/api/me'); } catch (_) { return showLogin(); }
  const welcome = location.hash === '#welcome' || location.hash === '#link-expired';
  if (welcome) { if (location.hash === '#welcome') setTimeout(() => toast('Email confirmed. Welcome to Kestrel.')); history.replaceState(null, '', location.pathname); }
  $('#login').hidden = true; $('#app').hidden = false;
  if (S.me.role !== 'owner') S.company = S.me.company ? S.me.company.id : null;
  if (['dept_head', 'member'].includes(S.me.role)) S.dept = S.me.department ? S.me.department.id : null;
  $('#whoBtn').innerHTML = `<span class="av">${E(S.me.name.trim().charAt(0).toUpperCase())}</span><span class="nm">${E(S.me.name.split(' ')[0])}</span><span class="caret">▾</span>`;
  $('#whoBtn').title = `${S.me.name} · ${S.me.role.replace('_', ' ')}`;
  document.querySelectorAll('.ink-nav [data-page]').forEach(a => { if (!PAGE_OK(a.dataset.page)) a.remove(); });
  [...document.querySelectorAll('.ink-nav .grp')].forEach(g => { const n = g.nextElementSibling; if (!n || n.classList.contains('grp')) g.remove(); });
  document.querySelectorAll('.ink-main section[data-page]').forEach(s => { if (!PAGE_OK(s.dataset.page)) s.remove(); });
  await loadScope(); bindScope(); Bystander.init();
  if (!location.hash && S.me.role === 'owner' && !S.scope.companies.length) location.hash = 'settings';
  if (!location.hash) location.hash = 'engine';
  S.shell = Ink.shell({ storageKey: 'kestrel', searchPlaceholder: 'Search pages and departments',
    onShow: p => { S.page = p; if (R[p]) R[p](); Bystander.nudges(); if (Nav.ready) Nav.mark(p); },
    search: async qv => deptsOf(S.company).filter(d => d.name.toLowerCase().includes(qv)).slice(0, 5)
      .map(d => ({ title: d.name, sub: 'Department' + (d.company ? ' · ' + d.company : ''), go: () => { S.dept = d.id; drawScope(); S.shell.show('roi'); } })) });
  Nav.init();
  if (S.me.must_enroll_2fa) { setTimeout(() => toast('Your company requires two-factor sign-in. Turn it on under Account.', true), 400); if (location.hash === '#engine') S.shell.show('account'); }
  let demo = null; try { demo = JSON.parse(sessionStorage.getItem('kestrel.demo') || 'null'); sessionStorage.removeItem('kestrel.demo'); } catch (_) { /* ignore */ }
  if (demo) showDemoAccounts(demo);
}
/* Studio is home: the rail shows Studio's pages. Every other section lives in the menu under your name (top right),
   the way GitHub keeps its account pages; opening one shows that section's pages in the rail with a way back to Studio. */
const Nav = {
  HOME: 'Studio',
  DESC: { Together: 'Sync, channels and the Academy', Overview: 'Fleet, spend, models and your own usage', Departments: 'Departments, ROI goals and people',
    Governance: 'Scout, findings, FinOps, compliance, shadow AI and audit', Gateway: 'Keys, policies, connectors and imports', Admin: 'Directory, integrations and settings' },
  groups() {
    const out = []; let cur = null;
    [...document.querySelectorAll('.ink-nav > *')].forEach(el => {
      if (el.classList.contains('grp')) { cur = { name: el.textContent.trim(), pages: [] }; out.push(cur); }
      else if (el.dataset && el.dataset.page && cur) cur.pages.push({ page: el.dataset.page, label: el.textContent.trim() });
    });
    return out.filter(g => g.pages.length);
  },
  init() {
    const rail = $('.ink-nav');
    if (!$('#railHome')) rail.insertAdjacentHTML('afterbegin', '<a href="#engine" id="railHome" class="rail-home" hidden>‹ Back to Studio</a>');
    $('#railHome').onclick = e => { e.preventDefault(); S.shell.show('engine'); };
    const b = $('#whoBtn');
    b.onclick = e => { e.stopPropagation(); Nav.open(!$('#userMenu') || $('#userMenu').hidden); };
    document.addEventListener('click', e => { const m = $('#userMenu'); if (m && !m.hidden && !m.contains(e.target)) Nav.open(false); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('#userMenu') && !$('#userMenu').hidden) { Nav.open(false); b.focus(); } });
    Nav.ready = true; Nav.mark(S.page);
    dispatchEvent(new Event('resize'));
  },
  mark(page) {
    const g = Nav.groups().find(x => x.pages.some(p => p.page === page));
    const away = g && g.name !== Nav.HOME;
    $('#railHome').hidden = !away;
    document.documentElement.classList.toggle('away-from-home', !!away);
  },
  open(on) {
    let m = $('#userMenu');
    if (!m) { m = document.createElement('div'); m.id = 'userMenu'; m.className = 'user-menu'; m.setAttribute('role', 'menu'); m.hidden = true; document.body.append(m); }
    $('#whoBtn').setAttribute('aria-expanded', on ? 'true' : 'false');
    if (!on) { m.hidden = true; return; }
    const cur = Nav.groups().find(x => x.pages.some(p => p.page === S.page));
    const me = S.me, co = me.company ? me.company.name : (me.role === 'owner' ? 'All companies' : '');
    m.innerHTML = `<div class="um-me"><span class="av big">${E(me.name.trim().charAt(0).toUpperCase())}</span><div><b>${E(me.name)}</b><span>${E(me.email)}</span><span>${E(me.role.replace('_', ' '))}${co ? ' · ' + E(co) : ''}</span></div></div>
      <a href="#engine" class="um-row${cur && cur.name === Nav.HOME ? ' on' : ''}" data-p="engine" role="menuitem"><b>Studio</b><span>Build, run and reuse agents, workflows and apps</span></a>
      ${Nav.groups().filter(g => g.name !== Nav.HOME && g.name !== 'Admin').map(g => Nav.row(g, cur)).join('')}
      <div class="um-sep"></div>
      ${Nav.groups().filter(g => g.name === 'Admin').map(g => Nav.row(g, cur)).join('')}
      <a href="#account" class="um-row small" data-p="account" role="menuitem"><b>Your account</b><span>Profile, password, two-factor sign-in</span></a>
      <button class="um-row small" data-act="logout" role="menuitem"><b>Sign out</b></button>`;
    m.querySelectorAll('[data-p]').forEach(a => a.onclick = e => { e.preventDefault(); e.stopPropagation(); Nav.open(false); S.shell.show(a.dataset.p); });
    m.hidden = false;
    const r = $('#whoBtn').getBoundingClientRect();
    m.style.top = (r.bottom + 6) + 'px'; m.style.right = Math.max(8, innerWidth - r.right) + 'px';
    (m.querySelector('.um-row.on') || m.querySelector('.um-row')).focus();
  },
  row(g, cur) {
    return `<div class="um-grp${cur && cur.name === g.name ? ' on' : ''}"><a href="#${g.pages[0].page}" class="um-row" data-p="${g.pages[0].page}" role="menuitem"><b>${E(g.name)}</b><span>${E(Nav.DESC[g.name] || '')}</span></a>
      <div class="um-pages">${g.pages.map(p => `<a href="#${p.page}" data-p="${p.page}" class="${S.page === p.page ? 'on' : ''}">${E(p.label)}</a>`).join('')}</div></div>`;
  },
};
function showDemoAccounts(lines) {
  dialog('Demo fleet loaded', `<p>Sample companies with 60 days of simulated usage are loaded, including Harbor &amp; Pine, a company struggling to adopt AI that the crew is already helping. These demo sign-ins let you see Kestrel as other roles. They are shown only once:</p><pre class="code">${E(lines.join('\n'))}</pre><p class="note">Remove the demo fleet any time from Settings.</p>`, 'Done');
}
window.K = { dr, R, A, S, api, E, $, toast, dialog, guard, money, num, tok, when, kpi, empty, meter, stage, sev, deptsOf, drawScope, loadScope, PAGE_OK: p => PAGE_OK(p) };
boot();
})();
