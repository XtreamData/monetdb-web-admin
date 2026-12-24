"""Run with: python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import collector as c  # noqa: E402
import helper_client  # noqa: E402

STATUS = """sales:
  connection uri: mapi:monetdb://db01:50000/sales
  database name: sales
  state: running
  locked: no
  start count: 4
  crash count: 1
  current uptime: 2m 13s
  last start: 2026-01-01 10:00:00
old:
  state: crashed
  locked: yes
"""


class ParseStatus(unittest.TestCase):
    def test_reads_every_database(self):
        a, b = c.parse_status(STATUS)
        self.assertEqual((a["name"], a["state"], a["maintenance"], a["starts"], a["crashes"]),
                         ("sales", "running", False, 4, 1))
        self.assertEqual(a["last_start"], "2026-01-01 10:00:00")
        self.assertEqual((b["name"], b["state"], b["maintenance"], b["uptime"]), ("old", "crashed", True, None))

    def test_no_databases(self):
        self.assertEqual(c.parse_status(""), [])


class Collecting(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        patch = mock.patch.multiple(c, DATA_DIR=self.dir.name, DBFARM=self.dir.name, ask=lambda do: {"text": STATUS})
        patch.start()
        self.addCleanup(patch.stop)

    def test_reading(self):
        k = c.Collector()
        k.sample()
        self.assertEqual([d["name"] for d in k.latest["databases"]], ["sales", "old"])
        self.assertTrue(0 <= k.latest["host"]["cpu_pct"] <= 100)

    def test_helper_missing_still_reads_the_host(self):
        k = c.Collector()
        with mock.patch.multiple(c, ask=helper_client.ask), mock.patch.object(helper_client, "SOCKET", "/does/not/exist"):
            k.sample()
        self.assertIsNone(k.latest["databases"])
        self.assertTrue(k.status_error)

    def test_readings_wait_while_the_database_is_down(self):
        k = c.Collector()
        with mock.patch.object(c, "connect", side_effect=OSError("down")):
            k.sample()
            k.flush()
            k.sample()
            k.flush()
        self.assertEqual(len(k.waiting), 2)
        self.assertEqual(k.store_error, "down")


if __name__ == "__main__":
    unittest.main()
