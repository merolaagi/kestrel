'use strict';
let mode = 'line';
document.addEventListener('pointerdown', e => { if (mode === 'line' && e.button === 0) { window.div.start(); } });
document.addEventListener('pointermove', e => { if (mode === 'drag') window.div.move(e.clientX); });
const end = () => { if (mode === 'drag') window.div.end(); };
document.addEventListener('pointerup', end); window.addEventListener('blur', end);
document.addEventListener('dblclick', () => window.div.reset());
window.div.on(m => { mode = m; document.body.classList.toggle('drag', m === 'drag'); });
