"""Measures the size of all tables once a day, at night, and keeps the sizes for a year."""
import datetime as dt
import logging
import threading
import time

import collector as c
import helper_client
import store

log = logging.getLogger("webadmin.storage")

NIGHT = 2                                     # from this hour on, server time
KEEP_DAYS = 365
AGAIN_SECONDS = 600                           # after a problem
SHOW_DAYS = 30
MOST_TABLES = 2000                            # on the screen, the largest


def today():
    return dt.datetime.now().date()           # the day on the server, because "at night" is there too


class TableSizes:
    def __init__(self, collector):
        self.collector = collector
        self.one = threading.Lock()           # one measurement at a time
        self.again = {}                       # per database: when to try again after a problem
        self.problems = {}

    def every_minute(self):
        """In a thread of its own, because a database with very many tables takes a while."""
        if self.one.acquire(blocking=False):
            def work():
                try:
                    self.measure_what_is_due()
                except Exception as e:
                    log.warning("cannot measure tables, trying again in a minute: %s", e)
                finally:
                    self.one.release()
            threading.Thread(target=work, name="table sizes", daemon=True).start()

    def measure_what_is_due(self):
        reading, ids = self.collector.latest, dict(self.collector.db_ids)
        running = [d["name"] for d in (reading or {}).get("databases") or [] if d["state"] == "running" and d["name"] != c.DATABASE and d["name"] in ids]
        if not running:
            return
        last, now = store.last_measurements(), dt.datetime.now()
        for name in running:
            day = last.get(ids[name])
            # The first time at once, and then every night. A database that does not run then is measured when it does.
            if (day is None or (day < now.date() and now.hour >= NIGHT)) and time.monotonic() >= self.again.get(name, 0):
                try:
                    self.measure(name, ids[name])
                except helper_client.HelperError as e:
                    if self.problems.get(name) != str(e):
                        log.warning("cannot measure the tables of %s: %s", name, e)
                    self.problems[name], self.again[name] = str(e), time.monotonic() + AGAIN_SECONDS

    def measure(self, name, number):
        found = helper_client.ask("storage", wait=200, database=name)["tables"]
        day = today()
        store.save_sizes(number, day, c.utcnow(), [(number, day, *t) for t in found], day - dt.timedelta(days=KEEP_DAYS))
        self.problems.pop(name, None)
        self.again.pop(name, None)
        log.info("measured %d tables of %s", len(found), name)

    def measure_now(self, name):
        number = self.collector.db_ids.get(name)
        if number is None:
            raise helper_client.HelperError("unknown", "There is no such database, or the portal has not stored anything about it yet.")
        with self.one:
            self.measure(name, number)

    def show(self, name):
        """Everything the page shows of one database."""
        number = self.collector.db_ids.get(name)
        days = store.measured_days(number, SHOW_DAYS + 1) if number is not None else []     # [(day, moment)], newest first
        out = {"database": name, "problem": self.problems.get(name), "measured_at": None, "last": None, "since": None,
               "days": [], "schemas": [], "tables": [], "more": 0}
        if not days:
            return out
        last, first = days[0][0], days[0][0] - dt.timedelta(days=SHOW_DAYS)
        inside = [d for d, _ in days if d >= first]
        since = inside[-1] if len(inside) > 1 else None
        now = store.sizes(number, last)       # [(schema, table, rows, deleted rows, values, texts, indexes)]
        before = {(s, t): v + x + i for s, t, _, _, v, x, i in store.sizes(number, since)} if since else {}
        tables = [{"schema": s, "name": t, "rows": n, "deleted": gone, "values": v, "texts": x, "indexes": i, "size": v + x + i, "before": before.get((s, t))}
                  for s, t, n, gone, v, x, i in now]
        tables.sort(key=lambda t: (-t["size"], t["schema"], t["name"]))
        per_day = {d: {} for d in inside}
        for day, schema, size in store.sizes_per_day(number, inside[-1]):
            if day in per_day:
                per_day[day][schema] = size
        schemas = {}
        for t in tables:
            s = schemas.setdefault(t["schema"], {"name": t["schema"], "tables": 0, "rows": 0})
            s["tables"] += 1
            s["rows"] += t["rows"]
        gone = {s for sizes in per_day.values() for s in sizes} - set(schemas)               # had tables earlier
        out.update(measured_at=days[0][1].isoformat() + "Z", last=last.isoformat(), since=since and since.isoformat(),
                   days=[{"day": d.isoformat(), "sizes": per_day[d]} for d in sorted(per_day)],
                   schemas=sorted([*schemas.values(), *({"name": s, "tables": 0, "rows": 0} for s in gone)], key=lambda s: s["name"]),
                   tables=tables[:MOST_TABLES], more=max(0, len(tables) - MOST_TABLES))
        return out
