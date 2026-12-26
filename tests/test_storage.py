"""Measuring tables: when, and what the page gets."""
import datetime as dt
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import helper_client  # noqa: E402
import storage  # noqa: E402

DAY = dt.date(2026, 5, 31)
AT = dt.datetime(2026, 5, 31, 2, 5)


class FakeStore:
    def __init__(self):
        self.days, self.rows = {}, []         # {(database, day): moment}, rows as they are stored

    def last_measurements(self):
        return {n: max(d for m, d in self.days if m == n) for n, _ in self.days}

    def save_sizes(self, number, day, moment, rows, oldest):
        self.days[number, day] = moment
        self.rows = [r for r in self.rows if r[:2] != (number, day)] + rows
        self.oldest = oldest

    def measured_days(self, number, limit):
        return sorted(((d, m) for (n, d), m in self.days.items() if n == number), reverse=True)[:limit]

    def sizes(self, number, day):
        return [r[2:] for r in self.rows if r[:2] == (number, day)]

    def sizes_per_day(self, number, first):
        out = {}
        for r in self.rows:
            if r[0] == number and r[1] >= first:
                out[r[1], r[2]] = out.get((r[1], r[2]), 0) + sum(r[6:])
        return [(*k, v) for k, v in out.items()]


class Sizes(unittest.TestCase):
    def setUp(self):
        self.store, self.asked, self.tables = FakeStore(), [], [["shop", "orders", 10, 2, 800, 100, 40]]
        reading = {"databases": [{"name": n, "state": s} for n, s in (("sales", "running"), ("old", "stopped"), ("webadmin", "running"), ("fresh", "running"))]}
        self.sizes = storage.TableSizes(mock.Mock(latest=reading, db_ids={"sales": 1, "old": 2, "webadmin": 3}))
        for patch in (mock.patch.object(storage, "store", self.store), mock.patch.object(helper_client, "ask", self.ask)):
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self, do, wait=0, database=None):
        self.asked.append(database)
        if isinstance(self.tables, Exception):
            raise self.tables
        return {"tables": self.tables}

    def due(self, day, hour):
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(day.year, day.month, day.day, hour, 0)
        self.asked.clear()
        with mock.patch.object(storage.dt, "datetime", Clock):
            self.sizes.measure_what_is_due()
        return list(self.asked)

    def test_when(self):
        self.assertEqual(self.due(DAY, 0), ["sales"])            # the first time at once. Not a stopped one, not webadmin
        self.assertEqual(self.due(DAY, 5), [])
        after = DAY + dt.timedelta(days=1)
        self.assertEqual((self.due(after, 1), self.due(after, 2), self.due(after, 3)), ([], ["sales"], []))
        self.assertEqual(self.store.oldest, after - dt.timedelta(days=365))
        self.tables = helper_client.HelperError("maintenance", "It is in maintenance mode.")
        after += dt.timedelta(days=1)
        with self.assertLogs(storage.log):
            self.assertEqual((self.due(after, 2), self.due(after, 2)), (["sales"], []))              # not again every minute
        self.assertEqual(self.sizes.show("sales")["problem"], "It is in maintenance mode.")
        self.sizes.again.clear()
        self.tables = []
        self.assertEqual((self.due(after, 9), self.sizes.show("sales")["problem"], self.sizes.show("sales")["tables"]), (["sales"], None, []))

    def save(self, days_ago, *tables):
        day = DAY - dt.timedelta(days=days_ago)
        self.store.save_sizes(1, day, AT - dt.timedelta(days=days_ago), [(1, day, *t) for t in tables], None)

    def test_what_the_page_gets(self):
        self.assertEqual((self.sizes.show("sales")["last"], self.sizes.show("nothing")["last"]), (None, None))
        self.save(0, ("shop", "orders", 10, 2, 800, 100, 40), ("raw", "events", 99, 2, 5000, 0, 0))
        r = self.sizes.show("sales")
        self.assertEqual((r["last"], r["since"], r["measured_at"], [t["before"] for t in r["tables"]]), ("2026-05-31", None, "2026-05-31T02:05:00Z", [None, None]))
        self.save(31, ("shop", "orders", 1, 2, 1, 1, 1))
        self.save(30, ("shop", "orders", 5, 2, 400, 50, 20), ("gone", "x", 1, 2, 7, 0, 0))
        self.save(4, ("shop", "orders", 6, 2, 500, 50, 20))
        r = self.sizes.show("sales")
        self.assertEqual((r["since"], [(t["name"], t["size"], t["before"]) for t in r["tables"]]), ("2026-05-01", [("events", 5000, None), ("orders", 940, 470)]))
        self.assertEqual(r["days"], [{"day": "2026-05-01", "sizes": {"shop": 470, "gone": 7}}, {"day": "2026-05-27", "sizes": {"shop": 570}},
                                     {"day": "2026-05-31", "sizes": {"shop": 940, "raw": 5000}}])
        self.assertEqual([(s["name"], s["tables"], s["rows"]) for s in r["schemas"]], [("gone", 0, 0), ("raw", 1, 99), ("shop", 1, 10)])
        with mock.patch.object(storage, "MOST_TABLES", 1):
            r = self.sizes.show("sales")
            self.assertEqual(([t["name"] for t in r["tables"]], r["more"]), (["events"], 1))


if __name__ == "__main__":
    unittest.main()
