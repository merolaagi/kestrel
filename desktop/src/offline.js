'use strict';
const q = new URLSearchParams(location.search);
document.getElementById('msg').textContent = `${q.get('server') || 'The server'} did not answer (${q.get('error') || 'no connection'}).`;
document.getElementById('retry').onclick = () => { location.href = q.get('server'); };
