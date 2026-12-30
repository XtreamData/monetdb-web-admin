"""Sign-in, roles, users and settings, with a stand-in for the database."""
import os
import re
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import auth as a  # noqa: E402
import collector as c  # noqa: E402
import helper_client  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

GOOD = "correct horse battery"
HASH = a.hash_password(GOOD)
ORIGIN = {"origin": "https://localhost"}


class FakeStore:
    def __init__(self):
        self.rows, self.log, self.values, self.down = [], [], {}, False

    def check(self):
        if self.down:
            raise OSError("down")

    def users(self):
        self.check()
        return [dict(u) for u in self.rows]

    def add_user(self, name, display, role, password_hash, must_change, audit=None):
        self.check()
        self.rows.append(dict(user_id=len(self.rows) + 1, user_name=name, display_name=display, user_role=role,
                              password_hash=password_hash, must_change_password=must_change, is_enabled=True,
                              created_at=c.utcnow(), last_sign_in_at=None))
        self.log += [audit] if audit else []

    def change_user(self, user_id, changes, audit=None):
        self.check()
        self.rows[user_id - 1].update(changes)
        self.log += [audit] if audit else []

    def add_audit(self, entries):
        self.check()
        self.log += entries

    def audit(self, search, before, limit):
        self.check()
        return [{**e, "id": 1} for e in self.log]

    def settings(self):
        self.check()
        return dict(self.values)

    def save_setting(self, name, value, user, audit=None):
        self.check()
        self.values[name] = value
        self.log.append(audit)

    def query_log_rules(self):
        self.check()
        return {}

    def save_query_log_rule(self, *args, audit=None):
        self.check()
        self.log.append(args[-1])

    def query_history_older_than(self, moment):
        return 7


class Access(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        for n in ("users", "add_user", "change_user", "add_audit", "audit", "settings", "save_setting",
                  "query_history_older_than", "query_log_rules", "save_query_log_rule"):
            old = getattr(store, n)
            setattr(store, n, getattr(self.store, n))
            self.addCleanup(setattr, store, n, old)
        self.store.add_user("ada", "Ada", "admin", HASH, False)
        self.store.add_user("vic", "Vic", "viewer", HASH, False)
        old = server.auth
        server.auth = a.Auth()
        self.addCleanup(setattr, server, "auth", old)
        server.auth.load()

    def client(self, name=None, password=GOOD):
        t = TestClient(server.app, base_url="https://localhost", headers=ORIGIN)
        if name:
            r = t.post("/api/signin", json={"user_name": name, "password": password})
            self.assertEqual(r.status_code, 200, r.text)
        return t

    def routes(self):
        for r in server.app.routes:
            if isinstance(r, APIRoute) and r.path.startswith("/api/"):
                for m in r.methods:
                    yield m, r.path.replace("{user_id}", "1").replace("{action}", "stop")

    def test_nothing_is_served_without_signing_in(self):
        for method, path in self.routes():
            if path != "/api/signin":
                self.assertEqual(self.client().request(method, path).status_code, 401, f"{method} {path}")

    def test_the_sign_in_page_shows_the_version(self):
        with mock.patch.object(server, "VERSION", "1.2.3 (<abc>)"):
            page = self.client().get("/").text
        self.assertIn('<div class="version">1.2.3 (&lt;abc&gt;)</div>', page)
        self.assertNotIn("{{", page)
        logo = self.client().get("/logo.svg")
        self.assertEqual((logo.status_code, logo.headers["content-type"]), (200, "image/svg+xml"))
        self.assertIn("img-src 'self'", logo.headers["content-security-policy"])

    def test_the_two_page_scripts_share_no_names(self):
        """They share one space of names. A function with the same name would silently replace the other."""
        names = []
        for script in ("app.js", "access.js"):
            text = self.client().get("/" + script).text
            names.append(set(re.findall(r"^(?:async )?(?:function|const|let) (\w+)", text, re.M)))
        self.assertGreater(min(map(len, names)), 20)
        self.assertEqual(names[0] & names[1], set())
        ids = re.findall(r'\bid="([^"]+)"', self.client().get("/").text)
        self.assertEqual([i for i in set(ids) if ids.count(i) > 1], [])               # nor two parts of the page
        css = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", self.client().get("/").text.split("<style>")[1].split("</style>")[0])
        rules = [x.strip() for selector in re.findall(r"([^{}]+)\{", css) for x in selector.split(",")]
        self.assertEqual({x for x in rules if re.fullmatch(r"\.[\w-]+", x) and rules.count(x) > 1}, set())        # nor two styles
        alone = {x[1:] for x in rules if re.fullmatch(r"\.[\w-]+", x)}               # .day.first and a plain .first would meet, too
        both = {b for x in rules for a, b in re.findall(r"\.([\w-]+)\.([\w-]+)", x) if b in alone}
        self.assertLessEqual(both, {"good", "warning", "critical", "quiet"})          # colours, shared on purpose
        waves = self.client().get("/waves.svg")
        self.assertEqual((waves.status_code, waves.headers["content-type"]), (200, "image/svg+xml"))

    def test_no_answer_shows_an_ip_address_or_a_path(self):
        self.client("ada")
        t = self.client("ada")
        with mock.patch.object(server, "address", lambda request: "192.0.2.77"):
            t.post("/api/signin", json={"user_name": "vic", "password": GOOD})
        t = self.client("ada")
        server.auth.save_notes()
        self.assertIn("192.0.2.77", str(self.store.log))                      # kept as it is
        self.assertNotIn("192.0.2.77", t.get("/api/audit").text)
        self.assertIn(server.mask.IP, t.get("/api/audit").text)

        def helper(do, wait=0, **details):
            if details.get("text"):
                raise server.helper_client.HelperError("failed", "Cannot open /srv/monetdb/log for 192.0.2.5")
            return {"path": "/srv/monetdb/log", "lines": [{"text": "client 192.0.2.5 at '/srv/a b'"}], "settings": {"listenaddr": "127.0.0.1", "dbfarm": "/srv/farm"}}
        with mock.patch.object(server.helper_client, "ask", helper):
            for path in ("/api/server-log", "/api/server-log?text=x", "/api/server-settings"):
                r = t.get(path)
                self.assertNotRegex(r.text, r"192\.0|127\.0|srv", path)
                self.assertEqual(int(r.headers["content-length"]), len(r.content))
            self.assertTrue(t.get("/api/server-settings").json()["local_only"])
        self.assertEqual(t.get("/api/history?address=192.0.2.5").status_code, t.get("/api/history").status_code)

    def test_a_hidden_mail_server_stays_as_it_is(self):
        body = server.Email(on=False, send="all", to=[], host=server.mask.IP, port=25, security="none", sender="", user="")
        with mock.patch.object(server.alert_mail, "show", lambda: {"host": "192.0.2.9"}):
            self.assertEqual(server.checked_email(body, False)["host"], "192.0.2.9")

    def test_about(self):
        self.assertEqual(self.client().get("/api/about").status_code, 401)
        d = self.client("vic").get("/api/about")
        self.assertEqual((d.status_code, d.json()["portal"]["repository"], d.json()["portal"]["version"]), (200, server.details.REPOSITORY, server.VERSION))

    def test_viewer_can_only_look(self):
        t, own = self.client("vic"), {"/api/signin", "/api/signout", "/api/me/password"}
        for method, path in self.routes():
            if method != "GET" and path not in own:
                self.assertEqual(t.request(method, path, json={}).status_code, 403, f"{method} {path}")
        for path in ("/api/users", "/api/audit", "/api/settings", "/api/settings/preview?days=1", "/api/server-settings"):
            self.assertEqual(t.get(path).status_code, 403, path)
        self.assertTrue(any(e["action"] == "refused" and e["user"] == "vic" for e in self.store.log))

    def test_maintenance(self):
        t, saved, started = self.client("ada"), [], []
        with mock.patch.object(server.collector, "db_ids", {"sales": 1, "webadmin": 2}), \
                mock.patch.object(store, "save_maintenance_jobs", lambda number, jobs, audit: saved.append((number, jobs, audit["detail"]))), \
                mock.patch.object(server.upkeeping, "start", lambda *a: started.append(a)):
            plan = {"database": "sales", "analyze": {"day": 0, "hour": 3}, "vacuum": None}
            self.assertEqual(t.put("/api/maintenance/schedule", json=plan).status_code, 204)
            self.assertEqual(saved, [(1, {"analyze": "0 3 * * 0", "vacuum": None}, "sales: update statistics every Sunday at 03:00, clean up texts off")])
            for change, code in (({"database": "webadmin"}, 404), ({"database": "none"}, 404), ({"analyze": {"day": 7, "hour": 3}}, 422), ({"vacuum": {"day": None, "hour": 24}}, 422)):
                self.assertEqual(t.put("/api/maintenance/schedule", json={**plan, **change}).status_code, code, change)
            work = {"database": "sales", "action": "vacuum", "table_schema": "shop", "table": "orders"}
            self.assertEqual(t.post("/api/maintenance/start", json=work).status_code, 202)
            for change, code in (({"table_schema": None}, 400), ({"action": "drop"}, 422), ({"sql": "x"}, 422)):
                self.assertEqual(t.post("/api/maintenance/start", json={**work, **change}).status_code, code, change)
        self.assertEqual((len(saved), [s[:5] for s in started]), (1, [("sales", "vacuum", "shop", "orders", "ada")]))
        self.assertEqual(t.post("/api/maintenance/stop").status_code, 409)        # nothing runs
        with mock.patch.object(server.upkeeping, "now", {"database": "sales"}), mock.patch.object(c, "connect", side_effect=AssertionError("asked the database")):
            self.assertEqual(self.client("vic").get("/api/maintenance/running").json(), {"running": {"database": "sales"}})

    def test_email(self):
        t, sent = self.client("ada"), []
        new = {"on": True, "send": "all", "to": [" dba@example.com ", "dba@example.com", "ops@example.com"], "host": " smtp.example.com", "port": 587, "security": "starttls",
               "sender": "portal@example.com", "user": ""}
        self.assertEqual(t.get("/api/email").json()["on"], False)
        r = t.put("/api/email", json=new)
        self.assertEqual((r.status_code, r.json()["to"], r.json()["host"]), (200, ["dba@example.com", "ops@example.com"], "smtp.example.com"))
        self.assertIn("on, all alerts to dba@example.com, ops@example.com", self.store.log[-1]["detail"])
        wrong = ({"to": []}, {"to": ["x"]}, {"to": ["a@example.com\nBcc: b@example.com"]}, {"to": ["a@example.com"] * 21}, {"host": ""}, {"host": "a b"}, {"host": "http://x"},
                 {"sender": ""}, {"sender": "Portal <a@example.com>"}, {"port": 0}, {"security": "x"}, {"user": "a\nb"}, {"password": "x"})
        with mock.patch.object(server.mail, "send", lambda s, *_: sent.append(s["to"]) or []):
            for change in wrong:
                for call in (t.put, lambda url, json: t.post(url + "/test", json=json)):
                    self.assertIn(call("/api/email", json={**new, **change}).status_code, (400, 422), change)
            self.assertEqual(sent, [])
            self.assertEqual(t.post("/api/email/test", json={**new, "on": False}).json(), {"refused": [], "count": 2})
        with mock.patch.object(server.mail, "send", side_effect=server.mail.MailError("It does not answer.")):
            r = t.post("/api/email/test", json=new)
        self.assertEqual((r.status_code, r.json()["detail"]), (502, "It does not answer."))
        self.assertEqual(t.put("/api/email", json={**new, "on": False, "to": [], "host": "", "sender": ""}).status_code, 200)      # off can be empty

    def test_server_log(self):
        t, asked = self.client("ada"), []
        with mock.patch.object(helper_client, "ask", lambda do, **d: asked.append((do, d)) or {}):
            self.assertEqual(t.get("/api/server-log?show=errors&source=&text=%20zero%20&before=70").status_code, 200)
            self.assertEqual(t.get("/api/server-log?period=all").status_code, 200)
            for wrong in ("show=x", "period=x", "before=-1", "text=" + "x" * 201):
                self.assertIn(t.get("/api/server-log?" + wrong).status_code, (400, 422), wrong)
        self.assertEqual([(do, d["show"], d["source"], d["text"], d["before"], d["since"] is None) for do, d in asked],
                         [("server_log", "errors", "", "zero", 70, False), ("server_log", "useful", None, "", None, True)])

    def test_history_filters_and_numbers(self):
        t, asked = self.client("vic"), []

        def count(start, step, **chosen):
            asked.append((start, step, chosen))
            return [(0, None, 5), (0, "failed", 2), (3, "stopped", 1), (99, None, 1)], [(0, 2), (3, 1)], 2
        with mock.patch.object(store, "count_queries", count):
            r = t.get("/api/query-history/numbers", params={"start": "2026-05-01T02:00:30+02:00", "end": "2026-05-01T00:30:00Z", "session": 3, "outcome": "failed", "host": " bi02 "})
            self.assertEqual(r.status_code, 200, r.text)
            d = r.json()
            self.assertEqual((d["start"], d["step"], len(d["queries"])), ("2026-05-01T00:00:00Z", 60, 31))
            self.assertEqual((d["queries"][:4], d["failed"][0], d["stopped"][3], d["sessions"][:4]), ([7, 0, 0, 1], 2, 1, [2, 0, 0, 1]))
            self.assertEqual(d["totals"], {"sessions": 2, "queries": 8, "stopped": 1, "failed": 2})
            self.assertEqual([asked[0][2][k] for k in ("session", "outcome", "host")], [3, "failed", "bi02"])
            for hours in (1, 24, 168, 720, 87600):
                self.assertLessEqual(len(t.get(f"/api/query-history/numbers?hours={hours}").json()["queries"]), server.MOST_STEPS + 1)
        for bad in ("start=x&end=y", "start=2026-05-01T00:00:00Z", "start=2026-05-02T00:00:00Z&end=2026-05-01T00:00:00Z", "outcome=x", "session=-1", "hours=-1"):
            self.assertEqual(t.get("/api/query-history?" + bad).status_code, 400, bad)

    def test_only_an_admin_changes_a_database(self):
        asked = []

        def helper(do, wait=0, **details):
            asked.append((do, details))
            if details["database"] == "webadmin":
                raise server.helper_client.HelperError("protected", "The portal cannot work without it.")
            return {"state": "stopped", "maintenance": False}
        with mock.patch.object(server.helper_client, "ask", helper):
            for who, code in ((None, 401), ("vic", 403)):
                t = self.client(who)
                for action in ("start", "stop", "lock", "release", "kill"):
                    self.assertEqual(t.post("/api/databases/" + action, json={"database": "sales"}).status_code, code)
            self.assertEqual(asked, [])
            t = self.client("ada")
            self.assertEqual(t.post("/api/databases/stop", json={"database": "sales"}).json(), {"state": "stopped", "maintenance": False})
            self.assertEqual(t.post("/api/databases/lock", json={"database": "webadmin"}).status_code, 403)
            self.assertEqual(t.post("/api/databases/destroy", json={"database": "sales"}).status_code, 422)
        self.assertEqual(asked, [("database_stop", {"database": "sales"}), ("database_lock", {"database": "webadmin"})])
        self.assertEqual([(e["action"], e["outcome"], e["detail"]) for e in self.store.log if "sign" not in e["action"] and e["user"] == "ada"],
                         [("stop_database", "succeeded", "sales"), ("start_maintenance", "failed", "webadmin")])

    def test_deleting_a_database(self):
        asked, done = [], threading.Event()

        def helper(do, wait=0, **details):
            asked.append({"do": do, **details})
            done.wait(5)
            if details["database"] == "old":
                raise server.helper_client.HelperError("failed", "Nothing was deleted. The disk is full.")
            return {"snapshot": {"time": "Fri 2026-01-02 10:00:00", "size": "1.5 MiB"}, "settings": {"nclients": "20"}}
        sales = {"database": "sales", "typed": "sales"}
        with mock.patch.object(server.helper_client, "ask", helper), mock.patch.object(server, "DELETING", {}) as jobs:
            for who, code in ((None, 401), ("vic", 403)):
                self.assertEqual(self.client(who).post("/api/databases/delete", json=sales).status_code, code)
            t = self.client("ada")
            self.assertEqual(t.post("/api/databases/delete", json={"database": "sales", "typed": "Sales"}).status_code, 400)
            self.assertEqual(t.post("/api/databases/delete", json={"database": "sales"}).status_code, 422)
            self.assertEqual((asked, jobs), ([], {}))
            self.assertEqual([t.post("/api/databases/delete", json=x).status_code for x in (sales, sales, {"database": "old", "typed": "old"})], [202, 409, 202])
            self.assertEqual(jobs["sales"]["state"], "working")
            done.set()
            for _ in range(100):
                if "working" not in [j["state"] for j in jobs.values()]:
                    break
                time.sleep(0.05)
            self.assertEqual((jobs["sales"]["state"], jobs["sales"]["snapshot"], jobs["old"]["state"]), ("done", "Fri 2026-01-02 10:00:00, 1.5 MiB", "failed"))
        self.assertEqual(asked[0], {"do": "delete", **sales})
        self.assertEqual({(e["outcome"], e["detail"], e["error"]) for e in self.store.log if e["action"] == "delete_database"},
                         {("started", "sales", None), ("started", "old", None), ("failed", "old", "Nothing was deleted. The disk is full."),
                          ("succeeded", "sales: snapshot of Fri 2026-01-02 10:00:00, 1.5 MiB. Settings: nclients=20", None)})

    def test_users_of_a_database(self):
        asked = []

        def helper(do, wait=0, **details):
            asked.append({"do": do, **details})
            if details.get("name") == "monetdb":
                raise server.helper_client.HelperError("protected", "This user is protected.")
            return {"users": []}
        rights = mock.Mock(rights=lambda *a: {"asked": a})
        ann = {"database": "sales", "name": "ann", "full": "Ann Lee", "start_schema": None, "role": "reader", "password": "her-first-secret"}
        new = {"database": "sales", "name": "ann", "password": "her-next-secret", "admin_password": "his-own-secret"}
        with mock.patch.object(server.helper_client, "ask", helper), mock.patch.object(server, "access_rights", rights):
            for who, code in ((None, 401), ("vic", 403)):
                t = self.client(who)
                self.assertEqual([t.get("/api/access?database=sales").status_code, t.get("/api/access/rights?database=sales&name=a&table_schema=s").status_code,
                                  t.post("/api/access/users", json=ann).status_code], [code] * 3)
            t = self.client("ada")
            self.assertEqual((asked, t.get("/api/access?database=webadmin").status_code), ([], 403))
            self.assertEqual(t.get("/api/access?database=sales").json(), {"users": []})
            self.assertEqual(t.get("/api/access/rights?database=sales&name=a&table_schema=s").json(), {"asked": ["sales", "a", "s"]})
            self.assertEqual([t.post("/api/access/users", json=ann).status_code, t.post("/api/access/users/password", json=new).status_code,
                              t.post("/api/access/users/password", json={**new, "name": "monetdb"}).status_code,
                              t.put("/api/access/users/roles", json={"database": "sales", "name": "ann", "roles": ["sysadmin"], "default": None, "sysadmin": True}).status_code,
                              t.post("/api/access/users/delete", json={"database": "sales", "name": "ann", "also": ["bob"], "schemas": ["ann"]}).status_code,
                              t.post("/api/access/schemas", json={"database": "sales", "name": "finance", "owner": "loader"}).status_code,
                              t.post("/api/access/schemas/delete", json={"database": "sales", "name": "finance"}).status_code], [204, 204, 403, 204, 204, 204, 204])
            self.assertEqual(asked[1], {"do": "access_create_user", "database": "sales", "name": "ann", "full": "Ann Lee", "schema": None, "role": "reader", "password": "her-first-secret"})
            self.assertEqual(asked[2], {"do": "access_new_password", "database": "sales", "name": "ann", "password": "her-next-secret", "admin": "his-own-secret"})
            self.assertEqual(rights.forget.call_args_list, [mock.call("sales", {"ann", "bob"}), mock.call("sales", schema="ann"), mock.call("sales", schema="finance")])
            change = {"database": "sales", "name": "ann", "table_schema": "shop", "tables": {"orders": 5}, "functions": {}, "later_tables": 1, "known_tables": [7]}
            rights.change = lambda *a: a[-1]("x" * 5000)
            self.assertEqual(t.put("/api/access/rights", json=change).status_code, 204)
            rights.change = mock.Mock(side_effect=server.helper_client.HelperError("busy", "Someone else was changing the same thing."))
            self.assertEqual(t.put("/api/access/rights", json=change).status_code, 409)
            self.assertEqual(rights.change.call_args.args[:6], ("sales", "ann", "shop", {"orders": 5}, {}, {"tables": (1, [7])}))
        server.auth.save_notes()
        log = [(e["action"], e["outcome"], (e["detail"] or "")[:60]) for e in self.store.log if e["action"] not in ("sign_in", "refused")]
        self.assertEqual(log, [("create_database_user", "succeeded", "sales: ann (Ann Lee), starts in its own schema, role reader"), ("database_user_password", "succeeded", "sales: ann"),
                               ("database_user_password", "failed", "sales: monetdb"), ("change_database_roles", "succeeded", "sales: ann: roles sysadmin. At sign-in: none"),
                               ("delete_database_user", "succeeded", "sales: ann, and with it: bob, and empty schema ann"), ("create_schema", "succeeded", "sales: finance, owner loader"),
                               ("delete_schema", "succeeded", "sales: finance"), ("change_rights", "succeeded", "x" * 60), ("change_rights", "succeeded", "x" * 60),
                               ("change_rights", "failed", "sales: ann in shop")])
        self.assertNotIn("secret", str(self.store.log))

    def test_storage(self):
        asked = []
        sizes = mock.Mock(show=lambda name: {"database": name}, measure_now=lambda name: asked.append(name))
        with mock.patch.object(server, "table_sizes", sizes), mock.patch.object(server.helper_client, "ask", lambda do, wait=0, **d: {"columns": [d]}):
            self.assertEqual(self.client("vic").get("/api/storage?database=sales").json(), {"database": "sales"})
            self.assertEqual(self.client("vic").get("/api/storage/columns?database=sales&schema=shop&table=a%26b").json(),
                             {"columns": [{"database": "sales", "schema": "shop", "table": "a&b"}]})
            for who, code in ((None, 401), ("vic", 403), ("ada", 204)):
                self.assertEqual(self.client(who).post("/api/storage/measure", json={"database": "sales"}).status_code, code)
            self.assertEqual(asked, ["sales"])
            sizes.measure_now = mock.Mock(side_effect=server.helper_client.HelperError("stopped", "This database is not running."))
            self.assertEqual(self.client("ada").post("/api/storage/measure", json={"database": "sales"}).status_code, 409)

    def test_settings_of_the_server(self):
        t = self.client("ada")
        with mock.patch.object(server.helper_client, "ask", lambda do, **_: {"passphrase": False, "settings": {}}):
            with mock.patch.object(store, "monetdb_version", lambda: "11.55.11 (Dec2025-SP5)"):
                self.assertEqual(t.get("/api/server-settings").json()["version"], "11.55.11 (Dec2025-SP5)")
            with mock.patch.object(store, "monetdb_version", side_effect=OSError("down")):
                self.assertEqual(t.get("/api/server-settings").json(), {"passphrase": False, "settings": {}, "version": None, "local_only": False})

    def test_creating_a_database(self):
        asked, secret = [], "correct horse 99"

        def helper(do, wait=0, **details):
            asked.append({"do": do, **details})
            if details["database"] == "sales":
                raise server.helper_client.HelperError("gone", "There is a database with this name already.")
            return {"monitored": True, "status": "new1:\n  state: running\n  locked: yes\n"}
        new = {"database": "new1", "password": secret, "memory_gb": 1.5, "connections": 20}
        with mock.patch.object(server.helper_client, "ask", helper):
            for who, code in ((None, 401), ("vic", 403)):
                self.assertEqual(self.client(who).post("/api/databases", json=new).status_code, code)
            t = self.client("ada")
            for bad, code in (({"password": "short"}, 400), ({"password": "new1 new1 new1"}, 400), ({"memory_gb": 0}, 422), ({"connections": 5}, 422), ({"sql": "x"}, 422)):
                self.assertEqual(t.post("/api/databases", json={**new, **bad}).status_code, code, bad)
            self.assertEqual(asked, [])
            self.assertEqual(t.post("/api/databases", json=new).json(), {"monitored": True})
            self.assertEqual(t.post("/api/databases", json={"database": "sales", "password": secret}).status_code, 409)
        self.assertEqual(asked[0], {"do": "create", "database": "new1", "password": secret, "settings": {"memmaxsize": "1610612736", "nclients": "20"}, "monitor": True})
        self.assertEqual([(e["outcome"], e["detail"]) for e in self.store.log if e["action"] == "create_database"],
                         [("succeeded", "new1: memory limit 1.5 GB, 20 connections"), ("failed", "sales")])
        self.assertNotIn(secret, str(self.store.log))

    def test_settings_of_a_database(self):
        asked = []

        def helper(do, wait=0, **details):
            asked.append(do)
            if do == "settings":
                return {"settings": [], "limits": {}}
            if not details["restart"]:
                raise server.helper_client.HelperError("running", "The database must restart to change its settings.")
            return {"state": "running", "maintenance": False}
        change = {"database": "sales", "new": {"memmaxsize": str(12 * 1024 ** 3), "nclients": None}, "was": {"memmaxsize": None, "nclients": "64"}, "restart": True}
        with mock.patch.object(server.helper_client, "ask", helper):
            self.assertEqual(self.client(None).get("/api/database-settings?database=sales").status_code, 401)
            for who, code in ((None, 401), ("vic", 403)):
                self.assertEqual(self.client(who).put("/api/database-settings", json=change).status_code, code)
            self.assertEqual(self.client("vic").get("/api/database-settings?database=sales").status_code, 200)
            self.assertEqual(asked, ["settings"])
            t = self.client("ada")
            self.assertEqual(t.put("/api/database-settings", json=change).json(), {"state": "running", "maintenance": False})
            self.assertEqual(t.put("/api/database-settings", json={**change, "restart": False}).status_code, 409)
            for bad in ({"new": {}}, {"new": {"nclients": 5}}, {"new": {"nclients": "1" * 41}}, {"new": None}):
                self.assertEqual(t.put("/api/database-settings", json={**change, **bad}).status_code, 422, bad)
        self.assertEqual([(e["outcome"], e["detail"]) for e in self.store.log if e["action"] == "change_database_settings"],
                         [(o, "sales: memory limit from default to 12 GB, connections from 64 to default") for o in ("succeeded", "failed")])

    def test_wrong_passwords_are_refused_and_then_slowed_down(self):
        t = self.client()
        for _ in range(a.TRIES_PER_PERSON):
            self.assertEqual(t.post("/api/signin", json={"user_name": "ada", "password": "wrong"}).status_code, 401)
        self.assertEqual(t.post("/api/signin", json={"user_name": "ada", "password": GOOD}).status_code, 429)
        self.assertEqual(sum(e["outcome"] == "failed" for e in self.store.log), a.TRIES_PER_PERSON)

    def test_unknown_user_gets_the_same_answer(self):
        t = self.client()
        x, y = (t.post("/api/signin", json={"user_name": n, "password": "wrong"}) for n in ("ada", "nobody"))
        self.assertEqual((x.status_code, x.text), (y.status_code, y.text))

    def test_other_websites_are_refused(self):
        t = self.client("ada")
        for headers in ({"origin": "https://evil.example"}, {"origin": "null"}):
            self.assertEqual(t.post("/api/signout", headers=headers).status_code, 403)
        self.assertEqual(t.get("/api/me", headers={"host": "evil.example"}).status_code, 400)

    def test_cookie_is_protected(self):
        r = self.client().post("/api/signin", json={"user_name": "ada", "password": GOOD})
        text = r.headers["set-cookie"].lower()
        for word in ("httponly", "secure", "samesite=strict", "path=/"):
            self.assertIn(word, text)

    def test_sign_out_ends_the_session(self):
        t = self.client("ada")
        cookie = t.cookies[server.COOKIE]
        t.post("/api/signout")
        self.assertEqual(self.client().get("/api/me", headers={"cookie": f"{server.COOKIE}={cookie}"}).status_code, 401)

    def test_unused_session_ends_even_if_the_page_keeps_refreshing(self):
        t = self.client("ada")
        s = next(iter(server.auth.sessions.values()))
        s["used"] -= a.IDLE_SECONDS - 5
        self.assertEqual(t.get("/api/me", headers={"x-background": "1"}).status_code, 200)
        s["used"] -= 10
        self.assertEqual(t.get("/api/me").status_code, 401)

    def test_new_user_must_choose_a_password(self):
        boss = self.client("ada")
        r = boss.post("/api/users", json={"user_name": "Neo", "display_name": "Neo", "role": "viewer"})
        first = r.json()["temporary_password"]
        t = self.client("neo", first)
        self.assertEqual(t.get("/api/now").status_code, 403)
        self.assertEqual(t.post("/api/me/password", json={"current": first, "new": "short"}).status_code, 400)
        self.assertEqual(t.post("/api/me/password", json={"current": first, "new": "a much longer one"}).status_code, 200)
        self.assertFalse(t.get("/api/me").json()["must_change_password"])
        self.assertNotIn(first, str(self.store.log))

    def test_role_change_and_disabling_work_at_once(self):
        boss, t = self.client("ada"), self.client("vic")
        boss.patch("/api/users/2", json={"role": "admin"})
        self.assertEqual(t.get("/api/users").status_code, 200)
        boss.patch("/api/users/2", json={"enabled": False})
        self.assertEqual(t.get("/api/me").status_code, 401)

    def test_last_admin_stays(self):
        boss = self.client("ada")
        for change in ({"role": "viewer"}, {"enabled": False}):
            self.assertEqual(boss.patch("/api/users/1", json=change).status_code, 409)

    def test_database_down(self):
        t = self.client("ada")
        self.store.down = True
        self.assertEqual(self.client("vic").get("/api/me").status_code, 200)     # known users can still sign in
        self.assertEqual(t.put("/api/settings", json={"query_history_days": 30}).status_code, 503)
        waiting = len(server.auth.unsaved)
        self.assertTrue(waiting)
        self.store.down = False
        server.auth.save_notes()
        self.assertFalse(server.auth.unsaved)

    def test_history_period(self):
        t = self.client("ada")
        self.assertEqual(t.get("/api/settings").json()["query_history_days"], 90)
        for bad in (0, 3651, "30", 1.5):
            self.assertEqual(t.put("/api/settings", json={"query_history_days": bad}).status_code, 422, bad)
        self.assertEqual(t.put("/api/settings", json={"query_history_days": 30}).status_code, 200)
        self.assertEqual(t.get("/api/settings").json()["query_history_days"], 30)

    def test_stopping_a_query_is_recorded(self):
        asked = []
        old = helper_client.ask
        self.addCleanup(setattr, helper_client, "ask", old)
        helper_client.ask = lambda do, **d: asked.append((do, d)) or {"query": "select 1"}
        body = {"database": "sales", "tag": 7, "user": "etl", "started": "2026-01-01T10:00:00Z"}
        self.assertEqual(self.client("ada").post("/api/queries/stop", json=body).status_code, 200)
        self.assertEqual(asked, [("stop", body)])
        self.assertIn("call sys.stop(7, 'etl')", self.store.log[-1]["detail"])
        self.assertEqual(self.client("ada").post("/api/queries/kill", json=body).status_code, 422)
        self.assertEqual(self.client("vic").post("/api/queries/stop", json=body).status_code, 403)
        self.assertEqual(len(asked), 1)

    def test_no_network_without_https(self):
        old, server.BIND = server.BIND, "0.0.0.0"
        self.addCleanup(setattr, server, "BIND", old)
        with self.assertRaises(SystemExit):
            server.main()


if __name__ == "__main__":
    unittest.main()
