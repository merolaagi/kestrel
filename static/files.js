/* Kestrel v2.12: Files. One library of documents and spreadsheets for chats, knowledge bases and agents.

   - The Files page: drop or choose files, paste a link, or import from Google Drive, OneDrive/SharePoint, Dropbox or
     Box; preview spreadsheets and ask them questions in SQL; decide who can see each file.
   - K.files.pick(): a picker (library + upload) used by the chat box's + menu and the Builder's Files block.
   - K.files.browse(provider): browse a connected source and import files.
   - K.files.menu(anchor, onPick): the + menu of the message box. */
(function () {
'use strict';
const K = window.K, { R, A, S, api, E, $, toast, dialog, guard, when, empty } = K;
const KIND = { table: 'Spreadsheet', document: 'Document', other: 'Other' };
const ICON = { table: '▦', document: '▤', other: '◇' };
const VIS = { private: 'Only me', team: 'My team', company: 'Whole company' };
const SRC = { upload: 'Uploaded', link: 'Link', gdrive: 'Google Drive', onedrive: 'OneDrive', dropbox: 'Dropbox', box: 'Box' };
const size = b => b > 1048576 ? (b / 1048576).toFixed(1) + ' MB' : b > 1024 ? Math.round(b / 1024) + ' KB' : b + ' B';
const detail = f => f.kind === 'table' ? f.sheets.map(s => `${s.name}: ${s.rows.toLocaleString()} rows × ${s.columns.length}`).join(' · ')
  : f.kind === 'document' ? (f.slides ? `${f.slides} slides · ` : '') + `${f.chars.toLocaleString()} characters` : 'no readable text';
const FS = { q: '', kind: '', sources: null };

async function upload(fileList, visibility = 'team') {
  const files = [...fileList]; if (!files.length) return [];
  const fd = new FormData(); files.forEach(f => fd.append('files', f)); fd.append('visibility', visibility);
  const r = await api('/api/files', { method: 'POST', form: fd });
  if (r.errors.length) toast(r.errors.join(' · '), true);
  if (r.added.length) toast(`${r.added.length} file${r.added.length === 1 ? '' : 's'} added`);
  return r.added;
}
async function fromLink() {
  const v = await dialog('Add a file from a link', `<label class="f">Link<input name="url" type="url" required placeholder="https://… (Google Drive, Sheets, Docs, Dropbox, OneDrive, Box or any web file)"></label>
    <p class="note">Share it as "anyone with the link". Private or local network addresses are refused.</p>
    <label class="f">Who can see it<select name="visibility">${Object.entries(VIS).map(([k, l]) => `<option value="${k}" ${k === 'team' ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`, 'Add');
  if (!v) return null;
  try { const f = await api('/api/files/link', { method: 'POST', body: v }); toast(`${f.name} added`); return f; } catch (e) { toast(e.message, true); return null; }
}
async function sources() { FS.sources = await api('/api/sources').catch(() => []); return FS.sources; }

/* browse a connected source and import files; returns the imported files */
async function browse(p) {
  const src = (FS.sources || await sources()).find(s => s.id === p);
  if (!src) return [];
  if (!src.connected) {
    if (!src.configured) {
      await dialog(src.name, `<p>${E(src.name)} isn't set up on this Kestrel server yet.</p>${S.me.role === 'owner' ? `<p>Create an OAuth app once: <b>${E(src.setup)}</b>. Register this redirect address:</p><pre class="code">${E(src.redirect_uri)}</pre><p>Then paste its client ID and secret under <a href="#settings" data-go="settings">Settings › File sources</a>. People then connect their own accounts here.</p>` : '<p>Ask the owner of this Kestrel to set it up. Until then, share the file as a link, or download it and upload it.</p>'}`, 'OK');
      return [];
    }
    location.href = `/api/sources/${p}/connect`; return [];
  }
  const got = [], path = [{ id: '', name: src.name }];
  let picked = new Map(), q = '';
  const done = dialog(`${src.name} · ${src.account || ''}`, `<div class="src-bar"><div id="srcPath" class="src-path"></div><input id="srcQ" type="search" placeholder="Search ${E(src.name)}"></div>
    <div id="srcList" class="src-list"><p class="muted">Loading…</p></div><p class="note small">Kestrel imports a copy (read-only access). Google Docs, Sheets and Slides come in as Word, Excel and PowerPoint.</p>
    <label class="f">Who can see the imported files<select name="visibility">${Object.entries(VIS).map(([k, l]) => `<option value="${k}" ${k === 'team' ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`, 'Import selected');
  const draw = async () => {
    $('#srcPath').innerHTML = path.map((x, i) => `<a href="#" data-i="${i}">${E(x.name)}</a>`).join(' › ');
    $('#srcPath').querySelectorAll('[data-i]').forEach(a => a.onclick = e => { e.preventDefault(); path.length = +a.dataset.i + 1; q = ''; $('#srcQ').value = ''; draw(); });
    $('#srcList').innerHTML = '<p class="muted">Loading…</p>';
    try {
      const r = await api(`/api/sources/${p}/list?` + new URLSearchParams({ folder: path[path.length - 1].id, q }));
      $('#srcList').innerHTML = r.items.length ? r.items.map((x, i) => x.folder ? `<a href="#" class="src-row folder" data-f="${i}">📁 ${E(x.name)}</a>`
        : `<label class="src-row"><input type="checkbox" data-x="${i}" ${picked.has(x.id) ? 'checked' : ''}> ${E(x.name)} <span class="muted small">${x.size ? size(x.size) : ''}</span></label>`).join('') : '<p class="muted">Nothing here.</p>';
      $('#srcList').querySelectorAll('[data-f]').forEach(a => a.onclick = e => { e.preventDefault(); const it = r.items[+a.dataset.f]; path.push({ id: it.id, name: it.name }); draw(); });
      $('#srcList').querySelectorAll('[data-x]').forEach(c => c.onchange = () => { const it = r.items[+c.dataset.x]; c.checked ? picked.set(it.id, it) : picked.delete(it.id); });
    } catch (e) { $('#srcList').innerHTML = `<p class="err">${E(e.message)}</p>`; }
  };
  let t; $('#srcQ').oninput = () => { clearTimeout(t); t = setTimeout(() => { q = $('#srcQ').value.trim(); draw(); }, 350); };
  draw();
  const v = await done; if (!v || !picked.size) return [];
  for (const it of picked.values()) {
    try { got.push(await api(`/api/sources/${p}/import`, { method: 'POST', body: { id: it.id, name: it.name, mime: it.mime || '', visibility: v.visibility } })); }
    catch (e) { toast(`${it.name}: ${e.message}`, true); }
  }
  if (got.length) toast(`${got.length} imported from ${src.name}`);
  return got;
}

/* pick files from the library (or upload new ones); resolves to [{id, name, kind}] */
async function pick(selected = [], title = 'Choose files') {
  const all = await api('/api/files'); const sel = new Set(selected);
  const done = dialog(title, `<div class="row"><label class="btn">Upload from this computer<input type="file" id="pkUp" multiple hidden></label><input id="pkQ" type="search" placeholder="Filter" style="flex:1"></div>
    <div id="pkList" class="src-list"></div>`, 'Use these');
  const draw = () => {
    const q = $('#pkQ').value.trim().toLowerCase();
    $('#pkList').innerHTML = all.filter(f => !q || f.name.toLowerCase().includes(q)).map(f => `<label class="src-row"><input type="checkbox" data-id="${f.id}" ${sel.has(f.id) ? 'checked' : ''}> <span class="fk">${ICON[f.kind]}</span> ${E(f.name)} <span class="muted small">${E(detail(f))}</span></label>`).join('') || '<p class="muted">No files yet. Upload one above.</p>';
    $('#pkList').querySelectorAll('[data-id]').forEach(c => c.onchange = () => { c.checked ? sel.add(+c.dataset.id) : sel.delete(+c.dataset.id); });
  };
  $('#pkQ').oninput = draw;
  $('#pkUp').onchange = async () => { const added = await upload($('#pkUp').files); added.forEach(f => { all.unshift(f); sel.add(f.id); }); draw(); };
  draw();
  const v = await done; if (!v) return null;
  return all.filter(f => sel.has(f.id)).map(f => ({ id: f.id, name: f.name, kind: f.kind }));
}

/* the + menu of the message box */
async function menu(anchor, onAdd) {
  let m = $('#fileMenu'); if (m) { m.remove(); return; }
  const srcs = FS.sources || await sources();
  m = document.createElement('div'); m.id = 'fileMenu'; m.className = 'ks-menu file-menu';
  m.innerHTML = `<label class="fm-up"><input type="file" multiple hidden id="fmUp"><span>⤒</span> Upload from this computer</label>
    <button data-m="lib"><span>▤</span> Choose from Files</button><button data-m="link"><span>🔗</span> From a link</button><div class="ks-msep"></div>
    ${srcs.map(s => `<button data-src="${s.id}"><span>☁</span> ${E(s.name)} <small class="muted">${s.connected ? 'connected' : s.configured ? 'connect' : 'not set up'}</small></button>`).join('')}`;
  document.body.append(m);
  const r = anchor.getBoundingClientRect(); m.style.left = r.left + 'px'; m.style.bottom = (innerHeight - r.top + 6) + 'px';
  const close = () => m.remove();
  setTimeout(() => document.addEventListener('click', function h(e) { if (!m.contains(e.target)) { close(); document.removeEventListener('click', h); } }), 0);
  m.querySelector('#fmUp').onchange = async e => { close(); onAdd(await upload(e.target.files)); };
  m.querySelector('[data-m=lib]').onclick = async () => { close(); const r = await pick([], 'Attach files'); if (r) onAdd(r); };
  m.querySelector('[data-m=link]').onclick = async () => { close(); const f = await fromLink(); if (f) onAdd([f]); };
  m.querySelectorAll('[data-src]').forEach(b => b.onclick = async () => { close(); onAdd(await browse(b.dataset.src)); });
}

/* ---------------------------------------------------------------- the Files page */
R.files = () => guard($('#filesBody'), async () => {
  const [list, srcs] = await Promise.all([api('/api/files?' + new URLSearchParams({ q: FS.q, kind: FS.kind })), sources()]);
  const canEdit = f => f.owner_id === S.me.id || ['owner', 'company_admin'].includes(S.me.role);
  $('#filesBody').innerHTML = `
    <div class="drop" id="fDrop"><div><b>Drop files here</b> or <label class="link">choose files<input type="file" id="fUp" multiple hidden></label></div>
      <span class="muted">CSV, Excel (.xlsx), Word, PDF, PowerPoint, text, JSON, HTML or anything else · up to 50 MB each</span>
      <div class="row" style="justify-content:center;margin-top:10px">Who can see new files <select id="fVis">${Object.entries(VIS).map(([k, l]) => `<option value="${k}" ${k === 'team' ? 'selected' : ''}>${l}</option>`).join('')}</select></div></div>
    <div class="src-chips"><button class="btn" data-act="fileLink">🔗 From a link</button>${srcs.map(s => `<button class="btn" data-act="fileSrc" data-p="${s.id}">☁ ${E(s.name)}${s.connected ? ` <span class="chip ok">${E(s.account || 'connected')}</span>` : s.configured ? ' <span class="muted small">connect</span>' : ' <span class="muted small">not set up</span>'}</button>`).join('')}</div>
    <div class="row" style="margin:18px 0 6px"><input id="fQ" type="search" placeholder="Search files" value="${E(FS.q)}" style="flex:1"><select id="fKind"><option value="">All kinds</option>${Object.entries(KIND).map(([k, l]) => `<option value="${k}" ${FS.kind === k ? 'selected' : ''}>${l}s</option>`).join('')}</select></div>
    ${list.length ? `<div class="tw"><table class="files"><tr><th>File</th><th>What's in it</th><th class="n">Size</th><th>From</th><th>Who can see it</th><th>Added</th><th></th></tr>
      ${list.map(f => `<tr class="clickrow" data-act="filePreview" data-id="${f.id}" tabindex="0"><td><span class="fk">${ICON[f.kind]}</span> <b>${E(f.name)}</b><span class="sub">${E(f.owner || '')}</span></td>
        <td class="small">${E(detail(f))}</td><td class="n">${size(f.bytes)}</td><td class="small">${E(SRC[f.source] || f.source)}</td>
        <td>${canEdit(f) ? `<select data-vis="${f.id}" aria-label="Who can see ${E(f.name)}">${Object.entries(VIS).map(([k, l]) => `<option value="${k}" ${f.visibility === k ? 'selected' : ''}>${l}</option>`).join('')}</select>` : E(VIS[f.visibility])}</td>
        <td class="small">${when(f.created_at)}</td>
        <td class="c nowrap"><button class="btn" data-act="fileChat" data-id="${f.id}" title="Start a chat with this file attached">Chat</button><button class="btn" data-act="fileKb" data-id="${f.id}" title="Add its text to a knowledge base">To knowledge</button><a class="btn" href="/api/files/${f.id}/download" title="Download">⤓</a>${canEdit(f) ? `<button class="btn" data-act="fileDel" data-id="${f.id}" title="Delete">✕</button>` : ''}</td></tr>`).join('')}</table></div>`
      : empty('No files yet. Drop some above. Spreadsheets become tables agents can query; documents become text they can read.')}`;
  const drop = $('#fDrop');
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); }; drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = async e => { e.preventDefault(); drop.classList.remove('over'); await upload(e.dataTransfer.files, $('#fVis').value); R.files(); };
  $('#fUp').onchange = async e => { await upload(e.target.files, $('#fVis').value); R.files(); };
  let t; $('#fQ').oninput = () => { clearTimeout(t); t = setTimeout(() => { FS.q = $('#fQ').value.trim(); R.files(); }, 300); };
  $('#fKind').onchange = () => { FS.kind = $('#fKind').value; R.files(); };
  document.querySelectorAll('[data-vis]').forEach(s => { s.onclick = e => e.stopPropagation(); s.onchange = async () => { try { await api('/api/files/' + s.dataset.vis, { method: 'PATCH', body: { visibility: s.value } }); toast('Saved'); } catch (e) { toast(e.message, true); } }; });
  const h = new URLSearchParams(location.search);
  if (h.get('connected')) { toast(`${(srcs.find(s => s.id === h.get('source')) || {}).name || 'Source'} connected`); history.replaceState(null, '', location.pathname + '#files'); }
  else if (h.get('error') || h.get('source') === 'expired') { toast('The connection was not completed. Try again.', true); history.replaceState(null, '', location.pathname + '#files'); }
});

Object.assign(A, {
  async fileLink() { if (await fromLink()) R.files(); },
  async fileSrc(el) { const got = await browse(el.dataset.p); if (got.length) R.files(); },
  async fileDel(el) { if (!await dialog('Delete file', '<p>The file is deleted for everyone. Agents and chats that used it will no longer find it.</p>', 'Delete')) return; await api('/api/files/' + el.dataset.id, { method: 'DELETE' }); R.files(); },
  async fileChat(el) { const f = await api('/api/files/' + el.dataset.id); K.engine.newChat('chat'); setTimeout(() => K.files.attach([{ id: f.id, name: f.name, kind: f.kind }]), 600); },
  async fileKb(el) {
    const kbs = await api('/api/kb');
    if (!kbs.length) return toast('Create a knowledge base on the Knowledge page first', true);
    const v = await dialog('Add to a knowledge base', `<p class="note">Its text is split into passages agents can search. For spreadsheets, the Files block (SQL) usually answers better.</p><label class="f">Knowledge base<select name="kb_id">${kbs.map(k => `<option value="${k.id}">${E(k.name)}</option>`).join('')}</select></label>`, 'Add');
    if (!v) return; try { const r = await api(`/api/files/${el.dataset.id}/to-kb`, { method: 'POST', body: { kb_id: +v.kb_id } }); toast(`Added: ${r.chunks} passages`); } catch (e) { toast(e.message, true); }
  },
  async filePreview(el) {
    const f = await api('/api/files/' + el.dataset.id);
    const sheets = f.preview || [];
    const done = dialog(f.name, `<p class="muted small">${E(KIND[f.kind])} · ${size(f.bytes)} · ${E(SRC[f.source] || f.source)} · ${E(VIS[f.visibility])}</p>
      ${sheets.map(s => `<h4>${E(s.name)} <span class="muted small">first rows</span></h4><div class="tw prev"><table><tr>${s.columns.map(c => `<th>${E(c)}</th>`).join('')}</tr>${s.rows.slice(0, 12).map(r => `<tr>${r.map(v => `<td>${E(v)}</td>`).join('')}</tr>`).join('')}</table></div>`).join('')}
      ${f.kind === 'table' ? `<h4>Ask it with SQL</h4><div class="row"><input id="pvSql" placeholder="SELECT … FROM ${E((f.sheets[0] || {}).name || 'sheet').toLowerCase().replace(/\W+/g, '_')} LIMIT 20" style="flex:1"><button type="button" class="btn" id="pvRun">Run</button></div><div id="pvTables" class="muted small"></div><div id="pvOut"></div>` : ''}
      ${f.kind === 'document' ? `<pre class="code prevtext">${E(f.text.slice(0, 6000))}${f.text.length > 6000 ? '\n…' : ''}</pre>` : ''}`, 'Close');
    const run = $('#pvRun');
    if (run) run.onclick = async () => {
      try { const r = await api(`/api/files/${f.id}/query`, { method: 'POST', body: { sql: $('#pvSql').value || `SELECT * FROM ${(f.sheets[0] || {}).name.toLowerCase().replace(/\W+/g, '_')} LIMIT 20` } });
        $('#pvTables').textContent = r.tables;
        $('#pvOut').innerHTML = `<div class="tw prev"><table><tr>${r.columns.map(c => `<th>${E(c)}</th>`).join('')}</tr>${r.rows.map(x => `<tr>${x.map(v => `<td>${E(v == null ? '' : v)}</td>`).join('')}</tr>`).join('')}</table></div>${r.truncated ? '<p class="note">First 200 rows shown.</p>' : ''}`;
      } catch (e) { $('#pvOut').innerHTML = `<p class="err">${E(e.message)}</p>`; }
    };
    await done;
  },
});

/* attachments in the message box (studio.js calls K.files.attach / K.files.attached / K.files.clear) */
const ATT = [];
function chips() {
  const host = $('#engAtt'); if (!host) return;
  host.innerHTML = ATT.map((f, i) => `<span class="att"><span class="fk">${ICON[f.kind] || '◇'}</span>${E(f.name)}<button type="button" data-i="${i}" aria-label="Remove ${E(f.name)}">✕</button></span>`).join('');
  host.hidden = !ATT.length;
  host.querySelectorAll('[data-i]').forEach(b => b.onclick = () => { ATT.splice(+b.dataset.i, 1); chips(); });
}
K.files = {
  pick, browse, menu, upload,
  attach: list => { (list || []).forEach(f => { if (f && !ATT.some(a => a.id === f.id)) ATT.push({ id: f.id, name: f.name, kind: f.kind }); }); chips(); },
  attached: () => ATT.map(f => f.id), clear: () => { ATT.length = 0; chips(); }, redraw: chips,
};
})();
