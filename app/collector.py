"""Collects readings from the host and MonetDB, and stores them in the webadmin database.

Readings are taken every SAMPLE_SECONDS and written every FLUSH_SECONDS in one
transaction. If MonetDB is down they wait in memory (up to a day) until it is back.
"""
import collections
import datetime as dt
import logging
import os
import re
import shutil
import socket
import threading
import time

import pymonetdb

from helper_client import HelperError, ask

log = logging.getLogger("webadmin.collector")

SAMPLE_SECONDS = 15
FLUSH_SECONDS = 60
MAX_WAITING = 24 * 3600 // SAMPLE_SECONDS
DBFARM = os.environ.get("WEBADMIN_DBFARM", "/var/monetdb5/dbfarm")
DATA_DIR = os.environ.get("WEBADMIN_DATA_DIR", DBFARM)      # any folder on the data disk
CRED_FILE = os.path.expanduser(
    os.environ.get("WEBADMIN_CREDENTIALS", "/etc/monetdb-webadmin/portal"))
DATABASE = os.environ.get("WEBADMIN_DATABASE", "webadmin")
SERVER_NAME = os.environ.get("WEBADMIN_SERVER_NAME", socket.gethostname())
PAGE = os.sysconf("SC_PAGE_SIZE")
TICKS = os.sysconf("SC_CLK_TCK")
CORES = os.cpu_count() or 1


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


def connect():
    login = {}
    with open(CRED_FILE) as f:
        for line in f:
            key, sep, val = line.rstrip("\n").partition("=")
            if sep:
                login[key] = val
    return pymonetdb.connect(DATABASE, hostname="localhost", port=50000,
                             username=login["user"], password=login["password"],
                             connect_timeout=10)


# --- host ------------------------------------------------------------------

def read_cpu():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:9]]
    return sum(v), v[3] + v[4], v[4]          # total, idle + iowait, iowait


def read_memory():
    m = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, val = line.split(":")
            m[key] = int(val.split()[0]) * 1024
    return m["MemTotal"], m["MemTotal"] - m["MemAvailable"]


# --- databases ---------------------------------------------------------------

def parse_status(text):
    """Turns the output of `monetdb status -l` into one dict per database."""
    found, cur = [], None
    for line in text.splitlines():
        if line and not line[0].isspace() and line.endswith(":"):
            cur = {"name": line[:-1]}
            found.append(cur)
        elif cur is not None and ":" in line:
            key, val = line.strip().split(":", 1)
            cur[key] = val.strip()
    return [{
        "name": d["name"],
        "state": d.get("state", "unknown"),
        "maintenance": d.get("locked") == "yes",
        "uptime": d.get("current uptime"),
        "starts": int(d.get("start count", 0)),
        "crashes": int(d.get("crash count", 0)),
        "last_crash": d.get("last start with crash"),
        "last_start": d.get("last start"),
        "uri": d.get("connection uri"),
    } for d in found]


def server_processes():
    """Finds the mserver5 process of each database from its command line."""
    procs = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/comm") as f:
                if not f.read().startswith("mserver5"):
                    continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
            path = next((a.split("=", 1)[1] for a in args if a.startswith("--dbpath=")), "")
            if os.path.dirname(path) != DBFARM:
                continue
            with open(f"/proc/{pid}/stat") as f:
                s = f.read().rsplit(")", 1)[1].split()
            procs[os.path.basename(path)] = {
                "pid": int(pid), "ticks": int(s[11]) + int(s[12]),
                "threads": int(s[17]), "mapped": int(s[20]), "resident": int(s[21]) * PAGE}
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue                          # it ended while we were reading
    return procs


class Collector(threading.Thread):
    def __init__(self):
        super().__init__(name="collector", daemon=True)
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.waiting = collections.deque(maxlen=MAX_WAITING)
        self.latest = None
        self.status_error = None
        self.store_error = "Not connected yet"
        self.last_stored = None
        self.conn = None
        self.server_id = None
        self.db_ids = {}
        self.after_flush = None               # more work once a minute, set by server.py
        self._cpu = read_cpu()
        self._proc = {}
        self._when = time.monotonic()

    # taking a reading
    def sample(self):
        now, t = utcnow(), time.monotonic()
        cpu, gap = read_cpu(), max(t - self._when, 0.001)
        total = max(cpu[0] - self._cpu[0], 1)
        mem_total, mem_used = read_memory()
        disk = shutil.disk_usage(DATA_DIR)
        host = {
            "cpu_pct": round(100 * (1 - (cpu[1] - self._cpu[1]) / total), 1),
            "io_wait_pct": round(max(0, 100 * (cpu[2] - self._cpu[2]) / total), 1),
            "memory_total": mem_total, "memory_used": mem_used,
            "disk_total": disk.total, "disk_used": disk.used, "disk_free": disk.free}
        dbs = None
        try:
            dbs, self.status_error = parse_status(ask("status")["text"]), None
        except (HelperError, ValueError) as e:
            if self.status_error != str(e):
                log.warning("cannot read database status: %s", e)
            self.status_error = str(e)
        procs = server_processes()
        for d in dbs or []:
            p, before = procs.get(d["name"]), self._proc.get(d["name"])
            d.update(pid=None, cpu_pct=None, resident=None, mapped=None, threads=None)
            if p:
                d.update(pid=p["pid"], resident=p["resident"], mapped=p["mapped"], threads=p["threads"])
                if before and before["pid"] == p["pid"]:
                    d["cpu_pct"] = round(100 * (p["ticks"] - before["ticks"]) / TICKS / gap / CORES, 1)
        self._cpu, self._proc, self._when = cpu, procs, t
        reading = {"at": now, "host": host, "databases": dbs}
        with self.lock:
            self.latest = reading
            self.waiting.append(reading)

    def note_state(self, name, state, maintenance):
        """Shows a change at once, and not only after the next reading."""
        with self.lock:
            if self.latest and self.latest["databases"]:
                self.latest = {**self.latest, "databases": [
                    {**d, "state": state, "maintenance": maintenance} if d["name"] == name else d for d in self.latest["databases"]]}

    def note_new(self, name, status):
        """Shows a new database at once."""
        new = [{**d, "pid": None, "cpu_pct": None, "resident": None, "mapped": None, "threads": None} for d in parse_status(status) if d["name"] == name]
        with self.lock:
            if self.latest and self.latest["databases"] is not None and name not in [d["name"] for d in self.latest["databases"]]:
                self.latest = {**self.latest, "databases": self.latest["databases"] + new}

    def note_gone(self, name):
        with self.lock:
            if self.latest and self.latest["databases"]:
                self.latest = {**self.latest, "databases": [d for d in self.latest["databases"] if d["name"] != name]}

    # storing readings
    def _open(self):
        self.conn = connect()
        cur = self.conn.cursor()
        find = "SELECT server_id FROM webadmin.servers WHERE server_name = %s"
        if not cur.execute(find, (SERVER_NAME,)):
            cur.execute("INSERT INTO webadmin.servers (server_name, host_address, dbfarm_dir, added_at)"
                        " VALUES (%s, 'localhost', %s, %s)", (SERVER_NAME, DBFARM, utcnow()))
            cur.execute(find, (SERVER_NAME,))
        self.server_id = cur.fetchone()[0]
        self.conn.commit()

    def _sync_databases(self, cur, names):
        cur.execute("SELECT database_name, database_id FROM webadmin.monitored_databases"
                    " WHERE server_id = %s AND removed_at IS NULL", (self.server_id,))
        known = dict(cur.fetchall())
        for name in sorted(names - known.keys()):
            cur.execute("INSERT INTO webadmin.monitored_databases (server_id, database_name, first_seen_at)"
                        " VALUES (%s, %s, %s)", (self.server_id, name, utcnow()))
        for name in known.keys() - names:
            cur.execute("UPDATE webadmin.monitored_databases SET removed_at = %s WHERE database_id = %s",
                        (utcnow(), known[name]))
        cur.execute("SELECT database_name, database_id FROM webadmin.monitored_databases"
                    " WHERE server_id = %s AND removed_at IS NULL", (self.server_id,))
        self.db_ids = dict(cur.fetchall())

    def flush(self):
        with self.lock:
            batch = list(self.waiting)
        if not batch:
            return
        try:
            if self.conn is None:
                self._open()
            cur = self.conn.cursor()
            newest = next((r["databases"] for r in reversed(batch) if r["databases"] is not None), None)
            if newest is not None:
                self._sync_databases(cur, {d["name"] for d in newest})
            hosts, dbs = [], []
            for r in batch:
                h = r["host"]
                hosts.append((self.server_id, r["at"], h["cpu_pct"], h["io_wait_pct"], h["memory_total"],
                              h["memory_used"], h["disk_total"], h["disk_used"]))
                for d in r["databases"] or []:
                    if d["name"] in self.db_ids:
                        dbs.append((self.db_ids[d["name"]], r["at"], d["state"][:20], d["maintenance"],
                                    d["pid"], d["cpu_pct"], d["resident"], d["mapped"]))
            cur.executemany(
                "INSERT INTO webadmin.host_metrics (server_id, collected_at, cpu_pct, io_wait_pct,"
                " memory_total_bytes, memory_used_bytes, disk_total_bytes, disk_used_bytes)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", hosts)
            if dbs:
                cur.executemany(
                    "INSERT INTO webadmin.database_metrics (database_id, collected_at, run_state, in_maintenance,"
                    " process_id, cpu_pct, resident_bytes, mapped_bytes)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", dbs)
            self.conn.commit()
        except Exception as e:                # keep the readings and try again next time
            if self.store_error != str(e):
                log.warning("cannot store readings, keeping them: %s", e)
            self.store_error = str(e) or type(e).__name__
            try:
                if self.conn:
                    self.conn.close()
            except Exception:
                pass
            self.conn = None
            return
        done = {id(r) for r in batch}
        with self.lock:
            self.waiting = collections.deque((r for r in self.waiting if id(r) not in done), MAX_WAITING)
        self.store_error, self.last_stored = None, utcnow()

    def run(self):
        next_flush = 0
        self.stopping.wait(1)
        while not self.stopping.is_set():
            started = time.monotonic()
            try:
                self.sample()
            except Exception:
                log.exception("reading failed")
            if started >= next_flush:
                self.flush()
                if self.after_flush:
                    try:
                        self.after_flush()
                    except Exception:
                        log.exception("work after storing readings failed")
                next_flush = started + FLUSH_SECONDS - 1
            self.stopping.wait(max(1, SAMPLE_SECONDS - (time.monotonic() - started)))

    def stop(self):
        self.stopping.set()
        self.join(timeout=15)
        self.flush()
