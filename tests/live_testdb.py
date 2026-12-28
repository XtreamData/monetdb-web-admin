"""Checks the database code against a real MonetDB. Uses testdb only, and removes what it adds.

Run on the server: sudo WEBADMIN_DATABASE=testdb /opt/monetdb-web-admin/venv/bin/python tests/live_testdb.py
"""
import datetime as dt
import os
import sys

if os.environ.get("WEBADMIN_DATABASE") != "testdb":
    sys.exit("Set WEBADMIN_DATABASE=testdb. This test does not run on any other database.")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import auth as a  # noqa: E402
import collector as c  # noqa: E402
import database_users as du  # noqa: E402
import store  # noqa: E402

NAME = "zz-live-test"
NOWHERE = -12345                             # the number of a database that cannot exist


def clean():
    with store.transaction() as cur:
        cur.execute("DELETE FROM webadmin.portal_users WHERE user_name = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.audit_log WHERE portal_user = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.portal_settings WHERE setting_name = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.query_log_rules WHERE database_name = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.query_history WHERE query_owner = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.alerts WHERE alert_key = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.jobs WHERE database_id IN (SELECT database_id FROM webadmin.monitored_databases WHERE database_name = %s)", (NAME,))
        for table in ("table_sizes", "size_measurements", "maintenance_runs", "standing_rights"):
            cur.execute(f"DELETE FROM webadmin.{table} WHERE database_id = %s", (NOWHERE,))
        cur.execute("DELETE FROM webadmin.detailed_logging WHERE started_by = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.monitored_databases WHERE database_name = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.servers WHERE server_name = %s", (NAME,))


store.migrate()
store.migrate()                               # a second time must change nothing
clean()
assert store.monetdb_version()[:1].isdigit(), store.monetdb_version()
try:
    odd = "it's \\ 100% _odd_ ü"
    store.add_user(NAME, odd, "viewer", a.hash_password("a long password"), True, a.entry(NAME, "create_user", detail=odd))
    user = next(u for u in store.users() if u["user_name"] == NAME)
    assert user["display_name"] == odd and user["must_change_password"] is True and user["is_enabled"] is True, user
    assert a.check_password("a long password", user["password_hash"])
    store.change_user(user["user_id"], {"user_role": "admin", "is_enabled": False, "last_sign_in_at": c.utcnow()},
                      a.entry(NAME, "change_user", error=None, address="10.0.0.5"))
    user = next(u for u in store.users() if u["user_name"] == NAME)
    assert user["user_role"] == "admin" and user["is_enabled"] is False and user["last_sign_in_at"], user
    try:
        store.add_user(NAME, "again", "viewer", "x", True, a.entry(NAME, "must_not_be_saved"))
    except Exception:
        pass
    else:
        raise AssertionError("the same user name was accepted twice")
    rows = store.audit(NAME, 2 ** 62, 50)
    assert [r["action"] for r in rows] == ["change_user", "create_user"], rows
    assert rows[0]["address"] == "10.0.0.5" and rows[1]["detail"] == odd
    assert len(store.audit("100% _ODD_", 2 ** 62, 50)) == 1 and not store.audit("100%_xx", 2 ** 62, 50)
    assert len(store.audit(NAME, rows[0]["id"], 50)) == 1
    for days in ("30", "45"):
        store.save_setting(NAME, days, NAME, a.entry(NAME, "change_setting"))
        assert store.settings()[NAME] == days

    for ms in (100, 250):
        store.save_query_log_rule(NAME, ms == 250, ms, NAME, None)
        assert store.query_log_rules()[NAME] == {"enabled": ms == 250, "minimum_ms": ms}
    with store.transaction() as cur:
        cur.execute("INSERT INTO webadmin.servers (server_name, host_address, added_at) VALUES (%s, 'x', %s)", (NAME, c.utcnow()))
        cur.execute("INSERT INTO webadmin.monitored_databases (server_id, database_name, first_seen_at)"
                    " SELECT server_id, %s, %s FROM webadmin.servers WHERE server_name = %s", (NAME, c.utcnow(), NAME))
        cur.execute("SELECT database_id FROM webadmin.monitored_databases WHERE database_name = %s", (NAME,))
        i = cur.fetchone()[0]
    now, old = c.utcnow(), dt.datetime(2001, 1, 1, 0, 0, 0, 250000)
    store.add_queries([(i, 1, NAME, now, now, odd, "default_pipe", 10, 5000000, 20, 7, 90, None, None, 3, now, None, "192.0.2.7", "bi_02", "Report Server"),
                       (i, 2, NAME, old, None, "select 2", None, None, 9000000, 0, None, None, None, "stopped", 3, old, None, None, None, None),
                       (i, 3, NAME, now, now, "select 1/0", None, None, None, 0, None, None, None, "failed", 4, None, "It's 100% _wrong_", None, None, None)])
    got = store.find_queries(True, user=NAME)
    assert [(q["run_us"], q["outcome"]) for q in got] == [(9000000, "stopped"), (5000000, None), (None, "failed")] and got[0]["started"] == old and got[1]["query"] == odd, got
    assert len(store.find_queries(database=NAME, user=NAME, search="100% _ODD_", since=now - dt.timedelta(hours=1), minimum_ms=5000)) == 1
    assert not store.find_queries(database=NAME, minimum_ms=10000) and len(store.find_queries(database=NAME, limit=1, offset=1)) == 1
    assert [q["session"] for q in store.find_queries(database=NAME, outcome="failed")] == [4]
    assert [q["error"] for q in store.find_queries(database=NAME, search="100% _WRONG_")] == ["It's 100% _wrong_"]
    for chosen in ({"address": "192.0.2"}, {"host": "I_0"}, {"application": "report"}):
        assert [q["host"] for q in store.find_queries(database=NAME, **chosen)] == ["bi_02"], chosen
    assert not store.find_queries(database=NAME, host="ix0")
    assert len(store.find_queries(database=NAME, session=3)) == 2 and len(store.find_queries(database=NAME, outcome="finished", until=now)) == 0
    assert store.first_query(database=NAME) == old and store.first_query(database=NAME, session=99) is None
    ten_minutes_ago = now - dt.timedelta(minutes=10)
    counted = store.count_queries(ten_minutes_ago, 60, database=NAME, user=NAME, since=ten_minutes_ago)
    assert (sorted(counted[0], key=str), counted[1:]) == ([(10, "failed", 1), (10, None, 1)], ([(10, 2)], 2)), counted
    store.add_queries([(i, 1, NAME, now, now, "again", None, 1, 1, 1, 1, 1, 1, None, 3, now, None, None, None, None)])
    assert len(store.find_queries(database=NAME)) == 3, "a query was stored twice"
    assert store.query_history_older_than(dt.datetime(2002, 1, 1)) == 1
    assert store.remove_queries_older_than(dt.datetime(2002, 1, 1)) == 1
    assert len(store.find_queries(database=NAME)) == 2

    store.save_maintenance_jobs(i, {"analyze": "0 3 * * 0", "vacuum": "0 4 * * *"})
    store.save_maintenance_jobs(i, {"analyze": "0 5 * * *", "vacuum": None}, a.entry(NAME, "change_maintenance_schedule"))
    assert {k: v for k, v in store.maintenance_jobs().items() if k[0] == i} == {(i, "analyze"): ("0 5 * * *", True)}, store.maintenance_jobs()
    store.add_maintenance_runs([(NOWHERE, "vacuum", "s", odd, old, now, "succeeded", None, 5, NAME),
                                (NOWHERE, "analyze", None, None, now, now, "skipped", odd, None, NAME)], dt.datetime(1990, 1, 1))
    ran = store.maintenance_runs(NOWHERE, 2 ** 62, 50)
    assert [(r["action"], r["table"], r["outcome"], r["error"], r["freed"]) for r in ran] == [("analyze", None, "skipped", odd, None), ("vacuum", odd, "succeeded", None, 5)], ran
    assert ran[1]["started"] == old and [r["id"] for r in store.maintenance_runs(NOWHERE, ran[0]["id"], 50)] == [ran[1]["id"]]
    assert store.schema_version() >= 12 and store.last_size(NOWHERE) in (None, 0) or store.last_size(NOWHERE) > 0, "about"
    one = {"token": "live " + NAME, "database": odd, "kind": "queries", "minutes": 5, "started": c.utcnow(), "by": NAME}
    store.add_detailed_logging(one)
    assert store.detailed_logging(1)[0]["token"] == one["token"] and store.detailed_logging(1)[0]["ended"] is None, "detailed logging is on"
    store.end_detailed_logging(one["token"], c.utcnow(), "user:" + NAME)
    assert [r["why"] for r in store.detailed_logging(1000) if r["token"] == one["token"]] == ["user:" + NAME], "detailed logging has ended"
    store.remove_detailed_logging(one["token"])
    assert not [r for r in store.detailed_logging(1000) if r["token"] == one["token"]], "detailed logging is removed"
    rule = du.Rule(NOWHERE, odd, 5, "s", 6, "tables", 5, frozenset(range(6000, 12000)), NAME)
    store.save_standing_rights([rule, rule._replace(kind="functions", rights=16, seen=frozenset())])
    store.save_standing_rights([rule._replace(rights=79), rule._replace(kind="functions", rights=0)])
    assert [r for r in store.standing_rights() if r[0] == NOWHERE] == [tuple(rule._replace(rights=79))], "standing rights"

    day, then = dt.date(2026, 5, 2), dt.date(2026, 5, 1)
    never = dt.date(1990, 1, 1)
    store.save_sizes(NOWHERE, then, now, [(NOWHERE, then, "s", odd, 5, 1, 100, 10, 1)], never)
    store.save_sizes(NOWHERE, day, now, [(NOWHERE, day, "s", "first try", 1, 1, 1, 1, 1)], never)
    store.save_sizes(NOWHERE, day, now, [(NOWHERE, day, "s", odd, 6, 7, 200, 20, 2), (NOWHERE, day, "t", "x", 1, None, 3, 0, 0)], never)
    assert store.last_measurements()[NOWHERE] == day and store.measured_days(NOWHERE, 5) == [(day, now), (then, now)]
    assert sorted(store.sizes(NOWHERE, day)) == [("s", odd, 6, 7, 200, 20, 2), ("t", "x", 1, None, 3, 0, 0)], store.sizes(NOWHERE, day)
    assert sorted(store.sizes_per_day(NOWHERE, then)) == [(then, "s", 111), (day, "s", 222), (day, "t", 3)], store.sizes_per_day(NOWHERE, then)
    store.save_sizes(NOWHERE, dt.date(2026, 5, 3), now, [], never)              # a database without tables
    assert store.measured_days(NOWHERE, 1) == [(dt.date(2026, 5, 3), now)] and store.sizes(NOWHERE, dt.date(2026, 5, 3)) == []

    rules = store.alert_rules()
    assert set(rules) == {"long_query_minutes", "disk_free_pct", "disk_growth_gb", "memory_used_pct", "database_crashed"}, rules
    before = rules["disk_growth_gb"]
    store.save_alert_rule("disk_growth_gb", 33, False)
    try:
        assert (store.alert_rules()["disk_growth_gb"]["threshold"], store.alert_rules()["disk_growth_gb"]["enabled"]) == (33, False)
    finally:
        store.save_alert_rule("disk_growth_gb", before["threshold"], before["enabled"])
    with store.transaction() as cur:
        cur.execute("SELECT server_id FROM webadmin.servers WHERE server_name = %s", (NAME,))
        server = cur.fetchone()[0]
    alert = {"key": NAME, "rule_id": before["rule_id"], "severity": "warning", "message": odd, "raised_at": now, "cleared_at": None}
    store.save_alert(alert, server, i)
    mine = [x for x in store.open_alerts() if x["key"] == NAME]
    assert [(x["database"], x["message"], x["raised_at"], x["metric"]) for x in mine] == [(NAME, odd, now, "disk_growth_gb")], mine
    store.save_alert({**alert, "cleared_at": now}, server, i)
    assert not [x for x in store.open_alerts() if x["key"] == NAME]
    assert len([x for x in store.past_alerts() if x["key"] == NAME]) == 1
    store.save_alert({**alert, "raised_at": old, "cleared_at": old}, server, i)
    store.remove_queries_older_than(dt.datetime(2002, 1, 1))
    assert len([x for x in store.past_alerts() if x["key"] == NAME]) == 1
finally:
    clean()
print("All live checks passed.")
