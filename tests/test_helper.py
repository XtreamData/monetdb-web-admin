"""The safety net: what the helper can do, and what it can never do."""
import datetime as dt
import json
import os
import re
import sys
import tempfile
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

GOOD = "a long ünique '\\ password"
TEXTS, CALLS, NOW, SESSIONS = [], [], list(QUEUE), []


def text(i, user="etl", query="select 1"):
    return (f"{i}@0", user, T, query, "p", 5)


def session(i, user="etl", login=T, host="bi02", application="Report server", peer="[192.0.2.7]:41640"):
    return (i, user, login, None, 0, 0, 0, 0, host, application, "library", peer)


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
        sessions = {row[0]: row for row in SESSIONS}
        self.rows = {h.SQL["queue"]: list(NOW), h.SQL["recent"]: [
            q[:7] + ((c[2], c[11], c[8], c[9]) if (c := sessions.get(q[1])) and c[1] == q[2] else (None,) * 4) for q in NOW], h.SQL["sessions"]: list(SESSIONS), h.SQL["log_texts"]: list(TEXTS),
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
        fresh.sign_in = mock.Mock(side_effect=h.pymonetdb.OperationalError("InvalidCredentialsException:checkCredentials:invalid credentials for user 'monetdb'"))
        self.errors = None                    # what the server log says; None: it cannot be read
        for patch in (mock.patch.object(h, "databases", fresh), mock.patch.object(h, "WAIT_SECONDS", 0),
                      mock.patch.object(h, "error_log", mock.Mock(read=lambda name: self.errors))):
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self, **request):
        return h.answer(json.dumps(request))

    def test_the_list_of_actions_and_statements_is_exactly_this(self):
        """If this fails, someone gave the helper more power. That needs a decision, not a changed test."""
        self.assertEqual(set(h.ACTIONS), {"status", "activity", "pause", "resume", "stop", "history", "history_off",
                                          "database_start", "database_stop", "database_lock", "database_release",
                                          "settings", "change_settings", "create",
                                          "database_kill", "delete", "server", "storage", "columns", "texts", "analyze", "vacuum", "server_log", "about",
                                          # decided for 0.20.0: detailed logging, always with a time limit
                                          "trace_on", "trace_off", "trace_state",
                                          # decided for 0.18.0: users, roles, schemas and rights of the databases
                                          "access", "access_rights", "access_change_rights", "access_made", "access_give_new", "access_change_roles", "access_create_user",
                                          "access_delete_user", "access_new_password", "access_create_role", "access_delete_role", "access_create_schema", "access_delete_schema"})
        self.assertEqual(list(h.MONETDB.values()), [["monetdb", "create"], ["monetdb", "start"], ["monetdb", "stop"], ["monetdb", "lock"], ["monetdb", "release"],
                                                    ["monetdb", "set"], ["monetdb", "inherit"], ["monetdb", "get", "all"], ["monetdb", "kill"],
                                                    ["monetdb", "destroy", "-f"], ["monetdb", "snapshot", "create"], ["monetdb", "snapshot", "list"]])
        self.assertEqual(set(h.DATABASE_ACTIONS), {"start", "stop", "kill", "lock", "release"})
        self.assertEqual(set(h.SETTINGS), {"memmaxsize", "nclients", "nthreads", "ncopyintothreads", "idletimeout", "readonly"})
        self.assertEqual({k: re.split(r"[ (]", v)[0] for k, v in h.SQL.items() if k not in h.access.SQL and k not in h.tracing.SQL},
                         {"role": "SET", "plan": "SET", "recent": "SELECT", "queue": "SELECT", "sessions": "SELECT", "pause": "CALL", "resume": "CALL", "stop": "CALL",
                          "log_on": "CALL", "log_off": "CALL", "log_empty": "CALL", "log_texts": "SELECT", "log_calls": "SELECT",
                          "sizes": "SELECT", "columns": "SELECT", "deleted": "SELECT", "analyze": "CALL", "vacuum": "CALL", "kept": "SELECT", "first_password": "ALTER", "add_login": "CREATE", "add_rights": "GRANT", "about": "SELECT"})
        self.assertEqual([h.SQL[k] for k in ("first_password", "add_login", "add_rights")],
                         ["ALTER USER SET ENCRYPTED PASSWORD %s USING OLD PASSWORD %s",
                          'CREATE USER "webadmin_helper" WITH ENCRYPTED PASSWORD %s NAME \'Web Admin helper\' SCHEMA "sys"',
                          'GRANT "sysadmin" TO "webadmin_helper"'])
        self.assertEqual([h.SQL[k] for k in ("pause", "resume", "stop")],
                         ["CALL sys.pause(%s, %s)", "CALL sys.resume(%s, %s)", "CALL sys.stop(%s, %s)"])
        self.assertEqual([h.SQL[k] for k in ("analyze", "vacuum")], ['CALL sys."analyze"(%s, %s)', 'CALL sys."vacuum"(%s, %s)'])
        self.assertTrue(h.SQL["queue"].endswith("FROM sys.queue('ALL')") and h.SQL["sessions"].endswith("FROM sys.sessions"))
        self.assertEqual([h.SQL["role"], h.SQL["plan"]], ["SET ROLE sysadmin", "SET optimizer = 'minimal_pipe'"])
        self.assertEqual([h.SQL[k] for k in ("log_on", "log_off", "log_empty")],
                         ["CALL sys.querylog_enable(%s)", "CALL sys.querylog_disable()", "CALL sys.querylog_empty()"])
        self.assertEqual({v.split(" FROM ")[1] for k, v in h.SQL.items() if v.startswith("SELECT") and k not in h.access.SQL and k not in h.tracing.SQL and k not in ("sizes", "columns", "deleted", "kept", "about")},
                         {"sys.queue('ALL') AS q LEFT JOIN sys.sessions AS s ON q.sessionid = s.sessionid AND q.username = s.username",
                          "sys.queue('ALL')", "sys.sessions", "sys.querylog_catalog", "sys.querylog_calls"})
        self.assertEqual(h.STATUS_COMMAND, ["monetdb", "status", "-l"])

    def test_statements_are_run_only_from_the_list(self):
        with open(os.path.join(ROOT, "helper", "helper.py")) as f:
            code = f.read()
        self.assertEqual(re.findall(r"\.execute\(([^,)]*)", code), ["SQL[key]", "SQL[key]", "access.named(SQL[key]", 'SQL["first_password"]', 'SQL["add_login"]', 'SQL["add_rights"]', 'SQL["plan"]',
                                                                             'access.named(SQL["new_password"]'])
        with open(os.path.join(ROOT, "helper", "access.py")) as f:
            self.assertNotIn(".execute(", f.read())          # see test_database_users.py for its statements
        self.assertEqual(re.findall(r"subprocess\.\w+\((\w+)", code), ["LOG_COMMAND", "STATUS_COMMAND", "SERVER_COMMAND"])
        self.assertEqual(h.SERVER_COMMAND[:3], ["monetdbd", "get", "all"])
        self.assertEqual(re.findall(r"subprocess\.\w+\((\[.*?\])", code), ["[*MONETDB[action]"])
        self.assertEqual(h.LOG_COMMAND[:3], ["monetdbd", "get", "logfile"])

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
        SESSIONS[:] = [session(1), session(2, "etl", late)]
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
                  queued(4), queued(20, "finished", finished=later)]     # 5 and 6 are forgotten already, 20 was not logged
        found = self.history(minimum_ms=60000)
        self.assertEqual([(q["id"], q["outcome"], q["run_us"]) for q in found],
                         [(2, "failed", 7000000), (3, "stopped", 7000000), (20, "ended", 7000000), (5, "failed", None), (6, "stopped", None)])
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
        self.assertEqual(self.ends(), [(2, "ended")])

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
        for i, step in enumerate(("recent", "log_calls", "log_texts"), 100):
            def runs_meanwhile(cursor, sql, args=None, i=i, step=step):
                if sql == h.SQL[step] and i not in [q[0] for q in NOW]:
                    TEXTS.append(text(i))
                    CALLS.append(call(i))
                    NOW.append(queued(i, "finished", finished=T))
                execute(cursor, sql, args)
            with mock.patch.object(FakeCursor, "execute", runs_meanwhile):
                found = self.ends()
            self.assertEqual(found + self.ends() + self.ends(), [(i, None)], step)

    def test_history_knows_the_client(self):
        SESSIONS[:] = [session(1), session(2, "ann", host=None, application=None, peer="<UNIX SOCKET>")]
        NOW[:] = [queued(1), queued(2, session=2, user="ann"), queued(3, session=3)]
        self.new()
        SESSIONS.clear()                      # session 1 runs one more query and closes at once
        NOW.append(queued(4, "finished", finished=T))
        TEXTS.extend(text(i) for i in (1, 2, 3, 4))
        CALLS.extend(call(i) for i in (1, 2, 3, 4))
        self.assertEqual([(q["id"], q["address"], q["host"], q["application"]) for q in self.history()],
                         [(1, "192.0.2.7", "bi02", "Report server"), (2, "Local socket", None, None), (3, None, None, None),
                          (4, "192.0.2.7", "bi02", "Report server")])
        SESSIONS[:] = [session(1, "ann", host="other")]         # someone else uses number 1 now
        NOW.append(queued(5, "finished", finished=T))
        self.assertEqual([(q["id"], q["host"]) for q in self.history()], [(5, "bi02")])
        with mock.patch.object(h, "REMEMBER_SECONDS", -1):
            NOW.append(queued(6, "finished", finished=T))
            self.assertEqual([(q["id"], q["host"]) for q in self.history()], [(6, None)])

    def test_history_has_statements_that_monetdb_does_not_log(self):
        NOW.clear()
        self.new()
        NOW[:] = [(1, 1, "etl", T, "finished", "create user x with password 'hunter2'", T, 1, 1), queued(2, "aborted", finished=T),
                  queued(3, "finished", user=h.LOGIN, finished=T)]
        self.assertEqual([(q["id"], q["outcome"], q["query"]) for q in self.history(60000)],
                         [(1, "ended", "create user x with password '*** (hidden, may contain a password)"), (2, "stopped", "select 1")])
        self.assertEqual(self.new(), [])

    def test_a_look_between_two_readings(self):
        """It catches what is gone before the next reading, and never makes a connection."""
        NOW.clear()
        self.new()
        known, fresh = h.databases.logs["sales"], h.databases
        connections = fresh._connect.call_count
        SESSIONS[:] = [session(1)]
        NOW[:] = [queued(1, "finished", finished=T), queued(2)]
        TEXTS.extend([text(1), text(2)])
        self.ran.clear()
        fresh.look("sales", known)
        self.assertEqual(self.ran, [(h.SQL["recent"], None)])
        NOW.clear()
        SESSIONS.clear()
        self.assertEqual([(q["id"], q["outcome"], q["host"]) for q in self.history()], [(1, "failed", "bi02"), (2, "failed", "bi02")])
        with mock.patch.object(FakeCursor, "execute", side_effect=OSError("gone")):
            with self.assertRaises(h.Refused):
                fresh.look("sales", known)
        fresh.look("sales", known)
        self.assertEqual(fresh._connect.call_count, connections)

    def test_recent_queries_stay_on_the_screen(self):
        NOW[:] = [queued(i, "finished", finished=T) for i in range(1, h.SHOW_RECENT + 11)]
        self.new()
        NOW[:] = [queued(100), queued(101, "finished", user=h.LOGIN, finished=T)]
        r = self.ask(do="activity", database="sales")
        self.assertEqual([q["tag"] for q in r["queries"]], [100, *range(11, h.SHOW_RECENT + 11)])
        self.assertEqual(set(r["queries"][0]), set(r["queries"][1]))

    def change(self, action, name="sales", locked=False, state="running", reply=(0, "", "")):
        """Asks for an action while `monetdb` is imitated. Returns the answer and the commands that were run."""
        now, ran = {"state": state, "locked": locked}, []

        def run(command, **_):
            ran.append(command)
            if isinstance(reply, Exception):
                raise reply
            if not reply[0]:
                now.update({"start": {"state": "running"}, "stop": {"state": "stopped"}, "kill": {"state": "crashed"}, "lock": {"locked": True}, "release": {"locked": False}}[command[1]])
            return mock.Mock(returncode=reply[0], stdout=reply[1], stderr=reply[2])
        h.databases.status = lambda: f"{name}:\n  state: {now['state']}\n  locked: {'yes' if now['locked'] else 'no'}\nwebadmin:\n  state: running\n  locked: no\n"
        with mock.patch.object(h.subprocess, "run", run):
            return self.ask(do="database_" + action, database=name), ran

    def test_start_stop_and_maintenance(self):
        for action, before, after in (("start", {"state": "stopped"}, ("running", False)), ("start", {"state": "crashed", "locked": True}, ("running", True)),
                                      ("stop", {}, ("stopped", False)), ("kill", {}, ("crashed", False)), ("lock", {}, ("running", True)), ("lock", {"state": "stopped"}, ("stopped", True)),
                                      ("release", {"locked": True}, ("running", False))):
            r, ran = self.change(action, **before)
            self.assertEqual((r.get("ok"), r.get("state"), r.get("maintenance")), (True, *after), (action, r))
            self.assertEqual(ran, [["monetdb", action, "sales"]])
        for action, before in (("start", {}), ("stop", {"state": "stopped"}), ("kill", {"state": "stopped"}), ("lock", {"locked": True}), ("release", {})):
            r, ran = self.change(action, **before)
            self.assertEqual((r.get("code"), ran), ("gone", []), action)

    def test_no_end_of_maintenance_while_the_first_password_works(self):
        r, ran = self.change("release", locked=True, state="stopped")
        self.assertEqual((r["code"], ran), ("stopped", []))
        h.databases.sign_in.side_effect = OSError("no answer")
        self.assertEqual(self.change("release", locked=True)[0]["code"], "failed")
        h.databases.sign_in = mock.Mock()
        r, ran = self.change("release", locked=True)
        self.assertEqual((r["code"], ran), ("first_password", []))
        h.databases.sign_in.assert_called_once_with("sales", "monetdb", "monetdb")

    def create(self, fails=lambda what: None, **change):
        """Asks for a new database while MonetDB is imitated. Returns the answer, and the commands, sign-ins and statements."""
        ran, now = [], {"password": "monetdb", "state": None}

        def note(what):
            ran.append(what)
            problem = fails(what)
            if problem:
                raise problem

        def run(command, **_):
            try:
                note(" ".join(command[1:]))
            except h.Refused as e:
                return mock.Mock(returncode=1, stdout="", stderr=str(e))
            now["state"] = {"create": "stopped", "start": "running", "stop": "stopped"}.get(command[1], now["state"])
            return mock.Mock(returncode=0, stdout="", stderr="")

        def sign_in(name, user, password):
            note(f"sign in {name} {user} " + ("first" if password == "monetdb" else "new"))
            if password != now["password"]:
                raise h.pymonetdb.OperationalError("invalid credentials")

            def execute(sql, args=()):
                note(sql.split()[0] + " " + " ".join(args))
                if sql == h.SQL["first_password"]:
                    self.assertEqual(args[1], h.hashed("monetdb"))
                    now["password"] = next(p for p in (GOOD, "x") if h.hashed(p) == args[0])
            return mock.Mock(cursor=lambda: mock.Mock(execute=execute))
        h.databases.sign_in = sign_in
        h.databases.status = lambda: STATUS + (f"new1:\n  state: {now['state']}\n  locked: yes\n" if now["state"] else "")
        with mock.patch.object(h.subprocess, "run", run), mock.patch.object(h, "own_password", lambda: "own"):
            r = self.ask(**{"do": "create", "database": "new1", "password": GOOD, "settings": {"nclients": "20"}, "monitor": True, **change})
        self.assertFalse(h.databases.busy)
        self.assertNotIn(GOOD, str(ran) + str(r))
        return r, ran

    def test_creating_a_database(self):
        r, ran = self.create()
        self.assertEqual((r["ok"], r["monitored"], "new1:" in r["status"]), (True, True, True))
        self.assertEqual(ran, ["create new1", "set nclients=20 new1", "start new1", "sign in new1 monetdb first", f"ALTER {h.hashed(GOOD)} {h.hashed('monetdb')}",
                               "sign in new1 monetdb new", f"CREATE {h.hashed('own')}", "GRANT "])
        r, ran = self.create(monitor=False, settings={})
        self.assertEqual((r["ok"], r["monitored"], ran[-1]), (True, False, "sign in new1 monetdb new"))

    def test_a_new_database_that_is_refused(self):
        for change, code in (({"database": "sales"}, "gone"), ({"database": "SALES"}, "gone"), ({"database": "webadmin"}, "protected"), ({"database": "-p"}, "invalid"),
                             ({"database": "a b"}, "invalid"), ({"database": "a\n"}, "invalid"), ({"database": "../x"}, "invalid"), ({"database": ""}, "invalid"),
                             ({"database": "a" * 64}, "invalid"), ({"database": None}, "invalid"), ({"password": "short"}, "invalid"), ({"password": "with a\nnew line"}, "invalid"),
                             ({"password": " at the start "}, "invalid"), ({"password": None}, "invalid"), ({"settings": {"nclients": "5"}}, "invalid"),
                             ({"settings": {"embedpy3": "yes"}}, "invalid"), ({"settings": {"nclients": None}}, "invalid"), ({"settings": None}, "invalid")):
            r, ran = self.create(**change)
            self.assertEqual((r.get("code"), ran), (code, []), change)

    def test_creating_a_database_can_go_wrong(self):
        r, ran = self.create(lambda what: h.Refused("x", "disk is full") if what.startswith("create") else None)
        self.assertEqual((r["error"], ran), ("disk is full", ["create new1"]))
        # Not finished: it is stopped, and never leaves maintenance mode
        for step in ("start", "sign in new1 monetdb first", "ALTER", "sign in new1 monetdb new"):
            r, ran = self.create(lambda what: h.Refused("x", "oh no") if what.startswith("start") and step == "start" else
                                 h.pymonetdb.OperationalError("oh no") if what.startswith(step) else None)
            self.assertEqual((r["code"], "oh no" in r["error"], ran[-1]), ("failed", True, "stop new1"), step)
        r, _ = self.create(lambda what: h.pymonetdb.OperationalError("oh no") if what.startswith("CREATE") else None)
        self.assertEqual((r["ok"], r["monitored"]), (True, False))

    def test_a_database_that_may_not_be_changed(self):
        for name, code in (("webadmin", "protected"), ("none", "unknown"), ("-a", "unknown"), ("*", "unknown"), ("sales old", "unknown"), (None, "unknown"), (["sales"], "unknown")):
            with mock.patch.object(h.subprocess, "run", side_effect=AssertionError("ran")):
                for action in h.DATABASE_ACTIONS:
                    self.assertEqual(self.ask(do="database_" + action, database=name)["code"], code, (action, name))
        r, ran = self.change("stop", name="-a")
        self.assertEqual((r["code"], ran), ("unknown", []))

    def test_changing_a_database_can_go_wrong(self):
        r, _ = self.change("start", state="stopped", reply=(1, "starting database 'sales'... FAILED", "start: no space left"))
        self.assertEqual((r["code"], r["error"]), ("failed", "start: no space left"))
        r, _ = self.change("stop", reply=h.subprocess.TimeoutExpired("monetdb", 1))
        self.assertEqual(r["code"], "slow")
        self.assertFalse(h.databases.busy)
        h.databases.busy.add("sales")
        r, ran = self.change("stop")
        self.assertEqual((r["code"], ran), ("busy", []))
        self.assertEqual(self.ask(do="activity", database="sales")["code"], "busy")

    def test_a_stopped_database_is_not_started_by_the_helper(self):
        self.new()
        fresh, known = h.databases, h.databases.logs["sales"]
        connections = fresh._connect.call_count
        fresh.connections["sales"].close.side_effect = OSError("broken already")
        r, _ = self.change("stop")
        self.assertTrue(r["ok"], r)
        self.assertFalse(fresh.connections)
        fresh.look("sales", known)
        with self.assertRaises(h.Refused):    # a request that was let in just before the stop
            fresh.run("sales", ("queue",))
        self.assertEqual(self.ask(do="history", database="sales", minimum_ms=0)["code"], "stopped")
        self.assertEqual(fresh._connect.call_count, connections)

    def monetdb(self, state="running", locked=False, own=None, fails=lambda command: None):
        """Imitates `monetdb` for one database with settings. Returns its state and the commands that were run."""
        now, ran = {"state": state, "locked": locked, "own": dict(own or {})}, []
        self.snapshots = ["Thu 2026-01-01 09:00:00    1.0 MiB"]

        def run(command, **_):
            ran.append(" ".join(command[1:]))
            action, problem = command[1], fails(ran)
            if action in ("set", "inherit") and now["state"] == "running":
                problem = "cannot set property on running database"
            if problem:
                if isinstance(problem, Exception):
                    raise problem
                return mock.Mock(returncode=1, stdout="", stderr=problem)
            out = ""
            if action == "get":
                rows = [("name", "-", "sales"), ("dbextra", "default", "<unset>")] + [
                    (k, "local" if k in now["own"] else "default", now["own"].get(k, "<unset>")) for k in h.SETTINGS]
                out = "     name          prop     source           value\n" + "".join(f"sales            {a}  {b}    {c}\n" for a, b, c in rows)
            elif action == "set":
                key, value = command[2].split("=")
                now["own"][key] = value
            elif command[1:3] == ["snapshot", "list"]:
                out = "name       time    size\nsales2@1    Fri 2027-01-01 10:00:00    9.0 MiB\n" + "".join(
                    f"{'sales' if not i else '     '}@{i + 1}    {x}\n" for i, x in enumerate(self.snapshots))
            elif command[1:3] == ["snapshot", "create"]:
                self.assertEqual((now["state"], now["locked"], now["own"].get("readonly")), ("running", False, "yes"))
                self.snapshots.insert(0, "Fri 2026-01-02 10:00:00    1.5 MiB")
            elif action == "destroy":
                self.assertEqual((now["state"], now["locked"]), ("stopped", True))
                now["state"] = None
            elif action == "inherit":
                now["own"].pop(command[2], None)
            else:
                now.update({"start": {"state": "running"}, "stop": {"state": "stopped"}, "lock": {"locked": True}, "release": {"locked": False}}[action])
            return mock.Mock(returncode=0, stdout=out, stderr="")
        h.databases.status = lambda: ((f"sales:\n  state: {now['state']}\n  locked: {'yes' if now['locked'] else 'no'}\n" if now["state"] else "") +
                                      "webadmin:\n  state: running\n  locked: no\n")
        patch = mock.patch.object(h.subprocess, "run", run)
        patch.start()
        self.addCleanup(patch.stop)
        return now, ran

    def set(self, new, was, **more):
        return self.ask(**{"do": "change_settings", "database": "sales", "new": new, "was": was, "restart": True, **more})

    def test_sizes_come_from_names_and_numbers_only(self):
        names = {"sys.schemas", "sys.tables", "sys.columns"}
        for key, tables in (("sizes", names | {'sys."storage"'}), ("columns", names | {'sys."storage"'}), ("kept", names | {'sys."storage"'}), ("deleted", {"sys.deltas", "sys.tables", "sys.columns"})):
            sql = h.SQL[key]
            self.assertEqual(set(re.findall(r'(?:FROM|JOIN) (\S+?)(?:\(| )', sql)), tables, key)
            self.assertNotIn(";", sql)
            self.assertNotIn("(SELECT", sql)

    def once(self, rows, deleted={}, **request):
        conn = mock.Mock()
        cur = conn.cursor.return_value
        cur.fetchall.side_effect = lambda: deleted.get(cur.execute.call_args[0][1][0], []) if cur.execute.call_args[0][0] == h.SQL["deleted"] else rows
        with mock.patch.object(h.databases, "_connect", return_value=conn):
            r = self.ask(**request)
        return r, conn

    def test_sizes_of_tables(self):
        r, conn = self.once([("shop", "orders", 10, 800, None, 40), ("shop", "new", 5, 1, 1, 1), ("raw", "orders", 7, 1, 1, 1)],
                            {"shop": [("orders", 4)], "raw": [("orders", 9)]}, do="storage", database="sales")
        self.assertEqual((r["ok"], r["tables"]), (True, [["shop", "orders", 6, 4, 800, 0, 40], ["shop", "new", 5, 0, 1, 1, 1], ["raw", "orders", 0, 9, 1, 1, 1]]))
        self.assertEqual([c[0] for c in conn.cursor.return_value.execute.call_args_list], [(h.SQL["sizes"], None), (h.SQL["deleted"], ("raw",)), (h.SQL["deleted"], ("shop",))])
        conn.close.assert_called_once()
        self.assertNotIn("sales", h.databases.connections)
        for name, code in (("webadmin", "protected"), ("old", "stopped"), ("none", "unknown")):
            r, conn = self.once([], do="storage", database=name)
            self.assertEqual((r["code"], conn.cursor.called), (code, False))

    def test_columns_of_a_table(self):
        rest = ("writable", "26/2601", 10, 4, 40, 0, 80, False, 0, True, False, None, 0)
        rows = [(*c, *rest) for c in (("id", "int", 31, 0), ("price", "decimal", 18, 2), ("note", "varchar", 200, 0), ("text", "varchar", 0, 0), ("orders_id_pkey", "oid", None, None))]
        odd = "a'); drop table x; --"
        r, conn = self.once(rows, do="columns", database="sales", schema="shop", table=odd)
        self.assertEqual([(c["name"], c["type"], c["key"]) for c in r["columns"]],
                         [("id", "int", False), ("price", "decimal(18,2)", False), ("note", "varchar(200)", False), ("text", "varchar", False), ("orders_id_pkey", "oid", True)])
        self.assertEqual(r["columns"][0], {"name": "id", "key": False, "type": "int", "mode": "writable", "location": "26/2601", "count": 10, "typewidth": 4, "columnsize": 40,
                                           "heapsize": 0, "hashes": 80, "phash": False, "imprints": 0, "sorted": True, "revsorted": False, "unique": None, "orderidx": 0})
        conn.cursor.return_value.execute.assert_called_once_with(h.SQL["columns"], ("shop", odd))
        for bad in ({"schema": None}, {"table": ""}, {"table": ["x"]}, {"schema": "x" * 1025}):
            r, conn = self.once(rows, **{"do": "columns", "database": "sales", "schema": "shop", "table": "orders", **bad})
            self.assertEqual((r["code"], conn.cursor.called), ("invalid", False))

    def maintain(self, do, columns, problem=None, **request):
        conn, ran = mock.Mock(), []
        cur = conn.cursor.return_value

        def execute(sql, args):
            ran.append((sql, args))
            cur.description = None if sql.startswith("CALL") else True
            if problem and sql.startswith("CALL"):
                raise problem
        cur.execute.side_effect = execute
        cur.fetchall.side_effect = columns
        with mock.patch.object(h.databases, "_connect", return_value=conn):
            return self.ask(**{"do": do, "database": "sales", "schema": "shop", "table": "orders", **request}), ran, conn

    def test_maintenance_of_a_table(self):
        columns = [(400, 9000, None), (800, 0, None), (400, None, None)]
        r, ran, conn = self.maintain("vacuum", [columns, [(400, 3000, None), (800, 0, None)]])
        self.assertEqual((r, ran), ({"ok": True, "freed": 6000}, [(h.SQL["kept"], ("shop", "orders")), (h.SQL["vacuum"], ("shop", "orders")), (h.SQL["kept"], ("shop", "orders"))]))
        conn.settimeout.assert_called_with(h.LONG_SECONDS)
        conn.close.assert_called_once()
        odd = "a'); drop table x; --"
        r, ran, _ = self.maintain("analyze", [columns], table=odd)
        self.assertEqual((r, ran), ({"ok": True, "freed": None}, [(h.SQL["kept"], ("shop", odd)), (h.SQL["analyze"], ("shop", odd))]))
        self.assertEqual(self.maintain("texts", [columns])[0], {"ok": True, "bytes": 9400})

    def test_maintenance_that_is_refused(self):
        for do in ("analyze", "vacuum", "texts"):
            r, ran, _ = self.maintain(do, [[]])                  # also what MonetDB's own tables give
            self.assertEqual((r["code"], len(ran)), ("gone", 1))
            for request, code in (({"database": "webadmin"}, "protected"), ({"database": "old"}, "stopped"), ({"table": None}, "invalid"), ({"schema": ""}, "invalid")):
                r, ran, _ = self.maintain(do, [], **request)
                self.assertEqual((r["code"], ran), (code, []))
        r, ran, _ = self.maintain("vacuum", [[(1, 5, "DICT")]])
        self.assertEqual((r["code"], len(ran)), ("compressed", 1))
        r, _, _ = self.maintain("vacuum", [[(1, 5, None)]], h.pymonetdb.OperationalError("25S01!TRANSACTION CONFLICT in storage_api.vacuum_col shop.orders"))
        self.assertEqual(r["code"], "conflict")
        with self.assertLogs(h.log):
            r, _, _ = self.maintain("vacuum", [[(1, 5, None)]], h.pymonetdb.OperationalError("disk is full"))
        self.assertEqual((r["code"], "disk is full" in r["error"]), ("failed", True))

    def test_settings_of_the_server(self):
        text = ("   property            value\nhostname         db01\nstatus           monetdbd[7] 11.55.11 (Dec2025-SP5) is serving this dbfarm\n"
                "listenaddr       localhost\nport             50000\ncontrol          no\npassphrase       {SHA512}abc\nsnapshotdir      <unset>\nlogfile          /a b/x.log\n")
        with mock.patch.object(h.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=text, stderr="")) as run:
            r = self.ask(do="server", listenaddr="all")
        self.assertEqual(run.call_args[0][0], h.SERVER_COMMAND)
        self.assertEqual((r["passphrase"], set(r["settings"])), (True, set(h.SERVER_SETTINGS)))
        self.assertEqual([r["settings"][k] for k in ("port", "snapshotdir", "logfile", "discovery")], ["50000", None, "/a b/x.log", None])
        self.assertNotIn("SHA512", str(r))
        for bad in (mock.Mock(returncode=1, stdout="", stderr="no"), mock.Mock(returncode=0, stdout="", stderr="")):
            with mock.patch.object(h.subprocess, "run", return_value=bad), self.assertLogs(h.log):
                self.assertEqual(self.ask(do="server")["code"], "failed")

    def test_reading_settings(self):
        self.monetdb(own={"nclients": "64"})
        r = self.ask(do="settings", database="sales")
        found = {s["name"]: (s["own"], s["value"]) for s in r["settings"]}
        self.assertEqual((found["nclients"], found["dbextra"], "name" in found), ((True, "64"), (False, None), False))
        self.assertEqual(set(r["limits"]), set(h.SETTINGS))
        self.assertEqual(self.ask(do="settings", database="*")["code"], "unknown")

    def test_changing_settings(self):
        now, ran = self.monetdb(own={"nclients": "64", "nthreads": "2"})
        r = self.set({"nclients": "80", "nthreads": None}, {"nclients": "64", "nthreads": "2"})
        self.assertEqual((r["ok"], r["state"], r["maintenance"], now["own"]), (True, "running", False, {"nclients": "80"}))
        self.assertEqual(ran, ["get all sales", "lock sales", "stop sales", "set nclients=80 sales", "inherit nthreads sales", "start sales", "release sales"])
        # What was stopped or in maintenance mode stays so
        now, ran = self.monetdb(state="stopped", locked=True)
        self.assertTrue(self.set({"readonly": "yes"}, {"readonly": None}, restart=False)["maintenance"])
        self.assertEqual((ran, now["state"]), (["get all sales", "set readonly=yes sales"], "stopped"))

    def test_settings_that_are_refused(self):
        now, ran = self.monetdb(own={"nclients": "64"})
        for new in ({"nclients": "9"}, {"nclients": "2001"}, {"nclients": 80}, {"nclients": "80 webadmin"}, {"nclients": "-1"}, {"nclients": "٨٠"}, {"nclients": "80\n"},
                    {"nclients": ""}, {"readonly": "maybe"}, {"embedpy3": "yes"}, {"dbextra": "/tmp"}, {"name": "x"}, {"loadmodules": None}, {"nclients": ["80"]},
                    {"memmaxsize": str(h.MEMORY + 1)}, {"memmaxsize": "1024"}, {}, None, ["nclients"]):
            self.assertEqual(self.set(new, dict.fromkeys(new or {}))["code"], "invalid", new)
        self.assertEqual(self.set({"nclients": "80"}, {})["code"], "invalid")
        self.assertEqual(ran, [])
        self.assertEqual(self.set({"nclients": "80"}, {"nclients": "50"})["code"], "gone")
        for restart in (False, None, "yes"):
            self.assertEqual(self.set({"nclients": "80"}, {"nclients": "64"}, restart=restart)["code"], "running")
        self.assertEqual(self.set({"nclients": "80"}, {"nclients": "64"}, database="webadmin")["code"], "protected")
        self.assertEqual((set(ran), now["own"]), ({"get all sales"}, {"nclients": "64"}))
        self.assertFalse(h.databases.busy)

    def test_old_settings_come_back(self):
        """The database does not start with the new settings: put the old ones back and start again."""
        now, ran = self.monetdb(own={"nthreads": "2"}, fails=lambda ran: "it crashed" if ran.count("start sales") == 1 and ran[-1] == "start sales" else None)
        r = self.set({"nclients": "80", "nthreads": "3"}, {"nclients": None, "nthreads": "2"})
        self.assertEqual((r["code"], "it crashed" in r["error"], "old settings are back" in r["error"]), ("failed", True, True))
        self.assertEqual(now, {"state": "running", "locked": False, "own": {"nthreads": "2"}})
        # It does not stop: nothing has changed, and maintenance mode ends
        now, ran = self.monetdb(fails=lambda ran: h.subprocess.TimeoutExpired("monetdb", 1) if ran[-1] == "stop sales" else None)
        self.assertEqual(self.set({"nclients": "80"}, {"nclients": None})["code"], "slow")
        self.assertEqual(now, {"state": "running", "locked": False, "own": {}})
        self.assertFalse(h.databases.busy)

    def delete(self, **change):
        return self.ask(**{"do": "delete", "database": "sales", "typed": "sales", **change})

    def test_deleting_a_database(self):
        for locked in (False, True):
            now, ran = self.monetdb(state="stopped", locked=locked, own={"nclients": "64"})
            r = self.delete()
            self.assertEqual((r["ok"], r["snapshot"], r["settings"]), (True, {"time": "Fri 2026-01-02 10:00:00", "size": "1.5 MiB"}, {"nclients": "64"}))
            self.assertIsNone(now["state"])
            self.assertEqual([x for x in ran if x != "lock sales" or not locked],
                             ["get all sales", "snapshot list sales"] + ["lock sales"] * (not locked) + ["set readonly=yes sales", "start sales", "release sales",
                              "snapshot create sales"] + ["lock sales"] * (not locked) + ["snapshot list sales", "stop sales", "destroy -f sales"])

    def test_a_database_that_is_not_deleted(self):
        now, ran = self.monetdb()
        for change, code in (({}, "running"), ({"typed": "Sales"}, "invalid"), ({"typed": None}, "invalid"), ({"database": "webadmin", "typed": "webadmin"}, "protected"),
                             ({"database": "*", "typed": "*"}, "unknown"), ({"database": "none", "typed": "none"}, "unknown")):
            self.assertEqual(self.delete(**change)["code"], code)
        self.assertEqual(ran, [])

    def test_no_snapshot_no_deleting(self):
        """Whatever goes wrong before the end: the database is still there, as it was."""
        for step in ("get all", "snapshot list", "lock", "set", "start", "release", "snapshot create", "stop"):
            for locked in (False, True):
                if step == "lock" and locked:
                    continue
                failed = []

                def fails(ran):
                    if ran[-1].startswith(step) and not failed:
                        failed.append(1)
                        return "oh no"
                now, ran = self.monetdb(state="stopped", locked=locked, own={"readonly": "no"}, fails=fails)
                r = self.delete()
                self.assertEqual((r["ok"], "oh no" in r["error"]), (False, True), step)
                self.assertEqual(now, {"state": "stopped", "locked": locked, "own": {"readonly": "no"}}, step)
                self.assertNotIn("destroy -f sales", ran)
                self.assertFalse(h.databases.busy)
        # MonetDB says it made a snapshot, but there is no new one, or an empty one
        for listed in ([], ["Thu 2026-01-01 09:00:00    1.0 MiB"], ["Fri 2026-01-02 10:00:00    0.0 B"]):
            now, ran = self.monetdb(state="stopped", fails=lambda ran: self.snapshots.__setitem__(slice(None), listed) if ran[-2:] == ["lock sales", "snapshot list sales"] else None)
            r = self.delete()
            self.assertEqual((r["code"], now["state"], now["locked"]), ("failed", "stopped", False), listed)
            self.assertNotIn("destroy -f sales", ran)
        # Everyone knows its password: it is not opened, not even for the snapshot
        now, ran = self.monetdb(state="stopped", locked=True)
        h.databases.sign_in = mock.Mock()
        self.assertEqual(self.delete()["code"], "first_password")
        self.assertFalse({"release sales", "destroy -f sales"} & set(ran))

    def test_no_new_connection_every_second_after_a_problem(self):
        NOW.clear()
        self.new()
        known, fresh = h.databases.logs["sales"], h.databases
        fresh.connections.clear()
        known.read_at = -100
        fresh._connect = mock.Mock(side_effect=h.Refused("maintenance", "x"))
        with mock.patch.object(h.time, "sleep", side_effect=[None] * 5 + [KeyboardInterrupt]), self.assertRaises(KeyboardInterrupt):
            fresh.keep_reading()
        self.assertEqual(fresh._connect.call_count, 1)
        self.monetdb(locked=True)
        self.assertTrue(self.ask(do="database_release", database="sales")["ok"])
        self.assertEqual(known.again_at, 0)

    def test_addresses(self):
        self.assertEqual([h.address(x) for x in ("[127.0.0.1]:41640", "[::ffff:192.0.2.7]:5", "[2001:db8::1]:9", "<UNIX SOCKET>", None, "")],
                         ["127.0.0.1", "192.0.2.7", "2001:db8::1", "Local socket", None, None])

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

    def failing(self, *failures, errors):
        """failures: (query, session, second it ended). Returns the messages, in the order of the queries."""
        at = lambda second: T + dt.timedelta(seconds=second)  # noqa: E731
        self.errors = [(at(second), name, message) for second, name, message in errors]
        SESSIONS[:] = [session(s) for s in range(1, 9)]
        for i, number, second in failures:
            NOW.append(queued(i, "finished", number, finished=at(second)))
            TEXTS.append(text(i))
        found = self.history()                # nothing yet: MonetDB may still be writing the message
        self.assertEqual([q["id"] for q in found if q["outcome"]], [])
        return [q["error"] for q in sorted(self.history(), key=lambda q: q["id"])]

    def test_error_messages(self):
        NOW.clear()
        self.new()
        self.assertEqual(self.failing((1, 1, 10), errors=[(3, "client0001", "too early"), (10, "client0007", "division by zero.")]),
                         ["division by zero."])
        # Two sessions fail in one second. Session 1 is known as client0007 by now, so there is no doubt about either
        self.assertEqual(self.failing((2, 1, 20), (3, 2, 20), errors=[(20, "client0008", "for 2"), (20, "client0007", "for 1")]),
                         ["for 1", "for 2"])
        # Two unknown sessions: say so, unless the message is the same
        self.assertEqual(self.failing((4, 3, 30), (5, 4, 30), errors=[(30, "client0009", "a"), (30, "client0010", "b")]),
                         ["One of these: a | b"] * 2)
        self.assertEqual(self.failing((6, 5, 40), (7, 6, 40), errors=[(40, "client0011", "a"), (41, "client0012", "a")]), ["a", "a"])
        # MonetDB does not write a line again that repeats the one before
        self.assertEqual(self.failing((8, 1, 55), errors=[(50, "client0007", "again")]), ["again"])
        self.assertEqual(self.failing((9, 7, 65), errors=[(50, "client0007", "not mine")]), [None])
        # Secrets stay hidden, and being stopped is no reason to fail
        self.assertEqual(self.failing((10, 1, 70), errors=[(70, "client0001", "Query with tag 5 received stop signal"),
                                                        (70, "client0007", "wrong password 'hunter2'")]),
                         ["wrong password '*** (hidden, may contain a password)"])

    def test_without_the_server_log_failures_still_arrive(self):
        NOW[:] = [queued(1)]
        TEXTS.append(text(1))
        self.new()
        NOW[:] = [queued(1, "finished", finished=T)]
        r = self.ask(do="history", database="sales", minimum_ms=0)
        self.assertEqual((r["messages"], [(q["outcome"], q["error"]) for q in r["queries"]]), (False, [("failed", None)]))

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


LOG = """\
2026-12-25 15:59:58 MSG testdb[519171]: # MonetDB/SQL module loaded
2026-12-25 16:00:01 ERR testdb[519171]: #client0488: div_typeswitchloop: ERROR: 22012!division by zero.
2026-12-25 16:00:01 ERR testdb[519171]: #client0488: createExceptionInternal: ERROR: MALException:batcalc./:22012!division by zero.
2026-12-25 16:00:02 ERR sales[519172]: #client0500: createExceptionInternal: ERROR: MALException:batcalc./:22012!of another database
2026-12-25 17:07:20 ERR testdb[519171]: #client0510: createExceptionInternal: ERROR: SQLException:assert:40002!INSERT INTO: UNIQUE constraint 'users.name_unique' violated
2026-12-25 17:07:21 ERR testdb[519171]: message repeated 3 times: #client0556: createExceptionInternal: ERROR: MALException:mal.interpreter:Query with tag 18591 received stop signal
2026-12-25 17:07:22 ERR testdb[519171]: #client0557: createExceptionInternal: ERROR: SQLException:sql:42000!first line
2026-12-25 17:07:22 ERR testdb[519171]: #client0557: createExceptionInternal: ERROR: second line
"""


class ServerLog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "merovingian.log")
        self.write(LOG)
        self.log = h.ErrorLog()
        self.log.where = lambda: self.path
        self.addCleanup(self.log.close)

    def write(self, text):
        with open(self.path, "a") as f:
            f.write(text)

    def messages(self):
        return [e[2] for e in self.log.read("testdb")]

    def test_reads_only_errors_of_this_database(self):
        when = dt.datetime.fromtimestamp(dt.datetime(2026, 12, 25, 16, 0, 1).timestamp(), dt.timezone.utc).replace(tzinfo=None)
        self.assertEqual(self.log.read("testdb"), [(when + dt.timedelta(seconds=s), name, message) for s, name, message in (
            (0, "client0488", "division by zero."),
            (4039, "client0510", "INSERT INTO: UNIQUE constraint 'users.name_unique' violated"),
            (4040, "client0556", "Query with tag 18591 received stop signal"),
            (4041, "client0557", "first line second line"))])
        self.assertEqual(list(self.log.errors), ["testdb"])

    def test_follows_the_log_through_half_lines_and_a_new_file(self):
        self.assertEqual(len(self.messages()), 4)
        line = "2026-12-25 18:00:00 ERR testdb[1]: #client0001: createExceptionInternal: ERROR: SQLException:sql:42000!"
        self.write(line + "ha")
        self.assertEqual(len(self.messages()), 4)
        self.write("lf\n")
        self.assertEqual(self.messages()[4:], ["half"])
        self.write(line + "last of the old file\n")
        os.rename(self.path, self.path + ".1")
        self.write(line + "first of the new file\n")
        self.assertEqual(self.messages()[5:], ["last of the old file", "first of the new file"])

    def test_starts_near_the_end_of_a_long_log(self):
        self.write(("x" * 99 + "\n") * 5000 + LOG)
        self.assertEqual(len(self.messages()), 4)

    def test_a_log_that_cannot_be_read(self):
        os.remove(self.path)
        self.assertIsNone(self.log.read("testdb"))
        self.write(LOG)
        self.assertIsNone(self.log.read("testdb"))              # it does not try again at once
        self.log.failed_at -= self.log.AGAIN
        self.assertEqual(len(self.messages()), 4)


if __name__ == "__main__":
    unittest.main()
