"""Collecting and removing query history, with stand-ins for the helper and the database."""
import datetime as dt
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import history as h  # noqa: E402

NOW = dt.datetime(2026, 5, 1, 12, 0)


def query(i, run=1000):
    return {"id": i, "user": "etl", "query": "select 1", "pipe": "p", "optimize_us": 1, "started": "2026-05-01T10:00:00.5Z",
            "stopped": None, "tuples": 1, "run_us": run, "ship_us": 0, "cpu": 1, "io": 0}


class History(unittest.TestCase):
    def setUp(self):
        self.q = h.QueryHistory(types.SimpleNamespace(db_ids={"sales": 4}))
        self.settings, self.stored, self.found, self.removed_before = {}, [], [], []
        self.rules = {"sales": {"enabled": True, "minimum_ms": 50}, "off": {"enabled": False, "minimum_ms": 0}}
        self.now, self.down, self.asked = NOW, False, []

        def ask(do, **d):
            self.asked.append((do, d))
            return {"queries": self.found}

        def add(rows):
            if self.down:
                raise OSError("down")
            if any(r[1] == -13 for r in rows):
                raise ValueError("odd query")
            self.stored += rows

        def settings():
            if self.down:
                raise OSError("down")
            return dict(self.settings)
        for target, name, new in (
                (h.helper_client, "ask", ask), (h.store, "add_queries", add), (h.store, "settings", settings),
                (h.store, "query_log_rules", lambda: self.rules), (h.store, "save_setting", lambda k, v, u: self.settings.update({k: v})),
                (h.store, "remove_queries_older_than", lambda m: self.removed_before.append(m) or 3), (h.c, "utcnow", lambda: self.now)):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)

    def test_only_databases_that_are_on(self):
        self.found = [query(1)]
        self.q.every_minute()
        self.assertEqual(self.asked, [("history", {"database": "sales", "minimum_ms": 50})])
        self.assertEqual([r[:4] for r in self.stored], [(4, 1, "etl", dt.datetime(2026, 5, 1, 10, 0, 0, 500000))])

    def test_stopped_queries_are_added_only_where_collecting(self):
        self.q.load()
        for name in ("sales", "off", "other"):
            self.q.add_stopped(name, 7, "etl", "2026-05-01T11:59:00Z", "select slow")
        self.q.save()
        self.assertEqual([(r[0], r[1], r[8], r[13]) for r in self.stored], [(4, 7, 60000000, "stopped")])

    def test_queries_wait_while_the_database_is_down(self):
        self.down, self.found = True, [query(1)]
        self.q.every_minute()
        self.down, self.found = False, [query(2)]
        self.q.every_minute()
        self.assertEqual([r[1] for r in self.stored], [1, 2])
        self.assertFalse(self.q.waiting)

    def test_one_odd_query_does_not_hold_up_the_others(self):
        self.found = [query(1), query(-13), query(2)]
        self.q.every_minute()
        self.assertEqual([r[1] for r in self.stored], [1, 2])
        self.assertFalse(self.q.waiting)
        self.assertEqual(self.q.store_error, "odd query")

    def test_too_many_keeps_the_slowest(self):
        self.found = [query(i, run=i) for i in range(h.MOST_PER_MINUTE + 10)]
        self.q.every_minute()
        self.assertEqual((len(self.stored), min(r[8] for r in self.stored)), (h.MOST_PER_MINUTE, 10))
        self.assertEqual(self.q.state["sales"]["skipped"], 10)

    def test_clean_up_once_a_day_and_after_a_change(self):
        self.q.clean_up()
        self.q.clean_up()
        self.assertEqual(self.removed_before, [NOW - dt.timedelta(days=90)])
        self.now += dt.timedelta(days=1, minutes=1)
        self.q.clean_up()
        self.settings["query_history_days"] = "30"
        self.q.clean_up()
        self.assertEqual(self.removed_before[1:], [self.now - dt.timedelta(days=90), self.now - dt.timedelta(days=30)])
        self.assertEqual(json.loads(self.settings["last_clean_up"])["removed"], 3)


if __name__ == "__main__":
    unittest.main()
