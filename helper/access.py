"""Users, roles, schemas and rights of one database. The rules of MonetDB that matter here are in docs/architecture.md.

Only names and rights, never what is in a table. Every change is one transaction: done completely, or not at all.
"""
import re


class Refused(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


LOGIN = "webadmin_helper"
PROTECTED = {"monetdb", ".snapshot", LOGIN, "portal"}            # logins that nobody changes here
BUILT_IN = {"public", "sysadmin"}                                # roles that MonetDB itself made
RIGHTS = {"select": 1, "insert": 4, "update": 2, "delete": 8, "truncate": 64}    # and MonetDB's numbers for them
WORDS = {"select": "Read", "insert": "Insert", "update": "Update", "delete": "Delete", "truncate": "Truncate"}
ALL, EXECUTE = sum(RIGHTS.values()), 16
ROUTINES = {1: ("function", "FUNCTION"), 2: ("procedure", "PROCEDURE"), 3: ("aggregate", "AGGREGATE"), 4: ("filter", "FILTER FUNCTION"),
            5: ("function", "FUNCTION"), 6: ("window", "WINDOW"), 7: ("loader", "LOADER")}
NEW_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
MOST = 5000                                   # tables or functions of one schema
# Types that can be written the same way as they are listed. Needed only when several functions have the same name
PLAIN = {"boolean", "tinyint", "smallint", "int", "bigint", "hugeint", "real", "double", "date", "varchar", "char", "clob", "blob", "url", "inet", "uuid", "json", "decimal"}

_MINE = '"system" = FALSE'
# {name} is always a name in quotes, except {args}, which is built from PLAIN. CURRENT_ROLE is sysadmin: what the
# helper's own login gives would disappear together with that login
SQL = {
    "begin": "START TRANSACTION",
    "commit": "COMMIT",
    "auths": "SELECT id, name, grantor FROM sys.auths",
    "users": "SELECT name, fullname, default_schema, default_role FROM sys.users",
    "members": "SELECT login_id, role_id FROM sys.user_role",
    "schemas": 'SELECT id, name, "authorization", "system" FROM sys.schemas',
    "count_tables": f"SELECT schema_id, type, count(*) FROM sys.tables WHERE {_MINE} AND temporary = 0 GROUP BY schema_id, type",
    "count_routines": f"SELECT schema_id, count(*) FROM sys.functions WHERE {_MINE} GROUP BY schema_id",
    "count_sequences": "SELECT schema_id, count(*) FROM sys.sequences GROUP BY schema_id",
    "count_types": "SELECT schema_id, count(*) FROM sys.types GROUP BY schema_id",
    "count_rights": f"SELECT p.auth_id, count(DISTINCT p.obj_id) FROM sys.privileges AS p JOIN sys.tables AS t ON t.id = p.obj_id WHERE t.{_MINE} GROUP BY p.auth_id",
    "tables": f"SELECT id, name, type FROM sys.tables WHERE schema_id = %s AND {_MINE} AND temporary = 0 ORDER BY name",
    "routines": f"SELECT id, name, type FROM sys.functions WHERE schema_id = %s AND {_MINE} ORDER BY name, id",
    "arguments": "SELECT a.func_id, a.type, a.type_digits, a.type_scale FROM sys.args AS a JOIN sys.functions AS f ON f.id = a.func_id"
                 f' WHERE f.schema_id = %s AND f.{_MINE} AND a."inout" = 1 ORDER BY a.func_id, a."number"',
    "rights": "SELECT obj_id, privileges FROM sys.privileges WHERE auth_id = %s",
    "column_rights": "SELECT DISTINCT c.table_id FROM sys.privileges AS p JOIN sys.columns AS c ON c.id = p.obj_id WHERE p.auth_id = %s",
    "all_tables": f"SELECT schema_id, id FROM sys.tables WHERE {_MINE} AND temporary = 0",
    "all_routines": f"SELECT schema_id, id FROM sys.functions WHERE {_MINE}",
    "create_user": "CREATE USER {name} WITH ENCRYPTED PASSWORD %s NAME %s SCHEMA {schema}",
    "create_user_and_schema": "CREATE USER {name} WITH ENCRYPTED PASSWORD %s NAME %s",
    "default_role": "ALTER USER {name} DEFAULT ROLE {role}",
    "start_in_sys": 'ALTER USER {name} SET SCHEMA "sys"',
    "new_password": "ALTER USER {name} WITH ENCRYPTED PASSWORD %s",
    "delete_user": "DROP USER {name}",
    "create_role": "CREATE ROLE {name} WITH ADMIN CURRENT_ROLE",
    "delete_role": "DROP ROLE {name}",
    "give_role": "GRANT {role} TO {name} FROM CURRENT_ROLE",
    "take_role": "REVOKE {role} FROM {name} FROM CURRENT_ROLE",
    "create_schema": "CREATE SCHEMA {name} AUTHORIZATION {owner}",
    "delete_schema": "DROP SCHEMA {name} RESTRICT",              # MonetDB refuses this if anything is in it
    **{f"give_{right}": f"GRANT {right.upper()} ON TABLE {{schema}}.{{table}} TO {{name}} FROM CURRENT_ROLE" for right in RIGHTS},
    **{f"take_{right}": f"REVOKE {right.upper()} ON TABLE {{schema}}.{{table}} FROM {{name}} FROM CURRENT_ROLE" for right in RIGHTS},
    **{f"give_{kind}": f"GRANT EXECUTE ON {word} {{schema}}.{{routine}}{{args}} TO {{name}} FROM CURRENT_ROLE" for kind, word in dict(ROUTINES.values()).items()},
    **{f"take_{kind}": f"REVOKE EXECUTE ON {word} {{schema}}.{{routine}}{{args}} FROM {{name}} FROM CURRENT_ROLE" for kind, word in dict(ROUTINES.values()).items()},
}


def quoted(name):
    if not isinstance(name, str) or not 0 < len(name) <= 1024 or not name.isprintable() or name.startswith("%"):
        raise Refused("invalid", "One of the names has characters that the portal cannot handle. Do this with SQL.")
    return '"' + name.replace('"', '""') + '"'


def named(sql, names, args):
    """Puts names into a statement. Values go in later, by %s, so a % in a name is doubled then."""
    ready = {key: value if key == "args" else quoted(value) for key, value in names.items()}
    if args:
        ready = {key: value.replace("%", "%%") for key, value in ready.items()}
    return sql.format(**ready)


class Everyone:
    """All users, roles and schemas of a database."""

    def __init__(self, ask):
        self.auths = {i: (name, grantor) for i, name, grantor in ask("auths")}
        self.ids = {name: i for i, (name, _) in self.auths.items()}
        self.users = {name: (full, schema, role) for name, full, schema, role in ask("users")}
        self.members = [(self.name(who), self.name(role)) for who, role in ask("members")]
        self.schemas = {i: (name, self.name(owner), bool(system)) for i, name, owner, system in ask("schemas")}
        self.schema_ids = {name: i for i, (name, _, _) in self.schemas.items()}

    def name(self, i):
        return self.auths[i][0] if i in self.auths else None

    def roles_of(self, user):
        return sorted(role for who, role in self.members if who == user and role)

    def default_role(self, user):
        role = self.name(self.users[user][2])
        return None if role == user else role

    def owns(self, name):
        return sorted(schema for schema, owner, _ in self.schemas.values() if owner == name)

    def made(self, name):
        """Everyone that MonetDB deletes together with this user: whom it created, whom those created, and so on."""
        found, look = set(), [self.ids[name]]
        while look:
            by = look.pop()
            for i, (other, grantor) in self.auths.items():
                if grantor == by and i != by and other != name and other not in found:
                    found.add(other)
                    look.append(i)
        return sorted(found)

    def user(self, name):
        if name not in self.users:
            raise Refused("gone", "There is no such user in this database any more.")
        if name in PROTECTED:
            raise Refused("protected", "This user is protected. MonetDB or the portal needs it.")

    def role(self, name):
        if name not in self.ids or name in self.users:
            raise Refused("gone", "There is no such role in this database any more.")
        if name in BUILT_IN:
            raise Refused("protected", "MonetDB itself made this role.")

    def grantee(self, name):
        (self.user if name in self.users else self.role)(name)
        return self.ids[name]

    def schema(self, name):
        i = self.schema_ids.get(name)
        if i is None:
            raise Refused("gone", "There is no such schema in this database any more.")
        if self.schemas[i][2]:
            raise Refused("protected", "This schema belongs to MonetDB itself.")
        return i


def new_name(name, what):
    if not isinstance(name, str) or not NEW_NAME.fullmatch(name):
        raise Refused("invalid", f"For the name of a {what}, use small letters, digits and _, at most 63, and begin with a letter.")
    return name


def good_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 128 or not password.isprintable() or password != password.strip():
        raise Refused("invalid", "Use a password of 12 to 128 characters, without a space at the beginning or end.")
    return password


def contents(ask):
    """{schema_id: [tables, views, functions, other things]}"""
    found = {}
    for schema, kind, n in ask("count_tables"):
        found.setdefault(schema, [0, 0, 0, 0])[kind == 1] += n
    for place, key in ((2, "count_routines"), (3, "count_sequences"), (3, "count_types")):
        for schema, n in ask(key):
            found.setdefault(schema, [0, 0, 0, 0])[place] += n
    return found


def overview(ask):
    e, inside, rights = Everyone(ask), contents(ask), dict(ask("count_rights"))
    users = [{"name": name, "full": full, "schema": e.schemas.get(schema, (None,))[0], "roles": e.roles_of(name), "default": e.default_role(name),
              "rights": rights.get(e.ids.get(name), 0), "owns": e.owns(name), "made": e.made(name) if name in e.ids else [], "protected": name in PROTECTED}
             for name, (full, schema, _) in e.users.items()]
    roles = [{"name": name, "members": sorted(who for who, role in e.members if role == name and who), "rights": rights.get(i, 0),
              "owns": e.owns(name), "protected": name in BUILT_IN} for name, i in e.ids.items() if name not in e.users]
    schemas = [{"name": name, "owner": owner, "owner_kind": "user" if owner in e.users else "role", "protected": system,
                **dict(zip(("tables", "views", "functions", "others"), inside.get(i, [0, 0, 0, 0]) if not system else [0, 0, 0, 0])),
                "users": sorted(u for u, (_, start, _) in e.users.items() if start == i)}
               for i, (name, owner, system) in e.schemas.items() if not system or name == "sys"]
    return {key: sorted(found, key=lambda x: (x["protected"], x["name"])) for key, found in (("users", users), ("roles", roles), ("schemas", schemas))}


def mask(rows):
    """{object: its rights as one number}"""
    found = {}
    for i, privileges in rows:
        found[i] = found.get(i, 0) | privileges
    return found


def written(types):
    """The arguments as MonetDB wants them in a statement, or None if this cannot be done safely."""
    out = []
    for kind, digits, scale in types:
        if kind not in PLAIN:
            return None
        out.append(f"decimal({int(digits)},{int(scale)})" if kind == "decimal" else f"{kind}({int(digits)})" if kind in ("varchar", "char") and digits else kind)
    return "(" + ", ".join(out) + ")"


class Inside:
    """What is in a schema, and which rights one user or role has there."""

    def __init__(self, ask, who, schema):
        self.tables = ask("tables", schema)
        self.routines = ask("routines", schema)
        self.types = {}
        for i, *kind in ask("arguments", schema):
            self.types.setdefault(i, []).append(kind)
        self.has = mask(ask("rights", who))

    def one(self, i):
        """(kind for the statement, name, arguments) of a function."""
        _, name, kind = next(r for r in self.routines if r[0] == i)
        kind = ROUTINES.get(kind, (None,))[0]
        args = "" if sum(r[1] == name for r in self.routines) == 1 else written(self.types.get(i, []))
        if kind is None or args is None:
            raise Refused("invalid", f"There are several functions {name}, or it is of a special kind. Give or take this right with SQL.")
        return kind, name, args


def rights(ask, request):
    e = Everyone(ask)
    who, schema = e.grantee(request.get("name")), e.schema(request.get("schema"))
    here, some = Inside(ask, who, schema), {i for i, in ask("column_rights", who)}
    return {"name_id": who, "schema_id": schema, "known": {"tables": [t[0] for t in here.tables], "functions": [r[0] for r in here.routines]}, "owner": e.schemas[schema][1], "owner_kind": "user" if e.schemas[schema][1] in e.users else "role", "more": max(len(here.tables), len(here.routines)) > MOST,
            "tables": [{"name": name, "view": kind == 1, "rights": here.has.get(i, 0) & ALL, "columns": i in some} for i, name, kind in here.tables[:MOST]],
            "functions": [{"id": i, "name": name, "kind": ROUTINES.get(kind, ("other",))[0], "execute": bool(here.has.get(i, 0) & EXECUTE),
                           "types": ", ".join(f"{t}({d},{s})" if t == "decimal" else f"{t}({d})" if t in ("varchar", "char") and d else t for t, d, s in here.types.get(i, []))}
                          for i, name, kind in here.routines[:MOST]]}


def give_and_take(ask, here, name, schema, tables, routines):
    """tables: {id: rights}, routines: {id: yes or no}. Changes only what differs, and says what it did."""
    done, names = [], {i: n for i, n, _ in here.tables}
    for i, wanted in tables.items():
        has, words = here.has.get(i, 0), []
        for right, bit in RIGHTS.items():
            if (wanted & bit) != (has & bit):
                ask(f"{'give' if wanted & bit else 'take'}_{right}", schema=schema, table=names[i], name=name)
                words.append(("+" if wanted & bit else "-") + WORDS[right])
        if words:
            done.append([names[i], " ".join(words)])
    for i, wanted in routines.items():
        if wanted != bool(here.has.get(i, 0) & EXECUTE):
            kind, routine, args = here.one(i)
            ask(f"{'give' if wanted else 'take'}_{kind}", schema=schema, routine=routine, args=args, name=name)
            done.append([routine + (args or "()"), ("+" if wanted else "-") + "Execute"])
    return done


def change_rights(ask, request):
    tables, routines = request.get("tables"), request.get("functions")
    if not isinstance(tables, dict) or not isinstance(routines, dict) or len(tables) > MOST or len(routines) > MOST \
            or not all(type(m) is int and m & ALL == m for m in tables.values()) or not all(type(yes) is bool for yes in routines.values()):
        raise Refused("invalid", "The request is not complete.")
    name, schema_name = request.get("name"), request.get("schema")
    ask("begin")
    e = Everyone(ask)
    who, schema = e.grantee(name), e.schema(schema_name)
    here = Inside(ask, who, schema)
    ids, known = {n: i for i, n, _ in here.tables}, {str(r[0]): r[0] for r in here.routines}
    if not set(tables) <= set(ids) or not set(routines) <= set(known):
        raise Refused("gone", "A table or function is not there any more. Load the page again.")
    tables, routines = {ids[n]: m for n, m in tables.items()}, {known[i]: yes for i, yes in routines.items()}
    done = give_and_take(ask, here, name, schema_name, tables, routines)
    now = mask(ask("rights", who))
    if any(now.get(i, 0) & ALL != m for i, m in tables.items()) or any(bool(now.get(i, 0) & EXECUTE) != yes for i, yes in routines.items()):
        raise Refused("failed", "MonetDB did not take over all rights, so nothing was changed. Do this with SQL.")
    ask("commit")
    return {"done": done, "name_id": who, "schema_id": schema}


def is_rule(rule):
    return isinstance(rule, dict) and rule.get("kind") in ("tables", "functions") and all(isinstance(rule.get(k), str) for k in ("name", "schema")) \
        and all(type(rule.get(k)) is int for k in ("name_id", "schema_id", "rights")) and rule["rights"] & ALL == rule["rights"] \
        and isinstance(rule.get("new"), list) and all(type(i) is int for i in rule["new"])


def give_new(ask, rule):
    """An Admin ticked "Also for tables made later". The portal says which tables or functions are new to this rule.
    Whoever has the same name by chance gets nothing: the numbers count too."""
    ask("begin")
    e = Everyone(ask)
    if e.ids.get(rule["name"]) != rule["name_id"] or e.schema_ids.get(rule["schema"]) != rule["schema_id"] or rule["name"] in PROTECTED | BUILT_IN:
        ask("commit")
        return {"gone": True}
    here, new = Inside(ask, rule["name_id"], rule["schema_id"]), set(rule["new"])
    done, left = [], []
    if rule["kind"] == "tables":              # of a view, only reading makes sense
        wanted = {i: here.has.get(i, 0) & ALL | rule["rights"] & (RIGHTS["select"] if kind == 1 else ALL) for i, _, kind in here.tables if i in new}
        done = give_and_take(ask, here, rule["name"], rule["schema"], wanted, {})
    else:
        for i, name, _ in here.routines:
            if i in new:
                try:
                    done += give_and_take(ask, here, rule["name"], rule["schema"], {}, {i: True})
                except Refused:               # one that needs SQL does not hold up the others
                    left.append(name)
    ask("commit")
    return {"gone": False, "done": done, "left": left}


def create_user(ask, request, hashed):
    name, password = new_name(request.get("name"), "user"), good_password(request.get("password"))
    full, schema, role = request.get("full"), request.get("schema"), request.get("role")
    if not isinstance(full, str) or not 0 < len(full) <= 200 or not full.isprintable():
        raise Refused("invalid", "Enter the full name.")
    ask("begin")
    e = Everyone(ask)
    if name in e.ids:
        raise Refused("gone", "There is a user or role with this name already.")
    if schema is None:                        # one of its own. MonetDB would silently take over one with this name
        if name in e.schema_ids:
            raise Refused("gone", f"There is a schema {name} already. Choose it, or another one.")
        ask("create_user_and_schema", hashed(password), full, name=name)
    else:
        if schema not in e.schema_ids:
            raise Refused("gone", "There is no such schema in this database any more.")
        ask("create_user", hashed(password), full, name=name, schema=schema)
    if role is not None:                      # in a second step. Otherwise the new schema would belong to the role
        e.role(role)
        ask("default_role", name=name, role=role)
    ask("commit")
    return {}


def change_roles(ask, request):
    name, roles, default = request.get("name"), request.get("roles"), request.get("default")
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles) or default is not None and default not in roles:
        raise Refused("invalid", "The role that counts at sign-in must be one of the roles of this user.")
    ask("begin")
    e = Everyone(ask)
    e.user(name)
    has, wanted = set(e.roles_of(name)), set(roles)
    for role in sorted(has ^ wanted):
        if role != "sysadmin":
            e.role(role)
    if "sysadmin" in wanted - has and request.get("sysadmin") is not True:
        raise Refused("invalid", "Giving sysadmin must be confirmed.")
    for role in sorted(wanted - has):
        ask("give_role", role=role, name=name)
    if default != e.default_role(name):       # before a role is taken away. Someone whose default role is gone cannot sign in
        ask("default_role", name=name, role=default or name)
    for role in sorted(has - wanted):
        ask("take_role", role=role, name=name)
    ask("commit")
    return {"given": sorted(wanted - has), "taken": sorted(has - wanted), "default": default, "default_before": e.default_role(name)}


def delete_user(ask, request):
    name = request.get("name")
    ask("begin")
    e = Everyone(ask)
    e.user(name)
    also = e.made(name)
    if PROTECTED & set(also):
        raise Refused("protected", "This user created one that the portal or MonetDB needs, and MonetDB would delete both.")
    if also != request.get("also"):
        raise Refused("gone", "MonetDB would also delete others than were shown. Load the page again.")
    own = e.owns(name)
    if own != request.get("schemas"):
        raise Refused("gone", "The schemas of this user are not the same as were shown. Load the page again.")
    for one in also:
        no_owner(e, one)
    if own:                                   # an empty schema of its own goes too. A user cannot be deleted while it owns one
        inside = contents(ask)
        for schema in own:
            i = e.schema(schema)
            if any(inside.get(i, [0])) or any(start == i for user, (_, start, _) in e.users.items() if user != name):
                raise Refused("gone", f"{name} is the owner of schema {schema}, and that is not empty or others start in it. MonetDB cannot change"
                                      " the owner of a schema, so this user must stay, or someone empties the schema first.")
        ask("start_in_sys", name=name)
        for schema in own:
            ask("delete_schema", name=schema)
    for user in e.users:                      # a role that this user made goes too, and may be the default role of someone else
        if user not in (name, *also) and e.default_role(user) in also:
            ask("default_role", name=user, role=user)
    ask("delete_user", name=name)
    ask("commit")
    return {"also": also}


def no_owner(e, name):
    if e.owns(name):
        raise Refused("gone", f"{name} is the owner of schema {', '.join(e.owns(name))}. MonetDB cannot change the owner of a schema, so delete that schema first.")


def create_role(ask, request):
    name = new_name(request.get("name"), "role")
    ask("begin")
    if name in Everyone(ask).ids:
        raise Refused("gone", "There is a user or role with this name already.")
    ask("create_role", name=name)
    ask("commit")
    return {}


def delete_role(ask, request):
    name = request.get("name")
    ask("begin")
    e = Everyone(ask)
    e.role(name)
    no_owner(e, name)
    members = sorted(who for who, role in e.members if role == name and who)
    for user in e.users:                      # otherwise they could not sign in any more
        if e.default_role(user) == name:
            ask("default_role", name=user, role=user)
    ask("delete_role", name=name)
    ask("commit")
    return {"members": members}


def create_schema(ask, request):
    name, owner = new_name(request.get("name"), "schema"), request.get("owner")
    ask("begin")
    e = Everyone(ask)
    if name in e.schema_ids:
        raise Refused("gone", "There is a schema with this name already.")
    if owner != "sysadmin":
        e.grantee(owner)
    ask("create_schema", name=name, owner=owner)
    ask("commit")
    return {}


def delete_schema(ask, request):
    name = request.get("name")
    ask("begin")
    e = Everyone(ask)
    i = e.schema(name)
    if any(contents(ask).get(i, [0])):
        raise Refused("gone", "This schema is not empty. The portal deletes only empty schemas, so that it can never delete data.")
    starting = sorted(user for user, (_, start, _) in e.users.items() if start == i)
    if starting:
        raise Refused("gone", f"These users start in this schema: {', '.join(starting)[:300]}. Delete them first, or give them another schema with SQL.")
    ask("delete_schema", name=name)
    ask("commit")
    return {}
