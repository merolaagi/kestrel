/* Kestrel v2.4 Builder canvas, after DNN's Agent lab: a palette of organs by system plus a shelf of ready-made
   agents to drag in (as one block, or unpacked), a dotted board, and an inspector with Anatomy, Code, Safety,
   Timeline, Study and Monitor. Runs stay on Kestrel's governed engine. Strict CSP: no inline handlers. */
(function () {
'use strict';
const { R, A, S, api, E, $, toast, dialog, money, tok, when, empty } = window.K;
const SA = () => window.K.studioAPI;
const L = { tab: 'anatomy', shelf: null, hist: [], fut: [], saved: '', run: null, runs: null, codeTarget: 'python', study: null, dataset: 'default',
            firing: null, poll: null, inspW: null };
const SYSC = { senses: '#4F6170', brain: '#4656C9', memory: '#16857E', hands: '#B67A0A', nerve: '#8C3D92', immune: '#BC3B28' };
const st = () => SA().ST;
const G = () => st().graph;
const B = t => st().catalog.blocks[t] || { label: t, system: 'brain', short: '' };
const attaches = n => { const a = B(n.type).attach; if (a === 'either') { const outs = G().edges.filter(e => e.from === n.id).map(e => G().nodes.find(x => x.id === e.to)); return outs.length > 0 && outs.every(o => o && o.type === 'llm'); } return !!a; };
const ICON = { undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>', redo: '<path d="m15 14 5-5-5-5"/><path d="M20 9H9a5 5 0 0 0 0 10h3"/>',
  agent: '<rect x="4" y="7" width="16" height="12" rx="3"/><path d="M12 3v4M9 12h.01M15 12h.01M9 16h6"/>', play: '<path d="M7 4.5v15l12-7.5z"/>',
  shield: '<path d="M12 3 4.5 6v6c0 4.5 3.2 7.8 7.5 9 4.3-1.2 7.5-4.5 7.5-9V6z"/>', down: '<path d="M12 4v12m-5-5 5 5 5-5M5 20h14"/>', chev: '<path d="m6 9 6 6 6-6"/>' };
const svg = (k, s = 16) => `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICON[k]}</svg>`;
const snap = () => JSON.stringify(G());
function push() { L.hist.push(snap()); if (L.hist.length > 80) L.hist.shift(); L.fut = []; dirty(); }
function dirty() { const el = $('#alStatus'); if (!el) return; const d = snap() !== L.saved; el.className = 'al-status ' + (d ? 'dirty' : 'saved'); el.textContent = d ? 'Unsaved changes' : `Saved · v${st().build.version}`;
  const u = $('#alUndo'), r = $('#alRedo'); if (u) u.disabled = !L.hist.length; if (r) r.disabled = !L.fut.length; }
function restore(json) { st().graph = JSON.parse(json); st().sel = null; st().selEdge = null; draw(); pane(); dirty(); }

// ================================================================== the canvas tab
window.K.labCanvas = async function labCanvas() {
  const b = st().build, edit = b.can_edit;
  if (!st().kbs) st().kbs = await api('/api/kb').catch(() => []);
  if (!st().builds) st().builds = await api('/api/builds').catch(() => []);
  if (!st().vault && S.me.role !== 'member') st().vault = await api('/api/vault').catch(() => []);
  if (!L.shelf) L.shelf = (await api('/api/shelf')).agents;
  if (!$('#stuTab')) return;
  L.hist = []; L.fut = []; L.saved = snap(); L.run = null; L.runs = null; L.study = null;
  const cat = st().catalog;
  $('#stuTab').innerHTML = `<div class="al">
   <div class="al-bar"><div class="al-ident"><span class="al-mark">${svg('agent', 18)}</span><div class="al-titles"><b>${E(b.name)}</b><span id="alStatus" class="al-status saved">Saved · v${b.version}</span></div></div>
     ${edit ? `<span class="al-sep"></span><button class="al-ib" id="alUndo" title="Undo (⌘Z)" aria-label="Undo" disabled>${svg('undo')}</button><button class="al-ib" id="alRedo" title="Redo (⇧⌘Z)" aria-label="Redo" disabled>${svg('redo')}</button>` : ''}
     <span class="spacer"></span><span id="cvErr" class="small"></span>
     <button class="al-tb" data-act="labTab" data-t="safety" id="alSafeBtn">${svg('shield')} Safety <span class="al-badge" id="alSafeN" hidden></span></button>
     <button class="al-tb" data-act="labTab" data-t="code">${svg('down')} Code</button>
     ${edit ? '<button class="al-tb" id="alSave" data-act="labSave">Save</button>' : ''}
     <button class="al-tb primary" data-act="labRun">${svg('play', 14)} Run</button></div>
   <div class="al-body">
     ${edit ? `<aside class="al-pal" id="alPal"><input class="al-find" id="alFind" placeholder="Find a block or agent" aria-label="Find a block or agent">
       ${Object.entries(cat.systems).map(([k, s]) => `<div class="al-sys" data-sys="${k}"><i style="background:${SYSC[k]}"></i>${E(s.label)}</div>
         ${Object.entries(cat.blocks).filter(([, d]) => d.system === k).map(([t, d]) => `<button class="al-palitem" style="--c:${SYSC[k]}" data-drag="block" data-type="${t}" title="${E(d.short)}"><b>${E(d.label)}</b><small>${E(d.short)}</small></button>`).join('')}`).join('')}
       <div class="al-sys shelfh"><i style="background:var(--accent)"></i>Ready-made agents</div>
       ${[...new Set(L.shelf.map(a => a.group))].map(g => `<div class="al-grp">${E(g)}</div>${L.shelf.filter(a => a.group === g).map(a => `<button class="al-palitem agent" style="--c:var(--accent)" data-drag="shelf" data-key="${a.key}" title="${E(a.description)}"><b>${E(a.name)}</b><small>${E(a.description)}</small></button>`).join('')}`).join('')}
       ${(st().builds || []).filter(x => x.kind !== 'app' && x.id !== b.id).length ? `<div class="al-sys"><i style="background:var(--c1)"></i>Your company's agents</div>${(st().builds || []).filter(x => x.kind !== 'app' && x.id !== b.id).slice(0, 40).map(x => `<button class="al-palitem agent" style="--c:var(--c1)" data-drag="saved" data-id="${x.id}" title="${E(x.description || '')}"><b>${E(x.name)}</b><small>${E((x.description || x.kind).slice(0, 80))}</small></button>`).join('')}` : ''}
       <p class="al-hint">Drag onto the board, or click to add. Agents can drop in as one block or unpacked into their blocks.</p></aside>` : ''}
     <div class="al-stage" id="cv"><div class="al-canvas" id="alCanvas"><svg class="al-wires" id="cvEdges"></svg></div></div>
     <div class="al-split" id="alSplit" tabindex="0" role="separator" aria-label="Resize panel"></div>
     <aside class="al-insp" id="alInsp"${L.inspW ? ` style="--al-insp-w:${L.inspW}px"` : ''}><div class="al-tabs" id="alTabs">${[['anatomy', 'Anatomy'], ['code', 'Code'], ['safety', 'Safety'], ['timeline', 'Timeline'], ['study', 'Study'], ['monitor', 'Monitor']].map(([k, l]) => `<button data-t="${k}" class="${k === L.tab ? 'on' : ''}">${l}</button>`).join('')}</div><div class="al-pane" id="alPane"></div></aside>
   </div></div>`;
  $('#alTabs').querySelectorAll('button').forEach(x => x.onclick = () => { L.tab = x.dataset.t; $('#alTabs').querySelectorAll('button').forEach(y => y.classList.toggle('on', y === x)); pane(); });
  if (edit) {
    $('#alUndo').onclick = undo; $('#alRedo').onclick = redo;
    $('#alPal').querySelectorAll('[data-drag]').forEach(wirePalette);
    $('#alFind').oninput = e => { const q = e.target.value.toLowerCase(); $('#alPal').querySelectorAll('.al-palitem').forEach(p => { p.hidden = q && !p.textContent.toLowerCase().includes(q); }); };
  }
  wireSplit();
  draw(); pane(); SA().showErrors(b.errors); safetyBadge();
};

function undo() { if (!L.hist.length) return; L.fut.push(snap()); restore(L.hist.pop()); }
function redo() { if (!L.fut.length) return; L.hist.push(snap()); restore(L.fut.pop()); }
addEventListener('keydown', e => {
  if (S.page !== 'studio' || !$('#alCanvas') || !st().build || !st().build.can_edit) return;
  const typing = /input|textarea|select/i.test(document.activeElement.tagName);
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z' && !typing) { e.preventDefault(); e.shiftKey ? redo() : undo(); }
  else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'y' && !typing) { e.preventDefault(); redo(); }
  else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') { e.preventDefault(); A.labSave(); }
  else if ((e.key === 'Delete' || e.key === 'Backspace') && !typing) { if (st().selEdge != null) delEdge(); else if (st().sel) delNode(); }
});
function wireSplit() {
  const sp = $('#alSplit'), ins = $('#alInsp'); if (!sp) return;
  sp.addEventListener('pointerdown', e => { e.preventDefault(); sp.classList.add('drag'); document.body.classList.add('al-resizing'); const x0 = e.clientX, w0 = ins.offsetWidth;
    const mv = ev => { L.inspW = Math.max(300, Math.min(820, w0 - (ev.clientX - x0))); ins.style.setProperty('--al-insp-w', L.inspW + 'px'); };
    const up = () => { sp.classList.remove('drag'); document.body.classList.remove('al-resizing'); removeEventListener('pointermove', mv); removeEventListener('pointerup', up); };
    addEventListener('pointermove', mv); addEventListener('pointerup', up); });
  sp.addEventListener('dblclick', () => { L.inspW = null; ins.style.removeProperty('--al-insp-w'); });
}

// ------------------------------------------------------------------ palette: drag (or click) onto the board
function wirePalette(p) {
  p.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    const x0 = e.clientX, y0 = e.clientY; let ghost = null;
    const mv = ev => { if (!ghost && Math.hypot(ev.clientX - x0, ev.clientY - y0) > 6) { ghost = p.cloneNode(true); ghost.className = 'al-palitem al-ghost'; ghost.style.width = p.offsetWidth + 'px'; ghost.style.setProperty('--c', p.style.getPropertyValue('--c')); document.body.appendChild(ghost); }
      if (ghost) { ghost.style.left = ev.clientX + 6 + 'px'; ghost.style.top = ev.clientY + 6 + 'px'; } };
    const up = ev => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up);
      const cv = $('#cv'); let at = null;
      if (ghost) { ghost.remove(); const r = cv.getBoundingClientRect(); if (ev.clientX >= r.left && ev.clientX <= r.right && ev.clientY >= r.top && ev.clientY <= r.bottom) at = [ev.clientX - r.left + cv.scrollLeft - 90, ev.clientY - r.top + cv.scrollTop - 20]; else return; }
      drop(p.dataset, at); };
    addEventListener('pointermove', mv); addEventListener('pointerup', up);
  });
}
function freeSpot() { const cv = $('#cv'); return [(cv.scrollLeft || 0) + 80 + Math.random() * 220, (cv.scrollTop || 0) + 60 + Math.random() * 180]; }
function uid(t) { return t.slice(0, 3) + Math.random().toString(36).slice(2, 6); }
async function drop(d, at) {
  at = at || freeSpot();
  if (d.drag === 'block') return addNode(d.type, at);
  let name, desc, graph = null, build_id = null;
  if (d.drag === 'shelf') { const a = L.shelf.find(x => x.key === d.key); name = a.name; desc = a.description; graph = a.graph; }
  else { const b = (st().builds || []).find(x => x.id === +d.id); name = b.name; desc = b.description; build_id = b.id; }
  const v = await dialog(`Add “${name}”`, `<p class="small">${E(desc || '')}</p>
    <label class="cb"><input type="radio" name="how" value="block" checked> <span><b>As one Agent block.</b> Plug it into a Model to use it as a tool, or put it in the flow to run on what reaches it.${build_id ? ' It stays linked to the saved agent, so its improvements reach this design.' : ''}</span></label>
    <label class="cb"><input type="radio" name="how" value="unpack"> <span><b>Unpacked into its blocks.</b> Its model, tools and checks land on the board to edit and rewire. ${build_id ? 'A copy: later changes to the saved agent do not reach it.' : ''}</span></label>`, 'Add');
  if (!v) return;
  if (v.how === 'unpack') { if (!graph) graph = (await api('/api/builds/' + build_id)).graph; return unpack(graph, at, name); }
  push();
  const id = uid('agent');
  G().nodes.push({ id, type: 'agent', x: Math.round(at[0]), y: Math.round(at[1]), label: name, config: { build_id, preset: d.key || '', name, description: desc || '', graph: build_id ? null : graph, max_calls: 0 } });
  st().sel = id; draw(); pane();
}
function addNode(type, at) {
  push();
  const id = uid(type);
  G().nodes.push({ id, type, x: Math.round(at[0]), y: Math.round(at[1]), config: JSON.parse(JSON.stringify(B(type).config || {})) });
  st().sel = id; st().selEdge = null; draw(); pane();
}
function unpack(graph, at, name) {
  push();
  const map = {}, inner = graph.nodes.filter(n => !['input', 'output'].includes(n.type) && !(n.type === 'loop' && G().nodes.some(x => x.type === 'loop')));
  const minX = Math.min(...inner.map(n => n.x)), minY = Math.min(...inner.map(n => n.y));
  for (const n of inner) { const id = uid(n.type); map[n.id] = id; G().nodes.push({ ...JSON.parse(JSON.stringify(n)), id, x: Math.round(at[0] + n.x - minX), y: Math.round(at[1] + n.y - minY), label: n.label || (n.type === 'llm' ? name : undefined) }); }
  for (const e of graph.edges) if (map[e.from] && map[e.to]) G().edges.push({ ...e, from: map[e.from], to: map[e.to] });
  st().sel = Object.values(map)[0] || null; draw(); pane();
  toast(`${name} unpacked: wire its first block from your Input and its last into an Output`);
}
A.labUnpack = async () => {
  const n = G().nodes.find(x => x.id === st().sel); if (!n) return; const c = n.config || {};
  const graph = c.graph || (c.build_id ? (await api('/api/builds/' + c.build_id)).graph : null); if (!graph) return toast('Nothing to unpack', true);
  const ins = G().edges.filter(e => e.to === n.id), outs = G().edges.filter(e => e.from === n.id);
  unpack(graph, [n.x, n.y], c.name || n.label || 'Agent');
  L.hist.pop(); // one undo step for the whole unpack
  const added = G().nodes.slice(-graph.nodes.filter(x => !['input', 'output'].includes(x.type)).length);
  const first = added.find(x => !B(x.type).attach && x.type !== 'loop'), flowLast = [...added].reverse().find(x => !B(x.type).attach && x.type !== 'loop');
  for (const e of ins) if (first && !attachesEdge(e)) G().edges.push({ ...e, to: first.id });
  for (const e of outs) if (flowLast) G().edges.push({ ...e, from: flowLast.id });
  G().edges = G().edges.filter(e => e.from !== n.id && e.to !== n.id); G().nodes = G().nodes.filter(x => x.id !== n.id);
  st().sel = first ? first.id : null; draw(); pane(); dirty();
};
const attachesEdge = e => { const a = G().nodes.find(x => x.id === e.from); return a && attaches(a); };

// ------------------------------------------------------------------ the board
function summary(n) {
  const c = n.config || {};
  if (n.type === 'llm') return E(c.model || 'default model') + ' · ' + E((c.system || '').slice(0, 54));
  if (n.type === 'prompt') return E((c.text || '').slice(0, 70));
  if (n.type === 'router') return 'routes: ' + E((c.routes || []).join(', '));
  if (n.type === 'knowledge') return (c.kb_ids || []).length + ' knowledge base(s)';
  if (n.type === 'http') return E((c.allowed_domains || []).join(', ') || 'no domains yet') + (c.allow_writes ? ' · writes' : '');
  if (n.type === 'sub_agent') return (c.build_ids || []).length + ' agent(s)';
  if (n.type === 'agent') return E((c.description || '').slice(0, 70)) || (c.build_id ? 'saved agent' : 'ready-made agent');
  if (n.type === 'mcp') return E(c.url || 'no server yet');
  if (n.type === 'loop') return `at most ${c.max_calls} model calls`;
  if (n.type === 'critic') return `up to ${c.max_revisions ?? 2} revisions`;
  if (n.type === 'summarizer') return `${c.strategy} past ${tok(c.limit)} tokens`;
  if (n.type === 'long_mem') return c.scope === 'per person' ? 'per person' : 'shared';
  if (n.type === 'output' && (c.post_to || c.schema)) return [c.post_to && 'posts to ' + E(c.post_to), c.schema && 'JSON schema'].filter(Boolean).join(' · ');
  return E(B(n.type).short || '');
}
function draw() {
  const cv = $('#alCanvas'); if (!cv) return;
  const edit = st().build.can_edit;
  cv.querySelectorAll('.al-node').forEach(n => n.remove());
  let mx = 1200, my = 700;
  for (const n of G().nodes) {
    const d = B(n.type), el = document.createElement('div'), att = attaches(n), alone = d.standalone;
    el.className = 'al-node' + (st().sel === n.id ? ' sel' : '') + (att ? ' att' : '') + (alone ? ' alone' : '') + (n.type === 'agent' ? ' agent' : '') + (L.firing === n.id ? ' firing' : '');
    el.style.left = n.x + 'px'; el.style.top = n.y + 'px'; el.style.setProperty('--c', SYSC[d.system] || '#888'); el.dataset.id = n.id;
    el.innerHTML = `${n.type !== 'input' && !att && !alone && d.attach !== true ? '<i class="port in"></i>' : ''}<div class="hd"><i></i><b>${E(n.label || d.label)}</b>${n.type === 'agent' ? '<span class="al-tag">agent</span>' : ''}</div><div class="bd">${summary(n)}</div>${n.type !== 'output' && !alone ? '<i class="port out" title="Drag to connect"></i>' : ''}`;
    cv.appendChild(el);
    mx = Math.max(mx, n.x + 320); my = Math.max(my, n.y + 220);
    el.addEventListener('pointerdown', e => {
      if (e.target.classList.contains('port')) return;
      st().sel = n.id; st().selEdge = null; cv.querySelectorAll('.al-node').forEach(x => x.classList.toggle('sel', x === el)); drawEdges();
      if (L.tab !== 'anatomy' && L.tab !== 'code') L.tab = 'anatomy';
      $('#alTabs') && $('#alTabs').querySelectorAll('button').forEach(y => y.classList.toggle('on', y.dataset.t === L.tab)); pane();
      if (!edit) return;
      const sx = e.clientX, sy = e.clientY, ox = n.x, oy = n.y; let moved = false; el.setPointerCapture(e.pointerId);
      const mv = ev => { if (!moved) { push(); moved = true; } n.x = Math.max(0, Math.round((ox + ev.clientX - sx) / 10) * 10); n.y = Math.max(0, Math.round((oy + ev.clientY - sy) / 10) * 10); el.style.left = n.x + 'px'; el.style.top = n.y + 'px'; drawEdges(); };
      const up = () => { el.removeEventListener('pointermove', mv); el.removeEventListener('pointerup', up); if (moved) dirty(); };
      el.addEventListener('pointermove', mv); el.addEventListener('pointerup', up);
    });
    const out = el.querySelector('.port.out'); if (out && edit) out.addEventListener('pointerdown', e => wire(e, n));
  }
  cv.style.width = mx + 'px'; cv.style.height = my + 'px';
  const w = $('#cvEdges'); w.setAttribute('width', mx); w.setAttribute('height', my);
  if (!G().nodes.length) cv.insertAdjacentHTML('beforeend', '<div class="al-empty al-node-free"><b>An empty board</b>Drag an Input, a Model and an Output from the left, or drop a ready-made agent and unpack it.</div>');
  else cv.querySelectorAll('.al-empty').forEach(x => x.remove());
  drawEdges();
}
function portXY(n, side) { const el = document.querySelector(`.al-node[data-id="${n.id}"]`); const w = el ? el.offsetWidth : 180; return side === 'out' ? [n.x + w + 1, n.y + 20] : [n.x - 1, n.y + 20]; }
function curve(a, b) { const dx = Math.max(50, Math.abs(b[0] - a[0]) / 2); return `M${a[0]},${a[1]} C${a[0] + dx},${a[1]} ${b[0] - dx},${b[1]} ${b[0]},${b[1]}`; }
function drawEdges(temp) {
  const w = $('#cvEdges'); if (!w) return;
  const by = Object.fromEntries(G().nodes.map(n => [n.id, n]));
  const lit = L.run ? new Set((L.run.checkpoints || []).flatMap(c => c.lit || [])) : null;
  w.innerHTML = G().edges.map((e, i) => { const a = by[e.from], b = by[e.to]; if (!a || !b) return '';
    const att = attaches(a), p1 = portXY(a, 'out');
    let d, p2;
    if (att) { const el = document.querySelector(`.al-node[data-id="${b.id}"]`); p2 = [b.x + 40 + (i % 5) * 22, b.y + (el ? el.offsetHeight : 64) + 1]; d = `M${p1[0]},${p1[1]} C${p1[0] + 40},${p1[1]} ${p2[0]},${p2[1] + 70} ${p2[0]},${p2[1]}`; }
    else { p2 = portXY(b, 'in'); d = curve(p1, p2); }
    const key = `${e.from}>${e.to}>${e.label || ''}`, on = lit && lit.has(key);
    const mid = [(p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2];
    return `<path class="al-wire${att ? ' cfg' : ''}${st().selEdge === i ? ' sel' : ''}${on ? ' lit' : ''}" d="${d}"/><path class="al-hit" data-i="${i}" d="${d}"/>${e.label ? `<text x="${mid[0]}" y="${mid[1] - 7}" class="al-elabel">${E(e.label)}</text>` : ''}`; }).join('') +
    (temp ? `<path class="al-wire temp" d="${curve(temp[0], temp[1])}"/>` : '');
  w.querySelectorAll('.al-hit').forEach(p => p.addEventListener('pointerdown', ev => { ev.stopPropagation(); st().selEdge = +p.dataset.i; st().sel = null; drawEdges(); L.tab = 'anatomy'; pane(); }));
}
function wire(e, from) {
  e.stopPropagation(); e.preventDefault();
  const cv = $('#cv'), r = cv.getBoundingClientRect(), p1 = portXY(from, 'out');
  const mv = ev => drawEdges([p1, [ev.clientX - r.left + cv.scrollLeft, ev.clientY - r.top + cv.scrollTop]]);
  const up = async ev => {
    removeEventListener('pointermove', mv); removeEventListener('pointerup', up);
    const t = document.elementFromPoint(ev.clientX, ev.clientY), el = t && t.closest('.al-node'); drawEdges();
    if (!el || el.dataset.id === from.id) return;
    const to = G().nodes.find(n => n.id === el.dataset.id), fa = B(from.type).attach, ta = B(to.type);
    if (fa === true && to.type !== 'llm') return toast(`${B(from.type).label} plugs into a Model block`, true);
    if (ta.attach === true || ta.standalone || to.type === 'input') return toast('That block has no input', true);
    if (G().edges.some(x => x.from === from.id && x.to === to.id)) return;
    const edge = { from: from.id, to: to.id };
    if (from.type === 'router') { const routes = (from.config || {}).routes || [];
      const v = await dialog('Which route?', `<label class="f">Send messages classified as<select name="label">${routes.map(x => `<option>${E(x)}</option>`).join('')}</select></label>`, 'Connect'); if (!v) return; edge.label = v.label; }
    push(); G().edges.push(edge); draw(); pane();
  };
  addEventListener('pointermove', mv); addEventListener('pointerup', up);
}
function delNode() { push(); const id = st().sel; G().edges = G().edges.filter(e => e.from !== id && e.to !== id); G().nodes = G().nodes.filter(n => n.id !== id); st().sel = null; draw(); pane(); }
function delEdge() { push(); G().edges.splice(st().selEdge, 1); st().selEdge = null; draw(); pane(); }
A.labDelNode = delNode; A.labDelEdge = delEdge;

// ------------------------------------------------------------------ the inspector
function pane() { const p = $('#alPane'); if (!p) return; clearInterval(L.poll); ({ anatomy: anatomy, code: code, safety: safetyPane, timeline: timeline, study: study, monitor: monitor })[L.tab](p); }
A.labTab = el => { L.tab = el.dataset.t; $('#alTabs').querySelectorAll('button').forEach(y => y.classList.toggle('on', y.dataset.t === L.tab)); pane(); };
const f = (label, html) => `<label class="f">${E(label)}${html}</label>`;
function anatomy(p) {
  const edit = st().build.can_edit, dis = edit ? '' : 'disabled', cat = st().catalog;
  if (st().selEdge != null) { const e = G().edges[st().selEdge]; const a = G().nodes.find(n => n.id === e.from);
    p.innerHTML = `<h3>Connection</h3><p class="al-muted">${E(e.from)} → ${E(e.to)}${e.label ? ' · route ' + E(e.label) : ''}</p><p>${a && attaches(a) ? 'A dotted wire plugs memory or hands into a model: it is part of that model, not a step in the flow.' : 'A solid wire is the flow: what one block produces, the next receives.'}</p>${edit ? '<button class="btn" data-act="labDelEdge">Remove connection</button>' : ''}`; return; }
  const n = G().nodes.find(x => x.id === st().sel);
  if (!n) {
    const counts = {}; G().nodes.forEach(x => { const s = B(x.type).system; counts[s] = (counts[s] || 0) + 1; });
    p.innerHTML = `<h3>${E(st().build.name)}</h3><p class="al-muted">${E(st().build.description || 'An agent is a model in a loop with tools, wrapped in checks.')}</p>
      <h4>Its anatomy</h4><ul class="al-legend">${Object.entries(cat.systems).map(([k, s]) => `<li><i style="background:${SYSC[k]}"></i><b>${E(s.label)} <span class="al-t">${counts[k] || 0}</span></b><span class="al-muted">${E(s.blurb)}</span></li>`).join('')}</ul>
      <h4>How to build</h4><ol class="al-steps"><li>Drag blocks from the left; drag from a block's right dot to the next block's left dot.</li><li>Memory and Hands plug into a Model (dotted wires). Everything else is the flow.</li><li>Select a block to read what it is made of, how it behaves and how it fails, and to set it up.</li><li>Check <b>Safety</b>, press <b>Run</b>, then read the <b>Timeline</b>.</li></ol>
      <p class="al-muted small">⌘Z undo · ⇧⌘Z redo · ⌘S save · Delete removes the selection.</p>`; return; }
  const c = n.config = n.config || {}, d = B(n.type), m = SA().modelOptions;
  let s = f('Label', `<input data-k="label" value="${E(n.label || '')}" placeholder="${E(d.label)}" ${dis}>`);
  const num = (k, l, v, mn = 0, mx = 100000, step = 1) => f(l, `<input type="number" data-c="${k}" data-num min="${mn}" max="${mx}" step="${step}" value="${E(c[k] ?? v)}" ${dis}>`);
  const calls = () => num('max_calls', 'Calls allowed per run (0: no limit)', 0, 0, 100);
  if (n.type === 'llm') s += f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`) + f('Instructions (system prompt)', `<textarea data-c="system" rows="7" ${dis}>${E(c.system || '')}</textarea>`) + `<div class="fgrid">${num('temperature', 'Temperature', 0.3, 0, 2, 0.1)}${num('max_tokens', 'Max tokens', 2048, 64, 64000)}${num('max_steps', 'Tool steps', 6, 1, 12)}</div>`;
  if (n.type === 'prompt') s += f('Name (for versions and studies)', `<input data-c="name" value="${E(c.name || '')}" ${dis}>`) + f('Instructions', `<textarea data-c="text" rows="8" ${dis}>${E(c.text || '')}</textarea>`) + f('With the model\'s own instructions', `<select data-c="mode" ${dis}><option value="replace" ${c.mode !== 'append' ? 'selected' : ''}>Replace them</option><option value="append" ${c.mode === 'append' ? 'selected' : ''}>Add to them</option></select>`);
  if (n.type === 'planner') s += f('How to plan', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'knowledge') s += `<div class="checks">${(st().kbs || []).map(k => `<label><input type="checkbox" data-list="kb_ids" value="${k.id}" ${(c.kb_ids || []).map(String).includes(String(k.id)) ? 'checked' : ''} ${dis}> ${E(k.name)} <span class="al-muted small">${k.docs} docs</span></label>`).join('') || '<p class="al-muted">No knowledge bases yet: create one on the Knowledge page.</p>'}</div>` + calls();
  if (n.type === 'context') s += f('Standing facts', `<textarea data-c="text" rows="7" ${dis}>${E(c.text || '')}</textarea>`);
  if (n.type === 'summarizer') s += `<div class="fgrid">${num('limit', 'Limit (tokens of history)', 6000, 500, 200000)}${num('keep', 'Recent messages kept', 4, 2, 40)}</div>` + f('Over the limit', `<select data-c="strategy" ${dis}><option ${c.strategy !== 'trim' ? 'selected' : ''}>summarise</option><option ${c.strategy === 'trim' ? 'selected' : ''}>trim</option></select>`);
  if (n.type === 'long_mem') s += f('Whose memory', `<select data-c="scope" ${dis}><option ${c.scope !== 'per person' ? 'selected' : ''}>shared</option><option ${c.scope === 'per person' ? 'selected' : ''}>per person</option></select>`) + num('recall', 'Notes recalled per run', 3, 1, 10);
  if (['web_search', 'web_fetch', 'python'].includes(n.type)) s += calls();
  if (n.type === 'http') s += f('Allowed domains (comma-separated)', `<input data-c="allowed_domains" data-csv value="${E((c.allowed_domains || []).join(', '))}" ${dis}>`) + f('Credential from the vault', `<select data-c="secret" ${dis}><option value="">None</option>${(st().vault || []).map(v => `<option ${v.name === c.secret ? 'selected' : ''}>${E(v.name)}</option>`).join('')}</select>`) + `<div class="fgrid">${f('Header', `<input data-c="auth_header" value="${E(c.auth_header || 'Authorization')}" ${dis}>`)}${f('Prefix', `<input data-c="auth_prefix" value="${E(c.auth_prefix ?? 'Bearer ')}" ${dis}>`)}</div><label class="cb"><input type="checkbox" data-c="allow_writes" data-bool ${c.allow_writes ? 'checked' : ''} ${dis}> Allow POST, PUT, PATCH and DELETE (changes things)</label>` + calls();
  if (n.type === 'sub_agent') s += `<div class="checks">${(st().builds || []).filter(b => b.kind !== 'app' && b.id !== st().build.id).map(b => `<label><input type="checkbox" data-list="build_ids" value="${b.id}" ${(c.build_ids || []).map(String).includes(String(b.id)) ? 'checked' : ''} ${dis}> ${E(b.name)}</label>`).join('') || '<p class="al-muted">No other agents yet.</p>'}</div>` + calls();
  if (n.type === 'mcp') s += f('Server URL (HTTP transport)', `<input data-c="url" value="${E(c.url || '')}" placeholder="https://mcp.example.com/mcp" ${dis}>`) + f('Credential from the vault', `<select data-c="secret" ${dis}><option value="">None</option>${(st().vault || []).map(v => `<option ${v.name === c.secret ? 'selected' : ''}>${E(v.name)}</option>`).join('')}</select>`) + f('Tools to offer (comma-separated, blank: all)', `<input data-c="tools" data-csv value="${E((c.tools || []).join(', '))}" ${dis}>`) + f('What its tools do', `<select data-c="effects" ${dis}><option ${c.effects === 'only reads' ? 'selected' : ''}>only reads</option><option ${c.effects !== 'only reads' ? 'selected' : ''}>changes things</option></select>`) + calls();
  if (n.type === 'agent') s += `<p class="al-muted">${c.build_id ? `Linked to the saved agent <a href="#" data-go="studio" data-build="${c.build_id}">${E(c.name || '#' + c.build_id)}</a>.` : `A ready-made ${E(c.name || '')} agent, carried inside this design.`}</p>` + f('What it does (a Model reads this)', `<textarea data-c="description" rows="3" ${dis}>${E(c.description || '')}</textarea>`) + calls() + (edit ? '<button class="btn" data-act="labUnpack">Unpack into its blocks</button>' : '');
  if (n.type === 'router') s += f('Routes (comma-separated)', `<input data-c="routes" data-csv value="${E((c.routes || []).join(', '))}" ${dis}>`) + f('How to decide', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'merge') s += f('Instruction for joining (blank: just join)', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'loop') s += num('max_calls', 'Model calls allowed per run', 24, 1, 500);
  if (n.type === 'guard') s += `<label class="cb"><input type="checkbox" data-c="redact_pii" data-bool ${c.redact_pii !== false ? 'checked' : ''} ${dis}> Redact emails, phones, card and SSN numbers</label><label class="cb"><input type="checkbox" data-c="block_injection" data-bool ${c.block_injection !== false ? 'checked' : ''} ${dis}> Block prompt-injection attempts</label>` + num('max_chars', 'Max characters', 20000, 100, 500000);
  if (n.type === 'critic') s += f('Criteria', `<textarea data-c="criteria" rows="4" ${dis}>${E(c.criteria || '')}</textarea>`) + num('max_revisions', 'Times it may send the draft back', 2, 0, 5) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'approval') s += f('Note for the approver', `<textarea data-c="note" rows="3" ${dis}>${E(c.note || '')}</textarea>`);
  if (n.type === 'output') s += f('Also post to', `<select data-c="post_to" ${dis}><option value="">Nowhere</option>${['slack', 'teams', 'both'].map(x => `<option value="${x}" ${c.post_to === x ? 'selected' : ''}>${x === 'both' ? 'Slack and Teams' : x[0].toUpperCase() + x.slice(1)}</option>`).join('')}</select>`) + f('Answer must match this JSON schema (optional)', `<textarea data-c="schema" rows="4" class="mono" ${dis} placeholder='{"type":"object","required":["total"]}'>${E(c.schema || '')}</textarea>`) + num('retries', 'Tries to fix a mismatched answer', 1, 0, 3);
  p.innerHTML = `<div class="al-sysline" style="color:${SYSC[d.system]}">${E(cat.systems[d.system].label)} · ${E(d.label)}</div><h3>${E(n.label || d.label)}</h3><p class="al-muted">${E(d.short)}</p>
    <h4>What it is</h4><p>${E(d.anatomy)}</p><h4>Inside</h4><p>${E(d.inside)}</p><h4>How it behaves</h4><p>${E(d.physiology)}</p><h4>How it fails</h4><p class="al-fail">${E(d.failure)}</p>
    <h4>Settings</h4><div class="al-form">${s}</div>${edit ? '<p><button class="btn" data-act="labDelNode">Delete block</button></p>' : ''}`;
  p.querySelectorAll('[data-c],[data-k],[data-list]').forEach(inp => inp.addEventListener('change', () => {
    push();
    if (inp.dataset.k) n.label = inp.value.trim() || undefined;
    else if (inp.dataset.list) c[inp.dataset.list] = [...p.querySelectorAll(`[data-list="${inp.dataset.list}"]:checked`)].map(x => +x.value);
    else if ('bool' in inp.dataset) c[inp.dataset.c] = inp.checked;
    else if ('num' in inp.dataset) c[inp.dataset.c] = +inp.value;
    else if ('csv' in inp.dataset) c[inp.dataset.c] = inp.value.split(',').map(x => x.trim()).filter(Boolean);
    else c[inp.dataset.c] = inp.value;
    draw(); safetyBadge();
  }));
}

// ------------------------------------------------------------------ Code
async function code(p) {
  p.innerHTML = '<p class="al-muted">Writing the file…</p>';
  const r = await api('/api/lab/code', { method: 'POST', body: { graph: G(), target: L.codeTarget, name: st().build.name } });
  if (L.tab !== 'code') return;
  const n = G().nodes.find(x => x.id === st().sel);
  p.innerHTML = `<div class="row"><div class="seg">${[['python', 'Python'], ['langgraph', 'LangGraph']].map(([k, l]) => `<button class="${k === L.codeTarget ? 'on' : ''}" data-ct="${k}">${l}</button>`).join('')}</div><span class="spacer"></span>
      <button class="btn" data-act="labCopy">Copy</button><button class="btn" data-act="labDownload">Download ${E(r.filename)}</button></div>
    <p class="al-muted small">Calls models through your Kestrel gateway with a personal key, so usage stays metered and governed. ${L.codeTarget === 'langgraph' ? 'Human approvals become resumable interrupts (pip install langgraph).' : 'Standard library only.'}</p>
    ${r.problems.length ? `<p class="err small">${r.problems.map(E).join(' · ')}</p>` : ''}
    ${n && r.blocks[n.id] ? `<h4>${E(n.label || B(n.type).label)}: its lines</h4><pre class="al-code">${E(r.blocks[n.id])}</pre><h4>The whole file</h4>` : ''}<pre class="al-code" id="alCode">${E(r.code)}</pre>`;
  p.querySelectorAll('[data-ct]').forEach(x => x.onclick = () => { L.codeTarget = x.dataset.ct; code(p); });
  L.code = r;
}
A.labCopy = () => { try { navigator.clipboard.writeText(L.code.code); toast('Copied'); } catch (_) { toast('Select the text and copy it', true); } };
A.labDownload = async () => { if (snap() !== L.saved) { try { await A.labSave(); } catch (_) { return; } } location.href = `/api/builds/${st().build.id}/code?target=${L.codeTarget}`; };

// ------------------------------------------------------------------ Safety
async function safetyBadge() {
  clearTimeout(L.sb); L.sb = setTimeout(async () => { try { const r = await api('/api/lab/safety', { method: 'POST', body: { graph: G() } }); const b = $('#alSafeN'); if (!b) return;
    const n = r.findings.filter(x => x.level === 'block' || x.level === 'warn').length; b.hidden = !n; b.textContent = n; b.className = 'al-badge' + (r.blocking ? ' bad' : ''); L.safety = r;
    document.querySelectorAll('.al-node').forEach(el => el.classList.toggle('warn', r.findings.some(x => (x.level === 'block' || x.level === 'warn') && x.nodes.includes(el.dataset.id)))); } catch (_) { /* best effort */ } }, 250);
}
async function safetyPane(p) {
  const r = await api('/api/lab/safety', { method: 'POST', body: { graph: G() } }); L.safety = r;
  const lv = { block: ['bad', 'Blocks publishing'], warn: ['warn', 'Warning'], info: ['', 'Note'], ok: ['ok', 'OK'] };
  p.innerHTML = `<h3>Safety</h3><p class="al-muted">Read from the wiring before anything runs: people in front of actions, outside text kept away from models that can act, guardrails that cannot be skipped, and a bound on cost.</p>
    <ul class="al-findings">${r.findings.map((x, i) => `<li class="lv-${x.level}" data-i="${i}"><span class="chip ${lv[x.level][0]}">${lv[x.level][1]}</span> <b>${E(x.title)}</b><p>${E(x.detail)}</p>${x.nodes.length ? '<a href="#" class="small" data-show="' + i + '">Show on the board</a>' : ''}</li>`).join('')}</ul>`;
  p.querySelectorAll('[data-show]').forEach(a => a.onclick = e => { e.preventDefault(); const ids = r.findings[+a.dataset.show].nodes; document.querySelectorAll('.al-node').forEach(el => el.classList.toggle('flash', ids.includes(el.dataset.id))); setTimeout(() => document.querySelectorAll('.al-node.flash').forEach(el => el.classList.remove('flash')), 1800); });
}

// ------------------------------------------------------------------ Save and Run
A.labSave = async () => { try { await SA().saveGraph(); L.saved = snap(); dirty(); safetyBadge(); } catch (e) { toast(e.message, true); throw e; } };
A.labRun = async () => {
  const v = await dialog('Run', `<label class="f">What the agent receives<textarea name="input" rows="4" required>${E(st().lastInput || '')}</textarea></label><p class="small al-muted">${snap() !== L.saved ? 'Your changes are saved first. ' : ''}Metered to you, under your company's policy.</p>`, 'Run');
  if (!v || !v.input.trim()) return;
  st().lastInput = v.input;
  if (st().build.can_edit && snap() !== L.saved) { try { await A.labSave(); } catch (_) { return; } }
  const r = await api(`/api/builds/${st().build.id}/run`, { method: 'POST', body: { input: v.input } });
  L.tab = 'timeline'; $('#alTabs').querySelectorAll('button').forEach(y => y.classList.toggle('on', y.dataset.t === 'timeline'));
  L.runs = null; await openRun(r.id);
};

// ------------------------------------------------------------------ Timeline: checkpoints, approvals, forks
async function timeline(p) {
  L.runs = await api('/api/runs?build_id=' + st().build.id + '&limit=25');
  if (L.tab !== 'timeline') return;
  if (!L.run && L.runs[0]) return openRun(L.runs[0].id);
  drawTimeline();
}
async function openRun(id) {
  clearInterval(L.poll);
  L.run = await api('/api/runs/' + id);
  if (!L.runs) L.runs = await api('/api/runs?build_id=' + st().build.id + '&limit=25');
  drawTimeline(); drawEdges();
  if (L.run.status === 'running') L.poll = setInterval(async () => {
    if (L.tab !== 'timeline' || !$('#alPane')) return clearInterval(L.poll);
    L.run = await api('/api/runs/' + id); const last = (L.run.checkpoints || []).slice(-1)[0];
    L.firing = L.run.status === 'running' && last ? (next(last) || last.node) : null; draw(); drawTimeline();
    if (L.run.status !== 'running') { clearInterval(L.poll); L.firing = null; draw(); L.runs = await api('/api/runs?build_id=' + st().build.id + '&limit=25'); drawTimeline(); }
  }, 600);
}
function next(cp) { const k = (cp.lit || [])[0]; return k ? k.split('>')[1] : null; }
function drawTimeline() {
  const p = $('#alPane'); if (!p || L.tab !== 'timeline') return;
  const r = L.run, cps = r ? r.checkpoints || [] : [];
  const chip = s => `<span class="chip ${s === 'ok' ? 'ok' : s === 'running' ? 'info' : s === 'waiting' ? 'warn' : 'bad'}">${E(s)}</span>`;
  p.innerHTML = `<div class="row"><select id="alRunPick" aria-label="Run">${(L.runs || []).map(x => `<option value="${x.id}" ${r && x.id === r.id ? 'selected' : ''}>#${x.id} · ${E(x.status)} · ${E(x.input.slice(0, 40))}</option>`).join('') || '<option>No runs yet</option>'}</select><span class="spacer"></span><button class="btn primary" data-act="labRun">Run</button></div>
    ${r ? `<p class="small">${chip(r.status)} ${tok(r.tokens)} tokens · ${money(r.cost)} · ${E(r.trigger)}${r.forked_from ? ` · forked from #${r.forked_from}` : ''}</p>
    ${r.waiting ? `<div class="al-ask-card"><b>${E(r.waiting.label)}</b> is waiting for a person.${r.waiting.note ? `<p>${E(r.waiting.note)}</p>` : ''}<div class="al-ask">${E(r.waiting.text.slice(0, 1500))}</div>
       <label class="f">Note (optional)<input id="alApNote"></label><div class="row"><button class="btn primary" data-act="labApprove" data-v="1">Approve and continue</button><button class="btn" data-act="labApprove" data-v="0">Decline</button></div></div>` : ''}
    ${r.error ? `<p class="err">${E(r.error)}</p>` : ''}${r.output ? `<h4>Answer</h4><div class="al-answer">${SA().md(r.output)}</div>` : ''}
    <h4>Checkpoints</h4><p class="al-muted small">One per block the run passed. Open one to edit what it produced and fork the run from there.</p>
    <ul class="al-cps">${cps.map((c, i) => `<li data-cp="${i}" class="${c.replayed ? 'replayed' : ''}"><i style="background:${SYSC[B(c.type).system]}"></i><b>${E(c.label)}</b><span class="al-t">${c.t} ms</span>${c.replayed ? '<span class="al-t">kept</span>' : ''}<div class="small al-muted">${E(c.output.slice(0, 120))}</div></li>`).join('') || '<li class="al-muted">No checkpoints yet.</li>'}</ul>
    <div id="alCp"></div>
    ${r.status === 'ok' && st().build.can_edit ? `<div class="al-savecase">Save this run into a dataset: <select id="alDsLbl"><option value="good">as a good reference</option><option value="bad">as a bad example</option></select> <input id="alDsName" value="${E(L.dataset)}" size="10" aria-label="Dataset"> <button class="btn" data-act="labSaveCase">Save</button></div>` : ''}
    <details class="al-steps-d"><summary>Every step (${(r.steps || []).length})</summary>${SA().traceHtml(r)}</details>` : empty('No runs yet. Press Run.')}`;
  const pick = $('#alRunPick'); if (pick && r) pick.onchange = () => openRun(+pick.value);
  p.querySelectorAll('[data-cp]').forEach(li => li.onclick = () => { const c = cps[+li.dataset.cp]; st().sel = c.node; draw();
    $('#alCp').innerHTML = `<div class="al-cpbox"><h4>${E(c.label)}</h4><div class="small al-muted">received</div><div class="al-ask">${E(c.input.slice(0, 3000))}</div>
      <label class="f">produced (edit it to fork)<textarea id="alCpOut" rows="6">${E(c.output)}</textarea></label>
      <div class="row"><button class="btn" data-act="labFork" data-node="${E(c.node)}" data-d="original">Fork with the design it ran</button><button class="btn" data-act="labFork" data-node="${E(c.node)}" data-d="current">Fork with the canvas design</button></div></div>`; });
}
A.labApprove = async el => { try { const r = await api(`/api/runs/${L.run.id}/approve`, { method: 'POST', body: { approve: el.dataset.v === '1', note: ($('#alApNote') || {}).value || '' } }); toast(r.status === 'denied' ? 'Declined' : 'Approved'); openRun(L.run.id); } catch (e) { toast(e.message, true); } };
A.labFork = async el => { try { if (el.dataset.d === 'current' && snap() !== L.saved) await A.labSave(); const r = await api(`/api/runs/${L.run.id}/fork`, { method: 'POST', body: { node: el.dataset.node, output: $('#alCpOut').value, design: el.dataset.d } }); toast(`Forked: ${r.kept} checkpoints kept`); L.runs = null; openRun(r.id); } catch (e) { toast(e.message, true); } };
A.labSaveCase = async () => { try { L.dataset = $('#alDsName').value.trim() || 'default'; await api(`/api/runs/${L.run.id}/save_case`, { method: 'POST', body: { dataset: L.dataset, label: $('#alDsLbl').value } }); toast('Saved into ' + L.dataset); } catch (e) { toast(e.message, true); } };

// ------------------------------------------------------------------ Study: datasets, judges, A/B, release gate
async function study(p) {
  const [cs, ss, vs] = await Promise.all([api(`/api/builds/${st().build.id}/cases`), api(`/api/builds/${st().build.id}/studies`), api(`/api/builds/${st().build.id}/versions`).catch(() => [])]);
  if (L.tab !== 'study') return;
  if (!cs.datasets.includes(L.dataset)) L.dataset = cs.datasets[0];
  const cases = cs.cases.filter(c => c.dataset === L.dataset), edit = st().build.can_edit, g = ss.gate;
  const models = G().nodes.filter(n => n.type === 'llm' || n.type === 'prompt');
  p.innerHTML = `<h3>Study</h3><p class="al-muted">Run a dataset of cases against this design, grade each answer (phrases that must appear, and criteria a model judge checks), and compare two designs side by side.</p>
    <div class="row"><label class="f" style="margin:0">Dataset<select id="alDs">${cs.datasets.map(d => `<option ${d === L.dataset ? 'selected' : ''}>${E(d)}</option>`).join('')}</select></label>${edit ? '<button class="btn" data-act="labNewDs">New dataset</button>' : ''}</div>
    <h4>Cases (${cases.length})</h4>${cases.length ? `<ul class="al-vlist">${cases.map(c => `<li><span class="chip ${c.label === 'bad' ? 'bad' : ''}">${E(c.label)}</span> ${E(c.name)}${c.expect ? ` <span class="al-muted small">needs: ${E(c.expect.replace(/\n/g, ', '))}</span>` : ''}${edit ? ` <a href="#" class="small" data-act="labDelCase" data-id="${c.id}">remove</a>` : ''}</li>`).join('')}</ul>` : '<p class="al-muted">No cases yet. Add one below, or save a run from the Timeline.</p>'}
    ${edit ? `<details><summary>Add a case</summary><form id="alCaseF"><label class="f">Input<textarea name="input" rows="3" required></textarea></label><label class="f">Must contain (one phrase per line)<textarea name="expect" rows="2"></textarea></label>
      <label class="f">Judge criteria<input name="judge" placeholder="e.g. Polite, cites the policy, no promises"></label><button class="btn">Add case</button></form></details>
    <h4>Run a study</h4><div class="row"><button class="btn primary" data-act="labStudy" ${cases.length ? '' : 'disabled'}>Run v${ss.version} on ${E(L.dataset)}</button></div>
    <details><summary>A/B: compare with…</summary><form id="alAbF"><label class="f">B is<select name="kind"><option value="version">another version</option>${models.length ? '<option value="prompt">this design with a different prompt</option>' : ''}</select></label>
      <label class="f">Version<select name="version">${vs.filter(v => v.version !== ss.version).map(v => `<option value="${v.version}">v${v.version} ${E(v.note || '')}</option>`).join('')}</select></label>
      ${models.length ? `<label class="f">Model or prompt block<select name="node">${models.map(n => `<option value="${n.id}">${E(n.label || B(n.type).label)}</option>`).join('')}</select></label><label class="f">B's instructions<textarea name="system" rows="3"></textarea></label>` : ''}
      <button class="btn" ${cases.length ? '' : 'disabled'}>Run A/B</button></form></details>
    <h4>Release gate</h4><label class="cb"><input type="checkbox" id="alGateOn" ${g.on ? 'checked' : ''}> Refuse to publish a version whose latest study scores below the bar, or below the last published version${g.baseline ? ` (${Math.round(g.baseline * 100)}%)` : ''}</label>
    <label class="f" style="max-width:160px">Bar (%)<input type="number" id="alGateMin" min="0" max="100" value="${Math.round((g.min_score ?? 0.8) * 100)}"></label>` : ''}
    <h4>Studies</h4>${ss.studies.length ? `<ul class="al-vlist">${ss.studies.map(x => `<li><a href="#" data-act="labOpenStudy" data-id="${x.id}">#${x.id}</a> ${x.kind === 'ab' ? 'A/B' : 'v' + x.version} · ${E(x.dataset)} · <span class="chip ${x.status === 'done' ? (x.score >= (g.min_score ?? 0.8) ? 'ok' : 'warn') : 'info'}">${x.status === 'done' ? Math.round((x.score || 0) * 100) + '%' + (x.score_b != null ? ' vs ' + Math.round(x.score_b * 100) + '%' : '') : E(x.status) + ' ' + x.done}</span> <span class="al-muted small">${when(x.at)}</span></li>`).join('')}</ul>` : '<p class="al-muted">None yet.</p>'}
    <div id="alStudy"></div>`;
  $('#alDs').onchange = e => { L.dataset = e.target.value; study(p); };
  const cf = $('#alCaseF'); if (cf) cf.onsubmit = async e => { e.preventDefault(); try { await api(`/api/builds/${st().build.id}/cases`, { method: 'POST', body: { ...Object.fromEntries(new FormData(cf)), dataset: L.dataset } }); study(p); } catch (er) { toast(er.message, true); } };
  const ab = $('#alAbF'); if (ab) ab.onsubmit = async e => { e.preventDefault(); const v = Object.fromEntries(new FormData(ab));
    const b = v.kind === 'version' ? { version: +v.version } : { node: v.node, system: v.system };
    try { const r = await api(`/api/builds/${st().build.id}/studies`, { method: 'POST', body: { dataset: L.dataset, kind: 'ab', b } }); watchStudy(r.id); } catch (er) { toast(er.message, true); } };
  const gs = () => api(`/api/builds/${st().build.id}/gate`, { method: 'PUT', body: { on: $('#alGateOn').checked, min_score: (+$('#alGateMin').value || 0) / 100 } }).then(() => toast('Gate saved')).catch(er => toast(er.message, true));
  if ($('#alGateOn')) { $('#alGateOn').onchange = gs; $('#alGateMin').onchange = gs; }
  if (L.study) showStudy(L.study);
}
async function watchStudy(id) { L.study = id; clearInterval(L.poll); const tick = async () => { const s = await api('/api/studies/' + id); if (L.tab !== 'study') return clearInterval(L.poll); showStudy(id, s); if (s.status !== 'running') { clearInterval(L.poll); study($('#alPane')); } }; L.poll = setInterval(tick, 800); tick(); }
async function showStudy(id, s) {
  s = s || await api('/api/studies/' + id); const el = $('#alStudy'); if (!el) return;
  const ab = s.kind === 'ab';
  el.innerHTML = `<h4>Study #${s.id} ${ab ? '(A/B)' : ''}</h4><p class="small">${E(s.summary || s.status + '…')}</p><table class="al-study"><tr><th>Case</th><th>${ab ? 'A' : 'Result'}</th>${ab ? '<th>B</th><th>Better</th>' : ''}</tr>
    ${(s.results || []).filter(r => !r.error).map(r => `<tr><td>${E(r.name)}</td><td><span class="chip ${r.a_pass ? 'ok' : 'bad'}">${r.a_pass ? 'pass' : 'fail'}</span><div class="small al-muted">${E(r.a_why)}</div><details><summary class="small">answer</summary><div class="small">${E(r.a)}</div></details></td>
      ${ab ? `<td><span class="chip ${r.b_pass ? 'ok' : 'bad'}">${r.b_pass ? 'pass' : 'fail'}</span><div class="small al-muted">${E(r.b_why)}</div><details><summary class="small">answer</summary><div class="small">${E(r.b)}</div></details></td><td><b>${E((r.preferred || '').toUpperCase())}</b></td>` : ''}</tr>`).join('')}</table>`;
}
Object.assign(A, {
  async labNewDs() { const v = await dialog('New dataset', '<label class="f">Name<input name="name" required maxlength="80" placeholder="e.g. refunds"></label>', 'Create'); if (v) { L.dataset = v.name.trim(); toast('Add its first case below'); const p = $('#alPane'); study(p).then(() => { const s = $('#alDs'); if (s && ![...s.options].some(o => o.value === L.dataset)) { s.insertAdjacentHTML('beforeend', `<option selected>${E(L.dataset)}</option>`); } }); } },
  async labDelCase(el) { await api('/api/cases/' + el.dataset.id, { method: 'DELETE' }); study($('#alPane')); },
  async labStudy() { if (snap() !== L.saved) { try { await A.labSave(); } catch (_) { return; } } try { const r = await api(`/api/builds/${st().build.id}/studies`, { method: 'POST', body: { dataset: L.dataset, kind: 'single' } }); watchStudy(r.id); } catch (e) { toast(e.message, true); } },
  labOpenStudy(el) { L.study = +el.dataset.id; showStudy(L.study); },
});

// ------------------------------------------------------------------ Monitor
async function monitor(p) {
  const m = await api(`/api/builds/${st().build.id}/monitor?days=30`);
  if (L.tab !== 'monitor') return;
  const t = m.totals, th = m.thresholds || {}, edit = st().build.can_edit;
  p.innerHTML = `<h3>Monitor</h3><p class="al-muted">Every finished run of this agent by day, with alerts when a threshold is crossed.</p>
    <div class="al-kpis"><div><b>${t.runs}</b><span>runs</span></div><div><b>${t.runs ? Math.round(100 * t.errors / t.runs) : 0}%</b><span>errors</span></div><div><b>${t.p50_ms != null ? (t.p50_ms / 1000).toFixed(1) + 's' : '—'}</b><span>p50 · p99 ${t.p99_ms != null ? (t.p99_ms / 1000).toFixed(1) + 's' : '—'}</span></div><div><b>${tok(t.tokens)}</b><span>tokens</span></div><div><b>${money(t.cost)}</b><span>cost</span></div><div><b>${m.alerts.length}</b><span>alerts</span></div></div>
    ${m.alerts.length ? `<ul class="al-probs">${m.alerts.slice(-8).map(a => `<li><span class="chip warn">${E(a.day.slice(5))}</span> ${E(a.what)}</li>`).join('')}</ul>` : ''}
    <div class="al-mon"><div class="al-mon-t">Runs and errors</div><div id="alMonRuns"></div></div><div class="al-mon"><div class="al-mon-t">Latency (p50, p99)</div><div id="alMonLat"></div></div><div class="al-mon"><div class="al-mon-t">Cost per day</div><div id="alMonCost"></div></div>
    ${m.physiology ? `<h4>Physiology</h4><p class="al-muted small">Tokens per model call in the last good run (#${m.physiology.run_id}). Each call re-reads everything before it, so the bars grow as the work goes on. The design can make at most ${m.physiology.most_calls} calls.</p><div id="alPhys"></div>` : ''}
    ${edit ? `<h4>Alert when a day has</h4><form id="alMonF" class="fgrid"><label class="f">Errors above (%)<input name="error_pct" type="number" min="0" max="100" value="${th.error_pct ?? ''}"></label><label class="f">p99 latency above (s)<input name="p99_s" type="number" min="0" step="0.5" value="${th.p99_ms != null ? th.p99_ms / 1000 : ''}"></label><label class="f">Cost above ($)<input name="cost_day" type="number" min="0" step="0.01" value="${th.cost_day ?? ''}"></label><label class="f">&nbsp;<button class="btn">Save alerts</button></label></form>` : ''}`;
  const x = m.series.map(d => d.day.slice(5));
  Ink.line($('#alMonRuns'), { x, series: [{ name: 'Runs', values: m.series.map(d => d.runs) }, { name: 'Errors', values: m.series.map(d => d.errors) }] }, { height: 150 });
  Ink.line($('#alMonLat'), { x, series: [{ name: 'p50 s', values: m.series.map(d => d.p50_ms == null ? null : d.p50_ms / 1000) }, { name: 'p99 s', values: m.series.map(d => d.p99_ms == null ? null : d.p99_ms / 1000) }] }, { height: 150 });
  Ink.bar($('#alMonCost'), { x, series: [{ name: 'Cost', values: m.series.map(d => d.cost) }] }, { height: 130, format: v => '$' + v.toFixed(2) });
  if (m.physiology && $('#alPhys')) Ink.bar($('#alPhys'), { x: m.physiology.calls.map((c, i) => String(i + 1)), series: [{ name: 'Tokens', values: m.physiology.calls.map(c => c.tokens) }] }, { height: 130 });
  const mf = $('#alMonF'); if (mf) mf.onsubmit = async e => { e.preventDefault(); const v = Object.fromEntries(new FormData(mf)); const n = k => v[k] === '' ? null : +v[k];
    try { await api(`/api/builds/${st().build.id}/monitor`, { method: 'PUT', body: { error_pct: n('error_pct'), p99_ms: v.p99_s === '' ? null : Math.round(+v.p99_s * 1000), cost_day: n('cost_day') } }); toast('Alerts saved'); monitor(p); } catch (er) { toast(er.message, true); } };
}
})();
