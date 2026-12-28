"""Detailed logging of MonetDB for a limited time. The helper ends it. This remembers what was turned on, and looks after a restart."""
import datetime as dt
import logging
import secrets
import threading

import collector as c
import helper_client
import store

log = logging.getLogger("webadmin.detailed")

SCHEDULE = "Schedule"
KINDS = {"queries": "Slow queries", "saving": "Saving changes", "files": "Files and memory", "loading": "Loading data"}
WHY = {"user": "an Admin stopped it", "time": "the time was over", "disk": "the data disk was filling up", "database": "the database stopped or was restarted", "helper": "the portal was restarted"}
KEYS = ("token", "database", "kind", "minutes", "started", "by", "ended", "why")


class Detailed:
    def __init__(self, note):
        self.note = note                      # note(user, action, detail)
        self.guard = threading.RLock()
        self.current, self.loaded = None, False
        self.working = threading.Lock()

    def load(self):
        if not self.loaded:
            open_now = [r for r in store.detailed_logging(1) if not r["ended"]]
            self.current, self.loaded = open_now[0] if open_now else None, True
        return self.current

    def start(self, database, kind, minutes, user):
        with self.guard:
            self.look()
            if self.current:
                raise helper_client.HelperError("busy", f"Detailed logging is on already, in {self.current['database']}.")
            new = dict(zip(KEYS, (secrets.token_hex(16), database, kind, minutes, c.utcnow(), user, None, None)))
            store.add_detailed_logging(new)   # first, so that it is never on without being known
            self.current = new
            try:
                helper_client.ask("trace_on", wait=60, database=database, kind=kind, minutes=minutes, token=new["token"])
            except helper_client.HelperError:
                try:
                    if helper_client.ask("trace_state")["active"] != new["token"]:
                        store.remove_detailed_logging(new["token"])
                        self.current = None
                except Exception:             # not known, so it is looked at again every minute
                    log.warning("not known whether detailed logging is on in %s", database)
                raise

    def stop(self, user):
        """Gives the database, or None if it had ended already."""
        with self.guard:
            self.look()
            if not self.current:
                return None
            name = self.current["database"]
            helper_client.ask("trace_off", wait=60, database=name)
            self.finish("user", c.utcnow(), user)
            return name

    def look(self):
        """Compares with the helper. If the helper does not know it, it was restarted, and the logging is turned off."""
        with self.guard:
            now = self.load()
            if not now:
                return
            state = helper_client.ask("trace_state")
            if state["active"] == now["token"]:
                return
            if now["token"] in state["ended"]:
                why, when = state["ended"][now["token"]]
                self.finish(why, dt.datetime.fromisoformat(when))
            else:
                try:
                    helper_client.ask("trace_off", wait=60, database=now["database"])
                    self.finish("helper", c.utcnow())
                except helper_client.HelperError as e:
                    if e.code not in ("stopped", "unknown"):
                        raise
                    self.finish("database", c.utcnow())

    def finish(self, why, when, user=None):
        now = self.current
        store.end_detailed_logging(now["token"], when, f"user:{user}" if user else why)
        self.current = None
        self.note(user or SCHEDULE, "detailed_logging_off", f"{now['database']}: {KINDS[now['kind']]}" + ("" if user else f". It ended because {WHY.get(why, why)}"))

    def every_minute(self):
        if self.working.acquire(blocking=False):
            threading.Thread(target=self.work, name="detailed logging", daemon=True).start()

    def work(self):
        try:
            self.look()
        except Exception as e:
            log.warning("cannot look at detailed logging: %s", e)
        finally:
            self.working.release()

    def show(self):
        problem = None
        try:
            self.look()
        except Exception as e:
            log.warning("cannot look at detailed logging: %s", e)
            problem = "It is not known whether this is still on, because the helper does not answer. The portal keeps trying."
        with self.guard:
            now = self.load()
        rows = store.detailed_logging(20)
        return {"current": now, "last": [{k: v for k, v in r.items() if k != "token"} for r in rows if r["ended"]], "problem": problem if now else None}
