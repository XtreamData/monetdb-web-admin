"""Checks the alert rules once a minute, and remembers what was raised and when it was over."""
import collections
import datetime as dt
import logging
import threading

import collector as c
import helper_client
import store

log = logging.getLogger("webadmin.alerts")

GROWTH_MINUTES = 10
CALM_CHECKS = 2                               # a value must be fine this often before its alert ends
GB = 1024 ** 3
# What each rule accepts as its limit. A crash has no limit.
LIMITS = {"long_query_minutes": (1, 10080), "disk_free_pct": (1, 90), "disk_growth_gb": (1, 100000),
          "memory_used_pct": (10, 99), "database_crashed": None}


class Alerts:
    def __init__(self, collector):
        self.collector = collector
        self.lock = threading.Lock()
        self.rules, self.open, self.unsaved = {}, {}, []
        self.restored = False
        self.news = collections.deque(maxlen=500)            # ("start" or "over", alert) for app/mail.py
        self.disk = collections.deque()       # (time, used) for the growth rule

    def load(self):
        rules = store.alert_rules()
        with self.lock:
            self.rules = rules

    def every_minute(self):
        try:
            self.load()
            if not self.restored:             # go on with alerts that were open before a restart
                with self.lock:
                    self.open = {**{x["key"]: {**x, "calm": 0, "stored": True} for x in store.open_alerts()}, **self.open}
                self.restored = True
        except Exception as e:
            log.warning("cannot read the alert rules, using the last known: %s", e)
        reading = self.collector.latest
        if reading and self.rules:
            self.check(reading)
        self.save()

    # what is wrong now: {key: (metric, database, message)}, and which keys could not be checked
    def find(self, reading):
        wrong, unknown, h, now = {}, [], reading["host"], reading["at"]

        def on(metric):
            rule = self.rules.get(metric)
            return rule["threshold"] if rule and rule["enabled"] else None

        limit, free = on("disk_free_pct"), 100 * h["disk_free"] / h["disk_total"]
        if limit is not None and free < limit:
            wrong["disk_free_pct"] = ("disk_free_pct", None, f"Only {h['disk_free'] / GB:.0f} GB ({free:.0f}%) is free on the data disk.")
        self.disk.append((now, h["disk_used"]))
        while self.disk[0][0] < now - dt.timedelta(minutes=GROWTH_MINUTES):
            self.disk.popleft()
        limit, growth = on("disk_growth_gb"), (h["disk_used"] - min(used for _, used in self.disk)) / GB
        if limit is not None and growth > limit:
            wrong["disk_growth_gb"] = ("disk_growth_gb", None, f"The data disk took {growth:.0f} GB more within {GROWTH_MINUTES} minutes."
                                       " A heavy query can cause this.")
        limit, memory = on("memory_used_pct"), 100 * h["memory_used"] / h["memory_total"]
        if limit is not None and memory > limit:
            wrong["memory_used_pct"] = ("memory_used_pct", None, f"{memory:.0f}% of the memory is in use.")

        if reading["databases"] is None:
            return wrong, ["database_crashed", "long_query_minutes"]
        for d in reading["databases"]:
            if d["state"] == "crashed" and on("database_crashed") is not None:
                wrong[f"database_crashed:{d['name']}"] = ("database_crashed", d["name"], f"{d['name']} has crashed.")
        limit = on("long_query_minutes")
        for d in reading["databases"] if limit is not None else []:
            if d["state"] != "running" or d["name"] == c.DATABASE:
                continue
            try:
                queries = helper_client.ask("activity", database=d["name"])["queries"]
            except helper_client.HelperError as e:
                if e.code not in ("not_set_up", "stopped", "unknown", "protected", "maintenance", "busy"):
                    unknown.append(f"long_query_minutes:{d['name']}:")
                continue
            for q in queries:
                if q["status"] in ("running", "paused", "stopping") and q["started"]:
                    minutes = (c.utcnow() - dt.datetime.fromisoformat(q["started"].rstrip("Z"))).total_seconds() / 60
                    if minutes > limit:
                        text = " ".join((q["query"] or "").split())
                        wrong[f"long_query_minutes:{d['name']}:{q['tag']}:{q['started']}"] = (
                            "long_query_minutes", d["name"],
                            f"Query {q['tag']} of {q['user']} in {d['name']} has run for more than {limit:g} minutes: "
                            + (text[:200] + "…" if len(text) > 200 else text))
        return wrong, unknown

    def check(self, reading):
        wrong, unknown = self.find(reading)
        with self.lock:
            for key, (metric, database, message) in wrong.items():
                if key in self.open:
                    self.open[key]["calm"] = 0
                else:
                    rule = self.rules[metric]
                    self.open[key] = {"key": key, "rule_id": rule["rule_id"], "metric": metric, "database": database,
                                      "severity": rule["severity"], "message": message[:2000], "raised_at": c.utcnow(),
                                      "cleared_at": None, "calm": 0, "stored": False}
                    self.news.append(("start", dict(self.open[key])))
                    log.warning("alert: %s", message)
            for key, alert in list(self.open.items()):
                if key in wrong or any(key.startswith(u) for u in unknown):
                    continue
                alert["calm"] += 1
                off = not self.rules.get(alert["metric"], {}).get("enabled")
                # a query that has ended does not come back, so there is no need to wait
                if off or alert["metric"] == "long_query_minutes" or alert["calm"] >= CALM_CHECKS:
                    alert["cleared_at"] = c.utcnow()
                    self.unsaved.append(self.open.pop(key))
                    self.news.append(("over", dict(alert)))
                    log.info("over: %s", alert["message"])

    def save(self):
        if self.collector.server_id is None:
            return                            # the portal's database has not been reached yet
        with self.lock:
            batch = self.unsaved + [x for x in self.open.values() if not x["stored"]]
        for alert in batch:
            try:
                store.save_alert(alert, self.collector.server_id, self.collector.db_ids.get(alert["database"]))
            except Exception as e:
                log.warning("cannot store alerts, trying again in a minute: %s", e)
                return
            with self.lock:
                alert["stored"] = True
                if alert["cleared_at"]:
                    self.unsaved.remove(alert)

    def take_news(self):
        with self.lock:
            news = list(self.news)
            self.news.clear()
        return news

    def now(self, keys=False):
        with self.lock:
            found = [{k: x[k] for k in ("key",) * keys + ("metric", "database", "severity", "message", "raised_at")} for x in self.open.values()]
        return sorted(found, key=lambda x: (x["severity"] != "critical", x["raised_at"]))
