"""Runs many queries over several sessions in testdb, to try the portal's screens.

  /opt/monetdb-web-admin/venv/bin/python load_test.py

1,000 queries over 20 sessions: 40 take 12 seconds or more, 20 fail on purpose, the others take less than a second.
See --help to change this. It asks once for the password of MonetDB's administrator, to make four
users for the test. Their sessions run the queries, and the users are removed at the end.

It only calculates with generated numbers. It reads and changes no tables, and stops by itself
if the data disk fills up. Ctrl+C stops everything.
"""
import argparse
import collections
import getpass
import os
import random
import secrets
import sys
import threading
import time

import pymonetdb

DATABASE = "testdb"                           # on purpose not a choice: this is no test for real data
USERS = {"load_etl": "Nightly load", "load_report": "Report server", "load_analyst": "Notebook", "load_app": "Web shop"}
SETTINGS = "/etc/monetdb-webadmin/settings.env"
GB = 1024 ** 3
DEPTH = 60                                    # calculation steps in a long query
MOST_NUMBERS = 12_000_000                     # keeps a long query within a few hundred MB
MOST_GROWTH = 5 * GB                          # of the data disk, before the test stops itself


def connect(user, password, application):
    return pymonetdb.connect(DATABASE, hostname="localhost", port=50000, username=user, password=password, autocommit=True,
                             connect_timeout=10, client_application=application)


def numbers(n):
    return f"sys.generate_series(cast(0 AS bigint), cast({n} AS bigint))"


def long_query(n):
    """Many steps after each other over a modest amount of numbers: slow, but light on memory and disk."""
    x = f'cast("value" AS double) + {random.randint(1, 10 ** 6)}'
    for step in range(DEPTH):
        x = f"sin({x})" if step % 2 else f"cos({x})"
    return f"SELECT count(*) AS numbers, sum({x}) AS total FROM {numbers(n)}"


def fast_query():
    n, k = random.randint(20_000, 400_000), random.randint(2, 50)
    return random.choice([
        f"SELECT {n} + {k} AS answer",
        f'SELECT count(*) FROM {numbers(n)} WHERE "value" % {k} = 0',
        f'SELECT grp, count(*), avg(v) FROM (SELECT "value" % {k} AS grp, "value" AS v FROM {numbers(n)}) AS t GROUP BY grp ORDER BY grp',
        f'SELECT "value" % {k * 97} AS rest, "value" AS v FROM {numbers(n)} ORDER BY rest, v DESC LIMIT 10',
        f"SELECT count(*) FROM {numbers(n // 4)} WHERE cast(\"value\" AS varchar(20)) LIKE '%{k}%'",
        f'SELECT count(*) FROM {numbers(n)} AS a JOIN {numbers(n // 2)} AS b ON a."value" = b."value" * {k}',
    ])


def failing_query():
    """Goes wrong only while it runs: divides by zero, or takes a text for a number."""
    return random.choice([
        f'SELECT sum(100 / ("value" - {random.randint(1, 900)})) AS total FROM {numbers(1000)}',
        f"SELECT sum(cast('item ' || cast(\"value\" + {random.randint(1, 900)} AS varchar(20)) AS int)) AS total FROM {numbers(10)}",
    ])


def data_disk():
    try:
        with open(SETTINGS) as f:
            return next(line.split("=", 1)[1].strip() for line in f if line.startswith("WEBADMIN_DATA_DIR="))
    except (OSError, StopIteration):
        return "/"


def used(path):
    s = os.statvfs(path)
    return (s.f_blocks - s.f_bfree) * s.f_frsize


class Test:
    def __init__(self, options, admin):
        self.o, self.admin = options, admin
        self.passwords = {u: secrets.token_hex(16) for u in USERS}
        self.stop = threading.Event()
        self.reason = None
        self.lock = threading.Lock()
        self.long_slots = threading.Semaphore(options.long_at_once)
        self.results = collections.Counter()
        self.times = {"long": [], "fast": []}
        self.running = collections.Counter()
        self.connected = 0
        self.examples = {}
        self.long_numbers = 1_000_000

    def users(self, make):
        cur = self.admin.cursor()
        for u in USERS:
            if cur.execute(f"SELECT name FROM sys.users WHERE name = '{u}'"):
                cur.execute(f'DROP USER "{u}"')
            if make:
                cur.execute(f"CREATE USER \"{u}\" WITH UNENCRYPTED PASSWORD '{self.passwords[u]}' NAME 'Load test' SCHEMA \"sys\"")

    def measure(self):
        """Runs one query of each kind, and works out how many numbers a long query needs on this server."""
        conn = connect("load_app", self.passwords["load_app"], "Load test, preparing")
        try:
            cur = conn.cursor()
            for _ in range(30):               # finds mistakes in any of the fast queries before the real start
                cur.execute(fast_query())
                cur.fetchall()
            start = time.monotonic()
            cur.execute(long_query(self.long_numbers))
            cur.fetchall()
            took = max(time.monotonic() - start, 0.01)
        finally:
            conn.close()
        wanted = int(self.long_numbers * self.o.long_seconds * 1.15 / took)
        self.long_numbers = min(wanted, MOST_NUMBERS)
        expected = took * self.long_numbers / 1_000_000
        print(f"A long query will take about {expected:.0f} seconds or more on this server.")
        if wanted > MOST_NUMBERS:
            print("That is shorter than asked, to keep memory use low.")

    def session(self, number, plan):
        user = list(USERS)[number % len(USERS)]
        conn = None
        try:
            for kind in plan:
                if self.stop.wait(random.uniform(0, self.o.pause * 2)):
                    return
                if conn is None:
                    conn = connect(user, self.passwords[user], USERS[user])
                    conn.cursor().execute("CALL sys.setquerytimeout(600)")
                    with self.lock:
                        self.connected += 1
                if kind == "long":
                    while not self.long_slots.acquire(timeout=1):
                        if self.stop.is_set():
                            return
                try:
                    conn = self.run(conn, kind)
                finally:
                    if kind == "long":
                        self.long_slots.release()
        except Exception as e:
            with self.lock:
                self.results["session failed"] += 1
                self.examples.setdefault("session failed", str(e).strip())
        finally:
            if conn:
                conn.close()

    def run(self, conn, kind):
        outcome, start = "finished", time.monotonic()
        with self.lock:
            self.running[kind] += 1
        try:
            cur = conn.cursor()
            cur.execute(long_query(self.long_numbers) if kind == "long" else failing_query() if kind == "failing" else fast_query())
            cur.fetchall()
        except Exception as e:
            outcome = "stopped" if "stop signal" in str(e) or self.stop.is_set() else "failed on purpose" if kind == "failing" else "failed"
            with self.lock:
                self.examples.setdefault(outcome, str(e).strip())
            expected = "stop signal" in str(e) or kind == "failing" and any(m in str(e) for m in ("division by zero", "conversion of string"))
            if not isinstance(e, pymonetdb.Error) or isinstance(e, pymonetdb.OperationalError) and not expected:
                conn.close()                  # the connection may be gone, so the next query makes a new one
                conn = None
        with self.lock:
            self.running[kind] -= 1
            self.results[outcome] += 1
            if outcome == "finished" and kind in self.times:
                self.times[kind].append(time.monotonic() - start)
        return conn

    def end(self, reason):
        if not self.stop.is_set():
            self.reason = reason
            self.stop.set()

    def stop_queries(self):
        cur = self.admin.cursor()
        cur.execute("SELECT tag, username FROM sys.queue('ALL') WHERE status IN ('running', 'paused')")
        for tag, user in cur.fetchall():
            if user in USERS:
                try:
                    cur.execute("CALL sys.stop(%s, %s)", (tag, user))
                except pymonetdb.Error:
                    pass                      # it ended just now

    def go(self):
        o = self.o
        plan = ["long"] * o.long + ["failing"] * o.failing + ["fast"] * (o.queries - o.long - o.failing)
        random.shuffle(plan)
        threads = [threading.Thread(target=self.session, args=(i, plan[i::o.sessions]), daemon=True) for i in range(o.sessions)]
        disk = data_disk()
        before, start, shown = used(disk), time.monotonic(), 0
        print(f"Running {o.queries} queries over {o.sessions} sessions. Open Sessions and Queries in the portal. Ctrl+C stops the test.")
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            try:
                time.sleep(1)
                if used(disk) - before > MOST_GROWTH:
                    self.end(f"The data disk took more than {MOST_GROWTH // GB} GB extra.")
            except KeyboardInterrupt:
                self.end("You stopped it.")
            if self.stop.is_set():
                try:
                    self.stop_queries()
                except KeyboardInterrupt:
                    pass
            if time.monotonic() - shown >= 5:
                shown = time.monotonic()
                with self.lock:
                    print(f"{shown - start:5.0f} s  done {sum(self.results.values()) - self.results['session failed']:5} of {o.queries}"
                          f"   running now: {self.running['long']} long, {self.running['fast']} fast", flush=True)
        self.report(time.monotonic() - start)

    def report(self, seconds):
        print()
        if self.reason:
            print(f"The test ended early. {self.reason}")
        print(f"Finished {self.results['finished']}, stopped {self.results['stopped']}, failed {self.results['failed']},"
              f" failed on purpose {self.results['failed on purpose']},"
              f" in {seconds / 60:.1f} minutes. Sessions: {self.connected}.")
        for kind, times in self.times.items():
            if times:
                print(f"  {kind.capitalize()} queries: {len(times)}, from {min(times):.2f} to {max(times):.2f} seconds")
        for outcome in ("failed", "session failed"):
            if self.results[outcome]:
                print(f"  {outcome.capitalize()}: {self.results[outcome]}. The first message: {self.examples[outcome]}")
        print("In two minutes, look for them in Query History. Fill in one user, such as load_report.")


def main():
    p = argparse.ArgumentParser(description="Runs many queries in testdb, to try the portal's screens.")
    p.add_argument("--queries", type=int, default=1000)
    p.add_argument("--sessions", type=int, default=20)
    p.add_argument("--long", type=int, default=40, help="how many of the queries are long (default 40)")
    p.add_argument("--failing", type=int, default=20, help="how many fail on purpose (default 20)")
    p.add_argument("--long-seconds", type=float, default=12, help="how long those take at least (default 12)")
    p.add_argument("--long-at-once", type=int, default=3, help="how many long ones run at the same time (default 3)")
    p.add_argument("--pause", type=float, default=1.0, help="average seconds between the queries of a session (default 1)")
    o = p.parse_args()
    if not (1 <= o.sessions <= 40 and 0 <= o.long and 0 <= o.failing and o.long + o.failing <= o.queries <= 100000 and 1 <= o.long_at_once <= 10 and o.sessions <= o.queries
            and 1 <= o.long_seconds <= 300 and 0 <= o.pause <= 60):
        sys.exit("Use at most 40 sessions, 10 long queries at once, 300 seconds and 100000 queries, and at least one query per session.")
    try:
        admin = connect("monetdb", getpass.getpass("Password of MonetDB's administrator (user: monetdb): "), "Load test, control")
    except pymonetdb.Error as e:
        sys.exit(f"Cannot connect to {DATABASE}: {e}")
    test = Test(o, admin)
    try:
        test.users(make=True)
        test.measure()
        test.go()
    except KeyboardInterrupt:
        print("\nStopped.")
    except pymonetdb.Error as e:
        print(f"MonetDB did not accept this: {str(e).strip()[:1500]}")
    finally:
        test.end("")
        test.stop_queries()
        time.sleep(1)
        try:
            test.users(make=False)
            print("The test users are removed.")
        except pymonetdb.Error as e:
            print(f"The test users could not be removed. Run the test again to do it. {e}")
        admin.close()


if __name__ == "__main__":
    main()
