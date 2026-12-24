"""Checks the database code against a real MonetDB. Uses testdb only, and removes what it adds.

Run on the server: sudo WEBADMIN_DATABASE=testdb /opt/monetdb-web-admin/venv/bin/python tests/live_testdb.py
"""
import os
import sys

if os.environ.get("WEBADMIN_DATABASE") != "testdb":
    sys.exit("Set WEBADMIN_DATABASE=testdb. This test does not run on any other database.")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import auth as a  # noqa: E402
import collector as c  # noqa: E402
import store  # noqa: E402

NAME = "zz-live-test"


def clean():
    with store.transaction() as cur:
        cur.execute("DELETE FROM webadmin.portal_users WHERE user_name = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.audit_log WHERE portal_user = %s", (NAME,))
        cur.execute("DELETE FROM webadmin.portal_settings WHERE setting_name = %s", (NAME,))


store.migrate()
store.migrate()                               # a second time must change nothing
clean()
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
    assert store.query_history_older_than(c.utcnow()) == 0
finally:
    clean()
print("All live checks passed.")
