'use strict';
const $ = (id) => document.getElementById(id);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
const size = (n) => { if (n == null) return 'None'; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (n >= 100 || i < 2 ? Math.round(n) : n.toFixed(1)) + ' ' + u[i]; };
const pct = (n) => n == null ? 'None' : n + '%';
const when = (t) => new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
let nowData = null, range = '1h', me = null, used = false;
const PAGES = ['overview', 'resources', 'databases', 'password'], ADMIN_PAGES = ['users', 'audit', 'settings'];
['pointerdown', 'keydown', 'wheel'].forEach((t) => addEventListener(t, () => { used = true; }, { passive: true }));

// Every request goes through here. Refreshes while nobody uses the page don't keep the session alive.
async function api(path, method = 'GET', body) {
  const headers = {};
  if (method === 'GET' && !used) headers['X-Background'] = '1';
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method === 'GET') used = false;
  const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  let data = null; try { data = await r.json(); } catch { /* no content */ }
  if (r.status === 401 && path !== '/api/signin') { showSignIn(me ? 'Your session has ended. Sign in again.' : ''); }
  if (!r.ok) { const e = new Error(data && typeof data.detail === 'string' ? data.detail : 'That did not work. Check what you entered.'); e.status = r.status; throw e; }
  return data;
}
const message = (id, text) => { $(id).textContent = text || ''; $(id).hidden = !text; };

function state(d) {
  const label = d.state[0].toUpperCase() + d.state.slice(1) + (d.maintenance ? ', in maintenance' : '');
  return [label, d.state === 'crashed' ? 'critical' : d.maintenance ? 'warning' : d.state === 'running' ? 'good' : 'quiet'];
}
function rows(body, list, cells) {
  body.replaceChildren(...list.map((d) => {
    const tr = el('tr'); const h = el('th', d.name); h.scope = 'row'; tr.append(h);
    cells(d).forEach((c) => tr.append(Array.isArray(c) ? el('td', c[0], c[1]) : el('td', c)));
    return tr;
  }));
}
function attention(n) {
  const out = [], h = n.host, mem = h.memory_used / h.memory_total, free = h.disk_free / h.disk_total;
  if (n.status_error) out.push(['Critical', 'Cannot read the database status: ' + n.status_error]);
  (n.databases || []).filter((d) => d.state === 'crashed').forEach((d) => out.push(['Critical', d.name + ' has crashed.']));
  if (n.store.error) out.push(['Critical', 'Readings cannot be stored. ' + n.store.waiting + ' are waiting in memory. ' + n.store.error]);
  if (n.certificate_days != null && n.certificate_days < 30) out.push(['Warning', 'The HTTPS certificate ends in ' + n.certificate_days + ' days. Run scripts/deploy.sh on the server to renew it.']);
  if (free < 0.1) out.push(['Warning', 'Only ' + size(h.disk_free) + ' free on the data disk.']);
  if (mem > 0.85) out.push(['Warning', 'Memory is ' + Math.round(mem * 100) + '% in use.']);
  $('attention').replaceChildren(...(out.length ? out.map(([lv, text]) => {
    const r = el('div', undefined, 'row'); r.append(el('b', lv, lv.toLowerCase()), el('span', text)); return r;
  }) : [el('p', 'Nothing right now.', 'quiet')]));
}
function kpi(name, value, extra) { const d = el('div'); d.append(el('span', name), el('b', value), ' ', el('i', extra)); return d; }
function drawNow(n) {
  const h = n.host, dbs = n.databases || [];
  $('m-server').textContent = 'Server ' + n.server;
  $('m-at').textContent = 'Read at ' + new Date(n.at).toLocaleTimeString();
  $('dbfarm').textContent = n.dbfarm;
  $('host-line').textContent = n.server + ', ' + n.cores + ' cores, ' + size(h.memory_total) + ' memory';
  attention(n);
  $('kpis').replaceChildren(
    kpi('Databases running', n.databases ? String(dbs.filter((d) => d.state === 'running').length) : 'Unknown', n.databases ? 'of ' + dbs.length : ''),
    kpi('CPU load', h.cpu_pct + '%', 'of ' + n.cores + ' cores'),
    kpi('Memory in use', Math.round(100 * h.memory_used / h.memory_total) + '%', 'of ' + size(h.memory_total)),
    kpi('Free on data disk', size(h.disk_free), 'of ' + size(h.disk_total)));
  rows($('db-short'), dbs, (d) => [state(d), d.uptime || 'None', pct(d.cpu_pct), size(d.resident)]);
  rows($('db-long'), dbs, (d) => [state(d), d.last_start || 'Never', String(d.starts), String(d.crashes), d.pid ? String(d.pid) : 'None', d.threads ? String(d.threads) : 'None', size(d.resident), size(d.mapped)]);
}

function chart(name, col, top, topLabel, fmt, data) {
  const pts = data.points.map((p) => [p[0], p[col]]).filter((p) => p[1] != null);
  const card = el('div', undefined, 'card'), head = el('h2', name), val = el('div', '', 'val'), at = el('div', '', 'small quiet');
  const plot = el('div', undefined, 'plot'), y = el('div', undefined, 'y'), right = el('div'); right.style.cssText = 'flex:1;min-width:0';
  y.append(el('span', topLabel), el('span', '0'));
  const area = el('div', undefined, 'area'), cross = el('div', undefined, 'cross'), x = el('div', undefined, 'x');
  x.append(el('span', when(data.start)), el('span', 'Now'));
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 100 100'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('role', 'img');
  const runs = []; let last = null;                       // break the line where readings are missing
  pts.forEach((p) => { if (!last || p[0] - last[0] > data.gap) runs.push([]); runs[runs.length - 1].push(p); last = p; });
  const X = (p) => (p[0] * 100).toFixed(2), Y = (p) => (100 - Math.min(p[1] / top, 1) * 100).toFixed(2);
  runs.forEach((r) => {
    const line = 'M' + r.map((p) => X(p) + ' ' + Y(p)).join('L') + (r.length === 1 ? 'h.01' : '');
    const fill = document.createElementNS(ns, 'path'); fill.setAttribute('d', line + 'V100H' + X(r[0]) + 'Z'); fill.setAttribute('fill', '#008C7A'); fill.setAttribute('fill-opacity', '.1');
    const path = document.createElementNS(ns, 'path');
    Object.entries({ d: line, fill: 'none', stroke: '#008C7A', 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'vector-effect': 'non-scaling-stroke' }).forEach(([k, v]) => path.setAttribute(k, v));
    svg.append(fill, path);
  });
  const span = new Date(data.end) - new Date(data.start);
  const show = (p) => { val.textContent = p ? fmt(p[1]) : 'No readings yet'; at.textContent = p ? when(+new Date(data.start) + p[0] * span) : ''; };
  const newest = pts[pts.length - 1]; show(newest);
  svg.setAttribute('aria-label', name + (newest ? ', latest ' + fmt(newest[1]) : ', no readings yet'));
  area.addEventListener('pointermove', (e) => {
    if (!pts.length) return; const b = area.getBoundingClientRect(), f = (e.clientX - b.left) / b.width;
    const p = pts.reduce((a, q) => Math.abs(q[0] - f) < Math.abs(a[0] - f) ? q : a); show(p); cross.style.display = 'block'; cross.style.left = p[0] * 100 + '%';
  });
  area.addEventListener('pointerleave', () => { cross.style.display = 'none'; show(newest); });
  area.append(svg, cross); right.append(area, x); plot.append(y, right); card.append(head, val, at, plot); return card;
}
async function drawHistory() {
  const asked = range, d = await api('/api/history?range=' + asked); if (asked !== range || !nowData) return;
  const h = nowData.host, top = (n) => Math.max(10, ...d.points.map((p) => p[n] || 0)) > 40 ? 100 : 40;
  $('hist-note').hidden = !d.error; $('hist-note').textContent = d.error || '';
  const cpu = top(1), io = top(2);
  $('charts').replaceChildren(
    chart('CPU load', 1, cpu, cpu + '%', (v) => v.toFixed(1) + '%', d),
    chart('I/O wait', 2, io, io + '%', (v) => v.toFixed(1) + '%', d),
    chart('Memory in use', 3, h.memory_total, size(h.memory_total), size, d),
    chart('Data disk in use', 4, h.disk_total, size(h.disk_total), size, d));
}
function page() {
  const want = location.hash.slice(1), allowed = me.must_change_password ? ['password'] : me.role === 'admin' ? PAGES.concat(ADMIN_PAGES) : PAGES;
  const p = allowed.includes(want) ? want : allowed[0];
  document.querySelectorAll('[data-page]').forEach((s) => { s.hidden = s.dataset.page !== p; });
  document.querySelectorAll('nav a').forEach((a) => a.getAttribute('href') === '#' + p ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  return p;
}
async function refresh() {
  if (!me || me.must_change_password) return;
  try {
    nowData = await api('/api/now'); drawNow(nowData);
    if (me && page() === 'resources' && !document.querySelector('.area:hover')) await drawHistory();
    $('offline').hidden = true;
  } catch (e) {
    if (!me) return;
    message('offline', e.status === 503 ? e.message : 'The portal service is not answering. These figures may be out of date.');
  }
}
function openPage() {
  const p = page(); $('secret').hidden = true; $('secret').replaceChildren();
  ['user-err', 'audit-err', 'set-err', 'set-ok', 'pw-err', 'pw-ok'].forEach((id) => message(id, ''));
  if (p === 'users') drawUsers(); else if (p === 'audit') drawAudit(true); else if (p === 'settings') drawSettings();
  else if (p !== 'password') refresh();
}

function showSignIn(why) {
  me = null; nowData = null; $('shell').hidden = true; $('signin').hidden = false; message('si-err', why); $('si-pass').value = '';
  ['user-rows', 'audit-rows', 'db-short', 'db-long', 'kpis', 'charts', 'attention', 'secret'].forEach((id) => $(id).replaceChildren());
}
function start(user) {
  me = user; $('signin').hidden = true; $('shell').hidden = false; $('si-pass').value = '';
  $('m-user').textContent = 'Signed in as ' + me.user_name + ' (' + (me.role === 'admin' ? 'Admin' : 'Viewer') + ')';
  $('m-version').textContent = 'Version ' + me.version; $('pw-user').value = me.user_name;
  $('pw-why').textContent = me.must_change_password ? 'Choose your own password before you continue.' : '';
  document.querySelectorAll('[data-admin]').forEach((e) => { e.hidden = me.role !== 'admin' || me.must_change_password; });
  openPage();
}
// Runs a form's work once, with the button off meanwhile, and shows what went wrong beside it
function form(id, errId, work) {
  $(id).addEventListener('submit', async (ev) => {
    ev.preventDefault(); const b = ev.target.querySelector('button.btn'); b.disabled = true; message(errId, '');
    try { await work(); } catch (e) { message(errId, e.status ? e.message : 'The portal service is not answering.'); } finally { b.disabled = false; }
  });
}
form('signin-form', 'si-err', async () => { start(await api('/api/signin', 'POST', { user_name: $('si-name').value, password: $('si-pass').value })); });
$('signout').addEventListener('click', async () => { try { await api('/api/signout', 'POST'); showSignIn(''); } catch (e) { if (me) message('offline', 'You are still signed in, because the portal service is not answering.'); } });
form('pw-form', 'pw-err', async () => {
  message('pw-ok', '');
  if ($('pw-new').value !== $('pw-again').value) { const e = new Error('The new passwords differ.'); e.status = 400; throw e; }
  await api('/api/me/password', 'POST', { current: $('pw-old').value, new: $('pw-new').value });
  $('pw-form').reset(); const first = me.must_change_password; start(await api('/api/me'));
  if (first) { location.hash = 'overview'; openPage(); } else message('pw-ok', 'Password changed.');
});

function showSecret(d) {
  const p = el('p', 'Temporary password for ' + d.user_name + '. It is shown only now, and must be changed at the first sign-in.'); p.style.margin = '0 0 8px';
  $('secret').replaceChildren(p, el('code', d.temporary_password)); $('secret').hidden = false;
}
async function drawUsers() {
  let list; try { list = await api('/api/users'); } catch (e) { return message('user-err', e.message); }
  const act = (work) => async () => { message('user-err', ''); try { await work(); } catch (e) { message('user-err', e.message || 'That did not work.'); } drawUsers(); };
  $('user-rows').replaceChildren(...list.map((u) => {
    const tr = el('tr'), h = el('th', u.user_name), mine = u.user_name === me.user_name; h.scope = 'row';
    const role = el('select'); role.setAttribute('aria-label', 'Role of ' + u.user_name);
    [['viewer', 'Viewer'], ['admin', 'Admin']].forEach(([v, t]) => { const o = el('option', t); o.value = v; role.append(o); }); role.value = u.role; role.disabled = mine;
    role.addEventListener('change', act(() => api('/api/users/' + u.id, 'PATCH', { role: role.value })));
    const cell = el('td'), acts = el('div', undefined, 'acts'), roleCell = el('td'); roleCell.append(role);
    if (!mine) {
      const reset = el('button', 'New password', 'btn'), toggle = el('button', u.enabled ? 'Disable' : 'Enable', 'btn');
      reset.setAttribute('aria-label', 'New password for ' + u.user_name); toggle.setAttribute('aria-label', toggle.textContent + ' ' + u.user_name);
      reset.addEventListener('click', act(async () => { if (confirm('Give ' + u.user_name + ' a new temporary password? Their current one stops working.')) showSecret(await api('/api/users/' + u.id + '/reset', 'POST')); }));
      toggle.addEventListener('click', act(() => api('/api/users/' + u.id, 'PATCH', { enabled: !u.enabled })));
      acts.append(reset, toggle);
    } else acts.append(el('span', 'This is you', 'quiet'));
    cell.append(acts);
    tr.append(h, el('td', u.display_name), roleCell, el('td', !u.enabled ? 'Disabled' : u.must_change_password ? 'Must choose a password' : 'Active', u.enabled ? '' : 'critical'), el('td', u.last_sign_in ? when(u.last_sign_in) : 'Never'), cell);
    return tr;
  }));
}
form('user-form', 'user-err', async () => {
  const d = await api('/api/users', 'POST', { user_name: $('nu-name').value, display_name: $('nu-full').value, role: $('nu-role').value });
  $('user-form').reset(); showSecret(d); await drawUsers();
});

const ACTIONS = { sign_in: 'Sign in', sign_out: 'Sign out', change_password: 'Change password', create_user: 'Add user', change_user: 'Change user', reset_password: 'New password', change_setting: 'Change setting', refused: 'Refused' };
let auditLast = null;
async function drawAudit(fresh) {
  let list; try { list = await api('/api/audit?search=' + encodeURIComponent($('audit-q').value) + (fresh || !auditLast ? '' : '&before=' + auditLast)); } catch (e) { return message('audit-err', e.message); }
  const made = list.map((r) => {
    const tr = el('tr'), good = r.outcome === 'succeeded';
    tr.append(el('td', when(r.at)), el('td', r.user), el('td', ACTIONS[r.action] || r.action), el('td', r.detail || ''), el('td', good ? 'Succeeded' : (r.outcome === 'refused' ? 'Refused' : 'Failed') + (r.error ? ': ' + r.error : ''), good ? '' : 'critical'), el('td', r.address || ''));
    return tr;
  });
  if (fresh) $('audit-rows').replaceChildren(...made); else $('audit-rows').append(...made);
  if (fresh && !made.length) { const tr = el('tr'), td = el('td', 'Nothing found.', 'quiet'); td.colSpan = 6; tr.append(td); $('audit-rows').append(tr); }
  if (list.length) auditLast = list[list.length - 1].id;
  $('audit-more').hidden = list.length < 50;
}
form('audit-form', 'audit-err', () => drawAudit(true));
$('audit-more').addEventListener('click', () => drawAudit(false));

let days = null, asking = 0;
async function drawSettings() {
  try { const d = await api('/api/settings'); days = d.query_history_days; $('set-days').value = days; $('set-hint').textContent = 'The default is ' + d.default_query_history_days + ' days. Older queries are removed.'; } catch (e) { message('set-err', e.message); }
}
$('set-days').addEventListener('input', async () => {
  const n = Number($('set-days').value), turn = ++asking; message('set-ok', '');
  if (!Number.isInteger(n) || n < 1 || n > 3650) { $('set-hint').textContent = 'Choose between 1 and 3650 days.'; return; }
  if (n >= days) { $('set-hint').textContent = 'Nothing is removed by this change.'; return; }
  try { const d = await api('/api/settings/preview?days=' + n); if (turn === asking) $('set-hint').textContent = d.to_remove ? d.to_remove.toLocaleString() + ' stored queries are older than this and will be removed.' : 'No stored queries are older than this.'; } catch (e) { message('set-err', e.message); }
});
form('settings-form', 'set-err', async () => { const n = Number($('set-days').value); await api('/api/settings', 'PUT', { query_history_days: n }); days = n; message('set-ok', 'Saved.'); });

[['1h', '1 hour'], ['24h', '24 hours'], ['7d', '7 days']].forEach(([k, label]) => {
  const b = el('button', label); b.type = 'button'; b.setAttribute('aria-pressed', String(k === range));
  b.addEventListener('click', () => { range = k; [...$('ranges').children].forEach((x) => x.setAttribute('aria-pressed', String(x === b))); refresh(); });
  $('ranges').append(b);
});
addEventListener('hashchange', () => { if (me) openPage(); });
setInterval(refresh, 15000);
api('/api/me').then(start, (e) => { if (e.status !== 401) showSignIn('The portal service is not answering.'); });
