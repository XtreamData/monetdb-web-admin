"""The alert rules, with stand-ins for the readings, the helper and the database."""
import datetime as dt
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import alerts as al  # noqa: E402

NOW = dt.datetime(2026, 5, 1, 12, 0)
GB = al.GB


def rule(i, threshold, severity="warning", enabled=True):
    return {"rule_id": i, "name": "x", "comparison": ">", "threshold": threshold, "severity": severity, "enabled": enabled}


class Alerting(unittest.TestCase):
    def setUp(self):
        self.now, self.queries, self.down, self.rows = NOW, [], False, {}
        self.rules = {"long_query_minutes": rule(1, 10), "disk_free_pct": rule(2, 15, "critical"), "disk_growth_gb": rule(3, 20),
                      "memory_used_pct": rule(4, 85), "database_crashed": rule(5, 0, "critical")}
        self.host = dict(disk_total=200 * GB, disk_used=50 * GB, disk_free=150 * GB, memory_total=32 * GB, memory_used=4 * GB)
        self.databases = [{"name": "sales", "state": "running"}, {"name": "webadmin", "state": "running"}]
        self.collector = types.SimpleNamespace(latest=None, server_id=1, db_ids={"sales": 4})
        self.a = al.Alerts(self.collector)

        def ask(do, database):
            self.assertEqual((do, database), ("activity", "sales"))
            if self.queries is None:
                raise al.helper_client.HelperError("no_helper", "gone")
            return {"queries": self.queries}

        def save(alert, server, database):
            if self.down:
                raise OSError("down")
            self.rows[(alert["key"], alert["raised_at"])] = {**alert, "database_id": database}
        for target, name, new in ((al.helper_client, "ask", ask), (al.store, "alert_rules", lambda: self.rules),
                                  (al.store, "open_alerts", lambda: [r for r in self.rows.values() if not r["cleared_at"]]),
                                  (al.store, "save_alert", save), (al.c, "utcnow", lambda: self.now)):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)

    def minute(self, who=None):
        self.now += dt.timedelta(minutes=1)
        self.collector.latest = {"at": self.now, "host": dict(self.host), "databases": self.databases}
        (who or self.a).every_minute()
        return [x["metric"] for x in (who or self.a).now()]

    def slow(self, minutes, tag=7):
        return {"tag": tag, "user": "etl", "status": "running", "query": "select  1", "started": (self.now - dt.timedelta(minutes=minutes)).isoformat() + "Z"}

    def test_quiet(self):
        self.assertEqual(self.minute(), [])
        self.assertFalse(self.rows)

    def test_long_query_is_raised_once_and_ends_with_the_query(self):
        self.queries = [self.slow(5), self.slow(30, 8)]
        self.assertEqual(self.minute(), ["long_query_minutes"])
        self.assertIn("Query 8 of etl in sales has run for more than 10 minutes: select 1", self.a.now()[0]["message"])
        self.minute()
        self.assertEqual(len(self.rows), 1)
        self.queries = []
        self.assertEqual(self.minute(), [])
        (row,) = self.rows.values()
        self.assertTrue(row["cleared_at"] and row["database_id"] == 4)

    def test_no_answer_does_not_end_an_alert(self):
        self.queries = [self.slow(30)]
        self.minute()
        self.queries = None
        self.assertEqual(self.minute(), ["long_query_minutes"])
        self.databases = None
        self.assertEqual(self.minute(), ["long_query_minutes"])

    def test_disk_space_and_fast_growth(self):
        self.minute()
        self.host.update(disk_used=75 * GB, disk_free=125 * GB)
        self.assertEqual(self.minute(), ["disk_growth_gb"])
        self.host.update(disk_used=180 * GB, disk_free=20 * GB)
        self.assertEqual(self.minute(), ["disk_free_pct", "disk_growth_gb"])       # critical first
        for _ in range(11):
            found = self.minute()
        self.assertEqual(found, ["disk_free_pct"])                                 # full, but no longer growing
        self.host.update(disk_used=50 * GB, disk_free=150 * GB)
        self.assertEqual(self.minute(), ["disk_free_pct"])                         # one good value is not enough
        self.assertEqual(self.minute(), [])

    def test_crash_and_memory(self):
        self.databases = [{"name": "sales", "state": "crashed"}]
        self.host["memory_used"] = 30 * GB
        self.assertEqual(self.minute(), ["database_crashed", "memory_used_pct"])

    def test_rule_turned_off(self):
        self.host["memory_used"] = 30 * GB
        self.minute()
        self.rules["memory_used_pct"]["enabled"] = False
        self.assertEqual(self.minute(), [])

    def test_restart_goes_on_with_the_same_alert(self):
        self.host["memory_used"] = 30 * GB
        self.minute()
        again = al.Alerts(self.collector)
        self.assertEqual(self.minute(again), ["memory_used_pct"])
        self.assertEqual(len(self.rows), 1)
        self.host["memory_used"] = GB
        self.minute(again)
        self.assertEqual(self.minute(again), [])
        self.assertTrue(next(iter(self.rows.values()))["cleared_at"])

    def test_alerts_wait_while_the_database_is_down(self):
        self.down, self.queries = True, [self.slow(30)]
        self.minute()
        self.queries = []
        self.minute()
        self.assertFalse(self.rows)
        self.down = False
        self.minute()
        self.assertTrue(next(iter(self.rows.values()))["cleared_at"])
        self.assertFalse(self.a.unsaved)


if __name__ == "__main__":
    unittest.main()
