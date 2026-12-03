/* Kestrel v2.1 governance screens: FinOps, Compliance, Shadow AI, vendor connectors, extended policy,
   two-factor sign-in (Account) and single sign-on (Integrations). Uses window.K helpers. */
(function () {
'use strict';
const { R, A, S, api, E, $, toast, dialog, guard, money, tok, when, kpi, empty, dr } = window.K;
const cidQ = () => (S.me.role === 'owner' && S.company ? '?company_id=' + S.company : '');
const needCo = el => { el.innerHTML = `<div class="card"><p>Pick a company (bottom of the sidebar) first.</p></div>`; };

// ------------------------------------------------------------------ FinOps
R.finops = () => guard($('#finBody'), async () => {
  const f = await api('/api/finops' + (S.company ? '?company_id=' + S.company : ''));
  $('#finBody').innerHTML = `<p class="lede">The FinOps agent routes simple work (summaries, translation, chat, data extraction) to economy models when your policy allows it, and shows what that saves.</p>
  <div class="kpis">${kpi(money(f.saved_usd), 'Saved by routing, 30 days')}${kpi(money(f.opportunity_usd), 'Still on the table, 30 days')}${kpi(f.auto_route ? 'on' : 'off', 'Auto-routing')}${kpi(f.routes.reduce((s, r) => s + r.calls, 0), 'Routed calls')}</div>
  <h2>Routes taken</h2>${f.routes.length ? `<div class="tw"><table><tr><th>Asked for</th><th>Sent to</th><th class="n">Calls</th></tr>${f.routes.map(r => `<tr${dr('model', r.to)}><td class="mono"><span${dr('model', r.from)}>${E(r.from)}</span></td><td class="mono">${E(r.to)}</td><td class="n">${r.calls}</td></tr>`).join('')}</table></div>` : empty('No routed calls yet.')}
  <p class="note">Turn auto-routing on, or map specific models, on <a href="#policies" data-go="policies">Policies</a>. Responses carry an <span class="mono">X-Kestrel-Routed-From</span> header so apps can tell.</p>`;
});

// ------------------------------------------------------------------ Compliance
R.compliance = () => guard($('#compBody'), async () => {
  const c = await api('/api/compliance' + cidQ());
  const rows = o => Object.entries(o).sort((a, b) => b[1] - a[1]);
  const flt = R.compliance.f || null;
  const fr = (k, v, f) => `<tr class="clickrow${flt && flt[0] === f && flt[1] === k ? ' filt' : ''}" data-act="compFilter" data-f="${f}" data-k="${E(k)}" tabindex="0" title="Show only these below"><td>${E(k.replace('_', ' '))}</td><td class="n">${v}</td></tr>`;
  const recent = c.recent.filter(e => !flt || (flt[0] === 'kind' ? e.kinds[flt[1]] : flt[0] === 'dept' ? (e.department || '—') === flt[1] : e.action === flt[1]));
  $('#compBody').innerHTML = `<p class="lede">Every prompt (gateway and Studio) is scanned for emails, phone numbers, card numbers (Luhn-checked), SSNs, IBANs, API keys and private keys before it leaves. Kestrel records what kind it found and what it did, never the data itself.</p>
  <div class="kpis">${kpi(c.total, 'Prompts flagged, 30 days')}${kpi(E(c.mode), 'Current policy')}${kpi(c.by_action.block || 0, 'Blocked')}${kpi(c.by_action.redact || 0, 'Redacted')}</div>
  <div class="row" style="margin-top:10px">${Object.entries(c.by_action).map(([k, v]) => `<button class="btn${flt && flt[0] === 'action' && flt[1] === k ? ' primary' : ''}" data-act="compFilter" data-f="action" data-k="${E(k)}">${E(k)} · ${v}</button>`).join('')}${flt ? '<button class="btn" data-act="compFilter" data-f="">Show all</button>' : ''}</div>
  <div class="grid"><div><h3>By kind</h3>${rows(c.kinds).length ? `<div class="tw"><table>${rows(c.kinds).map(([k, v]) => fr(k, v, 'kind')).join('')}</table></div>` : empty('Nothing found.')}</div>
   <div><h3>By department</h3>${rows(c.by_department).length ? `<div class="tw"><table>${rows(c.by_department).map(([k, v]) => fr(k, v, 'dept')).join('')}</table></div>` : empty('Nothing found.')}</div></div>
  <h2>Recent${flt ? ` <span class="chip">${E(flt[1].replace('_', ' '))}</span>` : ''}</h2>${recent.length ? `<div class="tw"><table><tr><th>When</th><th>Department</th><th>Where</th><th>Model</th><th>Found</th><th>Action</th></tr>${recent.map(e => `<tr><td><span${dr('day', e.ts.slice(0, 10))}>${when(e.ts)}</span></td><td>${e.department_id ? `<span${dr('department', e.department_id)}>${E(e.department)}</span>` : E(e.department || '—')}</td><td><span${dr('platform', e.platform)}>${E(e.platform)}</span></td><td class="mono small"><span${dr('model', e.model)}>${E(e.model)}</span></td><td class="small">${Object.entries(e.kinds).map(([k, v]) => E(k) + ' ×' + v).join(', ')}</td><td><span class="chip ${e.action === 'block' ? 'bad' : e.action === 'redact' ? 'warn' : ''}">${E(e.action)}</span></td></tr>`).join('')}</table></div>` : empty('No events.')}
  <p class="note">Change the policy (off, log, redact, block) on <a href="#policies" data-go="policies">Policies</a>.</p>`;
});

// ------------------------------------------------------------------ Shadow AI
R.shadow = () => guard($('#shadowBody'), async () => {
  if (S.me.role === 'owner' && !S.company) return needCo($('#shadowBody'));
  const [v, toks] = await Promise.all([api('/api/shadow' + cidQ()), api('/api/shadow/tokens')]);
  const base = location.origin;
  $('#shadowBody').innerHTML = `<p class="lede">AI tools people use outside your sanctioned ones, found in DNS or proxy logs. Kestrel recognises ${v.known_tools} tools and keeps only lines that match them.</p>
  <div class="kpis">${kpi(v.tools.length, 'AI tools seen, 30 days')}${kpi(v.tools.filter(t => t.status === 'unreviewed').length, 'Not reviewed')}${kpi(v.tools.filter(t => t.status === 'blocked').length, 'Blocked but used')}${kpi(v.tools.reduce((s, t) => s + t.hits, 0).toLocaleString(), 'Requests')}</div>
  ${v.daily.length ? `<h2>Requests per day</h2><div class="card"><div id="shDaily"></div></div>` : ''}
  <h2>Tools</h2>${v.tools.length ? `<div class="tw"><table><tr><th>Tool</th><th>Status</th><th class="n">People / devices</th><th class="n">Requests</th><th>Top clients</th><th>Last seen</th><th></th></tr>
   ${v.tools.map((t, i) => `<tr class="clickrow" data-act="shadowTool" data-i="${i}" tabindex="0"><td><b>${E(t.tool)}</b></td><td><span class="chip ${t.status === 'sanctioned' ? 'ok' : t.status === 'blocked' ? 'bad' : 'warn'}">${E(t.status)}</span></td><td class="n">${t.clients}</td><td class="n">${t.hits.toLocaleString()}</td>
   <td class="small">${t.top_clients.map(c => E(c.client) + ' (' + c.hits + ')').join(', ')}</td><td>${E(t.last)}</td>
   <td class="c"><select data-sanction="${E(t.tool)}" aria-label="Status for ${E(t.tool)}">${['unreviewed', 'sanctioned', 'blocked'].map(s => `<option ${s === t.status ? 'selected' : ''}>${s}</option>`).join('')}</select></td></tr>`).join('')}</table></div>` : empty('No AI traffic yet. Upload a log or set up a shipper below.')}
  <h2>Upload a log</h2><form id="shUp" class="row"><input type="file" name="file" required><button class="btn primary">Upload</button><span class="note">Pi-hole/dnsmasq logs, CSV with timestamp,user/client,domain, JSON lines, or proxy logs. 50 MB max.</span></form>
  <h2>Push from a log shipper</h2><p class="small">POST lines to <span class="mono">${E(base)}/ingest/shadow</span> with header <span class="mono">X-Kestrel-Ingest-Token</span>. Example for Pi-hole, every 10 minutes:</p>
  <pre class="code">tail -n 5000 /var/log/pihole/pihole.log | curl -s -X POST ${E(base)}/ingest/shadow -H "X-Kestrel-Ingest-Token: ksi_…" --data-binary @-</pre>
  <div class="row"><button class="btn" data-act="newIngest">New ingest token</button>${toks.filter(t => !t.revoked).map(t => `<span class="chip">${E(t.prefix)}… <a href="#" data-act="revokeIngest" data-id="${t.id}">revoke</a></span>`).join(' ')}</div><div id="newTok"></div>`;
  R.shadow.v = v;
  if (v.daily.length) Ink.bar($('#shDaily'), { x: v.daily.map(d => d.day.slice(5)), series: [{ name: 'Requests', values: v.daily.map(d => d.hits) }] }, { height: 200,
    onPick: i => dialog(`Shadow AI on ${v.daily[i].day}`, `<p><b>${v.daily[i].hits.toLocaleString()}</b> requests to unsanctioned or unreviewed AI tools that day.</p>${v.daily[i].tools ? `<ul>${Object.entries(v.daily[i].tools).map(([k, n]) => `<li>${E(k)}: ${n}</li>`).join('')}</ul>` : ''}`, 'Close') });
  $('#shadowBody').querySelectorAll('[data-sanction]').forEach(sel => sel.onchange = async () => {
    try { await api('/api/shadow/sanction' + cidQ(), { method: 'POST', body: { tool: sel.dataset.sanction, status: sel.value } }); toast(`${sel.dataset.sanction}: ${sel.value}`); } catch (e) { toast(e.message, true); } });
  $('#shUp').onsubmit = async e => { e.preventDefault(); const fd = new FormData(e.target);
    try { const r = await api('/api/shadow/upload' + cidQ(), { method: 'POST', form: fd }); toast(`${r.lines_matched} AI requests found${r.tools.length ? ': ' + r.tools.join(', ') : ''}`); R.shadow(); } catch (er) { toast(er.message, true); } };
});
Object.assign(A, {
  compFilter(el) { R.compliance.f = el.dataset.f ? (R.compliance.f && R.compliance.f[0] === el.dataset.f && R.compliance.f[1] === el.dataset.k ? null : [el.dataset.f, el.dataset.k]) : null; R.compliance(); },
  async shadowTool(el) {
    const t = R.shadow.v.tools[+el.dataset.i]; if (!t) return;
    const v = await dialog(t.tool, `<dl class="drill-dl"><dt>Status</dt><dd>${E(t.status)}</dd><dt>Requests</dt><dd>${t.hits.toLocaleString()}</dd><dt>People or devices</dt><dd>${t.clients}</dd><dt>Last seen</dt><dd>${E(t.last)}</dd>${t.first ? `<dt>First seen</dt><dd>${E(t.first)}</dd>` : ''}</dl>
      <h4>Who uses it most</h4>${t.top_clients.length ? `<div class="tw"><table><tr><th>Client</th><th class="n">Requests</th></tr>${t.top_clients.map(c => `<tr><td class="mono">${E(c.client)}</td><td class="n">${c.hits}</td></tr>`).join('')}</table></div>` : '<p class="note">No clients recorded.</p>'}
      <label class="f">Decide<select name="status">${['unreviewed', 'sanctioned', 'blocked'].map(s => `<option ${s === t.status ? 'selected' : ''}>${s}</option>`).join('')}</select></label>`, 'Save');
    if (v && v.status !== t.status) { try { await api('/api/shadow/sanction' + cidQ(), { method: 'POST', body: { tool: t.tool, status: v.status } }); toast(`${t.tool}: ${v.status}`); R.shadow(); } catch (e) { toast(e.message, true); } }
  },
  async newIngest() { const r = await api('/api/shadow/tokens', { method: 'POST' }); await R.shadow(); $('#newTok').innerHTML = `<p class="small"><b>Copy this token now.</b> It is shown once.</p><div class="keybox">${E(r.token)}</div>`; },
  async revokeIngest(el) { await api('/api/shadow/tokens/' + el.dataset.id, { method: 'DELETE' }); R.shadow(); },
});

// ------------------------------------------------------------------ vendor connectors
R.connectors = () => guard($('#connBody'), async () => {
  if (S.me.role === 'owner' && !S.company) return needCo($('#connBody'));
  const cs = await api('/api/connectors' + cidQ());
  const depts = window.K.deptsOf(S.company || S.me.company?.id);
  $('#connBody').innerHTML = `<p class="lede">Pull daily usage from vendor admin APIs, so spend that never touched the Kestrel gateway still counts. Syncs run daily; re-syncing replaces, never duplicates.</p>
  ${cs.map(c => `<div class="card conn"><div class="row"><b>${E(c.name)}</b><span class="chip ${c.last_status.startsWith('ok') ? 'ok' : c.last_status ? 'bad' : ''}">${E(c.last_status || 'not synced')}</span><span class="spacer"></span>
     <span class="small muted">${c.rows} usage rows · last sync ${when(c.last_synced_at)}</span><button class="btn" data-act="syncConn" data-id="${c.id}">Sync now</button><button class="btn" data-act="delConn" data-id="${c.id}">Remove</button></div>
     ${Object.keys(c.discovered.ids || {}).length ? `<details><summary>Map vendor ids to departments (${Object.keys(c.discovered.ids).length})</summary><p class="note">OpenAI users are matched to people by email automatically; map projects, workspaces or API keys here.</p>
       <div class="tw"><table><tr><th>Vendor id</th><th class="n">Tokens</th><th>Department</th></tr>${Object.entries(c.discovered.ids).map(([id, n]) => `<tr><td class="mono small">${E(id)}${(c.discovered.users || {})[id] ? ' · ' + E(c.discovered.users[id]) : ''}</td><td class="n">${tok(n)}</td>
       <td><select data-map="${c.id}" data-vid="${E(id)}"><option value="">—</option>${depts.map(d => `<option value="${d.id}" ${String(c.key_map[id]) === String(d.id) ? 'selected' : ''}>${E(d.name)}</option>`).join('')}</select></td></tr>`).join('')}</table></div>
       <button class="btn primary" data-act="saveMap" data-id="${c.id}">Save mapping and re-sync</button></details>` : ''}</div>`).join('') || empty('No connectors yet.')}
  <h2>Add a connector</h2><form id="connForm" class="fgrid"><label class="f">Vendor<select name="vendor"><option value="openai">OpenAI (Admin key, sk-admin-…)</option><option value="anthropic">Anthropic (Admin key, sk-ant-admin…)</option></select></label>
   <label class="f">Name (optional)<input name="name" placeholder="e.g. OpenAI org"></label><label class="f">Admin API key<input name="admin_key" type="password" required autocomplete="off"></label><label class="f">&nbsp;<button class="btn primary">Add and sync</button></label></form>
  <p class="note">Admin keys are encrypted at rest and used only to read usage reports. For Copilot, ChatGPT Enterprise and Gemini exports, use <a href="#import" data-go="import">Import usage</a>.</p>`;
  $('#connForm').onsubmit = async e => { e.preventDefault(); const v = Object.fromEntries(new FormData(e.target)); if (S.me.role === 'owner') v.company_id = S.company;
    const b = e.target.querySelector('button'); b.disabled = true; b.textContent = 'Syncing…';
    try { const r = await api('/api/connectors', { method: 'POST', body: v }); toast(r.status, !r.status.startsWith('ok')); R.connectors(); } catch (er) { toast(er.message, true); b.disabled = false; b.textContent = 'Add and sync'; } };
});
Object.assign(A, {
  async syncConn(el) { el.disabled = true; el.textContent = 'Syncing…'; try { const r = await api(`/api/connectors/${el.dataset.id}/sync`, { method: 'POST' }); toast(r.status, !r.status.startsWith('ok')); } catch (e) { toast(e.message, true); } R.connectors(); },
  async delConn(el) { const v = await dialog('Remove connector', '<label class="cb"><input type="checkbox" name="drop"> Also delete the usage it imported</label>', 'Remove'); if (!v) return;
    await api(`/api/connectors/${el.dataset.id}?keep_usage=${!v.drop}`, { method: 'DELETE' }); R.connectors(); },
  async saveMap(el) { const m = {}; document.querySelectorAll(`[data-map="${el.dataset.id}"]`).forEach(s => { if (s.value) m[s.dataset.vid] = +s.value; });
    await api('/api/connectors/' + el.dataset.id, { method: 'PUT', body: { key_map: m } }); A.syncConn(el); },
});

// ------------------------------------------------------------------ policies (full form, incl. FinOps, compliance, 2FA)
R.policies = () => guard($('#polBody'), async () => {
  const cid = S.company || (S.me.role !== 'owner' ? S.me.company?.id : null);
  if (!cid) return needCo($('#polBody'));
  const [p, cat] = await Promise.all([api('/api/policies/' + cid), api('/api/models')]);
  const ck = (name, list) => `<div class="checks">${cat.map(m => `<label><input type="checkbox" name="${name}" value="${E(m.model)}" ${list.includes(m.model) ? 'checked' : ''}> ${E(m.model)} <span class="muted small">${E(m.tier)}</span></label>`).join('')}</div>`;
  const frontier = cat.filter(m => m.tier === 'frontier'), cheap = cat.filter(m => m.tier !== 'frontier');
  $('#polBody').innerHTML = `<form id="polForm">
  <h2>Models</h2><div class="fgrid"><label class="f">Highest model tier allowed<select name="max_tier">${['local', 'economy', 'standard', 'frontier'].map(t => `<option ${p.max_tier === t ? 'selected' : ''}>${t}</option>`).join('')}</select></label></div>
  <label class="cb"><input type="checkbox" name="require_task_tag" ${p.require_task_tag ? 'checked' : ''}> Require an X-Kestrel-Task tag on every gateway call</label>
  <h3>Allowed models</h3><p class="note">Leave all unticked to allow every enabled model.</p>${ck('allowed_models', p.allowed_models)}
  <h3>Blocked models</h3><p class="note">Blocked always wins over allowed.</p>${ck('blocked_models', p.blocked_models)}
  <h2>FinOps</h2><label class="cb"><input type="checkbox" name="auto_route" ${p.auto_route ? 'checked' : ''}> Auto-route simple work (summaries, translation, chat, data extraction) from frontier to economy models</label>
  <p class="note">By default each frontier model goes to the cheapest economy model from the same provider. Override per model:</p>
  <div class="tw"><table><tr><th>When asked for</th><th>Send to</th></tr>${frontier.map(m => `<tr><td class="mono">${E(m.model)}</td><td><select data-route="${E(m.model)}"><option value="">Automatic</option>${cheap.map(c => `<option ${p.route_map[m.model] === c.model ? 'selected' : ''}>${E(c.model)}</option>`).join('')}</select></td></tr>`).join('')}</table></div>
  <h2>Sensitive data in prompts</h2><div class="fgrid"><label class="f">When a prompt contains personal data or secrets<select name="pii_mode">${[['off', 'Do nothing'], ['log', 'Log it (default)'], ['redact', 'Redact it before sending'], ['block', 'Block the call']].map(([v, l]) => `<option value="${v}" ${p.pii_mode === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
  <h2>Sign-in</h2><label class="cb"><input type="checkbox" name="require_2fa" ${p.require_2fa ? 'checked' : ''}> Require two-factor sign-in for everyone who signs in with a password</label>
  <div class="row end" style="margin-top:16px"><button class="btn primary" type="submit">Save policy</button></div></form>`;
  $('#polForm').onsubmit = async e => { e.preventDefault(); const f = e.target; const route_map = {};
    f.querySelectorAll('[data-route]').forEach(s => { if (s.value) route_map[s.dataset.route] = s.value; });
    const body = { max_tier: f.max_tier.value, require_task_tag: f.require_task_tag.checked, auto_route: f.auto_route.checked, route_map,
      pii_mode: f.pii_mode.value, require_2fa: f.require_2fa.checked,
      allowed_models: [...f.querySelectorAll('[name=allowed_models]:checked')].map(c => c.value), blocked_models: [...f.querySelectorAll('[name=blocked_models]:checked')].map(c => c.value) };
    try { await api('/api/policies/' + cid, { method: 'PUT', body }); toast('Policy saved'); } catch (er) { toast(er.message, true); } };
});

// ------------------------------------------------------------------ Account: two-factor
const baseAccount = R.account;
R.account = async () => {
  await baseAccount();
  const el = $('#acctBody'); if (!el) return;
  el.insertAdjacentHTML('beforeend', `<h2>Two-factor sign-in</h2><div id="tfa">${S.me.two_factor
    ? `<p><span class="chip ok">on</span> Sign-in asks for a code from your authenticator app.</p><form id="tfaOff" class="fgrid"><label class="f">Password<input type="password" name="password" required></label><label class="f">Code<input name="code" required inputmode="numeric"></label><label class="f">&nbsp;<button class="btn">Turn off</button></label></form>`
    : `<p>${S.me.must_enroll_2fa ? '<span class="chip bad">required by your company</span> ' : ''}Add a code from an authenticator app (1Password, Google Authenticator, Microsoft Authenticator, Authy) to every sign-in.</p><button class="btn primary" data-act="tfaSetup">Set up two-factor sign-in</button>`}</div>`);
  const off = $('#tfaOff'); if (off) off.onsubmit = async e => { e.preventDefault(); try { await api('/api/me/2fa/disable', { method: 'POST', body: Object.fromEntries(new FormData(off)) }); S.me = await api('/api/me'); toast('Two-factor sign-in is off'); R.account(); } catch (er) { toast(er.message, true); } };
};
A.tfaSetup = async () => {
  const s = await api('/api/me/2fa/setup', { method: 'POST' });
  $('#tfa').innerHTML = `<ol class="small"><li>In your authenticator app, add an account by entering this key (or open the link on your phone):<div class="keybox">${E(s.secret)}</div><a href="${E(s.uri)}">${E(s.uri.slice(0, 60))}…</a></li>
    <li>Type the 6-digit code it shows:</li></ol><form id="tfaOn" class="row"><input name="code" required inputmode="numeric" maxlength="6" autocomplete="one-time-code" style="max-width:140px"><button class="btn primary">Turn on</button></form>`;
  $('#tfaOn').onsubmit = async e => { e.preventDefault();
    try { const r = await api('/api/me/2fa/enable', { method: 'POST', body: Object.fromEntries(new FormData(e.target)) }); S.me = await api('/api/me');
      $('#tfa').innerHTML = `<p><span class="chip ok">on</span> Save these recovery codes somewhere safe. Each works once if you lose your phone. They are not shown again.</p><pre class="code">${E(r.recovery_codes.join('\n'))}</pre>`; }
    catch (er) { toast(er.message, true); } };
};

// ------------------------------------------------------------------ Integrations: single sign-on
const baseIntegrations = R.integrations;
R.integrations = async () => {
  await baseIntegrations();
  const el = $('#intBody'); if (!el || !S.me.company) return;
  const s = await api('/api/sso').catch(() => null); if (!s || !$('#intBody')) return;
  el.insertAdjacentHTML('beforeend', `<h2>Single sign-on (OpenID Connect)</h2><p class="note">Okta, Microsoft Entra ID, Google Workspace, Auth0, Keycloak and others. Register Kestrel as a web app in your identity provider with this redirect URI:</p>
  <div class="set-row"><div class="lbl"><b>Redirect URI</b></div><div><input readonly class="mono copyable" data-act="copyVal" value="${E(s.redirect_uri)}"></div><div></div></div>
  <form id="ssoForm">
   <div class="set-row"><div class="lbl"><b>Issuer URL</b><small>e.g. https://login.microsoftonline.com/&lt;tenant&gt;/v2.0, https://acme.okta.com, https://accounts.google.com</small></div><div><input name="issuer" required value="${E(s.issuer || '')}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Client ID</b></div><div><input name="client_id" required value="${E(s.client_id || '')}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Client secret</b></div><div><input name="client_secret" type="password" autocomplete="off" placeholder="${s.secret_set ? 'Saved. Type to replace' : ''}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Email domains</b><small>Comma-separated. People with these emails sign in through this provider.</small></div><div><input name="domains" required value="${E((s.domains || []).join(', '))}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>New people</b></div><div><label class="cb"><input type="checkbox" name="auto_provision" ${s.auto_provision !== false ? 'checked' : ''}> Create an account on first sign-in, as</label>
     <select name="default_role"><option value="member" ${s.default_role !== 'analyst' ? 'selected' : ''}>member</option><option value="analyst" ${s.default_role === 'analyst' ? 'selected' : ''}>analyst</option></select></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Enforce</b><small>Turns off password sign-in for these domains (the platform owner keeps a password as a break-glass).</small></div><div><label class="cb"><input type="checkbox" name="enforce" ${s.enforce ? 'checked' : ''}> SSO only</label><label class="cb"><input type="checkbox" name="enabled" ${s.enabled !== false ? 'checked' : ''}> Enabled</label></div><div></div></div>
   <div class="row end"><button class="btn primary">Save SSO</button></div></form>`);
  $('#ssoForm').onsubmit = async e => { e.preventDefault(); const f = e.target, v = Object.fromEntries(new FormData(f));
    const body = { issuer: v.issuer.trim(), client_id: v.client_id.trim(), domains: v.domains.split(',').map(x => x.trim()).filter(Boolean),
      auto_provision: f.auto_provision.checked, default_role: v.default_role, enforce: f.enforce.checked, enabled: f.enabled.checked };
    if (v.client_secret) body.client_secret = v.client_secret;
    try { await api('/api/sso', { method: 'PUT', body }); toast('Single sign-on saved'); } catch (er) { toast(er.message, true); } };
};
})();
