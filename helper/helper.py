"""The only part of the portal with administrator rights in MonetDB.

The portal can ask it for the few things in ACTIONS, and for nothing else. It never takes SQL
from the portal, has no action that reads or changes what is in your tables, and hides passwords in query texts.
It runs under its own Linux account, so the portal cannot read its password or change its code.
"""
import collections
import contextlib
import datetime as dt
import hashlib
import json
import logging
import os
import pwd
import re
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time

import pymonetdb

import access
import server_log
import tracing
from access import LOGIN, Refused

log = logging.getLogger("webadmin.helper")

SOCKET = os.environ.get("WEBADMIN_HELPER_SOCKET", "/run/monetdb-webadmin/helper.sock")
CREDENTIALS = os.environ.get("WEBADMIN_HELPER_CREDENTIALS", "/etc/monetdb-webadmin/helper")
PORTAL_ACCOUNT = os.environ.get("WEBADMIN_PORTAL_ACCOUNT", "webadmin")
PORTAL_DATABASE = "webadmin"                  # its queries hold password hashes, so nobody sees them
FIRST = "monetdb"                              # the administrator of a new database, and also its password
DBFARM = os.environ.get("WEBADMIN_DBFARM", "/var/monetdb5/dbfarm")
LONGEST_TEXT = 10000                         # characters kept of a query in the history
EMPTY_AT = 2000                               # rows in MonetDB's query log before it is emptied
KEEP_SECONDS = 2                              # several viewers share one answer
LOOK_SECONDS = 1                              # MonetDB remembers only the last 64 queries or so, and only open sessions
READ_SECONDS = 5                              # between readings of the query log
REMEMBER_SECONDS = 3                          # a session that has just closed may still have ended queries
SHOW_RECENT = 50                              # ended queries kept for the screen, so our own do not push them out
AGAIN_SECONDS = 20                            # wait after a problem, for example during maintenance mode
FORGET_SECONDS = 300                          # stop reading when the portal no longer asks
WAIT_SECONDS = 1                              # for an error message to appear in the server log
LONGEST_MESSAGE = 1000
MOST_READY = 50000                            # ended queries waiting for the portal, per database

# MonetDB lists the storage of keys as if they were columns. Those are counted as indexes
_VALUES = "CASE WHEN c.id IS NULL THEN 0 ELSE coalesce(st.columnsize, 0) END"
_TEXTS = "CASE WHEN c.id IS NULL THEN 0 ELSE coalesce(st.heapsize, 0) END"
_INDEXES = ('coalesce(st.hashes, 0) + coalesce(st."imprints", 0) + coalesce(st.orderidx, 0)'
            " + CASE WHEN c.id IS NULL THEN coalesce(st.columnsize, 0) + coalesce(st.heapsize, 0) ELSE 0 END")
_NAMES = (' JOIN sys.schemas AS s ON s.name = st."schema" JOIN sys.tables AS t ON t.schema_id = s.id AND t.name = st."table"'
          ' LEFT JOIN sys.columns AS c ON c.table_id = t.id AND c.name = st."column"')

# Every statement the helper can run. tests/test_helper.py checks that this list does not grow unnoticed.
SQL = {
    "role": "SET ROLE sysadmin",
    "plan": "SET optimizer = 'minimal_pipe'",                   # a plan without the step that logs, so our own queries stay out
    # Recent queries with the session that ran them, in one statement because MonetDB's list of queries is short
    "recent": "SELECT q.tag, q.sessionid, q.username, q.started, q.status, q.query, q.finished,"
              " s.login, s.peer, s.hostname, s.application"
              " FROM sys.queue('ALL') AS q LEFT JOIN sys.sessions AS s ON q.sessionid = s.sessionid AND q.username = s.username",
    "queue": "SELECT tag, sessionid, username, started, status, query, finished, maxworkers, footprint"
             " FROM sys.queue('ALL')",
    "sessions": "SELECT sessionid, username, login, idle, sessiontimeout, querytimeout, workerlimit, memorylimit,"
                " hostname, application, client, peer FROM sys.sessions",
    "pause": "CALL sys.pause(%s, %s)",
    "resume": "CALL sys.resume(%s, %s)",
    "stop": "CALL sys.stop(%s, %s)",
    # MonetDB's own log of finished queries. It holds texts and times, no table data.
    "log_on": "CALL sys.querylog_enable(%s)",
    "log_off": "CALL sys.querylog_disable()",
    "log_empty": "CALL sys.querylog_empty()",
    "log_texts": "SELECT id, owner, defined, query, pipe, optimize FROM sys.querylog_catalog",
    "log_calls": "SELECT id, \"start\", \"stop\", tuples, run, ship, cpu, io FROM sys.querylog_calls",
    # Names, row counts and sizes of tables that are not MonetDB's own, and of the columns of one table. No table data
    "sizes": f'SELECT st."schema", st."table", max(st."count"), sum({_VALUES}), sum({_TEXTS}), sum({_INDEXES})'
             f' FROM sys."storage" AS st{_NAMES} GROUP BY st."schema", st."table"',
    "columns": 'SELECT st."column", st."type", c.type_digits, c.type_scale, st."mode", st.location, st."count", st.typewidth, st.columnsize,'
               ' st.heapsize, st.hashes, st.phash, st."imprints", st.sorted, st.revsorted, st."unique", st.orderidx'
               f' FROM sys."storage"(%s, %s) AS st{_NAMES} WHERE t."system" = FALSE',
    # Rows that are deleted but still there. sys."storage" counts them as rows
    "deleted": 'SELECT t.name, max(d."deletes") FROM sys.deltas(%s) AS d JOIN sys.columns AS c ON c.id = d.id'
               ' JOIN sys.tables AS t ON t.id = c.table_id WHERE t."system" = FALSE GROUP BY t.name',
    # Table maintenance. Neither changes what is in a table, and neither returns anything of it
    "analyze": 'CALL sys."analyze"(%s, %s)',                     # MonetDB studies the values, to choose better plans
    "vacuum": 'CALL sys."vacuum"(%s, %s)',                       # MonetDB writes the text columns again, without old texts
    "kept": 'SELECT st.columnsize, st.heapsize, c."storage"'
            f' FROM sys."storage"(%s, %s) AS st{_NAMES} WHERE t."system" = FALSE AND c.id IS NOT NULL',
    # Only for a new database, signed in as its administrator. Passwords go in as a hash, so they are in no list or log
    "first_password": "ALTER USER SET ENCRYPTED PASSWORD %s USING OLD PASSWORD %s",
    "add_login": 'CREATE USER "webadmin_helper" WITH ENCRYPTED PASSWORD %s NAME \'Web Admin helper\' SCHEMA "sys"',
    "add_rights": 'GRANT "sysadmin" TO "webadmin_helper"',
    "about": "SELECT name, value FROM sys.environment WHERE name IN ('monet_version', 'monet_release', 'revision', 'gdk_mem_maxsize', 'max_clients', 'gdk_nr_threads')",
    **access.SQL,                             # users, roles, schemas and rights
    **tracing.SQL,                            # detailed logging
}
STATUS_COMMAND = ["monetdb", "status", "-l"]
# Every command for a whole database. Its name always comes last: without a name, some of these change all databases
MONETDB = {"create": ["monetdb", "create"], "start": ["monetdb", "start"], "stop": ["monetdb", "stop"], "lock": ["monetdb", "lock"], "release": ["monetdb", "release"],
           "set": ["monetdb", "set"], "inherit": ["monetdb", "inherit"], "get": ["monetdb", "get", "all"],
           "kill": ["monetdb", "kill"], "destroy": ["monetdb", "destroy", "-f"],
           "snapshot": ["monetdb", "snapshot", "create"], "snapshots": ["monetdb", "snapshot", "list"]}
# What an Admin can do with one click, and the text when it makes no sense now
DATABASE_ACTIONS = {"start": "This database is already running.", "stop": "This database is not running.",
                    "kill": "This database is not running.",
                    "lock": "This database is already in maintenance mode.", "release": "This database is not in maintenance mode."}
MEMORY, CORES = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"), os.cpu_count() or 1
# The settings an Admin can change, with the lowest and highest value. None: yes or no
SETTINGS = {"memmaxsize": (1024 ** 3, MEMORY), "nclients": (10, 2000), "nthreads": (1, 4 * CORES), "ncopyintothreads": (1, 4 * CORES),
            "idletimeout": (0, 7 * 86400), "readonly": None}
WRONG_SECONDS = 2                             # after a wrong password of the administrator
LONG_SECONDS = 4 * 3600                       # a snapshot of a large database, deleting it, and maintenance of a large table
COMMAND_SECONDS = 180                         # stopping can take a minute, and starting longer after a crash
LOG_COMMAND = ["monetdbd", "get", "logfile", DBFARM]            # where MonetDB writes its server log
SERVER_COMMAND = ["monetdbd", "get", "all", DBFARM]             # settings of the whole server, read only
# What the portal may see of them. The passphrase is not in this list: only whether there is one
SERVER_SETTINGS = ("listenaddr", "port", "control", "discovery", "exittimeout", "keepalive", "dbfarm", "snapshotdir",
                   "snapshotcompression", "logfile", "loglevel")
DATABASE_NAME = re.compile(r"[A-Za-z0-9_-]{1,255}")
NEW_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
SECRET = re.compile(r"passw|passphrase|secret|token|credential|api_?key", re.I)


# An error in the server log: time, database, connection, message
ERROR_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ERR ([^\s\[]+)\[\d+\]: (?:message repeated \d+ times: )?"
                        r"#([^:]+): createExceptionInternal: ERROR: (.*)")
EXCEPTION = re.compile(r"(?:\w+Exception|Deprecated operation):[^:]*:(?:[0-9A-Z]{5}!)?(.*)")


def hide_secrets(query):
    """A statement that seems to hold a secret is cut off at its first quoted value."""
    if query and SECRET.search(query) and "'" in query:
        return query[:query.index("'")] + "'*** (hidden, may contain a password)"
    return query


def number(oid):
    """MonetDB gives the numbers in its query log as text, such as 315@0."""
    return int(str(oid).split("@")[0])


def address(peer):
    """MonetDB writes [192.0.2.7]:41640, or <UNIX SOCKET> for a connection on the server itself."""
    if not peer:
        return None
    found = re.fullmatch(r"\[(?:::ffff:)?([^\]]+)\]:\w*", peer)
    return found[1] if found else "Local socket" if "SOCKET" in peer else peer[:255]


def iso(t):
    return t.isoformat() + "Z" if t else None


class ErrorLog:
    """Follows MonetDB's server log. It keeps only error messages, and only of databases that were asked for."""
    START = 256 * 1024                        # how far back it looks at first
    AGAIN = 60                                # seconds before it tries again after a problem
    LOOK = 600                                # seconds before it asks MonetDB again where the log is

    def __init__(self):
        self.guard = threading.Lock()
        self.errors = {}                      # per database: (time in UTC, connection, message)
        self.path = self.file = self.problem = None
        self.rest, self.looked_at, self.failed_at = b"", 0, None

    @staticmethod
    def where():
        r = subprocess.run(LOG_COMMAND, capture_output=True, text=True, timeout=10, cwd="/")
        found = re.search(r"^logfile\s+(/.+)$", r.stdout, re.M)
        if not found:
            raise OSError((r.stderr.strip() or "MonetDB does not say where its log is")[:300])
        return found[1].strip()

    def read(self, name):
        """The errors of this database, oldest first, or None if the log cannot be read."""
        with self.guard:
            self.errors.setdefault(name, collections.deque(maxlen=2000))
            if self.failed_at is not None and time.monotonic() - self.failed_at < self.AGAIN:
                return None
            try:
                self.catch_up()
            except (OSError, subprocess.SubprocessError) as e:
                if str(e) != self.problem:
                    log.warning("cannot read MonetDB's server log, so error messages are missing: %s", e)
                self.problem, self.failed_at = str(e), time.monotonic()
                self.close()
                return None
            self.problem = self.failed_at = None
            return list(self.errors[name])

    def close(self):
        if self.file:
            self.file.close()
        self.file, self.rest = None, b""

    def open(self, start):
        self.close()
        self.file = open(self.path, "rb")
        if start:
            self.file.seek(start)
            self.file.readline()              # most likely half a line

    def catch_up(self):
        if self.file is None or time.monotonic() - self.looked_at > self.LOOK:
            path, self.looked_at = self.where(), time.monotonic()
            if self.file is None:
                self.path = path
                self.open(max(0, os.path.getsize(path) - self.START))
            elif path != self.path:           # the log was moved
                self.take()
                self.path = path
                self.open(0)
        self.take()
        now, mine = os.stat(self.path), os.fstat(self.file.fileno())
        if (now.st_dev, now.st_ino) != (mine.st_dev, mine.st_ino) or now.st_size < self.file.tell():
            self.open(0)                      # a new file, for example made by logrotate
            self.take()

    def take(self):
        *lines, self.rest = (self.rest + self.file.read()).split(b"\n")
        for line in lines:
            found = ERROR_LINE.match(line.decode(errors="replace"))
            if not found or found[2] not in self.errors:
                continue
            errors, text = self.errors[found[2]], EXCEPTION.match(found[4])
            when = dt.datetime.fromtimestamp(time.mktime(time.strptime(found[1], "%Y-%m-%d %H:%M:%S")), dt.timezone.utc)
            when = when.replace(tzinfo=None)
            if text:
                errors.append((when, found[3], text[1].strip()))
            elif errors and errors[-1][1] == found[3]:           # the next line of the same message
                errors[-1] = (*errors[-1][:2], errors[-1][2] + " " + found[4].strip())


error_log = ErrorLog()


def own_password():
    with open(CREDENTIALS) as f:
        return f.read().strip()


def hashed(password):
    """What MonetDB itself makes of a password before it stores it."""
    return hashlib.sha512(password.encode()).hexdigest()


class Databases:
    """One connection per database, made when needed."""

    def __init__(self):
        self.guard, self.locks, self.connections, self.answers = threading.Lock(), {}, {}, {}
        self.logs = {}                        # per database: what is known of its query log
        self.busy = set()                     # databases that are being started, stopped, locked or released

    @staticmethod
    def status():
        r = subprocess.run(STATUS_COMMAND, capture_output=True, text=True, timeout=10, cwd="/")
        if r.returncode:
            raise Refused("failed", (r.stderr.strip() or "monetdb status failed")[:500])
        return r.stdout

    def state(self, name):
        """Returns the state of a database that exists, and whether it is in maintenance mode."""
        if not isinstance(name, str) or not DATABASE_NAME.fullmatch(name) or name.startswith("-"):
            raise Refused("unknown", "There is no such database.")
        found = re.search(rf"^{re.escape(name)}:\n((?:[ \t].*(?:\n|$))*)", self.status(), re.M)
        if not found:
            raise Refused("unknown", "There is no such database.")
        state = re.search(r"^[ \t]+state: (\w+)", found[1], re.M)
        return state[1] if state else "unknown", bool(re.search(r"^[ \t]+locked: yes", found[1], re.M))

    def check(self, name):
        if name == PORTAL_DATABASE:
            raise Refused("protected", "This is the portal's own database. Its queries are not shown.")
        state, _ = self.state(name)
        if name in self.busy:
            raise Refused("busy", "This database is being started, stopped or changed. Try again in a moment.")
        if state != "running":                 # connecting would start it
            raise Refused("stopped", "This database is not running.")

    def lock(self, name):
        with self.guard:
            return self.locks.setdefault(name, threading.Lock())

    @staticmethod
    def sign_in(name, user, password):
        return pymonetdb.connect(name, hostname="localhost", port=50000, username=user, password=password,
                                 autocommit=True, connect_timeout=10)

    def _connect(self, name):
        try:
            conn = self.sign_in(name, LOGIN, own_password())
        except pymonetdb.Error as e:
            if "invalid credentials" in str(e).lower():
                raise Refused("not_set_up", "Monitoring is not set up for this database.") from None
            if "maintenance" in str(e).lower():
                raise Refused("maintenance", "This database is in maintenance mode, and then only MonetDB's administrator"
                                             " can sign in. So its queries and sessions cannot be shown.") from None
            raise
        conn.settimeout(15)
        try:
            for key in ("role", "plan"):
                conn.cursor().execute(SQL[key])
        except pymonetdb.Error:
            conn.close()
            raise Refused("not_set_up", "Monitoring is not set up for this database.") from None
        return conn

    def run(self, name, *steps, again=True):
        """Runs statements from SQL by their name. The caller holds the lock of this database."""
        for attempt in (1, 2):
            fresh = name not in self.connections
            try:
                if fresh:
                    self.check(name)          # once more, because it may have been stopped a moment ago
                    self.connections[name] = self._connect(name)
                conn = self.connections[name]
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
                if fresh or attempt == 2 or not again or any(k in ("pause", "resume", "stop", "log_empty") for k, *_ in steps):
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
        _, recent, calls, texts = self.run(name, ("log_on", 0), ("recent",), ("log_calls",), ("log_texts",))
        if known.connection is not self.connections[name]:       # perhaps restarted, and then its numbers start again
            known.start_again(self.connections[name], recent)
        known.add(recent, texts, calls, error_log.read(name))
        if max(len(texts), len(calls)) >= EMPTY_AT:
            # Read once more just before emptying, so that hardly anything can end in between
            recent, calls, texts, _, after = self.run(
                name, ("recent",), ("log_calls",), ("log_texts",), ("log_empty",), ("recent",))
            known.add(recent, texts, calls, error_log.read(name))
            known.emptied(after)
        known.read_at = time.monotonic()
        return known

    def look(self, name, known):
        """A light look at recent queries and their sessions, between two readings of the log."""
        with self.lock(name):
            conn = self.connections.get(name)
            if conn is not None and conn is known.connection:    # never connect here: that could start a database
                known.look(self.run(name, ("recent",), again=False)[0])

    def keep_reading(self):
        """Follows the databases the portal asked for lately, until the program ends."""
        while True:
            time.sleep(LOOK_SECONDS)
            for name, known in list(self.logs.items()):
                if time.monotonic() - known.asked_at > FORGET_SECONDS:
                    continue
                if time.monotonic() < known.again_at:
                    continue
                try:
                    if time.monotonic() - known.read_at < READ_SECONDS:
                        self.look(name, known)
                        continue
                    self.check(name)
                    with self.lock(name):
                        if self.logs.get(name) is known:         # not switched off meanwhile
                            self.read_log(name)
                except Refused:               # the portal hears about it when it asks
                    known.again_at = time.monotonic() + AGAIN_SECONDS
                except Exception:
                    log.exception("%s: reading the query log failed", name)


class QueryLog:
    """What is known of the query log of one database.

    MonetDB notes the text of a query when it starts, and its times only when it ends well. Its queue tells which
    queries have ended. So a query that has ended, with a text but without times, has failed or was stopped.
    Some statements, such as CREATE and DROP, are never logged. Of those it is only known that they have ended.
    """

    def __init__(self):
        self.ready = collections.deque(maxlen=MOST_READY)
        self.asked_at = self.read_at = time.monotonic()
        self.again_at = 0                     # after a problem: wait until then
        self.start_again(None, [])

    def start_again(self, connection, recent):
        self.connection, self.seen = connection, 0
        self.texts = {}                       # by query number, from the log
        self.asked = {}                       # query number: (user, start, text), from the queue
        self.where = {}                       # query number: (session, when it signed in, (address, host, application))
        self.clients = {}                     # session: (user, when it signed in, those three, when seen last)
        self.active = {}                      # query number: (start, status)
        self.ended = {}                       # query number: (start, end, status), result not known yet
        self.unsure = set()                   # ended while the log was emptied
        self.recent = collections.OrderedDict()                 # the last ended queries, for the screen
        # Numbers of queries whose result is known. What ended before now may have run while the log left out fast
        # queries, or was off. Then missing times do not mean that it failed.
        self.done = {row[0] for row in recent if row[6] is not None}
        self.waiting = []                     # ended well, but not seen in the queue yet
        self.failed = []                      # (since when, query): waiting a moment for its error message
        self.log_names = {}                   # (session, when it signed in): its name in the server log
        self.failures = collections.deque(maxlen=500)            # (second, (session, sign-in)) of recent failures

    def look(self, recent):
        """Takes in MonetDB's list of recent queries."""
        now, listed = time.monotonic(), set()
        for tag, session, user, started, status, query, finished, login, peer, host, application in recent:
            listed.add(tag)
            if user == LOGIN:
                continue
            if login and login <= started:    # a session number is used again after a sign-out
                self.clients[session] = (user, login, (address(peer), host, application), now)
            if tag not in self.where:
                client = self.clients.get(session)
                if client and client[0] == user and client[1] <= started and now - client[3] <= REMEMBER_SECONDS:
                    self.where[tag] = (session, client[1], client[2])
                else:
                    self.where[tag] = (session, None, (None, None, None))
                self.asked[tag] = (user, started, (hide_secrets(query) or "")[:LONGEST_TEXT])
            if finished is None:
                self.active[tag] = (started, status)
                continue
            self.active.pop(tag, None)
            if tag not in self.done:
                self.ended[tag] = (started, finished, status)
            if tag not in self.recent:
                self.recent[tag] = {"tag": tag, "session": session, "user": user, "started": started, "status": status,
                                    "query": self.asked.get(tag, (0, 0, ""))[2], "finished": finished, "workers": None, "memory_mb": None}
                while len(self.recent) > SHOW_RECENT:
                    self.recent.popitem(last=False)
        for tag, (started, status) in list(self.active.items()):
            if tag not in listed:             # it ended, and MonetDB has forgotten it already
                del self.active[tag]
                if tag not in self.done:
                    self.ended[tag] = (started, None, "aborted" if status == "stopping" else status)

    def add(self, recent, texts, calls, errors=None):
        """errors: what the server log says, or None if it cannot be read."""
        self.messages = errors is not None
        self.look(recent)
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
            if i in self.texts or i in self.asked:
                call = (i, start, stop, run, ship, tuples, cpu, io, None)
                if i in self.where:
                    self.give(*call)
                else:                         # it started after the queue was read, so look once more next time
                    self.waiting.append(call)

        self.explain(errors)
        for tag, (started, finished, status) in self.ended.items():
            if tag not in self.done:
                run = int((finished - started).total_seconds() * 1000000) if finished else None
                logged = tag in self.texts
                outcome = "stopped" if status == "aborted" else "failed" if logged and tag not in self.unsure else "ended"
                self.give(tag, self.texts[tag][1] if logged else started, finished, run, 0, None, None, None, outcome)
                self.done.add(tag)
        self.ended.clear()
        self.unsure.clear()
        for kept in (self.texts, self.where, self.asked):
            for old in sorted(kept.keys() - self.active.keys())[:-10000]:
                del kept[old]
        if len(self.done) > 20000:
            self.done = set(sorted(self.done)[-10000:])

    def explain(self, errors):
        """Adds the error message to queries that failed a moment ago."""
        still = []
        for since, q, finished, who in self.failed:
            if errors is not None and time.monotonic() - since < WAIT_SECONDS:
                still.append((since, q, finished, who))          # MonetDB may still be writing it
                continue
            if errors and finished:
                message = self.find_message(errors, finished, who)
                q["error"] = hide_secrets(message)[:LONGEST_MESSAGE] if message else None
            self.ready.append(q)
        self.failed = still

    def find_message(self, errors, finished, who):
        """The log has whole seconds and a name per connection, but no session. So look for errors of that moment,
        and remember which name belongs to which session as soon as there is no doubt."""
        near = [e for e in errors if abs((e[0] - finished).total_seconds()) <= 1 and "received stop signal" not in e[2]]
        mine = self.log_names.get(who)
        others = {name for session, name in self.log_names.items() if session != who}
        if mine:
            near = [e for e in near if e[1] == mine] or [e for e in near if not e[1].startswith("client")]
        else:
            near = [e for e in near if e[1] not in others]
        names = {e[1] for e in near}
        if len(names) == 1:
            closest = min(abs((e[0] - finished).total_seconds()) for e in near)
            near = [e for e in near if abs((e[0] - finished).total_seconds()) == closest]
            alone = not any(other != who and abs((at - finished).total_seconds()) <= 2 for at, other in self.failures)
            if not mine and alone and None not in who and near[0][1].startswith("client"):
                self.log_names[who] = near[0][1]
        messages = list(dict.fromkeys(e[2] for e in near))
        if len(messages) > 1:
            return "One of these: " + " | ".join(messages[:5])
        if messages:
            return messages[0]
        # MonetDB leaves out a line that repeats the one before
        before = [e for e in errors if e[0] <= finished]
        return before[-1][2] if mine and before and before[-1][1] == mine else None

    def give(self, i, start, stop, run, ship, tuples, cpu, io, outcome):
        if i in self.texts:
            owner, _, query, pipe, optimize = self.texts[i]
        else:
            (owner, _, query), pipe, optimize = self.asked[i], None, None
        session, login, (peer, host, application) = self.where.get(i, (None, None, (None, None, None)))
        q = {"id": i, "user": owner, "session": session, "login": iso(login), "query": query, "pipe": pipe,
             "optimize_us": optimize, "started": iso(start), "stopped": iso(stop), "tuples": tuples,
             "run_us": run, "ship_us": ship, "cpu": cpu, "io": io, "outcome": outcome, "error": None,
             "address": peer, "host": host, "application": application}
        if outcome == "failed" and self.messages:
            self.failures.append((stop or start, (session, login)))
            self.failed.append((time.monotonic(), q, stop, (session, login)))
        else:
            self.ready.append(q)

    def emptied(self, recent):
        """A query that ended just before the log was emptied left no times, which does not mean that it failed."""
        self.seen = 0
        self.look(recent)
        self.unsure = set(self.ended)

    def take(self, minimum_ms):
        """Hands over what is ready. What did not simply finish counts however short it was."""
        self.asked_at = time.monotonic()
        found = [q for q in self.ready if q["outcome"] or q["run_us"] + q["ship_us"] >= minimum_ms * 1000]
        self.ready.clear()
        return found


databases = Databases()
traces = tracing.Tracing(databases, os.environ.get("WEBADMIN_DATA_DIR", DBFARM))


def do_status(_):
    return {"text": databases.status()}


def do_server(_):
    try:
        r = subprocess.run(SERVER_COMMAND, capture_output=True, text=True, timeout=10, cwd="/")
    except (OSError, subprocess.SubprocessError):
        raise Refused("failed", "MonetDB does not give its settings.") from None
    found = dict(line.split(None, 1) for line in r.stdout.splitlines()[1:] if len(line.split(None, 1)) == 2)
    if r.returncode or "port" not in found:
        log.warning("cannot read the server settings: %s", r.stderr.strip()[:300])
        raise Refused("failed", "MonetDB does not give its settings.")
    found = {key: value.strip() for key, value in found.items()}
    # Not its version: MonetDB finds that only when it can write in the database farm, and this service cannot write anywhere
    return {"passphrase": found.get("passphrase", "<unset>") != "<unset>",
            "settings": {key: None if found.get(key) in (None, "<unset>") else found[key] for key in SERVER_SETTINGS}}


@contextlib.contextmanager
def asking(name, seconds=180):
    """Gives ask(key, values, names). Over a connection of its own, so that a slow answer does not keep the others waiting."""
    with databases.lock(name):
        databases.check(name)
        conn = databases._connect(name)

    def ask(key, *args, **names):
        cur = conn.cursor()
        cur.arraysize = 10000
        cur.execute(access.named(SQL[key], names, args), args or None)
        return cur.fetchall() if cur.description else None
    try:
        conn.settimeout(seconds)
        yield ask
    except (pymonetdb.Error, OSError) as e:
        log.warning("%s: %s", name, e)
        if "conflict" in str(e).lower():
            raise Refused("busy", "Someone else was changing the same thing. Nothing was changed. Try again.") from None
        raise Refused("failed", "MonetDB did not accept this: " + str(e).strip()[:300]) from None
    finally:
        try:
            conn.close()
        except Exception:                     # it was broken already
            pass


def do_storage(request):
    """[schema, table, rows, deleted rows, bytes of values, of texts, of indexes] of every table."""
    with asking(request.get("database")) as ask:
        found = ask("sizes")
        deleted = {(schema, table): int(n or 0) for schema in sorted({row[0] for row in found}) for table, n in ask("deleted", schema)}
    out = []
    for schema, table, rows, *sizes in found:
        gone = deleted.get((schema, table), 0)
        out.append([schema, table, max(0, int(rows or 0) - gone), gone, *(int(n or 0) for n in sizes)])
    return {"tables": out}


def column_type(kind, digits, scale):
    if kind == "decimal":
        return f"decimal({digits},{scale})"
    return f"{kind}({digits})" if kind in ("varchar", "char", "blob") and digits else kind


def chosen_table(request):
    names = request.get("schema"), request.get("table")
    if not all(isinstance(x, str) and 0 < len(x) <= 1024 for x in names):
        raise Refused("invalid", "The request is not complete.")
    return names


def do_columns(request):
    schema, table = chosen_table(request)
    with asking(request.get("database")) as ask:
        rows = ask("columns", schema, table)
    names = ("mode", "location", "count", "typewidth", "columnsize", "heapsize", "hashes", "phash", "imprints", "sorted", "revsorted", "unique", "orderidx")
    # Without digits it is not a column but a key
    return {"columns": [{"name": name, "key": digits is None, "type": kind if digits is None else column_type(kind, digits, scale), **dict(zip(names, rest))}
                        for name, kind, digits, scale, *rest in rows]}


def do_activity(request):
    name = request.get("database")
    databases.check(name)
    with databases.lock(name):
        kept = databases.answers.get(name)
        if kept and time.monotonic() - kept[0] < KEEP_SECONDS:
            return kept[1]
        queries = [{**q, "query": hide_secrets(q["query"]), "started": iso(q["started"]), "finished": iso(q["finished"])}
                   for q in databases.queue(name)]
        known, listed = databases.logs.get(name), {q["tag"] for q in queries}
        queries += [{**q, "started": iso(q["started"]), "finished": iso(q["finished"])}
                    for q in (known.recent.values() if known else ()) if q["tag"] not in listed]
        keys = ("session", "user", "login", "idle", "session_timeout", "query_timeout", "worker_limit",
                "memory_limit_mb", "host", "application", "client", "address")
        sessions = [dict(zip(keys, r)) for r in databases.run(name, ("sessions",))[0]]
        sessions = [{**s, "login": iso(s["login"]), "idle": iso(s["idle"]), "address": address(s["address"])} for s in sessions if s["user"] != LOGIN]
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


def monetdb(action, *words):
    """Runs one of the commands above. The last word is the name of the database."""
    if action not in ("get", "snapshots"):
        log.info("%s: %s", words[-1], " ".join([action, *words[:-1]]))
    try:
        r = subprocess.run([*MONETDB[action], *words], capture_output=True, text=True, cwd="/",
                           timeout=LONG_SECONDS if action in ("snapshot", "destroy") else COMMAND_SECONDS)
    except subprocess.TimeoutExpired:
        raise Refused("slow", "MonetDB is still busy with this. Look at the state in a moment.") from None
    if r.returncode:
        reason = (r.stderr.strip() or r.stdout.strip() or "MonetDB did not say why.")[:500]
        log.warning("%s: %s failed: %s", words[-1], action, reason)
        raise Refused("failed", reason)
    return r.stdout


@contextlib.contextmanager
def changing(name, new=False):
    """Only one change at a time. Gives the state before the change, and whether maintenance mode is on."""
    if name == PORTAL_DATABASE:
        raise Refused("protected", "This is the portal's own database. The portal cannot work without it.")
    with databases.guard:
        if new:
            before = None
            others = re.findall(r"^(\S+):$", databases.status(), re.M)
            if name.lower() in (other.lower() for other in others):
                raise Refused("gone", "There is a database with this name already.")
        else:
            before = databases.state(name)
        if name in databases.busy:
            raise Refused("busy", "This database is being started, stopped or changed. Try again in a moment.")
        databases.busy.add(name)
    try:
        yield before
    finally:
        databases.answers.pop(name, None)
        databases.busy.discard(name)
        if name in databases.logs:
            databases.logs[name].again_at = 0


def stop(name, action="stop"):
    with databases.lock(name):                # our own connection must not start it again
        conn = databases.connections.pop(name, None)
        try:
            if conn:
                conn.close()
        except Exception:                     # it was broken already
            pass
    monetdb(action, name)
    for _ in range(20 if action == "kill" else 0):               # MonetDB does not wait until it has ended
        if databases.state(name)[0] != "running":
            break
        time.sleep(0.5)


def check_password(name, state):
    """A database may not be opened to everyone while its administrator still has the password that everybody knows."""
    if state != "running":
        raise Refused("stopped", "Start this database first. The portal then checks that its first password was changed.")
    try:
        databases.sign_in(name, FIRST, FIRST).close()
    except (pymonetdb.Error, OSError) as e:
        if "invalid credentials" in str(e).lower():
            return
        raise Refused("failed", "It could not be checked whether the first password was changed: " + str(e).strip()[:300]) from None
    raise Refused("first_password", "MonetDB's administrator still has the password that every new database has. Change it first,"
                                    " because everyone knows it.")


def do_create(request):
    """Makes a database. It stays in maintenance mode, and its first password is replaced before anyone else can sign in."""
    name, password, settings = request.get("database"), request.get("password"), request.get("settings")
    if not isinstance(name, str) or not NEW_NAME.fullmatch(name):
        raise Refused("invalid", "Use only letters, digits, - and _ in the name, at most 63, and begin with a letter or digit.")
    if not isinstance(password, str) or not 12 <= len(password) <= 128 or not password.isprintable() or password != password.strip():
        raise Refused("invalid", "Use a password of 12 to 128 characters, without a space at the beginning or end.")
    if not isinstance(settings, dict) or not all(value is not None and valid_setting(key, value) for key, value in settings.items()):
        raise Refused("invalid", f"The memory limit can be 1 to {MEMORY / 1024 ** 3:.1f} GB on this server, and the connections 10 to 2000.")
    with changing(name, new=True):
        monetdb("create", name)               # MonetDB puts it in maintenance mode by itself
        try:
            save_settings(name, settings)
            monetdb("start", name)
            conn = databases.sign_in(name, FIRST, FIRST)
            try:
                conn.cursor().execute(SQL["first_password"], (hashed(password), hashed(FIRST)))
            finally:
                conn.close()
            conn = databases.sign_in(name, FIRST, password)      # it works, so nobody can use the first one any more
        except (Refused, pymonetdb.Error, OSError) as e:
            log.warning("%s: creating it did not finish: %s", name, e)
            try:
                stop(name)
            except Refused:                   # it does not run
                pass
            raise Refused("failed", f"The database was made, but it is not ready: {str(e).strip()[:300]} It is stopped and in maintenance"
                                    f" mode. Someone can remove it on the server with: monetdb destroy {name}") from None
        monitored = request.get("monitor") is True
        try:
            if monitored:
                conn.cursor().execute(SQL["add_login"], (hashed(own_password()),))
                conn.cursor().execute(SQL["add_rights"])
        except (pymonetdb.Error, OSError) as e:
            log.warning("%s: monitoring could not be set up: %s", name, e)
            monitored = False
        finally:
            conn.close()
        log.info("%s: created", name)
    return {"monitored": monitored, "status": databases.status()}


def change_database(action):
    def do(request):
        name = request.get("database")
        with changing(name) as (state, maintenance):
            if {"start": state == "running", "stop": state != "running", "kill": state != "running", "lock": maintenance, "release": not maintenance}[action]:
                raise Refused("gone", DATABASE_ACTIONS[action])
            if action == "release":
                check_password(name, state)
            if action in ("stop", "kill"):
                stop(name, action)
            else:
                monetdb(action, name)
            state, maintenance = databases.state(name)
        return {"state": state, "maintenance": maintenance}
    return do


def read_settings(name):
    """All settings of a database: {name: (is it set for this database, value)}"""
    found = {}
    for line in monetdb("get", name).splitlines()[1:]:
        words = line.split(None, 3)
        if len(words) == 4 and words[0] == name:
            found[words[1]] = (words[2] == "local", None if words[3] == "<unset>" else words[3].strip())
    return found


def do_settings(request):
    name = request.get("database")
    databases.state(name)                     # does it exist?
    return {"settings": [{"name": key, "own": own, "value": value} for key, (own, value) in read_settings(name).items() if key != "name"],
            "limits": SETTINGS}


def valid_setting(key, value):
    if key not in SETTINGS:
        return False
    limits = SETTINGS[key]
    return value is None or (value in ("yes", "no") if limits is None else
                             isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value) and limits[0] <= int(value) <= limits[1])


def save_settings(name, values):
    """values: {setting: value, or None for MonetDB's default}"""
    for key, value in values.items():
        if value is None:
            monetdb("inherit", key, name)
        else:
            monetdb("set", f"{key}={value}", name)


def newest_snapshot(name):
    """(time, size) of the newest snapshot, or None. MonetDB lists the newest first, as name@1."""
    found = re.search(rf"^{re.escape(name)}@1 +(\S.*?\d\d:\d\d:\d\d) +([\d.]+ \w+)", monetdb("snapshots", name), re.M)
    return (found[1], found[2]) if found else None


def do_delete(request):
    """Takes a snapshot and then deletes the database. Without a new snapshot nothing is deleted.

    MonetDB cannot take a snapshot during maintenance mode, so for a moment others can sign in.
    The database is read-only then. Otherwise a change made just after the snapshot would be lost.
    """
    name = request.get("database")
    with changing(name) as (state, maintenance):
        if request.get("typed") != name:
            raise Refused("invalid", "The name that was typed is not the name of this database.")
        if state in ("running", "starting"):
            raise Refused("running", "Stop this database first.")
        settings = {key: value for key, (own, value) in read_settings(name).items() if own}
        before = newest_snapshot(name)
        if not maintenance:
            monetdb("lock", name)
        try:
            monetdb("set", "readonly=yes", name)
            monetdb("start", name)
            check_password(name, "running")
            monetdb("release", name)
            try:
                monetdb("snapshot", name)
            finally:
                monetdb("lock", name)
            snapshot = newest_snapshot(name)
            if snapshot is None or snapshot == before or snapshot[1].startswith("0.0 "):
                raise Refused("failed", "MonetDB did not list the new snapshot.")
            stop(name)
            if databases.state(name) != ("stopped", True):
                raise Refused("failed", "The database did not stay stopped.")
        except Refused as e:
            log.warning("%s: not deleted: %s", name, e)
            try:
                if databases.state(name)[0] == "running":
                    stop(name)
                save_settings(name, {"readonly": settings.get("readonly")})
                if not maintenance:
                    monetdb("release", name)
            except Refused as again:
                raise Refused("failed", f"Nothing was deleted. {e} But the database could not be put back as it was: {again}"
                                        " Look at its state, and at its setting Read-only.") from None
            raise Refused(e.code, f"Nothing was deleted. {e}") from None
        try:
            monetdb("destroy", name)
        except Refused as e:
            raise Refused("failed", f"The snapshot of {snapshot[0]} is made, but deleting did not finish: {e}") from None
        for known in (databases.logs, databases.locks):
            known.pop(name, None)
        log.info("%s: deleted, with a snapshot of %s, %s", name, *snapshot)
    return {"snapshot": {"time": snapshot[0], "size": snapshot[1]}, "settings": settings}


def do_change_settings(request):
    """MonetDB takes settings only while a database is stopped. Maintenance mode keeps it stopped meanwhile."""
    name, new, was = request.get("database"), request.get("new"), request.get("was")
    if not isinstance(new, dict) or not isinstance(was, dict) or not new or new.keys() != was.keys():
        raise Refused("invalid", "The request is not complete.")
    for key, value in new.items():
        if not valid_setting(key, value):
            raise Refused("invalid", "One of the settings has a value that is not possible.")
    with changing(name) as (state, maintenance):
        now = {key: value if own else None for key, (own, value) in read_settings(name).items()}
        if any(now.get(key) != value for key, value in was.items()):
            raise Refused("gone", "Someone changed these settings meanwhile. Look at them again.")
        running = state == "running"
        if state == "starting":
            raise Refused("busy", "This database is starting. Try again in a moment.")
        if running and request.get("restart") is not True:
            raise Refused("running", "The database must restart to change its settings.")
        if not maintenance:
            monetdb("lock", name)
        try:
            if running:
                stop(name)
            try:
                save_settings(name, new)
                if running:
                    monetdb("start", name)
            except Refused as e:
                if e.code == "slow":
                    raise Refused("slow", "The settings are saved, but the database is still starting. Look at its state in a moment.") from None
                log.warning("%s: putting the old settings back", name)
                save_settings(name, was)
                if running and databases.state(name)[0] != "running":
                    monetdb("start", name)
                raise Refused("failed", f"MonetDB did not accept this, so the old settings are back: {e}") from None
        finally:
            if not maintenance:
                monetdb("release", name)
        state, maintenance = databases.state(name)
    return {"state": state, "maintenance": maintenance}


def do_history(request):
    name, minimum = request.get("database"), request.get("minimum_ms")
    if type(minimum) is not int or not 0 <= minimum <= 86400000:
        raise Refused("invalid", "The minimum duration is not valid.")
    databases.check(name)
    with databases.lock(name):
        known = databases.read_log(name)
        return {"queries": known.take(minimum), "messages": known.messages}


def do_history_off(request):
    name = request.get("database")
    databases.check(name)
    with databases.lock(name):
        databases.run(name, ("log_off",), ("log_empty",))
        databases.logs.pop(name, None)
    return {}


def do_texts(request):
    """Bytes of the text columns of one table. MonetDB needs up to this much more disk space while it writes them again."""
    schema, table = chosen_table(request)
    with asking(request.get("database")) as ask:
        return {"bytes": bytes_of_texts(ask("kept", schema, table))}


def bytes_of_texts(columns):
    if not columns:
        raise Refused("gone", "This table does not exist, or it is one of MonetDB's own.")
    return sum(int(values or 0) + int(heap) for values, heap, _ in columns if heap)


def maintain(action):
    def do(request):
        """One table. The names go in as values, never as a part of the statement."""
        schema, table = chosen_table(request)
        name = request.get("database")
        with asking(name, LONG_SECONDS) as ask:
            columns = ask("kept", schema, table)
            before = bytes_of_texts(columns)
            if action == "vacuum" and any(kind for *_, kind in columns):
                # For one column MonetDB refuses this, but for a whole table it does not check
                raise Refused("compressed", "This table has compressed columns. MonetDB cannot clean those up.")
            try:
                ask(action, schema, table)
            except pymonetdb.Error as e:
                if "conflict" not in str(e).lower():
                    raise
                log.info("%s: %s of %s.%s met a change by someone else", name, action, schema, table)
                raise Refused("conflict", "Someone was changing this table. Nothing was changed. Try again later.") from None
            log.info("%s: %s of %s.%s", name, action, schema, table)
            return {"freed": max(0, before - bytes_of_texts(ask("kept", schema, table))) if action == "vacuum" else None}
    return do


def do_server_log(request):
    """What MonetDB itself wrote. It is only read."""
    show, source, text, since, before = (request.get(k) for k in ("show", "source", "text", "since", "before"))
    if show not in server_log.SHOW or not (source is None or isinstance(source, str) and (not source or DATABASE_NAME.fullmatch(source))) \
            or not isinstance(text, str) or len(text) > 200 or not (before is None or type(before) is int and before >= 0):
        raise Refused("invalid", "The request is not complete.")
    try:
        since = since and dt.datetime.fromisoformat(since)
    except (TypeError, ValueError):
        raise Refused("invalid", "The request is not complete.") from None
    try:
        return server_log.read(error_log.where(), show, source, text, since, before)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("cannot read MonetDB's server log: %s", e)
        raise Refused("failed", "MonetDB's server log cannot be read. The log of the helper says why.") from None


def manage(do, *more):
    """Something from access.py, for one database."""
    def action(request):
        with asking(request.get("database"), 120) as ask:
            return do(ask, request, *more)
    return action


def do_new_password(request):
    """MonetDB lets only its administrator set the password of someone else. The portal keeps neither of the two passwords."""
    database, name, admin = request.get("database"), request.get("name"), request.get("admin")
    password = access.good_password(request.get("password"))
    if not isinstance(admin, str) or not 0 < len(admin) <= 1000:
        raise Refused("invalid", "Enter the password of MonetDB's administrator.")
    with asking(database) as ask:
        access.Everyone(ask).user(name)
    try:
        conn = databases.sign_in(database, FIRST, admin)
    except (pymonetdb.Error, OSError) as e:
        if "invalid credentials" in str(e).lower():
            time.sleep(WRONG_SECONDS)
            raise Refused("wrong", "MonetDB did not accept the administrator's password. Nothing was changed.") from None
        raise Refused("failed", "The administrator could not sign in: " + str(e).strip()[:300]) from None
    try:
        conn.settimeout(60)
        conn.cursor().execute(SQL["plan"])
        conn.cursor().execute(access.named(SQL["new_password"], {"name": name}, True), (hashed(password),))
    except (pymonetdb.Error, OSError) as e:
        log.warning("%s: a password could not be changed: %s", database, e)
        raise Refused("failed", "MonetDB did not accept this: " + str(e).strip()[:300]) from None
    finally:
        conn.close()
    log.info("%s: new password for %s", database, name)
    return {}


def do_made(request):
    """The numbers of all tables and functions in some schemas. Asked once a minute, over the open connection, to see what is new."""
    name, schemas = request.get("database"), request.get("schemas")
    if not isinstance(schemas, list) or not all(type(i) is int for i in schemas):
        raise Refused("invalid", "The request is not complete.")
    databases.check(name)
    with databases.lock(name):
        found = databases.run(name, ("all_tables",), ("all_routines",))
    return {kind: {str(s): [i for schema, i in rows if schema == s] for s in schemas} for kind, rows in zip(("tables", "functions"), found)}


def do_give_new(request):
    rule = request.get("rule")
    if not access.is_rule(rule):
        raise Refused("invalid", "The request is not complete.")
    with asking(request.get("database"), 120) as ask:
        return access.give_new(ask, rule)


def do_about(request):
    """The version of a running database, a few of its limits, and how many tables and so on it has. No names."""
    name = request.get("database")
    databases.check(name)
    with databases.lock(name):
        own, schemas, tables, routines, users = databases.run(name, ("about",), ("schemas",), ("count_tables",), ("count_routines",), ("users",))
    return {"environment": dict(own), "counts": {
        "schemas": sum(1 for *_, system in schemas if not system), "tables": sum(int(n) for _, kind, n in tables if kind != 1),
        "views": sum(int(n) for _, kind, n in tables if kind == 1), "functions": sum(int(n) for _, n in routines), "users": len(users)}}


def do_trace_on(request):
    kind, minutes, token = (request.get(k) for k in ("kind", "minutes", "token"))
    if not isinstance(kind, str) or kind not in tracing.KINDS or type(minutes) is not int or minutes not in tracing.MINUTES or not isinstance(token, str) or not 0 < len(token) <= 64:
        raise Refused("invalid", "The request is not complete.")
    traces.on(request.get("database"), kind, minutes, token)
    return {}


def do_trace_off(request):
    """Also for a database where this helper does not know of any, because it may have been restarted."""
    name = request.get("database")
    if traces.active and traces.active["database"] == name:
        traces.off("user")
    else:
        traces.reset(name)
    return {}


# Everything the portal can ask for
ACTIONS = {"status": do_status, "server": do_server, "storage": do_storage, "columns": do_columns, "texts": do_texts,
           "analyze": maintain("analyze"), "vacuum": maintain("vacuum"), "activity": do_activity,
           "pause": change_query("pause"), "resume": change_query("resume"), "stop": change_query("stop"),
           "server_log": do_server_log, "access": manage(lambda ask, _: access.overview(ask)), "access_rights": manage(access.rights),
           "access_change_rights": manage(access.change_rights), "access_made": do_made, "access_give_new": do_give_new, "access_change_roles": manage(access.change_roles),
           "access_create_user": manage(access.create_user, hashed), "access_delete_user": manage(access.delete_user), "access_new_password": do_new_password,
           "access_create_role": manage(access.create_role), "access_delete_role": manage(access.delete_role),
           "access_create_schema": manage(access.create_schema), "access_delete_schema": manage(access.delete_schema),
           "about": do_about, "trace_on": do_trace_on, "trace_off": do_trace_off, "trace_state": lambda request: traces.state(),
           "history": do_history, "history_off": do_history_off,
           **{f"database_{action}": change_database(action) for action in DATABASE_ACTIONS},
           "create": do_create, "delete": do_delete, "settings": do_settings, "change_settings": do_change_settings}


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
        line = self.rfile.readline(4 * 1024 ** 2)               # the rights on thousands of tables
        if line.endswith(b"\n"):
            self.wfile.write(json.dumps(answer(line)).encode() + b"\n")


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("pymonetdb").setLevel(logging.CRITICAL)    # what matters is logged here, and once
    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    os.umask(0o117)                           # only this account and its group
    with Server(SOCKET, Handler) as server:
        server.portal_uid = pwd.getpwnam(PORTAL_ACCOUNT).pw_uid
        threading.Thread(target=databases.keep_reading, name="query log", daemon=True).start()
        threading.Thread(target=traces.watch, name="detailed logging", daemon=True).start()
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        log.info("ready")
        try:
            server.serve_forever()
        finally:                              # nobody would end it
            with contextlib.suppress(Exception):
                traces.off("helper")


if __name__ == "__main__":
    main()
