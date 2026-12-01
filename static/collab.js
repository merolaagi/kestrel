/* Kestrel v2.2: working together. Sync (brief, board, who's online, activity), Channels (crew, agents, Slack/Teams
   bridge), Academy (lessons, quizzes, certificates), presence heartbeats and the Builder's "who else is here" banner.
   Uses window.K helpers. Strict CSP: no inline handlers. */
(function () {
'use strict';
const { R, A, S, api, E, $, toast, dialog, guard, when, kpi, empty, dr } = window.K;
const md = t => (typeof window.K.md === 'function' ? window.K.md(t) : E(t || '').replace(/\n/g, '<br>'));
const ADMIN = () => ['owner', 'company_admin'].includes(S.me.role);
const LEAD = () => ['owner', 'company_admin', 'dept_head'].includes(S.me.role);
const co = (sep = '?') => (S.me.role === 'owner' && S.company ? sep + 'company_id=' + S.company : '');
let lastCo = null;
const C = { channel: null, thread: null, latest: 0, tLatest: 0, timer: null, crew: null, mention: [] };
const STATUS = [['open', 'To do'], ['doing', 'Doing'], ['blocked', 'Blocked'], ['done', 'Done']];
const initials = n => (n || '?').split(/\s+/).map(w => w[0]).slice(0, 2).join('').toUpperCase();

// ------------------------------------------------------------------ presence (every page)
async function beat() {
  if (!S.me || document.hidden) return;
  const build = S.page === 'studio' && S.build ? S.build : null;
  try {
    const r = await api('/api/presence', { method: 'POST', body: { page: S.page || '', build_id: build, editing: !!build } });
    const ban = $('#stuHere');
    if (build && $('#stuBody')) {
      const txt = r.here.length ? `${r.here.map(h => E(h.name)).join(', ')} ${r.here.length > 1 ? 'are' : 'is'} also in this build. Saves are checked: if someone saves first, you choose what to keep.` : '';
      if (ban) { ban.innerHTML = txt; ban.hidden = !txt; } else if (txt) $('#stuBody').insertAdjacentHTML('afterbegin', `<div id="stuHere" class="here-banner">${txt}</div>`);
    }
  } catch (_) { /* presence is best-effort */ }
}
setInterval(beat, 25000);
setTimeout(beat, 1500);
document.addEventListener('visibilitychange', () => { if (!document.hidden) beat(); });
const baseStudio = R.studio;
R.studio = async () => { await baseStudio(); beat(); };

// ------------------------------------------------------------------ Sync
const actIcon = t => ({ crew: 'crew', person: '' }[t] || '');
R.sync = () => guard($('#syncBody'), async () => {
  const v = await api('/api/sync' + co());
  const cols = STATUS.map(([k, l]) => ({ k, l, items: v.tasks.filter(t => t.status === k) }));
  const a = v.academy;
  $('#syncBody').innerHTML = `
  <div class="kpis">${kpi(v.tasks.filter(t => t.status !== 'done').length, 'Open items')}${kpi(v.tasks.filter(t => t.status === 'blocked').length, 'Blocked')}${kpi(v.online.length, 'Online now')}${kpi(a.learner_pct + '%', 'Learning in the Academy')}</div>
  <div class="sync-grid">
    <div class="card brief"><div class="row"><b>Conductor's brief</b><span class="spacer"></span><span class="small muted">${v.brief ? 'posted ' + when(v.brief.at) : 'live'}</span>
      ${LEAD() ? '<button class="btn" data-act="briefNow">Post a fresh brief</button>' : ''}${v.command_channel_id ? `<button class="btn" data-act="openChannel" data-id="${v.command_channel_id}">Open #ai-command</button>` : ''}</div>
      <div class="brief-body">${md(v.brief_now)}</div></div>
    <div class="card"><b>Online now</b>${v.online.length ? `<ul class="who">${v.online.map(o => `<li><span class="av">${E(initials(o.name))}</span>${E(o.name)} <span class="muted small">${o.build ? (o.editing ? 'editing ' : 'in ') + E(o.build) : E(o.page || '')}</span></li>`).join('')}</ul>` : '<p class="note">Nobody else right now.</p>'}</div>
  </div>
  <h2>Board</h2><p class="small">Tasks and ideas from people and the crew. Flag something <b>blocked</b> and the Command crew picks it up in #ai-command.</p>
  <div class="row"><button class="btn primary" data-act="newTask">Add a task or idea</button></div>
  <div class="board">${cols.map(c => `<div class="col"><h4>${c.l} <span class="muted">${c.items.length}</span></h4>${c.items.slice(0, 40).map(t => `<div class="tcard ${t.kind}">
      <div class="small muted">${E(t.kind)}${t.department ? ' · ' + E(t.department) : ''}${t.created_by_crew ? ' · from ' + E(t.created_by_crew) : t.created_by ? ' · from ' + E(t.created_by) : ''}</div>
      <div><b>#${t.id}</b> ${E(t.title)}</div>${t.owner ? `<div class="small">Owner: ${E(t.owner)}</div>` : ''}
      <select data-task="${t.id}" aria-label="Status of task ${t.id}">${STATUS.map(([k, l]) => `<option value="${k}" ${k === t.status ? 'selected' : ''}>${l}</option>`).join('')}</select></div>`).join('') || '<p class="note">Nothing here.</p>'}</div>`).join('')}</div>
  <h2>Activity</h2>${v.activity.length ? `<ul class="feed">${v.activity.map(x => `<li class="${actIcon(x.actor_type)}"><span class="muted small">${when(x.at)}</span> ${E(x.text)}${x.link ? ` <a href="${E(x.link)}" data-go="${E(x.link.slice(1))}">open</a>` : ''}</li>`).join('')}</ul>` : empty('Nothing yet.')}`;
  $('#syncBody').querySelectorAll('[data-task]').forEach(sel => sel.onchange = async () => {
    try { await api('/api/tasks/' + sel.dataset.task, { method: 'PATCH', body: { status: sel.value } }); toast('Updated'); R.sync(); } catch (e) { toast(e.message, true); R.sync(); } });
});

async function crewList() { if (!C.crew) C.crew = (await api('/api/crew' + co())).crew; return C.crew; }

Object.assign(A, {
  async briefNow() { try { await api('/api/crew/brief' + co(), { method: 'POST' }); toast('Brief posted to #ai-command'); R.sync(); } catch (e) { toast(e.message, true); } },
  async newTask() {
    const crew = await crewList();
    const v = await dialog('Add to the board', `<label class="f">Title<input name="title" required minlength="3" maxlength="200"></label>
      <label class="f">Kind<select name="kind"><option value="task">Task</option><option value="idea">Idea</option><option value="decision">Decision</option><option value="blocker">Blocker</option></select></label>
      <label class="f">Crew owner (optional)<select name="owner_crew"><option value="">—</option>${crew.map(c => `<option value="${c.key}">${E(c.name)} · ${E(c.role)}</option>`).join('')}</select></label>
      <label class="f">Details<textarea name="detail" rows="3" maxlength="4000"></textarea></label>`, 'Add');
    if (!v) return;
    try { const r = await api('/api/tasks', { method: 'POST', body: { ...v, company_id: S.me.role === 'owner' ? S.company : null } });
      toast(r.similar.length ? `Added. Similar items already on the board: ${r.similar.map(s => '#' + s.task_id).join(', ')}` : 'Added', !!r.similar.length); R.sync(); }
    catch (e) { toast(e.message, true); }
  },
  openChannel(el) { C.channel = +el.dataset.id; C.thread = null; S.shell.show('channels'); },
});

// ------------------------------------------------------------------ Channels
function stopPoll() { if (C.timer) { clearInterval(C.timer); C.timer = null; } }
function postHtml(p, inThread) {
  const who = p.author_type === 'crew' ? `<span class="av crew">${E(initials(p.author))}</span><b>${E(p.author)}</b> <span class="chip info">${E(p.crew_role || 'crew')}</span>`
    : p.author_type === 'build' ? `<span class="av agent">${E(initials(p.author))}</span><b>${E(p.author)}</b> <span class="chip kind-agent">agent</span>`
    : `<span class="av">${E(initials(p.author))}</span><b>${E(p.author)}</b>`;
  const src = p.source !== 'kestrel' ? ` <span class="chip">via ${E(p.source)}</span>` : '';
  const text = md(p.text).replace(/@([A-Z][\w-]+)/g, '<span class="mention">@$1</span>').replace(/@\[([^\]]+)\]/g, '<span class="mention">@$1</span>');
  return `<div class="post ${p.brief ? 'brief' : ''} ${p.routing ? 'routing' : ''}" data-pid="${p.id}"><div class="ph">${who}${src}<span class="muted small">${when(p.at)}</span></div>
    <div class="pb">${text}</div>${!inThread ? `<div class="pf"><a href="#" data-act="openThread" data-id="${p.id}">${p.replies ? p.replies + ' repl' + (p.replies > 1 ? 'ies' : 'y') : 'Reply'}</a></div>` : ''}</div>`;
}
function composer(id, ph) {
  return `<form class="composer" data-form="${id}"><div class="mention-pop" hidden></div><textarea rows="2" maxlength="8000" placeholder="${E(ph)}"></textarea><button class="btn primary">Send</button></form>`;
}
R.channels = () => guard($('#chBody'), async () => {
  stopPoll();
  if (lastCo !== S.company) { lastCo = S.company; C.channel = null; C.thread = null; C.crew = null; }
  const d = await api('/api/channels' + co());
  const chs = d.channels;
  if (!C.channel || !chs.some(c => c.id === C.channel)) C.channel = (chs.find(c => c.kind === 'command') || chs[0] || {}).id || null;
  const groups = [['command', 'Command'], ['project', 'Projects'], ['department', 'Departments'], ['crew', 'Crew']];
  $('#chBody').innerHTML = `<div class="chan">
    <aside class="chan-side"><div class="row"><b>Channels</b><span class="spacer"></span><button class="btn" data-act="newChannel" aria-label="New channel">+ New</button></div>
      ${groups.map(([k, l]) => { const xs = chs.filter(c => c.kind === k); return xs.length ? `<div class="chan-grp">${l}</div>` + xs.map(c => `<a href="#" class="${c.id === C.channel ? 'on' : ''}" data-act="pickChannel" data-id="${c.id}"># ${E(c.name)}${c.slack ? ' <span class="br">S</span>' : ''}${c.teams ? ' <span class="br">T</span>' : ''}</a>`).join('') : ''; }).join('')}
      ${chs.length ? '' : '<p class="note">No channels yet.</p>'}</aside>
    <div class="chan-main" id="chMain"></div><aside class="chan-thread" id="chThread" hidden></aside></div>`;
  if (C.channel) await drawChannel(chs.find(c => c.id === C.channel));
});
async function drawChannel(ch) {
  const main = $('#chMain');
  const crew = await crewList();
  const r = await api(`/api/channels/${ch.id}/posts`);
  C.latest = r.latest;
  C.mention = (await api(`/api/channels/${ch.id}/mentionable`)).items;
  main.innerHTML = `<div class="chan-head"><div><h2># ${E(ch.name)}</h2><p class="small muted">${E(ch.topic || '')}${ch.department ? ' · ' + E(ch.department) : ''}</p></div><span class="spacer"></span>
      <span class="chip info" title="${E((ch.crew || []).map(k => (crew.find(x => x.key === k) || {}).name || k).join(', '))}">${(ch.crew || []).length} crew</span>
      ${ch.slack ? '<span class="chip ok">Slack</span>' : ''}${ch.teams ? '<span class="chip ok">Teams</span>' : ''}
      <button class="btn" data-act="channelInfo" data-id="${ch.id}">${ch.can_manage ? 'Settings' : 'About'}</button></div>
    <div class="posts" id="chPosts">${r.posts.map(p => postHtml(p)).join('') || `<div class="eng-intro"><h2>Start the conversation</h2><p>Mention a crew member with @Name (try @Conductor, @Tutor or @Intake), or one of your agents with @[Agent name]. ${ch.auto_route ? 'Messages without a mention are routed by the Conductor.' : ''}</p></div>`}</div>
    ${composer('post', `Message #${ch.name} — @ to mention the crew or an agent`)}`;
  wireComposer(main.querySelector('[data-form=post]'), async text => {
    await api(`/api/channels/${ch.id}/posts`, { method: 'POST', body: { text } }); await poll(ch.id); });
  const box = $('#chPosts'); box.scrollTop = box.scrollHeight;
  if (C.thread) openThread(C.thread);
  C.timer = setInterval(() => { if (S.page !== 'channels') return stopPoll(); poll(ch.id); }, 3500);
}
async function poll(chId) {
  const box = $('#chPosts'); if (!box || !box.isConnected) return stopPoll();
  try {
    const r = await api(`/api/channels/${chId}/posts?limit=200`);
    if (r.latest !== C.latest) {
      const near = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
      box.innerHTML = r.posts.map(p => postHtml(p)).join(''); C.latest = r.latest;
      if (near) box.scrollTop = box.scrollHeight;
      if (C.thread) refreshThread();
    }
  } catch (_) { /* next tick */ }
}
async function openThread(id) {
  C.thread = id; const t = $('#chThread'); t.hidden = false;
  t.innerHTML = `<div class="row"><b>Thread</b><span class="spacer"></span><button class="ink-tool" data-act="closeThread" aria-label="Close thread">✕</button></div><div class="posts" id="thPosts"></div>${composer('reply', 'Reply in thread…')}`;
  wireComposer(t.querySelector('[data-form=reply]'), async text => {
    await api(`/api/channels/${C.channel}/posts`, { method: 'POST', body: { text, thread_id: C.thread } }); await refreshThread(); });
  await refreshThread();
}
async function refreshThread() {
  const box = $('#thPosts'); if (!box) return;
  const r = await api(`/api/channels/${C.channel}/posts?thread=${C.thread}`);
  box.innerHTML = r.posts.map(p => postHtml(p, true)).join(''); box.scrollTop = box.scrollHeight;
}
function wireComposer(form, send) {
  const ta = form.querySelector('textarea'), pop = form.querySelector('.mention-pop');
  let sel = 0, items = [];
  const close = () => { pop.hidden = true; items = []; };
  const pick = i => { const it = items[i]; if (!it) return; const pos = ta.selectionStart; const before = ta.value.slice(0, pos).replace(/@[\w[ -]*$/, '');
    ta.value = before + it.insert + ' ' + ta.value.slice(pos); ta.focus(); close(); };
  ta.addEventListener('input', () => {
    const m = ta.value.slice(0, ta.selectionStart).match(/@([\w[ -]{0,30})$/);
    if (!m) return close();
    const q = m[1].replace('[', '').toLowerCase();
    items = C.mention.filter(x => x.label.toLowerCase().startsWith(q) || x.label.toLowerCase().includes(' ' + q)).slice(0, 8);
    if (!items.length) return close();
    sel = 0; pop.hidden = false;
    pop.innerHTML = items.map((x, i) => `<a href="#" data-i="${i}" class="${i === 0 ? 'on' : ''}"><b>${E(x.label)}</b> <span class="muted small">${E(x.hint)}</span></a>`).join('');
  });
  pop.addEventListener('mousedown', e => { const a = e.target.closest('[data-i]'); if (a) { e.preventDefault(); pick(+a.dataset.i); } });
  ta.addEventListener('keydown', e => {
    if (!pop.hidden && ['ArrowDown', 'ArrowUp', 'Enter', 'Tab', 'Escape'].includes(e.key)) {
      e.preventDefault();
      if (e.key === 'Escape') return close();
      if (e.key === 'Enter' || e.key === 'Tab') return pick(sel);
      sel = (sel + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      pop.querySelectorAll('a').forEach((a, i) => a.classList.toggle('on', i === sel)); return;
    }
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  form.onsubmit = async e => { e.preventDefault(); const text = ta.value.trim(); if (!text) return; ta.value = ''; close();
    try { await send(text); } catch (er) { ta.value = text; toast(er.message, true); } };
}
Object.assign(A, {
  async pickChannel(el) { C.channel = +el.dataset.id; C.thread = null; R.channels(); },
  openThread(el) { openThread(+el.dataset.id); },
  closeThread() { C.thread = null; $('#chThread').hidden = true; },
  async newChannel() {
    const crew = await crewList();
    const depts = window.K.deptsOf(S.company || (S.me.company && S.me.company.id));
    const v = await dialog('New channel', `<label class="f">Name<input name="name" required pattern="[a-zA-Z0-9][a-zA-Z0-9 -]{1,78}" placeholder="returns-agent"></label>
      <label class="f">Topic<input name="topic" maxlength="300"></label>
      <label class="f">Kind<select name="kind"><option value="project">Project</option><option value="department">Department</option><option value="crew">Crew room</option></select></label>
      <label class="f">Department (optional)<select name="department_id"><option value="">—</option>${depts.map(d => `<option value="${d.id}">${E(d.name)}</option>`).join('')}</select></label>
      <fieldset class="checks"><legend class="small">Crew in this channel</legend>${crew.map(c => `<label><input type="checkbox" name="crew_${c.key}" ${['conductor', 'tutor', 'intake'].includes(c.key) ? 'checked' : ''}> ${E(c.name)} <span class="muted small">${E(c.role)}</span></label>`).join('')}</fieldset>`, 'Create');
    if (!v) return;
    const body = { name: v.name, topic: v.topic, kind: v.kind, department_id: +v.department_id || null, crew: crew.filter(c => v['crew_' + c.key]).map(c => c.key),
      company_id: S.me.role === 'owner' ? S.company : null };
    try { const r = await api('/api/channels', { method: 'POST', body }); C.channel = r.id; R.channels(); } catch (e) { toast(e.message, true); }
  },
  async channelInfo(el) {
    const d = await api('/api/channels' + co()); const ch = d.channels.find(c => c.id === +el.dataset.id); const crew = await crewList();
    if (!ch.can_manage) { dialog('#' + ch.name, `<p>${E(ch.topic)}</p><p class="small">Crew here: ${(ch.crew || []).map(k => E((crew.find(c => c.key === k) || {}).name || k)).join(', ') || 'none'}.</p>
      <p class="small">${ch.slack ? 'Mirrored with a Slack channel. ' : ''}${ch.teams ? 'Mirrored with a Teams conversation.' : ''}</p>`, 'Close'); return; }
    const v = await dialog('#' + ch.name + ' settings', `<label class="f">Topic<input name="topic" maxlength="300" value="${E(ch.topic)}"></label>
      <label class="cb"><input type="checkbox" name="auto_route" ${ch.auto_route ? 'checked' : ''}> Conductor routes messages that don't mention anyone</label>
      <fieldset class="checks"><legend class="small">Crew in this channel</legend>${crew.map(c => `<label><input type="checkbox" name="crew_${c.key}" ${(ch.crew || []).includes(c.key) ? 'checked' : ''}> ${E(c.name)} <span class="muted small">${E(c.role)}</span></label>`).join('')}</fieldset>
      <h4>Bridge to Slack and Teams</h4><p class="small">Messages flow both ways: people can talk in Slack, Teams or here, and the crew answers everywhere. Easiest: in the Slack channel or Teams conversation, mention @Kestrel and type <span class="mono">link ${E(ch.name)}</span>. Or paste the ids:</p>
      <label class="f">Slack channel id<input name="slack_channel_id" value="${E(ch.slack_channel_id)}" placeholder="C0123ABCD"></label>
      <label class="f">Teams conversation id<input name="teams_conversation_id" value="${E(ch.teams_conversation_id)}" placeholder="19:…@thread.tacv2"></label>
      ${ch.kind !== 'command' ? '<label class="cb"><input type="checkbox" name="archived"> Archive this channel</label>' : ''}`, 'Save');
    if (!v) return;
    try { await api('/api/channels/' + ch.id, { method: 'PATCH', body: { topic: v.topic, auto_route: !!v.auto_route, crew: crew.filter(c => v['crew_' + c.key]).map(c => c.key),
      slack_channel_id: v.slack_channel_id, teams_conversation_id: v.teams_conversation_id, archived: !!v.archived } }); toast('Saved'); if (v.archived) C.channel = null; R.channels(); }
    catch (e) { toast(e.message, true); }
  },
});

// ------------------------------------------------------------------ Academy
R.academy = () => guard($('#acBody'), async () => {
  const [o, team] = await Promise.all([api('/api/academy'), LEAD() || S.me.role === 'analyst' ? api('/api/academy/team').catch(() => null) : null]);
  const done = o.tracks.reduce((s, t) => s + t.passed, 0), total = o.tracks.reduce((s, t) => s + t.total, 0);
  $('#acBody').innerHTML = `<div class="kpis">${kpi(done + ' / ' + total, 'Lessons passed')}${kpi(o.certificates, 'Certificates')}${kpi(o.tracks.filter(t => t.recommended).length, 'Tracks for your role')}</div>
  ${o.next ? `<div class="card next"><div><span class="muted small">Your next step</span><h3>${E(o.next.title)}</h3><p class="small">${E(o.next.track)}</p></div><span class="spacer"></span>
    <button class="btn primary" data-act="openLesson" data-id="${o.next.id}">Start</button><button class="btn" data-act="askTutor">Ask the Tutor</button></div>`
    : '<div class="card next"><h3>You have finished every lesson for your role.</h3><p class="small">Help a teammate start: share #ai-rollout, or ask the Coach who is just beginning.</p></div>'}
  ${o.tracks.map(t => `<h2>${E(t.title)} <span class="muted small">${E(t.audience)}${t.recommended ? ' · for you' : ''}</span></h2><p class="small">${E(t.summary)}</p>
    <div class="levels">${t.levels.map(l => `<span class="chip ${l.certified ? 'ok' : ''}">Level ${l.level}${l.certified ? ' · certified' : ''}</span>`).join(' ')}</div>
    <div class="cards">${t.lessons.map(x => `<a href="#" class="bcard lesson ${x.status}" data-act="openLesson" data-id="${x.id}"><h4>${E(x.title)}</h4>
      <p class="small muted">Level ${x.level} · ${x.minutes} min${x.hands_on ? ' · hands-on' : ''}</p>
      <p class="small"><span class="chip ${x.status === 'passed' ? 'ok' : x.status === 'started' ? 'warn' : ''}">${x.status === 'new' ? 'not started' : E(x.status)}</span>${x.score != null && x.status !== 'passed' && x.score > 0 ? ` best ${Math.round(x.score * 100)}%` : ''}</p></a>`).join('')}</div>`).join('')}
  ${team ? `<h2>Your teams</h2><div class="tw"><table><tr><th>Department</th><th class="n">People</th><th class="n">Learning</th><th class="n">Lessons passed</th><th class="n">Certificates</th><th>Not started yet</th></tr>
    ${team.departments.map(d => `<tr${dr('department', d.department_id)}><td>${E(d.department)}</td><td class="n">${d.people}</td><td class="n">${d.learner_pct}%</td><td class="n">${d.lessons_passed}</td><td class="n">${d.certificates}</td><td class="small">${d.not_started ? E(d.not_started.slice(0, 6).join(', ')) + (d.not_started.length > 6 ? ` +${d.not_started.length - 6}` : '') : '—'}</td></tr>`).join('')}</table></div>
    <p class="note">Shown so you can offer help, not to rank anyone. The Coach recognises people who finish in their team's channel.</p>` : ''}`;
});
async function drawLesson(id) {
  const l = await api('/api/academy/lessons/' + id);
  $('#acBody').innerHTML = `<p><a href="#" data-act="backAcademy">← Academy</a> · <span class="muted small">${E(l.track)} · level ${l.level} · ${l.minutes} min</span></p>
  <h2>${E(l.title)} ${l.status === 'passed' ? '<span class="chip ok">passed</span>' : ''}</h2><div class="lesson-body">${md(l.body)}</div>
  ${l.hands_on ? `<div class="card hands"><b>Hands-on</b> <span class="chip ${l.hands_on_done ? 'ok' : 'warn'}">${l.hands_on_done ? 'done' : 'not yet'}</span><p class="small">${E(l.hands_on)}</p></div>` : ''}
  <h3>Check your understanding</h3><form id="quiz">${l.quiz.map((q, i) => `<fieldset class="q"><legend>${i + 1}. ${E(q.q)}</legend>${q.options.map((o, j) => `<label><input type="radio" name="q${i}" value="${j}" required> ${E(o)}</label>`).join('')}<div class="why" id="why${i}"></div></fieldset>`).join('')}
    <div class="row"><button class="btn primary">Submit</button><button class="btn" type="button" data-act="askTutor">Ask the Tutor</button></div></form><div id="quizOut"></div>`;
  $('#quiz').onsubmit = async e => { e.preventDefault();
    const answers = l.quiz.map((_, i) => +new FormData(e.target).get('q' + i));
    try { const r = await api(`/api/academy/lessons/${id}/submit`, { method: 'POST', body: { answers } });
      r.results.forEach((x, i) => { $('#why' + i).innerHTML = `<span class="chip ${x.correct ? 'ok' : 'bad'}">${x.correct ? 'right' : 'not quite'}</span> ${E(x.why)}`; });
      $('#quizOut').innerHTML = r.passed ? `<div class="card ok-card"><b>Passed — ${Math.round(r.score * 100)}%.</b>${r.certificate ? ` 🎓 You earned <b>${E(r.certificate.track)} · level ${r.certificate.level}</b>. The Coach will say so in your team's channel.` : ''} <a href="#" data-act="backAcademy">Next lesson →</a></div>`
        : `<div class="card"><b>${Math.round(r.score * 100)}%.</b> ${E(r.feedback)}</div>`; }
    catch (er) { toast(er.message, true); } };
}
Object.assign(A, {
  openLesson(el) { drawLesson(el.dataset.id); window.scrollTo(0, 0); },
  backAcademy() { R.academy(); },
  askTutor() { window.K.openTutor(); },
});
})();
