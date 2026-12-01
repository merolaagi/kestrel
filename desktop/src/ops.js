// The agent's steps in the test browser. Each returns { ok, text, url, title, image? }.
//
// Pages are described the way browser agents read them: the visible text, then every link, button and field that
// can be used, numbered. The numbers are written onto the page (data-kestrel-n) so a click or a typed value goes to
// exactly the element the model saw. Clicks are real mouse events at the element's centre, and typing is real text
// input, so pages react as they would to a person.
'use strict';

const LIST = `(() => {
  const vis = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const sel = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=tab],[role=checkbox],[role=menuitem],[contenteditable=true],[onclick]';
  document.querySelectorAll('[data-kestrel-n]').forEach(e => e.removeAttribute('data-kestrel-n'));
  const out = []; let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    if (!vis(el) || el.disabled) continue;
    n++; el.setAttribute('data-kestrel-n', n);
    const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    const kind = tag === 'a' ? 'link' : tag === 'input' ? (['submit', 'button', 'reset'].includes(type) ? 'button' : (type || 'text') + ' field') :
      tag === 'select' ? 'dropdown' : tag === 'textarea' ? 'text box' : el.getAttribute('role') || tag;
    const label = (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('title') ||
      el.getAttribute('name') || (el.labels && el.labels[0] && el.labels[0].innerText) || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
    let extra = '';
    if (tag === 'a') { try { extra = ' -> ' + new URL(el.href).pathname.slice(0, 60); } catch (e) {} }
    if (tag === 'input' && !['submit', 'button', 'checkbox', 'radio', 'password'].includes(type) && el.value) extra = ' = ' + JSON.stringify(el.value.slice(0, 40));
    if (type === 'checkbox' || type === 'radio') extra = el.checked ? ' (checked)' : ' (not checked)';
    if (tag === 'select') extra = ' = ' + JSON.stringify((el.options[el.selectedIndex] || {}).text || '');
    out.push('[' + n + '] ' + kind + ' ' + JSON.stringify(label) + extra);
    if (n >= 150) break;
  }
  const text = (document.body ? document.body.innerText : '').replace(/\\n{3,}/g, '\\n\\n').trim();
  const y = Math.round(scrollY), H = Math.max(document.documentElement.scrollHeight, 1);
  return { title: document.title, url: location.href, text: text.slice(0, 7000) + (text.length > 7000 ? '\\n…' : ''),
           els: out.join('\\n'), where: 'Scrolled ' + Math.round(100 * (y + innerHeight) / H) + '% of the page' };
})()`;

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function settle(wc, ms = 15000) {
  const t0 = Date.now();
  await sleep(250);
  while (wc.isLoading() && Date.now() - t0 < ms) await sleep(150);
  await sleep(400);
}

async function snapshot(wc, withImage) {
  const s = await wc.executeJavaScript(LIST, true);
  const r = { ok: true, url: s.url, title: s.title,
    text: `${s.text}\n\n${s.where}. What can be used on the page:\n${s.els || '(nothing)'}` };
  if (withImage) r.image = await shot(wc);
  return r;
}

async function shot(wc) {
  try {
    let img = await wc.capturePage();
    if (img.isEmpty()) return '';
    const { width } = img.getSize();
    if (width > 1100) img = img.resize({ width: 1100, quality: 'good' });
    return 'data:image/jpeg;base64,' + img.toJPEG(68).toString('base64');
  } catch { return ''; }
}

async function centre(wc, n) {
  return wc.executeJavaScript(`(() => { const el = document.querySelector('[data-kestrel-n="${+n}"]'); if (!el) return null;
    el.scrollIntoView({ block: 'center', inline: 'center' }); const r = el.getBoundingClientRect();
    const o = el.style.outline; el.style.outline = '3px solid #b07a1e'; setTimeout(() => { el.style.outline = o; }, 900);
    return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), tag: el.tagName.toLowerCase(), type: (el.type || '').toLowerCase() }; })()`, true);
}

async function run(wc, op, a) {
  try {
    if (op === 'browser_open') {
      if (!/^https?:\/\//.test(a.url || '')) return { ok: false, text: 'Only http and https addresses' };
      await wc.loadURL(a.url).catch(e => { if (!/ERR_ABORTED/.test(String(e))) throw e; });
      await settle(wc);
      return snapshot(wc, true);
    }
    if (op === 'browser_read') return snapshot(wc, false);
    if (op === 'browser_screenshot') { const r = await snapshot(wc, true); r.text = 'Screenshot taken.\n\n' + r.text.slice(0, 1500); return r; }
    if (op === 'browser_back') {
      if (!wc.navigationHistory.canGoBack()) return { ok: false, text: 'There is no page to go back to' };
      wc.navigationHistory.goBack(); await settle(wc); return snapshot(wc, false);
    }
    if (op === 'browser_scroll') {
      await wc.executeJavaScript(`scrollBy(0, ${a.direction === 'up' ? -1 : 1} * innerHeight * 0.85)`, true);
      await sleep(350); return snapshot(wc, false);
    }
    if (op === 'browser_click' || op === 'browser_type') {
      await wc.executeJavaScript(LIST, true);   // number the page as it is now, in case it changed since the model read it
      const c = await centre(wc, a.element);
      if (!c) return { ok: false, text: `There is no element [${a.element}] on the page now. Read the page again.` };
      await sleep(120);
      const click = async () => {
        wc.sendInputEvent({ type: 'mouseMove', x: c.x, y: c.y });
        wc.sendInputEvent({ type: 'mouseDown', x: c.x, y: c.y, button: 'left', clickCount: 1 });
        wc.sendInputEvent({ type: 'mouseUp', x: c.x, y: c.y, button: 'left', clickCount: 1 });
      };
      if (op === 'browser_click') { await click(); await settle(wc); return snapshot(wc, true); }
      if (c.tag === 'select') {
        const ok = await wc.executeJavaScript(`(() => { const el = document.querySelector('[data-kestrel-n="${+a.element}"]');
          const o = [...el.options].find(o => o.text.trim().toLowerCase() === ${JSON.stringify(String(a.text || '').toLowerCase())} || o.value === ${JSON.stringify(String(a.text || ''))});
          if (!o) return false; el.value = o.value; el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); return true; })()`, true);
        if (!ok) return { ok: false, text: `No option "${a.text}" in that dropdown` };
      } else {
        await click();
        await wc.executeJavaScript(`(() => { const el = document.querySelector('[data-kestrel-n="${+a.element}"]'); if (el && 'select' in el) el.select(); })()`, true);
        await wc.insertText(String(a.text || ''));
        if (a.submit) { wc.sendInputEvent({ type: 'keyDown', keyCode: 'Return' }); wc.sendInputEvent({ type: 'char', keyCode: '\r' }); wc.sendInputEvent({ type: 'keyUp', keyCode: 'Return' }); }
      }
      await settle(wc, a.submit ? 15000 : 1500);
      return snapshot(wc, !!a.submit);
    }
    return { ok: false, text: `Kestrel Desktop does not know the step ${op}. Update the app.` };
  } catch (e) {
    return { ok: false, text: `${op} failed: ${e && e.message || e}` };
  }
}

module.exports = { run };
