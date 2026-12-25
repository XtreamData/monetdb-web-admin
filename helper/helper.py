"""The only part of the portal with administrator rights in MonetDB.

The portal can ask it for the few things in ACTIONS, and for nothing else. It never takes SQL
from the portal, has no action that reads or changes your tables, and hides passwords in query texts.
It runs under its own Linux account, so the portal cannot read its password or change its code.
"""
import collections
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
READ_SECONDS = 5                              # MonetDB remembers the session of only the last 64 queries or so
FORGET_SECONDS = 300                          # stop reading when the portal no longer asks
MOST_READY = 50000                            # ended queries waiting for the portal, per database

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
    "log_texts": "SELECT id, owner, defined, query, pipe, optimize FROM sys.querylog_catalog",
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
        self.logs = {}                        # per database: what is known of its query log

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

    def read_log(self, name):
        """Adds the queries that ended since the last time to `ready`. The caller holds the lock of this database."""
        known = self.logs.setdefault(name, QueryLog())
        # Everything is logged and the portal's limit is applied later: otherwise a failed query looks like a fast one.
        # Switched on every time, because MonetDB forgets it when the database restarts.
        # The order matters. A query that has ended in the queue has its times already, and one with times has its text.
        _, queue, sessions, calls, texts = self.run(
            name, ("log_on", 0), ("queue",), ("sessions",), ("log_calls",), ("log_texts",))
        if known.connection is not self.connections[name]:       # perhaps restarted, and then its numbers start again
            known.start_again(self.connections[name], queue)
        known.add(queue, sessions, texts, calls)
        if max(len(texts), len(calls)) >= EMPTY_AT:
            # Read once more just before emptying, so that hardly anything can end in between
            queue, sessions, calls, texts, _, after = self.run(
                name, ("queue",), ("sessions",), ("log_calls",), ("log_texts",), ("log_empty",), ("queue",))
            known.add(queue, sessions, texts, calls)
            known.emptied(after)
        known.read_at = time.monotonic()
        return known

    def keep_reading(self):
        """Reads the logs the portal asked for lately, until the program ends."""
        while True:
            time.sleep(READ_SECONDS)
            for name, known in list(self.logs.items()):
                if time.monotonic() - known.asked_at > FORGET_SECONDS:
                    continue
                try:
                    self.check(name)
                    with self.lock(name):
                        if self.logs.get(name) is known:         # not switched off meanwhile
                            self.read_log(name)
                except Refused:
                    pass                      # the portal hears about it when it asks
                except Exception:
                    log.exception("%s: reading the query log failed", name)


class QueryLog:
    """What is known of the query log of one database.

    MonetDB notes the text of a query when it starts, and its times only when it ends well. Its queue tells which
    queries have ended. So a query that has ended, with a text but without times, has failed or was stopped.
    """

    def __init__(self):
        self.ready = collections.deque(maxlen=MOST_READY)
        self.asked_at = self.read_at = time.monotonic()
        self.start_again(None, [])

    def start_again(self, connection, queue):
        self.connection, self.seen = connection, 0
        self.texts = {}                       # by query number
        self.where = {}                       # query number: (session, when it signed in)
        self.logins = {}                      # session: when it signed in
        self.active = {}                      # query number: its last row in the queue
        # Numbers of queries whose end is known. What ended before now may have run while the log left out fast
        # queries, or was off. Then missing times do not mean that it failed.
        self.done = {row[0] for row in queue if row[6] is not None}
        self.waiting = []                     # ended well, but not seen in the queue yet

    def add(self, queue, sessions, texts, calls):
        self.logins.update((row[0], row[2]) for row in sessions)
        ended = {}
        for tag, session, user, started, status, _, finished, *_ in queue:
            if user == LOGIN:
                continue
            if tag not in self.where:         # a session number is used again after a sign-out
                login = self.logins.get(session)
                self.where[tag] = (session, login if login and login <= started else None)
            if finished is None:
                self.active[tag] = (started, status)
            else:
                ended[tag] = (started, finished, status)
        for oid, owner, defined, query, pipe, optimize in texts:
            if owner != LOGIN and query is not None:
                self.texts[number(oid)] = (owner, defined, hide_secrets(query)[:LONGEST_TEXT], pipe, optimize)

        for call in self.waiting:
            self.give(*call)
        self.waiting = []
        if len(calls) < self.seen:            # someone else emptied the log
            self.seen = 0
        new, self.seen = calls[self.seen:], len(calls)
        for oid, start, stop, tuples, run, ship, cpu, io in new:
            i = number(oid)
            self.done.add(i)
            if i in self.texts:
                call = (i, start, stop, run, ship, tuples, cpu, io, None)
                if i in self.where:
                    self.give(*call)
                else:                         # it started after the queue was read, so look once more next time
                    self.waiting.append(call)

        listed = {row[0] for row in queue}
        for tag, (started, status) in list(self.active.items()):
            if tag in ended or tag in self.done:
                del self.active[tag]
            elif tag not in listed:           # it ended, and MonetDB has forgotten it already
                del self.active[tag]
                ended[tag] = (started, None, "aborted" if status == "stopping" else status)
        for tag, (started, finished, status) in ended.items():
            if tag not in self.done and tag in self.texts:
                run = int((finished - started).total_seconds() * 1000000) if finished else None
                self.give(tag, self.texts[tag][1], finished, run, 0, None, None, None, "stopped" if status == "aborted" else "failed")
            self.done.add(tag)
        for kept in (self.texts, self.where):
            for old in sorted(kept.keys() - self.active.keys())[:-10000]:
                del kept[old]
        if len(self.done) > 20000:
            self.done = set(sorted(self.done)[-10000:])

    def give(self, i, start, stop, run, ship, tuples, cpu, io, outcome):
        owner, _, query, pipe, optimize = self.texts[i]
        session, login = self.where.get(i, (None, None))
        self.ready.append({"id": i, "user": owner, "session": session, "login": iso(login), "query": query, "pipe": pipe,
                           "optimize_us": optimize, "started": iso(start), "stopped": iso(stop), "tuples": tuples,
                           "run_us": run, "ship_us": ship, "cpu": cpu, "io": io, "outcome": outcome})

    def emptied(self, queue):
        """A query that ended just before the log was emptied left no times, which does not mean that it failed."""
        self.seen = 0
        for tag, _, _, _, _, _, finished, *_ in queue:
            if finished is not None:
                self.done.add(tag)
                self.active.pop(tag, None)

    def take(self, minimum_ms):
        """Hands over what is ready. A stopped or failed query counts however short it was."""
        self.asked_at = time.monotonic()
        found = [q for q in self.ready if q["outcome"] or q["run_us"] + q["ship_us"] >= minimum_ms * 1000]
        self.ready.clear()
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
        return {"queries": databases.read_log(name).take(minimum)}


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
        threading.Thread(target=databases.keep_reading, name="query log", daemon=True).start()
        log.info("ready")
        server.serve_forever()


if __name__ == "__main__":
    main()
