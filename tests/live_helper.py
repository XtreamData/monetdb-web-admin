"""Checks against a real MonetDB that the helper sees who ran a query, from where, and whether it failed or was stopped.

Uses testdb only. Maintenance is tried on a small table that the portal itself made there. scripts/deploy.sh runs it as the helper's own account.
"""
import json
import logging
import os
import sys
import threading
import time

import pymonetdb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "helper"))
import helper as h  # noqa: E402

DATABASE = "testdb"
GOOD = 'SELECT count(*) AS live_good FROM sys.generate_series(cast(0 AS bigint), cast(1000 AS bigint))'
FAILS = 'SELECT sum(100 / ("value" - 5)) AS live_fails FROM sys.generate_series(cast(0 AS bigint), cast(10 AS bigint))'
NOT_LOGGED = "CREATE LOCAL TEMPORARY TABLE live_ended (live_ended INT)"               # exists in this session only
x = 'cast("value" AS double)'
for step in range(60):
    x = f"sin({x})" if step % 2 else f"cos({x})"
STOPPED = f"SELECT sum({x}) AS live_stopped FROM sys.generate_series(cast(0 AS bigint), cast(6000000 AS bigint))"

logging.getLogger("pymonetdb").setLevel(logging.CRITICAL)       # some sign-ins below must fail, and that is no error
h.EMPTY_AT = 10 ** 9                          # leave the rows for the helper that is running now
db = h.databases
try:
    db.read_log(DATABASE)
except h.Refused as e:
    if e.code not in ("not_set_up", "maintenance", "stopped"):
        sys.exit(f"The helper cannot read the query log of testdb: {e}")
    print(f"The helper is not tried in testdb: {e}")
    sys.exit()

# Maintenance mode: on, new sign-ins refused, and off again. Whoever is connected stays connected.
locked = h.answer(json.dumps({"do": "database_lock", "database": DATABASE}))
try:
    if not (locked["ok"] and locked["maintenance"] and locked["state"] == "running"):
        sys.exit(f"Maintenance mode could not be turned on: {locked}")
    try:
        db._connect(DATABASE).close()
        sys.exit("The helper could still sign in during maintenance mode.")
    except h.Refused as e:
        if e.code != "maintenance":
            sys.exit(f"During maintenance mode MonetDB gave another answer than expected: {e}")
    db.read_log(DATABASE)                     # over the connection that was open already
finally:
    if locked["ok"]:
        released = h.answer(json.dumps({"do": "database_release", "database": DATABASE}))
        if not released["ok"]:
            sys.exit(f"testdb is still in maintenance mode! Run: monetdb release testdb\n  {released}")
print("The helper turns maintenance mode on and off.")

# Settings: read them, and see that a running database is left alone. Changing them needs a restart, so that is not tried here.
settings = h.answer(json.dumps({"do": "settings", "database": DATABASE}))
missing = set(h.SETTINGS) - {s["name"] for s in settings.get("settings", [])}
if missing:
    sys.exit(f"The helper cannot read these settings of testdb: {missing}\n  {settings}")
now = next(s["value"] if s["own"] else None for s in settings["settings"] if s["name"] == "nclients")
refused = h.answer(json.dumps({"do": "change_settings", "database": DATABASE, "new": {"nclients": "65"}, "was": {"nclients": now}}))
if refused.get("code") != "running":
    sys.exit(f"Settings of a running database should need a restart, but the helper answers: {refused}")
server = h.answer(json.dumps({"do": "server"}))
missing = [key for key in ("listenaddr", "port", "control", "dbfarm", "logfile") if not server.get("settings", {}).get(key)]
if missing:
    sys.exit(f"The helper cannot read these settings of the server: {missing}\n  {server}")
print("The helper reads the settings of a database and of the server.")

# The server log: it can be read
found = h.answer(json.dumps({"do": "server_log", "show": "all", "source": None, "text": "", "since": None, "before": None}))
if not found["ok"] or found["size"] and not found["entries"]:
    sys.exit(f"The helper cannot read MonetDB's server log: {str(found)[:1000]}")
print(f"The helper reads MonetDB's server log: {found['size'] / 1024 ** 2:.1f} MB.")

# Sizes: every table is there, also with its columns
tables = h.answer(json.dumps({"do": "storage", "database": DATABASE}))
if not tables["ok"] or not all(len(t) == 7 and all(isinstance(n, int) and n >= 0 for n in t[2:]) for t in tables["tables"]) or any(t[0] == "sys" for t in tables["tables"]):
    sys.exit(f"The helper cannot measure the tables of testdb: {str(tables)[:1000]}")
if tables["tables"]:
    schema, table = max(tables["tables"], key=lambda t: sum(t[4:]))[:2]
    columns = h.answer(json.dumps({"do": "columns", "database": DATABASE, "schema": schema, "table": table}))
    if not columns["ok"] or not [c for c in columns["columns"] if not c["key"] and c["columnsize"] is not None and c["location"]]:
        sys.exit(f"The helper cannot measure the columns of {schema}.{table}: {str(columns)[:1000]}")
print(f"The helper measures tables: {len(tables['tables'])} in testdb.")

other = db._connect(DATABASE)

# Maintenance: it works, the table holds the same afterwards, and MonetDB's own tables are refused
SAME = "SELECT * FROM webadmin.alert_rules ORDER BY rule_id"
cur = other.cursor()
cur.execute(SAME)
before = cur.fetchall()
for do in ("texts", "analyze", "vacuum"):
    done = h.answer(json.dumps({"do": do, "database": DATABASE, "schema": "webadmin", "table": "alert_rules"}))
    if not done["ok"] and done.get("code") != "conflict":
        sys.exit(f"The helper cannot do maintenance ({do}) in testdb: {done}")
    refused = h.answer(json.dumps({"do": do, "database": DATABASE, "schema": "sys", "table": "_tables"}))
    if refused.get("code") != "gone":
        sys.exit(f"Maintenance ({do}) of MonetDB's own tables should be refused, but the helper answers: {refused}")
cur.execute(SAME)
if not before or cur.fetchall() != before:
    sys.exit("A table in testdb is not the same after maintenance.")
print("The helper updates statistics and cleans up texts, and the table stays the same.")

other.cursor().execute("SET optimizer = 'default_pipe'")        # so that the queries of this test are logged
h.LOGIN = "nobody"                            # otherwise the helper leaves out its own queries
errors = {}


def run(name, sql):
    try:
        cur = other.cursor()
        cur.execute(sql)
        if cur.description:
            cur.fetchall()
    except pymonetdb.Error as e:
        errors[name] = str(e).strip()


def log_facts():
    """What MonetDB's log really holds. Texts are shown only for the helper's own queries."""
    texts, calls = db.run(DATABASE, ("log_texts",), ("log_calls",))
    cur = db.connections[DATABASE].cursor()
    counted = []
    for table in ("querylog_catalog", "querylog_calls"):
        cur.execute(f"SELECT count(*) FROM sys.{table}")
        counted.append(cur.fetchone()[0])
    mine = [(r[0], str(r[2]), (r[3] or "")[:70]) for r in texts if r[1] == "webadmin_helper"]
    return [f"texts: {len(texts)} read, {counted[0]} counted, {len({r[0] for r in texts})} different numbers",
            f"times: {len(calls)} read, {counted[1]} counted",
            f"first and last text: {[(r[0], r[1], str(r[2])) for r in texts[:1] + texts[-1:]]}",
            f"first and last time: {[(r[0], str(r[1])) for r in calls[:1] + calls[-1:]]}",
            f"last own texts: {mine[-6:]}",
            f"test queries: {[(r[0], r[1], r[3]) for r in texts if 'live_' in (r[3] or '') and 'querylog' not in r[3]]}"]


facts = []
try:
    facts += ["Before:"] + log_facts()
    known = db.read_log(DATABASE)
    known.take(0)
    logged = {number for number, text in known.texts.items() if text[0] == "webadmin_helper"}
    time.sleep(3)                             # errors of the test before this one are then too old to be mixed up
    run("good", GOOD)
    run("ended", NOT_LOGGED)
    run("fails", FAILS)
    slow = threading.Thread(target=run, args=("stopped", STOPPED))
    slow.start()
    while slow.is_alive():
        for q in db.queue(DATABASE):
            if q["status"] == "running" and "live_stopped" in (q["query"] or "") and "sys.queue" not in q["query"]:
                db.run(DATABASE, ("stop", q["tag"], q["user"]))
        db.look(DATABASE, known)
        slow.join(0.5)
    db.read_log(DATABASE)
    time.sleep(1)
    known = db.read_log(DATABASE)
    found = [q for q in known.take(0) if "live_" in q["query"]]
    listed = [(q["tag"], q["session"], q["status"], str(q["started"]), str(q["finished"])) for q in db.queue(DATABASE)
              if "live_" in (q["query"] or "")]
    facts += ["After:"] + log_facts() + [
        f"test queries in the list of recent queries: {listed}",
        f"kept by the helper: {len(known.texts)} texts, {known.seen} times, highest number {max(known.texts, default=None)}",
        f"handed over: {[(q['id'], q['outcome'], q['session'], q['login'], q['address'], q['host'], q['application'], q['query'][:60]) for q in found]}"]
finally:
    db.run(DATABASE, ("log_off",))            # the running helper turns it on again if it needs it
    other.close()
# MonetDB keeps query texts in lower case, so look for the name in the text
got = {name: [(q["outcome"], *(q[k] is not None for k in ("session", "login", "address", "host"))) for q in found
              if f" live_{name} " in q["query"].lower()] for name in ("good", "ended", "fails", "stopped")}
want = {name: [(outcome, True, True, True, True)] for name, outcome in
        (("good", None), ("ended", "ended"), ("fails", "failed"), ("stopped", "stopped"))}
if got != want:
    sys.exit(f"The helper does not see what it should.\n  expected {want}\n  found    {got}\n  messages {errors}\n  " + "\n  ".join(facts))
# Only this statement: a helper of an earlier version may be running now, and its queries are still logged
own = [text[2][:80] for number, text in known.texts.items() if number not in logged and "left join sys.sessions as s" in text[2].lower()]
if own:
    sys.exit(f"MonetDB still logs the helper's own queries: {own}")
if not known.messages:
    print(f"The helper cannot read MonetDB's server log, so error messages will be missing: {h.error_log.problem}")
elif not any(q["outcome"] == "failed" and q["error"] == "division by zero." for q in found):
    sys.exit("The helper does not find the error message of a failed query.\n  "
             f"found    {[(q['outcome'], q['error']) for q in found]}\n  in log   {h.error_log.read(DATABASE)[-5:]}")
else:
    print("The helper finds the message of a failed query.")
print("The helper sees sessions and their clients, failed and stopped queries, and statements that MonetDB does not log.")
