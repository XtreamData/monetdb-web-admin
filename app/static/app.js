'use strict';
const $ = (id) => document.getElementById(id);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
const size = (n) => { if (n == null) return 'None'; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (n >= 100 || i < 2 ? Math.round(n) : n.toFixed(1)) + ' ' + u[i]; };
const pct = (n) => n == null ? 'None' : n + '%';
const when = (t) => new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
let nowData = null, range = '1h', me = null, used = false;
const PAGES = ['overview', 'queries', 'history', 'alerts', 'databases', 'storage', 'maintenance', 'about', 'password'], ADMIN_PAGES = ['users', 'dbusers', 'audit', 'serverlog', 'settings'];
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
  if (!r.ok) { const e = new Error(data && typeof data.detail === 'string' ? data.detail : 'That did not work. Check what you entered.'); e.status = r.status; e.reason = r.headers.get('X-Reason'); throw e; }
  return data;
}
const pill = (text, cls) => el('span', text, 'pill' + (cls ? ' ' + cls : ''));
const message = (id, text) => { $(id).textContent = text || ''; $(id).hidden = !text; };

function state(d) {
  const label = d.state[0].toUpperCase() + d.state.slice(1) + (d.maintenance ? ', in maintenance' : '');
  return pill(label, d.state === 'crashed' ? 'critical' : d.maintenance ? 'warning' : d.state === 'running' ? 'good' : '');
}
function rows(body, list, cells) {
  body.replaceChildren(...list.map((d) => {
    const tr = el('tr'); const h = el('th', d.name); h.scope = 'row'; tr.append(h);
    cells(d).forEach((c) => { const td = Array.isArray(c) ? el('td', c[0], c[1]) : el('td'); if (!Array.isArray(c)) td.append(c); tr.append(td); });
    return tr;
  }));
}
const acting = {};                                          // databases that are being changed, and the word for it
function databaseActions(d) {
  if (acting[d.name]) return el('span', acting[d.name] + '…', 'quiet');
  if (nowData && ((nowData.deleting || {})[d.name] || {}).state === 'working') return el('span', 'Taking a snapshot, then deleting…', 'quiet');
  const acts = el('div', undefined, 'acts');
  const add = (action, label, cls) => { const b = el('button', label, 'btn' + cls); b.type = 'button'; b.setAttribute('aria-label', label + ' for ' + d.name); b.addEventListener('click', () => action === 'settings' ? openSettings(d.name) : action === 'delete' ? askDelete(d) : askDatabase(d, action)); acts.append(b); };
  add('settings', 'Settings', '');
  if (me.role !== 'admin') return acts;
  if (d.name === 'webadmin') { acts.append(el('span', 'Protected, the portal needs it', 'quiet')); return acts; }
  if (d.state === 'running') add('stop', 'Stop', ' danger'); else if (d.state !== 'starting') add('start', 'Start', '');
  if (!d.maintenance) add('lock', 'Start maintenance', ''); else if (d.state === 'running') add('release', 'End maintenance', '');
  if (d.state === 'running') add('kill', 'Kill', ' danger'); else if (d.state !== 'starting') add('delete', 'Delete', ' danger');
  return acts;
}
const DB_ACTIONS = {
  start: ['Start', 'Starting', (d) => d.maintenance ? 'It stays in maintenance mode, so only MonetDB\'s administrator can sign in. When it runs, you can end maintenance mode.' : 'Everyone can use it as soon as it has started. After a crash this can take longer.'],
  stop: ['Stop', 'Stopping', () => 'Everyone is disconnected, running queries end without a result, and changes that are not committed are undone. MonetDB waits up to a minute for this, unless your server is set differently, and then forces it.'],
  kill: ['Kill', 'Killing', () => 'Only for when Stop does not work. The database is ended at once, without time to finish. Everyone is disconnected, and what was not committed is lost. MonetDB counts it as a crash, and repairs the database at its next start.'],
  lock: ['Start maintenance for', 'Changing', (d) => 'From now on only MonetDB\'s administrator can sign in' + (d.state === 'running' ? '. Whoever is connected now stays connected' : ', and the database does not start when someone connects') + '.'],
  release: ['End maintenance for', 'Changing', () => 'Everyone with a login can sign in. The portal first checks that MonetDB\'s well-known first password was changed.']};
function askDatabase(d, action) {
  const [verb, doing, text] = DB_ACTIONS[action];
  $('d-ask-also').hidden = !['stop', 'kill'].includes(action) || d.maintenance; $('d-lock').checked = false;
  confirmDatabase(d, verb + ' ' + d.name + '?', text(d), [], { start: 'Start', stop: 'Stop', kill: 'Kill', lock: 'Start maintenance', release: 'End maintenance' }[action], ['stop', 'kill', 'lock'].includes(action), () => {
    const lock = ['stop', 'kill'].includes(action) && !d.maintenance && $('d-lock').checked; changeDatabase(d.name, lock ? ['lock', action] : [action], doing);
  });
}
// Asks first. With `connected`, it also shows who would notice
async function confirmDatabase(d, title, text, list, yes, connected, go, typed) {
  $('d-ask-name').hidden = !typed; $('d-name').value = ''; $('d-yes').disabled = !!typed; $('d-name').oninput = () => { $('d-yes').disabled = !!typed && $('d-name').value !== d.name; };
  const who = $('d-ask-who'), about = d.name + title; who.textContent = '';
  $('d-ask-title').textContent = title; $('d-ask-text').textContent = text; $('d-ask-list').replaceChildren(...list.map((t) => el('li', t))); message('d-ask-err', '');
  $('d-yes').textContent = yes; $('d-yes').onclick = () => { $('d-ask').close(); go(); };
  $('d-ask').dataset.about = about; $('d-ask').showModal();
  if (d.state !== 'running' || !connected) return;
  who.textContent = 'Looking who is connected…'; let line;
  try {
    const a = await api('/api/activity?database=' + encodeURIComponent(d.name)), busy = a.queries.filter((q) => !q.finished).length, n = a.sessions.length;
    const names = [...new Set(a.sessions.map((s) => s.user + (s.application ? ' (' + s.application + ')' : '')))];
    line = !n ? 'Nobody is connected now.' : (n === 1 ? '1 session is' : n + ' sessions are') + ' connected now: ' + names.slice(0, 6).join(', ') + (names.length > 6 ? ' and others' : '') + '. ' + (busy === 1 ? '1 query is' : (busy || 'No') + ' queries are') + ' running or paused.';
  } catch (e) { line = 'It is not known who is connected. ' + (e.status ? e.message : ''); }
  const busy = nowData && nowData.maintaining; if (busy && busy.database === d.name) line += ' Table maintenance is running, and is cut off by this.';
  if ($('d-ask').dataset.about === about) who.textContent = line;
}
function askDelete(d) {
  $('d-ask-also').hidden = true;
  confirmDatabase(d, 'Delete ' + d.name + '?', 'All its data is deleted, and the portal cannot undo this. First the database starts read-only and MonetDB takes a snapshot of it. If that does not work, nothing is deleted.', [
    'The snapshot stays on the server, on the disk that MonetDB uses for snapshots. Someone can restore it there with: monetdb snapshot restore',
    'Settings such as the memory limit are not in a snapshot. They are written to the Audit Log.',
    'A large database needs time, and disk space for the snapshot.'], 'Delete', false, async () => {
    message('d-note', '');
    try { await api('/api/databases/delete', 'POST', { database: d.name, typed: d.name }); } catch (e) { return message('d-note', d.name + ': ' + (e.status ? e.message : 'The portal service is not answering. Look at the state in a moment.')); }
    for (;;) {
      await refresh(); const job = nowData && (nowData.deleting || {})[d.name]; if (!me || !job) return;
      if (job.state !== 'working') { if (page() === 'databases') message('d-note', job.error ? d.name + ': ' + job.error : d.name + ' is deleted. Its snapshot is of ' + job.snapshot + '.'); return; }
      await new Promise((r) => setTimeout(r, 2000));
    }
  }, true);
}
// Settings of one database. show and read translate between MonetDB's value and the field
const GB = 1024 ** 3, same = (v) => v;
const SETTINGS = {
  memmaxsize: ['Memory limit, GB', 'The most memory this database should use. Temporary files on disk are not limited.', (v) => String(+(v / GB).toFixed(2)), (t) => String(Math.round(t * GB)), 0.25],
  nclients: ['Connections', 'How many can be connected at the same time. The portal uses one.', same, same, 1],
  nthreads: ['Worker threads', 'More threads make one query faster, but leave less for others. Normally the number of cores.', same, same, 1],
  ncopyintothreads: ['Threads for COPY INTO', 'For loading CSV files. Normally the same as worker threads.', same, same, 1],
  idletimeout: ['Idle timeout, seconds', 'Closes a connection that does nothing for this long while its transaction is open. 0 means never.', same, same, 1],
  readonly: ['Read-only', 'Nobody can change data or tables.', same, same]};
let settingsOf = null;                                     // {name, was: {setting: own value or null}}
async function openSettings(name) {
  message('d-note', ''); closeNew(); message('s-err', ''); let r;
  try { r = await api('/api/database-settings?database=' + encodeURIComponent(name)); } catch (e) { return message('d-note', e.status ? e.message : 'The portal service is not answering.'); }
  if (!me) return;
  const can = me.role === 'admin' && name !== 'webadmin', all = Object.fromEntries(r.settings.map((x) => [x.name, x])), shown = (key, v) => v == null ? '' : SETTINGS[key][2](v);
  settingsOf = { name, was: {}, limits: r.limits };
  $('s-title').textContent = 'Settings of ' + name; $('s-save').hidden = !can;
  $('s-hint').textContent = can ? 'Leave a field empty for MonetDB\'s default. MonetDB takes new settings only while the database is stopped, so saving restarts it if it runs.' : name === 'webadmin' ? 'The portal needs this database, so its settings cannot be changed here.' : 'Only an Admin can change these.';
  $('s-fields').replaceChildren(...Object.keys(SETTINGS).filter((key) => all[key]).map((key) => {
    const [label, hint, , , step] = SETTINGS[key], x = all[key], own = x.own ? x.value : null, limit = r.limits[key], box = el('label', label); settingsOf.was[key] = own;
    let f;
    if (limit) { f = el('input'); f.type = 'number'; f.step = 'any'; if (step === 1) f.step = 1; f.min = shown(key, limit[0]); f.max = key === 'memmaxsize' ? Math.floor(limit[1] / GB * 100) / 100 : limit[1]; f.placeholder = 'Default' + (!x.own && x.value ? ': ' + shown(key, x.value) : ''); f.value = shown(key, own); }
    else { f = el('select'); [['', 'Default' + (!x.own && x.value ? ': ' + x.value : '')], ['yes', 'Yes'], ['no', 'No']].forEach(([v, t]) => { const o = el('option', t); o.value = v; f.append(o); }); f.value = own || ''; }
    f.id = 's-' + key; f.disabled = !can; f.dataset.first = f.value; box.append(f, el('span', hint + (limit ? ' From ' + f.min + ' to ' + f.max + '.' : ''), 'hint')); return box;
  }));
  $('s-other').replaceChildren(...r.settings.filter((x) => !SETTINGS[x.name]).map((x) => { const tr = el('tr'); tr.append(el('td', x.name), el('td', x.value == null ? 'Not set' : x.value), el('td', x.own ? 'This database' : 'All databases, default')); return tr; }));
  $('s-form').hidden = false; $('s-title').focus();
}
$('s-close').addEventListener('click', () => { $('s-form').hidden = true; settingsOf = null; });
$('s-form').addEventListener('submit', (e) => {
  e.preventDefault(); message('s-err', ''); message('d-note', ''); if (!settingsOf) return;
  const { name, was } = settingsOf, d = (nowData.databases || []).find((x) => x.name === name), fresh = {}, old = {}, list = [];
  if (!d) return message('s-err', 'The state of this database is not known now.');
  for (const key of Object.keys(was)) {
    const f = $('s-' + key); if (f.value === f.dataset.first) continue;
    const words = (v) => v == null || v === '' ? 'default' : v;
    old[key] = was[key]; fresh[key] = f.value === '' ? null : SETTINGS[key][3](f.value); list.push(SETTINGS[key][0] + ': from ' + words(f.dataset.first) + ' to ' + words(f.value));
  }
  if (!list.length) return message('s-err', 'Nothing has changed.');
  const runs = d.state === 'running'; $('d-ask-also').hidden = true;
  confirmDatabase(d, 'Change the settings of ' + name + '?', runs ? 'The database restarts. Everyone is disconnected, running queries end without a result, and changes that are not committed are undone. If it does not start with the new settings, the old ones are put back.' : 'The database is not running. The settings are used from its next start.', list, runs ? 'Save and restart' : 'Save', runs, async () => {
    const redraw = () => { if (nowData && me) drawNow(nowData); }; let problem = '';
    acting[name] = runs ? 'Restarting' : 'Changing'; $('s-save').disabled = true; redraw();
    try { const now = await api('/api/database-settings', 'PUT', { database: name, new: fresh, was: old, restart: runs }); if (nowData && nowData.databases) nowData.databases.forEach((x) => { if (x.name === name) Object.assign(x, now); }); }
    catch (err) { problem = err.status ? err.message : 'The portal service is not answering. Look at the state in a moment.'; }
    delete acting[name]; $('s-save').disabled = false; if (!me) return;
    redraw(); refresh();
    if (settingsOf && settingsOf.name === name && !problem) await openSettings(name);
    message(problem && settingsOf ? 's-err' : 'd-note', problem || 'The settings of ' + name + ' are saved' + (runs ? ', and it has restarted.' : '.'));
  });
});
function closeNew() { $('n-form').hidden = true; $('n-form').reset(); message('n-err', ''); }
$('n-close').addEventListener('click', closeNew);
$('n-open').addEventListener('click', () => { closeNew(); message('d-note', ''); $('s-form').hidden = true; settingsOf = null; $('n-form').hidden = false; $('n-name').focus(); });
$('n-form').addEventListener('submit', async (e) => {
  e.preventDefault(); message('n-err', ''); message('d-note', '');
  const name = $('n-name').value.trim(), number = (id) => $(id).value === '' ? null : Number($(id).value), monitor = $('n-monitor').checked;
  if ($('n-pass').value !== $('n-again').value) return message('n-err', 'The two passwords differ.');
  $('n-save').disabled = true; $('n-save').textContent = 'Creating…';
  try {
    const made = await api('/api/databases', 'POST', { database: name, password: $('n-pass').value, memory_gb: number('n-memory'), connections: number('n-clients'), monitor });
    if (me) { closeNew(); await refresh(); message('d-note', name + ' is created, and in maintenance mode. End maintenance when people may sign in.' + (monitor && !made.monitored ? ' Its queries and sessions cannot be shown yet: run enable_monitoring.sh on the server.' : '')); }
  } catch (err) { if (me) { message('n-err', err.status ? err.message : 'The portal service is not answering. Look at the list of databases in a moment.'); refresh(); } }
  $('n-save').disabled = false; $('n-save').textContent = 'Create';
});
async function changeDatabase(name, steps, doing) {
  const redraw = () => { if (nowData && me) drawNow(nowData); };
  message('d-note', ''); acting[name] = doing; redraw(); let now, problem = '';
  try {
    for (const step of steps) {
      now = await api('/api/databases/' + step, 'POST', { database: name });
      if (nowData && nowData.databases) nowData.databases.forEach((d) => { if (d.name === name) Object.assign(d, now); });
    }
    if ((steps.includes('stop') || steps.includes('kill')) && now.state === 'running') problem = name + ' was stopped, but it runs again because someone connected. Use maintenance mode to prevent this.';
  } catch (e) { problem = name + ': ' + (e.status ? e.message : 'The portal service is not answering. Look at the state in a moment.'); }
  delete acting[name]; if (!me) return;
  message('d-note', problem); redraw(); refresh();
}
$('d-no').addEventListener('click', () => $('d-ask').close());
function attention(n) {
  const out = [];
  if (n.status_error) out.push(['Critical', 'Cannot read the database status: ' + n.status_error]);
  n.alerts.forEach((a) => out.push([a.severity === 'critical' ? 'Critical' : 'Warning', a.message, a]));
  if (n.store.error) out.push(['Critical', 'Readings cannot be stored. ' + n.store.waiting + ' are waiting in memory. ' + n.store.error]);
  if (n.mail_error) out.push(['Warning', 'Alerts cannot be sent by email. ' + n.mail_error]);
  if (n.certificate_days != null && n.certificate_days < 30) out.push(['Warning', 'The HTTPS certificate ends in ' + n.certificate_days + ' days. Run scripts/deploy.sh on the server to renew it.']);
  const line = ([lv, text, a]) => {
    const r = el('div', undefined, 'row'); r.append(el('b', lv, lv.toLowerCase()), el('span', text + (a ? ' Since ' + when(a.raised_at) + '.' : '')));
    if (a && a.metric === 'long_query_minutes') { const k = el('a', 'Show query'); k.href = '#queries'; k.addEventListener('click', () => { if ([...$('q-db').options].some((o) => o.value === a.database)) $('q-db').value = a.database; }); r.append(k); }
    return r;
  }, none = () => el('p', 'Nothing right now.', 'quiet'), list = n.alerts.map((a) => [a.severity === 'critical' ? 'Critical' : 'Warning', a.message, a]);
  $('attention').replaceChildren(...(out.length ? out.map(line) : [none()]));
  $('a-now').replaceChildren(...(list.length ? list.map(line) : [none()]));
  $('nav-alerts').hidden = !list.length; $('nav-alerts').textContent = list.length; document.title = (list.length ? '(' + list.length + ') ' : '') + 'MonetDB Web Admin';
}
function drawNow(n) {
  const h = n.host, dbs = n.databases || [];
  $('m-server').textContent = 'Server ' + n.server + ', read at ' + new Date(n.at).toLocaleTimeString();
  $('dbfarm').textContent = n.dbfarm;
  $('host-line').textContent = n.server + ', ' + n.cores + ' cores, ' + size(h.memory_total) + ' memory';
  attention(n);
  $('db-count').textContent = n.databases ? dbs.filter((d) => d.state === 'running').length + ' of ' + dbs.length + ' running' : 'Their status is unknown.';
  rows($('db-short'), dbs, (d) => [state(d), d.uptime || 'None', pct(d.cpu_pct), size(d.resident)]);
  rows($('db-long'), dbs, (d) => [state(d), d.last_start || 'Never', String(d.starts), String(d.crashes), d.pid ? String(d.pid) : 'None', d.threads ? String(d.threads) : 'None', size(d.resident), size(d.mapped), databaseActions(d)]);
}

function chart(name, col, top, topLabel, fmt, data, total) {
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
    const fill = document.createElementNS(ns, 'path'); fill.setAttribute('d', line + 'V100H' + X(r[0]) + 'Z'); fill.setAttribute('fill', '#0066FF'); fill.setAttribute('fill-opacity', '.1');
    const path = document.createElementNS(ns, 'path');
    Object.entries({ d: line, fill: 'none', stroke: '#0066FF', 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'vector-effect': 'non-scaling-stroke' }).forEach(([k, v]) => path.setAttribute(k, v));
    svg.append(fill, path);
  });
  const span = new Date(data.end) - new Date(data.start);
  const show = (p) => { val.textContent = p ? fmt(p[1]) : 'No readings yet'; at.textContent = p ? total + ', ' + when(+new Date(data.start) + p[0] * span) : ''; };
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
    chart('CPU load', 1, cpu, cpu + '%', (v) => v.toFixed(1) + '%', d, 'of ' + nowData.cores + ' cores'),
    chart('I/O wait', 2, io, io + '%', (v) => v.toFixed(1) + '%', d, 'of the time'),
    chart('Memory in use', 3, h.memory_total, size(h.memory_total), size, d, 'of ' + size(h.memory_total)),
    chart('Data disk in use', 4, h.disk_total, size(h.disk_total), size, d, 'of ' + size(h.disk_total) + ', ' + size(h.disk_free) + ' free now'));
}
const span = (ms) => { const s = Math.max(0, Math.round(ms / 1000)); if (s < 60) return s + ' s'; const m = Math.floor(s / 60); return m < 60 ? m + ' min ' + s % 60 + ' s' : Math.floor(m / 60) + ' h ' + m % 60 + ' min'; };
function queryText(text) {
  const t = (text || '').replace(/\s+;?\s*$/, ''), flat = t.replace(/\s+/g, ' ');
  if (flat.length <= 90) return el('code', flat);
  const d = el('details'); d.append(el('summary', flat.slice(0, 90) + '…'), el('pre', t)); return d;
}
function fill(id, list, columns, none, make) {
  if (!list.length) { const tr = el('tr'), td = el('td', none, 'quiet'); td.colSpan = columns; tr.append(td); return $(id).replaceChildren(tr); }
  $(id).replaceChildren(...list.map((x) => { const tr = el('tr'); make(x).forEach((c) => { const td = el('td'); td.append(...(c instanceof Node ? [c] : [String(c)])); tr.append(td); }); return tr; }));
}
let reading = false;
async function drawQueries() {
  if (reading || $('q-ask').open || document.querySelector('#q-body details[open]')) return;   // don't move things under the reader
  const names = (nowData.databases || []).filter((d) => d.name !== 'webadmin').map((d) => d.name), pick = $('q-db');
  if ([...pick.options].map((o) => o.value).join() !== names.join()) {
    const was = pick.value; pick.replaceChildren(...names.map((n) => { const o = el('option', n); o.value = n; return o; })); if (names.includes(was)) pick.value = was;
  }
  const db = pick.value; if (!db) { message('q-note', 'There are no databases to show.'); $('q-body').hidden = true; return; }
  reading = true;
  try {
    const d = await api('/api/activity?database=' + encodeURIComponent(db)); if (!me || pick.value !== db) return;
    message('q-note', ''); $('q-body').hidden = false; $('q-sub').textContent = 'Read at ' + new Date(d.now).toLocaleTimeString();
    const active = d.queries.filter((q) => q.status === 'running' || q.status === 'paused' || q.status === 'stopping').sort((x, y) => x.started < y.started ? -1 : 1);
    const done = d.queries.filter((q) => q.finished).sort((x, y) => x.tag > y.tag ? -1 : 1).slice(0, 20), admin = me.role === 'admin';
    fill('q-active', active, admin ? 9 : 8, 'No queries are running.', (q) => {
      const row = [q.tag, q.session, q.user, pill(q.status[0].toUpperCase() + q.status.slice(1), q.status === 'running' ? 'good' : 'warning'), span(new Date(d.now) - new Date(q.started)), q.workers, q.memory_mb + ' MB', queryText(q.query)];
      if (admin) {
        const acts = el('div', undefined, 'acts');
        const add = (action, label, cls) => { const b = el('button', label, 'btn' + cls); b.type = 'button'; b.setAttribute('aria-label', label + ' query ' + q.tag); b.addEventListener('click', () => askAbout(db, q, action, label)); acts.append(b); };
        if (q.status === 'running') add('pause', 'Pause', ''); if (q.status === 'paused') add('resume', 'Resume', '');
        if (q.status !== 'stopping') add('stop', 'Stop', ' danger'); row.push(acts);
      }
      return row;
    });
    fill('q-sessions', d.sessions, 8, 'Nobody is connected.', (s) => {
      const lim = []; if (s.query_timeout > 0) lim.push('query ' + s.query_timeout + ' s'); if (s.session_timeout > 0) lim.push('session ' + s.session_timeout + ' s');
      if (s.worker_limit > 0) lim.push(s.worker_limit + ' workers'); if (s.memory_limit_mb > 0) lim.push(s.memory_limit_mb + ' MB');
      return [s.session, s.user, s.application || 'Unknown', s.host || 'Unknown', s.address || 'Unknown', when(s.login), s.idle ? span(new Date(d.now) - new Date(s.idle)) : 'Active', lim.join(', ') || 'None'];
    });
    fill('q-done', done, 6, 'Nothing yet.', (q) => [new Date(q.finished).toLocaleTimeString(), q.session, q.user, q.status === 'aborted' ? 'Stopped' : 'Ended', span(new Date(q.finished) - new Date(q.started)), queryText(q.query)]);
  } catch (e) {
    if (!me) return; if (!e.status) throw e;
    $('q-body').hidden = true; $('q-sub').textContent = '';
    message('q-note', e.reason === 'not_set_up' ? 'Monitoring is not set up for ' + db + ' yet. An administrator of the server can do this in the folder of the portal, with: sudo bash scripts/enable_monitoring.sh ' + db : e.message);
  } finally { reading = false; }
}
$('q-db').addEventListener('change', () => { document.querySelectorAll('#q-body details[open]').forEach((x) => { x.open = false; }); message('q-err', ''); refresh(); });
function askAbout(db, q, action, label) {
  message('q-err', ''); $('q-ask-title').textContent = label + ' query ' + q.tag + ' of ' + q.user + '?';
  $('q-ask-text').textContent = { pause: 'It keeps its memory and locks until someone resumes or stops it.', resume: 'It continues where it was paused.', stop: 'It ends without a result, and changes it has not committed are undone.' }[action] + ' This works at the next safe point, which can take a while.';
  $('q-ask-sql').textContent = 'call sys.' + action + '(' + q.tag + ", '" + q.user + "');"; $('q-yes').textContent = label + ' query';
  $('q-yes').onclick = async () => {
    $('q-yes').disabled = true;
    try { await api('/api/queries/' + action, 'POST', { database: db, tag: q.tag, user: q.user, started: q.started }); } catch (e) { message('q-err', e.status ? e.message : 'The portal service is not answering.'); }
    $('q-yes').disabled = false; $('q-ask').close(); refresh();
  };
  $('q-ask').showModal();
}
$('q-no').addEventListener('click', () => $('q-ask').close());
setInterval(() => { if (me && nowData && !me.must_change_password && !document.hidden && page() === 'queries') drawQueries().catch(() => {}); }, 5000);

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
    if (me && page() === 'queries') await drawQueries();
    if (me && page() === 'alerts') await drawPastAlerts();
    if (me && page() === 'settings' && !$('h-rules').contains(document.activeElement)) await drawRules();
    if (me && page() === 'overview' && !document.querySelector('.area:hover')) await drawHistory();
    $('offline').hidden = true;
  } catch (e) {
    if (!me) return;
    message('offline', e.status === 503 ? e.message : 'The portal service is not answering. These figures may be out of date.');
  }
}
function foldUsers(open) { $('nav-kids').hidden = !open; $('nav-users').setAttribute('aria-expanded', String(open)); }
$('nav-users').addEventListener('click', () => foldUsers($('nav-kids').hidden));
function openPage() {
  const p = page(); document.querySelector('main').scrollTop = 0; if (p === 'users' || p === 'dbusers') foldUsers(true); $('secret').hidden = true; $('secret').replaceChildren();
  ['q-ask', 'd-ask', 'w-ask'].forEach((id) => { if ($(id).open) $(id).close(); }); message('d-note', ''); $('s-form').hidden = true; settingsOf = null; closeNew();
  ['a-err', 'q-err', 'h-err', 'c-err', 'user-err', 'audit-err', 'set-err', 'set-ok', 'e-err', 'e-ok', 'l-err', 'pw-err', 'pw-ok'].forEach((id) => message(id, ''));
  if (p === 'alerts') { refresh(); openAlerts(); } else if (p === 'users') drawUsers(); else if (p === 'dbusers') openAccess(); else if (p === 'history') openHistory(); else if (p === 'storage') openStorage(); else if (p === 'maintenance') openMaintenance(); else if (p === 'audit') drawAudit(true); else if (p === 'serverlog') openLog(); else if (p === 'settings') { drawEmail(); drawSettings(); drawServer(); drawRules().catch((e) => { if (me) message('c-err', e.message); }); }
  else if (p === 'about') drawAbout(); else if (p !== 'password') refresh();
}

// --- About
async function drawAbout() {
  message('b-err', ''); $('b-wait').hidden = !$('b-body').hidden; let d;
  try { d = await api('/api/about'); } catch (e) { if (me) message('b-err', e.status ? e.message : 'The portal service is not answering.'); return; } finally { $('b-wait').hidden = true; }
  if (!me) return;
  const p = d.portal, m = d.monetdb, s = d.server, some = (n, one) => n + ' ' + one + (n === 1 ? '' : 's');
  const facts = (id, rows) => $(id).replaceChildren(...rows.filter(([, v]) => v != null && v !== '').flatMap(([k, v]) => { const dd = el('dd'); dd.append(v); return [el('dt', k), dd]; }));
  const link = el('a', 'monetdb-web-admin on GitHub'); link.href = p.repository; link.target = '_blank'; link.rel = 'noopener noreferrer';
  facts('b-portal', [['Status', 'Prototype'], ['Version', p.version], ['Source code', link], ['Licence', 'MPL 2.0'], ['Schema version', p.schema == null ? null : String(p.schema)], ['Python', p.python], ['FastAPI', p.parts.fastapi], ['Uvicorn', p.parts.uvicorn], ['pymonetdb', p.parts.pymonetdb]]);
  facts('b-monetdb', [['Installed version', m.version || 'Not known'], ['Daemon (monetdbd)', m.daemon], ['Kind', m.kind], ['Libraries', m.libraries.join(', ')], ['Databases', String(d.databases.length)]]);
  facts('b-server', [['Name', s.name], ['System', s.system], ['Kernel', s.kernel + ', ' + s.machine], ['Processor', s.processor], ['Cores', String(s.cores)], ['Memory', s.memory ? size(s.memory) : null], ['Data disk', s.disk ? size(s.disk) : null], ['Running for', s.up_seconds == null ? null : s.up_seconds >= 86400 ? some(Math.floor(s.up_seconds / 86400), 'day') : span(s.up_seconds * 1000)]]);
  const two = (a, b) => { const x = el('div', a); if (b) x.append(el('div', b, 'small quiet')); return x; };
  fill('b-rows', d.databases, 7, 'No databases found.', (x) => [el('b', x.name),
    x.version ? two(x.version, m.version && x.version !== m.version ? 'Not the installed version. It changes when the database starts again.' : x.revision ? 'Revision ' + x.revision : '') : two('Not known', x.problem),
    two(x.maintenance ? 'Maintenance' : x.state[0].toUpperCase() + x.state.slice(1), x.state === 'running' && x.uptime ? 'For ' + x.uptime : ''),
    two(String(x.starts), some(x.crashes, 'crash').replace('crashs', 'crashes')),
    x.counts ? two([['schemas', 'schema'], ['tables', 'table'], ['views', 'view'], ['functions', 'function']].map(([k, t]) => some(x.counts[k], t)).join(', '), some(x.counts.users, 'user')) : x.name === 'webadmin' ? el('span', 'The history and settings of this portal', 'quiet') : '',
    x.memory ? two(size(x.memory) + ' of memory', [x.clients && some(x.clients, 'connection'), x.threads && some(x.threads, 'thread')].filter(Boolean).join(', ')) : '',
    x.size == null ? 'Not measured' : size(x.size)]);
  $('b-body').hidden = false;
}

// The password can be read while typing. It is hidden again before it is sent, so that browsers treat it as a password
function showPassword(on) { $('si-pass').type = on ? 'text' : 'password'; $('si-show').textContent = on ? 'Hide' : 'Show'; $('si-show').setAttribute('aria-label', (on ? 'Hide' : 'Show') + ' password'); }
$('si-show').addEventListener('click', () => { showPassword($('si-pass').type === 'password'); $('si-pass').focus(); });
$('signin-form').addEventListener('submit', () => showPassword(false), true);
function showSignIn(why) {
  showPassword(false);
  $('b-body').hidden = true; ['b-portal', 'b-monetdb', 'b-server', 'b-rows'].forEach((id) => $(id).replaceChildren());
  detailNow = null; detailTurn++; $('x-rows').replaceChildren(); $('x-db').replaceChildren(); $('x-about').textContent = $('x-show').textContent = $('x-empty').textContent = ''; $('x-title').textContent = 'Detailed logging';
  closeNew(); forgetAccess(); foldUsers(false); me = null; nowData = null; upkeep = null; going = null; beginning = needFresh = loadingRuns = false; ['q-ask', 'd-ask', 'w-ask'].forEach((id) => { if ($(id).open) $(id).close(); }); $('shell').hidden = true; $('signin').hidden = false; message('si-err', why); $('si-pass').value = '';
  document.title = 'MonetDB Web Admin'; $('nav-alerts').hidden = true;
  ['a-now', 'a-rules', 'a-past', 'h-rules', 'v-rows', 'v-warn', 'h-rows', 'h-charts', 'h-note', 'q-db', 'q-active', 'q-sessions', 'q-done', 'user-rows', 'audit-rows', 'db-short', 'db-long', 'charts', 'attention', 'secret', 't-db', 't-tiles', 't-y', 't-days', 't-x', 't-rows', 't-cols', 'w-db', 'w-schema', 'w-table', 'w-turns', 'w-rows', 'l-from', 'l-rows', 'l-file', 'l-hidden', 'e-pass', 'e-last'].forEach((id) => $(id).replaceChildren()); $('e-form').reset(); $('l-form').reset(); $('l-more').hidden = true; logBefore = null;
}
function start(user) {
  me = user; $('signin').hidden = true; $('shell').hidden = false; $('si-pass').value = '';
  $('m-user').replaceChildren(el('b', me.user_name), ', ' + (me.role === 'admin' ? 'Admin' : 'Viewer'));
  $('m-version').textContent = 'Version ' + me.version; $('pw-user').value = me.user_name;
  $('pw-why').textContent = me.must_change_password ? 'Choose your own password before you continue.' : '';
  document.querySelectorAll('[data-admin]').forEach((e) => { e.hidden = me.role !== 'admin' || me.must_change_password; });
  openPage();
}
const RULES = { long_query_minutes: ['It runs longer than', 'minutes'], disk_free_pct: ['Less is free than', '%'], disk_growth_gb: ['In 10 minutes it grows more than', 'GB'], memory_used_pct: ['More is in use than', '%'], database_crashed: ['It happens', ''] };
async function drawPastAlerts() {
  fill('a-past', await api('/api/alerts'), 4, 'No earlier alerts.', (x) => [when(x.raised_at), span(new Date(x.cleared_at) - new Date(x.raised_at)), pill(x.severity === 'critical' ? 'Critical' : 'Warning', x.severity), x.message]);
}
async function drawAlertRules() {
  const admin = me.role === 'admin';
  fill('a-rules', await api('/api/alert-rules'), admin ? 5 : 4, 'The rules are not loaded yet. Try again in a minute.', (r) => {
    const [words, unit] = RULES[r.metric] || [r.metric, ''], cell = el('div', undefined, 'acts'); cell.style.alignItems = 'center'; cell.append(el('span', words)); let box = null;
    if (r.limits && admin) { box = el('input'); box.type = 'number'; box.min = r.limits[0]; box.max = r.limits[1]; box.value = r.threshold; box.style.width = '90px'; box.setAttribute('aria-label', r.name + ', limit'); cell.append(box, el('span', unit)); }
    else if (r.limits) cell.append(el('span', r.threshold + ' ' + unit));
    const row = [r.name, cell, pill(r.severity === 'critical' ? 'Critical' : 'Warning', r.severity), pill(r.enabled ? 'On' : 'Off', r.enabled ? 'good' : '')];
    if (admin) {
      const acts = el('div', undefined, 'acts'), send = (enabled) => async () => {
        message('a-err', ''); try { await api('/api/alert-rules/' + r.metric, 'PUT', { threshold: box ? Number(box.value) : 0, enabled }); await drawAlertRules(); } catch (e) { message('a-err', e.message); }
      };
      if (box) { const b = el('button', 'Save', 'btn'); b.type = 'button'; b.setAttribute('aria-label', 'Save limit of: ' + r.name); b.addEventListener('click', send(r.enabled)); acts.append(b); }
      const t = el('button', r.enabled ? 'Turn off' : 'Turn on', 'btn'); t.type = 'button'; t.setAttribute('aria-label', t.textContent + ': ' + r.name); t.addEventListener('click', send(!r.enabled)); acts.append(t); row.push(acts);
    }
    return row;
  });
}
async function openAlerts() { try { await drawAlertRules(); await drawPastAlerts(); } catch (e) { if (me) message('a-err', e.status ? e.message : 'The portal service is not answering.'); } }
const took = (us) => us < 1000 ? us + ' µs' : us < 1e6 ? (us / 1000).toFixed(us < 1e4 ? 1 : 0) + ' ms' : us < 6e7 ? (us / 1e6).toFixed(2) + ' s' : span(us / 1000);
async function drawRules() {
  fill('h-rules', await api('/api/query-log'), 5, 'There are no databases to show.', (r) => {
    const status = !r.enabled ? 'Not collecting' : r.error ? r.error : r.read_at ? 'Working, last read ' + new Date(r.read_at).toLocaleTimeString() + (r.skipped ? '. ' + r.skipped + ' faster queries were left out, because there were too many' : '') + (r.messages ? '' : '. Error messages are missing, because the server log cannot be read. Running deploy.sh again on the server solves this') : 'Starts within a minute';
    const ms = el('input'), acts = el('div', undefined, 'acts'); ms.type = 'number'; ms.min = 0; ms.max = 3600000; ms.value = r.minimum_ms; ms.setAttribute('aria-label', 'At least, ms, for ' + r.database); ms.style.width = '110px';
    const add = (label, enabled) => {
      const b = el('button', label, 'btn'); b.type = 'button'; b.setAttribute('aria-label', label + ' for ' + r.database); acts.append(b);
      b.addEventListener('click', async () => {
        message('c-err', ''); b.disabled = true;
        try { await api('/api/query-log', 'PUT', { database: r.database, enabled, minimum_ms: Number(ms.value) }); }
        catch (e) { b.disabled = false; return message('c-err', e.reason === 'not_set_up' ? 'Monitoring is not set up for ' + r.database + ' yet. An administrator of the server can do this in the folder of the portal, with: sudo bash scripts/enable_monitoring.sh ' + r.database : e.message); }
        drawRules().catch(() => {});
      });
    };
    if (r.enabled) add('Save', true); add(r.enabled ? 'Turn off' : 'Turn on', !r.enabled);
    return [r.database, pill(r.enabled ? 'On' : 'Off', r.enabled ? 'good' : ''), ms, el('span', status, r.enabled && r.error ? 'warning' : ''), acts];
  });
}
// Says which queries are missing from the history, and fills the list of databases
async function drawKept() {
  const list = await api('/api/query-log'), pick = $('h-db'), was = pick.value, notes = [];
  pick.replaceChildren(...[['', 'All'], ...list.map((r) => [r.database, r.database])].map(([v, t]) => { const o = el('option', t); o.value = v; return o; })); pick.value = list.some((r) => r.database === was) ? was : '';
  list.filter((r) => !pick.value || r.database === pick.value).forEach((r) => {
    if (!r.enabled) notes.push(r.database + ': new queries are not kept.');
    else if (r.error) notes.push(r.database + ': ' + r.error);
    else { if (r.minimum_ms) notes.push(r.database + ': queries shorter than ' + r.minimum_ms + ' ms are not kept.'); if (r.skipped) notes.push(r.database + ': some fast queries were left out in the last minute, because there were too many.'); }
  });
  message('h-note', notes.length ? notes.join(' ') + (me.role === 'admin' ? ' You can change this in Settings.' : ' An Admin can change this in Settings.') : '');
}
// Columns over time. parts: [name, colour, numbers], stacked from the bottom up
function columns(name, total, parts, d, word) {
  const n = d.queries.length, sums = d.queries.map((_, i) => parts.reduce((a, p) => a + p[2][i], 0)), top = Math.max(1, ...sums);
  const card = el('div', undefined, 'card'), val = el('div', '', 'val'), at = el('div', '', 'small quiet'), plot = el('div', undefined, 'plot'), y = el('div', undefined, 'y'), right = el('div');
  right.style.cssText = 'flex:1;min-width:0'; y.append(el('span', top.toLocaleString()), el('span', '0'));
  const area = el('div', undefined, 'area'), cross = el('div', undefined, 'cross'), x = el('div', undefined, 'x'), ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
  const from = (i) => +new Date(d.start) + i * d.step * 1000, day = d.step >= 86400;
  x.append(el('span', when(from(0))), el('span', when(Math.min(from(n), Date.now()))));
  svg.setAttribute('viewBox', '0 0 ' + n + ' 100'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', name + ', ' + total);
  sums.forEach((_, i) => {
    let up = 0; parts.forEach(([, colour, list]) => {
      if (!list[i]) return; const r = document.createElementNS(ns, 'rect'), h = Math.max(2, 100 * list[i] / top);
      Object.entries({ x: i + 0.1, width: 0.8, y: 100 - up - h, height: h, fill: colour }).forEach(([k, v]) => r.setAttribute(k, v)); svg.append(r); up += h;
    });
  });
  const show = (i) => {
    val.textContent = i == null ? total : sums[i].toLocaleString();
    at.textContent = i == null ? word : (parts.length > 1 ? parts.map((p) => p[2][i] + ' ' + p[0].toLowerCase()).join(', ') + ', ' : '') + (day ? 'from ' + new Date(from(i)).toLocaleDateString([], { dateStyle: 'medium' }) : when(from(i)) + ' to ' + new Date(from(i + 1)).toLocaleTimeString([], { timeStyle: 'short' }));
  };
  show(null);
  area.addEventListener('pointermove', (e) => { const b = area.getBoundingClientRect(), i = Math.max(0, Math.min(n - 1, Math.floor(n * (e.clientX - b.left) / b.width))); show(i); cross.style.display = 'block'; cross.style.left = 100 * (i + 0.5) / n + '%'; });
  area.addEventListener('pointerleave', () => { cross.style.display = 'none'; show(null); });
  area.append(svg, cross); right.append(area, x); plot.append(y, right); card.append(el('h2', name), val, at, plot);
  if (parts.length > 1) { const k = el('div', undefined, 'small quiet'); k.style.marginTop = '8px'; parts.forEach((p) => { const s = el('span', p[0], 'key'); s.style.setProperty('--c', p[1]); k.append(s); }); card.append(k); }
  return card;
}
let found = 0, chosen = {}, searches = 0;
function choose() {
  const own = $('h-hours').value === 'own';
  if (own && !($('h-from').value && $('h-to').value)) { const e = new Error('Choose when the period starts and ends.'); e.status = 400; throw e; }
  const f = { database: $('h-db').value, user: $('h-user').value, search: $('h-text').value, outcome: $('h-outcome').value, minimum_ms: $('h-min').value || 0, host: $('h-host').value, application: $('h-app').value };
  if ($('h-session').value !== '') f.session = $('h-session').value;
  if (own) { f.start = new Date($('h-from').value).toISOString(); f.end = new Date($('h-to').value).toISOString(); } else f.hours = $('h-hours').value;
  return f;
}
const resultOf = (r) => r.outcome === 'stopped' ? pill('Stopped', 'warning') : r.outcome === 'failed' ? pill('Failed', 'critical') : r.outcome === 'ended' ? pill('Ended') : pill('Finished', 'good');
function startOf(r) {
  const t = new Date(r.started), cell = el('div', t.toLocaleDateString([], { dateStyle: 'medium' }), 'nobreak'); cell.append(el('div', t.toLocaleTimeString([], { timeStyle: 'medium' }))); return cell;
}
function clientOf(r) {                                    // application, and below it the host and address
  const cell = el('div', r.application || (r.host || r.address ? 'No name given' : 'Unknown'), r.application ? 'client' : 'client quiet');
  if (r.host) cell.append(el('div', r.host, 'small quiet')); if (r.address) cell.append(el('div', r.address, 'small quiet')); return cell;
}
function withError(r) {
  const cell = el('div');
  if (r.outcome === 'failed') { const e = el('div', r.error || 'The error message is not known.', r.error ? 'why' : 'why quiet'); cell.append(e); }
  cell.append(queryText(r.query)); return cell;
}
async function searchHistory(fresh) {
  if (fresh) { chosen = choose(); found = 0; }
  const turn = ++searches, list = api('/api/query-history?' + new URLSearchParams({ ...chosen, slowest: !!$('h-order').value, offset: found }));
  const [d, m] = await Promise.all([list, fresh ? api('/api/query-history/numbers?' + new URLSearchParams(chosen)) : null]);
  if (turn !== searches || !me) return;                    // a newer search is on its way
  const old = [...$('h-rows').children];
  fill('h-rows', d.queries, 11, 'No queries found. A query appears here within a minute or two after it has ended.', (r) => [r.session ?? 'Unknown', startOf(r), r.database, r.user, clientOf(r), resultOf(r), r.run_us == null ? 'Unknown' : r.outcome && r.run_us < 1e6 ? 'About 1 s' : took(r.run_us + r.ship_us), pct(r.cpu), pct(r.io), r.tuples == null ? 'None' : r.tuples.toLocaleString(), withError(r)]);
  if (!fresh) $('h-rows').prepend(...old);
  found += d.queries.length; $('h-more').hidden = !d.more;
  if (m) $('h-charts').replaceChildren(
    columns('Queries', m.totals.queries.toLocaleString(), [['Queries', '#0066FF', m.queries]], m, 'in this period'),
    columns('Sessions', m.totals.sessions.toLocaleString(), [['Sessions', '#000044', m.sessions]], m, 'ran these queries'),
    columns('Stopped or failed', (m.totals.stopped + m.totals.failed).toLocaleString(), [['Failed', '#A3283F', m.failed], ['Stopped', '#B7770D', m.stopped]], m, m.totals.failed.toLocaleString() + ' failed, ' + m.totals.stopped.toLocaleString() + ' stopped'));
}
async function openHistory() { try { await drawKept(); await searchHistory(true); } catch (e) { if (me) message('h-err', e.status ? e.message : 'The portal service is not answering.'); } }
$('h-hours').addEventListener('change', () => {
  const own = $('h-hours').value === 'own', local = (t) => new Date(t - new Date(t).getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  document.querySelectorAll('[data-own]').forEach((e) => { e.hidden = !own; });
  if (own && !$('h-from').value) { $('h-from').value = local(Date.now() - 864e5); $('h-to').value = local(Date.now() + 60000); }
});
$('h-more').addEventListener('click', () => searchHistory(false).catch((e) => message('h-err', e.message)));

// Runs a form's work once, with the button off meanwhile, and shows what went wrong beside it
function form(id, errId, work) {
  $(id).addEventListener('submit', async (ev) => {
    ev.preventDefault(); const b = ev.target.querySelector('button.btn'); b.disabled = true; message(errId, '');
    try { await work(); } catch (e) { message(errId, e.status ? e.message : 'The portal service is not answering.'); } finally { b.disabled = false; }
  });
}
form('signin-form', 'si-err', async () => { start(await api('/api/signin', 'POST', { user_name: $('si-name').value, password: $('si-pass').value })); });
$('signout').addEventListener('click', async () => { try { await api('/api/signout', 'POST'); showSignIn(''); } catch (e) { if (me) message('offline', 'You are still signed in, because the portal service is not answering.'); } });
form('h-form', 'h-err', async () => { await drawKept(); await searchHistory(true); });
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

const ACTIONS = { pause_query: 'Pause query', resume_query: 'Resume query', stop_query: 'Stop query', sign_in: 'Sign in', sign_out: 'Sign out', change_password: 'Change password', create_user: 'Add portal user', change_user: 'Change portal user', reset_password: 'New portal password', create_database_user: 'Create user', delete_database_user: 'Delete user', database_user_password: 'New password', change_database_roles: 'Change roles', change_rights: 'Change rights', give_new_rights: 'Rights on new tables', create_role: 'Create role', delete_role: 'Delete role', create_schema: 'Create schema', delete_schema: 'Delete schema', detailed_logging_on: 'Detailed logging on', detailed_logging_off: 'Detailed logging off', change_setting: 'Change setting', change_query_log: 'Change collecting', change_alert_rule: 'Alert rule', start_database: 'Start database', stop_database: 'Stop database', start_maintenance: 'Start maintenance', end_maintenance: 'End maintenance', change_database_settings: 'Database settings', create_database: 'Create database', kill_database: 'Kill database', delete_database: 'Delete database', update_statistics: 'Update statistics', clean_up_texts: 'Clean up texts', stop_table_maintenance: 'Stop table maintenance', change_maintenance_schedule: 'Maintenance schedule', change_email: 'Email for alerts', send_test_email: 'Send test email', refused: 'Refused' };
let auditLast = null;
// --- Storage. Sizes come from the last nightly measurement, columns from the database itself
let stored = null, storageAsk = 0, columnAsk = 0, chosenTable = null;
const bytes = (n) => n ? size(n) : 'None', change = (n) => !n ? 'No change' : (n > 0 ? '+' : '\u2212') + size(Math.abs(n));
const dayText = (d, year) => new Date(d + 'T00:00:00Z').toLocaleDateString([], { day: 'numeric', month: 'short', timeZone: 'UTC', ...(year ? { year: 'numeric' } : {}) });
const dayNumber = (d) => Date.parse(d + 'T00:00:00Z') / 86400000, dayOf = (n) => new Date(n * 86400000).toISOString().slice(0, 10);
async function openStorage() {
  if (!nowData) await refresh();
  if (!me || !nowData) return;
  const names = (nowData.databases || []).map((d) => d.name).filter((n) => n !== 'webadmin'), pick = $('t-db'), was = pick.value;
  pick.replaceChildren(...names.map((n) => { const o = el('option', n); o.value = n; return o; })); if (names.includes(was)) pick.value = was;
  await loadStorage();
}
async function loadStorage() {
  const name = $('t-db').value, turn = ++storageAsk; message('t-note', ''); closeColumns();
  $('t-now').disabled = !name; if (!name) { $('t-body').hidden = true; return message('t-note', 'There is no database to show.'); }
  let d; try { d = await api('/api/storage?database=' + encodeURIComponent(name)); } catch (e) { if (me && turn === storageAsk) { $('t-body').hidden = true; message('t-note', e.status ? e.message : 'The portal service is not answering.'); } return; }
  if (!me || turn !== storageAsk) return;
  stored = d; const had = $('t-schema').value, all = el('option', 'All'); all.value = '';
  $('t-schema').replaceChildren(all, ...d.schemas.map((x) => { const o = el('option', x.name); o.value = x.name; return o; })); if (d.schemas.some((x) => x.name === had)) $('t-schema').value = had;
  $('t-sub').textContent = 'Measured once a day' + (d.measured_at ? ', last on ' + when(d.measured_at) : '');
  message('t-note', d.problem ? 'The last measurement did not work: ' + d.problem : d.last ? '' : 'The tables of ' + name + ' have not been measured yet. This happens within a few minutes, if the database is running and set up for monitoring.');
  $('t-body').hidden = !d.last; if (d.last) drawStorage();
}
function drawStorage() {
  const d = stored, only = $('t-schema').value, parts = d.schemas.filter((x) => !only || x.name === only), sum = (l, f) => l.reduce((n, x) => n + f(x), 0);
  const per = Object.fromEntries(d.days.map((x) => [x.day, sum(Object.entries(x.sizes), ([k, v]) => !only || k === only ? v : 0)])), last = dayNumber(d.last), total = per[d.last];
  const from = d.since, grown = from ? total - per[from] : null, length = from ? last - dayNumber(from) : 0, free = nowData && nowData.host && nowData.host.disk_free;
  const tile = (name, value, text) => { const c = el('div', undefined, 'card'); c.append(el('h2', name), el('div', value, 'val'), el('div', text, 'small quiet')); return c; };
  const period = length === 30 ? 'in 30 days' : from ? 'since ' + dayText(from) : 'in 30 days';
  $('t-tiles').replaceChildren(
    tile(only ? 'Tables in schema ' + only : 'All tables together', total ? size(total) : '0 B', free ? size(free) + ' is free on the data disk' : ''),
    tile('Growth ' + period, grown == null ? 'Not known yet' : change(grown), grown == null ? 'It needs a second day' : grown ? 'on average ' + change(grown / length) + ' a day' : 'between the first and the last day'),
    tile('Tables', sum(parts, (x) => x.tables).toLocaleString(), sum(parts, (x) => x.rows).toLocaleString() + ' rows together'));
  drawDays(per, last);
  $('t-since').textContent = period[0].toUpperCase() + period.slice(1);
  drawTables();
}
function drawDays(per, last) {
  const first = last - 29, most = Math.max(1, ...Object.entries(per).filter(([k]) => dayNumber(k) >= first).map(([, v]) => v)) * 1.02, box = $('t-days'); let at = -1;
  $('t-y').replaceChildren(el('span', size(most)), el('span', '0')); $('t-x').replaceChildren(el('span', dayText(dayOf(first))), el('span', dayText(dayOf(last))));
  const bars = Array.from({ length: 30 }, (_, i) => { const v = per[dayOf(first + i)], b = el('div', undefined, 'day' + (v == null ? ' none' : '') + (i < 4 ? ' first' : i > 25 ? ' last' : '')), bar = el('i'); bar.style.height = v == null ? '3px' : Math.max(v ? 2 : 0, 100 * v / most) + '%'; b.append(bar); return b; });
  const show = (i) => {
    if (i === at) return; if (at >= 0) { bars[at].classList.remove('on'); bars[at].querySelector('.tip')?.remove(); } at = i; if (i < 0) return;
    const day = dayOf(first + i), v = per[day], before = per[dayOf(first + i - 1)], tip = el('div', undefined, 'tip'); tip.setAttribute('role', 'status');
    tip.append(el('b', v == null ? 'Not measured' : size(v)), el('div', dayText(day, true)), ...(v != null && before != null ? [el('div', v === before ? 'No change since the day before' : change(v - before) + ' since the day before')] : []));
    tip.style.bottom = Math.min(v == null ? 3 : 120 * v / most, 60) + 8 + 'px'; bars[i].classList.add('on'); bars[i].append(tip);
  };
  box.replaceChildren(...bars);
  const point = (e) => { const b = box.getBoundingClientRect(); show(Math.max(0, Math.min(29, Math.floor(30 * (e.clientX - b.left) / b.width)))); };
  box.onpointermove = box.onpointerdown = point; box.onpointerleave = (e) => { if (e.pointerType === 'mouse') show(-1); }; box.onblur = () => show(-1);
  box.onkeydown = (e) => { const to = { ArrowLeft: at < 0 ? 29 : Math.max(0, at - 1), ArrowRight: at < 0 ? 0 : Math.min(29, at + 1), Home: 0, End: 29, Escape: -1 }[e.key]; if (to !== undefined) { e.preventDefault(); show(to); } };
}
function drawTables() {
  const d = stored, only = $('t-schema').value, text = $('t-find').value.trim().toLowerCase(), inside = d.tables.filter((t) => !only || t.schema === only), most = Math.max(1, ...inside.map((t) => t.size));
  const list = inside.filter((t) => (t.schema + '.' + t.name).toLowerCase().includes(text)), shown = list.slice(0, 200);
  $('t-count').textContent = (list.length > 200 ? 'The 200 largest of ' + list.length.toLocaleString() + (d.more ? ' or more' : '') + '. Use the search to find others.' : 'Largest first.') + ' Choose a table to see its columns.';
  fill('t-rows', shown, 9, text ? 'No table with this name.' : 'There are no tables here.', (t) => {
    const b = el('button', t.name, 'link'), share = el('div', undefined, 'share'), track = el('span'), bar = el('i'); b.type = 'button'; b.addEventListener('click', () => openColumns(t));
    bar.style.width = Math.max(100 * t.size / most, t.size ? 0.6 : 0) + '%'; track.append(bar); share.append(track, el('b', bytes(t.size)));
    return [b, t.schema, t.rows.toLocaleString(), t.deleted == null ? 'Not known' : t.deleted ? t.deleted.toLocaleString() : 'None', share, bytes(t.values), bytes(t.texts), bytes(t.indexes), !d.since ? 'Not known yet' : t.before == null ? 'New' : change(t.size - t.before)];
  });
  [...$('t-rows').children].forEach((tr, i) => { if (chosenTable && shown[i] && shown[i].schema === chosenTable.schema && shown[i].name === chosenTable.name) tr.className = 'on'; });
}
function closeColumns() { columnAsk++; chosenTable = null; $('t-columns').hidden = true; $('t-cols').replaceChildren(); message('t-err', ''); }
async function openColumns(t) {
  const turn = ++columnAsk; chosenTable = t; drawTables(); message('t-err', ''); $('t-cols').replaceChildren();
  $('t-title').textContent = 'Columns of ' + t.schema + '.' + t.name; $('t-columns').hidden = false; $('t-title').focus(); $('t-columns').scrollIntoView({ block: 'nearest' });
  let r; try { r = await api('/api/storage/columns?' + new URLSearchParams({ database: stored.database, schema: t.schema, table: t.name })); } catch (e) { if (me && turn === columnAsk) message('t-err', e.status ? e.message : 'The portal service is not answering.'); return; }
  if (!me || turn !== columnAsk) return;
  const whole = (c) => ['columnsize', 'heapsize', 'hashes', 'imprints', 'orderidx'].reduce((n, k) => n + (c[k] || 0), 0); r.columns.sort((a, b) => a.key - b.key || whole(b) - whole(a) || a.name.localeCompare(b.name));
  const exact = (n) => { const x = el('span', bytes(n)); if (n) x.title = n.toLocaleString() + ' bytes'; return x; }, known = (v) => v == null ? 'Not known' : v ? 'Yes' : 'No', name = (c) => { const b = el('b', c.name); if (c.key) b.append(' ', pill('Key')); return b; };
  fill('t-cols', r.columns, 16, 'This table does not exist any more.', (c) => [name(c), c.type, c.mode, c.location || 'Not known', (c.count || 0).toLocaleString(), c.typewidth == null ? 'Not known' : c.typewidth, exact(whole(c)),
    exact(c.columnsize), exact(c.heapsize), exact(c.hashes), known(c.phash), exact(c.imprints), known(c.sorted), known(c.revsorted), known(c.unique), exact(c.orderidx)]);
  $('t-columns').scrollIntoView({ block: 'nearest' });
}
$('t-db').addEventListener('change', () => { $('t-schema').value = ''; $('t-find').value = ''; loadStorage(); });
$('t-schema').addEventListener('change', () => { closeColumns(); drawStorage(); });
$('t-find').addEventListener('input', () => { if (stored) drawTables(); });
$('t-now').addEventListener('click', async () => {
  const name = $('t-db').value, b = $('t-now'); b.disabled = true; b.textContent = 'Measuring…'; let problem = '';
  try { await api('/api/storage/measure', 'POST', { database: name }); } catch (e) { problem = e.status ? e.message : 'The portal service is not answering.'; }
  b.disabled = false; b.textContent = 'Measure Now'; if (!me || $('t-db').value !== name) return;
  if (problem) message('t-note', problem); else await loadStorage();
});
// --- Maintenance of tables
let upkeep = null, upkeepAsk = 0, lastRun = null;
const WORK = { analyze: ['Update statistics', 'Updating statistics', 'Update the statistics of '], vacuum: ['Clean up texts', 'Cleaning up texts', 'Clean up the texts of '] };
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const options = (list) => list.map(([v, t]) => { const o = el('option', t); o.value = v; return o; });
let going = null, beginning = false, looking = false, loadingRuns = false, needFresh = false;     // going: what runs now, for the whole server
async function openMaintenance() {
  message('w-done', ''); lookGoing(); if (!nowData) await refresh();
  if (!me || !nowData) return;
  const names = (nowData.databases || []).map((d) => d.name).filter((n) => n !== 'webadmin'), pick = $('w-db'), was = pick.value;
  pick.replaceChildren(...options(names.map((n) => [n, n]))); if (names.includes(was)) pick.value = was;
  await loadMaintenance(true);
}
// Tables, schedule and results. This asks the database, which can be slow while maintenance runs.
// fresh: also the choices and the schedule, which someone may be filling in otherwise
async function loadMaintenance(fresh, ended) {
  if (!fresh && !ended && loadingRuns) return; fresh = needFresh = fresh || needFresh; const name = $('w-db').value, turn = ++upkeepAsk;
  if (fresh) { ['w-note', 'w-err', 'w-plan-err', 'w-plan-ok', 'w-rows-err'].forEach((id) => message(id, '')); }
  if (!name) { $('w-body').hidden = true; return message('w-note', 'There is no database to show.'); }
  loadingRuns = true; let d, list;
  try { [d, list] = await Promise.all([api('/api/maintenance?database=' + encodeURIComponent(name)), api('/api/maintenance/results?database=' + encodeURIComponent(name))]); }
  catch (e) { if (me && turn === upkeepAsk) { if (fresh) $('w-body').hidden = true; message('w-note', e.status ? e.message : 'The portal service is not answering.'); } return; }
  finally { if (turn === upkeepAsk) loadingRuns = needFresh = false; }
  if (!me || turn !== upkeepAsk) return;
  upkeep = d; $('w-body').hidden = false; message('w-note', '');
  if (fresh || ended) drawChoice(); if (fresh) drawTurns();
  if (fresh || !$('w-rows').dataset.older) drawRuns(list, true);
}
// What runs now. The portal has this in memory, so the answer comes at once
async function lookGoing() {
  if (looking || beginning) return; looking = true;
  try {
    const r = (await api('/api/maintenance/running')).running, was = going; if (!me || beginning) return;
    going = r; drawGoing();
    if (was && (!r || r.number !== was.number || r.started !== was.started)) loadMaintenance(false, !r);
    if (was && !r) sayDone(was.action);
  } catch { /* refresh says it when the portal is not answering */ } finally { looking = false; }
}
const sayDone = (action) => message('w-done', WORK[action][0] + ' has ended. See the results below.');
function drawGoing() {
  const r = going, busy = !!r || beginning, b = $('w-start'); $('w-going').hidden = !busy;
  b.disabled = busy; b.textContent = r ? 'Running…' : beginning ? 'Starting…' : 'Start';
  if (busy) message('w-done', ''); $('w-stop').hidden = !r || me.role !== 'admin' || r.of === 1;
  if (!r) { $('w-going-title').textContent = 'Starting'; $('w-going-text').textContent = 'You can leave this page. It goes on without you.'; return; }
  $('w-going-title').textContent = WORK[r.action][1] + ' in ' + r.database + (r.of ? ': table ' + r.number + ' of ' + r.of : '');
  $('w-going-text').textContent = (r.table ? r.schema + '.' + r.table : 'Looking which tables there are') + '. Runs for ' + span(Date.now() - new Date(r.started)) + ', started by ' + (r.by === 'Schedule' ? 'the schedule' : r.by) + (r.stopping ? '. It stops after this table' : '');
  $('w-stop').disabled = r.stopping;
}
function drawChoice() {
  const pick = $('w-schema'), was = pick.value, schemas = [...new Set(upkeep.tables.map((t) => t.schema))].sort();
  pick.replaceChildren(...options([['', 'All'], ...schemas.map((x) => [x, x])])); pick.value = schemas.includes(was) ? was : ''; drawTableChoice();
}
function drawTableChoice() {
  // A table is known by its place in the list, because the same name can be in several schemas
  const only = $('w-schema').value, pick = $('w-table'), was = pick.selectedOptions[0] && pick.selectedOptions[0].dataset.full, full = (t) => t.schema + '.' + t.name;
  const list = upkeep.tables.map((t, i) => [t, i]).filter(([t]) => !only || t.schema === only).sort(([a], [b]) => full(a).localeCompare(full(b)));
  pick.replaceChildren(...options([['', 'All'], ...list.map(([t, i]) => [i, only ? t.name : full(t)])])); list.forEach(([t], n) => { pick.options[n + 1].dataset.full = full(t); if (full(t) === was) pick.selectedIndex = n + 1; });
  drawCost();
}
function chosenWork() {
  const action = document.querySelector('[name=w-action]:checked').value, schema = $('w-schema').value, one = $('w-table').value === '' ? null : upkeep.tables[$('w-table').value];
  const list = one ? [one] : upkeep.tables.filter((t) => (!schema || t.schema === schema) && (action === 'analyze' || t.texts)), all = one ? one.schema + '.' + one.name : schema ? 'schema ' + schema : 'all tables';
  const many = list.length + (upkeep.more ? ' or more' : '') + (list.length === 1 && !upkeep.more ? ' table' : ' tables'), sum = list.reduce((n, t) => n + t.size, 0);
  return { action, one, schema: one ? one.schema : schema || null, table: one ? one.name : null, title: one ? all : schema ? 'the tables in schema ' + schema : 'all tables of ' + upkeep.database,
    size: !upkeep.measured ? 'The tables have not been measured yet, so their size is not known.' : one ? all + ', ' + (one.size ? size(one.size) : 'empty') : many + (action === 'vacuum' ? ' with texts' : '') + ', ' + (sum ? size(sum) : '0 B') + (list.length === 1 ? '' : ' together'), list };
}
function drawCost() {
  const w = chosenWork(), most = Math.max(0, ...w.list.map((t) => t.texts ? t.texts + t.values : 0)), free = nowData && nowData.host && nowData.host.disk_free;
  $('w-cost').replaceChildren(el('div', w.size), el('div', w.action === 'analyze' ? 'Reads these tables completely, so the disk is busy meanwhile.' : !upkeep.measured ? '' : !most ? 'There are no texts to clean up.' : 'Needs up to ' + size(most) + ' of free disk space.' + (free ? ' ' + size(free) + ' is free.' : '')));
}
function drawTurns() {
  const can = me.role === 'admin';
  $('w-turns').replaceChildren(...['analyze', 'vacuum'].map((kind) => {
    const now = upkeep.schedule[kind], box = el('div', undefined, 'turn'), day = el('select'), hour = el('select'), text = el('span', '', 'hint'), a = el('label', 'How often'), b = el('label', 'Time on the server');
    day.append(...options([['off', 'Off'], ['*', 'Every day'], ...[1, 2, 3, 4, 5, 6, 0].map((n) => [n, 'Every ' + DAYS[n]])])); hour.append(...options(Array.from({ length: 24 }, (_, n) => [n, String(n).padStart(2, '0') + ':00'])));
    day.id = 'w-day-' + kind; hour.id = 'w-hour-' + kind; day.value = !now.on ? 'off' : now.day == null ? '*' : now.day; hour.value = now.on ? now.hour : 3; day.disabled = !can;
    [a, b].forEach((x, n) => { const f = n ? hour : day; f.setAttribute('aria-label', x.textContent + ', ' + WORK[kind][0].toLowerCase()); x.append(f); });
    const first = [day.value, hour.value].join(), draw = () => {
      hour.disabled = !can || day.value === 'off';
      text.textContent = [day.value, hour.value].join() !== first ? 'Not saved yet' : now.on ? 'Next time: ' + new Date(now.next + 'Z').toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }) : 'Not planned';
    };
    day.addEventListener('change', () => { message('w-plan-ok', ''); draw(); }); hour.addEventListener('change', () => { message('w-plan-ok', ''); draw(); }); draw(); box.append(el('b', WORK[kind][0]), a, b, text); return box;
  }));
}
function drawRuns(list, fresh) {
  const old = fresh ? [] : [...$('w-rows').children];
  if (fresh || list.length) fill('w-rows', list, 7, 'Nothing has run yet.', (r) => {
    const result = el('div'); result.append(r.outcome === 'succeeded' ? pill('Done', 'good') : r.outcome === 'skipped' ? pill('Skipped') : pill('Not done', 'critical')); if (r.error) result.append(el('div', r.error, 'hint'));
    return [when(r.started), WORK[r.action][0], r.table ? r.schema + '.' + r.table : r.schema ? 'Schema ' + r.schema : 'All tables', result, r.seconds < 60 ? r.seconds.toFixed(r.seconds < 10 ? 1 : 0) + ' s' : span(r.seconds * 1000), r.action !== 'vacuum' || r.outcome !== 'succeeded' ? '' : r.freed ? size(r.freed) : 'Nothing', r.by];
  });
  $('w-rows').prepend(...old); if (fresh) delete $('w-rows').dataset.older; else $('w-rows').dataset.older = '1';
  if (list.length) lastRun = list[list.length - 1].id; $('w-more').hidden = list.length < 50;
}
$('w-db').addEventListener('change', () => { message('w-done', ''); loadMaintenance(true); });
$('w-schema').addEventListener('change', drawTableChoice); $('w-table').addEventListener('change', drawCost);
document.querySelectorAll('[name=w-action]').forEach((x) => x.addEventListener('change', drawCost));
$('w-more').addEventListener('click', async () => { const name = $('w-db').value; try { const list = await api('/api/maintenance/results?database=' + encodeURIComponent(name) + '&before=' + lastRun); if (me && $('w-db').value === name) drawRuns(list, false); } catch (e) { if (me) message('w-rows-err', e.message); } });
$('w-form').addEventListener('submit', (e) => {
  e.preventDefault(); message('w-err', ''); if (!upkeep) return; const w = chosenWork(), database = upkeep.database;
  if (w.action === 'vacuum' && upkeep.measured && !w.list.some((t) => t.texts)) return message('w-err', 'There are no texts to clean up here.');
  $('w-ask-title').textContent = WORK[w.action][2] + w.title + '?'; $('w-ask-size').textContent = w.size;
  $('w-ask-text').textContent = w.action === 'vacuum' ? 'Queries go on, but can be slower meanwhile. A table that someone is changing at that moment is skipped. Large tables take a while.' : 'Queries go on, but can be slower meanwhile. Large tables take a while.';
  $('w-yes').onclick = async () => {
    $('w-ask').close(); if (going || beginning) return; beginning = true; drawGoing();
    try { await api('/api/maintenance/start', 'POST', { database, action: w.action, table_schema: w.schema, table: w.table }); }
    catch (err) { beginning = false; if (me) { drawGoing(); lookGoing(); message('w-err', err.status ? err.message : 'The portal service is not answering. Look in a moment whether it has started.'); } return; }
    beginning = false; if (!me) return; await lookGoing();
    if (me && !going) { drawGoing(); sayDone(w.action); loadMaintenance(false, true); }       // a small table is done at once
  };
  $('w-ask').showModal();
});
$('w-no').addEventListener('click', () => $('w-ask').close());
$('w-stop').addEventListener('click', async () => { message('w-err', ''); $('w-stop').disabled = true; try { await api('/api/maintenance/stop', 'POST'); } catch (e) { if (me) message('w-err', e.status ? e.message : 'The portal service is not answering.'); } if (me) lookGoing(); });
form('w-plan', 'w-plan-err', async () => {
  message('w-plan-ok', ''); const database = $('w-db').value, turn = (kind) => { const day = $('w-day-' + kind).value; return day === 'off' ? null : { day: day === '*' ? null : Number(day), hour: Number($('w-hour-' + kind).value) }; };
  await api('/api/maintenance/schedule', 'PUT', { database, analyze: turn('analyze'), vacuum: turn('vacuum') });
  if (me && $('w-db').value === database) { await loadMaintenance(true); message('w-plan-ok', 'Saved.'); }
});
// While something runs, look often. Otherwise a scheduled run shows up within ten seconds
let upkeepTick = 0;
setInterval(() => { if (me && !me.must_change_password && !document.hidden && page() === 'maintenance' && (going || ++upkeepTick % 5 === 0)) lookGoing(); }, 2000);
async function drawAudit(fresh) {
  let list; try { list = await api('/api/audit?search=' + encodeURIComponent($('audit-q').value) + (fresh || !auditLast ? '' : '&before=' + auditLast)); } catch (e) { return message('audit-err', e.message); }
  const made = list.map((r) => {
    const tr = el('tr'), good = r.outcome === 'succeeded';
    const result = el('td', good ? 'Succeeded' : r.outcome === 'started' ? 'Started' : (r.outcome === 'refused' ? 'Refused' : 'Failed') + (r.error ? ': ' + r.error : ''), good || r.outcome === 'started' ? '' : 'critical'), detail = el('td');
    result.style.minWidth = '130px';
    // After an action on a query, its text follows behind two spaces
    const cut = /_query$/.test(r.action) ? (r.detail || '').indexOf(')  ') : -1;
    if (cut < 0) detail.textContent = r.detail || ''; else detail.append(el('div', r.detail.slice(0, cut + 1)), queryText(r.detail.slice(cut + 3)));
    detail.style.overflowWrap = 'anywhere'; const user = el('td'); user.append(el('div', r.user, 'client'));
    tr.append(el('td', when(r.at), 'nobreak'), user, el('td', ACTIONS[r.action] || r.action, 'nobreak'), result, el('td', r.address || '', 'nobreak'), detail);
    return tr;
  });
  if (fresh) $('audit-rows').replaceChildren(...made); else $('audit-rows').append(...made);
  if (fresh && !made.length) { const tr = el('tr'), td = el('td', 'Nothing found.', 'quiet'); td.colSpan = 6; tr.append(td); $('audit-rows').append(tr); }
  if (list.length) auditLast = list[list.length - 1].id;
  $('audit-more').hidden = list.length < 50;
}
form('audit-form', 'audit-err', () => drawAudit(true));
$('audit-more').addEventListener('click', () => drawAudit(false));

// --- MonetDB's detailed logging, the second tab of Server Log
const LOOK_FOR = { queries: 'Slow queries', saving: 'Saving changes', files: 'Files and memory', loading: 'Loading data' };
const END_WHY = { time: 'Ended by itself', disk: 'Ended, the data disk was filling up', database: 'Ended, the database stopped or restarted', helper: 'Ended, the portal restarted' };
let detailTab = false, detailNow = null, detailTurn = 0, detailBusy = false;
async function drawDetail() {
  const turn = ++detailTurn; let d;
  try { d = await api('/api/detailed-logging'); } catch (e) { if (me && turn === detailTurn) message('x-err', e.status ? e.message : 'The portal service is not answering.'); return; }
  if (me && turn === detailTurn && !detailBusy) { message('x-err', d.problem || ''); showDetail(d); }
}
function showDetail(d) {
  const now = detailNow = d.current;
  if (now) {
    if (![...$('x-db').options].some((o) => o.value === now.database)) $('x-db').append(...options([[now.database, now.database]]));
    $('x-db').value = now.database; $('x-minutes').value = String(now.minutes); document.querySelector('[name=x-kind][value=' + now.kind + ']').checked = true;
  }
  $('x-title').textContent = now ? 'Detailed logging is on in ' + now.database : 'Detailed logging is off';
  $('x-about').textContent = now ? LOOK_FOR[now.kind] + '. Turned on by ' + now.by + '. It ends by itself ' + (now.left < 60 ? 'within a minute.' : 'in ' + Math.round(now.left / 60) + (Math.round(now.left / 60) === 1 ? ' minute.' : ' minutes.')) : 'Turn it on while you look into a problem. It slows the database down a little, or a lot with many lines.';
  $('x-bar').hidden = $('x-stop').hidden = !now; if (now) $('x-bar').firstElementChild.style.width = 100 - 100 * now.left / (60 * now.minutes) + '%';
  $('x-go').hidden = $('x-fields').disabled = !!now; $('x-go').disabled = !$('x-db').value; $('x-stop').disabled = false; showTraceName();
  const took = (r) => { const m = Math.round((new Date(r.ended) - new Date(r.started)) / 60000); return m < 1 ? 'Less than a minute' : m + (m === 1 ? ' minute' : ' minutes'); };
  fill('x-rows', d.last, 6, 'It was not used yet.', (r) => [when(r.started), r.database, LOOK_FOR[r.kind] || r.kind, took(r), r.by, r.why.startsWith('user:') ? 'Stopped by ' + r.why.slice(5) : END_WHY[r.why] || r.why]);
}
function showTraceName() { const n = $('x-db').value || 'DATABASE'; $('x-show').textContent = 'sudo bash scripts/trace_file.sh ' + n + ' show'; $('x-empty').textContent = 'sudo bash scripts/trace_file.sh ' + n + ' empty'; }
async function changeDetail(path, body) {
  detailBusy = true; $('x-go').disabled = $('x-stop').disabled = true; message('x-err', ''); let d;
  try { d = await api(path, 'POST', body); } catch (e) { detailBusy = false; await drawDetail(); if (me) message('x-err', e.status ? e.message : 'The portal service is not answering.'); return; }
  detailBusy = false; detailTurn++; if (me) showDetail(d);
}
$('x-form').addEventListener('submit', (e) => { e.preventDefault(); if (!detailNow) changeDetail('/api/detailed-logging', { database: $('x-db').value, kind: document.querySelector('[name=x-kind]:checked').value, minutes: Number($('x-minutes').value) }); });
$('x-stop').addEventListener('click', () => changeDetail('/api/detailed-logging/stop', {})); $('x-db').addEventListener('change', showTraceName);
document.querySelectorAll('#l-tabs button').forEach((b) => b.addEventListener('click', () => {
  detailTab = b.dataset.tab === 'detail'; document.querySelectorAll('#l-tabs button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
  $('l-log').hidden = detailTab; $('l-detail').hidden = !detailTab; openLog();
}));
setInterval(() => { if (me && !me.must_change_password && !document.hidden && page() === 'serverlog' && detailTab && detailNow && !detailBusy) drawDetail(); }, 5000);

// --- MonetDB's server log
const KINDS = { error: ['Error', 'critical'], start: ['Start or stop', 'blue'], other: ['Information', ''], routine: ['Routine', ''] };
let logBefore = null, logAsk = 0, routineLeft = 0;
async function openLog() {
  if (!nowData) await refresh(); if (!me || !nowData) return;
  const pick = $('l-from'), was = pick.value, names = (nowData.databases || []).map((d) => d.name);
  // A database can have any name, so the choices have their own values in front of it
  pick.replaceChildren(...options([['*', 'All'], ['s', 'MonetDB service'], ...names.map((n) => ['d' + n, n])])); if ([...pick.options].some((o) => o.value === was)) pick.value = was;
  const db = $('x-db'), had = db.value, usable = (nowData.databases || []).filter((d) => d.name !== 'webadmin' && d.state === 'running' && !d.maintenance).map((d) => d.name);
  db.replaceChildren(...options(usable.map((n) => [n, n]))); if (usable.includes(had)) db.value = had;
  await (detailTab ? drawDetail() : drawLog(true));
}
async function drawLog(fresh) {
  const turn = ++logAsk, from = $('l-from').value || '*', q = new URLSearchParams({ show: $('l-show').value, period: $('l-period').value, text: $('l-text').value });
  if (from !== '*') q.set('source', from.slice(1)); if (!fresh && logBefore != null) q.set('before', logBefore);
  $('l-more').disabled = $('l-again').disabled = true; let d;
  try { d = await api('/api/server-log?' + q); } catch (e) { if (me && turn === logAsk) message('l-err', e.status ? e.message : 'The portal service is not answering.'); return; }
  finally { if (turn === logAsk) $('l-more').disabled = $('l-again').disabled = false; }
  if (!me || turn !== logAsk) return; message('l-err', '');
  const old = fresh ? [] : [...$('l-rows').children], seconds = (t) => new Date(t).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });
  if (fresh) routineLeft = 0; routineLeft += d.routine;
  if (fresh || d.entries.length) fill('l-rows', d.entries, 4, d.before == null ? 'No lines found.' : 'Nothing found back to ' + when(d.searched_to) + '. Show older to look further.', (x) => {
    const box = el('div', x.text), more = [];
    if (x.count > 1) more.push(x.count.toLocaleString() + ' times since ' + seconds(x.since));
    if (x.connection) more.push('Connection ' + x.connection.replace(/^client/, '')); else if (x.connections > 1) more.push((x.connections < 100 ? x.connections : '100 or more') + ' connections');
    if (x.started) more.push('With other lines about this start or stop');
    const lines = el('details'); lines.append(el('summary', more.join('. ') || 'Original line'), el('pre', x.lines.join('\n'))); box.append(lines);
    return [seconds(x.at), pill(...KINDS[x.kind]), x.source || 'MonetDB service', box];
  });
  if (old.length) $('l-rows').prepend(...old);
  logBefore = d.before; $('l-more').hidden = d.before == null;
  $('l-hidden').textContent = 'Newest first.' + (routineLeft ? ' ' + routineLeft.toLocaleString() + (routineLeft === 1 ? ' routine line is' : ' routine lines are') + ' left out, such as the portal reading the state.' : '');
  $('l-file').replaceChildren(d.path, el('br'), size(d.size) + (d.first ? ', since ' + when(d.first) : ''));
}
['l-show', 'l-from', 'l-period'].forEach((id) => $(id).addEventListener('change', () => drawLog(true)));
let typing = 0; $('l-text').addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => { if (me) drawLog(true); }, 400); });
$('l-form').addEventListener('submit', (e) => { e.preventDefault(); clearTimeout(typing); drawLog(true); });
$('l-again').addEventListener('click', () => detailTab ? drawDetail() : drawLog(true)); $('l-more').addEventListener('click', () => drawLog(false));

// --- Email for alerts
const SAFE = 'Emails and the password are encrypted on their way to the mail server.';
const securityText = () => { $('e-security-text').textContent = $('e-security').value === 'none' ? 'Not safe: others on the network can read the emails and the password.' : SAFE; };
function showEmail(d) {
  $('e-on').checked = d.on; $('e-on-text').textContent = d.on ? 'On' : 'Off'; $('e-send').value = d.send; $('e-to').value = d.to.join(', ');
  $('e-host').value = d.host; $('e-port').value = d.port; $('e-security').value = d.security; $('e-from').value = d.sender; $('e-user').value = d.user; securityText(); showEmailState(d);
}
function showEmailState(d) {
  const same = d.password_for === d.host.toLowerCase();
  $('e-pass').replaceChildren(!d.password_for ? pill('Not set', d.user ? 'warning' : '') : pill('Set for ' + d.password_for, same || !d.host ? 'good' : 'warning'));
  const l = d.last; $('e-last').className = 'hint' + (l && l.error ? ' why' : '');
  $('e-last').textContent = (!l ? 'No alert has been sent by email yet.' : l.error ? 'Last email: not sent, ' + when(l.at) + '. ' + l.error : 'Last email: ' + when(l.at) + ', to ' + l.count + (l.count === 1 ? ' address' : ' addresses') + '. The mail server accepted it.' + (l.refused.length ? ' It refused ' + l.refused.join(', ') + '.' : '')) + (d.waiting ? ' Waiting to be sent: ' + d.waiting + '. The portal keeps trying for a day.' : '');
}
async function drawEmail() { try { const d = await api('/api/email'); if (me) showEmail(d); } catch (e) { if (me) message('e-err', e.message); } }
const emailBody = () => ({ on: $('e-on').checked, send: $('e-send').value, to: $('e-to').value.split(/[,;\s]+/).filter(Boolean), host: $('e-host').value, port: Number($('e-port').value), security: $('e-security').value, sender: $('e-from').value, user: $('e-user').value });
$('e-on').addEventListener('change', () => { $('e-on-text').textContent = $('e-on').checked ? 'On' : 'Off'; message('e-ok', 'Not saved yet.'); });
$('e-security').addEventListener('change', () => { securityText(); const p = $('e-port'), usual = { starttls: '587', tls: '465', none: '25' }; if (Object.values(usual).includes(p.value)) p.value = usual[$('e-security').value]; });
form('e-form', 'e-err', async () => { message('e-ok', ''); showEmail(await api('/api/email', 'PUT', emailBody())); message('e-ok', 'Saved.'); });
$('e-test').addEventListener('click', async () => {
  const b = $('e-test'); if (!$('e-form').reportValidity()) return; b.disabled = true; b.textContent = 'Sending…'; message('e-err', ''); message('e-ok', '');
  try {
    const d = await api('/api/email/test', 'POST', emailBody());
    if (me) message('e-ok', 'The mail server accepted the test email for ' + d.count + (d.count === 1 ? ' address.' : ' addresses.') + (d.refused.length ? ' It refused ' + d.refused.join(', ') + '.' : '') + ' Look in the inbox, or in the spam folder.');
  } catch (e) { if (me) message('e-err', e.status ? e.message : 'The portal service is not answering.'); }
  b.disabled = false; b.textContent = 'Send Test Email';
  if (me) try { showEmailState(await api('/api/email')); } catch { /* the state stays as it was */ }
});

let days = null, asking = 0;
async function drawSettings() {
  try { const d = await api('/api/settings'); days = d.query_history_days; $('set-days').value = days; $('set-hint').textContent = 'The default is ' + d.default_query_history_days + ' days. Older queries are removed once a day.'; $('set-last').textContent = d.last_clean_up ? 'Last clean-up: ' + when(d.last_clean_up.at) + ', ' + d.last_clean_up.removed.toLocaleString() + ' queries older than ' + d.last_clean_up.days + ' days removed.' : 'No clean-up has run yet.'; } catch (e) { message('set-err', e.message); }
}
// Settings of the MonetDB server, for looking only
const SERVER = [
  ['listenaddr', 'Network address', 'From where people can connect. "localhost" means only from the server itself.'],
  ['port', 'Port', 'Where programs connect to MonetDB.'],
  ['control', 'Remote control', 'Whether databases can be managed over the network. The portal does not need it.', (v, d) => (v === 'yes' ? 'On' : v === 'no' ? 'Off' : v) + (v === 'yes' ? d.passphrase ? ', with a passphrase' : ', no passphrase' : '')],
  ['discovery', 'Discovery', 'Whether this server tells other MonetDB servers on the network about its databases.', (v) => v === 'yes' ? 'On' : v === 'no' ? 'Off' : v],
  ['exittimeout', 'Wait before forcing a stop', 'How long a database gets to stop by itself.', (v) => v + ' seconds'],
  ['keepalive', 'Connection check', 'How often MonetDB checks whether an idle connection still works.', (v) => v + ' seconds'],
  ['dbfarm', 'Folder of the databases', 'All databases are in here.'],
  ['snapshotdir', 'Folder of the snapshots', 'Without it, MonetDB cannot take snapshots.'],
  ['snapshotcompression', 'Snapshot files', 'How snapshots are packed.'],
  ['logfile', 'Server log', 'MonetDB writes starts, stops and errors here.'],
  ['loglevel', 'Log level', 'How much MonetDB writes in the server log.']];
async function drawServer() {
  message('v-err', ''); let d;
  try { d = await api('/api/server-settings'); } catch (e) { if (me) { $('v-rows').replaceChildren(); $('v-warn').replaceChildren(); message('v-err', e.status ? e.message : 'The portal service is not answering.'); } return; }
  if (!me) return;
  const v = d.settings, warn = [];
  if (v.control === 'yes') warn.push('Remote control is on. Whoever has the passphrase can create and delete databases over the network, outside the portal and its Audit Log.');
  if (!d.local_only) warn.push('Other computers can connect to MonetDB directly. Check that this is meant, and that only the right computers can reach it.');
  if (v.discovery === 'yes') warn.push('Discovery is on, so this server announces its databases on the network.');
  if (!v.snapshotdir) warn.push('There is no folder for snapshots. MonetDB cannot take any, so the portal cannot delete a database either.');
  $('v-warn').replaceChildren(...warn.map((t) => { const r = el('div', undefined, 'row'); r.append(el('b', 'Warning', 'warning'), el('span', t)); return r; }));
  const row = (name, value, text) => { const tr = el('tr'), td = el('td', value); td.style.overflowWrap = 'anywhere'; tr.append(el('td', name), td, el('td', text, 'quiet')); return tr; };
  $('v-rows').replaceChildren(row('Version', d.version || 'Not known', 'The version of MonetDB that runs now.'), ...SERVER.map(([key, name, text, show]) => row(name, v[key] == null ? 'Not set' : show ? show(v[key], d) : v[key], text)));
}
$('set-days').addEventListener('input', async () => {
  const n = Number($('set-days').value), turn = ++asking; message('set-ok', '');
  if (!Number.isInteger(n) || n < 1 || n > 3650) { $('set-hint').textContent = 'Choose between 1 and 3650 days.'; return; }
  if (n >= days) { $('set-hint').textContent = 'Nothing is removed by this change.'; return; }
  try { const d = await api('/api/settings/preview?days=' + n); if (turn === asking) $('set-hint').textContent = d.to_remove ? d.to_remove.toLocaleString() + ' stored queries are older than this and will be removed.' : 'No stored queries are older than this.'; } catch (e) { message('set-err', e.message); }
});
form('settings-form', 'set-err', async () => { const n = Number($('set-days').value); await api('/api/settings', 'PUT', { query_history_days: n }); days = n; message('set-ok', 'Saved. Older queries are removed within a minute or two.'); });

[['1h', '1 hour'], ['24h', '24 hours'], ['7d', '7 days']].forEach(([k, label]) => {
  const b = el('button', label); b.type = 'button'; b.setAttribute('aria-pressed', String(k === range));
  b.addEventListener('click', () => { range = k; [...$('ranges').children].forEach((x) => x.setAttribute('aria-pressed', String(x === b))); refresh(); });
  $('ranges').append(b);
});
addEventListener('hashchange', () => { if (me) openPage(); });
setInterval(refresh, 15000);
