"""Table maintenance: updating statistics and cleaning up texts, now or on a schedule. One table at a time."""
import collections
import datetime as dt
import logging
import shutil
import threading

import collector as c
import helper_client
import store

log = logging.getLogger("webadmin.maintenance")

KINDS = {"vacuum": "clean_up_texts", "analyze": "update_statistics"}       # and their names in the audit log. In this order at night
SCHEDULE = "Schedule"                         # who started it. Portal users have no capitals in their names
KEEP_DAYS = 365
SPARE = 1024 ** 3                             # disk space that cleaning up leaves free
WAIT_SECONDS = 4 * 3600 + 60                  # a little longer than the helper waits for MonetDB
# After these the other tables would fail too
USELESS = {"unknown", "protected", "stopped", "maintenance", "not_set_up", "no_helper", "busy"}
Task = collections.namedtuple("Task", "database number kind schema table user address")


def moment():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def cron(day, hour):
    """day: 0 (Sunday) to 6, or None for every day."""
    return f"0 {hour} * * {'*' if day is None else day}"


def read_cron(text):
    _, hour, _, _, day = text.split()
    return None if day == "*" else int(day), int(hour)


def next_time(text, after):
    """The first moment of this schedule after `after`, both in the time of the server."""
    day, hour = read_cron(text)
    t = after.replace(hour=hour, minute=0, second=0, microsecond=0)
    while t <= after or (day is not None and t.isoweekday() % 7 != day):
        t += dt.timedelta(days=1)
    return t


class Maintenance:
    def __init__(self, collector, table_sizes, note):
        self.collector, self.table_sizes, self.note = collector, table_sizes, note
        self.guard = threading.Lock()
        self.queue = collections.deque()
        self.now = None                       # what it is doing, for the screen
        self.stopping = False
        self.task, self.began = None, None    # the task it works on, and when its table began
        self.looked_at = dt.datetime.now()    # until when the schedule was followed
        self.waiting = collections.deque(maxlen=10000)           # results that are not stored yet
        self.saving = threading.Lock()

    # --- starting

    def start(self, database, kind, schema, table, user, address):
        with self.guard:
            if self.now or self.queue:
                busy = self.now["database"] if self.now else self.queue[0].database
                raise helper_client.HelperError("busy", f"Maintenance of {busy} is running. Only one runs at a time, so wait until it is done.")
            number, problem = self.look(database)
            if problem:
                raise problem
            self.add(Task(database, number, kind, schema, table, user, address))

    def look(self, database):
        """The number of a database, and why maintenance is not possible now."""
        number, reading = self.collector.db_ids.get(database), self.collector.latest
        if database == c.DATABASE:
            return number, helper_client.HelperError("protected", "The portal does not do maintenance in its own database.")
        state = next((d for d in (reading or {}).get("databases") or [] if d["name"] == database), None)
        if number is None or state is None:
            return number, helper_client.HelperError("unknown", "There is no such database, or the portal has not stored anything about it yet.")
        if state["state"] != "running":
            return number, helper_client.HelperError("stopped", "This database is not running.")
        return number, None

    def add(self, task):
        """The caller holds the guard."""
        self.queue.append(task)
        if self.now is None:
            self.now = self.about(task)
            threading.Thread(target=self.work, name="maintenance", daemon=True).start()

    @staticmethod
    def about(task):
        return {"database": task.database, "action": task.kind, "by": task.user, "started": moment().isoformat() + "Z",
                "schema": task.schema, "table": task.table, "number": 0, "of": 0, "stopping": False}

    def stop(self):
        with self.guard:
            if not self.now:
                raise helper_client.HelperError("gone", "No maintenance is running any more.")
            self.stopping = True
            self.now = {**self.now, "stopping": True}
            self.queue = collections.deque(q for q in self.queue if q.database != self.now["database"])
            return self.now["database"]

    def every_minute(self):
        self.save()
        now, since = dt.datetime.now(), self.looked_at
        if now <= since:                      # the clock was turned back
            self.looked_at = now
            return
        jobs = store.maintenance_jobs()       # if this fails, the next minute looks at the same period again
        self.looked_at = now
        names = {number: name for name, number in self.collector.db_ids.items()}
        due = [(name, number, kind) for kind in KINDS for number, name in sorted(names.items())
               if (number, kind) in jobs and jobs[number, kind][1] and next_time(jobs[number, kind][0], since) <= now]
        for name, number, kind in due:
            task = Task(name, number, kind, None, None, SCHEDULE, None)
            with self.guard:
                if not any((q.database, q.kind, q.user) == (name, kind, SCHEDULE) for q in self.queue):
                    self.add(task)

    # --- working

    def work(self):
        while True:
            with self.guard:
                if not self.queue:
                    self.now, self.stopping = None, False
                    return
                task = self.queue.popleft()
                self.now, self.stopping = self.about(task), False
                self.task, self.began = task, moment()
            try:
                self.run(task)
            except Exception:
                log.exception("maintenance of %s", task.database)
                self.finish(task, "failed", error="It did not work. The log of the portal says why.")

    def run(self, task):
        what = task.database + (f": {task.schema}.{task.table}" if task.table else f": schema {task.schema}" if task.schema else "")
        self.finish(task, "started", what)
        began = moment()
        try:
            _, problem = self.look(task.database)
            if problem:
                raise problem
            tables = [(task.schema, task.table)] if task.table else self.tables(task)
        except helper_client.HelperError as e:
            self.keep(task, task.schema, None, began, "skipped" if e.code == "stopped" else "failed", str(e))
            self.finish(task, "failed", what, str(e))
            return
        if not tables:
            self.keep(task, task.schema, None, began, "skipped", "There are no tables with texts." if task.kind == "vacuum" else "There are no tables.")
        done, problems, left = 0, 0, False
        for n, (schema, table) in enumerate(tables, 1):
            with self.guard:
                if self.stopping:
                    left = True
                    break
                self.now = {**self.now, "schema": schema, "table": table, "number": n, "of": len(tables)}
            began = self.began = moment()
            try:
                outcome, words, freed = self.one(task, schema, table)
            except helper_client.HelperError as e:
                outcome, words, freed = "skipped" if e.code == "compressed" else "failed", str(e), None
                if e.code in USELESS:
                    self.keep(task, schema, table, began, outcome, words)
                    problems, left = problems + 1, n < len(tables)
                    break
            self.keep(task, schema, table, began, outcome, words, freed)
            done, problems = done + (outcome != "failed"), problems + (outcome == "failed")
        if task.kind == "vacuum" and done:
            try:                              # so that the page Storage shows what was freed
                self.table_sizes.measure_now(task.database)
            except Exception as e:
                log.warning("cannot measure %s after cleaning up: %s", task.database, e)
        if not task.table:
            what += f", {done} of {len(tables)} tables done" + (", then stopped" if left else "")
        self.finish(task, "failed" if problems else "succeeded", what,
                    (f"{problems} {'table was' if problems == 1 else 'tables were'} not done. The page Maintenance says why." if not task.table else words) if problems else None)
        log.info("%s of %s", task.kind, what)

    def tables(self, task):
        """The largest first. Cleaning up is only for tables that have texts."""
        found = helper_client.ask("storage", wait=200, database=task.database)["tables"]
        found = [(sum(sizes), schema, table) for schema, table, _, _, *sizes in found
                 if task.schema in (None, schema) and (task.kind == "analyze" or sizes[1])]
        return [(schema, table) for _, schema, table in sorted(found, key=lambda t: (-t[0], t[1:]))]

    def one(self, task, schema, table):
        details = dict(database=task.database, schema=schema, table=table)
        if task.kind == "vacuum":
            need = helper_client.ask("texts", wait=200, **details)["bytes"]
            if not need:
                return "skipped", "This table has no texts.", None
            free = shutil.disk_usage(c.DATA_DIR).free
            if free < need + SPARE:
                return "failed", f"There is not enough free disk space. It can take {need / 1024 ** 3:.1f} GB, and {free / 1024 ** 3:.1f} GB is free.", None
        return "succeeded", None, helper_client.ask(task.kind, wait=WAIT_SECONDS, **details)["freed"]

    # --- results

    def finish(self, task, outcome, detail=None, error=None):
        self.note(task.user, KINDS[task.kind], outcome, detail or task.database, error, task.address)

    def keep(self, task, schema, table, began, outcome, error=None, freed=None):
        self.waiting.append((task.number, task.kind, schema, table, began, moment(), outcome, error, freed, task.user))
        try:
            self.save()
        except Exception as e:                # every_minute tries again
            log.warning("cannot store the result of maintenance yet: %s", e)

    def save(self):
        with self.saving:
            rows = list(self.waiting)
            if rows:
                store.add_maintenance_runs(rows, moment() - dt.timedelta(days=KEEP_DAYS))
                for _ in rows:
                    self.waiting.popleft()

    def end(self):
        """The portal stops. MonetDB may go on with the table it has begun."""
        with self.guard:
            now, task, self.stopping = self.now, self.task, True
            self.queue.clear()
        if now and task:
            self.waiting.append((task.number, task.kind, now["schema"], now["table"], self.began, moment(), "failed",
                                 "The portal was restarted meanwhile. MonetDB may have finished this table.", None, task.user))
        try:
            self.save()
        except Exception as e:
            log.warning("cannot store the results of maintenance: %s", e)

    # --- for the page

    def show(self, database):
        number, sizes = self.collector.db_ids.get(database), self.table_sizes.show(database)
        jobs = store.maintenance_jobs()
        schedule = {}
        for kind in KINDS:
            text, enabled = jobs.get((number, kind), (None, False))
            day, hour = read_cron(text) if enabled else (None, None)
            schedule[kind] = {"on": True, "day": day, "hour": hour, "next": next_time(text, dt.datetime.now()).isoformat()} if enabled else {"on": False}
        return {"database": database, "running": self.now, "schedule": schedule, "measured": sizes["last"] is not None, "more": sizes["more"],
                "tables": [{"schema": t["schema"], "name": t["name"], "size": t["size"], "texts": t["texts"], "values": t["values"]} for t in sizes["tables"]]}

    def results(self, database, before, limit=50):
        number = self.collector.db_ids.get(database)
        if number is None:
            return []
        rows = store.maintenance_runs(number, before, limit)
        return [{**{k: r[k] for k in ("id", "action", "schema", "table", "outcome", "error", "freed", "by")}, "started": r["started"].isoformat() + "Z",
                 "seconds": max(0, (r["finished"] - r["started"]).total_seconds())} for r in rows]
