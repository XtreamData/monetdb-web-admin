"""Table maintenance: what runs when, one table at a time, and what is kept of it."""
import datetime as dt
import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import helper_client  # noqa: E402
import maintenance as m  # noqa: E402

TABLES = [["shop", "regions", 5, 0, 10, 0, 0], ["shop", "orders", 10, 2, 800, 100, 40], ["raw", "events", 99, 0, 5000, 7, 0]]
REAL = dt.datetime
SUNDAY = dt.datetime(2026, 5, 31, 2, 59, 30)


class Clock(dt.datetime):
    at = SUNDAY

    @classmethod
    def now(cls, tz=None):
        return cls.at if tz is None else REAL.now(tz)


class FakeStore:
    def __init__(self):
        self.jobs, self.rows, self.down = {}, [], False

    def maintenance_jobs(self):
        if self.down:
            raise OSError("down")
        return self.jobs

    def add_maintenance_runs(self, rows, oldest):
        if self.down:
            raise OSError("down")
        self.rows += rows


class Maintenance(unittest.TestCase):
    def setUp(self):
        self.store, self.asked, self.notes, self.answers = FakeStore(), [], [], {}
        self.gate = threading.Event()
        self.gate.set()
        self.states = {"sales": "running", "old": "stopped", "webadmin": "running", "raw": "running"}
        self.sizes = mock.Mock()
        collector = mock.Mock(db_ids={"sales": 1, "old": 2, "webadmin": 3, "raw": 4})
        type(collector).latest = mock.PropertyMock(side_effect=lambda: {"databases": [{"name": n, "state": s} for n, s in self.states.items()]})
        for patch in (mock.patch.object(m, "store", self.store), mock.patch.object(helper_client, "ask", self.ask),
                      mock.patch.object(m.dt, "datetime", Clock), mock.patch.object(m.shutil, "disk_usage", lambda _: mock.Mock(free=100 * 1024 ** 3))):
            patch.start()
            self.addCleanup(patch.stop)
        Clock.at = SUNDAY
        self.work = m.Maintenance(collector, self.sizes, lambda *a: self.notes.append(a))

    def ask(self, do, wait=0, **details):
        table = details.get("table")
        self.asked.append((do, details["database"], table))
        if do in ("analyze", "vacuum"):
            self.gate.wait(5)
        answer = self.answers.get((do, table))
        if isinstance(answer, Exception):
            raise answer
        return answer or {"storage": {"tables": TABLES}, "texts": {"bytes": 100}, "analyze": {"freed": None}, "vacuum": {"freed": 60}}[do]

    def wait(self, until=None):
        end = time.monotonic() + 5
        while not (until() if until else self.work.now is None):
            self.assertLess(time.monotonic(), end, "it did not end")
            time.sleep(0.005)

    def begin(self, kind="analyze", schema=None, table=None, database="sales"):
        self.work.start(database, kind, schema, table, "ada", "192.0.2.7")

    def results(self):
        return [(r[1], r[3], *r[6:]) for r in self.store.rows]

    def test_all_tables_largest_first(self):
        self.begin()
        self.wait()
        self.assertEqual(self.asked, [("storage", "sales", None)] + [("analyze", "sales", t) for t in ("events", "orders", "regions")])
        self.assertEqual(self.results(), [("analyze", t, "succeeded", None, None, "ada") for t in ("events", "orders", "regions")])
        self.assertEqual([n[:5] for n in self.notes], [("ada", "update_statistics", "started", "sales", None), ("ada", "update_statistics", "succeeded", "sales, 3 of 3 tables done", None)])
        self.sizes.measure_now.assert_not_called()

    def test_cleaning_up_is_only_for_tables_with_texts(self):
        self.begin("vacuum", "shop")
        self.wait()
        self.assertEqual(self.asked[1:], [("texts", "sales", "orders"), ("vacuum", "sales", "orders")])
        self.assertEqual(self.results(), [("vacuum", "orders", "succeeded", None, 60, "ada")])
        self.sizes.measure_now.assert_called_once_with("sales")
        self.answers["texts", "regions"] = {"bytes": 0}
        self.asked.clear()
        self.begin("vacuum", "shop", "regions")
        self.wait()
        self.assertEqual((self.asked, self.results()[-1][2]), ([("texts", "sales", "regions")], "skipped"))

    def test_not_without_free_space(self):
        self.answers["texts", "orders"] = {"bytes": 100 * 1024 ** 3}
        self.begin("vacuum", "shop", "orders")
        self.wait()
        self.assertEqual((self.asked, self.results()[0][2]), ([("texts", "sales", "orders")], "failed"))
        self.assertIn("not enough free disk space", self.notes[-1][4])

    def test_one_table_fails_and_the_others_go_on(self):
        self.answers["vacuum", "events"] = helper_client.HelperError("conflict", "Someone was changing this table.")
        self.begin("vacuum")
        self.wait()
        self.assertEqual([r[1:3] for r in self.results()], [("events", "failed"), ("orders", "succeeded")])
        self.assertEqual((self.notes[-1][2:4], self.notes[-1][4][:19]), (("failed", "sales, 1 of 2 tables done"), "1 table was not don"))
        self.answers["analyze", "events"] = helper_client.HelperError("stopped", "This database is not running.")
        self.store.rows.clear()
        self.begin()
        self.wait()                           # the others would fail too
        self.assertEqual([r[1:3] for r in self.results()], [("events", "failed")])
        self.assertIn("then stopped", self.notes[-1][3])

    def test_one_at_a_time_and_stopping(self):
        self.gate.clear()
        self.begin()
        self.wait(lambda: self.work.now["table"] == "events")
        for database in ("sales", "raw"):
            with self.assertRaises(helper_client.HelperError) as e:
                self.begin(database=database)
            self.assertEqual(e.exception.code, "busy")
        self.assertEqual(self.work.stop(), "sales")
        self.assertTrue(self.work.now["stopping"])
        self.gate.set()
        self.wait()
        self.assertEqual([r[1:3] for r in self.results()], [("events", "succeeded")])
        self.assertEqual(self.notes[-1][2:4], ("succeeded", "sales, 1 of 3 tables done, then stopped"))
        self.assertRaises(helper_client.HelperError, self.work.stop)
        self.begin("analyze", "shop", "orders")                  # and it can start again
        self.wait()
        self.assertEqual(self.results()[-1][1:3], ("orders", "succeeded"))

    def test_where_it_is_not_possible(self):
        for database, code in (("webadmin", "protected"), ("old", "stopped"), ("none", "unknown")):
            with self.assertRaises(helper_client.HelperError) as e:
                self.begin(database=database)
            self.assertEqual(e.exception.code, code)
        self.assertEqual((self.asked, self.work.now), ([], None))

    def minute(self, at):
        Clock.at = at
        self.asked.clear()
        self.work.every_minute()
        self.wait()
        return [a for a in self.asked if a[0] in ("analyze", "vacuum")]

    def test_the_schedule(self):
        self.store.jobs = {(1, "analyze"): (m.cron(0, 3), True), (1, "vacuum"): (m.cron(None, 3), True), (4, "analyze"): (m.cron(None, 3), False), (99, "analyze"): (m.cron(None, 3), True)}
        self.assertEqual(self.minute(SUNDAY + dt.timedelta(seconds=20)), [])
        ran = self.minute(SUNDAY + dt.timedelta(seconds=80))     # cleaning up first, so that the statistics are of the new columns
        self.assertEqual([a[:2] for a in ran], [("vacuum", "sales")] * 2 + [("analyze", "sales")] * 3)
        self.assertEqual({r[-1] for r in self.store.rows}, {"Schedule"})
        self.assertEqual(self.minute(SUNDAY + dt.timedelta(minutes=2)), [])
        self.assertEqual({a[0] for a in self.minute(SUNDAY + dt.timedelta(days=1, minutes=1))}, {"vacuum"})
        self.store.down = True                                   # a minute that could not be looked at is not lost
        self.assertRaises(OSError, self.minute, SUNDAY + dt.timedelta(days=2, minutes=1))
        self.store.down = False
        self.assertEqual({a[0] for a in self.minute(SUNDAY + dt.timedelta(days=2, minutes=2))}, {"vacuum"})
        self.states["sales"], count = "stopped", len(self.store.rows)
        self.assertEqual(self.minute(SUNDAY + dt.timedelta(days=3, minutes=1)), [])
        self.assertEqual([r[1:4] for r in self.results()[count:]], [(None, "skipped", "This database is not running.")])

    def test_turning_the_clock_back_does_not_repeat(self):
        self.store.jobs = {(1, "analyze"): (m.cron(None, 3), True)}
        self.assertTrue(self.minute(SUNDAY + dt.timedelta(minutes=1)))
        self.assertEqual(self.minute(SUNDAY + dt.timedelta(minutes=-50)), [])
        self.assertEqual(self.minute(SUNDAY + dt.timedelta(minutes=-49)), [])

    def test_times(self):
        self.assertEqual(m.next_time(m.cron(None, 3), SUNDAY), dt.datetime(2026, 5, 31, 3))
        self.assertEqual(m.next_time(m.cron(None, 3), dt.datetime(2026, 5, 31, 3)), dt.datetime(2026, 6, 1, 3))
        self.assertEqual(m.next_time(m.cron(0, 2), SUNDAY), dt.datetime(2026, 6, 7, 2))
        self.assertEqual(m.next_time(m.cron(6, 23), SUNDAY), dt.datetime(2026, 6, 6, 23))
        self.assertEqual([m.read_cron(m.cron(*t)) for t in ((None, 0), (0, 23))], [(None, 0), (0, 23)])

    def test_results_wait_for_the_database(self):
        self.store.down = True
        with self.assertLogs(m.log):
            self.begin("analyze", "shop", "orders")
            self.wait()
        self.assertEqual(self.store.rows, [])
        self.store.down = False
        self.work.every_minute()
        self.assertEqual(self.results(), [("analyze", "orders", "succeeded", None, None, "ada")])

    def test_when_the_portal_stops(self):
        self.gate.clear()
        self.begin()
        self.wait(lambda: self.work.now["table"] == "events")
        self.work.end()
        self.assertEqual(self.results()[0][1:3], ("events", "failed"))
        self.assertIn("restarted", self.results()[0][3])
        self.gate.set()
        self.wait()


if __name__ == "__main__":
    unittest.main()
