"""Everything the portal reads from and writes to its own database, except readings."""
import contextlib
import os

import collector as c

SQL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sql")
USER_COLUMNS = ("user_id", "user_name", "display_name", "user_role", "password_hash",
                "must_change_password", "is_enabled", "created_at", "last_sign_in_at")


@contextlib.contextmanager
def transaction():
    conn = c.connect()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    finally:
        conn.close()                          # anything not committed is undone


# --- schema versions -----------------------------------------------------------

def migrate(say=print):
    """Applies the numbered files in sql/ that this database does not have yet."""
    files = sorted(f for f in os.listdir(SQL_DIR) if f[:3].isdigit() and f.endswith(".sql"))
    with transaction() as cur:
        def exists(table):
            return cur.execute("SELECT t.id FROM sys.tables t JOIN sys.schemas s ON t.schema_id = s.id"
                               " WHERE s.name = 'webadmin' AND t.name = %s", (table,))
        if not exists("schema_versions"):
            had_first = exists("servers")
            cur.execute("CREATE TABLE webadmin.schema_versions"
                        " (version_number INT NOT NULL PRIMARY KEY, applied_at TIMESTAMP NOT NULL)")
            if had_first:                     # version 1 was installed before versions were recorded
                cur.execute("INSERT INTO webadmin.schema_versions VALUES (1, %s)", (c.utcnow(),))
        cur.execute("SELECT version_number FROM webadmin.schema_versions")
        have = {r[0] for r in cur.fetchall()}
    for f in files:
        n = int(f[:3])
        if n in have:
            continue
        with open(os.path.join(SQL_DIR, f)) as fh:
            text = "\n".join(line.split("--")[0] for line in fh)
        with transaction() as cur:            # a file is applied completely or not at all
            for statement in filter(None, (s.strip() for s in text.split(";"))):
                cur.execute(statement)
            cur.execute("INSERT INTO webadmin.schema_versions VALUES (%s, %s)", (n, c.utcnow()))
        say(f"Applied {f}")


# --- users ----------------------------------------------------------------------

def users():
    with transaction() as cur:
        cur.execute(f"SELECT {', '.join(USER_COLUMNS)} FROM webadmin.portal_users ORDER BY user_name")
        return [dict(zip(USER_COLUMNS, r)) for r in cur.fetchall()]


def add_user(name, display, role, password_hash, must_change, audit=None):
    with transaction() as cur:
        cur.execute("INSERT INTO webadmin.portal_users (user_name, display_name, user_role, password_hash,"
                    " must_change_password, is_enabled, created_at) VALUES (%s, %s, %s, %s, %s, TRUE, %s)",
                    (name, display, role, password_hash, must_change, c.utcnow()))
        write_audit(cur, audit)


def change_user(user_id, changes, audit=None):
    allowed = {"display_name", "user_role", "password_hash", "must_change_password", "is_enabled", "last_sign_in_at"}
    if not changes or not set(changes) <= allowed:
        raise ValueError("unknown column")
    with transaction() as cur:
        cur.execute(f"UPDATE webadmin.portal_users SET {', '.join(k + ' = %s' for k in changes)} WHERE user_id = %s",
                    (*changes.values(), user_id))
        write_audit(cur, audit)


# --- audit log ------------------------------------------------------------------

def write_audit(cur, entry):
    if entry:
        cur.execute("INSERT INTO webadmin.audit_log (happened_at, portal_user, action_name, command_text, outcome,"
                    " error_message, client_address) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (entry["at"], entry["user"], entry["action"], entry.get("detail"), entry["outcome"],
                     entry.get("error"), entry.get("address")))


def add_audit(entries):
    with transaction() as cur:
        for e in entries:
            write_audit(cur, e)


def audit(search, before, limit):
    where, args = ["audit_id < %s"], [before]
    if search:
        where.append("(lower(portal_user) LIKE %s ESCAPE '|' OR lower(action_name) LIKE %s ESCAPE '|'"
                     " OR lower(command_text) LIKE %s ESCAPE '|')")
        s = search.lower().replace("|", "||").replace("%", "|%").replace("_", "|_")
        args += [f"%{s}%"] * 3
    with transaction() as cur:
        cur.execute("SELECT audit_id, happened_at, portal_user, action_name, command_text, outcome, error_message,"
                    f" client_address FROM webadmin.audit_log WHERE {' AND '.join(where)}"
                    f" ORDER BY audit_id DESC LIMIT {int(limit)}", tuple(args))
        keys = ("id", "at", "user", "action", "detail", "outcome", "error", "address")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


# --- settings ---------------------------------------------------------------------

def settings():
    with transaction() as cur:
        cur.execute("SELECT setting_name, setting_value FROM webadmin.portal_settings")
        return dict(cur.fetchall())


def save_setting(name, value, user, audit=None):
    with transaction() as cur:
        if not cur.execute("UPDATE webadmin.portal_settings SET setting_value = %s, changed_at = %s, changed_by = %s"
                           " WHERE setting_name = %s", (value, c.utcnow(), user, name)):
            cur.execute("INSERT INTO webadmin.portal_settings VALUES (%s, %s, %s, %s)", (name, value, c.utcnow(), user))
        write_audit(cur, audit)


# --- query history -------------------------------------------------------------------

def query_log_rules():
    with transaction() as cur:
        cur.execute("SELECT database_name, is_enabled, minimum_ms FROM webadmin.query_log_rules")
        return {r[0]: {"enabled": r[1], "minimum_ms": r[2]} for r in cur.fetchall()}


def save_query_log_rule(database, enabled, minimum_ms, user, audit=None):
    with transaction() as cur:
        if not cur.execute("UPDATE webadmin.query_log_rules SET is_enabled = %s, minimum_ms = %s, changed_at = %s,"
                           " changed_by = %s WHERE database_name = %s", (enabled, minimum_ms, c.utcnow(), user, database)):
            cur.execute("INSERT INTO webadmin.query_log_rules VALUES (%s, %s, %s, %s, %s)",
                        (database, enabled, minimum_ms, c.utcnow(), user))
        write_audit(cur, audit)


def add_queries(rows):
    with transaction() as cur:
        cur.executemany("INSERT INTO webadmin.query_history (database_id, query_id, query_owner, started_at, stopped_at,"
                        " query_text, optimizer_pipe, optimize_usec, run_usec, ship_usec, result_tuples, cpu_pct, io_wait_pct,"
                        " outcome) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)


def find_queries(database=None, user=None, search=None, since=None, minimum_ms=0, slowest=False, offset=0, limit=50):
    where, args = ["q.run_usec + q.ship_usec >= %s"], [minimum_ms * 1000]
    for test, value in (("d.database_name = %s", database), ("q.query_owner = %s", user), ("q.started_at >= %s", since)):
        if value:
            where.append(test)
            args.append(value)
    if search:
        where.append("lower(q.query_text) LIKE %s ESCAPE '|'")
        args.append("%" + search.lower().replace("|", "||").replace("%", "|%").replace("_", "|_") + "%")
    order = "q.run_usec + q.ship_usec DESC, q.started_at DESC" if slowest else "q.started_at DESC, q.query_id DESC"
    with transaction() as cur:
        cur.execute("SELECT d.database_name, q.query_owner, q.started_at, q.query_text, q.optimize_usec, q.run_usec,"
                    " q.ship_usec, q.result_tuples, q.cpu_pct, q.io_wait_pct, q.outcome FROM webadmin.query_history q"
                    " JOIN webadmin.monitored_databases d ON d.database_id = q.database_id"
                    f" WHERE {' AND '.join(where)} ORDER BY {order} LIMIT {int(limit)} OFFSET {int(offset)}", tuple(args))
        keys = ("database", "user", "started", "query", "optimize_us", "run_us", "ship_us", "tuples", "cpu", "io", "outcome")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


def remove_queries_older_than(moment):
    with transaction() as cur:
        return cur.execute("DELETE FROM webadmin.query_history WHERE started_at < %s", (moment,))


def query_history_older_than(moment):
    with transaction() as cur:
        cur.execute("SELECT count(*) FROM webadmin.query_history WHERE started_at < %s", (moment,))
        return cur.fetchone()[0]
