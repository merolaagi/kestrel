/* Kestrel v2.4 Builder canvas, after DNN's Agent lab: a palette of organs by system plus a shelf of ready-made
   agents to drag in (as one block, or unpacked), a dotted board, and an inspector with Anatomy, Code, Safety,
   Timeline, Study and Monitor. Runs stay on Kestrel's governed engine. Strict CSP: no inline handlers. */
(function () {
'use strict';
const { R, A, S, api, E, $, toast, dialog, money, tok, when, empty } = window.K;
const SA = () => window.K.studioAPI;
const L = { tab: 'anatomy', shelf: null, hist: [], fut: [], saved: '', run: null, runs: null, codeTarget: 'python', study: null, dataset: 'default',
            firing: null, poll: null, inspW: null };
const TABS = [['anatomy', 'Anatomy'], ['code', 'Code'], ['maths', 'Maths'], ['physio', 'Physiology'], ['python', 'Python'], ['safety', 'Safety'], ['timeline', 'Timeline'], ['study', 'Study'], ['evolve', 'Evolve'], ['bench', 'Benchmark'], ['monitor', 'Monitor']];
const SYSC = { senses: '#4F6170', brain: '#4656C9', memory: '#16857E', hands: '#B67A0A', nerve: '#8C3D92', immune: '#BC3B28' };
const st = () => SA().ST;
const G = () => st().graph;
const B = t => st().catalog.blocks[t] || { label: t, system: 'brain', short: '' };
const CFG = new Set(['prompt', 'context', 'summarizer', 'long_mem', 'loop']), TOOLT = new Set(['web_search', 'web_fetch', 'http', 'python', 'knowledge', 'sub_agent', 'agent', 'mcp', 'browser', 'sandbox']);
const GM = () => (G() || {}).mode === 'graph';
const attaches = n => { if (GM()) return CFG.has(n.type); const a = B(n.type).attach; if (a === 'either') { const outs = G().edges.filter(e => e.from === n.id).map(e => G().nodes.find(x => x.id === e.to)); return outs.length > 0 && outs.every(o => o && o.type === 'llm'); } return !!a; };
const ICON = { undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>', redo: '<path d="m15 14 5-5-5-5"/><path d="M20 9H9a5 5 0 0 0 0 10h3"/>',
  agent: '<rect x="4" y="7" width="16" height="12" rx="3"/><path d="M12 3v4M9 12h.01M15 12h.01M9 16h6"/>', play: '<path d="M7 4.5v15l12-7.5z"/>',
  shield: '<path d="M12 3 4.5 6v6c0 4.5 3.2 7.8 7.5 9 4.3-1.2 7.5-4.5 7.5-9V6z"/>', down: '<path d="M12 4v12m-5-5 5 5 5-5M5 20h14"/>', chev: '<path d="m6 9 6 6 6-6"/>', plus: '<path d="M12 5v14M5 12h14"/>', folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>', help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6M12 17h.01"/>',
  full: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>', save: '<path d="M5 3h11l3 3v13a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M7 3v6h8V3M7 21v-7h10v7"/>' };
const svg = (k, s = 16) => `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICON[k]}</svg>`;
const snap = () => JSON.stringify(G());
function push() { L.hist.push(snap()); if (L.hist.length > 80) L.hist.shift(); L.fut = []; dirty(); }
function dirty() { const hn = $('#alHint'); if (hn) hn.textContent = GM() ? 'Graph mode: wire a Model to a Router, the Router to tools, and each tool back to the Model. Loops are fine; the step budget bounds them.' : 'Drag onto the board, or click to add. Agents can drop in as one block or unpacked into their blocks.'; document.querySelectorAll('.al-mode button').forEach(b => b.classList.toggle('on', (b.dataset.m === 'graph') === GM())); const el = $('#alStatus'); if (!el) return; const d = snap() !== L.saved; el.className = 'al-status ' + (d ? 'dirty' : 'saved'); el.textContent = `${d ? 'Unsaved' : (st().build.status === 'published' ? 'Published' : 'Draft') + ' · v' + st().build.version} · ${G().nodes.length} block${G().nodes.length === 1 ? '' : 's'}`;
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
   <div class="al-bar"><div class="al-ident"><span class="al-mark">${svg('agent', 18)}</span><div class="al-titles"><b>${E(b.name)}</b><span id="alStatus" class="al-status saved"></span></div></div>
     <div class="al-mode" role="group" aria-label="Canvas mode"><button data-act="labMode" data-m="flow" title="Flow: blocks run left to right; tools plug into a model">Flow</button><button data-act="labMode" data-m="graph" title="Graph: a LangGraph state machine with loops drawn on the board">Graph · LangGraph</button></div>
     ${edit ? `<span class="al-sep"></span><button class="al-ib" id="alUndo" title="Undo (⌘Z)" aria-label="Undo" disabled>${svg('undo')}</button><button class="al-ib" id="alRedo" title="Redo (⇧⌘Z)" aria-label="Redo" disabled>${svg('redo')}</button><span class="al-sep"></span>
       <div class="al-menuwrap"><button class="al-tb" data-act="labMenu" data-m="new">${svg('plus', 14)} New ${svg('chev', 12)}</button><div class="al-menu" id="alMenuNew" hidden></div></div>
       <div class="al-menuwrap"><button class="al-tb" data-act="labMenu" data-m="open">${svg('folder', 14)} Open ${svg('chev', 12)}</button><div class="al-menu" id="alMenuOpen" hidden></div></div>
       <button class="al-tb quiet" data-act="labClear">${svg('trash', 14)} Clear</button>` : ''}
     <span class="spacer"></span><span id="cvErr" class="small"></span>
     <button class="al-ib" data-act="labHelp" title="How the agent lab works" aria-label="Help">${svg('help')}</button>
     <button class="al-ib" data-act="labFull" title="Full screen" aria-label="Full screen">${svg('full')}</button>
     ${edit ? '<button class="al-tb" id="alSave" data-act="labSave">' + svg('save', 14) + ' Save</button>' : ''}
     <button class="al-tb primary" data-act="labRun">${svg('play', 13)} Run</button></div>
   <div class="al-help" id="alHelp" hidden><div class="row"><b>How the agent lab works</b><span class="spacer"></span><button class="al-ib" data-act="labHelp" aria-label="Close help">✕</button></div>
     <div class="al-helpcols"><ol class="al-steps"><li><b>Build.</b> Drag blocks from the palette, or start from <b>New</b>. Drag from a block's right dot to another block's left dot to wire them.</li>
       <li><b>Read.</b> Select a block: Anatomy says what it is made of, how it behaves and how it fails; Maths gives its equation with this design's numbers.</li>
       <li><b>Check.</b> Safety reads the wiring before anything runs. Code and Python show the file this design becomes.</li>
       <li><b>Run.</b> Physiology runs it and replays the signal across the board; Timeline keeps a checkpoint per block, to edit and fork.</li>
       <li><b>Improve.</b> Study grades datasets and compares designs; Monitor charts every run.</li></ol>
       <div><p class="al-muted">Designs are saved as versions of this agent in Kestrel; runs, datasets and studies live beside it. Every model call goes through your company's gateway: metered, budgeted, and screened.</p>
       <p class="al-muted small">⌘Z undo · ⇧⌘Z redo · ⌘S save · Delete removes the selection.</p></div></div></div>
   <div class="al-body">
     ${edit ? `<aside class="al-pal" id="alPal"><input class="al-find" id="alFind" placeholder="Find a block or agent" aria-label="Find a block or agent">
       ${Object.entries(cat.systems).map(([k, s]) => `<div class="al-sys" data-sys="${k}"><i style="background:${SYSC[k]}"></i>${E(s.label)}</div>
         ${Object.entries(cat.blocks).filter(([, d]) => d.system === k).map(([t, d]) => `<button class="al-palitem" style="--c:${SYSC[k]}" data-drag="block" data-type="${t}" title="${E(d.short)}">${E(d.label)}</button>`).join('')}`).join('')}
       <div class="al-sys shelfh"><i style="background:var(--accent)"></i>Ready-made agents</div>
       ${[...new Set(L.shelf.map(a => a.group))].map(g => `<div class="al-grp">${E(g)}</div>${L.shelf.filter(a => a.group === g).map(a => `<button class="al-palitem agent" style="--c:var(--accent)" data-drag="shelf" data-key="${a.key}" title="${E(a.description)}">${E(a.name)}</button>`).join('')}`).join('')}
       ${(st().builds || []).filter(x => x.kind !== 'app' && x.id !== b.id).length ? `<div class="al-sys"><i style="background:var(--c1)"></i>Your company's agents</div>${(st().builds || []).filter(x => x.kind !== 'app' && x.id !== b.id).slice(0, 40).map(x => `<button class="al-palitem agent" style="--c:var(--c1)" data-drag="saved" data-id="${x.id}" title="${E(x.description || '')}">${E(x.name)}</button>`).join('')}` : ''}
       <p class="al-hint" id="alHint">${GM() ? 'Graph mode: wire a Model to a Router, the Router to tools, and each tool back to the Model. Loops are fine; the step budget bounds them.' : 'Drag onto the board, or click to add. Agents can drop in as one block or unpacked into their blocks.'}</p></aside>` : ''}
     <div class="al-stage" id="cv"><div class="al-canvas" id="alCanvas"><svg class="al-wires" id="cvEdges"></svg></div></div>
     <div class="al-split" id="alSplit" tabindex="0" role="separator" aria-label="Resize panel"></div>
     <aside class="al-insp" id="alInsp"${L.inspW ? ` style="--al-insp-w:${L.inspW}px"` : ''}><div class="al-tabs" id="alTabs">${TABS.map(([k, l]) => `<button data-t="${k}" class="${k === L.tab ? 'on' : ''}">${l}</button>`).join('')}</div><div class="al-pane" id="alPane"></div></aside>
   </div></div>`;
  $('#alTabs').querySelectorAll('button').forEach(x => x.onclick = () => { L.tab = x.dataset.t; $('#alTabs').querySelectorAll('button').forEach(y => y.classList.toggle('on', y === x)); pane(); });
  if (edit) {
    $('#alUndo').onclick = undo; $('#alRedo').onclick = redo;
    $('#alPal').querySelectorAll('[data-drag]').forEach(wirePalette);
    $('#alFind').oninput = e => { const q = e.target.value.toLowerCase(); $('#alPal').querySelectorAll('.al-palitem').forEach(p => { p.hidden = q && !p.textContent.toLowerCase().includes(q); }); };
  }
  wireSplit();
  draw(); pane(); SA().showErrors(b.errors); safetyBadge(); dirty();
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
  if ((graph.mode === 'graph') !== GM()) { toast(graph.mode === 'graph' ? `${name} is a graph design: open it on its own, or drop it in as one block` : `${name} is a flow design: drop it in as one block, or redraw it as a graph first`, true); return false; }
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
  if (unpack(graph, [n.x, n.y], c.name || n.label || 'Agent') === false) return;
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
  if (n.type === 'router' && GM() && c.mode !== 'classify') return 'a tool call, or done';
  if (n.type === 'llm' && GM()) return E(c.model || '') + ' · one call per visit';
  if (n.type === 'router') return 'routes: ' + E((c.routes || []).join(', '));
  if (n.type === 'knowledge') return (c.kb_ids || []).length + ' knowledge base(s)';
  if (n.type === 'http') return E((c.allowed_domains || []).join(', ') || 'no domains yet') + (c.allow_writes ? ' · writes' : '');
  if (n.type === 'sub_agent') return (c.build_ids || []).length + ' agent(s)';
  if (n.type === 'agent') return E((c.description || '').slice(0, 70)) || (c.build_id ? 'saved agent' : 'ready-made agent');
  if (n.type === 'mcp') return E(c.url || 'no server yet');
  if (n.type === 'files') return (c.files || []).length ? (c.files || []).map(id => E((L.fileNames || {})[id] || 'file ' + id)).slice(0, 3).join(', ') + ((c.files || []).length > 3 ? ` +${c.files.length - 3}` : '') : 'no files chosen';
  if (n.type === 'sandbox') return E(c.image || 'python:3.12-slim') + ' · ' + (c.network === 'allowlist' ? 'network: ' + E((c.allowed_domains || []).join(', ') || 'none') : 'no network') + ((c.folders || []).length ? ' · ' + c.folders.length + ' folder(s)' : '');
  if (n.type === 'browser') return ((c.mode || 'act') === 'act' ? 'looks, clicks, types' : 'only looks') + ' · ' + E((c.allowed_domains || []).join(', ') || 'any public site');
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
    el.innerHTML = `${n.type !== 'input' && !alone ? '<i class="port in"></i>' : ''}<div class="hd"><i></i><b>${E(n.label || d.label)}</b>${n.type === 'agent' ? '<span class="al-tag">agent</span>' : ''}</div><div class="bd">${summary(n)}</div>${n.type !== 'output' && !alone ? '<i class="port out" title="Drag to connect"></i>' : ''}`;
    cv.appendChild(el);
    mx = Math.max(mx, n.x + 320); my = Math.max(my, n.y + 220);
    el.addEventListener('pointerdown', e => {
      if (e.target.classList.contains('port')) return;
      st().sel = n.id; st().selEdge = null; cv.querySelectorAll('.al-node').forEach(x => x.classList.toggle('sel', x === el)); drawEdges();
      if (!['anatomy', 'code', 'maths'].includes(L.tab)) L.tab = 'anatomy';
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
function belly(n) { const el = document.querySelector(`.al-node[data-id="${n.id}"]`); return [n.x + (el ? el.offsetWidth : 180) / 2, n.y + (el ? el.offsetHeight : 60)]; }
function curve(a, b) { const dx = Math.max(50, Math.abs(b[0] - a[0]) / 2); return `M${a[0]},${a[1]} C${a[0] + dx},${a[1]} ${b[0] - dx},${b[1]} ${b[0]},${b[1]}`; }
function drawEdges(temp) {
  const w = $('#cvEdges'); if (!w) return;
  const by = Object.fromEntries(G().nodes.map(n => [n.id, n]));
  const lit = L.run ? new Set((L.run.checkpoints || []).flatMap(c => c.lit || [])) : null;
  w.innerHTML = G().edges.map((e, i) => { const a = by[e.from], b = by[e.to]; if (!a || !b) return '';
    const att = attaches(a), p1 = portXY(a, 'out');
    let d, p2;
    p2 = portXY(b, 'in');
    const leftward = GM() && !att && p2[0] < p1[0] + 20, down = b.y > a.y + 80, back = leftward && !down;
    let lane = 0;
    if (leftward && down) { const q = belly(a); lane = (q[1] + p2[1]) / 2; d = `M${q[0]},${q[1]} C${q[0]},${q[1] + 60} ${p2[0] - 70},${p2[1]} ${p2[0]},${p2[1]}`; }
    else if (back) { const q = belly(b); lane = Math.max(p1[1], q[1]) + 40 + (i % 4) * 10; d = `M${p1[0]},${p1[1]} C${p1[0] + 60},${p1[1]} ${q[0] + 30 + (i % 4) * 8},${lane + 40} ${q[0] + (i % 4) * 8},${q[1]}`; }
    if (!leftward) d = curve(p1, p2);
    const key = `${e.from}>${e.to}>${e.label || ''}`, on = lit && lit.has(key);
    const mid = [(p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2];
    const lab = e.label || (GM() && a.type === 'router' && (a.config || {}).mode !== 'classify' && !TOOLT.has(b.type) && b.type !== 'approval' ? 'done' : '');
    if (leftward) { mid[1] = lane + 4; if (back) mid[0] = (p1[0] + belly(b)[0]) / 2 + 30; }
    e = { ...e, label: lab };
    return `<path class="al-wire${att ? ' cfg' : ''}${back ? ' back' : ''}${st().selEdge === i ? ' sel' : ''}${on ? ' lit' : ''}" d="${d}"/><path class="al-hit" data-i="${i}" d="${d}"/>${e.label ? `<text x="${mid[0]}" y="${mid[1] - 7}" class="al-elabel">${E(e.label)}</text>` : ''}`; }).join('') +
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
    if (GM()) {
      if (CFG.has(from.type) && to.type !== 'llm') return toast(`${B(from.type).label} sets up a Model: wire it into a Model`, true);
      if (CFG.has(to.type) || to.type === 'input') return toast(to.type === 'input' ? 'Nothing flows into Input' : `${ta.label} sets up a Model; drag from its right dot to a Model`, true);
    } else {
      if (fa === true && to.type !== 'llm') return toast(`${B(from.type).label} plugs into a Model block`, true);
      if (ta.attach === true || ta.standalone || to.type === 'input') return toast(to.type === 'input' ? 'Nothing flows into Input' : `${ta.label} plugs into a Model; drag from its right dot to a Model`, true);
    }
    if (G().edges.some(x => x.from === from.id && x.to === to.id)) return;
    const edge = { from: from.id, to: to.id };
    if (GM() && from.type === 'critic') { const v = await dialog('Which wire?', `<label class="f">This wire is for drafts that<select name="label"><option value="pass">pass the review</option><option value="revise">are sent back to be revised</option></select></label>`, 'Connect'); if (!v) return; edge.label = v.label; }
    else if (GM() && from.type === 'router' && (from.config || {}).mode !== 'classify') { /* tool router: tools by target, anything else is "done" */ }
    else if (from.type === 'router') { const routes = (from.config || {}).routes || [];
      const v = await dialog('Which route?', `<label class="f">Send messages classified as<select name="label">${routes.map(x => `<option>${E(x)}</option>`).join('')}</select></label>`, 'Connect'); if (!v) return; edge.label = v.label; }
    push(); G().edges.push(edge); draw(); pane();
  };
  addEventListener('pointermove', mv); addEventListener('pointerup', up);
}
function delNode() { push(); const id = st().sel; G().edges = G().edges.filter(e => e.from !== id && e.to !== id); G().nodes = G().nodes.filter(n => n.id !== id); st().sel = null; draw(); pane(); }
function delEdge() { push(); G().edges.splice(st().selEdge, 1); st().selEdge = null; draw(); pane(); }
A.labDelNode = delNode; A.labDelEdge = delEdge;

// ------------------------------------------------------------------ the inspector
function pane() { const p = $('#alPane'); if (!p) return; clearInterval(L.poll); ({ anatomy, code: blockCode, maths, physio, python: code, safety: safetyPane, timeline, study, evolve, bench, monitor })[L.tab](p); }
A.labTab = el => { if (el.preventDefault) {} L.tab = el.dataset.t; $('#alTabs').querySelectorAll('button').forEach(y => y.classList.toggle('on', y.dataset.t === L.tab)); pane(); };
const f = (label, html) => `<label class="f">${E(label)}${html}</label>`;
function anatomy(p) {
  const edit = st().build.can_edit, dis = edit ? '' : 'disabled', cat = st().catalog;
  if (st().selEdge != null) { const e = G().edges[st().selEdge]; const a = G().nodes.find(n => n.id === e.from);
    p.innerHTML = `<h3>Connection</h3><p class="al-muted">${E(e.from)} → ${E(e.to)}${e.label ? ' · route ' + E(e.label) : ''}</p><p>${a && attaches(a) ? 'A dotted wire plugs memory or hands into a model: it is part of that model, not a step in the flow.' : 'A solid wire is the flow: what one block produces, the next receives.'}</p>${edit ? '<button class="btn" data-act="labDelEdge">Remove connection</button>' : ''}`; return; }
  const n = G().nodes.find(x => x.id === st().sel);
  if (!n) {
    const errs = st().build.errors || [], warn = (L.safety ? L.safety.findings.filter(x => x.level === 'block' || x.level === 'warn') : []);
    if (GM()) {
      const fs = G().state = G().state || [];
      p.innerHTML = `<h3>A graph agent</h3><p>A state machine, the way LangGraph builds agents. Every block reads the shared <b>state</b> and writes back to it; the wires decide which block runs next, and loops are drawn on the board.</p>
        <div class="al-cycle"><div><b>Model</b>one call</div><div><b>Router</b>tool call or done?</div><div><b>Tool</b>runs, result into state</div><div><b>Back</b>to the model</div></div>
        <p class="al-muted">Loops stop at the step budget (default 25 visits) and the run's spending limits. Approvals pause the run; a fork restarts from any step with its state.</p>
        <h4>State</h4><table class="al-state"><tr><td><code>task</code></td><td>what the run was asked</td></tr><tr><td><code>messages</code></td><td>the conversation the Model sees, tool results included</td></tr><tr><td><code>last_text</code></td><td>what the last block produced</td></tr><tr><td><code>plan</code></td><td>steps from a Planner</td></tr><tr><td><code>answer</code></td><td>what the Output returns</td></tr>
        ${fs.map((x, i) => `<tr><td><input data-sf="${i}" data-sk="name" value="${E(x.name || '')}" placeholder="field" ${dis} aria-label="Field name"></td><td><div class="row"><input data-sf="${i}" data-sk="initial" value="${E(x.initial || '')}" placeholder="starts as" ${dis} aria-label="Initial value">${edit ? `<button class="btn quiet" data-act="labStateDel" data-i="${i}" aria-label="Remove field">×</button>` : ''}</div></td></tr>`).join('')}</table>
        ${edit ? '<button class="btn" data-act="labStateAdd">Add a state field</button>' : ''}<p class="al-muted small">A Model can write its answer into a field (its "write to" setting) and read one with {state.field} in its instructions.</p>
        <h4>This design</h4>${errs.length || warn.length ? `<ul class="al-probs">${errs.map(x => `<li class="bad">${E(x)}</li>`).join('')}${warn.map(x => `<li class="${x.level === 'block' ? 'bad' : 'warn'}">${E(x.title)}</li>`).join('')}</ul>` : '<p class="al-muted">Nothing to fix. Open Physiology and run it.</p>'}`;
      p.querySelectorAll('[data-sf]').forEach(x => x.onchange = () => { push(); fs[+x.dataset.sf][x.dataset.sk] = x.value.trim(); dirty(); });
      return;
    }
    p.innerHTML = `<h3>What an agent is</h3><p>A language model running in a loop, with tools it can ask to use. The model only ever predicts text. The program around it turns some of that text into actions and feeds the results back.</p>
      <div class="al-cycle"><div><b>Perceive</b>read context</div><div><b>Think</b>model call</div><div><b>Act</b>run a tool</div><div><b>Observe</b>append result</div></div>
      <p class="al-muted">The cycle repeats until the model answers in plain text or the step budget runs out.</p>
      <h4>Body systems</h4><ul class="al-legend">${Object.entries(cat.systems).map(([k, s]) => `<li><i style="background:${SYSC[k]}"></i><span><b>${E(s.label)}.</b> ${E(s.blurb)}</span></li>`).join('')}</ul>
      <h4>This design</h4>${errs.length || warn.length ? `<ul class="al-probs">${errs.map(x => `<li class="bad">${E(x)}</li>`).join('')}${warn.map(x => `<li class="${x.level === 'block' ? 'bad' : 'warn'}">${E(x.title)}</li>`).join('')}</ul>` : '<p class="al-muted">Nothing to fix. Open Physiology and run it.</p>'}`; return; }
  const c = n.config = n.config || {}, d = B(n.type), m = SA().modelOptions;
  let s = f('Label', `<input data-k="label" value="${E(n.label || '')}" placeholder="${E(d.label)}" ${dis}>`);
  const num = (k, l, v, mn = 0, mx = 100000, step = 1) => f(l, `<input type="number" data-c="${k}" data-num min="${mn}" max="${mx}" step="${step}" value="${E(c[k] ?? v)}" ${dis}>`);
  const calls = () => num('max_calls', 'Calls allowed per run (0: no limit)', 0, 0, 100);
  if (n.type === 'llm') s += f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`) + f('Instructions (system prompt)', `<textarea data-c="system" rows="7" ${dis}>${E(c.system || '')}</textarea>`) + `<div class="fgrid">${num('temperature', 'Temperature', 0.3, 0, 2, 0.1)}${num('max_tokens', 'Max tokens', 2048, 64, 64000)}${GM() ? '' : num('max_steps', 'Tool steps', 6, 1, 12)}</div>` + (GM() ? f('Also write its answer to state field (optional)', `<input data-c="write_to" value="${E(c.write_to || '')}" placeholder="e.g. draft" ${dis}>`) + '<p class="al-muted small">In graph mode a Model makes one call per visit; the loop is the wires. Use {state.field} in its instructions to read a state field.</p>' : '');
  if (n.type === 'prompt') s += f('Name (for versions and studies)', `<input data-c="name" value="${E(c.name || '')}" ${dis}>`) + f('Instructions', `<textarea data-c="text" rows="8" ${dis}>${E(c.text || '')}</textarea>`) + f('With the model\'s own instructions', `<select data-c="mode" ${dis}><option value="replace" ${c.mode !== 'append' ? 'selected' : ''}>Replace them</option><option value="append" ${c.mode === 'append' ? 'selected' : ''}>Add to them</option></select>`);
  if (n.type === 'planner') s += f('How to plan', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'knowledge') s += `<div class="checks">${(st().kbs || []).map(k => `<label><input type="checkbox" data-list="kb_ids" value="${k.id}" ${(c.kb_ids || []).map(String).includes(String(k.id)) ? 'checked' : ''} ${dis}> ${E(k.name)} <span class="al-muted small">${k.docs} docs</span></label>`).join('') || '<p class="al-muted">No knowledge bases yet: create one on the Knowledge page.</p>'}</div>` + calls();
  if (n.type === 'context') s += f('Standing facts', `<textarea data-c="text" rows="7" ${dis}>${E(c.text || '')}</textarea>`);
  if (n.type === 'summarizer') s += `<div class="fgrid">${num('limit', 'Limit (tokens of history)', 6000, 500, 200000)}${num('keep', 'Recent messages kept', 4, 2, 40)}</div>` + f('Over the limit', `<select data-c="strategy" ${dis}><option ${c.strategy !== 'trim' ? 'selected' : ''}>summarise</option><option ${c.strategy === 'trim' ? 'selected' : ''}>trim</option></select>`);
  if (n.type === 'long_mem') s += f('Whose memory', `<select data-c="scope" ${dis}><option ${c.scope !== 'per person' ? 'selected' : ''}>shared</option><option ${c.scope === 'per person' ? 'selected' : ''}>per person</option></select>`) + num('recall', 'Notes recalled per run', 3, 1, 10);
  if (['web_search', 'web_fetch', 'python'].includes(n.type)) s += calls();
  if (n.type === 'http') s += f('Allowed domains (comma-separated)', `<input data-c="allowed_domains" data-csv value="${E((c.allowed_domains || []).join(', '))}" ${dis}>`) + f('Credential from the vault', `<select data-c="secret" ${dis}><option value="">None</option>${(st().vault || []).map(v => `<option ${v.name === c.secret ? 'selected' : ''}>${E(v.name)}</option>`).join('')}</select>`) + `<div class="fgrid">${f('Header', `<input data-c="auth_header" value="${E(c.auth_header || 'Authorization')}" ${dis}>`)}${f('Prefix', `<input data-c="auth_prefix" value="${E(c.auth_prefix ?? 'Bearer ')}" ${dis}>`)}</div><label class="cb"><input type="checkbox" data-c="allow_writes" data-bool ${c.allow_writes ? 'checked' : ''} ${dis}> Allow POST, PUT, PATCH and DELETE (changes things)</label>` + calls();
  if (n.type === 'sub_agent') s += `<div class="checks">${(st().builds || []).filter(b => b.kind !== 'app' && b.id !== st().build.id).map(b => `<label><input type="checkbox" data-list="build_ids" value="${b.id}" ${(c.build_ids || []).map(String).includes(String(b.id)) ? 'checked' : ''} ${dis}> ${E(b.name)}</label>`).join('') || '<p class="al-muted">No other agents yet.</p>'}</div>` + calls();
  if (n.type === 'files') { if (!L.fileNames) loadFileNames(); s += `<p class="al-muted small">The model can list these files, read documents page by page and query spreadsheets with SQL. Add files on the <a href="#files" data-go="files">Files</a> page.</p><div class="att-row" style="margin:6px 0">${(c.files || []).map(id => `<span class="att">${E((L.fileNames || {})[id] || 'file ' + id)}</span>`).join('') || '<span class="al-muted small">No files chosen yet.</span>'}</div>` + (dis ? '' : `<button class="btn" data-act="labPickFiles" data-id="${n.id}">Choose files…</button>`) + calls(); }
  if (n.type === 'sandbox') s += `<p class="al-muted small">A fresh Linux machine per run on the computer of whoever runs the agent (Kestrel Desktop, Sandbox tab). It is removed when the run ends. ${K.desktop && K.desktop.on ? 'Kestrel Desktop is connected.' : 'Open Kestrel Desktop to run it.'}</p>` + f('Image', `<input data-c="image" value="${E(c.image || 'python:3.12-slim')}" placeholder="python:3.12-slim" ${dis}>`) + f('Network', `<select data-c="network" ${dis}><option value="none" ${c.network !== 'allowlist' ? 'selected' : ''}>None</option><option value="allowlist" ${c.network === 'allowlist' ? 'selected' : ''}>Only the sites below (counts as changing things)</option></select>`) + (c.network === 'allowlist' ? f('Allowed sites (comma-separated, e.g. pypi.org, files.pythonhosted.org)', `<input data-c="allowed_domains" data-csv value="${E((c.allowed_domains || []).join(', '))}" ${dis}>`) : '') + f('Shared folders (names shared in Kestrel Desktop, read-only at /mnt/name)', `<input data-c="folders" data-csv value="${E((c.folders || []).join(', '))}" placeholder="e.g. reports" ${dis}>`) + `<div class="al-2">${num('timeout_s', 'Time limit per step (s)', 120, 5, 1800)}${num('memory_gb', 'Memory (GB)', 2, 1, 16)}</div>` + calls();
  if (n.type === 'browser') s += `<p class="al-muted small">Runs in the test browser of Kestrel Desktop on the computer of whoever runs the agent. ${K.desktop && K.desktop.on ? 'Kestrel Desktop is connected.' : 'Open Kestrel Desktop to run it.'}</p>` + f('Allowed sites (comma-separated; blank: any public site; add localhost or a .test name to test your own app)', `<input data-c="allowed_domains" data-csv value="${E((c.allowed_domains || []).join(', '))}" placeholder="staging.example.com, localhost" ${dis}>`) + f('What it may do', `<select data-c="mode" ${dis}><option value="act" ${(c.mode || 'act') === 'act' ? 'selected' : ''}>Look, click and type (needs a Human approval to publish)</option><option value="read" ${c.mode === 'read' ? 'selected' : ''}>Only look: open, read, scroll, screenshots</option></select>`) + calls();
  if (n.type === 'mcp') s += f('Server URL (HTTP transport)', `<input data-c="url" value="${E(c.url || '')}" placeholder="https://mcp.example.com/mcp" ${dis}>`) + f('Credential from the vault', `<select data-c="secret" ${dis}><option value="">None</option>${(st().vault || []).map(v => `<option ${v.name === c.secret ? 'selected' : ''}>${E(v.name)}</option>`).join('')}</select>`) + f('Tools to offer (comma-separated, blank: all)', `<input data-c="tools" data-csv value="${E((c.tools || []).join(', '))}" ${dis}>`) + f('What its tools do', `<select data-c="effects" ${dis}><option ${c.effects === 'only reads' ? 'selected' : ''}>only reads</option><option ${c.effects !== 'only reads' ? 'selected' : ''}>changes things</option></select>`) + calls();
  if (n.type === 'agent') s += `<p class="al-muted">${c.build_id ? `Linked to the saved agent <a href="#" data-go="studio" data-build="${c.build_id}">${E(c.name || '#' + c.build_id)}</a>.` : `A ready-made ${E(c.name || '')} agent, carried inside this design.`}</p>` + f('What it does (a Model reads this)', `<textarea data-c="description" rows="3" ${dis}>${E(c.description || '')}</textarea>`) + calls() + (edit ? '<button class="btn" data-act="labUnpack">Unpack into its blocks</button>' : '');
  if (n.type === 'router' && GM()) s += f('What it does', `<select data-c="mode" ${dis}><option value="tools" ${c.mode !== 'classify' ? 'selected' : ''}>Dispatch the model's tool calls, or exit when it answers</option><option value="classify" ${c.mode === 'classify' ? 'selected' : ''}>Classify the last message into labelled routes</option></select>`);
  if (n.type === 'router' && GM() && c.mode !== 'classify') s += '<p class="al-muted small">Wire it to tool blocks (each with a wire back to the model) and to one block for when the model is done. Put a Human approval between this router and any tool that changes things.</p>';
  else if (n.type === 'router') s += f('Routes (comma-separated)', `<input data-c="routes" data-csv value="${E((c.routes || []).join(', '))}" ${dis}>`) + f('How to decide', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'merge') s += f('Instruction for joining (blank: just join)', `<textarea data-c="instruction" rows="3" ${dis}>${E(c.instruction || '')}</textarea>`) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'loop') s += num('max_calls', 'Model calls allowed per run', 24, 1, 500);
  if (n.type === 'guard') s += `<label class="cb"><input type="checkbox" data-c="redact_pii" data-bool ${c.redact_pii !== false ? 'checked' : ''} ${dis}> Redact emails, phones, card and SSN numbers</label><label class="cb"><input type="checkbox" data-c="block_injection" data-bool ${c.block_injection !== false ? 'checked' : ''} ${dis}> Block prompt-injection attempts</label>` + num('max_chars', 'Max characters', 20000, 100, 500000);
  if (n.type === 'critic') s += f('Criteria', `<textarea data-c="criteria" rows="4" ${dis}>${E(c.criteria || '')}</textarea>`) + num('max_revisions', 'Times it may send the draft back', 2, 0, 5) + f('Model', `<select data-c="model" ${dis}>${m(c.model)}</select>`);
  if (n.type === 'approval') s += f('Note for the approver', `<textarea data-c="note" rows="3" ${dis}>${E(c.note || '')}</textarea>`);
  if (n.type === 'output') s += f('Also post to', `<select data-c="post_to" ${dis}><option value="">Nowhere</option>${['slack', 'teams', 'both'].map(x => `<option value="${x}" ${c.post_to === x ? 'selected' : ''}>${x === 'both' ? 'Slack and Teams' : x[0].toUpperCase() + x.slice(1)}</option>`).join('')}</select>`) + f('Answer must match this JSON schema (optional)', `<textarea data-c="schema" rows="4" class="mono" ${dis} placeholder='{"type":"object","required":["total"]}'>${E(c.schema || '')}</textarea>`) + num('retries', 'Tries to fix a mismatched answer', 1, 0, 3);
  const by = Object.fromEntries(G().nodes.map(x => [x.id, x])), nm = id => E(by[id] ? by[id].label || B(by[id].type).label : id);
  const from = G().edges.filter(e => e.to === n.id).map(e => nm(e.from)), to = G().edges.filter(e => e.from === n.id).map(e => nm(e.to) + (e.label ? ` (${E(e.label)})` : ''));
  p.innerHTML = `<h3>${E(n.label || d.label)}</h3><div class="al-sysline" style="color:${SYSC[d.system]}">${E(cat.systems[d.system].label)}</div>
    <p>${E(d.anatomy)}</p><h4>What it is made of</h4><p>${E(d.inside)}</p><h4>How it behaves at runtime</h4><p>${E(d.physiology)}</p><h4>How it fails</h4><p>${E(d.failure)}</p>
    <h4>Wiring</h4><p class="al-muted">Receives from: ${from.join(', ') || 'nothing yet'}<br>Sends to: ${to.join(', ') || 'nothing yet'}</p>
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

// ------------------------------------------------------------------ Code (this block's lines) and Python (the whole file)
async function blockCode(p) {
  const n = G().nodes.find(x => x.id === st().sel);
  if (!n) { p.innerHTML = '<h3>Code</h3><p class="al-muted">Select a block to see the exact lines of the generated file it contributes. The Python tab has the whole file.</p>'; return; }
  const r = await api('/api/lab/code', { method: 'POST', body: { graph: G(), target: 'python', name: st().build.name } });
  if (L.tab !== 'code') return;
  const lines = r.blocks[n.id];
  p.innerHTML = `<h3>${E(n.label || B(n.type).label)}</h3><p class="al-muted">${lines ? 'The lines this block contributes to the Python file.' : B(n.type).attach ? 'This block has no function of its own: it becomes part of the Model it plugs into (its tool function and schema, or text in the instructions). See it in the Python tab.' : 'No code for this block.'}</p>${lines ? `<pre class="al-code">${E(lines)}</pre>` : ''}`;
}
async function code(p) {
  if (GM()) L.codeTarget = 'langgraph';
  p.innerHTML = '<p class="al-muted">Writing the file…</p>';
  const r = await api('/api/lab/code', { method: 'POST', body: { graph: G(), target: L.codeTarget, name: st().build.name } });
  if (L.tab !== 'python') return;
  const n = G().nodes.find(x => x.id === st().sel);
  p.innerHTML = `<div class="row"><div class="seg">${(GM() ? [['langgraph', 'LangGraph (one-to-one with the board)']] : [['python', 'Python'], ['langgraph', 'LangGraph']]).map(([k, l]) => `<button class="${k === L.codeTarget ? 'on' : ''}" data-ct="${k}">${l}</button>`).join('')}</div><span class="spacer"></span>
      <button class="btn" data-act="labCopy">Copy</button><button class="btn" data-act="labDownload">Download ${E(r.filename)}</button></div>
    <p class="al-muted small">Calls models through your Kestrel gateway with a personal key, so usage stays metered and governed. ${L.codeTarget === 'langgraph' ? 'Human approvals become resumable interrupts (pip install langgraph).' : 'Standard library only.'}</p>
    ${r.problems.length ? `<p class="err small">${r.problems.map(E).join(' · ')}</p>` : ''}
    <pre class="al-code" id="alCode">${E(r.code)}</pre>`;
  p.querySelectorAll('[data-ct]').forEach(x => x.onclick = () => { L.codeTarget = x.dataset.ct; code(p); });
  L.code = r;
}
A.labCopy = () => { try { navigator.clipboard.writeText(L.code.code); toast('Copied'); } catch (_) { toast('Select the text and copy it', true); } };
A.labDownload = async () => { if (snap() !== L.saved) { try { await A.labSave(); } catch (_) { return; } } location.href = `/api/builds/${st().build.id}/code?target=${L.codeTarget}`; };

// ------------------------------------------------------------------ Safety
async function safetyBadge() {
  clearTimeout(L.sb); L.sb = setTimeout(async () => { try { const r = await api('/api/lab/safety', { method: 'POST', body: { graph: G() } }); const tb = document.querySelector('#alTabs [data-t="safety"]'); if (!tb) return;
    const n = r.findings.filter(x => x.level === 'block' || x.level === 'warn').length; tb.innerHTML = 'Safety' + (n ? ` <span class="al-badge${r.blocking ? ' bad' : ''}">${n}</span>` : ''); L.safety = r;
    document.querySelectorAll('.al-node').forEach(el => el.classList.toggle('warn', r.findings.some(x => (x.level === 'block' || x.level === 'warn') && x.nodes.includes(el.dataset.id)))); } catch (_) { /* best effort */ } }, 250);
}
async function safetyPane(p) {
  const r = await api('/api/lab/safety', { method: 'POST', body: { graph: G() } }); L.safety = r;
  const lv = { block: ['bad', 'Blocks publishing'], warn: ['warn', 'Warning'], info: ['', 'Note'], ok: ['ok', 'OK'] };
  p.innerHTML = `<h3>Safety</h3><p class="al-muted">Read from the wiring before anything runs: people in front of actions, outside text kept away from models that can act, guardrails that cannot be skipped, and a bound on cost.</p>
    <ul class="al-findings">${r.findings.map((x, i) => `<li class="lv-${x.level}" data-i="${i}"><span class="chip ${lv[x.level][0]}">${lv[x.level][1]}</span> <b>${E(x.title)}</b><p>${E(x.detail)}</p>${x.nodes.length ? '<a href="#" class="small" data-show="' + i + '">Show on the board</a>' : ''}</li>`).join('')}</ul>`;
  p.querySelectorAll('[data-show]').forEach(a => a.onclick = e => { e.preventDefault(); const ids = r.findings[+a.dataset.show].nodes; document.querySelectorAll('.al-node').forEach(el => el.classList.toggle('flash', ids.includes(el.dataset.id))); setTimeout(() => document.querySelectorAll('.al-node.flash').forEach(el => el.classList.remove('flash')), 1800); });
}

// ------------------------------------------------------------------ Maths
async function maths(p) {
  const r = await api('/api/lab/maths', { method: 'POST', body: { graph: G(), node: st().sel || null } });
  if (L.tab !== 'maths') return;
  if (r.missing) { p.innerHTML = `<p class="al-muted">${E(r.missing)}</p>`; return; }
  p.innerHTML = `<h3>${E(r.label)}</h3><p class="al-muted">${E(r.title)}</p><div class="al-eq">${E(r.equation)}${r.shape ? `<div class="al-shape">${E(r.shape)}</div>` : ''}</div>
    ${r.symbols.length ? `<h5>Read the notation</h5><table class="al-mt">${r.symbols.map(([a, b]) => `<tr><td class="al-sym">${E(a)}</td><td>${E(b)}</td></tr>`).join('')}</table>` : ''}
    ${r.arithmetic.length ? `<h5>Worked through, here</h5><table class="al-mt">${r.arithmetic.map(([a, b]) => `<tr><td>${E(a)}</td><td class="mono">${E(b)}</td></tr>`).join('')}</table>` : ''}
    ${r.freedom.length ? `<h5>Why this matters</h5>${r.freedom.map(x => `<p>${E(x)}</p>`).join('')}` : ''}`;
}

// ------------------------------------------------------------------ Physiology: run it, replay the signal, token growth
async function physio(p) {
  const r = L.run;
  p.innerHTML = `<h3>Run it</h3><p class="al-muted">The engine runs this design through your company's gateway and records what each organ reported. The signal is then replayed across the board.</p>
    <label class="f">Task<textarea id="alTask" rows="4">${E(st().lastInput || '')}</textarea></label>
    <p class="al-muted small">${snap() !== L.saved ? 'Your changes are saved first. ' : ''}Metered to you, under your company's policy.</p>
    <button class="btn primary" data-act="labGo">Run the agent</button><div id="alPhys"></div>`;
  if (r) drawPhys();
}
function shots(r) {
  const seen = new Set(), list = [];
  (r.steps || []).forEach(s => String(s.output || '').replace(/\[screenshot: (\/api\/desktop\/shots\/[\w.]+)\]/g, (m, u) => { if (!seen.has(u)) { seen.add(u); list.push({ u, label: s.tool || s.label }); } return m; }));
  return list.length ? `<h5>Screenshots from the test browser</h5><div class="al-shots">${list.map((x, i) => `<a href="${E(x.u)}" target="_blank" rel="noopener"><img src="${E(x.u)}" alt="Screenshot ${i + 1}" loading="lazy"><span>${i + 1}. ${E(x.label || '')}</span></a>`).join('')}</div>` : '';
}
function drawPhys() {
  const el = $('#alPhys'), r = L.run; if (!el || !r) return;
  const calls = (r.steps || []).filter(s => s.tokens), max = Math.max(1, ...calls.map(s => s.tokens));
  el.innerHTML = `<h4>Run #${r.id} <span class="chip ${r.status === 'ok' ? 'ok' : r.status === 'running' ? 'info' : 'warn'}">${E(r.status)}</span></h4>
    <p class="small">${tok(r.tokens)} tokens · ${money(r.cost)} · ${(r.steps || []).length} steps</p>
    ${r.output ? `<div class="al-answer">${SA().md(r.output)}</div>` : ''}${r.error ? `<p class="err">${E(r.error)}</p>` : ''}${shots(r)}
    ${calls.length ? `<h5>Tokens per model call</h5><p class="al-muted small">Each call re-reads everything before it, so the bars grow as the work goes on.${L.safety ? ` This design can make at most ${L.safety.most_calls} calls.` : ''}</p>
    <div class="al-bars">${calls.map((c, i) => `<div title="${E(c.label)}: ${c.tokens} tokens"><span style="height:${Math.round(100 * c.tokens / max)}%;background:${SYSC[B(c.type).system]}"></span><i>${i + 1}</i></div>`).join('')}</div>` : ''}
    <h5>What each organ reported</h5><ol class="al-trace">${(r.steps || []).slice(-40).map(x => `<li><i style="background:${SYSC[B(x.type).system] || '#999'}"></i><b>${E(x.label)}</b>${x.tool ? ` <span class="al-t">${E(x.tool)}</span>` : ''}${x.ms != null ? ` <span class="al-t">${x.ms} ms</span>` : ''}<div class="small al-muted">${E(String(x.output || x.note || '').slice(0, 160))}</div></li>`).join('')}</ol>
    ${r.waiting ? '<p><a href="#" data-act="labTab" data-t="timeline">A Human approval is waiting: answer it on the Timeline →</a></p>' : ''}`;
}
async function go(text) {
  st().lastInput = text;
  if (st().build.can_edit && snap() !== L.saved) { try { await A.labSave(); } catch (_) { return; } }
  const r = await api(`/api/builds/${st().build.id}/run`, { method: 'POST', body: { input: text } });
  L.runs = null; clearInterval(L.poll);
  const tick = async () => {
    L.run = await api('/api/runs/' + r.id);
    const cps = L.run.checkpoints || [], last = cps[cps.length - 1];
    L.firing = L.run.status === 'running' ? (last ? next(last) || last.node : (G().nodes.find(n => n.type === 'input') || {}).id) : null;
    draw(); drawPhys();
    if (L.run.status !== 'running') { clearInterval(L.poll); replay(cps); }
  };
  L.poll = setInterval(tick, 500); tick();
}
function replay(cps) {
  let i = 0; clearInterval(L.replay);
  L.replay = setInterval(() => { if (i >= cps.length || !$('#alCanvas')) { clearInterval(L.replay); L.firing = null; draw(); return; } L.firing = cps[i++].node; draw(); }, 260);
}
A.labGo = () => { const t = ($('#alTask') || {}).value || ''; if (!t.trim()) return toast('Write a task first', true); go(t); };

// ------------------------------------------------------------------ New, Open, Clear, Help, Full screen
A.labMenu = async el => {
  const m = el.dataset.m, box = $(m === 'new' ? '#alMenuNew' : '#alMenuOpen'), other = $(m === 'new' ? '#alMenuOpen' : '#alMenuNew');
  other.hidden = true;
  if (!box.hidden) { box.hidden = true; return; }
  if (m === 'new') box.innerHTML = `<button data-new="blank"><b>Blank canvas</b><span>Input and Output, ready to fill.</span></button><div class="al-menuhead">Starting designs</div>
    ${L.shelf.map(a => `<button data-new="${a.key}"><b>${E(a.name)}</b><span>${E(a.description)}</span></button>`).join('')}<div class="al-menufoot">Replaces the board. Undo brings it back.</div>`;
  else { const bs = (st().builds || []).filter(x => x.kind !== 'app');
    box.innerHTML = `<div class="al-menuhead">Your company's agents</div>${bs.map(x => `<button data-open="${x.id}"><b>${E(x.name)}</b><span>${E(x.status)} · v${x.version || 1}${x.id === st().build.id ? ' · open now' : ''}</span></button>`).join('') || '<div class="al-menuempty">No saved agents yet.</div>'}`; }
  box.hidden = false;
  box.querySelectorAll('[data-new]').forEach(x => x.onclick = () => { box.hidden = true; push();
    st().graph = x.dataset.new === 'blank' ? { nodes: [{ id: 'in', type: 'input', x: 60, y: 200, config: {} }, { id: 'out', type: 'output', x: 700, y: 200, config: JSON.parse(JSON.stringify(B('output').config)) }], edges: [] } : JSON.parse(JSON.stringify(L.shelf.find(a => a.key === x.dataset.new).graph));
    st().sel = null; draw(); pane(); dirty(); safetyBadge(); });
  box.querySelectorAll('[data-open]').forEach(x => x.onclick = () => { box.hidden = true; if (+x.dataset.open === st().build.id) return; if (snap() !== L.saved && !confirmLeave()) return; S.build = +x.dataset.open; R.studio(); });
  setTimeout(() => addEventListener('pointerdown', function off(e) { if (!box.contains(e.target) && e.target !== el) { box.hidden = true; removeEventListener('pointerdown', off); } }), 0);
};
function confirmLeave() { toast('Save or undo your changes first', true); return false; }
async function loadFileNames() { try { L.fileNames = Object.fromEntries((await api('/api/files')).map(f => [f.id, f.name])); draw(); pane(); } catch (_) { L.fileNames = {}; } }
A.labPickFiles = async el => {
  const n = G().nodes.find(x => x.id === el.dataset.id); if (!n) return;
  const got = await window.K.files.pick((n.config || {}).files || [], 'Files this agent can use'); if (!got) return;
  push(); n.config = { ...(n.config || {}), files: got.map(f => f.id) }; L.fileNames = { ...(L.fileNames || {}), ...Object.fromEntries(got.map(f => [f.id, f.name])) };
  draw(); pane(); dirty();
};
A.labStateAdd = () => { push(); (G().state = G().state || []).push({ name: 'field' + (G().state.length + 1), initial: '' }); pane(); };
A.labStateDel = el => { push(); G().state.splice(+el.dataset.i, 1); pane(); };
A.labMode = async el => {
  const want = el.dataset.m; if ((want === 'graph') === GM()) return;
  if (!st().build.can_edit) return toast('You can view this design but not change it', true);
  if (want === 'flow') return toast('A graph design stays a graph. Undo goes back to the flow design it came from.', true);
  if (G().nodes.length > 2 && !(await dialog('Redraw as a graph?', '<p>The board is redrawn as a LangGraph state machine: tools become their own blocks wired back to the model, critics get pass and revise wires, and loops are drawn. Undo brings the flow design back.</p>', 'Redraw'))) return;
  try { const r = await api('/api/lab/convert', { method: 'POST', body: { graph: G() } }); push(); st().graph = r.graph; st().sel = null; st().selEdge = null; draw(); pane(); dirty(); toast('Now a graph: loops are drawn, tools are blocks. Undo to go back.'); } catch (e) { toast(e.message, true); }
};
A.labClear = () => { if (!G().nodes.length) return; push(); G().nodes = []; G().edges = []; st().sel = null; draw(); pane(); toast('Cleared. Undo brings it back.'); };
A.labHelp = () => { const h = $('#alHelp'); if (h) h.hidden = !h.hidden; };
A.labFull = () => { const a = document.querySelector('.al'); if (!a) return; a.classList.toggle('full'); document.body.classList.toggle('al-fullscreen', a.classList.contains('full')); draw(); };
addEventListener('keydown', e => { if (e.key === 'Escape' && document.querySelector('.al.full') && !document.querySelector('dialog[open]')) A.labFull(); });

// ------------------------------------------------------------------ Save and Run
A.labSave = async () => { try { await SA().saveGraph(); L.saved = snap(); dirty(); safetyBadge(); } catch (e) { toast(e.message, true); throw e; } };
A.labRun = () => { L.tab = 'physio'; $('#alTabs').querySelectorAll('button').forEach(y => y.classList.toggle('on', y.dataset.t === 'physio')); pane();
  const t = $('#alTask'); if (t && t.value.trim()) go(t.value); else if (t) t.focus(); };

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
function next(cp) { if (cp.state) return cp.next || null; const k = (cp.lit || [])[0]; return k ? k.split('>')[1] : null; }
function drawTimeline() {
  const p = $('#alPane'); if (!p || L.tab !== 'timeline') return;
  const r = L.run, cps = r ? r.checkpoints || [] : [];
  const chip = s => `<span class="chip ${s === 'ok' ? 'ok' : s === 'running' ? 'info' : s === 'waiting' ? 'warn' : 'bad'}">${E(s)}</span>`;
  p.innerHTML = `<div class="row"><select id="alRunPick" aria-label="Run">${(L.runs || []).map(x => `<option value="${x.id}" ${r && x.id === r.id ? 'selected' : ''}>#${x.id} · ${E(x.status)} · ${E(x.input.slice(0, 40))}</option>`).join('') || '<option>No runs yet</option>'}</select><span class="spacer"></span><button class="btn primary" data-act="labRun">Run</button></div>
    ${r ? `<p class="small">${chip(r.status)} ${tok(r.tokens)} tokens · ${money(r.cost)} · ${E(r.trigger)}${r.forked_from ? ` · forked from #${r.forked_from}` : ''}</p>
    ${r.waiting ? `<div class="al-ask-card"><b>${E(r.waiting.label)}</b> is waiting for a person.${r.waiting.note ? `<p>${E(r.waiting.note)}</p>` : ''}<div class="al-ask">${E(r.waiting.text.slice(0, 1500))}</div>
       <label class="f">Note (optional)<input id="alApNote"></label><div class="row"><button class="btn primary" data-act="labApprove" data-v="1">Approve and continue</button><button class="btn" data-act="labApprove" data-v="0">Decline</button></div></div>` : ''}
    ${r.error ? `<p class="err">${E(r.error)}</p>` : ''}${r.output ? `<h4>Answer</h4><div class="al-answer">${SA().md(r.output)}</div>` : ''}${shots(r)}
    <h4>Checkpoints</h4><p class="al-muted small">One per block the run passed. Open one to edit what it produced and fork the run from there.</p>
    <ul class="al-cps">${cps.map((c, i) => `<li data-cp="${i}" class="${c.replayed ? 'replayed' : ''}"><i style="background:${SYSC[B(c.type).system]}"></i>${c.state ? `<span class="al-step">${i + 1}</span>` : ''}<b>${E(c.label)}</b><span class="al-t">${c.t} ms</span>${c.replayed ? '<span class="al-t">kept</span>' : ''}<div class="small al-muted">${E(c.output.slice(0, 120))}</div></li>`).join('') || '<li class="al-muted">No checkpoints yet.</li>'}</ul>
    <div id="alCp"></div>
    ${r.status === 'ok' && st().build.can_edit ? `<div class="al-savecase">Save this run into a dataset: <select id="alDsLbl"><option value="good">as a good reference</option><option value="bad">as a bad example</option></select> <input id="alDsName" value="${E(L.dataset)}" size="10" aria-label="Dataset"> <button class="btn" data-act="labSaveCase">Save</button></div>` : ''}
    <details class="al-steps-d"><summary>Every step (${(r.steps || []).length})</summary>${SA().traceHtml(r)}</details>` : empty('No runs yet. Press Run.')}`;
  const pick = $('#alRunPick'); if (pick && r) pick.onchange = () => openRun(+pick.value);
  p.querySelectorAll('[data-cp]').forEach(li => li.onclick = () => { const c = cps[+li.dataset.cp]; st().sel = c.node; draw();
    $('#alCp').innerHTML = `<div class="al-cpbox"><h4>${E(c.label)}</h4><div class="small al-muted">received</div><div class="al-ask">${E(c.input.slice(0, 3000))}</div>
      ${c.state ? `<div class="small al-muted">state after this step</div><table class="al-state">${Object.entries(c.state).filter(([k, v]) => v !== '' && v != null && !(Array.isArray(v) && !v.length) && !(typeof v === 'object' && !Array.isArray(v) && !Object.keys(v).length)).map(([k, v]) => `<tr><td><code>${E(k)}</code></td><td>${E((typeof v === 'string' ? v : JSON.stringify(v)).slice(0, 300))}</td></tr>`).join('')}</table>` : ''}
      <label class="f">produced (edit it to fork)<textarea id="alCpOut" rows="6">${E(c.output)}</textarea></label>
      <div class="row"><button class="btn" data-act="labFork" data-node="${E(c.node)}" data-i="${+li.dataset.cp}" data-d="original">Fork with the design it ran</button><button class="btn" data-act="labFork" data-node="${E(c.node)}" data-i="${+li.dataset.cp}" data-d="current">Fork with the canvas design</button></div></div>`; });
}
A.labApprove = async el => { try { const r = await api(`/api/runs/${L.run.id}/approve`, { method: 'POST', body: { approve: el.dataset.v === '1', note: ($('#alApNote') || {}).value || '' } }); toast(r.status === 'denied' ? 'Declined' : 'Approved'); openRun(L.run.id); } catch (e) { toast(e.message, true); } };
A.labFork = async el => { try { if (el.dataset.d === 'current' && snap() !== L.saved) await A.labSave(); const r = await api(`/api/runs/${L.run.id}/fork`, { method: 'POST', body: { node: el.dataset.node, index: el.dataset.i != null ? +el.dataset.i : null, output: $('#alCpOut').value, design: el.dataset.d } }); toast(`Forked: ${r.kept} checkpoints kept`); L.runs = null; openRun(r.id); } catch (e) { toast(e.message, true); } };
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

// ------------------------------------------------------------------ Evolve: propose variants, score them, apply the winner
async function evolve(p) {
  const [h, cs] = await Promise.all([api(`/api/builds/${st().build.id}/evolve`), api(`/api/builds/${st().build.id}/cases`)]);
  if (L.tab !== 'evolve') return;
  const targets = G().nodes.filter(n => n.type === 'llm' || n.type === 'prompt'), edit = st().build.can_edit, cur = h.runs[0];
  p.innerHTML = `<h3>Evolve</h3><p class="al-muted">Proposes variants of one model's instructions and settings, scores each on a dataset, and ranks them. Nothing changes until you apply a variant, which saves a new version.</p>
    ${edit ? `<form id="alEvF"><div class="fgrid"><label class="f">Vary<select name="node">${targets.map(n => `<option value="${n.id}">${E(n.label || B(n.type).label)}</option>`).join('')}</select></label>
      <label class="f">Score on<select name="dataset">${cs.datasets.map(d => `<option>${E(d)}</option>`).join('')}</select></label>
      <label class="f">Rounds<input type="number" name="rounds" min="1" max="3" value="2"></label><label class="f">Variants a round<input type="number" name="variants" min="1" max="4" value="3"></label></div>
      <button class="btn primary" ${targets.length && cs.cases.length ? '' : 'disabled'}>Evolve</button> ${cs.cases.length ? `<span class="al-muted small">${cs.cases.length} cases in all datasets</span>` : '<span class="al-muted small">Add cases on the Study tab first.</span>'}</form>` : ''}
    <div id="alEv">${cur ? evolveHtml(cur) : ''}</div>
    ${h.runs.length > 1 ? `<h5>Earlier</h5><ul class="al-vlist">${h.runs.slice(1).map(r => `<li>#${r.id} · v${r.version} · ${E(r.summary || r.status)}</li>`).join('')}</ul>` : ''}`;
  const f = $('#alEvF'); if (f) f.onsubmit = async e => { e.preventDefault(); const v = Object.fromEntries(new FormData(f));
    if (snap() !== L.saved) { try { await A.labSave(); } catch (_) { return; } }
    try { await api(`/api/builds/${st().build.id}/evolve`, { method: 'POST', body: { node: v.node, dataset: v.dataset, rounds: +v.rounds, variants: +v.variants } }); watch('evolve', evolve); } catch (er) { toast(er.message, true); } };
  if (cur && cur.status === 'running') watch('evolve', evolve);
}
function evolveHtml(r) {
  const best = Math.max(...r.variants.filter(v => v.score != null).map(v => v.score), 0), base = (r.variants[0] || {}).score;
  return `<h5>Run #${r.id} · v${r.version} · ${E(r.dataset)} ${r.status === 'running' ? '<span class="chip info">running</span>' : ''}</h5>${r.summary ? `<p>${E(r.summary)}</p>` : ''}
    <table class="al-study"><tr><th>#</th><th>Change</th><th class="n">Score</th><th class="n">Tokens</th><th></th></tr>
    ${r.variants.filter(v => v.index != null).map(v => `<tr class="${v.score === best && v.index && best > base ? 'al-best' : ''}"><td>${v.index ? 'R' + v.round : '—'}</td><td>${E(v.change)}<details><summary class="small">instructions</summary><div class="small pre">${E(v.text || '')}</div></details></td>
      <td class="n"><b>${Math.round(100 * v.score)}%</b>${v.index && base != null ? `<div class="small ${v.score > base ? 'ok' : 'al-muted'}">${v.score > base ? '+' : ''}${Math.round(100 * (v.score - base))}</div>` : ''}</td><td class="n">${tok(v.tokens)}</td>
      <td>${v.index && r.status === 'done' && st().build.can_edit ? (r.applied === v.index ? '<span class="chip ok">applied</span>' : `<button class="btn" data-act="labApply" data-s="${r.id}" data-i="${v.index}">Apply</button>`) : ''}</td></tr>`).join('')}</table>`;
}
function watch(tab, fn) { clearTimeout(L.poll); L.poll = setTimeout(() => { if (L.tab === tab && $('#alPane')) fn($('#alPane')); }, 1200); }
A.labApply = async el => { try { const r = await api(`/api/studies/${el.dataset.s}/apply`, { method: 'POST', body: { index: +el.dataset.i } }); st().graph = r.graph; st().build.version = r.version; L.saved = snap(); L.hist = []; draw(); dirty(); toast(`Applied: saved as v${r.version}`); evolve($('#alPane')); } catch (e) { toast(e.message, true); } };

// ------------------------------------------------------------------ Benchmark: standard suites, scores by version
async function bench(p) {
  const [ss, h] = await Promise.all([api('/api/bench/suites'), api(`/api/builds/${st().build.id}/bench`)]);
  if (L.tab !== 'bench') return;
  const cur = h.runs[0], edit = st().build.can_edit;
  const versions = [...new Set(h.runs.filter(r => r.status === 'done').map(r => r.version))].sort((a, b) => a - b);
  const latest = v => h.runs.find(r => r.version === v && r.status === 'done');
  p.innerHTML = `<h3>Benchmark</h3><p class="al-muted">The same standard suites for every agent, so you can see whether a change helped or hurt. Scores are kept by version.</p>
    ${edit ? `<form id="alBnF"><div class="checks">${ss.suites.map(x => `<label class="al-check"><input type="checkbox" name="${x.key}" checked><span><b>${E(x.name)}</b> <span class="al-muted small">${x.cases} cases</span><br><span class="al-muted small">${E(x.description)}</span></span></label>`).join('')}</div><button class="btn primary">Run benchmark on v${st().build.version}</button></form>` : ''}
    ${versions.length ? `<h5>By version</h5><table class="al-study"><tr><th>Suite</th>${versions.map(v => `<th class="n">v${v}</th>`).join('')}</tr>
      ${ss.suites.map(x => `<tr><td>${E(x.name)}</td>${versions.map(v => { const s = (latest(v).suites || []).find(y => y.suite === x.key); return `<td class="n">${s ? Math.round(100 * s.score) + '%' : '—'}</td>`; }).join('')}</tr>`).join('')}
      <tr><td><b>Overall</b></td>${versions.map(v => `<td class="n"><b>${Math.round(100 * (latest(v).score || 0))}%</b></td>`).join('')}</tr></table>` : ''}
    ${cur ? `<h5>Run #${cur.id} · v${cur.version} ${cur.status === 'running' ? '<span class="chip info">running</span>' : ''}</h5>${cur.suites.map(x => `<details><summary><b>${E(x.name)}</b> ${Math.round(100 * x.score)}% <span class="al-muted small">${tok(x.tokens)} tokens</span></summary>
      <ul class="al-vlist">${x.cases.map(c => `<li><span class="chip ${c.pass ? 'ok' : 'bad'}">${c.pass ? 'pass' : 'fail'}</span> ${E(c.name)} <div class="small al-muted">${E(c.why)}</div></li>`).join('')}</ul></details>`).join('')}` : '<p class="al-muted">No benchmark yet.</p>'}`;
  const f = $('#alBnF'); if (f) f.onsubmit = async e => { e.preventDefault(); const keys = ss.suites.map(x => x.key).filter(k => f.elements[k].checked);
    if (snap() !== L.saved) { try { await A.labSave(); } catch (_) { return; } }
    try { await api(`/api/builds/${st().build.id}/bench`, { method: 'POST', body: { suites: keys } }); watch('bench', bench); } catch (er) { toast(er.message, true); } };
  if (cur && cur.status === 'running') watch('bench', bench);
}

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
