"""The safety net: what the helper can do, and what it can never do."""
import datetime as dt
import json
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "helper"))
import helper as h  # noqa: E402

T = dt.datetime(2026, 1, 1, 10, 0)
STATUS = """sales:
  connection uri: mapi:monetdb://db01:50000/sales
  state: running
  locked: no
old:
  state: stopped
webadmin:
  state: running
"""
QUEUE = [(7, 1, "etl", T, "running", "insert into x select 1", None, 4, 100),
         (8, 2, "ann", T, "finished", "ALTER USER bob WITH PASSWORD 'hunter2'", T, 1, 1),
         (9, 3, h.LOGIN, T, "running", "SELECT ...", None, 1, 1)]

TEXTS, CALLS, NOW, SESSIONS = [], [], list(QUEUE), []


def text(i, user="etl", query="select 1"):
    return (f"{i}@0", user, T, query, "p", 5)


def queued(tag, status="running", session=1, user="etl", finished=None, started=T):
    return (tag, session, user, started, status, "select 1", finished, 1, 1)


def call(i):
    return (f"{i}@0", T, T, 5, 1000, 10, 50, 0)


class FakeCursor:
    description, arraysize = True, 1

    def __init__(self, ran):
        self.ran, self.rows = ran, []

    def execute(self, sql, args=None):
        self.ran.append((sql, args))
        self.rows = {h.SQL["queue"]: list(NOW), h.SQL["sessions"]: list(SESSIONS), h.SQL["log_texts"]: list(TEXTS),
                     h.SQL["log_calls"]: list(CALLS)}.get(sql, [])
        if sql == h.SQL["log_empty"]:
            TEXTS.clear()
            CALLS.clear()

    def fetchall(self):
        return self.rows


class Helper(unittest.TestCase):
    def setUp(self):
        TEXTS.clear()
        CALLS.clear()
        SESSIONS.clear()
        NOW[:] = QUEUE
        self.ran = []
        conn = mock.Mock()
        conn.cursor = lambda: FakeCursor(self.ran)
        fresh = h.Databases()
        fresh._connect = mock.Mock(return_value=conn)
        fresh.status = lambda: STATUS
        patch = mock.patch.object(h, "databases", fresh)
        patch.start()
        self.addCleanup(patch.stop)

    def ask(self, **request):
        return h.answer(json.dumps(request))

    def test_the_list_of_actions_and_statements_is_exactly_this(self):
        """If this fails, someone gave the helper more power. That needs a decision, not a changed test."""
        self.assertEqual(set(h.ACTIONS), {"status", "activity", "pause", "resume", "stop", "history", "history_off"})
        self.assertEqual({k: re.split(r"[ (]", v)[0] for k, v in h.SQL.items()},
                         {"role": "SET", "queue": "SELECT", "sessions": "SELECT", "pause": "CALL", "resume": "CALL", "stop": "CALL",
                          "log_on": "CALL", "log_off": "CALL", "log_empty": "CALL", "log_texts": "SELECT", "log_calls": "SELECT"})
        self.assertEqual([h.SQL[k] for k in ("pause", "resume", "stop")],
                         ["CALL sys.pause(%s, %s)", "CALL sys.resume(%s, %s)", "CALL sys.stop(%s, %s)"])
        self.assertTrue(h.SQL["queue"].endswith("FROM sys.queue('ALL')") and h.SQL["sessions"].endswith("FROM sys.sessions"))
        self.assertEqual([h.SQL[k] for k in ("log_on", "log_off", "log_empty")],
                         ["CALL sys.querylog_enable(%s)", "CALL sys.querylog_disable()", "CALL sys.querylog_empty()"])
        self.assertEqual({v.split(" FROM ")[1] for v in h.SQL.values() if v.startswith("SELECT")},
                         {"sys.queue('ALL')", "sys.sessions", "sys.querylog_catalog", "sys.querylog_calls"})
        self.assertEqual(h.STATUS_COMMAND, ["monetdb", "status", "-l"])

    def test_statements_are_run_only_from_the_list(self):
        with open(os.path.join(ROOT, "helper", "helper.py")) as f:
            code = f.read()
        self.assertEqual(re.findall(r"\.execute\(([^,)]*)", code), ['SQL["role"]', "SQL[key]"])
        self.assertEqual(re.findall(r"subprocess\.\w+\((\w+)", code), ["STATUS_COMMAND"])

    def test_sql_from_the_portal_is_never_run(self):
        for r in ({"do": "sql", "sql": "drop table x"}, {"do": "activity", "database": "sales; drop table x"},
                  {"do": "activity", "database": "sales", "sql": "drop table x"}, {"do": "stop", "database": "sales", "tag": "7); drop table x", "user": "etl", "started": "x"},
                  {"do": "stop", "database": "sales", "tag": 7, "user": "etl'); drop table x; --", "started": T.isoformat() + "Z"}):
            self.ask(**r)
        self.assertFalse([x for x in self.ran if "drop" in str(x).lower()])
        self.assertFalse([x for x in self.ran if x[0].startswith("CALL")])
        for junk in ("", "[]", "null", "{", '{"do": ["stop"]}', '{"do": {}}'):
            self.assertFalse(h.answer(junk)["ok"], junk)

    def test_stop_only_a_query_that_is_still_the_same(self):
        good = dict(do="stop", database="sales", tag=7, user="etl", started=T.isoformat() + "Z")
        for change in ({"tag": 8}, {"tag": 9, "user": h.LOGIN}, {"tag": 99}, {"user": "ann"}, {"started": "2025-01-01T00:00:00Z"}, {"tag": True}):
            self.assertFalse(self.ask(**{**good, **change})["ok"], change)
        self.assertFalse([x for x in self.ran if x[0].startswith("CALL")])
        self.assertTrue(self.ask(**good)["ok"])
        self.assertEqual([x for x in self.ran if x[0].startswith("CALL")], [("CALL sys.stop(%s, %s)", (7, "etl"))])

    def test_portal_database_and_stopped_databases(self):
        self.assertEqual(self.ask(do="activity", database="webadmin")["code"], "protected")
        self.assertEqual(self.ask(do="stop", database="webadmin", tag=1, user="x", started="x")["code"], "protected")
        self.assertEqual(self.ask(do="activity", database="old")["code"], "stopped")
        self.assertEqual(self.ask(do="activity", database="none")["code"], "unknown")
        self.assertFalse(self.ran)

    def history(self, minimum_ms=0):
        r = self.ask(do="history", database="sales", minimum_ms=minimum_ms)
        self.assertTrue(r["ok"], r)
        return r["queries"]

    def new(self):
        return [q["id"] for q in self.history()]

    def ends(self):
        return [(q["id"], q["outcome"]) for q in self.history()]

    def test_history_gives_each_query_once(self):
        NOW[:] = [queued(1), queued(3, user="ann")]
        TEXTS.extend([text(1), text(2, h.LOGIN), text(3, "ann", "alter user x with password 'hunter2'")])
        CALLS.extend([call(1), call(2), call(3)])
        found = self.history()
        self.assertEqual([q["id"] for q in found], [1, 3])
        self.assertNotIn("hunter2", json.dumps(found))
        self.assertEqual(self.ran[0], (h.SQL["log_on"], (0,)))
        self.assertEqual(self.new(), [])
        CALLS.append(call(1))
        self.assertEqual(self.new(), [1])
        CALLS[:] = [call(3)]                  # someone else emptied the log
        self.assertEqual(self.new(), [3])

    def test_history_empties_a_long_log_and_keeps_texts_of_running_queries(self):
        NOW[:] = [queued(9)]
        TEXTS.append(text(9))
        CALLS.extend(call(9) for _ in range(h.EMPTY_AT))
        self.assertEqual(len(self.new()), h.EMPTY_AT)
        self.assertFalse(CALLS)
        CALLS.append(call(9))                 # its text is no longer in MonetDB's log
        self.assertEqual(self.new(), [9])

    def test_history_knows_the_session(self):
        late = T + dt.timedelta(minutes=5)
        SESSIONS[:] = [(1, "etl", T), (2, "ann", late)]
        NOW[:] = [queued(1), queued(2, session=2)]     # session number 2 is used by someone else now
        TEXTS.extend([text(1), text(2), text(3)])
        CALLS.extend([call(1), call(2), call(3)])
        self.assertEqual([(q["id"], q["session"], q["login"]) for q in self.history()], [(1, 1, T.isoformat() + "Z"), (2, 2, None)])
        NOW.append(queued(3, "finished", finished=T))  # it started after the queue was read, so it comes a moment later
        self.assertEqual([(q["id"], q["session"], q["outcome"]) for q in self.history()], [(3, 1, None)])
        self.assertEqual(self.new(), [])

    def test_history_knows_what_failed_or_was_stopped(self):
        later = T + dt.timedelta(seconds=7)
        TEXTS.extend(text(i) for i in range(1, 7))
        NOW[:] = [queued(i) for i in range(1, 6)] + [queued(6, "stopping"), queued(20)]
        self.assertEqual(self.ends(), [])
        CALLS.append(call(1))
        NOW[:] = [queued(1, "finished", finished=later), queued(2, "finished", finished=later), queued(3, "aborted", finished=later),
                  queued(4), queued(20, "finished", finished=later)]     # 5 and 6 are forgotten already, 20 started before logging
        found = self.history(minimum_ms=60000)
        self.assertEqual([(q["id"], q["outcome"], q["run_us"]) for q in found],
                         [(2, "failed", 7000000), (3, "stopped", 7000000), (5, "failed", None), (6, "stopped", None)])
        self.assertEqual(self.ends(), [])

    def test_history_does_not_call_a_query_failed_because_the_log_was_emptied(self):
        TEXTS.extend([text(1), text(2)])
        CALLS.extend(call(1) for _ in range(h.EMPTY_AT))
        NOW[:] = [queued(1), queued(2)]
        execute = FakeCursor.execute

        def ends_meanwhile(cursor, sql, args=None):
            if sql == h.SQL["log_empty"]:
                NOW[1] = queued(2, "finished", finished=T)
            execute(cursor, sql, args)
        with mock.patch.object(FakeCursor, "execute", ends_meanwhile):
            self.new()
        self.assertEqual(self.ends(), [])

    def test_history_does_not_judge_what_ended_before_it_started(self):
        TEXTS.extend([text(1), text(2)])      # 1 was too fast for the limit of an earlier version
        CALLS.append(call(2))
        NOW[:] = [queued(1, "finished", finished=T), queued(2, "finished", finished=T)]
        self.assertEqual(self.ends(), [(2, None)])
        self.assertEqual(self.ends(), [])

    def test_history_keeps_a_query_that_runs_while_the_log_is_read(self):
        """Whatever the moment between two steps, a short query must arrive, once and as finished."""
        self.new()
        execute = FakeCursor.execute
        for i, step in enumerate(("queue", "sessions", "log_calls", "log_texts"), 100):
            def runs_meanwhile(cursor, sql, args=None, i=i, step=step):
                if sql == h.SQL[step] and i not in [q[0] for q in NOW]:
                    TEXTS.append(text(i))
                    CALLS.append(call(i))
                    NOW.append(queued(i, "finished", finished=T))
                execute(cursor, sql, args)
            with mock.patch.object(FakeCursor, "execute", runs_meanwhile):
                found = self.ends()
            self.assertEqual(found + self.ends() + self.ends(), [(i, None)], step)

    def test_history_starts_again_after_a_restart(self):
        NOW[:] = [queued(1)]
        TEXTS.append(text(1))
        self.assertEqual(self.ends(), [])
        NOW[:] = [queued(1, "finished", finished=T)]
        self.assertEqual(self.ends(), [(1, "failed")])
        conn = mock.Mock()
        conn.cursor = lambda: FakeCursor(self.ran)
        h.databases.connections["sales"] = conn       # the numbers of MonetDB start at 1 again
        CALLS.append(call(1))
        self.assertEqual(self.ends(), [(1, None)])

    def test_history_off(self):
        self.new()
        self.ran.clear()
        self.assertTrue(self.ask(do="history_off", database="sales")["ok"])
        self.assertEqual(self.ran, [(h.SQL["log_off"], None), (h.SQL["log_empty"], None)])
        self.assertFalse(self.ask(do="history_off", database="webadmin")["ok"])

    def test_history_checks_its_request(self):
        for bad in ({"database": "webadmin"}, {"minimum_ms": "0); drop table x"}, {"minimum_ms": -1}, {"minimum_ms": None}):
            self.assertFalse(self.ask(**{"do": "history", "database": "sales", "minimum_ms": 0, **bad})["ok"], bad)
        self.assertFalse(self.ran)

    def test_passwords_are_hidden(self):
        r = self.ask(do="activity", database="sales")
        self.assertEqual([q["tag"] for q in r["queries"]], [7, 8])              # not the helper's own
        self.assertNotIn("hunter2", json.dumps(r))
        for q in ("create user x with password 'a''b' name 'x'", "ALTER USER SET\nENCRYPTED PassWord 'a' USING OLD PASSWORD 'b'",
                  "select 'a' as password", "update t set api_key = 'a'", "create remote table r (i int) on 'mapi:x' with user 'u' password 'a'"):
            self.assertNotIn("'a", h.hide_secrets(q), q)
        self.assertEqual(h.hide_secrets("select 'a' from t"), "select 'a' from t")
        self.assertIsNone(h.hide_secrets(None))


if __name__ == "__main__":
    unittest.main()
