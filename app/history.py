"""Collects finished queries once a minute and removes old ones once a day."""
import collections
import datetime as dt
import json
import logging
import threading

import collector as c
import helper_client
import store

log = logging.getLogger("webadmin.history")

DEFAULT_DAYS = 90
DEFAULT_MINIMUM_MS = 0
MOST_PER_MINUTE = 5000                        # per database, so one busy database cannot fill the history
MAX_WAITING = 50000


class QueryHistory:
    def __init__(self, collector):
        self.collector = collector
        self.lock = threading.Lock()
        self.rules = {}
        self.state = {}                       # per database: when it was read last, and what went wrong
        self.store_error = None
        self.waiting = collections.deque(maxlen=MAX_WAITING)

    def load(self):
        rules = store.query_log_rules()
        with self.lock:
            self.rules = rules

    def every_minute(self):
        try:
            self.load()
        except Exception as e:
            log.warning("cannot read the query log settings, using the last known: %s", e)
        for name, rule in list(self.rules.items()):
            if rule["enabled"]:
                self.collect(name, rule["minimum_ms"])
        self.save()
        self.clean_up()

    def collect(self, name, minimum_ms):
        try:
            answer = helper_client.ask("history", database=name, minimum_ms=minimum_ms)
            found = answer["queries"]
        except helper_client.HelperError as e:
            if self.state.get(name, {}).get("error") != str(e):
                log.warning("cannot read the query log of %s: %s", name, e)
            self.state[name] = {**self.state.get(name, {}), "error": str(e), "reason": e.code}
            return
        skipped = max(0, len(found) - MOST_PER_MINUTE)
        if skipped:                           # keep what went wrong, and the slowest
            found = sorted(found, key=lambda q: (q["outcome"] in ("failed", "stopped"), (q["run_us"] or 0) + q["ship_us"]), reverse=True)[:MOST_PER_MINUTE]
        self.waiting.extend((name, q) for q in found)
        self.state[name] = {"read_at": c.utcnow(), "error": None, "reason": None, "skipped": skipped,
                            "messages": answer["messages"]}

    def save(self):
        ids, batch = self.collector.db_ids, list(self.waiting)

        def moment(text):
            return dt.datetime.fromisoformat(text.rstrip("Z")) if text else None
        rows = [(ids[name], q["id"], q["user"], moment(q["started"]), moment(q["stopped"]), q["query"], q["pipe"],
                 q["optimize_us"], q["run_us"], q["ship_us"], q["tuples"], q["cpu"], q["io"], q["outcome"],
                 q["session"], moment(q["login"]), q["error"],
                 *(q[k][:255] if q[k] else None for k in ("address", "host", "application")))
                for name, q in batch if name in ids]
        if batch and not ids:
            return                            # the portal's database has not been reached yet
        if rows:
            try:
                store.add_queries(rows)
            except Exception as e:
                if not self.reachable():
                    log.warning("cannot store query history, keeping %d queries: %s", len(rows), e)
                    self.store_error = str(e)
                    return
                self.save_one_by_one(rows)
            else:
                self.store_error = None
        for _ in batch:
            self.waiting.popleft()

    @staticmethod
    def reachable():
        try:
            store.settings()
            return True
        except Exception:
            return False

    def save_one_by_one(self, rows):
        """So that one odd query cannot hold up the others. What cannot be stored is left out, and the screen says so."""
        self.store_error = None
        for row in rows:
            try:
                store.add_queries([row])
            except Exception as e:
                log.warning("query %s could not be stored: %s", row[1], e)
                self.store_error = str(e)

    def clean_up(self):
        """Removes queries older than the chosen period. Runs once a day, and again after the period changes."""
        try:
            settings = store.settings()
            days = int(settings.get("query_history_days", DEFAULT_DAYS))
            last = json.loads(settings.get("last_clean_up", "{}"))
            now = c.utcnow()
            if last.get("days") == days and now - dt.datetime.fromisoformat(last["at"]) < dt.timedelta(days=1):
                return
            removed = store.remove_queries_older_than(now - dt.timedelta(days=days))
            store.save_setting("last_clean_up", json.dumps({"at": now.isoformat(), "days": days, "removed": removed}), "portal")
            log.info("removed %d queries older than %d days", removed, days)
        except Exception as e:
            log.warning("cannot remove old query history, trying again in a minute: %s", e)
