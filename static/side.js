/* Kestrel v2.11: the sidebar. One quiet column on the left, the way the Claude app works, and no top bar.

   New chat (opens to its four kinds) · Search · Studio · More (the other sections, each opening to its pages)
   · Recents (your AI engine chats) · and at the bottom, what you are looking at (company and period) and you
   (a menu with your account, admin, theme, Kestrel Desktop and sign out).

   It drives the existing pages through K.S.shell.show(); the old rail (.ink-nav) stays in the page, hidden, as the list
   of pages and for search. Collapses to icons (state remembered); on phones it slides in over the page. */
(function () {
'use strict';
const K = window.K, { S, E, $ } = K;
const ico = (n, cls = 'ink-i') => (window.Ink && Ink.icon ? Ink.icon(n, cls) : '');
const store = { get: k => { try { return localStorage.getItem('kestrel.side.' + k); } catch (_) { return null; } },
  set: (k, v) => { try { localStorage.setItem('kestrel.side.' + k, v); } catch (_) { /* private mode */ } } };
const STUDIO = ['library', 'studio', 'runs', 'files', 'knowledge', 'swarm'];
const MODES = [['build', 'Build something', 'Architect drafts an agent, workflow or app', 'idea'], ['chat', 'Chat with a model', 'Any approved model, metered', 'chat'],
  ['agent', 'Talk to an agent', "One of your company's agents", 'brain'], ['tutor', 'Learn with the Tutor', 'How to, is it allowed, what next', 'book']];
const SECTION_ICON = { Together: 'sync', Overview: 'overview', Departments: 'finance', Governance: 'shield', Gateway: 'plug', Admin: 'settings' };
const ANALYTICS = new Set(['fleet', 'spend', 'models', 'mine', 'departments', 'roi', 'people', 'scout', 'findings', 'finops', 'compliance', 'shadow', 'audit', 'sync']);
let chats = [], openNew = false, scopeOpen = false;
const PLUS = '<svg class="ink-i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>';
const SIDEBAR = '<svg class="ink-i" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M9.5 4.5v15"/></svg>';

function pages() {          // the page list, from the hidden rail (already trimmed to what this person may open)
  const groups = []; let cur = null;
  document.querySelectorAll('.ink-nav > *').forEach(el => {
    if (el.classList.contains('grp')) { cur = { name: el.textContent.trim(), items: [] }; groups.push(cur); }
    else if (el.dataset.page && cur) cur.items.push({ page: el.dataset.page, label: el.textContent.trim(), icon: el.dataset.icon || 'dot' });
  });
  return groups.filter(g => g.items.length);
}

function item(page, label, icon, extra = '') {
  return `<a href="#${page}" class="ks-item${S.page === page ? ' on' : ''}" data-p="${page}" title="${E(label)}"${extra}>${ico(icon)}<span>${E(label)}</span></a>`;
}

function draw() {
  const side = $('#kside'); if (!side || !S.me) return;
  document.documentElement.classList.toggle('on-engine', S.page === 'engine');
  const hold = $('#ksHold'); ['#scCompany', '#scDept', '#scDays'].forEach(q => { const el = $(q); if (el && hold) hold.append(el); });
  const gs = pages(), studio = gs.find(g => g.name === 'Studio'), more = gs.filter(g => !['Studio', 'Admin'].includes(g.name));
  const openG = JSON.parse(store.get('open') || '{}');
  const curG = gs.find(g => g.items.some(i => i.page === S.page));
  const moreOpen = openG.__more === true || (openG.__more !== false && curG && !['Studio', 'Admin'].includes(curG.name));
  const me = S.me, av = E(me.name.trim().charAt(0).toUpperCase());
  const co = (S.scope && S.scope.companies || []).find(c => c.id === S.company);
  side.innerHTML = `
    <div class="ks-top"><a href="#engine" class="ks-brand" data-new="build" title="Kestrel"><span class="ks-mark">${ico('graph')}</span><span>Kestrel</span></a>
      <button class="ks-icon" id="ksCollapse" title="Collapse or expand the sidebar" aria-label="Collapse or expand the sidebar">${SIDEBAR}</button></div>
    <nav class="ks-scroll" aria-label="Kestrel">
      <div class="ks-new${openNew ? ' open' : ''}">
        <div class="ks-newrow"><button class="ks-item ks-newbtn" id="ksNew" title="New chat">${PLUS}<span>New</span></button><button class="ks-icon ks-newmore" id="ksNewMore" aria-expanded="${openNew}" title="Other kinds of chat" aria-label="Other kinds of chat"><i class="ks-car">›</i></button></div>
        <div class="ks-sub ks-modes">${MODES.map(([k, l, d, i]) => `<button class="ks-mode" data-new="${k}">${ico(i)}<span><b>${l}</b><small>${d}</small></span></button>`).join('')}</div>
      </div>
      <button class="ks-item" id="ksSearch" title="Search (⌘K)">${ico('search')}<span>Search</span><kbd>${/Mac/.test(navigator.platform) ? '⌘' : 'Ctrl'} K</kbd></button>
      <div class="ks-head">Studio</div>
      ${(studio ? studio.items.filter(i => STUDIO.includes(i.page)) : []).map(i => item(i.page, i.label, i.icon)).join('')}
      <button class="ks-item" data-pane="browser" title="Test browser">${ico('world')}<span>Test browser</span></button>
      <button class="ks-item" data-pane="sandbox" title="Sandbox">${ico('lab')}<span>Sandbox</span></button>
      <div class="ks-head ks-fold${moreOpen ? ' open' : ''}" data-fold="__more"><span>More</span><i class="ks-car">›</i></div>
      <div class="ks-sub${moreOpen ? ' open' : ''}">
        ${more.map(g => `<div class="ks-grp${openG[g.name] || (curG && curG.name === g.name) ? ' open' : ''}">
          <button class="ks-item ks-g${curG && curG.name === g.name ? ' cur' : ''}" data-fold="${E(g.name)}" title="${E(g.name)}">${ico(SECTION_ICON[g.name] || 'dot')}<span>${E(g.name)}</span><i class="ks-car">›</i></button>
          <div class="ks-pages">${g.items.map(i => `<a href="#${i.page}" class="ks-page${S.page === i.page ? ' on' : ''}" data-p="${i.page}">${E(i.label)}</a>`).join('')}</div></div>`).join('')}
      </div>
      ${chats.length ? `<div class="ks-head">Recents</div>${chats.slice(0, 30).map(c => `<a href="#engine" class="ks-chat${S.page === 'engine' && K.engine && K.engine.current() === c.id ? ' on' : ''}" data-chat="${c.id}" title="${E(c.title)}"><span>${E(c.title)}</span></a>`).join('')}` : ''}
    </nav>
    <div class="ks-bottom">
      <div class="ks-scope${ANALYTICS.has(S.page) ? ' rel' : ''}" title="What the numbers cover">
        <button class="ks-item" id="ksScope" aria-haspopup="menu">${ico('world')}<span>${E(co ? co.name : (me.role === 'owner' ? 'All companies' : (me.company ? me.company.name : '')))} · ${S.days || 30} days</span><i class="ks-car">›</i></button>
      </div>
      <button class="ks-me" id="ksMe" aria-haspopup="menu" title="${E(me.name)}"><span class="av">${av}<i class="ks-dot" title="Kestrel Desktop"></i></span><span class="ks-who"><b>${E(me.name)}</b><small>${E(me.role.replace('_', ' '))}</small></span><i class="ks-car">⌃</i></button>
    </div>`;
  wire(side);
}

function wire(side) {
  side.querySelectorAll('[data-p]').forEach(a => a.onclick = e => { e.preventDefault(); S.shell.show(a.dataset.p); phoneClose(); });
  side.querySelectorAll('[data-new]').forEach(b => b.onclick = e => { e.preventDefault(); openNew = false; K.engine.newChat(b.dataset.new); phoneClose(); draw(); });
  side.querySelectorAll('[data-chat]').forEach(a => a.onclick = e => { e.preventDefault(); K.engine.openChat(a.dataset.chat); phoneClose(); });
  side.querySelectorAll('[data-pane]').forEach(b => b.onclick = () => K.desktopPane && K.desktopPane(b.dataset.pane));
  $('#ksNew').onclick = () => { openNew = false; K.engine.newChat('chat'); phoneClose(); draw(); };
  $('#ksNewMore').onclick = e => { e.stopPropagation(); openNew = !openNew; draw(); };
  side.querySelectorAll('[data-fold]').forEach(b => b.onclick = () => {
    const o = JSON.parse(store.get('open') || '{}'); const k = b.dataset.fold;
    o[k] = k === '__more' ? !b.classList.contains('open') : !b.parentElement.classList.contains('open'); store.set('open', JSON.stringify(o));
    if (document.documentElement.classList.contains('ks-mini') && k !== '__more') { setMini(false); }
    draw();
  });
  $('#ksSearch').onclick = openSearch;
  $('#ksCollapse').onclick = () => setMini(!document.documentElement.classList.contains('ks-mini'));
  $('#ksMe').onclick = e => { e.stopPropagation(); menu(); };
  $('#ksScope').onclick = e => { e.stopPropagation(); scopeMenu(); };
}

function setMini(on) { document.documentElement.classList.toggle('ks-mini', on); store.set('mini', on ? '1' : ''); dispatchEvent(new Event('resize')); }
function phoneClose() { document.documentElement.classList.remove('ks-phone-open'); }

/* what the numbers cover: the same choices as the hidden selects, shown as sidebar-style rows */
function scopeMenu() {
  let m = $('#ksScopeMenu');
  if (m && !m.hidden) { m.hidden = true; return; }
  if (!m) { m = document.createElement('div'); m.id = 'ksScopeMenu'; m.className = 'ks-menu ks-scopemenu'; m.setAttribute('role', 'menu'); document.body.append(m); }
  const sels = [['#scCompany', 'Company'], ['#scDept', 'Department'], ['#scDays', 'Period']].map(([q, l]) => [$(q), l]).filter(([el]) => el && !el.hidden && el.options.length > 1);
  const tick = '<svg class="ink-i" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  m.innerHTML = sels.map(([el, l], si) => `<div class="ks-mhead">${l}</div><div class="ks-mlist">${[...el.options].map((o, oi) => `<button data-s="${si}" data-v="${E(o.value)}" role="menuitemradio" aria-checked="${o.selected}" class="${o.selected ? 'on' : ''}"><span>${E(o.textContent)}</span>${o.selected ? tick : ''}</button>`).join('')}</div>`).join('<div class="ks-msep"></div>');
  m.querySelectorAll('[data-s]').forEach(b => b.onclick = () => {
    const el = sels[+b.dataset.s][0]; el.value = b.dataset.v; el.dispatchEvent(new Event('change', { bubbles: true }));
    m.hidden = true; setTimeout(draw, 50);
  });
  m.hidden = false;
  const r = $('#ksScope').getBoundingClientRect();
  m.style.left = Math.max(8, r.left) + 'px'; m.style.bottom = (innerHeight - r.top + 6) + 'px'; m.style.width = Math.max(240, r.width) + 'px';
}
document.addEventListener('click', e => { const m = $('#ksScopeMenu'); if (m && !m.hidden && !m.contains(e.target)) m.hidden = true; });

/* the menu above your name */
function menu() {
  let m = $('#ksMenu');
  if (m && !m.hidden) { m.hidden = true; return; }
  if (!m) { m = document.createElement('div'); m.id = 'ksMenu'; m.className = 'ks-menu'; m.setAttribute('role', 'menu'); document.body.append(m); }
  const me = S.me, admin = pages().find(g => g.name === 'Admin');
  const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
  const desk = K.desktop || {};
  m.innerHTML = `<div class="ks-mhead">${E(me.email)}</div>
    ${admin ? admin.items.map(i => `<button data-mp="${i.page}" role="menuitem">${ico(i.icon)}<span>${i.page === 'account' ? 'Your account' : E(i.label)}</span></button>`).join('') : `<button data-mp="account" role="menuitem">${ico('edit')}<span>Your account</span></button>`}
    <div class="ks-msep"></div>
    <button data-mt role="menuitem">${ico(dark ? 'sun' : 'moon')}<span>${dark ? 'Light' : 'Dark'} mode</span></button>
    <button data-mh role="menuitem">${ico('idea')}<span>Help: ask Bystander</span></button>
    <a href="/download" target="_blank" rel="noopener" role="menuitem">${ico('inbox')}<span>${desk.app ? (desk.on ? 'Kestrel Desktop: connected' : 'Kestrel Desktop: connecting…') : 'Get Kestrel Desktop for Mac'}</span></a>
    <div class="ks-msep"></div>
    <button data-act="logout" role="menuitem">${ico('dot')}<span>Sign out</span></button>`;
  m.querySelectorAll('[data-mp]').forEach(b => b.onclick = () => { m.hidden = true; S.shell.show(b.dataset.mp); phoneClose(); });
  m.querySelector('[data-mt]').onclick = () => { m.hidden = true; const t = document.querySelector('[data-ink=theme]'); if (t) t.click(); };
  m.querySelector('[data-mh]').onclick = () => { m.hidden = true; const b = $('#byBtn'); if (b) b.click(); };
  m.hidden = false;
  const r = $('#ksMe').getBoundingClientRect();
  m.style.left = Math.max(8, r.left) + 'px'; m.style.bottom = (innerHeight - r.top + 6) + 'px'; m.style.width = Math.max(240, Math.min(300, r.width)) + 'px';
}
document.addEventListener('click', e => { const m = $('#ksMenu'); if (m && !m.hidden && !m.contains(e.target)) m.hidden = true; });
document.addEventListener('keydown', e => { if (e.key === 'Escape') { const m = $('#ksMenu'); if (m) m.hidden = true; closeSearch(); phoneClose(); } });

/* search: Ink's search box, shown in a centred box */
function openSearch() {
  const box = $('#ksSearchBox'); if (!box) return;
  box.hidden = false; const inp = box.querySelector('input'); if (inp) { inp.value = ''; inp.focus(); }
}
function closeSearch() { const box = $('#ksSearchBox'); if (box) box.hidden = true; }
addEventListener('keydown', e => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') openSearch(); }, true);

function init() {
  if ($('#kside')) return;
  document.documentElement.classList.add('ks-on');
  if (store.get('mini') === '1' && innerWidth > 800) document.documentElement.classList.add('ks-mini');
  const shell = $('.ink-shell');
  shell.insertAdjacentHTML('afterbegin', '<aside id="kside" class="kside" aria-label="Sidebar"></aside>');
  document.body.insertAdjacentHTML('beforeend', '<div id="ksHold" hidden></div><button id="ksBurger" class="ks-burger" aria-label="Open the sidebar">☰</button><div id="ksShade" class="ks-shade"></div><div id="ksSearchBox" class="ks-searchbox" hidden><div class="ks-searchin"></div></div>');
  const sb = $('.ink-search'); if (sb) $('#ksSearchBox .ks-searchin').append(sb);
  $('#ksSearchBox').onclick = e => { if (e.target.id === 'ksSearchBox') closeSearch(); };
  const inp = sb && sb.querySelector('input');
  if (inp) { inp.addEventListener('blur', () => setTimeout(closeSearch, 220)); inp.addEventListener('keydown', e => { if (e.key === 'Enter') setTimeout(closeSearch, 50); }); }
  $('#ksBurger').onclick = () => document.documentElement.classList.add('ks-phone-open');
  $('#ksShade').onclick = phoneClose;
  K.onChats = (list) => { chats = list; draw(); };
  ['#scCompany', '#scDept', '#scDays'].forEach(q => { const el = $(q); if (el) el.addEventListener('change', () => setTimeout(draw, 0)); });
  K.api('/api/chats').then(list => { chats = list; draw(); }).catch(() => draw());
  dispatchEvent(new Event('resize'));
}

window.KSide = { init, mark: () => draw(), redraw: draw };
})();
