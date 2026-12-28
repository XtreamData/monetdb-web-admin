"""Signs in to a running portal as an Admin and opens what every page reads. Used after a test installation, see .github/workflows/install.yml.

  SMOKE_USER=... SMOKE_PASSWORD=... python3 tests/smoke_portal.py https://NAME:8443 CA_FILE VERSION
"""
import http.cookiejar
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

BASE, CA, VERSION = sys.argv[1:4]
READS = ["me", "now", "history", "activity?database=testdb", "query-log", "query-history", "query-history/numbers", "alerts", "alert-rules", "database-settings?database=testdb",
         "storage?database=testdb", "maintenance?database=testdb", "maintenance/running", "access?database=testdb", "users", "audit", "server-log?show=all", "detailed-logging",
         "settings", "server-settings", "email", "about"]
jar = http.cookiejar.CookieJar()
web = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=CA)), urllib.request.HTTPCookieProcessor(jar))


def ask(path, body=None):
    request = urllib.request.Request(BASE + path, None if body is None else json.dumps(body).encode(), {"Origin": BASE, "Content-Type": "application/json"})
    try:
        with web.open(request, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


status, page = ask("/")
if status != 200 or VERSION not in page:
    sys.exit(f"The sign-in page does not show version {VERSION}: {status}")
if ask("/api/now")[0] != 401:
    sys.exit("Without signing in, the readings are not refused.")
status, answer = ask("/api/signin", {"user_name": os.environ["SMOKE_USER"], "password": os.environ["SMOKE_PASSWORD"]})
if status != 200:
    sys.exit(f"Signing in does not work: {status} {answer}")
for _ in range(30):                           # the first readings come after a few seconds
    now = json.loads(ask("/api/now")[1])
    if now.get("databases"):
        break
    time.sleep(2)
names = {d["name"]: d["state"] for d in now.get("databases") or []}
if names.get("testdb") != "running" or names.get("webadmin") != "running":
    sys.exit(f"The databases are not running: {names}")
bad = 0
for path in READS:
    status, answer = ask("/api/" + path)
    print(status, path)
    if status != 200:
        bad += 1
        print("   ", answer[:300])

# Detailed logging, with a few queries by the portal itself
status, answer = ask("/api/detailed-logging", {"database": "testdb", "kind": "queries", "minutes": 5})
for _ in range(3):
    ask("/api/access?database=testdb")
stopped, after = ask("/api/detailed-logging/stop", {})
print("detailed logging", status, stopped)
if (status, stopped) != (200, 200) or not json.loads(answer)["current"] or json.loads(after)["current"]:
    sys.exit(f"Detailed logging does not work: {answer[:500]} {after[:500]}")
sys.exit(1 if bad else 0)
