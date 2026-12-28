"""MonetDB's detailed logging, in one database at a time and never for longer than an hour.

MonetDB writes the lines to mdbtrace.log in the folder of the database. Nothing here can read or empty that file.
It ends by itself: after the chosen time, when the data disk fills up, or when the database stops.
"""
import datetime as dt
import logging
import shutil
import threading
import time

from access import Refused

log = logging.getLogger("webadmin.helper")

# Not in the lists on purpose: SQL_EXECUTION writes whole statements, also with passwords, and LOADER writes ODBC passwords and data
KINDS = {"queries": {"ALGO": "DEBUG", "ACCELERATOR": "DEBUG"}, "saving": {"WAL": "INFO", "TM": "INFO"},
         "files": {"IO": "DEBUG", "HEAP": "DEBUG"}, "loading": {"MAL_SERVER": "DEBUG"}}
PARTS = {part: level for parts in KINDS.values() for part, level in parts.items()}
MINUTES = (5, 15, 30, 60)
EVERY = 5                                     # seconds between two looks at the clock and the disk
LOOKS = 3                                     # so many looks between two questions whether the database still does it
MOST_GROWTH = 5 * 1024 ** 3                   # of the data disk
LEAST_FREE = 0.1                              # part of the data disk

SQL = {
    **{f"trace_{part}": f"CALL logging.setcomplevel('{part}', '{level}')" for part, level in PARTS.items()},
    **{f"untrace_{part}": f"CALL logging.resetcomplevel('{part}')" for part in PARTS},
    "trace_flush": "CALL logging.flush()",
    "traced": "SELECT component FROM logging.compinfo WHERE log_level IN ('M_INFO', 'M_DEBUG')",
}


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0).isoformat()


class Tracing:
    def __init__(self, databases, disk):
        self.databases, self.disk = databases, disk
        self.guard = threading.RLock()
        self.active = None                    # {"token", "database", "kind", "until" (monotonic), "used"}
        self.ended = {}                       # {token: [why, when]}, until the helper restarts
        self.wake = threading.Event()

    def ask(self, name, *steps):
        self.databases.check(name)            # never the portal's own database, and never starts one
        with self.databases.lock(name):
            return self.databases.run(name, *steps)

    def reset(self, name):
        self.ask(name, *((f"untrace_{part}",) for part in PARTS), ("trace_flush",))

    def on(self, name, kind, minutes, token):
        with self.guard:
            if self.active:
                raise Refused("busy", f"Detailed logging is on already, in {self.active['database']}.")
            disk = shutil.disk_usage(self.disk)
            if disk.free < LEAST_FREE * disk.total:
                raise Refused("failed", "Less than 10% of the data disk is free, so detailed logging cannot be turned on.")
            try:
                self.ask(name, *((f"trace_{part}",) for part in KINDS[kind]))
            except Refused:
                try:
                    self.reset(name)          # it may be half on
                except Refused:
                    pass
                raise
            self.active = {"token": token, "database": name, "kind": kind, "until": time.monotonic() + 60 * minutes, "used": disk.used}
            log.info("%s: detailed logging on (%s) for %d minutes", name, kind, minutes)
            self.wake.set()

    def off(self, why):
        """Leaves it as active if MonetDB does not answer, so that it is tried again."""
        with self.guard:
            if not self.active:
                return
            name = self.active["database"]
            try:
                self.reset(name)
            except Refused as e:
                if e.code not in ("stopped", "unknown"):               # when a database stops, its detailed logging is over
                    raise
                why = "database"
            self.end(why)

    def end(self, why):
        log.info("%s: detailed logging off (%s)", self.active["database"], why)
        self.ended[self.active["token"]] = [why, now()]
        self.active = None

    def look(self, ask_database):
        with self.guard:
            if not self.active:
                return
            disk = shutil.disk_usage(self.disk)
            if time.monotonic() >= self.active["until"]:
                self.off("time")
            elif disk.free < LEAST_FREE * disk.total or disk.used - self.active["used"] >= MOST_GROWTH:
                self.off("disk")
            elif ask_database:
                try:
                    if not self.ask(self.active["database"], ("traced",))[0]:                  # it was restarted meanwhile
                        self.end("database")
                except Refused as e:
                    if e.code in ("stopped", "unknown"):
                        self.end("database")

    def watch(self):
        turn = 0
        while True:
            if not self.active:
                self.wake.wait()
            self.wake.clear()
            turn += 1
            try:
                self.look(turn % LOOKS == 0)
            except Exception as e:
                log.warning("detailed logging is not off yet, trying again: %s", e)
            time.sleep(EVERY)

    def state(self):
        with self.guard:
            return {"active": self.active and self.active["token"], "ended": dict(self.ended)}
