"""Everything the portal reads from and writes to its own database, except readings."""
import contextlib
import json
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


def monetdb_version():
    """The version that runs now, such as 11.55.11 (Dec2025-SP5)."""
    with transaction() as cur:
        cur.execute("SELECT name, value FROM sys.environment WHERE name IN ('monet_version', 'monet_release')")
        found = dict(cur.fetchall())
    return found["monet_version"] + (f" ({found['monet_release']})" if found.get("monet_release") else "")


def schema_version():
    with transaction() as cur:
        cur.execute("SELECT max(version_number) FROM webadmin.schema_versions")
        return cur.fetchone()[0]


def last_size(database_id):
    """Bytes of all tables at the last measurement, or None."""
    with transaction() as cur:
        cur.execute("SELECT sum(columns_bytes + strings_bytes + indexes_bytes) FROM webadmin.table_sizes WHERE database_id = %s AND measured_on ="
                    " (SELECT max(measured_on) FROM webadmin.size_measurements WHERE database_id = %s)", (database_id, database_id))
        n = cur.fetchone()[0]
        return None if n is None else int(n)


def save_setting(name, value, user, audit=None):
    with transaction() as cur:
        if not cur.execute("UPDATE webadmin.portal_settings SET setting_value = %s, changed_at = %s, changed_by = %s"
                           " WHERE setting_name = %s", (value, c.utcnow(), user, name)):
            cur.execute("INSERT INTO webadmin.portal_settings VALUES (%s, %s, %s, %s)", (name, value, c.utcnow(), user))
        write_audit(cur, audit)


# --- alerts ---------------------------------------------------------------------------

def alert_rules():
    with transaction() as cur:
        cur.execute("SELECT rule_id, rule_name, metric_name, comparison, threshold, severity, is_enabled"
                    " FROM webadmin.alert_rules ORDER BY rule_id")
        return {r[2]: {"rule_id": r[0], "name": r[1], "comparison": r[3], "threshold": r[4], "severity": r[5], "enabled": r[6]}
                for r in cur.fetchall()}


def save_alert_rule(metric, threshold, enabled, audit=None):
    with transaction() as cur:
        cur.execute("UPDATE webadmin.alert_rules SET threshold = %s, is_enabled = %s WHERE metric_name = %s",
                    (threshold, enabled, metric))
        write_audit(cur, audit)


ALERT_COLUMNS = ("SELECT a.alert_key, a.rule_id, r.metric_name, d.database_name, a.severity, a.alert_message, a.raised_at, a.cleared_at"
                 " FROM webadmin.alerts a JOIN webadmin.alert_rules r ON r.rule_id = a.rule_id"
                 " LEFT JOIN webadmin.monitored_databases d ON d.database_id = a.database_id")
ALERT_KEYS = ("key", "rule_id", "metric", "database", "severity", "message", "raised_at", "cleared_at")


def open_alerts():
    with transaction() as cur:
        cur.execute(ALERT_COLUMNS + " WHERE a.cleared_at IS NULL")
        return [dict(zip(ALERT_KEYS, r)) for r in cur.fetchall()]


def past_alerts(limit=50):
    with transaction() as cur:
        cur.execute(ALERT_COLUMNS + f" WHERE a.cleared_at IS NOT NULL ORDER BY a.raised_at DESC LIMIT {int(limit)}")
        return [dict(zip(ALERT_KEYS, r)) for r in cur.fetchall()]


def save_alert(alert, server_id, database_id):
    with transaction() as cur:
        if not cur.execute("UPDATE webadmin.alerts SET cleared_at = %s WHERE alert_key = %s AND raised_at = %s",
                           (alert["cleared_at"], alert["key"][:600], alert["raised_at"])):
            cur.execute("INSERT INTO webadmin.alerts (rule_id, server_id, database_id, raised_at, cleared_at, alert_message,"
                        " alert_key, severity) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (alert["rule_id"], server_id, database_id, alert["raised_at"], alert["cleared_at"], alert["message"],
                         alert["key"][:600], alert["severity"]))


# --- query history -------------------------------------------------------------------

# --- sizes of tables -------------------------------------------------------------

def last_measurements():
    """{database_id: the last day it was measured}"""
    with transaction() as cur:
        cur.execute("SELECT database_id, max(measured_on) FROM webadmin.size_measurements GROUP BY database_id")
        return dict(cur.fetchall())


def save_sizes(database_id, day, moment, rows, oldest):
    """Replaces an earlier measurement of the same day, and removes what is older than `oldest`."""
    with transaction() as cur:
        for table in ("table_sizes", "size_measurements"):
            cur.execute(f"DELETE FROM webadmin.{table} WHERE (database_id = %s AND measured_on = %s) OR measured_on < %s", (database_id, day, oldest))
        cur.execute("INSERT INTO webadmin.size_measurements VALUES (%s, %s, %s)", (database_id, day, moment))
        if rows:
            cur.executemany("INSERT INTO webadmin.table_sizes (database_id, measured_on, schema_name, table_name, tuple_count, deleted_count,"
                            " columns_bytes, strings_bytes, indexes_bytes) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)


def measured_days(database_id, limit):
    with transaction() as cur:
        cur.execute("SELECT measured_on, measured_at FROM webadmin.size_measurements WHERE database_id = %s"
                    f" ORDER BY measured_on DESC LIMIT {int(limit)}", (database_id,))
        return cur.fetchall()


def sizes(database_id, day):
    with transaction() as cur:
        cur.execute("SELECT schema_name, table_name, tuple_count, deleted_count, columns_bytes, strings_bytes, indexes_bytes"
                    " FROM webadmin.table_sizes WHERE database_id = %s AND measured_on = %s", (database_id, day))
        return cur.fetchall()


def sizes_per_day(database_id, first):
    with transaction() as cur:
        cur.execute("SELECT measured_on, schema_name, sum(columns_bytes + strings_bytes + indexes_bytes) FROM webadmin.table_sizes"
                    " WHERE database_id = %s AND measured_on >= %s GROUP BY measured_on, schema_name", (database_id, first))
        return [(day, schema, int(size)) for day, schema, size in cur.fetchall()]


# --- table maintenance --------------------------------------------------------------

def maintenance_jobs():
    """{(database_id, kind): (cron schedule, enabled)}"""
    with transaction() as cur:
        cur.execute("SELECT database_id, job_kind, cron_schedule, is_enabled FROM webadmin.jobs WHERE job_kind IN ('analyze', 'vacuum')")
        return {(r[0], r[1]): (r[2], r[3]) for r in cur.fetchall()}


def save_maintenance_jobs(database_id, jobs, audit=None):
    """jobs: {kind: cron schedule, or None for off}"""
    with transaction() as cur:
        for kind, cron in jobs.items():
            cur.execute("DELETE FROM webadmin.jobs WHERE database_id = %s AND job_kind = %s", (database_id, kind))
            if cron:
                cur.execute("INSERT INTO webadmin.jobs (database_id, job_kind, cron_schedule, is_enabled) VALUES (%s, %s, %s, TRUE)",
                            (database_id, kind, cron))
        write_audit(cur, audit)


def standing_rights():
    with transaction() as cur:
        cur.execute("SELECT database_id, grantee_name, grantee_number, schema_name, schema_number, object_kind, rights, seen_objects, set_by"
                    " FROM webadmin.standing_rights")
        return [(*r[:7], frozenset(json.loads(r[7])), r[8]) for r in cur.fetchall()]


def save_standing_rights(rules):
    """Without rights, the row goes away."""
    with transaction() as cur:
        for r in rules:
            cur.execute("DELETE FROM webadmin.standing_rights WHERE database_id = %s AND grantee_number = %s AND schema_number = %s AND object_kind = %s",
                        (r.database_id, r.name_id, r.schema_id, r.kind))
            if r.rights:
                cur.execute("INSERT INTO webadmin.standing_rights (database_id, grantee_name, grantee_number, schema_name, schema_number, object_kind,"
                            " rights, seen_objects, set_by, set_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            (r.database_id, r.name, r.name_id, r.schema, r.schema_id, r.kind, r.rights, json.dumps(sorted(r.seen)), r.user, c.utcnow()))


def add_maintenance_runs(rows, oldest):
    with transaction() as cur:
        cur.executemany("INSERT INTO webadmin.maintenance_runs (database_id, job_kind, schema_name, table_name, started_at, finished_at,"
                        " outcome, error_message, freed_bytes, started_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)
        cur.execute("DELETE FROM webadmin.maintenance_runs WHERE started_at < %s", (oldest,))


def maintenance_runs(database_id, before, limit):
    with transaction() as cur:
        cur.execute("SELECT run_id, job_kind, schema_name, table_name, started_at, finished_at, outcome, error_message, freed_bytes, started_by"
                    f" FROM webadmin.maintenance_runs WHERE database_id = %s AND run_id < %s ORDER BY run_id DESC LIMIT {int(limit)}",
                    (database_id, before))
        keys = ("id", "action", "schema", "table", "started", "finished", "outcome", "error", "freed", "by")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


def detailed_logging(limit):
    """The latest first. What is on now has no end."""
    with transaction() as cur:
        cur.execute("SELECT token, database_name, what_kind, minutes, started_at, started_by, ended_at, end_reason FROM webadmin.detailed_logging"
                    f" ORDER BY CASE WHEN ended_at IS NULL THEN 0 ELSE 1 END, started_at DESC LIMIT {int(limit)}")
        return [dict(zip(("token", "database", "kind", "minutes", "started", "by", "ended", "why"), r)) for r in cur.fetchall()]


def add_detailed_logging(r):
    with transaction() as cur:
        cur.execute("INSERT INTO webadmin.detailed_logging (token, database_name, what_kind, minutes, started_at, started_by) VALUES (%s, %s, %s, %s, %s, %s)",
                    (r["token"], r["database"], r["kind"], r["minutes"], r["started"], r["by"]))


def end_detailed_logging(token, when, why):
    with transaction() as cur:
        cur.execute("UPDATE webadmin.detailed_logging SET ended_at = %s, end_reason = %s WHERE token = %s", (when, why[:300], token))


def remove_detailed_logging(token):
    """It was never on."""
    with transaction() as cur:
        cur.execute("DELETE FROM webadmin.detailed_logging WHERE token = %s", (token,))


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
    """Adds queries that are not stored yet. After a restart the helper hands over some of them again."""
    with transaction() as cur:
        cur.execute("SELECT database_id, query_id, started_at FROM webadmin.query_history WHERE started_at >= %s",
                    (min(r[3] for r in rows),))
        have = set(cur.fetchall())
        rows = [r for r in rows if (r[0], r[1], r[3]) not in have]
        if not rows:
            return
        cur.executemany("INSERT INTO webadmin.query_history (database_id, query_id, query_owner, started_at, stopped_at,"
                        " query_text, optimizer_pipe, optimize_usec, run_usec, ship_usec, result_tuples, cpu_pct, io_wait_pct,"
                        " outcome, session_id, session_login, error_message,"
                        " client_address, client_host, client_application)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)


TOOK = "coalesce(q.run_usec, 0) + coalesce(q.ship_usec, 0)"
FROM_HISTORY = " FROM webadmin.query_history q JOIN webadmin.monitored_databases d ON d.database_id = q.database_id"


def contains(text):
    """For LIKE ... ESCAPE '|', without regard to capitals."""
    return "%" + text.lower().replace("|", "||").replace("%", "|%").replace("_", "|_") + "%"


def query_filter(database=None, user=None, session=None, search=None, outcome=None, since=None, until=None, minimum_ms=0,
                 address=None, host=None, application=None):
    where, args = ["q.started_at IS NOT NULL"], []
    for test, value in (("d.database_name = %s", database), ("q.query_owner = %s", user), ("q.session_id = %s", session),
                        ("q.started_at >= %s", since), ("q.started_at < %s", until), (TOOK + " >= %s", minimum_ms * 1000 or None)):
        if value is not None and value != "":
            where.append(test)
            args.append(value)
    if search:
        where.append("(lower(q.query_text) LIKE %s ESCAPE '|' OR lower(q.error_message) LIKE %s ESCAPE '|')")
        args += [contains(search)] * 2
    for column, value in (("client_address", address), ("client_host", host), ("client_application", application)):
        if value:
            where.append(f"lower(q.{column}) LIKE %s ESCAPE '|'")
            args.append(contains(value))
    if outcome == "finished":
        where.append("q.outcome IS NULL")
    elif outcome:
        where.append("q.outcome = %s")
        args.append(outcome)
    return " WHERE " + " AND ".join(where), args


def find_queries(slowest=False, offset=0, limit=50, **chosen):
    where, args = query_filter(**chosen)
    order = TOOK + " DESC, q.started_at DESC" if slowest else "q.started_at DESC, q.query_id DESC"
    with transaction() as cur:
        cur.execute("SELECT d.database_name, q.session_id, q.query_owner, q.started_at, q.query_text, q.optimize_usec, q.run_usec,"
                    " q.ship_usec, q.result_tuples, q.cpu_pct, q.io_wait_pct, q.outcome, q.error_message,"
                    " q.client_address, q.client_host, q.client_application" + FROM_HISTORY + where
                    + f" ORDER BY {order} LIMIT {int(limit)} OFFSET {int(offset)}", tuple(args))
        keys = ("database", "session", "user", "started", "query", "optimize_us", "run_us", "ship_us", "tuples", "cpu", "io", "outcome", "error",
                "address", "host", "application")
        return [dict(zip(keys, r)) for r in cur.fetchall()]


def first_query(**chosen):
    where, args = query_filter(**chosen)
    with transaction() as cur:
        cur.execute("SELECT min(q.started_at)" + FROM_HISTORY + where, tuple(args))
        return cur.fetchone()[0]


def count_queries(start, step, **chosen):
    """Counts per step of so many seconds from start: [(step number, outcome, queries)], [(step number, sessions)], sessions."""
    where, args = query_filter(**chosen)
    # Both moments get the same time zone here, so it makes no difference to their distance
    number = f"(sys.epoch(q.started_at) - sys.epoch(CAST(%s AS TIMESTAMP))) / {int(step)}"
    session = "q.database_id AS d, q.session_id AS s, q.session_login AS l" + FROM_HISTORY + where + " AND q.session_id IS NOT NULL"
    moment = start.strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cur:
        cur.execute(f"SELECT t.n, t.o, count(*) FROM (SELECT {number} AS n, q.outcome AS o" + FROM_HISTORY + where
                    + ") AS t GROUP BY t.n, t.o", (moment, *args))
        queries = cur.fetchall()
        cur.execute(f"SELECT t.n, count(*) FROM (SELECT DISTINCT {number} AS n, " + session + ") AS t GROUP BY t.n", (moment, *args))
        sessions = cur.fetchall()
        cur.execute("SELECT count(*) FROM (SELECT DISTINCT " + session + ") AS t", tuple(args))
        return queries, sessions, cur.fetchone()[0]


def remove_queries_older_than(moment):
    """Also removes alerts that ended before then, because they can hold query texts."""
    with transaction() as cur:
        cur.execute("DELETE FROM webadmin.alerts WHERE cleared_at < %s", (moment,))
        return cur.execute("DELETE FROM webadmin.query_history WHERE started_at < %s", (moment,))


def query_history_older_than(moment):
    with transaction() as cur:
        cur.execute("SELECT count(*) FROM webadmin.query_history WHERE started_at < %s", (moment,))
        return cur.fetchone()[0]
