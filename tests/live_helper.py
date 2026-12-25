"""Checks against a real MonetDB that the helper sees which session ran a query, and whether it failed or was stopped.

Uses testdb only, and reads and changes no tables. scripts/deploy.sh runs it as the helper's own account.
"""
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
x = 'cast("value" AS double)'
for step in range(60):
    x = f"sin({x})" if step % 2 else f"cos({x})"
STOPPED = f"SELECT sum({x}) AS live_stopped FROM sys.generate_series(cast(0 AS bigint), cast(6000000 AS bigint))"

h.EMPTY_AT = 10 ** 9                          # leave the rows for the helper that is running now
db = h.databases
try:
    db.read_log(DATABASE)
except h.Refused as e:
    if e.code != "not_set_up":
        sys.exit(f"The helper cannot read the query log of testdb: {e}")
    print("Monitoring is not set up for testdb, so the helper is not tried.")
    sys.exit()
other = db._connect(DATABASE)
h.LOGIN = "nobody"                            # otherwise the helper leaves out its own queries
errors = {}


def run(name, sql):
    try:
        cur = other.cursor()
        cur.execute(sql)
        cur.fetchall()
    except pymonetdb.Error as e:
        errors[name] = str(e).strip()


try:
    db.read_log(DATABASE).take(0)
    run("good", GOOD)
    run("fails", FAILS)
    slow = threading.Thread(target=run, args=("stopped", STOPPED))
    slow.start()
    while slow.is_alive():
        for q in db.queue(DATABASE):
            if q["status"] == "running" and "live_stopped" in (q["query"] or "") and "sys.queue" not in q["query"]:
                db.run(DATABASE, ("stop", q["tag"], q["user"]))
        db.read_log(DATABASE)
        slow.join(0.5)
    db.read_log(DATABASE)
    time.sleep(1)
    found = [q for q in db.read_log(DATABASE).take(0) if "live_" in q["query"]]
finally:
    db.run(DATABASE, ("log_off",))            # the running helper turns it on again if it needs it
    other.close()
got = {name: [(q["outcome"], q["session"] is not None, q["login"] is not None) for q in found if q["query"].rstrip("; \n") == sql]
       for name, sql in (("good", GOOD), ("fails", FAILS), ("stopped", STOPPED))}
want = {"good": [(None, True, True)], "fails": [("failed", True, True)], "stopped": [("stopped", True, True)]}
if got != want:
    sys.exit(f"The helper does not see what it should.\n  expected {want}\n  found    {got}\n  messages {errors}")
print("The helper sees sessions, failed queries and stopped queries.")
