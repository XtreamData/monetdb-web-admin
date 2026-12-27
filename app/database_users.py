"""Users, roles, schemas and rights of the databases. The helper does the work. This keeps the ticks "Also for tables
made later", because MonetDB has no such thing: once a minute, new tables and functions get the same rights."""
import collections
import logging
import threading

import collector as c
import helper_client
import store

log = logging.getLogger("webadmin.access")

SCHEDULE = "Schedule"                         # who gave the rights, in the audit log
KINDS = ("tables", "functions")
EXECUTE = 16
NAMES = {1: "Read", 4: "Insert", 2: "Update", 8: "Delete", 64: "Truncate", EXECUTE: "Execute"}
Rule = collections.namedtuple("Rule", "database_id name name_id schema schema_id kind rights seen user")


def words(rights):
    return ", ".join(text for bit, text in NAMES.items() if rights & bit)


def in_words(done):
    """[[orders, +Read +Insert], ...] as short lines, with all tables that got the same change together."""
    same = {}
    for name, change in done:
        same.setdefault(change, []).append(name)
    return "; ".join(f"{change}: {', '.join(names)}" for change, names in same.items())


def pieces(text, length=3900):
    """The audit log keeps everything, in several entries if it does not fit in one."""
    return [text[i:i + length] for i in range(0, len(text), length)] or [""]


class Access:
    def __init__(self, collector, note):
        self.collector, self.note = collector, note
        self.guard = threading.RLock()        # held while rights are changed, so that a new table is not handled twice
        self.rules = None                     # as stored, or None: read them again
        self.problems = {}                    # what went wrong last time, so that it is noted once and not every minute
        self.working = threading.Lock()

    @staticmethod
    def key(rule):
        return rule.database_id, rule.name_id, rule.schema_id, rule.kind

    def load(self):
        if self.rules is None:
            self.rules = {self.key(r): r for r in (Rule(*row) for row in store.standing_rights())}
        return self.rules

    # --- for the page

    def rights(self, database, name, schema):
        found = helper_client.ask("access_rights", wait=130, database=database, name=name, schema=schema)
        with self.guard:
            rules = self.load()
        number, who, where = self.collector.db_ids.get(database), found.pop("name_id"), found.pop("schema_id")
        later = {kind: rules.get((number, who, where, kind)) for kind in KINDS}
        return {**found, "later": {kind: rule.rights if rule else 0 for kind, rule in later.items()}}

    def change(self, database, name, schema, tables, functions, later, user, entry):
        """later: {kind: (rights, or 0 for none, and the numbers of what the page showed). Absent if it stays as it is}.
        What was made after the page was loaded counts as new."""
        number = self.collector.db_ids.get(database)
        with self.guard:
            rules = self.load()               # first, so that nothing is changed if the portal cannot store it
            done = helper_client.ask("access_change_rights", wait=130, database=database, name=name, schema=schema, tables=tables, functions=functions)
            said, changed = [in_words(done["done"])] if done["done"] else [], []
            for kind, (rights, known) in later.items():
                key = (number, done["name_id"], done["schema_id"], kind)
                before = rules[key].rights if key in rules else 0
                if rights != before:
                    said.append(f"{kind} made later: {words(rights) or 'nothing'}")
                    changed.append(Rule(number, name, done["name_id"], schema, done["schema_id"], kind, rights, frozenset(known), user))
            text = f"{database}: {name} in {schema}: " + "; ".join(said)
            if not said:
                return
            try:
                if changed:
                    store.save_standing_rights(changed)
            except Exception:
                log.exception("standing rights not saved")
                self.rules = None
                if done["done"]:
                    entry(f"{database}: {name} in {schema}: {in_words(done['done'])}")
                raise helper_client.HelperError("no_store", "The rights on what is there now were changed. But the portal's database is not reachable, so"
                                                            " the choice for tables and functions made later was not saved.") from None
            finally:
                self.rules = None
            entry(text)

    def forget(self, database, names=None, schema=None):
        """Someone or something is deleted. If this fails, MonetDB's numbers still keep the rights from anyone else."""
        with self.guard:
            try:
                number = self.collector.db_ids.get(database)
                gone = [r for r in self.load().values() if r.database_id == number and (names is None or r.name in names) and schema in (None, r.schema)]
                if gone:
                    store.save_standing_rights([r._replace(rights=0) for r in gone])
            except Exception as e:
                log.warning("cannot forget rights in %s: %s", database, e)
            finally:
                self.rules = None

    # --- once a minute

    def every_minute(self):
        """In a thread of its own, because a busy database can be slow."""
        if self.working.acquire(blocking=False):
            threading.Thread(target=self.work, name="standing rights", daemon=True).start()

    def work(self):
        try:
            with self.guard:
                rules = list(self.load().values())
            names = {number: name for name, number in self.collector.db_ids.items()}
            running = {d["name"] for d in (self.collector.latest or {}).get("databases") or [] if d["state"] == "running" and not d.get("maintenance")}
            for number in sorted({r.database_id for r in rules}):
                if names.get(number) in running:
                    self.look(names[number], [r for r in rules if r.database_id == number])
        except Exception as e:
            log.warning("cannot look for new tables and functions: %s", e)
        finally:
            self.working.release()

    def look(self, database, rules):
        try:
            made = helper_client.ask("access_made", database=database, schemas=sorted({r.schema_id for r in rules}))
        except helper_client.HelperError as e:
            log.warning("cannot look for new tables in %s: %s", database, e)
            return
        for rule in rules:
            now = frozenset(made[rule.kind].get(str(rule.schema_id), ()))
            if now - rule.seen:
                with self.guard:
                    if self.load().get(self.key(rule)) == rule:              # an Admin may have changed it just now
                        self.give(database, rule, now)

    def give(self, database, rule, now):
        """Rights are given first and stored after that. If storing fails, the next minute finds that nothing is left to do."""
        what = f"{database}: {rule.name} in {rule.schema}"
        try:
            done = helper_client.ask("access_give_new", wait=130, database=database, rule={
                "kind": rule.kind, "name": rule.name, "name_id": rule.name_id, "schema": rule.schema, "schema_id": rule.schema_id,
                "rights": rule.rights if rule.kind == "tables" else 0, "new": sorted(now - rule.seen)})
        except helper_client.HelperError as e:
            if self.problems.get(self.key(rule)) != str(e):
                self.problems[self.key(rule)] = str(e)
                self.note(SCHEDULE, "failed", what, f"New {rule.kind} did not get their rights. The portal tries again every minute. {e}")
            return
        self.problems.pop(self.key(rule), None)
        for piece in pieces(in_words(done.get("done", []))) if done.get("done") else []:
            self.note(SCHEDULE, "succeeded", f"{what}: {piece}", None)
        if done.get("left"):
            self.note(SCHEDULE, "failed", f"{what}: {', '.join(done['left'])}"[:4000], "These functions share their name with others. Give the right with SQL.")
        try:
            store.save_standing_rights([rule._replace(rights=0) if done["gone"] else rule._replace(seen=now)])
        finally:
            self.rules = None
