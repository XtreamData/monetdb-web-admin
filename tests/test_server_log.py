"""Reading MonetDB's server log backwards. The lines are as MonetDB writes them."""
import datetime as dt
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "helper"))
import helper as h  # noqa: E402
import server_log as s  # noqa: E402

LOG = """2026-12-23 23:31:47 MSG merovingian[42]: Merovingian 11.55.11 (Dec2025-SP5) starting
2026-12-23 23:31:47 MSG merovingian[42]: accepting connections on TCP socket localhost:50000
2026-12-24 08:00:00 MSG merovingian[42]: starting database 'sales', up min/avg/max: 2s/2s/2s, crash average: 0.00 0.00 0.00 (1-1=0)
2026-12-24 08:00:00 MSG sales[70]: arguments: /usr/bin/mserver5 --dbpath=/farm/sales
2026-12-24 08:00:00 MSG sales[70]: # MonetDB 5 server v11.55.11 (Dec2025-SP5)
2026-12-24 08:00:00 MSG sales[70]: # Serving database 'sales', using 4 threads
2026-12-24 08:00:01 MSG sales[70]: # MonetDB/SQL module loaded
2026-12-24 09:00:00 ERR sales[70]: #client0412: div_typeswitchloop: ERROR: 22012!division by zero.
2026-12-24 09:00:00 ERR sales[70]: #client0412: createExceptionInternal: ERROR: MALException:batcalc./:22012!division by zero.
2026-12-24 09:00:10 MSG control[42]: (local): served status list
2026-12-24 09:01:10 MSG control[42]: message repeated 4 times: (local): served status list
2026-12-24 09:02:00 ERR sales[70]: #client0413: createExceptionInternal: ERROR: MALException:batcalc./:22012!division by zero.
2026-12-24 09:03:00 ERR sales[70]: #client0414: createExceptionInternal: ERROR: InvalidCredentialsException:checkCredentials:invalid credentials for user 'report'
2026-12-24 09:04:00 ERR sales[70]: #client0415: createExceptionInternal: ERROR: ParseException:SQLparser:42000!syntax error in: "alter user x with password 'hunter2 is
my password'"
2026-12-24 09:05:00 MSG control[42]: (local): released database 'sales'
2026-12-24 10:00:00 ERR other[80]: #client0001: createExceptionInternal: ERROR: SQLException:sql.trans:2DM30!ROLLBACK: not allowed
2026-12-24 10:30:00 MSG merovingian[42]: database 'other' has crashed after start on 2026-12-24 08:00:00, attempting restart
2026-12-24 11:00:00 MSG sales[70]: # mserver5 exiting
"""


class ServerLog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "merovingian.log")
        self.write(LOG)

    def write(self, text, mode="w"):
        with open(self.path, mode) as f:
            f.write(text)

    def read(self, *args, **kw):
        return s.read(self.path, *args, **kw)

    def texts(self, *args, **kw):
        return [(e["kind"], e["source"], e["text"], e["count"]) for e in self.read(*args, **kw)["entries"]]

    def test_what_is_shown(self):
        r = self.read()
        self.assertEqual(self.texts(), [
            ("start", "sales", "mserver5 exiting", 1),
            ("error", None, "database 'other' has crashed after start on 2026-12-24 08:00:00, attempting restart", 1),
            ("error", "other", "ROLLBACK: not allowed", 1),
            ("other", None, "(local): released database 'sales'", 1),
            ("error", "sales", "syntax error in: \"alter user x with password '*** (hidden, may contain a password)", 1),
            ("error", "sales", "invalid credentials for user 'report'", 1),
            ("error", "sales", "division by zero.", 2),
            ("start", "sales", "MonetDB 5 server v11.55.11 (Dec2025-SP5)", 1),
            ("start", None, "starting database 'sales', up min/avg/max: 2s/2s/2s, crash average: 0.00 0.00 0.00 (1-1=0)", 1),
            ("start", None, "Merovingian 11.55.11 (Dec2025-SP5) starting", 1)])
        self.assertEqual((r["routine"], r["before"], r["size"]), (6, None, len(LOG)))
        self.assertNotIn("hunter2", json.dumps(r))
        division = r["entries"][6]
        self.assertEqual((division["connections"], division["connection"], len(division["lines"])), (2, None, 3))
        self.assertIn("div_typeswitchloop", division["lines"][0])                  # the original lines, oldest first
        self.assertEqual(len(r["entries"][7]["lines"]), 4)
        self.assertEqual(r["first"], s.iso(s.utc("2026-12-23 23:31:47")))

    def test_choices(self):
        self.assertEqual({e[0] for e in self.texts("errors")}, {"error"})
        self.assertEqual({e[0] for e in self.texts("starts")}, {"start"})
        self.assertIn(("routine", None, "(local): served status list", 5), self.texts("all"))
        self.assertEqual({e[1] for e in self.texts("all", "other")}, {"other"})
        self.assertEqual({e[1] for e in self.texts("all", "")}, {None})
        self.assertEqual(self.texts("useful", None, "ZERO"), [("error", "sales", "division by zero.", 2)])
        self.assertEqual(self.texts("errors", since=s.utc("2026-12-24 10:00:00"))[-1][2], "ROLLBACK: not allowed")
        self.assertEqual(self.texts(source="none"), [])

    def test_page_by_page_loses_nothing(self):
        at = dt.datetime(2026, 12, 25)
        lines = [f"{at + dt.timedelta(seconds=i // 3):%Y-%m-%d %H:%M:%S} ERR sales[1]: #client{i}: createExceptionInternal: ERROR: SQLException:x:42000!problem {i}\n" for i in range(1000)]
        self.write("".join(lines))
        for chunk in (97, 4096, 10 ** 6):                       # however the pieces fall
            with mock.patch.object(s, "CHUNK", chunk):
                seen, before = [], None
                while True:
                    r = self.read(before=before)
                    seen += [e["text"] for e in r["entries"]]
                    self.assertLessEqual(len(r["entries"]), s.MOST + 3)
                    before = r["before"]
                    if before is None:
                        break
                self.assertEqual(seen, [f"problem {i}" for i in reversed(range(1000))])

    def test_a_huge_log_is_read_in_parts(self):
        self.write("2026-12-24 09:00:10 MSG control[42]: (local): served status list\n" * 5000, "a")
        with mock.patch.object(s, "FURTHEST", 100000), mock.patch.object(s, "CHUNK", 10000):
            r, steps = self.read(), 1
            while not r["entries"]:
                self.assertIsNotNone(r["before"])
                r, steps = self.read(before=r["before"]), steps + 1
        self.assertGreater(steps, 3)
        self.assertEqual(r["entries"][0]["text"], "mserver5 exiting")

    def test_odd_files(self):
        self.write("")
        self.assertEqual((self.read()["entries"], self.read()["first"]), ([], None))
        self.write("no time\n\xff\n\n2026-12-24 09:00:10 MSG sales[1]: a")
        self.assertEqual(self.texts(), [("other", "sales", "a", 1)])
        self.assertEqual(self.read(before=10 ** 9)["entries"][0]["text"], "a")

    def test_speed(self):
        self.write(LOG * 12000)                                 # about 25 MB
        began = time.monotonic()
        self.read("errors", None, "nothing like this")
        self.assertLess(time.monotonic() - began, s.LONGEST_SECONDS + 3)

    def test_through_the_helper(self):
        good = {"do": "server_log", "show": "errors", "source": None, "text": "", "since": None, "before": None}
        with mock.patch.object(h.error_log, "where", lambda: self.path):
            r = h.answer(json.dumps(good))
            self.assertEqual((r["ok"], r["path"], len(r["entries"])), (True, self.path, 5))
            for wrong in ({"show": "x"}, {"source": "../x"}, {"source": 5}, {"text": None}, {"text": "x" * 201}, {"since": "x"}, {"since": 5}, {"before": -1}, {"before": True}, {"path": "/etc/passwd", "show": None}):
                self.assertEqual(h.answer(json.dumps({**good, **wrong}))["code"], "invalid", wrong)
            self.assertEqual(h.answer(json.dumps({**good, "path": "/etc/passwd"}))["path"], self.path)       # it reads this file only
        with mock.patch.object(h.error_log, "where", lambda: "/nowhere"), self.assertLogs(h.log):
            self.assertEqual(h.answer(json.dumps(good))["code"], "failed")
        with open(os.path.join(os.path.dirname(h.__file__), "server_log.py")) as f:
            code = f.read()
        self.assertEqual(code.count("open("), 1)
        self.assertIn('open(path, "rb")', code)


if __name__ == "__main__":
    unittest.main()
