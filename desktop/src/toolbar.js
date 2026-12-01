'use strict';
const $ = id => document.getElementById(id);
let typing = false, agentT = 0;
function show(s) {
  if (!s) return;
  if (s.tab) { const sb = s.tab === 'sandbox'; $('nav').hidden = sb; $('sbTitle').hidden = !sb; $('tBrowser').classList.toggle('on', !sb); $('tSandbox').classList.toggle('on', sb); }
  $('back').disabled = !s.back; $('fwd').disabled = !s.forward; $('reload').textContent = s.loading ? '✕' : '↻';
  if (!typing && s.url !== undefined) $('url').value = s.url === 'about:blank' ? '' : s.url;
}
$('back').onclick = () => bar.cmd('back'); $('fwd').onclick = () => bar.cmd('forward'); $('reload').onclick = () => bar.cmd('reload');
document.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => bar.cmd('tab', b.dataset.tab));
$('close').onclick = () => bar.cmd('close');
$('more').onclick = () => { $('menu').hidden = !$('menu').hidden; };
document.querySelectorAll('#menu [data-c]').forEach(b => b.onclick = () => { $('menu').hidden = true; bar.cmd(b.dataset.c); });
$('url').onfocus = () => { typing = true; $('url').select(); }; $('url').onblur = () => { typing = false; };
$('f').onsubmit = e => { e.preventDefault(); typing = false; bar.cmd('go', $('url').value.trim()); $('url').blur(); };
bar.on('state', show); bar.on('pane', show);
bar.on('agent', () => { $('agent').hidden = false; clearTimeout(agentT); agentT = setTimeout(() => { $('agent').hidden = true; }, 4000); });
bar.state().then(show);
