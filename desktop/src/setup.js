'use strict';
const q = new URLSearchParams(location.search);
document.getElementById('server').value = q.get('server') || '';
document.getElementById('f').onsubmit = async e => {
  e.preventDefault();
  const r = await window.kestrelSetup.save(document.getElementById('server').value);
  const err = document.getElementById('err');
  if (!r.ok) { err.textContent = r.error || 'Could not use that address'; err.hidden = false; }
};
