"""The only part of the portal with administrator rights in MonetDB.

The portal can ask it for the few things in ACTIONS, and for nothing else. It never takes SQL
from the portal, has no action that reads or changes your tables, and hides passwords in query texts.
It runs under its own Linux account, so the portal cannot read its password or change its code.
"""
import json
import logging
import os
import pwd
import re
import socket
import socketserver
import struct
import subprocess
import threading
import time

import pymonetdb

log = logging.getLogger("webadmin.helper")

SOCKET = os.environ.get("WEBADMIN_HELPER_SOCKET", "/run/monetdb-webadmin/helper.sock")
CREDENTIALS = os.environ.get("WEBADMIN_HELPER_CREDENTIALS", "/etc/monetdb-webadmin/helper")
PORTAL_ACCOUNT = os.environ.get("WEBADMIN_PORTAL_ACCOUNT", "webadmin")
PORTAL_DATABASE = "webadmin"                  # its queries hold password hashes, so nobody sees them
LOGIN = "webadmin_helper"
LONGEST_TEXT = 10000                         # characters kept of a query in the history
EMPTY_AT = 2000                               # rows in MonetDB's query log before it is emptied
KEEP_SECONDS = 2                              # several viewers share one answer

# Every statement the helper can run. tests/test_helper.py checks that this list does not grow unnoticed.
SQL = {
    "role": "SET ROLE sysadmin",
    "queue": "SELECT tag, sessionid, username, started, status, query, finished, maxworkers, footprint"
             " FROM sys.queue('ALL')",
    "sessions": "SELECT sessionid, username, login, idle, sessiontimeout, querytimeout, workerlimit, memorylimit,"
                " hostname, application, client FROM sys.sessions",
    "pause": "CALL sys.pause(%s, %s)",
    "resume": "CALL sys.resume(%s, %s)",
    "stop": "CALL sys.stop(%s, %s)",
    # MonetDB's own log of finished queries. It holds texts and times, no table data.
    "log_on": "CALL sys.querylog_enable(%s)",
    "log_off": "CALL sys.querylog_disable()",
    "log_empty": "CALL sys.querylog_empty()",
    "log_texts": "SELECT id, owner, query, pipe, optimize FROM sys.querylog_catalog",
    "log_calls": "SELECT id, \"start\", \"stop\", tuples, run, ship, cpu, io FROM sys.querylog_calls",
}
STATUS_COMMAND = ["monetdb", "status", "-l"]
DATABASE_NAME = re.compile(r"[A-Za-z0-9_-]{1,255}")
SECRET = re.compile(r"passw|passphrase|secret|token|credential|api_?key", re.I)


class Refused(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def hide_secrets(query):
    """A statement that seems to hold a secret is cut off at its first quoted value."""
    if query and SECRET.search(query) and "'" in query:
        return query[:query.index("'")] + "'*** (hidden, may contain a password)"
    return query


def number(oid):
    """MonetDB gives the numbers in its query log as text, such as 315@0."""
    return int(str(oid).split("@")[0])


def iso(t):
    return t.isoformat() + "Z" if t else None


class Databases:
    """One connection per database, made when needed."""

    def __init__(self):
        self.guard, self.locks, self.connections, self.answers = threading.Lock(), {}, {}, {}
        self.logs = {}                        # per database: texts by id, and how many calls were handed over

    @staticmethod
    def status():
        r = subprocess.run(STATUS_COMMAND, capture_output=True, text=True, timeout=10, cwd="/")
        if r.returncode:
            raise Refused("failed", (r.stderr.strip() or "monetdb status failed")[:500])
        return r.stdout

    def check(self, name):
        if not isinstance(name, str) or not DATABASE_NAME.fullmatch(name):
            raise Refused("unknown", "There is no such database.")
        if name == PORTAL_DATABASE:
            raise Refused("protected", "This is the portal's own database. Its queries are not shown.")
        state = re.search(rf"^{re.escape(name)}:\n(?:[ \t].*\n)*?[ \t]+state: (\w+)", self.status(), re.M)
        if not state:
            raise Refused("unknown", "There is no such database.")
        if state[1] != "running":              # connecting would start it
            raise Refused("stopped", "This database is not running.")

    def lock(self, name):
        with self.guard:
            return self.locks.setdefault(name, threading.Lock())

    def _connect(self, name):
        with open(CREDENTIALS) as f:
            password = f.read().strip()
        try:
            conn = pymonetdb.connect(name, hostname="localhost", port=50000, username=LOGIN, password=password,
                                     autocommit=True, connect_timeout=10)
        except pymonetdb.Error as e:
            if "invalid credentials" in str(e).lower():
                raise Refused("not_set_up", "Monitoring is not set up for this database.") from None
            raise
        conn.settimeout(15)
        try:
            conn.cursor().execute(SQL["role"])
        except pymonetdb.Error:
            conn.close()
            raise Refused("not_set_up", "Monitoring is not set up for this database.") from None
        return conn

    def run(self, name, *steps):
        """Runs statements from SQL by their name. The caller holds the lock of this database."""
        for attempt in (1, 2):
            fresh = name not in self.connections
            try:
                conn = self.connections.get(name) or self.connections.setdefault(name, self._connect(name))
                out = []
                for key, *args in steps:
                    cur = conn.cursor()
                    cur.arraysize = 1000
                    cur.execute(SQL[key], tuple(args) or None)
                    out.append(cur.fetchall() if cur.description else None)
                return out
            except Refused:
                raise
            except Exception as e:
                broken = self.connections.pop(name, None)
                if broken:
                    try:
                        broken.close()
                    except Exception:
                        pass
                # try once more if an old connection had gone, but never repeat an action
                if fresh or attempt == 2 or any(k in ("pause", "resume", "stop", "log_empty") for k, *_ in steps):
                    log.warning("%s: %s", name, e)
                    raise Refused("failed", "MonetDB did not accept this: " + str(e).strip()[:300]) from None

    def queue(self, name):
        keys = ("tag", "session", "user", "started", "status", "query", "finished", "workers", "memory_mb")
        rows = [dict(zip(keys, r)) for r in self.run(name, ("queue",))[0]]
        return [r for r in rows if r["user"] != LOGIN]


    def new_history(self, name, minimum_ms):
        """Finished queries since the last time. The caller holds the lock of this database."""
        log_ = self.logs.setdefault(name, {"texts": {}, "seen": 0})
        # Switched on every time, because MonetDB forgets it when the database restarts
        _, texts, calls = self.run(name, ("log_on", minimum_ms), ("log_texts",), ("log_calls",))
        for oid, owner, query, pipe, optimize in texts:
            i = number(oid)
            if owner != LOGIN and query is not None:
                log_["texts"][i] = (owner, hide_secrets(query)[:LONGEST_TEXT], pipe, optimize)
        if len(calls) < log_["seen"]:         # the database was restarted, or someone emptied the log
            log_["seen"] = 0
        new, log_["seen"] = calls[log_["seen"]:], len(calls)
        if max(len(texts), len(calls)) >= EMPTY_AT:
            self.run(name, ("log_empty",))
            log_["seen"] = 0
            # A query that still runs is logged when it ends, but its text is gone by then. So keep recent texts.
            for old in sorted(log_["texts"])[:-5000]:
                del log_["texts"][old]
        found = []
        for oid, start, stop, tuples, run, ship, cpu, io in new:
            i = number(oid)
            if i in log_["texts"]:
                owner, query, pipe, optimize = log_["texts"][i]
                found.append({"id": i, "user": owner, "query": query, "pipe": pipe, "optimize_us": optimize, "started": iso(start),
                              "stopped": iso(stop), "tuples": tuples, "run_us": run, "ship_us": ship, "cpu": cpu, "io": io})
        return found


databases = Databases()


def do_status(_):
    return {"text": databases.status()}


def do_activity(request):
    name = request.get("database")
    databases.check(name)
    with databases.lock(name):
        kept = databases.answers.get(name)
        if kept and time.monotonic() - kept[0] < KEEP_SECONDS:
            return kept[1]
        queries = [{**q, "query": hide_secrets(q["query"]), "started": iso(q["started"]), "finished": iso(q["finished"])}
                   for q in databases.queue(name)]
        keys = ("session", "user", "login", "idle", "session_timeout", "query_timeout", "worker_limit",
                "memory_limit_mb", "host", "application", "client")
        sessions = [dict(zip(keys, r)) for r in databases.run(name, ("sessions",))[0]]
        sessions = [{**s, "login": iso(s["login"]), "idle": iso(s["idle"])} for s in sessions if s["user"] != LOGIN]
        answer = {"queries": queries, "sessions": sessions}
        databases.answers[name] = (time.monotonic(), answer)
        return answer


def change_query(action):
    def do(request):
        name, tag, user, started = (request.get(k) for k in ("database", "tag", "user", "started"))
        if type(tag) is not int or not isinstance(user, str) or not isinstance(started, str):
            raise Refused("invalid", "The request is not complete.")
        databases.check(name)
        with databases.lock(name):
            q = next((q for q in databases.queue(name) if q["tag"] == tag and q["user"] == user
                      and iso(q["started"]) == started), None)
            if q is None or q["status"] not in ("running", "paused"):
                raise Refused("gone", "This query has already ended.")
            databases.run(name, (action, tag, user))
            databases.answers.pop(name, None)
        log.info("%s: %s query %d of %s", name, action, tag, user)
        return {"query": hide_secrets(q["query"])}
    return do


def do_history(request):
    name, minimum = request.get("database"), request.get("minimum_ms")
    if type(minimum) is not int or not 0 <= minimum <= 86400000:
        raise Refused("invalid", "The minimum duration is not valid.")
    databases.check(name)
    with databases.lock(name):
        return {"queries": databases.new_history(name, minimum)}


def do_history_off(request):
    name = request.get("database")
    databases.check(name)
    with databases.lock(name):
        databases.run(name, ("log_off",), ("log_empty",))
        databases.logs.pop(name, None)
    return {}


# Everything the portal can ask for
ACTIONS = {"status": do_status, "activity": do_activity,
           "pause": change_query("pause"), "resume": change_query("resume"), "stop": change_query("stop"),
           "history": do_history, "history_off": do_history_off}


def answer(line):
    try:
        request = json.loads(line)
        action = ACTIONS.get(str(request.get("do"))) if isinstance(request, dict) else None
        if action is None:
            raise Refused("invalid", "The helper does not do this.")
        return {"ok": True, **action(request)}
    except Refused as e:
        return {"ok": False, "code": e.code, "error": str(e)}
    except ValueError:
        return {"ok": False, "code": "invalid", "error": "The request could not be read."}
    except Exception:
        log.exception("request failed")
        return {"ok": False, "code": "failed", "error": "The helper could not do this. Its log says why."}


class Handler(socketserver.StreamRequestHandler):
    timeout = 10

    def handle(self):
        uid = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        if uid != self.server.portal_uid:
            log.warning("refused a request from account %d", uid)
            return
        line = self.rfile.readline(65536)
        if line.endswith(b"\n"):
            self.wfile.write(json.dumps(answer(line)).encode() + b"\n")


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    os.umask(0o117)                           # only this account and its group
    with Server(SOCKET, Handler) as server:
        server.portal_uid = pwd.getpwnam(PORTAL_ACCOUNT).pw_uid
        log.info("ready")
        server.serve_forever()


if __name__ == "__main__":
    main()
