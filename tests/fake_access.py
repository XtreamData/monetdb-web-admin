"""A small stand-in for MonetDB's users, roles, schemas and rights, with the rules of MonetDB that matter to the helper."""
import contextlib
import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "helper"))
import access  # noqa: E402

BITS = {**access.RIGHTS, **{kind: access.EXECUTE for kind, _ in access.ROUTINES.values()}}


class Error(Exception):
    pass


class Monet:
    def __init__(self):
        self.auths = {1: ["public", 0], 2: ["sysadmin", 0], 3: ["monetdb", 0], 50: [access.LOGIN, 3]}
        self.users = {"monetdb": ["MonetDB Admin", 2000, 3], access.LOGIN: ["Web Admin helper", 2000, 50]}
        self.members, self.rights = [(50, 2)], {}            # rights: {(who, object): bits}
        self.schemas = {2000: ["sys", 2, True]}
        self.tables, self.routines, self.args = {}, {}, []   # {id: [schema, name, type]}
        self.next, self.said, self.saved = 7000, [], None

    # --- for the tests

    def make(self, kind, schema, name, of=0, args=()):
        self.next += 1
        {"table": self.tables, "routine": self.routines}[kind][self.next] = [self.schema(schema), name, of]
        self.args += [(self.next, t, 0, 0) for t in args]
        return self.next

    def who(self, name):
        found = [i for i, (n, _) in self.auths.items() if n == name]
        if not found:
            raise Error(f"no such user or role '{name}'")
        return found[0]

    def schema(self, name):
        return next(i for i, s in self.schemas.items() if s[0] == name)

    def has(self, who, name):
        i = next(i for i, t in {**self.tables, **self.routines}.items() if t[1] == name)
        return self.rights.get((self.who(who), i), 0)

    @contextlib.contextmanager
    def asking(self, name=None, seconds=0):
        kept = copy.deepcopy({k: v for k, v in self.__dict__.items() if k != "said"})
        try:
            yield self.ask
            if self.saved == "open":
                raise AssertionError("a change was not committed")
        except Error as e:
            self.__dict__.update(kept)
            raise access.Refused("failed", str(e)) from None
        except Exception:
            self.__dict__.update(kept)
            raise

    def ask(self, key, *args, **names):
        access.named(access.SQL[key], names, args)           # the names must fit into the statement
        if access.SQL[key].startswith("SELECT"):
            return getattr(self, "see_" + key)(*args)
        self.said.append(key)
        if key.startswith(("give_", "take_")) and key[5:] in BITS:
            return self.right(key[:4] == "give", key[5:], **names)
        return getattr(self, "do_" + key)(*args, **names)

    # --- reading

    def see_auths(self):
        return [(i, n, g) for i, (n, g) in self.auths.items()]

    def see_users(self):
        return [(n, *u) for n, u in self.users.items()]

    def see_members(self):
        return list(self.members)

    def see_schemas(self):
        return [(i, *s) for i, s in self.schemas.items()]

    def see_count_tables(self):
        return [(s, kind, 1) for s, _, kind in self.tables.values()]

    def see_count_routines(self):
        return [(s, 1) for s, _, _ in self.routines.values()]

    def see_count_sequences(self):
        return []

    see_count_types = see_count_sequences

    def see_count_rights(self):
        return [(w, sum(1 for (x, i), r in self.rights.items() if x == w and i in self.tables and r)) for w in {w for w, _ in self.rights}]

    def see_tables(self, schema):
        return sorted(((i, n, k) for i, (s, n, k) in self.tables.items() if s == schema), key=lambda t: t[1])

    def see_routines(self, schema):
        return sorted(((i, n, k) for i, (s, n, k) in self.routines.items() if s == schema), key=lambda t: t[1])

    def see_arguments(self, schema):
        return [a for a in self.args if self.routines[a[0]][0] == schema]

    def see_rights(self, who):
        return [(i, r) for (w, i), r in self.rights.items() if w == who and r]

    def see_column_rights(self, who):
        return []

    def see_all_tables(self):
        return [(s, i) for i, (s, _, _) in self.tables.items()]

    def see_all_routines(self):
        return [(s, i) for i, (s, _, _) in self.routines.items()]

    # --- changing

    def do_begin(self):
        self.saved = "open"

    def do_commit(self):
        self.saved = None

    def new(self, name, grantor):
        if any(n == name for n, _ in self.auths.values()):
            raise Error(f"'{name}' already exists")
        self.next += 1
        self.auths[self.next] = [name, grantor]
        return self.next

    def do_create_user(self, password, full, name, schema):
        assert len(password) == 128, "the password must be sent as a hash"
        i = self.new(name, 50)
        self.users[name] = [full, self.schema(schema), i]

    def do_create_user_and_schema(self, password, full, name):
        assert len(password) == 128, "the password must be sent as a hash"
        i = self.new(name, 50)
        self.next += 1
        self.schemas[self.next] = [name, i, False]
        self.users[name] = [full, self.next, i]

    def do_default_role(self, name, role):
        who, role = self.who(name), self.who(role)
        self.users[name][2] = role
        if who != role and (who, role) not in self.members:
            self.members.append((who, role))

    def do_start_in_sys(self, name):
        self.users[name][1] = 2000

    def do_create_role(self, name):
        self.new(name, 2)

    def do_delete_role(self, name):
        if name in self.users:
            raise Error("is a USER not a ROLE")
        i = self.who(name)
        del self.auths[i]
        self.members = [m for m in self.members if m[1] != i]

    def do_give_role(self, role, name):
        pair = self.who(name), self.who(role)
        if pair in self.members:
            raise Error("already has ROLE")
        self.members.append(pair)

    def do_take_role(self, role, name):
        pair = self.who(name), self.who(role)
        if pair not in self.members:
            raise Error("does not have ROLE")
        self.members.remove(pair)

    def do_delete_user(self, name):
        i = self.who(name)
        if any(s[1] == i for s in self.schemas.values()):
            raise Error("owns a schema")
        self.users.pop(name, None)
        del self.auths[i]
        self.members = [m for m in self.members if m[0] != i]
        self.rights = {k: r for k, r in self.rights.items() if k[0] != i}
        for other in [n for n, g in self.auths.values() if g == i]:
            self.do_delete_user(other)

    def do_create_schema(self, name, owner):
        self.next += 1
        self.schemas[self.next] = [name, self.who(owner), False]

    def do_delete_schema(self, name):
        i = self.schema(name)
        if any(t[0] == i for t in (*self.tables.values(), *self.routines.values())) or any(u[1] == i for u in self.users.values()):
            raise Error("there are database objects which depend on it")
        del self.schemas[i]

    def right(self, give, what, schema, name, table=None, routine=None, args=""):
        where, bit = self.schema(schema), BITS[what]
        found = [i for i, (s, n, _) in (self.tables if table else self.routines).items() if s == where and n == (table or routine)]
        if args:
            found = [i for i in found if "(" + ", ".join(t for f, t, _, _ in self.args if f == i) + ")" == args]
        if len(found) != 1:
            raise Error("no such object, or several")
        key = self.who(name), found[0]
        if give == bool(self.rights.get(key, 0) & bit):
            raise Error("already has this privilege" if give else "does not have this privilege")
        self.rights[key] = self.rights.get(key, 0) ^ bit


def shop():
    """The example of the pictures."""
    m = Monet()

    def do(action, **request):
        with m.asking() as ask:
            return action(ask, request)
    for role in ("reader", "loader"):
        do(access.create_role, name=role)
    do(access.create_schema, name="shop", owner="loader")
    do(access.create_schema, name="raw", owner="loader")
    for t in ("customers", "orders", "order_lines", "products"):
        m.make("table", "shop", t)
    m.make("table", "shop", "sales_per_day", 1)
    m.make("table", "raw", "events")
    m.make("routine", "shop", "add_vat", 1, ("decimal",))
    m.make("routine", "shop", "order_total", 1, ("int",))
    m.make("routine", "shop", "close_day", 2)
    for name, full, schema, role in (("maria", "Maria Berg", None, "reader"), ("etl", "Nightly load", "raw", "loader"), ("report", "Report server", "shop", "reader")):
        access.create_user(m.ask, {"name": name, "full": full, "schema": schema, "role": role, "password": "x" * 12}, lambda p: p.ljust(128, "x"))
    do(access.change_rights, name="reader", schema="shop", tables={t: 1 for t in ("customers", "orders", "order_lines", "products", "sales_per_day")}, functions={})
    do(access.change_rights, name="loader", schema="shop", tables={"orders": 79, "order_lines": 79, "customers": 7, "products": 7, "sales_per_day": 1}, functions={})
    do(access.change_rights, name="maria", schema="shop", tables={"orders": 5}, functions={})
    m.said.clear()
    return m
