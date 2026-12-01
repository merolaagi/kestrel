/* Kestrel v2.3: inside a department. A stock-style usage chart: a box and whiskers per day showing how much each
   active person used (lowest, lower quartile, median, upper quartile, highest), volume bars for the day's total with
   peaks marked and value diamonds where outcomes were logged. Click anywhere on the chart to lay the day's story
   over it: hour by hour, what the tokens were for, which projects (linked when you may open them), and whether
   anything came of it. Uses window.K helpers. */
(function () {
'use strict';
const { R, A, S, api, E, $, toast, money, tok, kpi, empty, deptsOf, dr } = window.K;
const I = { did: null, days: 60, data: null, sel: null, cache: {} };
const SVGNS = 'http://www.w3.org/2000/svg';
const day = s => new Date(s + 'T00:00:00');
const fmtDay = s => day(s).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
const short = s => day(s).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
const VERDICT = { productive: ['ok', 'Looks productive'], mixed: ['warn', 'Mixed'], unclear: ['warn', 'Nothing to show for it yet'], quiet: ['', 'Quiet day'] };
const TASK_COLORS = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)'];

const baseDepts = R.departments;
R.departments = async () => {
  await baseDepts();
  const host = $('#deptBody'); if (!host || !host.querySelector('.kpis')) return;
  const opts = choices();
  if (!opts.length) return;
  if (!opts.some(d => d.id === I.did)) I.did = (S.dept && opts.some(d => d.id === S.dept)) ? S.dept : opts[0].id;
  host.insertAdjacentHTML('beforeend', `<h2 id="insightTop">Inside a department</h2>
    <div class="row"><label class="f" style="margin:0">Department<select id="inDept">${opts.map(d => `<option value="${d.id}" ${d.id === I.did ? 'selected' : ''}>${E(d.name)}${d.company ? ' · ' + E(d.company) : ''}</option>`).join('')}</select></label>
      <label class="f" style="margin:0">Range<select id="inDays">${[30, 60, 90, 180].map(n => `<option value="${n}" ${n === I.days ? 'selected' : ''}>${n} days</option>`).join('')}</select></label></div>
    <div id="inBody"><div class="empty">Loading…</div></div>`);
  $('#inDept').onchange = e => { I.did = +e.target.value; I.sel = null; draw(); };
  $('#inDays').onchange = e => { I.days = +e.target.value; I.sel = null; draw(); };
  draw();
};
function choices() {
  const cid = S.company || (S.me.role !== 'owner' ? S.me.company && S.me.company.id : null);
  let ds = deptsOf(cid);
  if (S.me.role === 'dept_head' && S.me.department) ds = ds.filter(d => d.id === S.me.department.id);
  return ds;
}

async function draw() {
  const body = $('#inBody'); if (!body) return;
  try {
    const d = await api(`/api/departments/${I.did}/insight?days=${I.days}`);
    if (!$('#inBody')) return;
    I.data = d; I.cache = {};
    const p = d.profile;
    body.innerHTML = `
    <div class="kpis" style="margin-top:12px">${kpi(p.active_30d + ' / ' + p.headcount, 'Active people, 30 days', `<div class="small muted">${p.adoption_pct}% adoption</div>`)}
      ${kpi(tok(p.tokens_30d), 'Tokens, 30 days', `<div class="small muted">${tok(p.tokens_per_active)} per active person</div>`, ['department', d.department.id])}
      ${kpi(money(p.spend_mtd), 'Spend this month', `<div class="small muted">${p.budget ? (p.budget.pct ?? 0) + '% of ' + money(p.budget.limit) + (p.budget.hard_cap ? ', hard cap' : '') : 'no budget'}</div>`)}
      ${kpi(money(p.value_mtd), 'Value logged this month', `<div class="small muted">${p.value_per_dollar != null ? p.value_per_dollar + '× per $1' : 'no spend yet'}${p.goal ? ' · goal: ' + E(p.goal.name) : ' · no ROI goal'}</div>`)}
      ${kpi(p.projects.length, 'Projects', `<div class="small muted">${p.projects_private_hidden ? p.projects_private_hidden + ' private, hidden from you' : 'all visible to you'}</div>`)}
      ${kpi(p.learning_pct + '%', 'In the Academy', `<div class="small muted">${p.certificates} certificates · ${p.open_tasks} open tasks</div>`)}</div>
    <p class="small muted">${p.head ? 'Head: ' + E(p.head) + ' · ' : ''}${p.channel_id ? `<a href="#" data-act="openChannel" data-id="${p.channel_id}">#${E(p.channel)}</a> · ` : ''}Top models: ${p.models.map(m => `<span${dr('model', m.model)}>${E(m.model)}</span>`).join(', ') || '—'} · Mostly: ${p.work.map(w => `<span${dr('task_type', w.task)}>${E(w.task.replace(/_/g, ' '))}</span>`).join(', ') || '—'} · <a href="#" data-drill="department" data-key="${d.department.id}">Everything this department used ›</a></p>
    <figure class="ink-figure"><div class="stock-wrap" id="stockWrap"><svg id="stock" role="img" aria-label="Daily token usage for ${E(d.department.name)}"></svg><div class="stock-tip" id="stockTip" hidden></div><div class="stock-over" id="stockOver" hidden></div></div>
      <figcaption><b>Figure 1:</b> each day's box spans the middle half of how many tokens each active person used, the line inside is the median, the whiskers reach the lightest and heaviest user. Bars below are the day's total; gold bars are peaks; green diamonds mark days value was logged. <b>Click anywhere on the chart</b> to see what a day's tokens were for.</figcaption></figure>
    <h3>Projects in ${E(d.department.name)}</h3>${p.projects.length ? `<div class="tw"><table><tr><th>Project</th><th>Kind</th><th>Visibility</th><th class="n">Tokens 30d</th><th class="n">Spend 30d</th><th class="n">Runs 30d</th><th class="n">Failed</th></tr>
      ${p.projects.map(x => `<tr${x.open ? dr('build', x.id) : ''}><td>${x.open ? `<a href="#" data-go="studio" data-build="${x.id}"><b>${E(x.name)}</b></a><span class="sub">${E(x.owner || '')}</span>` : `<span class="muted">${E(x.name)}</span><span class="sub">its owner kept it private</span>`}</td>
        <td><span class="chip kind-${E(x.kind)}">${E(x.kind)}</span></td><td><span class="chip ${x.visibility === 'private' ? 'warn' : ''}">${E(x.visibility)}</span></td>
        <td class="n">${tok(x.tokens_30d)}</td><td class="n">${money(x.cost_30d)}</td><td class="n">${x.runs_30d}</td><td class="n">${x.failed_30d ? `<span class="chip bad">${x.failed_30d}</span>` : '0'}</td></tr>`).join('')}</table></div>
      <p class="note">Owners choose who can see a project: private, their team, the company, or public. Company admins and the department's head can always open every project in the department.</p>` : empty('No projects yet.')}`;
    chart();
    if (I.sel) openDay(I.sel);
  } catch (e) { body.innerHTML = `<p class="err">${E(e.message)}</p>`; }
}

// ------------------------------------------------------------------ the chart
function el(tag, attrs, parent) { const n = document.createElementNS(SVGNS, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); if (parent) parent.appendChild(n); return n; }
function niceMax(v) { if (v <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))); return Math.ceil(v / p / (v / p > 5 ? 2 : 1)) * p * (v / p > 5 ? 2 : 1); }
function chart() {
  const wrap = $('#stockWrap'), svg = $('#stock'); if (!wrap) return;
  const s = I.data.series, n = s.length;
  const W = Math.max(520, wrap.clientWidth), H = 400, L = 64, Rm = 18, T = 14, top = 236, gap = 26, vol = 88, B = 30;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('width', W); svg.setAttribute('height', H); svg.innerHTML = '';
  const xw = (W - L - Rm) / n, x = i => L + xw * i + xw / 2, bw = Math.max(3, Math.min(18, xw * 0.6));
  const boxMax = niceMax(Math.max(1, ...s.filter(d => d.box).map(d => d.box[4])));
  const volMax = niceMax(Math.max(1, ...s.map(d => d.tokens)));
  const y1 = v => T + top - (v / boxMax) * top, y2top = T + top + gap, y2 = v => y2top + vol - (v / volMax) * vol;
  const g = el('g', {}, svg);
  el('rect', { x: L, y: T, width: W - L - Rm, height: top, class: 'frame' }, g);
  el('rect', { x: L, y: y2top, width: W - L - Rm, height: vol, class: 'frame' }, g);
  for (let k = 0; k <= 4; k++) { const v = boxMax * k / 4, yy = y1(v);
    el('line', { x1: L, x2: W - Rm, y1: yy, y2: yy, class: 'grid' }, g);
    el('text', { x: L - 8, y: yy + 4, class: 'ax', 'text-anchor': 'end' }, g).textContent = tok(v); }
  el('text', { x: L - 8, y: y2top + 10, class: 'ax', 'text-anchor': 'end' }, g).textContent = tok(volMax);
  el('text', { x: 12, y: T + top / 2, class: 'ax lbl', transform: `rotate(-90 12 ${T + top / 2})`, 'text-anchor': 'middle' }, g).textContent = 'Tokens per person';
  el('text', { x: 12, y: y2top + vol / 2, class: 'ax lbl', transform: `rotate(-90 12 ${y2top + vol / 2})`, 'text-anchor': 'middle' }, g).textContent = 'Day total';
  const step = Math.ceil(n / Math.max(4, Math.floor((W - L) / 80)));
  s.forEach((d, i) => { if (i % step === 0) el('text', { x: x(i), y: H - 10, class: 'ax', 'text-anchor': 'middle' }, g).textContent = short(d.day); });
  // selection band (behind marks)
  const band = el('rect', { x: 0, y: T, width: xw, height: H - T - B + 6, class: 'band', visibility: 'hidden' }, g);
  const hover = el('rect', { x: 0, y: T, width: xw, height: H - T - B + 6, class: 'hoverband', visibility: 'hidden' }, g);
  s.forEach((d, i) => {
    const cx = x(i);
    if (d.box) {
      const [lo, q1, md, q3, hi] = d.box;
      el('line', { x1: cx, x2: cx, y1: y1(hi), y2: y1(q3), class: 'whisker' }, g);
      el('line', { x1: cx, x2: cx, y1: y1(q1), y2: y1(lo), class: 'whisker' }, g);
      el('line', { x1: cx - bw / 3, x2: cx + bw / 3, y1: y1(hi), y2: y1(hi), class: 'whisker' }, g);
      el('line', { x1: cx - bw / 3, x2: cx + bw / 3, y1: y1(lo), y2: y1(lo), class: 'whisker' }, g);
      el('rect', { x: cx - bw / 2, y: y1(q3), width: bw, height: Math.max(1.5, y1(q1) - y1(q3)), class: 'box' + (d.peak ? ' peak' : '') }, g);
      el('line', { x1: cx - bw / 2, x2: cx + bw / 2, y1: y1(md), y2: y1(md), class: 'median' }, g);
    }
    if (d.tokens) el('rect', { x: cx - bw / 2, y: y2(d.tokens), width: bw, height: y2top + vol - y2(d.tokens), class: 'vol' + (d.peak ? ' peak' : '') }, g);
    if (d.value > 0) { const vy = y2top + 7; el('path', { d: `M${cx} ${vy - 5}L${cx + 5} ${vy}L${cx} ${vy + 5}L${cx - 5} ${vy}Z`, class: 'valdot' }, g); }
  });
  // mean line on volume
  if (I.data.mean_tokens) { const my = y2(I.data.mean_tokens); el('line', { x1: L, x2: W - Rm, y1: my, y2: my, class: 'mean' }, g);
    el('text', { x: W - Rm - 4, y: my - 4, class: 'ax', 'text-anchor': 'end' }, g).textContent = 'average'; }
  const hit = el('rect', { x: L, y: T, width: W - L - Rm, height: H - T - B + 6, class: 'hit' }, svg);
  const idx = ev => { const r = svg.getBoundingClientRect(); const px = (ev.clientX - r.left) * (W / r.width); return Math.max(0, Math.min(n - 1, Math.floor((px - L) / xw))); };
  const tip = $('#stockTip');
  hit.addEventListener('mousemove', ev => { const i = idx(ev), d = s[i];
    hover.setAttribute('x', L + xw * i); hover.setAttribute('visibility', 'visible');
    tip.hidden = false; tip.innerHTML = `<b>${fmtDay(d.day)}</b>${d.peak ? ' <span class="chip warn">peak</span>' : ''}<br>${tok(d.tokens)} tokens · ${money(d.cost)} · ${d.people} people${d.box ? `<br>median ${tok(d.box[2])}/person, heaviest ${tok(d.box[4])}` : ''}${d.projects ? `<br>${d.projects} project${d.projects > 1 ? 's' : ''}` : ''}${d.value ? `<br><span class="good">${money(d.value)} value logged</span>` : ''}<br><span class="muted">click for what it was for</span>`;
    const r = wrap.getBoundingClientRect(); let left = ev.clientX - r.left + 14; if (left > r.width - 230) left -= 250; tip.style.left = left + 'px'; tip.style.top = (ev.clientY - r.top + 10) + 'px'; });
  hit.addEventListener('mouseleave', () => { tip.hidden = true; hover.setAttribute('visibility', 'hidden'); });
  hit.addEventListener('click', ev => { const i = idx(ev); tip.hidden = true; openDay(s[i].day); });
  I.mark = d => { const i = s.findIndex(v => v.day === d); band.setAttribute('x', L + xw * i); band.setAttribute('visibility', i < 0 ? 'hidden' : 'visible'); I.clickX = x(i) / W; };
}
let resizeT; window.addEventListener('resize', () => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (I.data && $('#stock')) { chart(); if (I.sel) I.mark(I.sel); } }, 150); });

// ------------------------------------------------------------------ the overlay: what a day's tokens were for
async function openDay(d) {
  I.sel = d; if (I.mark) I.mark(d);
  const over = $('#stockOver'); if (!over) return;
  over.hidden = false; over.classList.toggle('left', (I.clickX || 0) > 0.5);
  over.innerHTML = `<div class="ov-head"><b>${fmtDay(d)}</b><span class="spacer"></span><div class="empty" style="padding:0">Loading…</div></div>`;
  try {
    const v = I.cache[d] || (I.cache[d] = await api(`/api/departments/${I.did}/day/${d}`));
    if (I.sel !== d) return;
    const [cls, label] = VERDICT[v.verdict] || ['', v.verdict];
    const hmax = Math.max(1, ...v.hours.map(h => h.tokens));
    const hours = `<div class="hours" aria-label="Tokens by hour">${v.hours.map(h => `<span class="${v.run_hours.includes(h.hour) ? 'run' : ''}" style="height:${Math.round(100 * h.tokens / hmax)}%" title="${h.hour}:00 · ${tok(h.tokens)} tokens${v.run_hours.includes(h.hour) ? ' · project runs' : ''}"></span>`).join('')}</div>
      <div class="hours-ax"><span>0:00</span><span>6:00</span><span>12:00</span><span>18:00</span><span>23:00</span></div>`;
    const stack = v.by_task.length ? `<div class="stackbar">${v.by_task.map((t, i) => `<span style="width:${Math.max(t.share, 1)}%;background:${TASK_COLORS[i % 6]}" title="${E(t.name)} ${t.share}%"></span>`).join('')}</div>
      <div class="legend">${v.by_task.map((t, i) => `<span><i style="background:${TASK_COLORS[i % 6]}"></i>${E(t.name.replace(/_/g, ' '))} ${t.share}%</span>`).join('')}</div>` : '';
    over.innerHTML = `<div class="ov-head"><button class="ink-tool" data-act="inPrev" aria-label="Previous day">‹</button><b>${fmtDay(d)}</b><button class="ink-tool" data-act="inNext" aria-label="Next day">›</button>
        <span class="chip ${cls}">${E(label)}</span><span class="spacer"></span><button class="ink-tool" data-act="inClose" aria-label="Close">✕</button></div>
      <p class="small">${tok(v.tokens)} tokens · ${money(v.cost)} · ${v.calls} calls${v.vs_avg != null ? ` · <b>${v.vs_avg}×</b> the 30-day average` : ''}</p>
      ${v.tokens ? `<h5>Hour by hour</h5>${hours}<p class="note">Gold hours had project runs.</p>
      <h5>What the tokens were for</h5>${stack}
      <h5>Projects</h5><ul class="ov-list">${v.projects.map(p => `<li><div class="sharebar"><span style="width:${p.share}%"></span></div>
          ${p.open ? `<a href="#" data-go="studio" data-build="${p.id}"><b>${E(p.name)}</b></a>` : `<span class="muted">${E(p.name)}</span>`}
          <span class="muted small">${p.share}% · ${tok(p.tokens)}${p.runs ? ` · ${p.runs_ok}/${p.runs} runs ok` : ''}${p.visibility && p.open ? ' · ' + E(p.visibility) : ''}</span>
          ${p.versions && p.versions.length ? `<div class="small">${p.versions.map(x => `v${x.version}${x.note ? ': ' + E(x.note) : ''}`).join('; ')}</div>` : ''}</li>`).join('')}
        ${v.direct.tokens ? `<li><div class="sharebar"><span style="width:${v.direct.share}%"></span></div><b>Direct chat and API calls</b> <span class="muted small">${v.direct.share}% · ${tok(v.direct.tokens)} · not tied to a project</span></li>` : ''}</ul>
      <h5>Did anything come of it?</h5>
      ${v.signals.length ? `<ul class="ov-good">${v.signals.map(x => `<li>${E(x)}</li>`).join('')}</ul>` : '<p class="small">No logged value, project runs or saved versions that day.</p>'}
      ${v.worries.length ? `<ul class="ov-bad">${v.worries.map(x => `<li>${E(x)}</li>`).join('')}</ul>` : ''}
      ${v.outcomes.length ? `<ul class="ov-list small">${v.outcomes.map(o => `<li>${o.same_day ? '' : '<span class="muted">nearby · </span>'}${E(o.kind.replace(/_/g, ' '))} ×${o.quantity} = <b>${money(o.value)}</b> <span class="chip">${E(o.source)}</span> ${E(o.note)}</li>`).join('')}</ul>` : ''}
      <h5>Who</h5><p class="small">${v.people.map(p => `${E(p.name)} ${p.share}%`).join(' · ')}${v.named ? '' : ' <span class="muted">(names hidden: only admins and the department head see them)</span>'}</p>
      <h5>Models</h5><p class="small">${v.by_model.map(m => `${E(m.name)} ${m.share}%`).join(' · ')}</p>` : '<p class="note">No AI use that day.</p>'}`;
  } catch (e) { over.innerHTML = `<div class="ov-head"><b>${fmtDay(d)}</b><span class="spacer"></span><button class="ink-tool" data-act="inClose">✕</button></div><p class="err">${E(e.message)}</p>`; }
}
function stepDay(k) { const s = I.data.series, i = s.findIndex(v => v.day === I.sel); const j = Math.max(0, Math.min(s.length - 1, i + k)); if (j !== i) openDay(s[j].day); }
Object.assign(A, {
  inClose() { I.sel = null; const o = $('#stockOver'); if (o) o.hidden = true; const b = document.querySelector('#stock .band'); if (b) b.setAttribute('visibility', 'hidden'); },
  inPrev() { stepDay(-1); }, inNext() { stepDay(1); },
});
document.addEventListener('keydown', e => { if (!I.sel || !$('#stockOver') || $('#stockOver').hidden) return;
  if (e.key === 'Escape') A.inClose(); else if (e.key === 'ArrowLeft') stepDay(-1); else if (e.key === 'ArrowRight') stepDay(1); });
})();
