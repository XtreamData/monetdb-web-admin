"""Emails about alerts, with a small mail server, and the script that sets the password."""
import datetime as dt
import email
import email.policy
import os
import pty
import select
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import mail  # noqa: E402

NOW = dt.datetime(2026, 5, 1, 12, 0)
SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "mail_password.sh")


class Smtp(socketserver.StreamRequestHandler):
    """As much of a mail server as is needed here."""
    def handle(self):
        box = self.server.box

        def say(text):
            self.wfile.write(text.encode() + b"\r\n")
        say("220 test")
        to = []
        while line := self.rfile.readline().decode().rstrip("\r\n"):
            word = line.split()[0].upper()
            box["said"].append(line)
            if word == "EHLO":
                self.wfile.write(b"250-test\r\n250 AUTH PLAIN\r\n")
            elif word == "AUTH":
                if box.get("hang_up"):
                    return
                say("235 welcome" if box["password_ok"] else "535 5.7.8 wrong")
            elif word == "RCPT":
                bad = "refused@" in line
                to += [] if bad else [line[9:-1]]
                say("550 no such user" if bad else "250 ok")
            elif word == "DATA":
                say("354 go")
                text = b""
                while (part := self.rfile.readline()) != b".\r\n":
                    text += part
                box["mails"].append((to, email.message_from_bytes(text, policy=email.policy.default)))
                to = []
                say("250 ok")
            elif word == "QUIT":
                return say("221 bye")
            else:
                say("250 ok")


def alert(key, severity="warning", metric="disk_growth_gb", message="Disk.", database=None, over=None):
    return {"key": key, "metric": metric, "severity": severity, "database": database, "message": message, "raised_at": NOW, "cleared_at": over}


class Mail(unittest.TestCase):
    def setUp(self):
        self.box = {"mails": [], "said": [], "password_ok": True}
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Smtp)
        server.daemon_threads, server.box = True, self.box
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.settings = {**mail.OFF, "on": True, "to": ["dba@example.com", "ops@example.com"], "host": "127.0.0.1", "port": server.server_address[1],
                         "security": "none", "sender": "portal@example.com"}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.password = os.path.join(folder.name, "mail")
        self.values, self.news, self.now = {"email": mail.json.dumps(self.settings)}, [], NOW
        self.down = False

        def settings():
            if self.down:
                raise OSError("down")
            return dict(self.values)

        def save(name, value, user, audit=None):
            if self.down:
                raise OSError("down")
            self.values[name] = value
        for target, name, new in ((mail, "PASSWORD", self.password), (mail.store, "settings", settings), (mail.store, "save_setting", save), (mail.c, "utcnow", lambda: self.now)):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)

        def take():
            news, self.news = self.news, []
            return news
        self.open = []
        alerts = types.SimpleNamespace(take_news=take, now=lambda keys: self.open, rules={"disk_growth_gb": {"name": "The data disk fills up quickly"}, "long_query_minutes": {"name": "A query runs for too long"}})
        self.m = mail.AlertMail(alerts, "https://db01:8443/#alerts")

    def set_password(self, host="127.0.0.1", secret="a b'c\\ö"):
        with open(self.password, "w") as f:
            f.write(f"{host}\n{secret}\n")

    def minute(self, *news, minutes=1):
        self.now += dt.timedelta(minutes=minutes)
        self.news += news
        self.m.every_minute()
        self.assertTrue(self.m.sending.acquire(timeout=10))      # until it has been sent
        self.m.sending.release()
        found, self.box["mails"] = self.box["mails"], []
        return found

    def test_one_email_for_everything_new(self):
        self.assertEqual(self.minute(), [])
        long = alert("q", metric="long_query_minutes", database="sales", message="Query 7 of etl in sales has run for more than 10 minutes: select secret_name from people")
        self.open = [{"key": "q", "severity": "warning"}, {"key": "z", "severity": "warning"}]
        [(to, m)] = self.minute(("start", long), ("start", alert("d", "critical", message="Fills up.")))
        self.assertEqual(to, ["dba@example.com", "ops@example.com"])
        self.assertEqual(m["Subject"], f"Critical: The data disk fills up quickly ({mail.c.SERVER_NAME}), and 1 more")
        text = m.get_content()
        self.assertLess(text.index("CRITICAL. Fills up."), text.index("WARNING. Query 7 of etl in sales has run for more than 10 minutes."))
        self.assertNotIn("secret_name", m.as_string())
        self.assertIn("Also still open: 1.", text)
        self.assertIn("https://db01:8443/#alerts", text)
        self.assertEqual((m["From"], m["Auto-Submitted"]), ("portal@example.com", "auto-generated"))
        [(_, m)] = self.minute(("over", {**long, "cleared_at": NOW + dt.timedelta(minutes=83)}))
        self.assertTrue(m["Subject"].startswith("Over: A query runs for too long, sales ("))
        self.assertIn("lasted 1 hour and 23 minutes", m.get_content())
        self.assertNotIn("secret_name", m.as_string())
        self.assertEqual(self.minute(), [])

    def test_only_critical_and_off(self):
        self.settings["send"] = "critical"
        self.values["email"] = mail.json.dumps(self.settings)
        self.assertEqual(self.minute(("start", alert("w"))), [])
        self.assertEqual(len(self.minute(("start", alert("c", "critical")), ("start", alert("w2")))), 1)
        self.settings["on"] = False
        self.values["email"] = mail.json.dumps(self.settings)
        self.assertEqual(self.minute(("start", alert("c2", "critical"))), [])
        self.settings["on"] = True
        self.values["email"] = mail.json.dumps(self.settings)
        self.assertEqual(self.minute(), [])                      # nothing old after turning it on
        self.assertIsNone(self.m.problem())

    def test_it_tries_again_and_gives_up_after_a_day(self):
        good = self.settings["port"]
        self.settings["port"] = 1
        self.values["email"] = mail.json.dumps(self.settings)
        with self.assertLogs(mail.log):
            self.assertEqual(self.minute(("start", alert("a"))), [])
            self.assertIn("does not answer", self.m.problem())
            tries = []
            for _ in range(20):
                before = self.m.failed
                self.minute()
                tries.append(self.m.failed - before)
        self.assertEqual(sum(tries), 4)                          # after 1, 2, 4 and 8 minutes
        self.settings["port"] = good
        self.m.save(self.settings, "ada", None)                  # new settings: try at once
        self.down = True                                         # also without the database
        with self.assertLogs(mail.log):
            [(_, m)] = self.minute(("start", alert("b")), ("start", alert("c")), ("over", alert("c", over=NOW)))
        self.assertEqual(m.get_content().count("WARNING."), 2)   # c was over before anyone was told
        self.assertIsNone(self.m.problem())
        self.down = False
        self.settings["port"] = 1
        self.m.save(self.settings, "ada", None)
        with self.assertLogs(mail.log):
            self.minute(("start", alert("old")))
            self.minute(minutes=1441)
        self.assertEqual(self.m.waiting, [])

    def test_the_password_goes_only_to_its_own_server(self):
        self.settings["user"] = "portal"
        with self.assertRaisesRegex(mail.MailError, "not set yet"):
            self.m.test(self.settings)
        self.set_password("smtp.example.com")
        with self.assertRaisesRegex(mail.MailError, "is for smtp.example.com, not for 127.0.0.1"):
            self.m.test(self.settings)
        self.assertEqual(self.box["said"], [])
        self.set_password()
        self.assertEqual(self.m.test(self.settings), [])
        self.assertTrue(any(x.startswith("AUTH") for x in self.box["said"]))
        self.set_password(secret="only ascii")
        self.assertEqual(self.m.test(self.settings), [])
        self.assertEqual(self.m.show()["password_for"], "127.0.0.1")
        self.box["password_ok"] = False
        with self.assertRaisesRegex(mail.MailError, "refused the user name or password: 535 5.7.8 wrong") as e:
            self.m.test(self.settings)
        self.assertNotIn("a b'c", str(e.exception))
        self.box["hang_up"] = True
        with self.assertRaisesRegex(mail.MailError, "Most likely the user name or password is wrong"):
            self.m.test(self.settings)

    def test_problems_in_plain_words(self):
        self.settings["to"].append("refused@example.com")
        self.assertEqual(self.m.test(self.settings), ["refused@example.com"])
        self.settings["to"] = ["refused@example.com"]
        for change, words in (({}, "refused every address"), ({"security": "starttls"}, "does not offer STARTTLS"), ({"security": "tls"}, "does not work with this security"),
                              ({"host": "no-such-server.invalid"}, "no mail server with the name")):
            with self.assertRaisesRegex(mail.MailError, words):
                self.m.test({**self.settings, **change})

    def test_what_happened_last_is_kept(self):
        self.minute(("start", alert("a")))
        self.assertEqual((self.m.show()["last"]["count"], self.m.show()["last"]["error"]), (2, None))
        again = mail.AlertMail(self.m.alerts, "x")
        again.load()
        self.assertEqual(again.last, self.m.last)


class PasswordScript(unittest.TestCase):
    """The real script in a real terminal. Only the folder, the account and the check for root differ."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = os.path.join(folder.name, "mail")
        with open(SCRIPT) as f:
            text = f.read()
        me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        for old, new in (("CONF=/etc/monetdb-webadmin\n", f"CONF={folder.name}\n"), ("ACCOUNT=webadmin\n", f"ACCOUNT={me}\n"), ('[ "$(id -u)" -eq 0 ]', "true"), ('runuser -u "$ACCOUNT" -- ', "")):
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        self.script = os.path.join(folder.name, "script.sh")
        with open(self.script, "w") as f:
            f.write(text)

    def type(self, *answers, words=()):
        """Types each answer when it is asked for. Returns the exit code and everything on the screen."""
        pid, terminal = pty.fork()
        if pid == 0:
            os.execvp("bash", ["bash", self.script, *words])
        seen, asked, answers, end = b"", 0, list(answers), time.monotonic() + 20
        while time.monotonic() < end:
            if select.select([terminal], [], [], 0.1)[0]:
                try:
                    data = os.read(terminal, 4096)
                except OSError:
                    break
                if not data:
                    break
                seen += data
            elif answers and seen.count(b": ") > asked:
                asked = seen.count(b": ")
                os.write(terminal, answers.pop(0).encode() + b"\n")
        os.close(terminal)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), seen.decode()

    def test_setting_and_removing(self):
        secret = " p'a\"ss \\n$HOME `x` %s ö# "
        code, screen = self.type(" SMTP.Example.com ", secret, secret)
        self.assertEqual(code, 0, screen)
        self.assertNotIn("$HOME", screen)                        # it stays invisible
        with mock.patch.object(mail, "PASSWORD", self.file):
            self.assertEqual(mail.password(), ("smtp.example.com", secret))
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o400)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.file))), ["mail", "script.sh"])
        self.assertEqual(self.type("smtp.example.com", "new", "new")[0], 0)                       # and again, over the old one
        with mock.patch.object(mail, "PASSWORD", self.file):
            self.assertEqual(mail.password(), ("smtp.example.com", "new"))
        self.assertEqual(self.type(words=["remove"])[0], 0)
        with mock.patch.object(mail, "PASSWORD", self.file):
            self.assertIsNone(mail.password())

    def test_mistakes_change_nothing(self):
        for answers, words, says in ((("smtp.example.com", "one", "two"), (), "differ"), (("smtp.example.com", "", ""), (), "empty"), (("a b;c$",), (), "not the name"), ((), ("my-password",), "Do not type")):
            code, screen = self.type(*answers, words=words)
            self.assertEqual((code, says in screen, os.path.exists(self.file)), (1, True, False), screen)
        r = subprocess.run(["bash", self.script], stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual((r.returncode, "terminal" in r.stdout), (1, True))


if __name__ == "__main__":
    unittest.main()
