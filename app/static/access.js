'use strict';
// --- Database users: who can connect to one database, and what they may do there. The helpers are in app.js
const RIGHTS = [[1, 'Read'], [4, 'Insert'], [2, 'Update'], [8, 'Delete'], [64, 'Truncate']], EVERY = 79, MOST_ROWS = 300;
const TABS = { users: ['User', 'New User', 'Full name', 'Roles'], roles: ['Role', 'New Role', 'Who has it', 'What it may do'], schemas: ['Schema', 'New Schema', 'Owner', 'What is in it'] };
let acc = null, accTurn = 0;      // acc: the chosen database, what is in it, and what was ticked but not saved
const count = (n, one, more) => n + ' ' + (n === 1 ? one : more || one + 's');
const listed = (names, most = 6) => names.length > most ? names.slice(0, most).join(', ') + ' and ' + (names.length - most) + ' more' : names.join(', ');
const accEmpty = (db) => ({ db, data: null, tab: 'users', who: null, kind: 'tables', schema: null, rights: null, roles: null, start: '', tables: {}, functions: {}, later: {} });
const accOne = () => acc.data[acc.tab].find((x) => x.name === acc.who);
const accWords = (e) => e.status ? e.message : 'The portal service is not answering.';
function tickBox(on, some, label, go, off) {
  const b = el('input'); b.type = 'checkbox'; b.checked = on; b.indeterminate = !on && some; b.disabled = !!off; b.setAttribute('aria-label', label); b.addEventListener('change', () => go(b.checked)); return b;
}

function openAccess() {
  closeAdd(); $('u-ask').close(); $('u-pass').close();
  if (acc && acc.data && accDirty()) return;                 // someone looked at another page before saving
  loadBases();
}
async function loadBases() {
  if (!nowData) await refresh();
  if (!me || !nowData) return;
  const names = (nowData.databases || []).map((d) => d.name).filter((n) => n !== 'webadmin'), was = acc && names.includes(acc.db) ? acc.db : '';
  $('u-db').replaceChildren(...options([['', 'Choose one'], ...names.map((n) => [n, n])])); $('u-db').value = was;
  if (was) await loadAccess(); else { acc = null; showAccess(); }
}
function showAccess() { $('u-first').hidden = !!acc; $('u-body').hidden = !(acc && acc.data); message('u-note', ''); message('u-err', ''); message('u-ok', ''); }
// Loads the database again. keep: the user, role or schema to choose after that
async function loadAccess(keep, said) {
  const turn = ++accTurn, db = $('u-db').value, old = acc && acc.db === db ? acc : accEmpty(db);
  if (keep === undefined) keep = old.who;
  let d; if (!old.data) { acc = old; showAccess(); $('u-wait').hidden = false; }
  try { d = await api('/api/access?database=' + encodeURIComponent(db)); } catch (e) { if (me && turn === accTurn) { acc = accEmpty(db); showAccess(); message('u-note', accWords(e)); } return; } finally { if (turn === accTurn) $('u-wait').hidden = true; }
  if (!me || turn !== accTurn) return;
  acc = { ...accEmpty(db), tab: old.tab, kind: old.kind, schema: old.schema, data: d };
  showAccess(); if (said) message('u-ok', said);
  const free = d[acc.tab].filter((x) => !x.protected);
  await chooseAccess(free.some((x) => x.name === keep) ? keep : free.length ? free[0].name : null);
}
async function chooseAccess(name) {
  acc.who = name; const one = name && accOne();
  if (one && acc.tab === 'users') { acc.roles = new Set(one.roles); acc.start = one.default || ''; }
  drawAccess();
  if (!one || acc.tab === 'schemas') return;
  const mine = acc.data.schemas.filter((s) => !s.protected).map((s) => s.name);
  if (!mine.includes(acc.schema)) {      // rights say little in a schema of its own, so rather another one
    const others = acc.data.schemas.filter((s) => !s.protected && s.owner !== acc.who), full = others.filter((s) => s.tables || s.views || s.functions).map((s) => s.name);
    acc.schema = full.includes(one.schema) ? one.schema : full[0] || (others[0] || {}).name || mine[0] || null;
  }
  $('u-schema').replaceChildren(...options(mine.map((n) => [n, n]))); if (acc.schema) $('u-schema').value = acc.schema;
  await loadRights();
}
async function loadRights() {
  acc.rights = null; acc.tables = {}; acc.functions = {}; acc.later = {}; $('u-find').value = ''; drawRights();
  if (!acc.schema) return;
  const turn = ++accTurn, mine = acc;
  let d; try { d = await api('/api/access/rights?database=' + encodeURIComponent(acc.db) + '&name=' + encodeURIComponent(acc.who) + '&table_schema=' + encodeURIComponent(acc.schema)); }
  catch (e) { if (me && turn === accTurn) message('u-err', accWords(e)); return; }
  if (!me || turn !== accTurn || acc !== mine) return;
  acc.rights = d; drawRights();
}

// --- what differs from what is stored
const tableHas = (t) => acc.tables[t.name] === undefined ? t.rights : acc.tables[t.name];
const functionHas = (f) => acc.functions[f.id] === undefined ? f.execute : acc.functions[f.id];
const laterHas = (kind) => acc.later[kind] === undefined ? acc.rights.later[kind] : acc.later[kind];
function rolesDiffer() { if (acc.tab !== 'users' || !acc.roles || !acc.who) return false; const one = accOne(); return [...acc.roles].sort().join('\n') !== one.roles.join('\n') || acc.start !== (one.default || ''); }
function rightsChanged() {
  if (!acc.rights) return null;
  const tables = {}, functions = {}; let any = false;
  acc.rights.tables.forEach((t) => { if (tableHas(t) !== t.rights) { tables[t.name] = tableHas(t); any = true; } });
  acc.rights.functions.forEach((f) => { if (functionHas(f) !== f.execute) { functions[f.id] = functionHas(f); any = true; } });
  const out = { tables, functions };
  if (laterHas('tables') !== acc.rights.later.tables) { out.later_tables = laterHas('tables'); out.known_tables = acc.rights.known.tables; any = true; }
  if (laterHas('functions') !== acc.rights.later.functions) { out.later_functions = !!laterHas('functions'); out.known_functions = acc.rights.known.functions; any = true; }
  return any ? out : null;
}
const accDirty = () => acc.tab !== 'schemas' && (rolesDiffer() || !!rightsChanged());
function drawSaid() { const d = accDirty(); $('u-save').disabled = !d; $('u-said').textContent = d ? 'Not saved yet.' : 'Nothing is changed until you save.'; if (d) message('u-ok', ''); }
// Runs `go` at once, or after a question if ticks would be lost. `stay` puts a list back to what it was
function leave(go, stay) {
  if (!acc || !acc.data || !accDirty()) return go();
  askAccess('Leave without saving?', 'You changed roles or rights of ' + acc.who + ', and did not save them.', [], 'Leave', () => go(), stay);
}

// --- drawing
function drawAccess() {
  const [what, add, second, third] = TABS[acc.tab], d = acc.data, one = acc.who && accOne(), users = acc.tab === 'users', schemas = acc.tab === 'schemas';
  document.querySelectorAll('#u-tabs button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.tab === acc.tab)));
  $('u-add').textContent = add; $('u-second').textContent = second; $('u-third').textContent = third;
  const inside = (s) => s.protected ? 'Made by MonetDB' : [['tables', 'table'], ['views', 'view'], ['functions', 'function'], ['others', 'other thing']].filter(([k]) => s[k]).map(([k, t]) => count(s[k], t)).join(', ') || 'Empty';
  const cells = { users: (u) => [u.full, u.protected ? (u.name === 'monetdb' ? 'Administrator, all rights' : 'Protected, MonetDB or the portal needs it') : u.roles.join(', ') || 'None'],
    roles: (r) => r.protected ? [r.name === 'public' ? 'Everyone' : listed(r.members) || 'Nobody', r.name === 'public' ? 'Made by MonetDB' : 'All rights, made by MonetDB'] : [listed(r.members) || 'Nobody', r.rights ? 'Rights on ' + count(r.rights, 'table') : r.owns.length ? 'Owner of ' + listed(r.owns) : 'Nothing yet'],
    schemas: (s) => [ownerText(s), inside(s)] }[acc.tab];
  $('u-rows').replaceChildren(...d[acc.tab].map((x) => {
    const tr = el('tr', undefined, x.name === acc.who ? 'on' : ''), h = el('th', x.name), td = el('td'); h.scope = 'row'; tr.append(h, ...cells(x).map((t) => el('td', t)), td);
    if (x.protected) td.append(el('span', 'Protected', 'quiet'));
    else { const b = el('button', x.name === acc.who ? 'Chosen' : 'Choose', 'btn'); b.type = 'button'; b.setAttribute('aria-label', (x.name === acc.who ? 'Chosen: ' : 'Choose ') + x.name); b.setAttribute('aria-pressed', String(x.name === acc.who)); b.addEventListener('click', () => { if (x.name !== acc.who) leave(() => { message('u-err', ''); message('u-ok', ''); chooseAccess(x.name); }); }); td.append(b); }
    return tr;
  }));
  $('u-one').hidden = !one; $('u-none').hidden = !!one; $('u-none').textContent = { users: 'Only MonetDB\'s and the portal\'s own users are here. Make the first one with New User.', roles: 'There are no roles of your own yet. A role holds rights for many users at once.', schemas: 'There are no schemas of your own yet.' }[acc.tab];
  if (!one) return;
  $('u-who').textContent = what + ' ' + one.name + ' in ' + acc.db;
  $('u-about').textContent = users ? one.full + (one.schema ? '. Starts in schema ' + one.schema : '') + (one.owns.length ? '. Owner of schema ' + listed(one.owns) : '')
    : schemas ? 'Owner: ' + ownerText(one) : (one.members.length ? 'For ' + listed(one.members, 20) : 'Nobody has this role') + (one.owns.length ? '. Owner of schema ' + listed(one.owns) : '');
  $('u-newpass').hidden = !users; $('u-roles').hidden = !users; $('u-rights').hidden = schemas; $('u-about-schema').hidden = !schemas;
  const full = schemas && (one.tables || one.views || one.functions || one.others), starts = schemas && one.users.length;
  $('u-delete').disabled = !!(full || starts);
  if (schemas) $('u-about-schema').textContent = (full ? 'This schema is not empty. The portal deletes only empty schemas, so that it can never delete data.' : starts ? 'This schema is empty, but these users start in it: ' + listed(one.users) + '. Delete them first, or give them another schema with SQL.' : 'This schema is empty, so it can be deleted here.') + ' The owner can create, alter and drop everything in the schema, and read and change all its tables.';
  if (users) drawRoles();
}
const ownerText = (s) => s.owner === 'sysadmin' ? 'Administrators' : s.owner ? (s.owner_kind === 'user' ? 'User ' : 'Role ') + s.owner : 'Not known';
function drawRoles() {
  const all = [...acc.data.roles.filter((r) => !r.protected).map((r) => r.name), 'sysadmin'];
  $('u-boxes').replaceChildren(...all.map((name) => { const l = el('label', undefined, 'tick'); l.append(tickBox(acc.roles.has(name), false, 'Role ' + name, (on) => { if (on) { acc.roles.add(name); if (acc.roles.size === 1) acc.start = name; } else { acc.roles.delete(name); if (acc.start === name) acc.start = ''; } drawStart(); drawSaid(); }), el('span', name)); return l; }));
  drawStart();
}
function drawStart() { $('u-start').replaceChildren(...options([['', 'None'], ...[...acc.roles].sort().map((r) => [r, r])])); $('u-start').value = acc.start; }
function drawRights() {
  const d = acc.rights, tables = acc.kind === 'tables', users = acc.tab === 'users', body = $('u-objects');
  document.querySelectorAll('#u-kinds button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.kind === acc.kind)));
  $('u-noschema').hidden = !!acc.schema; $('u-inschema').hidden = !d; $('u-schema').disabled = !acc.schema; drawSaid();
  $('u-rights-text').textContent = users ? 'Only what this user has directly. Rights from a role are not shown here.' : 'Everyone with this role has these rights, as long as the role counts.';
  if (!d) return;
  const head = (names) => { const tr = el('tr'); tr.append(...names.map((t) => { const h = el('th', t); h.scope = 'col'; return h; })); $('u-heads').replaceChildren(tr); };
  $('u-owner').replaceChildren('Owner of schema ' + acc.schema + ': ', el('b', ownerText(d).replace(/^[UR]/, (c) => c.toLowerCase())), '. Only the owner and administrators can create, alter and drop tables, views, sequences, functions and procedures in it. MonetDB has no separate right for this.');
  const all = tables ? d.tables : d.functions, later = laterHas(acc.kind), sort = tables ? 'tables' : 'functions';
  $('u-later').checked = !!later || !!acc.wantLater; $('u-later').disabled = false;
  const lw = tables && later ? ': ' + RIGHTS.filter(([b]) => later & b).map(([, t]) => t).join(', ') : '';
  $('u-later-text').textContent = 'Also for ' + sort + ' made later in ' + acc.schema + lw;
  $('u-finder').hidden = all.length <= 20;
  const find = $('u-find').value.trim().toLowerCase(), shown = all.filter((t) => t.name.toLowerCase().includes(find)), rows = [];
  const again = () => { const at = document.activeElement && document.activeElement.getAttribute('aria-label'); drawRights(); if (at) { const b = [...body.querySelectorAll('input')].find((x) => x.getAttribute('aria-label') === at); if (b) b.focus(); } };
  const row = (name, about, ...boxes) => { const tr = el('tr'), h = el('th', name); h.scope = 'row'; if (about) h.append(el('div', about, 'small quiet')); tr.append(h, ...boxes.map((b) => { const td = el('td'); if (typeof b === 'string') td.textContent = b; else if (b) td.append(b); return td; })); rows.push(tr); return tr; };
  if (tables) {
    head(['Table', ...RIGHTS.map(([, t]) => t)]);
    // In the first row, a tick counts for every table there is now, and for later ones too if that is on
    row('All tables now in ' + acc.schema, all.length ? '' : 'There are none yet', ...RIGHTS.map(([bit, t]) => {
      const can = all.filter((x) => !x.view || bit === 1), n = can.filter((x) => tableHas(x) & bit).length, on = can.length ? n === can.length : !!(later & bit);
      return tickBox(on, n > 0, t + ' on all tables', (yes) => { can.forEach((x) => { const h = tableHas(x); acc.tables[x.name] = yes ? h | bit : h & ~bit; }); if (later || !can.length || acc.wantLater) acc.later.tables = yes ? later | bit : later & ~bit; acc.wantLater = false; again(); });
    })).className = 'all';
    shown.slice(0, MOST_ROWS).forEach((x) => { const has = tableHas(x), was = x.name; row(was, [x.view ? 'View' : '', x.columns ? 'Also has rights on single columns' : ''].filter(Boolean).join('. '), ...RIGHTS.map(([bit, t]) => x.view && bit !== 1 && !(x.rights & bit) ? null : tickBox(!!(has & bit), false, t + ' on ' + was, (yes) => { acc.tables[was] = yes ? has | bit : has & ~bit; again(); }))); });
  } else {
    head(['Name', 'Kind', 'Execute']); const n = all.filter(functionHas).length;
    row('All functions and procedures now in ' + acc.schema, all.length ? '' : 'There are none yet', '', tickBox(all.length > 0 && n === all.length, n > 0, 'Execute all functions', (yes) => { all.forEach((f) => { acc.functions[f.id] = yes; }); again(); }, !all.length)).className = 'all';
    shown.slice(0, MOST_ROWS).forEach((f) => { const name = f.name + '(' + f.types + ')'; row(name, '', f.kind[0].toUpperCase() + f.kind.slice(1), tickBox(functionHas(f), false, 'Execute ' + name, (yes) => { acc.functions[f.id] = yes; again(); })); });
  }
  body.className = tables ? 'grants' : 'grants two'; $('u-objects-body').replaceChildren(...rows);
  $('u-more').textContent = shown.length > MOST_ROWS ? 'The first ' + MOST_ROWS + ' of ' + shown.length + ' are shown. Use Find to see others.' : d.more ? 'This schema has more tables or functions than the portal can show. Use SQL for the others.' : ''; $('u-more').hidden = !$('u-more').textContent;
}
$('u-later').addEventListener('change', () => {
  const on = $('u-later').checked;
  if (acc.kind === 'functions') acc.later.functions = on ? 16 : 0;
  else {
    // The same rights as the first row has now
    const all = acc.rights.tables, full = RIGHTS.reduce((m, [bit]) => { const can = all.filter((x) => !x.view || bit === 1); return can.length && can.every((x) => tableHas(x) & bit) ? m | bit : m; }, 0);
    acc.later.tables = on ? full : 0;
    if (on && !full) { drawRights(); $('u-later').checked = acc.wantLater = true; $('u-later-text').textContent = 'Now tick the rights in the first row'; return; }
  }
  acc.wantLater = false; drawRights();
});

// --- choosing
$('u-db').addEventListener('change', () => leave(() => { const db = $('u-db').value; closeAdd(); acc = db ? accEmpty(db) : null; if (db) loadAccess(null); else { accTurn++; $('u-wait').hidden = true; showAccess(); } }, () => { $('u-db').value = acc.db; }));
document.querySelectorAll('#u-tabs button').forEach((b) => b.addEventListener('click', () => { if (b.dataset.tab !== acc.tab) leave(() => { closeAdd(); acc.tab = b.dataset.tab; acc.who = null; loadAccess(null); }); }));
document.querySelectorAll('#u-kinds button').forEach((b) => b.addEventListener('click', () => { acc.kind = b.dataset.kind; acc.wantLater = false; $('u-find').value = ''; drawRights(); }));
$('u-schema').addEventListener('change', () => { const go = () => { acc.schema = $('u-schema').value; message('u-err', ''); message('u-ok', ''); loadRights(); }; if (!rightsChanged()) return go(); askAccess('Leave without saving?', 'You changed rights in schema ' + acc.schema + ', and did not save them.', [], 'Leave', go, () => { $('u-schema').value = acc.schema; }); });
$('u-start').addEventListener('change', () => { acc.start = $('u-start').value; drawSaid(); });
$('u-find').addEventListener('input', () => drawRights());

// --- asking first
let accStay = null;
function askAccess(title, text, list, yes, go, stay) {
  $('u-ask-title').textContent = title; $('u-ask-text').textContent = text; $('u-ask-list').replaceChildren(...list.map((t) => el('li', t))); accStay = stay || null;
  $('u-yes').textContent = yes; $('u-yes').onclick = () => { accStay = null; $('u-ask').close(); go(); }; $('u-ask').showModal();
}
$('u-ask').addEventListener('close', () => { if (accStay) accStay(); accStay = null; });
$('u-no').addEventListener('click', () => $('u-ask').close());
// One change at a time. The buttons are grey while it runs
async function accDo(work, keep, said) {
  const buttons = ['u-save', 'u-delete', 'u-newpass', 'u-add'].map($), was = buttons.map((b) => b.disabled); message('u-err', ''); message('u-ok', ''); buttons.forEach((b) => { b.disabled = true; });
  try { await work(); } catch (e) { if (!me) return; buttons.forEach((b, i) => { b.disabled = was[i]; }); return message('u-err', accWords(e)); }
  $('u-add').disabled = $('u-newpass').disabled = false; await loadAccess(keep, said);
}
$('u-save').addEventListener('click', () => {
  const name = acc.who, db = acc.db, one = accOne(), roles = rolesDiffer(), rights = rightsChanged(), admin = roles && acc.roles.has('sysadmin') && !one.roles.includes('sysadmin');
  const save = () => accDo(async () => {
    if (roles) { await api('/api/access/users/roles', 'PUT', { database: db, name, roles: [...acc.roles], default: acc.start || null, sysadmin: admin }); one.roles = [...acc.roles].sort(); one.default = acc.start || null; }
    if (rights) await api('/api/access/rights', 'PUT', { database: db, name, table_schema: acc.schema, ...rights });
  }, name, 'Saved. Whoever is connected keeps the role that counts now until the next sign-in.');
  if (admin) askAccess('Make ' + name + ' an administrator of ' + db + '?', 'With the role sysadmin, ' + name + ' can do everything in this database: read, change and delete all data, and manage all users. Give it only to people who manage the database.', [], 'Give Sysadmin', save); else save();
});
$('u-delete').addEventListener('click', () => {
  const one = accOne(), name = one.name, kind = acc.tab, db = acc.db, send = (more) => accDo(() => api('/api/access/' + kind + '/delete', 'POST', { database: db, name, ...more }), null, name + ' is deleted.');
  if (kind === 'schemas') return askAccess('Delete schema ' + name + ' from ' + db + '?', 'Nothing is in it, so no data is lost.', [], 'Delete', () => send());
  // An empty schema of a user's own goes together with the user. Anything else must stay
  const stuck = one.owns.filter((n) => { const s = acc.data.schemas.find((x) => x.name === n); return !s || kind === 'roles' || s.tables || s.views || s.functions || s.others || s.users.some((u) => u !== name); });
  if (stuck.length) return message('u-err', name + ' is the owner of schema ' + listed(stuck) + '. MonetDB cannot change the owner of a schema. ' + (kind === 'roles' ? 'Delete that schema first, or keep this role.' : 'It is not empty, or others start in it, so this user must stay.'));
  if (kind === 'roles') return askAccess('Delete role ' + name + ' from ' + db + '?', 'This cannot be undone. No table is deleted, but ' + (one.members.length ? count(one.members.length, 'user loses', 'users lose') + ' the rights of this role:' : 'nobody has this role now.'), one.members.length ? [listed(one.members, 20)] : [], 'Delete', () => send());
  askAccess('Delete ' + name + ' from ' + db + '?', 'This cannot be undone. No table is deleted, but all rights that ' + name + ' has or has given to others are gone. ' + (one.made.length ? 'MonetDB also deletes the users and roles that ' + name + ' created:' : 'MonetDB also deletes the users that ' + name + ' created: none.') + (one.owns.length ? ' The empty schema ' + listed(one.owns) + ' goes too.' : ''), one.made.length ? [one.made.join(', ')] : [], 'Delete', () => send({ also: one.made, schemas: one.owns }));
});
$('u-newpass').addEventListener('click', () => { $('u-pass-form').reset(); message('u-pass-err', ''); $('u-pass-title').textContent = 'New password for ' + acc.who + ' in ' + acc.db; $('u-pass').showModal(); });
$('u-pass-no').addEventListener('click', () => $('u-pass').close());
$('u-pass').addEventListener('close', () => $('u-pass-form').reset());
const samePassword = (a, b) => { if ($(a).value !== $(b).value) { const e = new Error('The two passwords differ.'); e.status = 400; throw e; } return $(a).value; };
form('u-pass-form', 'u-pass-err', async () => {
  const name = acc.who; await api('/api/access/users/password', 'POST', { database: acc.db, name, password: samePassword('u-p1', 'u-p2'), admin_password: $('u-padmin').value });
  $('u-pass').close(); message('u-err', ''); message('u-ok', 'The new password of ' + name + ' counts from now on.');
});

// --- making something new
function closeAdd() { ['u-new-users', 'u-new-roles', 'u-new-schemas'].forEach((id) => { $(id).hidden = true; $(id).reset(); message(id + '-err', ''); }); }
$('u-add').addEventListener('click', () => leave(() => {
  message('u-ok', ''); message('u-err', '');
  closeAdd(); const d = acc.data, own = () => $('u-n-schema').options[0].textContent = 'Own schema' + ($('u-n-name').value ? ', ' + $('u-n-name').value : '');
  const roles = d.roles.filter((r) => !r.protected).map((r) => r.name);
  $('u-n-schema').replaceChildren(...options([['', ''], ...d.schemas.map((s) => ['=' + s.name, s.name])])); $('u-n-name').oninput = own; own();
  $('u-n-role').replaceChildren(...options([['', 'None'], ...roles.map((r) => [r, r])]));
  $('u-s-owner').replaceChildren(...options([...roles.map((r) => [r, 'Role ' + r]), ...d.users.filter((u) => !u.protected).map((u) => [u.name, 'User ' + u.name]), ['sysadmin', 'Administrators']]));
  const f = $('u-new-' + acc.tab); f.hidden = false; f.querySelector('input').focus();
}));
document.querySelectorAll('.u-cancel').forEach((b) => b.addEventListener('click', closeAdd));
const made = async (name) => { closeAdd(); await loadAccess(name, name + ' is made.'); };
form('u-new-users', 'u-new-users-err', async () => {
  const name = $('u-n-name').value.trim(), start = $('u-n-schema').value;
  await api('/api/access/users', 'POST', { database: acc.db, name, full: $('u-n-full').value.trim(), start_schema: start ? start.slice(1) : null, role: $('u-n-role').value || null, password: samePassword('u-n-p1', 'u-n-p2') }); await made(name);
});
form('u-new-roles', 'u-new-roles-err', async () => { const name = $('u-r-name').value.trim(); await api('/api/access/roles', 'POST', { database: acc.db, name }); await made(name); });
form('u-new-schemas', 'u-new-schemas-err', async () => { const name = $('u-s-name').value.trim(); await api('/api/access/schemas', 'POST', { database: acc.db, name, owner: $('u-s-owner').value }); await made(name); });
function forgetAccess() { accTurn++; accStay = null; acc = null; closeAdd(); ['u-ask', 'u-pass'].forEach((id) => { if ($(id).open) $(id).close(); }); ['u-db', 'u-rows', 'u-boxes', 'u-start', 'u-schema', 'u-objects-body', 'u-owner', 'u-about', 'u-who', 'u-ask-list', 'u-n-schema', 'u-n-role', 'u-s-owner'].forEach((id) => $(id).replaceChildren()); $('u-wait').hidden = true; showAccess(); }

// The order in which the two scripts load: app.js first. It calls these
api('/api/me').then(start, (e) => { if (e.status !== 401) showSignIn('The portal service is not answering.'); });
