'use strict';
const $ = (id) => document.getElementById(id);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
const size = (n) => { if (n == null) return 'None'; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (n >= 100 || i < 2 ? Math.round(n) : n.toFixed(1)) + ' ' + u[i]; };
const pct = (n) => n == null ? 'None' : n + '%';
const when = (t) => new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
let nowData = null, range = '1h';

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
  const asked = range, r = await fetch('/api/history?range=' + asked); if (!r.ok) throw new Error();
  const d = await r.json(); if (asked !== range || !nowData) return;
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
  const p = ['overview', 'resources', 'databases'].includes(location.hash.slice(1)) ? location.hash.slice(1) : 'overview';
  document.querySelectorAll('[data-page]').forEach((s) => { s.hidden = s.dataset.page !== p; });
  document.querySelectorAll('nav a').forEach((a) => a.getAttribute('href') === '#' + p ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  return p;
}
async function refresh() {
  try {
    const r = await fetch('/api/now');
    if (r.status === 503) { $('offline').textContent = 'Waiting for the first reading.'; $('offline').hidden = false; return; }
    if (!r.ok) throw new Error();
    nowData = await r.json(); drawNow(nowData);
    if (page() === 'resources' && !document.querySelector('.area:hover')) await drawHistory();
    $('offline').hidden = true;
  } catch { $('offline').textContent = 'The portal service is not answering. These figures may be out of date.'; $('offline').hidden = false; }
}
[['1h', '1 hour'], ['24h', '24 hours'], ['7d', '7 days']].forEach(([k, label]) => {
  const b = el('button', label); b.type = 'button'; b.setAttribute('aria-pressed', String(k === range));
  b.addEventListener('click', () => { range = k; [...$('ranges').children].forEach((x) => x.setAttribute('aria-pressed', String(x === b))); refresh(); });
  $('ranges').append(b);
});
addEventListener('hashchange', () => { page(); refresh(); });
page(); refresh(); setInterval(refresh, 15000);
