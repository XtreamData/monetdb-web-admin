"""Detailed logging: what is turned on, and that it always ends."""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "helper"), os.path.join(HERE, "..", "app")]
import detailed  # noqa: E402
import helper as h  # noqa: E402
import helper_client  # noqa: E402
import tracing  # noqa: E402

GB = 1024 ** 3


class FakeMonet:
    """The levels are kept in memory, so they are gone after a restart."""

    def __init__(self):
        self.levels, self.stopped, self.broken, self.flushed = {}, False, False, 0

    def check(self, name):
        if name == "webadmin":
            raise h.Refused("protected", "This is the portal's own database.")
        if self.stopped:
            raise h.Refused("stopped", "This database is not running.")

    def lock(self, name):
        return mock.MagicMock()

    def run(self, name, *steps):
        if self.broken:
            raise h.Refused("failed", "MonetDB did not accept this.")
        for key, in steps:
            if key == "traced":
                return [[(p,) for p in self.levels]]
            if key == "trace_flush":
                self.flushed += 1
            elif key.startswith("trace_"):
                self.levels[key[6:]] = 1
            else:
                self.levels.pop(key[8:], None)


class FakeStore:
    def __init__(self):
        self.rows, self.down = [], False

    def detailed_logging(self, limit):
        if self.down:
            raise OSError("down")
        return [dict(r) for r in sorted(self.rows, key=lambda r: r["ended"] is not None)][:limit]

    def add_detailed_logging(self, r):
        if self.down:
            raise OSError("down")
        self.rows.append(dict(r))

    def end_detailed_logging(self, token, when, why):
        for r in self.rows:
            if r["token"] == token:
                r.update(ended=when, why=why)

    def remove_detailed_logging(self, token):
        self.rows = [r for r in self.rows if r["token"] != token]


class Detailed(unittest.TestCase):
    def setUp(self):
        self.db, self.store, self.notes, self.clock, self.disk = FakeMonet(), FakeStore(), [], 1000.0, [100 * GB, 40 * GB, 60 * GB]
        self.lost = False
        self.new_helper()
        self.portal = detailed.Detailed(lambda *a: self.notes.append(a))
        for patch in (mock.patch.object(tracing.shutil, "disk_usage", lambda path: mock.Mock(total=self.disk[0], used=self.disk[1], free=self.disk[2])),
                      mock.patch.object(tracing.time, "monotonic", lambda: self.clock), mock.patch.object(detailed, "store", self.store),
                      mock.patch.object(detailed.helper_client, "ask", self.ask)):
            patch.start()
            self.addCleanup(patch.stop)

    def new_helper(self):
        self.traces = tracing.Tracing(self.db, "/")

    def ask(self, do, wait=0, **request):
        with mock.patch.object(h, "traces", self.traces):
            answer = h.answer(json.dumps({"do": do, **request}))
        if self.lost:
            raise helper_client.HelperError("no_helper", "The helper does not answer.")
        if not answer.pop("ok"):
            raise helper_client.HelperError(answer["code"], answer["error"])
        return json.loads(json.dumps(answer))

    def start(self, kind="queries", database="sales", minutes=15):
        self.portal.start(database, kind, minutes, "ada")

    def test_never_logs_statements_or_passwords(self):
        self.assertFalse({"SQL_EXECUTION", "LOADER", "SQL_PARSER"} & set(tracing.PARTS))
        self.assertEqual({s.split("(")[0] for k, s in tracing.SQL.items() if k != "traced"}, {"CALL logging.setcomplevel", "CALL logging.resetcomplevel", "CALL logging.flush"})
        self.assertEqual(set(detailed.KINDS), set(tracing.KINDS))

    def test_ends_after_the_time(self):
        self.start()
        self.assertEqual(set(self.db.levels), {"ALGO", "ACCELERATOR"})
        self.clock += 15 * 60 - 1
        self.traces.look(True)
        self.portal.look()
        self.assertTrue(self.portal.current)
        self.clock += 1
        self.traces.look(False)
        self.assertEqual((self.db.levels, self.db.flushed), ({}, 1))
        self.portal.look()
        self.assertEqual((self.portal.current, self.store.rows[0]["why"]), (None, "time"))
        self.assertEqual(self.notes, [("Schedule", "detailed_logging_off", "sales: Slow queries. It ended because the time was over")])

    def test_stop(self):
        self.start("files")
        self.assertEqual(self.portal.stop("bob"), "sales")
        self.assertEqual((self.db.levels, self.store.rows[0]["why"], self.portal.stop("bob")), ({}, "user:bob", None))
        self.assertEqual(self.notes, [("bob", "detailed_logging_off", "sales: Files and memory")])

    def test_one_at_a_time_and_only_what_is_allowed(self):
        self.start()
        with self.assertRaises(helper_client.HelperError) as e:
            self.start(database="shop")
        self.assertEqual((e.exception.code, len(self.store.rows)), ("busy", 1))
        self.portal.stop("ada")
        for request, code in (({"database": "webadmin"}, "protected"), ({"minutes": 61}, "invalid"), ({"minutes": 0}, "invalid"), ({"minutes": True}, "invalid"), ({"kind": "SQL_EXECUTION"}, "invalid"),
                              ({"kind": ["queries"]}, "invalid")):
            with mock.patch.object(h, "traces", self.traces):
                answer = h.answer(json.dumps({"do": "trace_on", "database": "sales", "kind": "queries", "minutes": 5, "token": "x", **request}))
            self.assertEqual(answer["code"], code)
        self.assertEqual(self.db.levels, {})

    def test_a_full_disk(self):
        self.disk[2] = 9 * GB
        with self.assertRaises(helper_client.HelperError):
            self.start()
        self.assertEqual((self.store.rows, self.db.levels), ([], {}))
        self.disk[2] = 60 * GB
        self.start()
        self.disk[1] += 5 * GB
        self.traces.look(False)
        self.portal.look()
        self.assertEqual((self.db.levels, self.store.rows[0]["why"]), ({}, "disk"))

    def test_the_database_restarts_or_stops(self):
        self.start()
        self.db.levels.clear()
        self.traces.look(True)
        self.portal.look()
        self.start()
        self.db.stopped = True
        self.clock += 3600
        self.traces.look(False)
        self.portal.look()
        self.assertEqual([r["why"] for r in self.store.rows], ["database", "database"])

    def test_tries_again_until_it_is_off(self):
        self.start()
        self.clock += 3600
        self.db.broken = True
        with self.assertRaises(h.Refused):
            self.traces.look(False)
        self.assertTrue(self.traces.active)
        self.db.broken = False
        self.traces.look(False)
        self.assertEqual((self.traces.active, self.db.levels), (None, {}))

    def test_the_helper_or_the_portal_restarts(self):
        self.start()
        self.new_helper()                     # it knows nothing, but MonetDB still writes
        self.assertTrue(self.db.levels)
        self.portal = detailed.Detailed(lambda *a: self.notes.append(a))
        self.portal.look()
        self.assertEqual((self.db.levels, self.portal.current, self.store.rows[0]["why"]), ({}, None, "helper"))

    def test_an_answer_that_got_lost(self):
        self.lost = True
        with self.assertRaises(helper_client.HelperError):
            self.start()
        self.lost = False
        self.portal.look()
        self.assertEqual((self.portal.current["database"], set(self.db.levels)), ("sales", {"ALGO", "ACCELERATOR"}))         # it is on, and known

    def test_nothing_is_on_without_being_stored(self):
        self.store.down = True
        with self.assertRaises(OSError):
            self.start()
        self.assertEqual(self.db.levels, {})


if __name__ == "__main__":
    unittest.main()
