"""The page About: what is read from the installed programs and from each database."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "app"), os.path.join(HERE, "..", "helper"), HERE]
import details  # noqa: E402
import fake_access  # noqa: E402
import helper as h  # noqa: E402

SERVER = """MonetDB 5 server 11.55.11 (Dec2025-SP5) (64-bit, 128-bit integers)
Copyright (C) 2026 MonetDB Foundation.
Found 31.2GiB available memory, 4 available cpu cores
Libraries:
  libpcre2: 10.42 2022-12-11
  libxml2: 2.9.14
Compiled by: someone@build.example.com (x86_64-pc-linux-gnu)
"""


class About(unittest.TestCase):
    def test_installed(self):
        with mock.patch.object(details, "printed", {"mserver5": SERVER, "monetdbd": "MonetDB Database Server v11.55.11 (Dec2025-SP5)\n"}.get):
            self.assertEqual(details.installed(), {"version": "11.55.11 (Dec2025-SP5)", "daemon": "11.55.11 (Dec2025-SP5)", "kind": "64-bit, 128-bit integers",
                                                 "libraries": ["libpcre2 10.42", "libxml2 2.9.14"]})
        with mock.patch.object(details, "printed", lambda p: ""):
            self.assertEqual(details.installed(), {"version": None, "daemon": None, "kind": None, "libraries": []})

    def test_a_database_that_cannot_answer_does_not_hide_the_others(self):
        def ask(do, wait, database):
            if database == "old":
                raise details.helper_client.HelperError("stopped", "This database is not running.")
            return {"environment": {"monet_version": "11.55.11", "monet_release": "Dec2025-SP5", "revision": "abc", "gdk_mem_maxsize": "1024", "max_clients": "64"}, "counts": {"tables": 4}}
        found = {"databases": [{"name": n, "state": "running", "starts": 1, "crashes": 0} for n in ("sales", "old", "webadmin")]}
        store = mock.Mock(monetdb_version=lambda: "11.55.11 (Dec2025-SP5)", last_size=lambda n: 5, schema_version=mock.Mock(side_effect=OSError))
        with mock.patch.object(details, "helper_client", mock.Mock(ask=ask, HelperError=details.helper_client.HelperError)), mock.patch.object(details, "store", store):
            d = details.everything("1 (a)", found, {"sales": 3})
        sales, old, own = d["databases"]
        self.assertEqual([sales[k] for k in ("version", "memory", "clients", "threads", "size")], ["11.55.11 (Dec2025-SP5)", 1024, 64, None, 5])
        self.assertEqual((old["problem"], old["size"], own["version"], d["portal"]["schema"]), ("This database is not running.", None, "11.55.11 (Dec2025-SP5)", None))
        with mock.patch.object(details.store, "schema_version", side_effect=OSError):
            self.assertEqual(details.everything("1", None, {})["databases"], [])

    def test_helper_gives_numbers_and_no_names(self):
        db = fake_access.shop()

        def run(name, *steps):
            return [[("monet_version", "11.55.11")] if s[0] == "about" else db.ask(*s) for s in steps]
        with mock.patch.object(h, "databases", mock.Mock(run=run, lock=lambda n: mock.MagicMock())):
            self.assertEqual(h.do_about({"database": "sales"}), {"environment": {"monet_version": "11.55.11"},
                                                                 "counts": {"schemas": 3, "tables": 5, "views": 1, "functions": 3, "users": 5}})


if __name__ == "__main__":
    unittest.main()
