"""Users, roles, schemas and rights of the databases: what the helper does, and rights on tables made later."""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "helper"), os.path.join(HERE, "..", "app"), HERE]
import database_users as portal  # noqa: E402
import fake_access  # noqa: E402
import helper as h  # noqa: E402
import helper_client  # noqa: E402

db_access = fake_access.access
GOOD = "a long ünique '\\ password"


class InHelper(unittest.TestCase):
    def setUp(self):
        self.db = fake_access.shop()
        for patch in (mock.patch.object(h, "asking", self.db.asking), mock.patch.object(h, "WRONG_SECONDS", 0)):
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self, do, **request):
        return h.answer(json.dumps({"do": "access" + do, "database": "sales", **request}))

    def good(self, do, **request):
        answer = self.ask(do, **request)
        self.assertTrue(answer["ok"], answer)
        return answer

    def bad(self, code, do, **request):
        before = {k: v for k, v in self.db.__dict__.items() if k != "said"}
        before = repr(before)
        answer = self.ask(do, **request)
        self.assertEqual((answer["ok"], answer.get("code")), (False, code), answer)
        self.assertEqual(repr({k: v for k, v in self.db.__dict__.items() if k != "said"}), before)       # nothing changed
        return answer["error"]

    def user(self, name):
        return next(u for u in self.good("")["users"] if u["name"] == name)

    def test_names_are_always_quoted(self):
        evil = 'x" TO "monetdb"; DROP TABLE t; --'
        sql = db_access.named(db_access.SQL["give_role"], {"role": "a", "name": evil}, ())
        self.assertEqual(sql, 'GRANT "a" TO "x"" TO ""monetdb""; DROP TABLE t; --" FROM CURRENT_ROLE')
        self.assertIn('"50%%"', db_access.named(db_access.SQL["new_password"], {"name": "50%"}, True))
        self.assertIn('"50%"', db_access.named(db_access.SQL["delete_user"], {"name": "50%"}, ()))
        for name in ("", "a\nb", "a\x00", None, 5, "%x", "x" * 1025):
            with self.assertRaises(db_access.Refused):
                db_access.quoted(name)
        for name in (evil, "Maria", "1a", "a b", "", "a" * 64, "ü"):
            self.bad("invalid", "_create_role", name=name)

    def test_types_are_written_only_from_the_list(self):
        self.assertEqual(db_access.written([("int", 32, 0), ("decimal", 10, 2), ("varchar", 20, 0)]), "(int, decimal(10,2), varchar(20))")
        self.assertIsNone(db_access.written([("int); DROP TABLE t; --", 0, 0)]))

    def test_no_statement_reads_or_changes_what_is_in_a_table(self):
        words = {" ".join(s.split()[:2]) for s in db_access.SQL.values() if not s.startswith(("SELECT", "GRANT", "REVOKE"))}
        self.assertEqual(words, {"START TRANSACTION", "COMMIT", "CREATE USER", "ALTER USER", "DROP USER", "CREATE ROLE", "DROP ROLE", "CREATE SCHEMA", "DROP SCHEMA"})
        for key, s in db_access.SQL.items():
            if s.startswith("SELECT"):
                self.assertNotIn("{", s, key)
                self.assertRegex(s, r" FROM sys\.\w+", key)
                self.assertNotIn("password", s.lower())
        self.assertTrue(db_access.SQL["delete_schema"].endswith("RESTRICT"))
        self.assertTrue(all(s.endswith("FROM CURRENT_ROLE") for k, s in db_access.SQL.items() if s.startswith(("GRANT", "REVOKE"))))

    def test_what_the_page_shows(self):
        d = self.good("")
        self.assertEqual([(u["name"], u["protected"]) for u in d["users"]], [("etl", False), ("maria", False), ("report", False), ("monetdb", True), (h.LOGIN, True)])
        self.assertEqual({k: self.user("maria")[k] for k in ("full", "schema", "roles", "default", "owns", "made")},
                         {"full": "Maria Berg", "schema": "maria", "roles": ["reader"], "default": "reader", "owns": ["maria"], "made": []})
        self.assertEqual([(r["name"], r["members"], r["rights"], r["protected"]) for r in d["roles"]],
                         [("loader", ["etl"], 5, False), ("reader", ["maria", "report"], 5, False), ("public", [], 0, True), ("sysadmin", [h.LOGIN], 0, True)])
        shop = next(s for s in d["schemas"] if s["name"] == "shop")
        self.assertEqual([shop[k] for k in ("owner", "owner_kind", "tables", "views", "functions", "others", "users")], ["loader", "role", 4, 1, 3, 0, ["report"]])

    def test_create_user(self):
        self.good("_create_user", name="ann", full="Ann Lee", schema=None, role="reader", password=GOOD)
        self.assertEqual([self.user("ann")[k] for k in ("schema", "roles", "default", "owns")], ["ann", ["reader"], "reader", ["ann"]])
        self.good("_create_user", name="bob", full="Bob", schema="shop", role=None, password=GOOD)
        self.assertEqual([self.user("bob")[k] for k in ("schema", "roles", "default", "owns")], ["shop", [], None, []])
        new = dict(name="cas", full="Cas", schema="shop", role=None, password=GOOD)
        for code, change in (("gone", {"name": "ann"}), ("gone", {"name": "reader"}), ("gone", {"name": "raw", "schema": None}), ("gone", {"schema": "nowhere"}),
                             ("protected", {"role": "sysadmin"}), ("gone", {"role": "maria"}), ("invalid", {"password": "short"}), ("invalid", {"full": ""})):
            self.bad(code, "_create_user", **{**new, **change})

    def test_roles_of_a_user(self):
        self.good("_change_roles", name="maria", roles=["loader"], default="loader")
        self.assertEqual([self.user("maria")[k] for k in ("roles", "default")], [["loader"], "loader"])
        self.good("_change_roles", name="maria", roles=["loader", "reader"], default=None)
        self.assertEqual([self.user("maria")[k] for k in ("roles", "default")], [["loader", "reader"], None])
        self.good("_change_roles", name="maria", roles=[], default=None)
        self.bad("invalid", "_change_roles", name="maria", roles=["reader"], default="loader")
        self.bad("invalid", "_change_roles", name="maria", roles=["sysadmin"], default=None)              # not confirmed
        self.good("_change_roles", name="maria", roles=["sysadmin"], default="sysadmin", sysadmin=True)
        for name in ("monetdb", h.LOGIN):
            self.bad("protected", "_change_roles", name=name, roles=[], default=None)
        self.bad("protected", "_change_roles", name="etl", roles=["public"], default=None)

    def test_delete_user(self):
        table = self.db.make("table", "maria", "notes")
        self.assertIn("owner of schema maria", self.bad("gone", "_delete_user", name="maria", also=[], schemas=["maria"]))
        self.good("_delete_user", name="report", also=[], schemas=[])
        ann = self.db.new("ann", self.db.who("etl"))
        self.db.users["ann"] = ["Ann", 2000, ann]
        self.db.new("helpers", ann)
        self.db.do_default_role("maria", "helpers")
        self.assertEqual(self.user("etl")["made"], ["ann", "helpers"])
        self.bad("gone", "_delete_user", name="etl", also=[], schemas=[])    # others than were shown
        self.good("_delete_user", name="etl", also=["ann", "helpers"], schemas=[])
        self.assertIsNone(self.user("maria")["default"])                     # otherwise she could not sign in any more
        self.db.auths[self.db.who("monetdb")][1] = self.db.who("maria")
        self.bad("protected", "_delete_user", name="maria", also=["monetdb", h.LOGIN], schemas=["maria"])
        self.db.auths[self.db.who("monetdb")][1] = 0
        del self.db.tables[table]
        self.bad("gone", "_delete_user", name="maria", also=[], schemas=[])                              # the schema was not shown
        self.good("_delete_user", name="maria", also=[], schemas=["maria"])                             # its empty schema goes too
        self.assertNotIn("maria", [s["name"] for s in self.good("")["schemas"]])
        for name in ("monetdb", h.LOGIN):
            self.bad("protected", "_delete_user", name=name, also=[], schemas=[])
        self.bad("gone", "_delete_user", name="nobody", also=[], schemas=[])

    def test_delete_role(self):
        self.assertIn("owner of schema raw, shop", self.bad("gone", "_delete_role", name="loader"))
        self.good("_delete_role", name="reader")
        self.assertEqual([self.user("maria")[k] for k in ("roles", "default")], [[], None])
        for code, name in (("protected", "sysadmin"), ("protected", "public"), ("gone", "maria"), ("gone", "nothing")):
            self.bad(code, "_delete_role", name=name)

    def test_schemas(self):
        self.good("_create_schema", name="finance", owner="sysadmin")
        self.good("_delete_schema", name="finance")
        self.assertIn("not empty", self.bad("gone", "_delete_schema", name="shop"))
        self.assertIn("start in this schema", self.bad("gone", "_delete_schema", name="maria"))
        self.bad("protected", "_delete_schema", name="sys")
        self.bad("gone", "_create_schema", name="shop", owner="reader")
        self.bad("protected", "_create_schema", name="other", owner="monetdb")

    def test_rights(self):
        d = self.good("_rights", name="maria", schema="shop")
        self.assertEqual([(t["name"], t["view"], t["rights"]) for t in d["tables"]],
                         [("customers", False, 0), ("order_lines", False, 0), ("orders", False, 5), ("products", False, 0), ("sales_per_day", True, 0)])
        self.assertEqual([(f["name"], f["kind"], f["types"], f["execute"]) for f in d["functions"]],
                         [("add_vat", "function", "decimal(0,0)", False), ("close_day", "procedure", "", False), ("order_total", "function", "int", False)])
        close = str(next(f["id"] for f in d["functions"] if f["name"] == "close_day"))
        self.db.said.clear()
        done = self.good("_change_rights", name="maria", schema="shop", tables={"orders": 1, "products": 64, "customers": 0}, functions={close: True})
        self.assertEqual(done["done"], [["orders", "-Insert"], ["products", "+Truncate"], ["close_day()", "+Execute"]])
        self.assertEqual(self.db.said, ["begin", "take_insert", "give_truncate", "give_procedure", "commit"])
        for code, change in (("gone", {"tables": {"nothing": 1}}), ("gone", {"functions": {"1": True}}), ("invalid", {"tables": {"orders": 16}}), ("invalid", {"tables": {"orders": True}}),
                             ("protected", {"name": "sysadmin"}), ("protected", {"name": "public"}), ("protected", {"name": "monetdb"}), ("protected", {"schema": "sys"})):
            self.bad(code, "_change_rights", **{"name": "maria", "schema": "shop", "tables": {}, "functions": {}, **change})

    def test_functions_with_the_same_name(self):
        self.db.make("routine", "shop", "add_vat", 1, ("int",))
        ids = {f["types"]: str(f["id"]) for f in self.good("_rights", name="maria", schema="shop")["functions"] if f["name"] == "add_vat"}
        self.assertEqual(self.good("_change_rights", name="maria", schema="shop", tables={}, functions={ids["int"]: True})["done"], [["add_vat(int)", "+Execute"]])
        odd = str(self.db.make("routine", "shop", "add_vat", 1, ("mbr",)))
        self.bad("invalid", "_change_rights", name="maria", schema="shop", tables={"orders": 0}, functions={odd: True})

    def test_all_or_nothing(self):
        with mock.patch.object(fake_access.Monet, "do_commit", side_effect=fake_access.Error("COMMIT: transaction is aborted")):
            self.bad("failed", "_change_rights", name="maria", schema="shop", tables={"orders": 79}, functions={})

    def test_new_password(self):
        used = []

        def sign_in(name, user, password):
            if password != "the admin's own":
                raise h.pymonetdb.OperationalError("invalid credentials for user 'monetdb'")
            conn = mock.Mock()
            conn.cursor.return_value.execute = lambda sql, args=None: used.append((name, user, sql, args))
            return conn
        with mock.patch.object(h.databases, "sign_in", sign_in):
            ask = dict(name="maria", password=GOOD, admin="the admin's own")
            for code, change in (("wrong", {"admin": "guess"}), ("invalid", {"admin": ""}), ("invalid", {"password": "short"}), ("protected", {"name": "monetdb"}), ("protected", {"name": h.LOGIN})):
                self.bad(code, "_new_password", **{**ask, **change})
            self.assertEqual(used, [])
            self.good("_new_password", **ask)
        self.assertEqual(used[1], ("sales", "monetdb", 'ALTER USER "maria" WITH ENCRYPTED PASSWORD %s', (h.hashed(GOOD),)))


class FakeStore:
    def __init__(self):
        self.rows, self.down = {}, False

    def standing_rights(self):
        if self.down:
            raise OSError("down")
        return [tuple(r) for r in self.rows.values()]

    def save_standing_rights(self, rules):
        if self.down:
            raise OSError("down")
        for r in rules:
            self.rows.pop(portal.Access.key(r), None)
            if r.rights:
                self.rows[portal.Access.key(r)] = r


class Later(unittest.TestCase):
    """The tick "Also for tables made later"."""

    def setUp(self):
        self.db, self.store, self.notes, self.words = fake_access.shop(), FakeStore(), [], []
        self.collector = mock.Mock(db_ids={"sales": 4}, latest={"databases": [{"name": "sales", "state": "running", "maintenance": False}]})
        base = mock.Mock(check=lambda name: None, lock=lambda name: mock.MagicMock(),
                         run=lambda name, *steps: [self.db.ask(*s) for s in steps])

        def ask(do, wait=0, **request):
            answer = h.answer(json.dumps({"do": do, **request}))
            if not answer.pop("ok"):
                raise helper_client.HelperError(answer["code"], answer["error"])
            return json.loads(json.dumps(answer))
        for patch in (mock.patch.object(h, "asking", self.db.asking), mock.patch.object(h, "databases", base),
                      mock.patch.object(portal, "store", self.store), mock.patch.object(portal.helper_client, "ask", ask)):
            patch.start()
            self.addCleanup(patch.stop)
        self.access = portal.Access(self.collector, lambda *a: self.notes.append(a))

    def minute(self):
        self.access.working.acquire()
        self.access.work()

    def set(self, rights, kind="tables", name="reader"):
        known = self.access.rights("sales", name, "shop")["known"]
        self.access.change("sales", name, "shop", {}, {}, {kind: (rights, known[kind])}, "ada", self.words.append)

    def test_new_tables_get_the_rights_and_old_ones_do_not(self):
        self.set(5, name="maria")
        self.assertEqual(self.words, ["sales: maria in shop: tables made later: Read, Insert"])
        self.assertEqual(self.access.rights("sales", "maria", "shop")["later"], {"tables": 5, "functions": 0})
        self.minute()
        self.assertEqual(self.notes, [])
        self.db.make("table", "shop", "returns")
        self.db.make("table", "shop", "returns_per_day", 1)
        self.db.make("table", "raw", "clicks")
        self.minute()
        self.assertEqual([self.db.has("maria", t) for t in ("returns", "returns_per_day", "clicks", "customers")], [5, 1, 0, 0])
        self.assertEqual(self.notes, [("Schedule", "succeeded", "sales: maria in shop: +Read +Insert: returns; +Read: returns_per_day", None)])
        self.db.right(False, "select", schema="shop", name="maria", table="returns")                     # taken away on purpose
        self.minute()
        self.assertEqual((self.db.has("maria", "returns"), len(self.notes)), (4, 1))

    def test_made_while_the_page_was_open_counts_as_new(self):
        known = self.access.rights("sales", "reader", "shop")["known"]
        self.db.make("table", "shop", "returns")
        self.access.change("sales", "reader", "shop", {}, {}, {"tables": (1, known["tables"])}, "ada", self.words.append)
        self.minute()
        self.assertEqual(self.db.has("reader", "returns"), 1)

    def test_a_lower_number_that_comes_later_is_still_new(self):
        """A long transaction can make a table before another one, and finish after it."""
        self.set(1)
        slow = self.db.make("table", "shop", "slow")
        hidden = self.db.tables.pop(slow)
        self.db.make("table", "shop", "quick")
        self.minute()
        self.db.tables[slow] = hidden
        self.minute()
        self.assertEqual([self.db.has("reader", t) for t in ("quick", "slow")], [1, 1])

    def test_functions(self):
        self.set(16, "functions")
        self.db.make("routine", "shop", "discount", 1, ("int",))
        self.db.make("routine", "shop", "add_vat", 1, ("mbr",))              # same name as another one, with a type that needs SQL
        self.minute()
        self.assertEqual(self.db.has("reader", "discount"), 16)
        self.assertEqual([n[1] for n in self.notes], ["succeeded", "failed"])
        self.minute()
        self.assertEqual(len(self.notes), 2)

    def test_someone_else_with_the_same_name_gets_nothing(self):
        self.set(1)
        with self.db.asking() as ask:
            db_access.delete_role(ask, {"name": "reader"})
        with self.db.asking() as ask:
            db_access.create_role(ask, {"name": "reader"})
        self.db.make("table", "shop", "returns")
        self.minute()
        self.assertEqual((self.db.has("reader", "returns"), self.store.rows), (0, {}))

    def test_forget(self):
        self.set(1)
        self.set(5, name="loader")
        self.access.forget("sales", {"reader"})
        self.assertEqual([r.name for r in self.store.rows.values()], ["loader"])
        self.access.forget("sales", schema="shop")
        self.assertEqual(self.store.rows, {})

    def test_problems_are_noted_once(self):
        self.set(1)
        self.db.make("table", "shop", "returns")
        with mock.patch.object(fake_access.Monet, "do_commit", side_effect=fake_access.Error("busy")):
            self.minute()
            self.minute()
        self.assertEqual([n[1] for n in self.notes], ["failed"])
        self.minute()
        self.assertEqual(([n[1] for n in self.notes], self.db.has("reader", "returns")), (["failed", "succeeded"], 1))

    def test_not_running_or_no_store(self):
        self.set(1)
        self.db.make("table", "shop", "returns")
        self.collector.latest["databases"][0]["maintenance"] = True
        self.minute()
        self.assertEqual(self.db.has("reader", "returns"), 0)
        self.store.down = True
        self.words.clear()
        with self.assertRaises(helper_client.HelperError) as e:               # half done, so it says what was done and what was not
            self.access.change("sales", "reader", "shop", {"orders": 79}, {}, {"tables": (5, [])}, "ada", self.words.append)
        self.assertIn("was not saved", str(e.exception))
        self.assertEqual(self.words, ["sales: reader in shop: +Insert +Update +Delete +Truncate: orders"])
        with self.assertRaises(OSError):                                      # now the portal knows it cannot store, and changes nothing
            self.access.change("sales", "reader", "shop", {"orders": 1}, {}, {}, "ada", self.words.append)
        self.assertEqual(self.db.has("reader", "orders"), 79)


if __name__ == "__main__":
    unittest.main()
