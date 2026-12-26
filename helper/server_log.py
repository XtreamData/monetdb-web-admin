"""Reads MonetDB's server log backwards, for the page Server Log. It never writes, and keeps nothing."""
import datetime as dt
import os
import re
import time

LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (\w+) ([^\s\[]+)\[(\d+)\]: (?:message repeated (\d+) times: )?(.*)", re.S)
SERVICE = {"merovingian", "control", "discovery", "proxy", "client"}      # parts of the MonetDB service. Other names are databases
ERROR = re.compile(r"#([^:]+): (\w+): ERROR: (.*)", re.S)
EXCEPTION = re.compile(r"(?:\w+Exception|Deprecated operation):[^:]*:(.*)", re.S)
CODE = re.compile(r"(?:[0-9A-Z]{5}!)?(.*)", re.S)
ROUTINE = re.compile(r"\([^)]*\): served |Start snapshot list|Returned \d+ snapshots|proxying client|target connection is on|accepting connections on")
CRASHED = re.compile(r"has crashed|signal SIG(?:SEGV|ABRT|BUS|ILL|FPE)")
STARTS = re.compile(r"starting database|startup of database|sending process|has shut down|has exited|was killed|Merovingian .* (?:starting|stopped)"
                    r"|starting shutdown|monitoring dbfarm|(?:started|stopped|killed) (?:database )?'")
BANNER = re.compile(r"# MonetDB \S+ server")
SECRET = re.compile(r"passw|passphrase|secret|token|credential|api_?key", re.I)
HARMLESS = re.compile(r"invalid credentials for user '[^']*'\s*$")       # which user is worth knowing, and no password is in it

SHOW = {"useful": {"error", "start", "other"}, "errors": {"error"}, "starts": {"start"}, "all": {"error", "start", "other", "routine"}}
SAME_SECONDS = 600                            # the same message within this time is shown once
START_SECONDS = 120                           # a large database takes a while to start
MOST = 100                                    # entries in one answer
FURTHEST = 32 * 1024 * 1024                   # bytes read for one answer
LONGEST_SECONDS = 8
LONGEST_TEXT = 2000
CHUNK = 256 * 1024
KEEP_LINES = 12                               # original lines kept with an entry


def hide_secrets(text):
    """Cuts a line that may hold a password off at its first quoted value."""
    if SECRET.search(text) and "'" in text and not HARMLESS.search(text):
        return text[:text.index("'")] + "'*** (hidden, may contain a password)"
    return text


def backwards(file, end, limit):
    """(where the line begins, the line), the last one first. Stops after about `limit` bytes."""
    start, rest = end, b""
    while start > 0 and end - start < limit:
        length = min(CHUNK, start)
        start -= length
        file.seek(start)
        pieces = (file.read(length) + rest).split(b"\n")
        at, places = start, []
        for piece in pieces:
            places.append(at)
            at += len(piece) + 1
        rest = pieces[0]
        for place, piece in zip(reversed(places[1:]), reversed(pieces[1:])):
            if piece:
                yield place, piece
    if start == 0 and rest:
        yield 0, rest


def utc(text, known={}):
    """The log has the time of the server. known: the last answer, because many lines share a second."""
    if text not in known:
        known.clear()
        known[text] = dt.datetime.fromtimestamp(time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S")), dt.timezone.utc).replace(tzinfo=None)
    return known[text]


def understand(level, source, text):
    """(kind, connection, text without technical names)"""
    if source in SERVICE:
        if level == "ERR" or CRASHED.search(text):
            return "error", None, text
        return "routine" if ROUTINE.match(text) else "start" if STARTS.search(text) else "other", None, text
    if level != "ERR":
        return "start" if text.startswith(("#", "arguments:")) else "other", None, text.lstrip("# ")
    found = ERROR.match(text)
    if not found:
        return "error", None, text.lstrip("# ")
    connection, function, words = found.groups()
    if function == "createExceptionInternal":
        inside = EXCEPTION.match(words)
        words = inside[1] if inside else words
    return "error", connection, CODE.match(words.strip())[1].strip()


def read(path, show="useful", source=None, text="", since=None, before=None):
    """Entries, newest first. since: a time in UTC. before: where the previous answer stopped."""
    wanted, text = SHOW[show], text.lower()
    entries, open_, routine, stopped_at, last = [], {}, 0, 0, None
    more = False
    began = time.monotonic()
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        first = LINE.match(f.readline(100000).decode(errors="replace"))
        end = size if before is None else min(before, size)
        oldest_wanted = None
        tail = []                             # lines without a time of their own belong to the line before them
        stopped_at = end
        for place, raw in backwards(f, end, FURTHEST):
            found = LINE.match(raw.decode(errors="replace").rstrip("\r"))
            if not found:
                tail.insert(0, raw.decode(errors="replace"))
                del tail[50:]
                continue
            stamp, level, name, process, repeated, words = found.groups()
            if tail:
                words += "\n" + "\n".join(tail)
                tail = []
            at = utc(stamp)
            if since and at < since:
                break
            # Stop between two seconds, so that lines that belong together stay together
            if at != oldest_wanted and (len(entries) >= MOST or time.monotonic() - began > LONGEST_SECONDS):
                more = True
                break
            oldest_wanted, stopped_at = at, place
            origin = None if name in SERVICE else name
            if source is not None and origin != (source or None):
                continue
            kind, connection, short = understand(level, name, words)
            if kind == "routine" and "routine" not in wanted:
                routine += int(repeated or 1)
                continue
            if kind not in wanted or text and text not in words.lower():
                continue
            original = hide_secrets(f"{stamp} {level} {name}[{process}]: {words}")[:LONGEST_TEXT]
            # MonetDB writes the same problem more than once: first where it happened, then as the message for the user
            if last and kind == "error" and connection and (last["at"], last["source"], last["process"], last["connection"]) == (at, origin, process, connection) \
                    and "createExceptionInternal" not in words:
                keep_line(last["entry"], original)
                continue
            # A database that starts writes a dozen lines
            if last and kind == "start" and origin and last["kind"] == "start" and (last["source"], last["process"]) == (origin, process) \
                    and (last["at"] - at).total_seconds() <= START_SECONDS and "exiting" not in words and "exiting" not in last["entry"]["text"]:
                entry = last["entry"]
                keep_line(entry, original)
                entry["lines_more"] += 1
                if BANNER.match(words):
                    entry["text"] = short
                last["at"] = at
                entry["at"] = at
                continue
            key = (kind, origin, short)
            entry = open_.get(key)
            if entry and (entry["since"] - at).total_seconds() <= SAME_SECONDS:
                entry["since"], entry["count"] = at, entry["count"] + int(repeated or 1)
                if connection and connection not in entry["connections"] and len(entry["connections"]) < 100:
                    entry["connections"].append(connection)
                keep_line(entry, original)
            else:
                entry = open_[key] = {"at": at, "since": at, "kind": kind, "source": origin, "text": hide_secrets(short)[:LONGEST_TEXT],
                                      "count": int(repeated or 1), "connections": [connection] if connection else [], "lines": [original],
                                      "lines_more": 0}
                entries.append(entry)
            last = {"at": at, "source": origin, "process": process, "connection": connection, "kind": kind, "entry": entry}
        else:
            more = stopped_at > 0 and end - stopped_at >= FURTHEST - CHUNK
    return {"path": path, "size": size, "first": iso(utc(first[1])) if first else None, "routine": routine,
            "before": stopped_at if more else None, "searched_to": iso(oldest_wanted) if oldest_wanted else None,
            "entries": [{**{k: e[k] for k in ("kind", "source", "text", "count", "lines")}, "at": iso(e["at"]), "since": iso(min(e["since"], e["at"])),
                         "connections": len(e["connections"]), "connection": e["connections"][0] if len(e["connections"]) == 1 else None,
                         "started": e["kind"] == "start" and e["lines_more"] > 0} for e in entries]}


def keep_line(entry, line):
    if len(entry["lines"]) < KEEP_LINES:
        entry["lines"].insert(0, line)        # in the order in which MonetDB wrote them


def iso(t):
    return t.isoformat() + "Z"
