/* Kestrel Studio: AI engine chat, library, drag-and-drop builder, runs, knowledge, swarm, integrations.
   Uses the shared helpers app.js exposes on window.K. Strict CSP: no inline handlers anywhere. */
(function () {
'use strict';
const { R, A, S, api, E, $, toast, dialog, guard, money, tok, when, empty, dr } = window.K;
const ST = { catalog: null, chat: null, build: null, graph: null, sel: null, selEdge: null, tab: 'canvas', kbs: null, builds: null, vault: null };
const ADMIN = () => ['owner', 'company_admin'].includes(S.me.role);
const SYS_COLOR = { senses: 'var(--c5)', brain: 'var(--c1)', memory: 'var(--c6)', hands: 'var(--c4)', nerve: 'var(--c7)', immune: 'var(--c2)' };

async function catalog(force) { if (!ST.catalog || force) ST.catalog = await api('/api/studio/catalog'); return ST.catalog; }
const modelOptions = (sel, allowDefault = true) => (allowDefault ? `<option value="">Default (${E(ST.catalog.default_model)})</option>` : '') +
  ST.catalog.models.map(m => `<option value="${E(m.model)}" ${m.model === sel ? 'selected' : ''}>${E(m.model)} · ${E(m.provider)} · ${E(m.tier)}</option>`).join('');
const kindChip = k => `<span class="chip kind-${E(k)}">${E(k)}</span>`;

// ------------------------------------------------------------------ tiny, safe markdown
function md(src) {
  let s = E(src || '');
  const blocks = [];
  s = s.replace(/```[a-z-]*\n?([\s\S]*?)```/g, (_, c) => { blocks.push(`<pre class="code">${c}</pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
    .replace(/(^|[\s(])\*([^*\n]+)\*/g, '$1<i>$2</i>')
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/^#{1,3} (.+)$/gm, '<b>$1</b>')
    .replace(/^[ \t]*[-•] (.+)(\n|$)/gm, '<span class="li">$1</span>')
    .replace(/\n/g, '<br>');
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
}

window.K.md = md;
window.K.openTutor = () => { ST.newMode = 'tutor'; ST.chat = null; ST.fresh = true; S.shell.show('engine'); };
window.K.studioState = ST;

async function pollRun(id, onTick) {
  for (let i = 0; i < 600; i++) {
    const r = await api('/api/runs/' + id);
    if (onTick) onTick(r);
    if (r.status !== 'running') return r;
    await new Promise(res => setTimeout(res, i < 20 ? 400 : 1200));
  }
  throw new Error('Run is taking too long; check Runs later');
}

function traceHtml(r) {
  const steps = r.steps || [];
  return `<div class="row small muted">${E(r.status)} · ${tok(r.tokens)} tokens · ${money(r.cost)} · ${when(r.started_at)} · ${E(r.trigger)}</div>
  ${r.error ? `<p class="err">${E(r.error)}</p>` : ''}
  ${r.output ? `<h4>Answer</h4><div class="answer">${md(r.output)}</div>` : ''}
  <h4>Trace</h4>${steps.length ? `<ol class="trace">${steps.map(s => `<li style="margin-left:${(s.depth || 0) * 18}px"><b>${E(s.label)}</b> <span class="muted small">${E(s.type)}${s.model ? ' · ' + E(s.model) : ''}${s.tool ? ' · tool ' + E(s.tool) : ''}${s.ms != null ? ' · ' + s.ms + ' ms' : ''}</span>
    ${s.arguments ? `<div class="mono small">${E(s.arguments)}</div>` : ''}${s.output ? `<details><summary>output</summary><div class="small pre">${E(s.output)}</div></details>` : ''}${String(s.output || '').match(/\[screenshot: (\/api\/desktop\/shots\/[\w.]+)\]/) ? `<img class="run-shot" src="${E(String(s.output).match(/\[screenshot: (\/api\/desktop\/shots\/[\w.]+)\]/)[1])}" alt="Screenshot" loading="lazy">` : ''}</li>`).join('')}</ol>` : empty('No steps recorded.')}`;
}

window.K.engine = {
  newChat: mode => { ST.chat = null; ST.fresh = true; ST.newMode = mode || 'build'; if (S.page === 'engine') R.engine(); else S.shell.show('engine'); },
  openChat: id => { ST.chat = +id; ST.fresh = false; if (S.page === 'engine') R.engine(); else S.shell.show('engine'); },
  current: () => ST.chat,
};
window.K.studioAPI = { ST, catalog, saveGraph: (...a) => saveGraph(...a), showErrors: (...a) => showErrors(...a), modelOptions: (...a) => modelOptions(...a), pollRun, traceHtml, md };

// ================================================================== AI engine (chat home)
let engineSeq = 0;
R.engine = () => guard($('#engineBody'), async () => {
  const seq = ++engineSeq;
  await catalog();
  const chats = await api('/api/chats');
  if (seq !== engineSeq) return;
  if (!ST.chat && !ST.fresh && chats[0]) ST.chat = chats[0].id;
  if (window.K.onChats) window.K.onChats(chats, ST.chat);
  $('#engineBody').innerHTML = `<div class="engine">
    <aside class="eng-side"><button class="btn primary" data-act="newChat">New chat</button>
      <div class="eng-list">${chats.map(c => `<a href="#" class="${c.id === ST.chat ? 'on' : ''}" data-act="openChat" data-id="${c.id}"><span>${E(c.title)}</span><small>${E(c.mode)} · ${when(c.updated_at)}</small></a>`).join('') || '<p class="note">No chats yet.</p>'}</div></aside>
    <div class="eng-main" id="engMain"></div></div>`;
  await drawChat();
});

async function drawChat() {
  const main = $('#engMain'); if (!main) return;
  const c = ST.chat ? await api('/api/chats/' + ST.chat).catch(() => null) : null;
  const mode = c ? c.mode : (ST.newMode || 'build');
  const builds = ST.builds || (ST.builds = await api('/api/builds'));
  if (!main.isConnected) return;
  const picker = mode === 'agent' ? `<select id="engAgent" class="cmp-sel" aria-label="Agent"><option value="">Pick an agent…</option>${builds.filter(b => b.kind !== 'app').map(b => `<option value="${b.id}" ${c && c.build_id === b.id ? 'selected' : ''}>${E(b.name)}</option>`).join('')}</select>`
    : `<select id="engModel" class="cmp-sel" aria-label="Model">${modelOptions(c ? c.model : '')}</select>`;
  const MODE = { build: 'Build', chat: 'Chat', agent: 'Agent', tutor: 'Tutor' }[mode];
  main.innerHTML = `<div class="eng-head"><div class="seg" id="engMode">${[['build', 'Build'], ['chat', 'Chat'], ['agent', 'Talk to an agent'], ['tutor', 'Tutor']].map(([k, l]) => `<button class="${k === mode ? 'on' : ''}" data-mode="${k}">${l}</button>`).join('')}</div>
      <span class="eng-title">${c ? E(c.title) : ''}</span>${c ? '<button class="cmp-ico" data-act="delChat" title="Delete this chat" aria-label="Delete this chat"><svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4.5h6V7M6.5 7l1 13h9l1-13"/></svg></button>' : ''}</div>
    <div class="eng-msgs${c && c.messages.length ? '' : ' empty'}" id="engMsgs">${c && c.messages.length ? c.messages.map(msgHtml).join('') : intro(mode)}</div>
    <form id="engForm" class="composer"><div class="att-row" id="engAtt" hidden></div>
      <textarea id="engIn" rows="1" placeholder="${mode === 'build' ? 'Describe a job you want AI to do…' : mode === 'agent' ? 'Message the agent…' : mode === 'tutor' ? 'Ask the Tutor…' : 'How can I help you today?'}" aria-label="Message"></textarea>
      <div class="cmp-row"><button type="button" class="cmp-ico" id="engPlus" title="Add files: upload, from Files, a link, Google Drive, OneDrive, Dropbox or Box" aria-label="Add files"><svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg></button><span class="cmp-mode" title="Start a different kind of chat from New chat">${MODE}</span>${picker}<span class="cmp-sp"></span>
        <span class="cmp-rec" id="engRec" hidden><i></i>Listening…</span>
        <button type="button" class="cmp-ico" id="engMic" title="Talk instead of typing" aria-label="Voice input"><svg viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/></svg></button>
        <button type="submit" class="cmp-send" title="Send (Enter)" aria-label="Send"><svg viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button></div>
    </form>`;
  $('#engMode').querySelectorAll('button').forEach(b => b.onclick = async () => { ST.newMode = b.dataset.mode; ST.chat = null; ST.fresh = true; await drawChat(); });
  $('#engForm').onsubmit = e => { e.preventDefault(); send(); };
  const inp = $('#engIn'), grow = () => { inp.style.height = 'auto'; inp.style.height = Math.min(240, inp.scrollHeight) + 'px'; };
  inp.oninput = grow; inp.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } };
  $('#engMic').onclick = () => voice();
  $('#engPlus').onclick = e => { e.stopPropagation(); K.files.menu($('#engPlus'), list => K.files.attach(list)); };
  const fm = $('#engForm');
  fm.ondragover = e => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); fm.classList.add('over'); } };
  fm.ondragleave = () => fm.classList.remove('over');
  fm.ondrop = async e => { if (!e.dataTransfer.files.length) return; e.preventDefault(); fm.classList.remove('over'); K.files.attach(await K.files.upload(e.dataTransfer.files)); };
  inp.onpaste = async e => { const fs = [...(e.clipboardData || {}).files || []]; if (fs.length) { e.preventDefault(); K.files.attach(await K.files.upload(fs)); } };
  K.files.redraw();
  if (!('ontouchstart' in window)) inp.focus();
  const ms = $('#engMsgs'); ms.scrollTop = ms.scrollHeight;
  ms.querySelectorAll('[data-run]').forEach(el => fillRun(el));
}
function intro(mode) {
  if (mode === 'build') return `<div class="eng-intro"><h2>What should we build?</h2><p>Tell Architect the job, in your own words. It suggests an agent, a workflow or an app, drafts it, and Echo warns you if something like it already exists.</p>
    <div class="chips">${['An agent that answers HR policy questions from our handbook', 'Every morning, summarise yesterday\'s fuel sales and post them to Teams', 'An app where drivers log deliveries and get a short-load warning', 'Triage support emails into billing, technical and other'].map(t => `<button class="btn ex" data-act="example" data-t="${E(t)}">${E(t)}</button>`).join('')}</div></div>`;
  if (mode === 'tutor') return `<div class="eng-intro"><h2>Learn with the Tutor</h2><p>Ask how to do something with AI, whether something is allowed, or what to learn next. The Tutor knows your role and where you are in the Academy.</p>
    <div class="chips">${['How do I write a good prompt?', 'Is it OK to paste customer emails?', 'What should my team try first?'].map(x => `<button class="btn ex" data-act="example" data-t="${E(x)}">${E(x)}</button>`).join('')}</div></div>`;
  if (mode === 'agent') return '<div class="eng-intro"><h2>Talk to an agent</h2><p>Pick one of your company\'s agents below. Every message is a metered run you can inspect in Runs.</p></div>';
  return '<div class="eng-intro"><h2>Chat with any model</h2><p>Pick a model below. Usage counts against your department\'s budget and follows your company\'s policy.</p></div>';
}
function msgHtml(m) {
  const meta = m.meta || {};
  if (m.role === 'user') return `<div class="msg u">${(m.meta && m.meta.files || []).length ? `<div class="att-row">${m.meta.files.map(f => `<a class="att" href="#files" data-go="files" title="Open Files">${f.kind === 'table' ? '▦' : '▤'} ${E(f.name)}</a>`).join('')}</div>` : ''}${md(m.content)}</div>`;
  let extra = '';
  if (meta.echo) extra += `<div class="echo"><b>Echo</b> ${md(meta.echo.replace(/^Echo: /, ''))}<div class="dups">${meta.duplicates.map(d => `<div class="dup"><span>${kindChip(d.kind)} <b>${E(d.name)}</b> <span class="muted small">${E(d.owner)} · ${Math.round(d.score * 100)}% similar · ${d.runs} runs${d.shared.length ? ' · shares: ' + E(d.shared.join(', ')) : ''}</span></span>
      <span><button class="btn" data-go="studio" data-build="${d.id}">Open</button> <button class="btn" data-act="forkBuild" data-id="${d.id}">Fork</button></span></div>`).join('')}</div></div>`;
  if (meta.spec) extra += `<div class="spec">${kindChip(meta.spec.kind)} <b>${E(meta.spec.name)}</b><p>${E(meta.spec.description)}</p>${meta.spec.tools && meta.spec.tools.length ? `<p class="small muted">Tools: ${meta.spec.tools.map(E).join(', ')}</p>` : ''}
    <button class="btn primary" data-act="createSpec" data-spec='${E(JSON.stringify(meta.spec))}' data-dup="${meta.duplicates ? 1 : 0}">${meta.duplicates ? 'Mine is different: create it' : 'Create draft'}</button></div>`;
  const body = meta.run_id ? `<div data-run="${meta.run_id}">${md(m.content)}</div>` : md(m.content);
  return `<div class="msg a"><div class="who">${meta.build ? E(meta.build) : 'Kestrel'} <span class="muted small">${E(m.model || '')}${m.cost ? ' · ' + money(m.cost) : ''}</span></div>${body}${extra}</div>`;
}
async function fillRun(el) {
  try { const r = await pollRun(+el.dataset.run); el.innerHTML = r.status === 'ok' ? md(r.output) : `<span class="err">${E(r.error || r.status)}</span>`; el.insertAdjacentHTML('beforeend', ` <a href="#" class="small" data-act="showRun" data-id="${r.id}">trace</a>`); }
  catch (e) { el.innerHTML = `<span class="err">${E(e.message)}</span>`; }
}
/* Voice: dictation in the page where the browser can do it (Chrome, Safari); otherwise record and transcribe on the
   server (Settings › Voice). Click the microphone again, or press Send, to stop. */
const VOICE = { rec: null, media: null };
function voiceUi(on, label) {
  const b = $('#engMic'), r = $('#engRec'); if (b) b.classList.toggle('live', on); if (r) { r.hidden = !on; if (label) r.lastChild.textContent = label; }
}
function stopVoice() { if (VOICE.rec) { try { VOICE.rec.stop(); } catch (_) { /* already */ } } if (VOICE.media && VOICE.media.state === 'recording') VOICE.media.stop(); }
async function voice() {
  if (VOICE.rec || (VOICE.media && VOICE.media.state === 'recording')) return stopVoice();
  const box = $('#engIn'), SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const inApp = window.K.desktop && window.K.desktop.app;
  if (SR && !inApp) {
    const rec = new SR(); VOICE.rec = rec; rec.continuous = true; rec.interimResults = true; rec.lang = navigator.language || 'en-US';
    const base = box.value ? box.value.replace(/\s*$/, ' ') : '';
    rec.onresult = e => { let t = ''; for (let i = 0; i < e.results.length; i++) t += e.results[i][0].transcript; box.value = base + t; box.dispatchEvent(new Event('input')); };
    rec.onerror = e => { if (e.error === 'network' || e.error === 'service-not-allowed') { VOICE.rec = null; voiceUi(false); recordVoice(); return; } if (e.error === 'not-allowed') toast('Allow the microphone for this site in your browser to talk instead of typing.', true); else if (e.error !== 'no-speech' && e.error !== 'aborted') toast('Voice: ' + e.error, true); };
    rec.onend = () => { VOICE.rec = null; voiceUi(false); box.focus(); };
    voiceUi(true, 'Listening…'); rec.start(); return;
  }
  recordVoice();
}
async function recordVoice() {
  const box = $('#engIn');
  try { const st = await api('/api/voice/status'); if (!st.server) return toast('Voice needs a speech-to-text service. An owner can set one under Settings › Voice (an OpenAI key works, or a local Whisper server).', true); } catch (_) { /* try anyway */ }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (e) { return toast('Kestrel could not use the microphone. Allow it for Kestrel in System Settings › Privacy & Security › Microphone.', true); }
  const type = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm'].find(t => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || '';
  const mr = new MediaRecorder(stream, type ? { mimeType: type } : {}); VOICE.media = mr; const parts = [];
  mr.ondataavailable = e => { if (e.data.size) parts.push(e.data); };
  mr.onstop = async () => {
    stream.getTracks().forEach(t => t.stop()); voiceUi(true, 'Writing it down…');
    const blob = new Blob(parts, { type: mr.mimeType || 'audio/webm' }), fd = new FormData();
    fd.append('audio', blob, 'voice.' + ((mr.mimeType || '').includes('mp4') ? 'm4a' : 'webm'));
    try {
      const h = { 'x-csrf-token': S.me.csrf }; if (S.me.role === 'owner' && S.company) h['x-kestrel-company'] = String(S.company);
      const r = await fetch('/api/voice/transcribe', { method: 'POST', body: fd, credentials: 'same-origin', headers: h });
      const v = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(v.detail || r.status);
      if (v.text) { box.value = (box.value ? box.value.replace(/\s*$/, ' ') : '') + v.text; box.dispatchEvent(new Event('input')); }
    } catch (e) { toast('Voice: ' + e.message, true); }
    VOICE.media = null; voiceUi(false); box.focus();
  };
  mr.start(); voiceUi(true, 'Recording… click the microphone to stop');
  setTimeout(() => { if (mr.state === 'recording') mr.stop(); }, 120000);
}
async function send() {
  stopVoice();
  const box = $('#engIn'); let text = box.value.trim(); const files = K.files.attached();
  if (!text && files.length) text = 'Please look at the attached file' + (files.length > 1 ? 's.' : '.');
  if (!text) return;
  const mode = (document.querySelector('#engMode .on') || {}).dataset?.mode || 'build';
  const model = $('#engModel') ? $('#engModel').value : '';
  if (mode === 'agent' && !(($('#engAgent') || {}).value)) return toast('Pick an agent first', true);
  box.value = ''; box.style.height = 'auto'; box.disabled = true;
  try {
    if (!ST.chat) { const c = await api('/api/chats', { method: 'POST', body: { mode, model, build_id: mode === 'agent' ? +$('#engAgent').value : null } }); ST.chat = c.id; }
    const ms = $('#engMsgs'); if (ms.querySelector('.eng-intro')) ms.innerHTML = '';
    ms.insertAdjacentHTML('beforeend', `<div class="msg u">${md(text)}</div><div class="msg a thinking">${mode === 'build' ? 'Architect is thinking…' : 'Thinking…'}</div>`); ms.scrollTop = ms.scrollHeight;
    await api(`/api/chats/${ST.chat}/messages`, { method: 'POST', body: { content: text, model, mode, files } });
    K.files.clear();
    await R.engine();
  } catch (e) { toast(e.message, true); } finally { const b = $('#engIn'); if (b) { b.disabled = false; b.focus(); } }
}
Object.assign(A, {
  newChat: async () => { ST.chat = null; ST.fresh = true; await R.engine(); },
  openChat: async el => { ST.chat = +el.dataset.id; ST.fresh = false; await R.engine(); },
  async delChat() { if (!await dialog('Delete chat', '<p>This conversation is deleted for good.</p>', 'Delete')) return; await api('/api/chats/' + ST.chat, { method: 'DELETE' }); ST.chat = null; R.engine(); },
  example: el => { const t = $('#engIn'); t.value = el.dataset.t; t.dispatchEvent(new Event('input')); t.focus(); },
  async createSpec(el) {
    const spec = JSON.parse(el.dataset.spec); let body = { spec };
    if (el.dataset.dup === '1') { const v = await deviationDialog(); if (!v) return; body = { spec, confirm_duplicate: true, deviation_note: v }; }
    el.disabled = true;
    try { const b = await createWithEcho('/api/builds/from_spec', body); if (b) { S.build = b.id; ST.builds = null; S.shell.show('studio'); toast('Draft created'); } } finally { el.disabled = false; }
  },
  async forkBuild(el) {
    const v = await dialog('Fork', `<label class="f">Name for your copy<input name="name" placeholder="Leave blank for “… (fork)”"></label><label class="f">How yours will differ (optional)<textarea name="deviation_note" rows="3"></textarea></label>`, 'Fork');
    if (!v) return; const b = await api(`/api/builds/${el.dataset.id}/fork`, { method: 'POST', body: v }); S.build = b.id; ST.builds = null; S.shell.show('studio');
  },
  async showRun(el) { const r = await api('/api/runs/' + el.dataset.id); dialog('Run ' + r.id, `<div class="trace-dlg">${traceHtml(r)}</div>`, 'Close'); },
});
async function deviationDialog(dups) {
  const list = (dups || []).map(d => `<div class="dup"><span>${kindChip(d.kind)} <b>${E(d.name)}</b> <span class="muted small">${E(d.owner)} · ${Math.round(d.score * 100)}% similar</span></span></div>`).join('');
  const v = await dialog('Echo: this may already exist', `${list ? `<div class="dups">${list}</div>` : ''}<p>Reuse or fork one of these from the Library, or say what's different about yours (users, data, channel, rules). The note is saved on your build so the next person sees why both exist.</p><label class="f">How yours differs<textarea name="note" rows="4" required minlength="8"></textarea></label>`, 'Create anyway');
  if (!v) return null;
  if (v.note.trim().length < 8) { toast('Write a sentence about the difference', true); return null; }
  return v.note.trim();
}
async function createWithEcho(url, body) {
  try { return await api(url, { method: 'POST', body }); }
  catch (e) {
    if (e.status !== 409 || !e.data || !e.data.duplicates) { toast(e.message, true); return null; }
    const note = await deviationDialog(e.data.duplicates); if (!note) return null;
    try { return await api(url, { method: 'POST', body: { ...body, confirm_duplicate: true, deviation_note: note } }); } catch (e2) { toast(e2.message, true); return null; }
  }
}

// ================================================================== library
R.library = () => guard($('#libBody'), async () => {
  const f = ST.libFilter || { scope: 'all', kind: '', q: '' };
  const rows = await api(`/api/builds?scope=${f.scope}&kind=${f.kind}&q=${encodeURIComponent(f.q)}`);
  ST.builds = null;
  $('#libBody').innerHTML = `<div class="row"><div class="seg" id="libScope">${[['all', 'All'], ['mine', 'Mine'], ['team', 'My team']].map(([k, l]) => `<button class="${k === f.scope ? 'on' : ''}" data-s="${k}">${l}</button>`).join('')}</div>
    <span class="pills" id="libKind">${[['', 'Everything'], ['agent', 'Agents'], ['workflow', 'Workflows'], ['app', 'Apps']].map(([k, l]) => `<button class="${k === f.kind ? 'on' : ''}" data-k="${k}">${l}</button>`).join('')}</span>
    <input id="libQ" placeholder="Search" value="${E(f.q)}" style="max-width:220px"><span class="spacer"></span>${S.me.role !== 'analyst' ? '<button class="btn primary" data-act="newBuild">New build</button>' : ''}</div>
  ${rows.length ? `<div class="cards">${rows.map(b => `<div class="bcard"><div class="row">${kindChip(b.kind)}<span class="chip ${b.status === 'published' ? 'ok' : ''}">${E(b.status)}</span><span class="spacer"></span><span class="small muted">${E(b.visibility)}</span></div>
     <h4>${E(b.name)}</h4><p class="small">${E(b.description.slice(0, 180))}</p>${b.deviation_note ? `<p class="small muted"><b>Differs:</b> ${E(b.deviation_note.slice(0, 140))}</p>` : ''}
     <div class="row small muted">${E(b.owner)} · v${b.version} · ${b.runs} runs · ${when(b.updated_at)}</div>
     <div class="row"><button class="btn" data-go="studio" data-build="${b.id}">Open</button><button class="btn" data-act="forkBuild" data-id="${b.id}">Fork</button>${b.kind === 'app' ? `<a class="btn" href="/apps/${E(b.slug)}" target="_blank" rel="noopener">Open app ↗</a>` : ''}</div></div>`).join('')}</div>`
    : empty('Nothing here yet. Start in the AI engine, or create a build.')}`;
  $('#libScope').querySelectorAll('button').forEach(b => b.onclick = () => { ST.libFilter = { ...f, scope: b.dataset.s }; R.library(); });
  $('#libKind').querySelectorAll('button').forEach(b => b.onclick = () => { ST.libFilter = { ...f, kind: b.dataset.k }; R.library(); });
  $('#libQ').onchange = e => { ST.libFilter = { ...f, q: e.target.value }; R.library(); };
});
A.newBuild = async () => {
  await catalog();
  const pickCo = S.me.role === 'owner' && !S.company && !S.me.company;
  const v = await dialog('New build', `${pickCo ? `<label class="f">For which company<select name="company">${(S.scope.companies || []).map(c => `<option value="${c.id}">${E(c.name)}</option>`).join('')}</select></label>` : ''}<div class="fgrid"><label class="f">Name<input name="name" required minlength="2"></label>
    <label class="f">Kind<select name="kind"><option value="agent">Agent</option><option value="workflow">Workflow</option><option value="app">App</option></select></label></div>
    <label class="f">What it does<textarea name="description" rows="3" required></textarea></label>
    <div class="fgrid"><label class="f">Start from<select name="template">${Object.entries(ST.catalog.templates).map(([k, l]) => `<option value="${k}">${E(l)}</option>`).join('')}</select></label>
    <label class="f">Model<select name="model">${modelOptions('')}</select></label></div>
    <label class="f">Who can see it<select name="visibility"><option value="team">My team</option><option value="company">Whole company</option><option value="private">Only me</option></select></label>`, 'Create');
  if (!v) return;
  if (v.company) { S.company = +v.company; delete v.company; window.K.drawScope(); }
  const b = await createWithEcho('/api/builds', { ...v, app_prompt: v.description });
  if (b) { S.build = b.id; S.shell.show('studio'); }
};

// ================================================================== builder
let studioSeq = 0;
R.studio = () => guard($('#stuBody'), async () => {
  const seq = ++studioSeq;
  await catalog();
  if (!S.build) { $('#stuBody').innerHTML = `<h1>Builder</h1>${empty('Open a build from the Library or the AI engine, or create a new one.')}<p class="row"><button class="btn primary" data-act="newBuild">New build</button><a class="btn" href="#library" data-go="library">Library</a></p>`; return; }
  const b = await api('/api/builds/' + S.build);
  if (seq !== studioSeq) return;
  ST.build = b;
  ST.graph = JSON.parse(JSON.stringify(b.graph || { nodes: [], edges: [] }));
  ST.sel = ST.selEdge = null;
  const tabs = b.kind === 'app' ? [['app', 'App'], ['test', 'Test'], ['versions', 'Versions'], ['comments', 'Comments']]
    : [['canvas', 'Canvas'], ['test', 'Test'], ['runs', 'Runs'], ['schedule', 'Schedule'], ['versions', 'Versions'], ['comments', 'Comments']];
  if (!tabs.some(t => t[0] === ST.tab)) ST.tab = tabs[0][0];
  $('#stuBody').innerHTML = `<div class="stu-head"><div><h1>${E(b.name)}</h1><p class="lede">${kindChip(b.kind)} <span class="chip ${b.status === 'published' ? 'ok' : ''}">${E(b.status)}</span> v${b.version} · ${E(b.owner)}${b.forked_from ? ` · fork of <a href="#" data-go="studio" data-build="${b.forked_from.id}">${E(b.forked_from.name)}</a>` : ''}</p>
      <p class="small">${E(b.description)}</p>${b.deviation_note ? `<p class="small muted"><b>How it differs:</b> ${E(b.deviation_note)}</p>` : ''}</div>
    <div class="row">${b.can_edit ? `<select id="stuVis" aria-label="Visibility">${['private', 'team', 'company', 'public'].map(v => `<option ${v === b.visibility ? 'selected' : ''}>${v}</option>`).join('')}</select>
      <button class="btn" data-act="editMeta">Details</button>${b.status !== 'published' ? '<button class="btn primary" data-act="publish">Publish</button>' : '<button class="btn" data-act="unpublish">Unpublish</button>'}` : ''}
      <button class="btn" data-act="forkBuild" data-id="${b.id}">Fork</button><button class="btn" data-act="shareBuild">Share</button>
      ${b.kind !== 'app' ? '<button class="btn" data-act="chatWith">Chat with it</button>' : `<a class="btn" href="${E(b.app_url)}" target="_blank" rel="noopener">Open app ↗</a>`}
      ${b.can_edit ? '<button class="btn" data-act="archiveBuild">Archive</button>' : ''}</div></div>
    <div class="tabbar" id="stuTabs">${tabs.map(([k, l]) => `<button class="btn ${k === ST.tab ? 'on' : ''}" data-t="${k}">${l}</button>`).join('')}</div><div id="stuTab"></div>`;
  $('#stuTabs').querySelectorAll('button').forEach(t => t.onclick = () => { ST.tab = t.dataset.t; R.studio(); });
  if ($('#stuVis')) $('#stuVis').onchange = async e => { try { await api('/api/builds/' + b.id, { method: 'PUT', body: { visibility: e.target.value } }); toast('Visibility: ' + e.target.value); } catch (er) { toast(er.message, true); R.studio(); } };
  await ({ canvas: window.K.labCanvas || tabCanvas, test: tabTest, runs: tabRuns, schedule: tabSchedule, versions: tabVersions, comments: tabComments, app: tabApp })[ST.tab]();
});
Object.assign(A, {
  async editMeta() {
    const b = ST.build;
    const v = await dialog('Details', `<label class="f">Name<input name="name" value="${E(b.name)}" required minlength="2"></label><label class="f">What it does<textarea name="description" rows="3">${E(b.description)}</textarea></label>
      <label class="f">How it differs from similar builds<textarea name="deviation_note" rows="2">${E(b.deviation_note)}</textarea></label>`);
    if (!v) return; await api('/api/builds/' + b.id, { method: 'PUT', body: v }); R.studio();
  },
  async publish() { try { await saveGraph(true); await api('/api/builds/' + ST.build.id, { method: 'PUT', body: { status: 'published' } }); toast('Published'); R.studio(); } catch (e) { toast(e.message, true); } },
  async unpublish() { await api('/api/builds/' + ST.build.id, { method: 'PUT', body: { status: 'draft' } }); R.studio(); },
  async archiveBuild() { if (!await dialog('Archive', '<p>It disappears from the Library and channels. Runs and versions are kept.</p>', 'Archive')) return; await api('/api/builds/' + ST.build.id, { method: 'PUT', body: { status: 'archived' } }); S.build = null; S.shell.show('library'); },
  async shareBuild() {
    const v = await dialog('Share to your team', `<label class="f">Where<select name="channel"><option value="both">Slack and Teams</option><option value="slack">Slack</option><option value="teams">Teams</option></select></label><label class="f">Note (optional)<textarea name="note" rows="3"></textarea></label>`, 'Share');
    if (!v) return; try { const r = await api(`/api/builds/${ST.build.id}/share`, { method: 'POST', body: v }); toast('Shared: ' + Object.keys(r.sent).join(', ')); } catch (e) { toast(e.message, true); }
  },
  async chatWith() { const c = await api('/api/chats', { method: 'POST', body: { mode: 'agent', build_id: ST.build.id } }); ST.chat = c.id; S.shell.show('engine'); },
});

// ---------------------------------------------------------------- canvas
const ADDR = n => ST.catalog.blocks[n.type] || { label: n.type, system: 'brain' };
const isAttach = n => !!ADDR(n).attach;
async function tabCanvas() {
  const b = ST.build, edit = b.can_edit;
  if (!ST.kbs) ST.kbs = await api('/api/kb').catch(() => []);
  if (!ST.builds) ST.builds = await api('/api/builds').catch(() => []);
  if (!ST.vault && S.me.role !== 'member') ST.vault = await api('/api/vault').catch(() => []);
  const sys = ST.catalog.systems, blocks = ST.catalog.blocks;
  if (!$('#stuTab')) return;
  $('#stuTab').innerHTML = `<div class="cv-wrap">${edit ? `<aside class="palette">${Object.entries(sys).map(([k, s]) => `<div class="pal-grp"><b style="color:${SYS_COLOR[k]}">${E(s.label)}</b><small>${E(s.blurb)}</small>
      ${Object.entries(blocks).filter(([, d]) => d.system === k).map(([t, d]) => `<button class="pal" data-add="${t}" title="${E(d.help)}">${E(d.label)}</button>`).join('')}</div>`).join('')}</aside>` : ''}
    <div class="canvas" id="cv"><svg id="cvEdges"></svg></div><aside class="inspector" id="insp"></aside></div>
    <div class="row cv-bar"><span id="cvErr" class="small"></span><span class="spacer"></span>${edit ? '<span class="note">Drag blocks by their title. Drag from a block\'s right dot to another block\'s left dot to connect. Memory and Hands blocks plug into a Model.</span><button class="btn primary" data-act="saveCanvas">Save</button>' : '<span class="note">Read-only: fork it to change it.</span>'}</div>`;
  if (edit) $('#stuTab').querySelectorAll('[data-add]').forEach(p => p.onclick = () => addNode(p.dataset.add));
  drawCanvas(); drawInspector(); showErrors(b.errors);
}
function addNode(type) {
  const def = ST.catalog.blocks[type], cv = $('#cv');
  const id = type.slice(0, 3) + Math.random().toString(36).slice(2, 6);
  ST.graph.nodes.push({ id, type, x: (cv.scrollLeft || 0) + 60 + Math.random() * 200, y: (cv.scrollTop || 0) + 60 + Math.random() * 160, config: JSON.parse(JSON.stringify(def.config || {})) });
  ST.sel = id; drawCanvas(); drawInspector();
}
function nodeSummary(n) {
  const c = n.config || {};
  if (n.type === 'llm') return E(c.model || 'default model') + '<br>' + E((c.system || '').slice(0, 60));
  if (n.type === 'router') return 'routes: ' + E((c.routes || []).join(', '));
  if (n.type === 'knowledge') return (c.kb_ids || []).length + ' knowledge base(s)';
  if (n.type === 'http') return E((c.allowed_domains || []).join(', ') || 'no domains yet');
  if (n.type === 'sub_agent') return (c.build_ids || []).length + ' sub-agent(s)';
  if (n.type === 'output' && c.post_to) return 'posts to ' + E(c.post_to);
  if (n.type === 'critic') return E((c.criteria || '').slice(0, 60));
  return E(ADDR(n).help || '');
}
function drawCanvas() {
  const cv = $('#cv'); if (!cv) return;
  const edit = ST.build.can_edit;
  cv.querySelectorAll('.node').forEach(n => n.remove());
  let maxX = 900, maxY = 480;
  for (const n of ST.graph.nodes) {
    const d = ADDR(n), el = document.createElement('div');
    el.className = 'node' + (ST.sel === n.id ? ' sel' : '') + (isAttach(n) ? ' attach' : '');
    el.style.left = n.x + 'px'; el.style.top = n.y + 'px'; el.style.setProperty('--sys', SYS_COLOR[d.system] || 'var(--c8)');
    el.dataset.id = n.id;
    el.innerHTML = `${n.type !== 'input' && !isAttach(n) ? '<i class="port in" title="in"></i>' : ''}<div class="nh">${E(n.label || d.label)}</div><div class="nb">${nodeSummary(n)}</div>${n.type !== 'output' ? '<i class="port out" title="drag to connect"></i>' : ''}`;
    cv.appendChild(el);
    maxX = Math.max(maxX, n.x + 260); maxY = Math.max(maxY, n.y + 160);
    el.addEventListener('pointerdown', e => {
      if (e.target.classList.contains('port')) return;
      ST.sel = n.id; ST.selEdge = null; drawInspector(); cv.querySelectorAll('.node').forEach(x => x.classList.toggle('sel', x === el)); drawEdges();
      if (!edit) return;
      const sx = e.clientX, sy = e.clientY, ox = n.x, oy = n.y; el.setPointerCapture(e.pointerId);
      const mv = ev => { n.x = Math.max(0, ox + ev.clientX - sx); n.y = Math.max(0, oy + ev.clientY - sy); el.style.left = n.x + 'px'; el.style.top = n.y + 'px'; drawEdges(); };
      const up = () => { el.removeEventListener('pointermove', mv); el.removeEventListener('pointerup', up); };
      el.addEventListener('pointermove', mv); el.addEventListener('pointerup', up);
    });
    const out = el.querySelector('.port.out');
    if (out && edit) out.addEventListener('pointerdown', e => startWire(e, n));
  }
  const svg = $('#cvEdges'); svg.setAttribute('width', maxX); svg.setAttribute('height', maxY);
  drawEdges();
}
function portXY(n, side) { const el = document.querySelector(`.node[data-id="${n.id}"]`); const w = el ? el.offsetWidth : 200, h = el ? el.offsetHeight : 70; return side === 'out' ? [n.x + w, n.y + h / 2] : [n.x, n.y + h / 2]; }
function curve(a, b) { const dx = Math.max(40, Math.abs(b[0] - a[0]) / 2); return `M${a[0]},${a[1]} C${a[0] + dx},${a[1]} ${b[0] - dx},${b[1]} ${b[0]},${b[1]}`; }
function drawEdges(temp) {
  const svg = $('#cvEdges'); if (!svg) return;
  const byId = Object.fromEntries(ST.graph.nodes.map(n => [n.id, n]));
  svg.innerHTML = '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--dim)"/></marker></defs>' +
    ST.graph.edges.map((e, i) => { const a = byId[e.from], b = byId[e.to]; if (!a || !b) return '';
      const p1 = portXY(a, 'out'), p2 = isAttach(a) ? [b.x + 30 + (i % 4) * 18, b.y + (document.querySelector(`.node[data-id="${b.id}"]`) || {}).offsetHeight || b.y + 70] : portXY(b, 'in');
      const d = isAttach(a) ? `M${p1[0]},${p1[1]} C${p1[0] + 40},${p1[1]} ${p2[0]},${p2[1] + 60} ${p2[0]},${p2[1]}` : curve(p1, p2);
      const mid = [(p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2];
      return `<path class="edge${isAttach(a) ? ' att' : ''}${ST.selEdge === i ? ' sel' : ''}" data-i="${i}" d="${d}" marker-end="url(#arr)"/>${e.label ? `<text x="${mid[0]}" y="${mid[1] - 6}" class="elabel">${E(e.label)}</text>` : ''}`; }).join('') +
    (temp ? `<path class="edge temp" d="${curve(temp[0], temp[1])}"/>` : '');
  svg.querySelectorAll('path.edge[data-i]').forEach(p => p.addEventListener('pointerdown', ev => { ev.stopPropagation(); ST.selEdge = +p.dataset.i; ST.sel = null; drawEdges(); drawInspector(); }));
}
function startWire(e, from) {
  e.stopPropagation(); e.preventDefault();
  const cv = $('#cv'), r = cv.getBoundingClientRect(), p1 = portXY(from, 'out');
  const mv = ev => drawEdges([p1, [ev.clientX - r.left + cv.scrollLeft, ev.clientY - r.top + cv.scrollTop]]);
  const up = async ev => {
    removeEventListener('pointermove', mv); removeEventListener('pointerup', up);
    const t = document.elementFromPoint(ev.clientX, ev.clientY), el = t && t.closest('.node');
    drawEdges();
    if (!el || el.dataset.id === from.id) return;
    const to = ST.graph.nodes.find(n => n.id === el.dataset.id);
    if (isAttach(from) && to.type !== 'llm') return toast(`${ADDR(from).label} plugs into a Model block`, true);
    if (!isAttach(from) && (to.type === 'input' || isAttach(to))) return toast('That block has no input', true);
    if (ST.graph.edges.some(x => x.from === from.id && x.to === to.id)) return;
    const edge = { from: from.id, to: to.id };
    if (from.type === 'router') {
      const routes = (from.config || {}).routes || [];
      const v = await dialog('Which route?', `<label class="f">Send messages classified as<select name="label">${routes.map(r => `<option>${E(r)}</option>`).join('')}</select></label>`, 'Connect');
      if (!v) return; edge.label = v.label;
    }
    ST.graph.edges.push(edge); drawEdges();
  };
  addEventListener('pointermove', mv); addEventListener('pointerup', up);
}
function field(label, html) { return `<label class="f">${E(label)}${html}</label>`; }
function drawInspector() {
  const el = $('#insp'); if (!el) return;
  const edit = ST.build.can_edit;
  if (ST.selEdge != null) {
    const e = ST.graph.edges[ST.selEdge];
    el.innerHTML = `<h4>Connection</h4><p class="small">${E(e.from)} → ${E(e.to)}${e.label ? ' · route ' + E(e.label) : ''}</p>${edit ? '<button class="btn" data-act="delEdge">Remove connection</button>' : ''}`;
    return;
  }
  const n = ST.graph.nodes.find(x => x.id === ST.sel);
  if (!n) { el.innerHTML = `<h4>Inspector</h4><p class="note">Select a block to set it up.</p><p class="note">Systems, after AgentLab: <b>Senses</b> in/out, <b>Brain</b> models, <b>Memory</b> knowledge, <b>Hands</b> tools, <b>Nervous system</b> routing, <b>Immune system</b> checks.</p>`; return; }
  const c = n.config = n.config || {}, d = ADDR(n), dis = edit ? '' : 'disabled';
  let f = field('Label', `<input data-k="label" value="${E(n.label || '')}" placeholder="${E(d.label)}" ${dis}>`);
  if (n.type === 'llm') f += field('Model', `<select data-c="model" ${dis}>${modelOptions(c.model)}</select>`) + field('Instructions (system prompt)', `<textarea data-c="system" rows="8" ${dis}>${E(c.system || '')}</textarea>`) +
    `<div class="fgrid">${field('Temperature', `<input type="number" step="0.1" min="0" max="2" data-c="temperature" data-num value="${c.temperature ?? 0.3}" ${dis}>`)}${field('Max tokens', `<input type="number" min="64" max="64000" data-c="max_tokens" data-num value="${c.max_tokens || 2048}" ${dis}>`)}${field('Tool steps', `<input type="number" min="1" max="12" data-c="max_steps" data-num value="${c.max_steps || 6}" ${dis}>`)}</div>`;
  if (n.type === 'knowledge') f += `<div class="checks">${(ST.kbs || []).map(k => `<label><input type="checkbox" data-list="kb_ids" value="${k.id}" ${(c.kb_ids || []).map(String).includes(String(k.id)) ? 'checked' : ''} ${dis}> ${E(k.name)} <span class="muted small">${k.docs} docs</span></label>`).join('') || '<p class="note">No knowledge bases yet: create one on the Knowledge page.</p>'}</div>`;
  if (n.type === 'context') f += field('Standing facts', `<textarea data-c="text" rows="8" ${dis}>${E(c.text || '')}</textarea>`);
  if (n.type === 'http') f += field('Allowed domains (comma-separated)', `<input data-c="allowed_domains" data-csv value="${E((c.allowed_domains || []).join(', '))}" ${dis}>`) +
    field('Credential from the vault', `<select data-c="secret" ${dis}><option value="">None</option>${(ST.vault || []).map(v => `<option ${v.name === c.secret ? 'selected' : ''}>${E(v.name)}</option>`).join('')}</select>`) +
    `<div class="fgrid">${field('Header', `<input data-c="auth_header" value="${E(c.auth_header || 'Authorization')}" ${dis}>`)}${field('Prefix', `<input data-c="auth_prefix" value="${E(c.auth_prefix ?? 'Bearer ')}" ${dis}>`)}</div>` +
    `<label class="cb"><input type="checkbox" data-c="allow_writes" data-bool ${c.allow_writes ? 'checked' : ''} ${dis}> Allow POST, PUT, PATCH and DELETE</label>`;
  if (n.type === 'sub_agent') f += `<div class="checks">${(ST.builds || []).filter(b => b.kind !== 'app' && b.id !== ST.build.id).map(b => `<label><input type="checkbox" data-list="build_ids" value="${b.id}" ${(c.build_ids || []).map(String).includes(String(b.id)) ? 'checked' : ''} ${dis}> ${E(b.name)}</label>`).join('') || '<p class="note">No other agents yet.</p>'}</div>`;
  if (n.type === 'router') f += field('Routes (comma-separated)', `<input data-c="routes" data-csv value="${E((c.routes || []).join(', '))}" ${dis}>`) + field('How to decide', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + field('Model', `<select data-c="model" ${dis}>${modelOptions(c.model)}</select>`);
  if (n.type === 'merge') f += field('Instruction for joining (blank = just join)', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + field('Model', `<select data-c="model" ${dis}>${modelOptions(c.model)}</select>`);
  if (n.type === 'guard') f += `<label class="cb"><input type="checkbox" data-c="redact_pii" data-bool ${c.redact_pii !== false ? 'checked' : ''} ${dis}> Redact emails, phones, card and SSN numbers</label><label class="cb"><input type="checkbox" data-c="block_injection" data-bool ${c.block_injection !== false ? 'checked' : ''} ${dis}> Block prompt-injection attempts</label>` + field('Max characters', `<input type="number" data-c="max_chars" data-num value="${c.max_chars || 20000}" ${dis}>`);
  if (n.type === 'critic') f += field('Criteria', `<textarea data-c="criteria" rows="4" ${dis}>${E(c.criteria || '')}</textarea>`) + field('Model', `<select data-c="model" ${dis}>${modelOptions(c.model)}</select>`);
  if (n.type === 'output') f += field('Also post to', `<select data-c="post_to" ${dis}><option value="">Nowhere</option><option value="slack" ${c.post_to === 'slack' ? 'selected' : ''}>Slack channel</option><option value="teams" ${c.post_to === 'teams' ? 'selected' : ''}>Teams channel</option><option value="both" ${c.post_to === 'both' ? 'selected' : ''}>Both</option></select>`);
  el.innerHTML = `<h4 style="color:${SYS_COLOR[d.system]}">${E(d.label)}</h4><p class="note">${E(d.help || '')}</p>${f}${edit ? '<button class="btn" data-act="delNode">Delete block</button>' : ''}`;
  el.querySelectorAll('[data-c],[data-k],[data-list]').forEach(inp => inp.addEventListener('change', () => {
    if (inp.dataset.k) n.label = inp.value.trim();
    else if (inp.dataset.list) c[inp.dataset.list] = [...el.querySelectorAll(`[data-list="${inp.dataset.list}"]:checked`)].map(x => +x.value);
    else if ('bool' in inp.dataset) c[inp.dataset.c] = inp.checked;
    else if ('num' in inp.dataset) c[inp.dataset.c] = +inp.value;
    else if ('csv' in inp.dataset) c[inp.dataset.c] = inp.value.split(',').map(s => s.trim()).filter(Boolean);
    else c[inp.dataset.c] = inp.value;
    drawCanvas();
  }));
}
async function saveGraph(quiet, force) {
  let r;
  try { r = await api('/api/builds/' + ST.build.id, { method: 'PUT', body: { graph: ST.graph, base_version: force ? null : ST.build.version } }); }
  catch (e) {
    if (e.status !== 409 || !(e.data && e.data.conflict)) throw e;
    const d = e.data;
    const v = await dialog('Someone saved first', `<p>${E(d.message)}</p><p class="small">Load their version to keep their changes (yours are lost), or save yours over it (theirs stay in Versions, so nothing is gone for good).</p>
      <label class="f">What to do<select name="pick"><option value="load">Load their version</option><option value="mine">Save mine over it</option></select></label>`, 'Continue');
    if (!v) throw new Error('Not saved');
    if (v.pick === 'load') { await R.studio(); throw new Error('Loaded v' + d.version); }
    return saveGraph(quiet, true);
  }
  showErrors(r.errors); if (!quiet) toast(r.errors.length ? 'Saved, with problems to fix' : `Saved as v${r.version}`, !!r.errors.length);
  ST.build.version = r.version; return r;
}
function showErrors(errs) { const e = $('#cvErr'); if (e) e.innerHTML = errs && errs.length ? '<span class="err">' + errs.map(E).join(' · ') + '</span>' : '<span class="chip ok">ready to run</span>'; }
Object.assign(A, {
  saveCanvas: async () => { try { await saveGraph(); } catch (e) { toast(e.message, true); } },
  delNode: () => { ST.graph.edges = ST.graph.edges.filter(e => e.from !== ST.sel && e.to !== ST.sel); ST.graph.nodes = ST.graph.nodes.filter(n => n.id !== ST.sel); ST.sel = null; drawCanvas(); drawInspector(); },
  delEdge: () => { ST.graph.edges.splice(ST.selEdge, 1); ST.selEdge = null; drawEdges(); drawInspector(); },
});
addEventListener('keydown', e => {
  if (window.K.labCanvas || S.page !== 'studio' || ST.tab !== 'canvas' || !ST.build || !ST.build.can_edit) return;
  if ((e.key === 'Delete' || e.key === 'Backspace') && !/input|textarea|select/i.test(document.activeElement.tagName)) {
    if (ST.selEdge != null) A.delEdge(); else if (ST.sel) A.delNode();
  }
});

// ---------------------------------------------------------------- other builder tabs
async function tabTest() {
  const b = ST.build;
  $('#stuTab').innerHTML = `<form id="tForm"><label class="f">Input<textarea id="tIn" rows="4" placeholder="What the agent receives">${E(ST.lastInput || '')}</textarea></label>
    <div class="row"><button class="btn primary run" type="submit">Run</button><span class="note">${b.kind === 'app' ? 'Runs the agent behind this app. ' : ''}Runs are metered to you and follow your company's policy.</span></div></form><div id="tOut"></div>`;
  $('#tForm').onsubmit = async e => {
    e.preventDefault(); const input = $('#tIn').value.trim(); if (!input) return; ST.lastInput = input;
    if (b.kind !== 'app' && b.can_edit && ST.graph) await saveGraph(true).catch(() => {});
    const out = $('#tOut'); out.innerHTML = '<p class="note">Running…</p>';
    try { const r = await api(`/api/builds/${b.id}/run`, { method: 'POST', body: { input } }); const done = await pollRun(r.id, x => { out.innerHTML = traceHtml(x); }); out.innerHTML = traceHtml(done); }
    catch (er) { out.innerHTML = `<p class="err">${E(er.message)}</p>`; }
  };
}
async function tabRuns() {
  const rows = await api('/api/runs?build_id=' + ST.build.id);
  $('#stuTab').innerHTML = rows.length ? runsTable(rows) : empty('No runs yet. Use the Test tab.');
}
function runsTable(rows, withBuild) {
  return `<div class="tw"><table><tr><th>When</th>${withBuild ? '<th>Build</th>' : ''}<th>By</th><th>Trigger</th><th>Status</th><th>Input</th><th class="n">Tokens</th><th class="n">Cost</th><th></th></tr>
  ${rows.map(r => `<tr class="clickrow" data-act="showRun" data-id="${r.id}" tabindex="0" title="Open the trace"><td>${when(r.started_at)}</td>${withBuild ? `<td>${r.build_id ? `<a href="#" data-go="studio" data-build="${r.build_id}">${E(r.build)}</a>` : E(r.build)}</td>` : ''}<td>${E(r.by)}</td><td><span class="chip">${E(r.trigger)}</span></td><td><span class="chip ${r.status === 'ok' ? 'ok' : r.status === 'running' ? 'info' : 'bad'}">${E(r.status)}</span></td>
   <td class="small">${E(r.input.slice(0, 90))}</td><td class="n">${tok(r.tokens)}</td><td class="n">${money(r.cost)}</td><td class="c"><button class="btn" data-act="showRun" data-id="${r.id}">Trace</button></td></tr>`).join('')}</table></div>`;
}
async function tabSchedule() {
  const rows = await api(`/api/builds/${ST.build.id}/schedules`);
  $('#stuTab').innerHTML = `${rows.length ? `<div class="tw"><table><tr><th>Every</th><th>Input</th><th>Post to</th><th>Next run</th><th></th></tr>${rows.map(s => `<tr><td>${s.every_minutes >= 1440 ? (s.every_minutes / 1440) + ' day(s)' : s.every_minutes + ' min'}</td><td class="small">${E(s.input.slice(0, 100))}</td><td>${E(s.notify || '—')}</td><td>${new Date(s.next_run_at + 'Z').toLocaleString()}</td><td class="c">${ST.build.can_edit ? `<button class="btn" data-act="delSchedule" data-id="${s.id}">Remove</button>` : ''}</td></tr>`).join('')}</table></div>` : empty('No schedules.')}
  ${ST.build.can_edit ? `<h3>Add a schedule</h3><form id="schForm" class="fgrid"><label class="f">Every<select name="every_minutes"><option value="60">hour</option><option value="360">6 hours</option><option value="1440" selected>day</option><option value="10080">week</option></select></label>
   <label class="f">Post the answer to<select name="notify"><option value="">Nowhere (Runs only)</option><option value="slack">Slack</option><option value="teams">Teams</option><option value="both">Both</option></select></label>
   <label class="f" style="grid-column:1/-1">Input<textarea name="input" rows="3" required placeholder="e.g. Summarise yesterday's sales and flag anything unusual"></textarea></label><label class="f"><button class="btn primary">Add schedule</button></label></form>` : ''}`;
  const f = $('#schForm'); if (f) f.onsubmit = async e => { e.preventDefault(); const v = Object.fromEntries(new FormData(f)); try { await api(`/api/builds/${ST.build.id}/schedules`, { method: 'POST', body: { ...v, every_minutes: +v.every_minutes } }); tabSchedule(); } catch (er) { toast(er.message, true); } };
}
A.delSchedule = async el => { await api('/api/schedules/' + el.dataset.id, { method: 'DELETE' }); tabSchedule(); };
async function tabVersions() {
  const rows = await api(`/api/builds/${ST.build.id}/versions`);
  $('#stuTab').innerHTML = `<div class="tw"><table><tr><th>Version</th><th>Note</th><th>By</th><th>When</th><th class="n">Blocks</th><th></th></tr>${rows.map(v => `<tr><td>v${v.version}</td><td class="small">${E(v.note)}</td><td>${E(v.by)}</td><td>${when(v.at)}</td><td class="n">${v.blocks}</td><td class="c">${ST.build.can_edit && v.version !== ST.build.version ? `<button class="btn" data-act="restoreV" data-v="${v.version}">Restore</button>` : ''}</td></tr>`).join('')}</table></div>`;
}
A.restoreV = async el => { await api(`/api/builds/${ST.build.id}/restore`, { method: 'POST', body: { version: +el.dataset.v } }); toast('Restored'); R.studio(); };
async function tabComments() {
  const rows = await api(`/api/builds/${ST.build.id}/comments`);
  $('#stuTab').innerHTML = `<div class="comments">${rows.map(c => `<div class="cmt"><b>${E(c.by)}</b> <span class="muted small">${when(c.at)}</span><div>${md(c.body)}</div></div>`).join('') || empty('No comments yet. Ask a teammate to review.')}</div>
    <form id="cmtForm" class="row"><textarea name="body" rows="2" required style="flex:1" placeholder="Leave a note for your team"></textarea><button class="btn primary">Comment</button></form>`;
  $('#cmtForm').onsubmit = async e => { e.preventDefault(); await api(`/api/builds/${ST.build.id}/comments`, { method: 'POST', body: Object.fromEntries(new FormData(e.target)) }); tabComments(); };
}
async function tabApp() {
  const b = ST.build; if (!ST.builds) ST.builds = await api('/api/builds'); const brain = ST.builds.find(x => x.id === b.app_agent_id);
  $('#stuTab').innerHTML = `<div class="app-wrap"><div class="app-side">
     ${b.can_edit ? `<h4>Change the app</h4><form id="genForm"><textarea name="prompt" rows="5" required placeholder="e.g. Add a table of past deliveries with a CSV export button"></textarea>
       <label class="f">Model<select name="model">${modelOptions('')}</select></label><button class="btn primary">Generate</button></form>` : ''}
     <h4>Brain</h4><p class="small">${brain ? `The page calls <a href="#" data-go="studio" data-build="${brain.id}">${E(brain.name)}</a> with <span class="mono">kestrel.ask()</span>.` : 'No agent linked.'}</p>
     ${b.can_edit ? `<label class="f">Linked agent<select id="appAgent"><option value="">—</option>${(ST.builds || []).filter(x => x.kind !== 'app').map(x => `<option value="${x.id}" ${x.id === b.app_agent_id ? 'selected' : ''}>${E(x.name)}</option>`).join('')}</select></label>` : ''}
     <h4>Source</h4><details><summary>Edit HTML by hand</summary><textarea id="appHtml" rows="14" class="mono" ${b.can_edit ? '' : 'readonly'}>${E(b.app_html)}</textarea>${b.can_edit ? '<button class="btn" data-act="saveHtml">Save HTML</button>' : ''}</details>
     <p class="note">The app runs in a sandbox with its own origin: it cannot read Kestrel data or your session, only call its linked agent.</p></div>
   <div class="app-prev"><iframe id="appFrame" src="${E(b.app_url)}" sandbox="allow-scripts allow-forms allow-popups allow-modals" title="App preview"></iframe></div></div>`;
  const g = $('#genForm'); if (g) g.onsubmit = async e => { e.preventDefault(); const v = Object.fromEntries(new FormData(g)); const btn = g.querySelector('button'); btn.disabled = true; btn.textContent = 'Generating…';
    try { const r = await api(`/api/builds/${b.id}/generate_app`, { method: 'POST', body: v }); toast(`App updated to v${r.version}`); R.studio(); } catch (er) { toast(er.message, true); btn.disabled = false; btn.textContent = 'Generate'; } };
  const ag = $('#appAgent'); if (ag) ag.onchange = async () => { await api('/api/builds/' + b.id, { method: 'PUT', body: { app_agent_id: +ag.value } }); toast('Linked'); };
}
A.saveHtml = async () => { await api('/api/builds/' + ST.build.id, { method: 'PUT', body: { app_html: $('#appHtml').value, note: 'edited by hand' } }); toast('Saved'); R.studio(); };

// ================================================================== runs, knowledge, swarm
R.runs = () => guard($('#runsBody'), async () => { const rows = await api('/api/runs'); $('#runsBody').innerHTML = rows.length ? runsTable(rows, true) : empty('No runs yet.'); });

R.knowledge = () => guard($('#kbBody'), async () => {
  const kbs = ST.kbs = await api('/api/kb');
  if (!ST.kb && kbs[0]) ST.kb = kbs[0].id;
  const k = kbs.find(x => x.id === ST.kb);
  const docs = k ? await api(`/api/kb/${k.id}/docs`) : [];
  $('#kbBody').innerHTML = `<div class="row">${S.me.role !== 'analyst' ? '<button class="btn primary" data-act="newKb">New knowledge base</button>' : ''}${kbs.map(x => `<button class="btn ${x.id === ST.kb ? 'on' : ''}" data-act="pickKb" data-id="${x.id}">${E(x.name)} <span class="muted small">${x.docs}</span></button>`).join('')}</div>
  ${k ? `<h2>${E(k.name)}</h2><p class="small muted">${E(k.description)} · ${k.visibility} · ${k.chunks} passages</p>
   <form id="kbUp" class="row"><input type="file" name="files" multiple accept=".pdf,.docx,.txt,.md,.csv,.json,.html,.htm"><button class="btn primary">Upload</button><span class="note">PDF, Word, text, Markdown, CSV, JSON, HTML · 25 MB each</span><button type="button" class="btn" data-act="kbFromFiles">Add from Files…</button></form><div id="kbRes"></div>
   ${docs.length ? `<div class="tw"><table><tr><th>Document</th><th class="n">Characters</th><th class="n">Passages</th><th>Added</th><th></th></tr>${docs.map(d => `<tr><td>${E(d.filename)}</td><td class="n">${d.chars.toLocaleString()}</td><td class="n">${d.chunks}</td><td>${when(d.at)}</td><td class="c"><button class="btn" data-act="delDoc" data-id="${d.id}">Remove</button></td></tr>`).join('')}</table></div>` : empty('No documents yet.')}
   <h3>Try a search</h3><form id="kbSearch" class="row"><input name="query" placeholder="What would an agent ask?" style="flex:1"><button class="btn">Search</button></form><div id="kbHits"></div>
   <p><button class="btn" data-act="delKb">Delete this knowledge base</button></p>` : empty('Create a knowledge base, upload documents, then attach it to a Model block on the canvas.')}`;
  const up = $('#kbUp'); if (up) up.onsubmit = async e => { e.preventDefault(); const fd = new FormData(); [...up.files.files].forEach(f => fd.append('files', f)); if (!up.files.files.length) return;
    try { const r = await api(`/api/kb/${k.id}/docs`, { method: 'POST', form: fd }); toast(`${r.added.length} added`); if (r.errors.length) toast(r.errors.join('; '), true); R.knowledge(); } catch (er) { toast(er.message, true); } };
  const sf = $('#kbSearch'); if (sf) sf.onsubmit = async e => { e.preventDefault(); const hits = await api(`/api/kb/${k.id}/search`, { method: 'POST', body: Object.fromEntries(new FormData(sf)) });
    $('#kbHits').innerHTML = hits.length ? hits.map(h => `<div class="hit"><span class="muted small">${E(h.source)} · score ${h.score}</span><div class="small">${E(h.text.slice(0, 600))}</div></div>`).join('') : empty('No matches.'); };
});
Object.assign(A, {
  pickKb: el => { ST.kb = +el.dataset.id; R.knowledge(); },
  async kbFromFiles() {
    const got = await K.files.pick([], 'Add files to this knowledge base'); if (!got || !got.length) return;
    let n = 0; for (const f of got) { try { await api(`/api/files/${f.id}/to-kb`, { method: 'POST', body: { kb_id: ST.kb } }); n++; } catch (e) { toast(`${f.name}: ${e.message}`, true); } }
    if (n) toast(`${n} added`); R.knowledge();
  },
  async newKb() { const v = await dialog('New knowledge base', `<label class="f">Name<input name="name" required minlength="2"></label><label class="f">Description<input name="description"></label><label class="f">Who can use it<select name="visibility"><option value="team">My team</option><option value="company">Whole company</option><option value="private">Only me</option></select></label>`, 'Create');
    if (!v) return; const r = await api('/api/kb', { method: 'POST', body: v }); ST.kb = r.id; R.knowledge(); },
  async delDoc(el) { await api(`/api/kb/${ST.kb}/docs/${el.dataset.id}`, { method: 'DELETE' }); R.knowledge(); },
  async delKb() { if (!await dialog('Delete knowledge base', '<p>All its documents are removed. Agents using it will find nothing.</p>', 'Delete')) return; await api('/api/kb/' + ST.kb, { method: 'DELETE' }); ST.kb = null; R.knowledge(); },
});

R.swarm = () => guard($('#swarmBody'), async () => {
  const [rows, crew] = await Promise.all([api('/api/swarm'), api('/api/crew' + (S.me.role === 'owner' && S.company ? '?company_id=' + S.company : '')).catch(() => ({ crew: [] }))]);
  const groups = [...new Set(crew.crew.map(c => c.group))];
  $('#swarmBody').innerHTML = (crew.crew.length ? `<h2>Crew</h2><p class="small">Role agents every company gets. They answer in <a href="#channels" data-go="channels">Channels</a> (and Slack or Teams when bridged) when mentioned with @Name, or when the Conductor routes a message to them. Each reads company data at department level, never ranking individuals.</p>
    ${groups.map(g => `<h3>${E(g)}</h3><div class="cards">${crew.crew.filter(c => c.group === g).map(c => `<div class="bcard"><h4>${E(c.name)} <span class="muted small">${E(c.role)}</span></h4><p class="small">${E(c.mission)}</p>
      <p class="small"><span class="chip info">${c.posts_7d} repl${c.posts_7d === 1 ? 'y' : 'ies'}, 7 days</span> <span class="chip">${c.open_tasks} open task${c.open_tasks === 1 ? '' : 's'}</span></p></div>`).join('')}</div>`).join('')}<h2>Platform agents</h2>` : '') + `<div class="cards">${rows.map(a => `<div class="bcard"><h4>${E(a.name)}</h4><p class="small">${E(a.role)}</p><p class="small muted">Works in: ${E(a.where)}</p><p class="small"><span class="chip info">${E(a.stat)}</span></p></div>`).join('')}</div>
   <p class="note">The swarm proposes; people decide. Nothing a swarm agent suggests changes your builds, budgets or policy until someone approves it.</p>`;
});

// ================================================================== integrations
R.integrations = () => guard($('#intBody'), async () => {
  const d = await api('/api/integrations');
  const builds = await api('/api/builds');
  const vault = await api('/api/vault').catch(() => []);
  const owner = S.me.role === 'owner';
  const copy = (label, v) => `<div class="set-row"><div class="lbl"><b>${E(label)}</b></div><div><input readonly value="${E(v)}" class="mono copyable" data-act="copyVal"></div><div></div></div>`;
  $('#intBody').innerHTML = `<p class="lede">Bring your agents into Slack and Microsoft Teams. People mention @Kestrel or message it directly; usage is metered to them by their email.</p>
  <p><span class="chip ${d.platform.slack ? 'ok' : 'warn'}">Slack app ${d.platform.slack ? 'connected' : 'not set up'}</span> <span class="chip ${d.platform.teams ? 'ok' : 'warn'}">Teams bot ${d.platform.teams ? 'connected' : 'not set up'}</span>
   ${owner ? '<span class="note">Platform keys live in <a href="#settings" data-go="settings">Settings → Slack &amp; Teams</a>.</span>' : ''}</p>
  <h2>Addresses to give Slack and Teams</h2>${copy('Slack event subscriptions', d.urls.slack_events)}${copy('Slack /kestrel command', d.urls.slack_commands)}${copy('Teams bot messaging endpoint', d.urls.teams_messages)}
  ${owner ? `<p class="row"><button class="btn" data-act="slackManifest">Slack app manifest</button><a class="btn" href="/api/integrations/teams/manifest.zip">Download Teams app package</a><span class="note">Paste the manifest at api.slack.com/apps → Create from manifest; upload the package in Teams → Apps → Manage your apps.</span></p>` : ''}
  <h2>This company</h2><form id="intForm">
   <div class="set-row"><div class="lbl"><b>Slack workspace ID</b><small>Starts with T. Slack → workspace menu → Settings → the ID in the URL.</small></div><div><input name="slack_team_id" value="${E(d.company.slack_team_id)}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Microsoft 365 tenant ID</b><small>Entra admin center → Overview → Tenant ID.</small></div><div><input name="teams_tenant_id" value="${E(d.company.teams_tenant_id)}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Slack alerts webhook</b><small>Incoming webhook for Scout findings, shared builds, scheduled results.</small></div><div><input name="slack_webhook" type="password" autocomplete="off" placeholder="${d.company.slack_webhook_set ? 'Saved. Type to replace' : 'https://hooks.slack.com/services/…'}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Teams alerts webhook</b><small>Teams → channel → Workflows → "Post to a channel when a webhook request is received".</small></div><div><input name="teams_webhook" type="password" autocomplete="off" placeholder="${d.company.teams_webhook_set ? 'Saved. Type to replace' : 'https://…logic.azure.com/…'}"></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Default agent</b><small>Answers when a channel isn't pinned to one ("use &lt;agent&gt;" in a channel pins it).</small></div><div><select name="default_build_id"><option value="">General AI engine</option>${builds.filter(b => b.kind !== 'app').map(b => `<option value="${b.id}" ${b.id === d.company.default_build_id ? 'selected' : ''}>${E(b.name)}</option>`).join('')}</select></div><div></div></div>
   <div class="set-row"><div class="lbl"><b>Alerts</b></div><div><label class="cb"><input type="checkbox" name="notify_findings" ${d.company.notify_findings ? 'checked' : ''}> Scout findings</label><label class="cb"><input type="checkbox" name="notify_runs" ${d.company.notify_runs ? 'checked' : ''}> Failed runs</label></div><div></div></div>
   <div class="row end" style="margin-top:12px"><button class="btn" type="button" data-act="testPost">Send test alert</button><button class="btn primary">Save</button></div></form>
  <h2>Pinned channels</h2>${d.channels.length ? `<div class="tw"><table><tr><th>Where</th><th>Channel</th><th>Agent</th><th></th></tr>${d.channels.map(c => `<tr><td>${E(c.kind)}</td><td class="mono small">${E(c.channel_id)}</td><td>${E(c.build)}</td><td class="c"><button class="btn" data-act="delLink" data-id="${c.id}">Unpin</button></td></tr>`).join('')}</table></div>` : empty('No channels pinned yet. In Slack or Teams, type "use <agent name>".')}
  <h2>Credential vault</h2><p class="note">API keys for the HTTP block. Agents never see the values; Kestrel adds them to requests on allowed domains only.</p>
  ${vault.length ? `<div class="tw"><table><tr><th>Name</th><th>Note</th><th>Added</th><th></th></tr>${vault.map(v => `<tr><td class="mono">${E(v.name)}</td><td class="small">${E(v.note)}</td><td>${when(v.created_at)}</td><td class="c"><button class="btn" data-act="delVault" data-id="${v.id}">Remove</button></td></tr>`).join('')}</table></div>` : ''}
  <form id="vaultForm" class="fgrid"><label class="f">Name<input name="name" required pattern="[A-Za-z0-9_.-]+" placeholder="FUELDESK_API"></label><label class="f">Value<input name="value" type="password" required autocomplete="off"></label><label class="f">Note<input name="note"></label><label class="f">&nbsp;<button class="btn primary">Store</button></label></form>`;
  $('#intForm').onsubmit = async e => { e.preventDefault(); const f = e.target, v = Object.fromEntries(new FormData(f));
    const body = { slack_team_id: v.slack_team_id, teams_tenant_id: v.teams_tenant_id, default_build_id: v.default_build_id ? +v.default_build_id : null,
      notify_findings: f.notify_findings.checked, notify_runs: f.notify_runs.checked };
    if (v.slack_webhook) body.slack_webhook = v.slack_webhook; if (v.teams_webhook) body.teams_webhook = v.teams_webhook;
    try { await api('/api/integrations', { method: 'PUT', body }); toast('Saved'); R.integrations(); } catch (er) { toast(er.message, true); } };
  $('#vaultForm').onsubmit = async e => { e.preventDefault(); try { await api('/api/vault', { method: 'POST', body: Object.fromEntries(new FormData(e.target)) }); toast('Stored'); ST.vault = null; R.integrations(); } catch (er) { toast(er.message, true); } };
});
Object.assign(A, {
  async testPost() { try { const r = await api('/api/integrations/test', { method: 'POST', body: { channel: 'both' } }); toast(Object.keys(r).length ? 'Sent: ' + Object.entries(r).map(([k, v]) => k + (v ? ' ✓' : ' ✗')).join(', ') : 'No webhooks saved yet', !Object.keys(r).length); } catch (e) { toast(e.message, true); } },
  async delLink(el) { await api('/api/channel_links/' + el.dataset.id, { method: 'DELETE' }); R.integrations(); },
  async delVault(el) { await api('/api/vault/' + el.dataset.id, { method: 'DELETE' }); ST.vault = null; R.integrations(); },
  copyVal: el => { el.select(); try { navigator.clipboard.writeText(el.value); toast('Copied'); } catch (_) { /* selection is enough */ } },
  async slackManifest() { const m = await api('/api/integrations/slack/manifest'); dialog('Slack app manifest', `<p class="small">At api.slack.com/apps choose <b>Create New App → From an app manifest</b>, paste this, install it, then copy the Bot token and Signing secret into Settings.</p><textarea class="mono" rows="18" readonly>${E(JSON.stringify(m, null, 2))}</textarea>`, 'Done'); },
});
})();
