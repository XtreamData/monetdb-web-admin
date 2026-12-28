"""IP addresses and paths of files never reach a browser."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import mask  # noqa: E402

IP, PATH = mask.IP, mask.PATH


class Mask(unittest.TestCase):
    def test_hidden(self):
        for shown, hidden in (
                ("192.0.2.5", IP), ("0.0.0.0", IP), ("::1", IP), ("::", IP), ("2001:db8::ff00:42:8329", IP), ("::ffff:192.0.2.4", IP),
                ("from 192.0.2.5:50000, 198.51.100.1.", f"from {IP}:50000, {IP}."), ("http://192.0.2.5:80/", f"http://{IP}:80/"),
                ("ip-10-0-0-5.example.com", IP + ".example.com"), ("[::1]:50000", f"[{IP}]:50000"),
                ("/srv/monetdb/dbfarm", PATH), ("/farm", PATH), ("/my files/a.csv", PATH), ("~/x.csv", PATH),
                ("COPY INTO t FROM '/srv/my files/a.csv' DELIMITERS ','", f"COPY INTO t FROM '{PATH}' DELIMITERS ','"),
                ('open "/a.csv" failed', f'open "{PATH}" failed'), ("--dbpath=/srv/farm/sales --set=x", f"--dbpath={PATH} --set=x"),
                ("mapi:monetdb:///srv/farm/x/.mapi.sock", f"mapi:monetdb://{PATH}"), ("cannot write /tmp", f"cannot write {PATH}"), ("in /data.csv now", f"in {PATH} now"),
                ("see ../a/b.csv", f"see {PATH}"), ("'C:\\\\Users\\\\a b\\\\x.csv'".replace("\\\\", "\\"), f"'{PATH}'")):
            self.assertEqual(mask.text(shown), hidden, shown)

    def test_not_changed(self):
        for s in ("select a/b/c, sum(x) / 2, a::int, '1'::decimal from s.t /* a comment */ where t = '12:34:56' -- x // y", "11.55.11 (Dec2025-SP5)", "x = '/' or y = '/ '",
                  "2026-12-28T22:03:11.123Z", "28/12/2026", "https://github.com/XtreamData/monetdb-web-admin", "mapi:monetdb://db01:50000/sales", "text/csv", "6.8.0-100-generic",
                  "(local): served status list", "sudo bash scripts/mail_password.sh", "a.b/c@example.com", "sales: maria in shop: +Read: orders", ""):
            self.assertEqual(mask.text(s), s)

    def test_everything(self):
        self.assertEqual(mask.everything({"a": ["192.0.2.5", {"b": "/srv/x"}, 5, None, True, 1.5]}), {"a": [IP, {"b": PATH}, 5, None, True, 1.5]})


if __name__ == "__main__":
    unittest.main()
