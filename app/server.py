"""MonetDB Web Admin. Run with: python server.py"""
import contextlib
import datetime as dt
import html
import ipaddress
import json
import logging
import os
import re
import subprocess
import sys
import threading
from typing import Annotated, Literal

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

import alerts as al
import auth as a
import collector as c
import database_users as du
import detailed
import details
import helper_client
import history as h
import mail
import maintenance
import mask
import storage
import store

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("webadmin")
HERE = os.path.dirname(os.path.abspath(__file__))
BIND = os.environ.get("WEBADMIN_BIND", "127.0.0.1")
PORT = int(os.environ.get("WEBADMIN_PORT", "8090"))
CERT, KEY = os.environ.get("WEBADMIN_TLS_CERT"), os.environ.get("WEBADMIN_TLS_KEY")
HOSTS = [h for h in os.environ.get("WEBADMIN_HOSTS", "").split(",") if h] + ["localhost", "127.0.0.1"]
COOKIE = "__Host-webadmin"
RANGES = {"1h": (3600, 15), "24h": (86400, 300), "7d": (7 * 86400, 1800)}   # length, bucket
USER_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,49}")

collector = c.Collector()
auth = a.Auth()
queries = h.QueryHistory(collector)
table_sizes = storage.TableSizes(collector)
alerts = al.Alerts(collector)
upkeeping = maintenance.Maintenance(collector, table_sizes, lambda user, action, outcome, detail, error, address:
                                    auth.note(a.entry(user, action, outcome, detail[:4000], error, address)))
access_rights = du.Access(collector, lambda user, outcome, detail, error:
                              auth.note(a.entry(user, "give_new_rights", outcome, detail, error)))
detailed_logging = detailed.Detailed(lambda user, action, detail: auth.note(a.entry(user, action, detail=detail)))

alert_mail = mail.AlertMail(alerts, f"https://{HOSTS[0]}:{PORT}/#alerts")


def every_minute():
    try:
        alerts.every_minute()
    finally:
        alert_mail.every_minute()
        queries.every_minute()
        table_sizes.every_minute()
        upkeeping.every_minute()
        access_rights.every_minute()
        detailed_logging.every_minute()


collector.after_flush = every_minute
changing_users = threading.Lock()
quit_event = threading.Event()


def version():
    with contextlib.suppress(OSError):
        with open(os.path.join(HERE, "..", "VERSION")) as f:      # written by scripts/deploy.sh
            return f.read().strip()
    try:
        return subprocess.run(["git", "describe", "--always", "--dirty"], cwd=HERE, capture_output=True,
                              text=True, timeout=5).stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


VERSION = version()


def certificate_ends():
    if not CERT:
        return None
    out = subprocess.run(["openssl", "x509", "-enddate", "-noout", "-in", CERT], capture_output=True, text=True, check=True)
    return dt.datetime.strptime(out.stdout.strip().split("=", 1)[1], "%b %d %H:%M:%S %Y GMT")


CERTIFICATE_ENDS = certificate_ends()


def upkeep():
    """Loads users again now and then, and saves audit entries that had to wait."""
    while not quit_event.is_set():
        try:
            auth.load()
            auth.save_notes()
        except Exception as e:
            log.warning("cannot read users, using the last known list: %s", e)
        quit_event.wait(60 if auth.loaded else 5)


@contextlib.asynccontextmanager
async def lifespan(_):
    threading.Thread(target=upkeep, name="upkeep", daemon=True).start()
    collector.start()
    yield
    quit_event.set()
    collector.stop()
    upkeeping.end()
    with contextlib.suppress(Exception):
        auth.save_notes()
    queries.save()
    alerts.save()


app = FastAPI(title="MonetDB Web Admin", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


async def masked(r):
    """Every answer with data goes through here, so no page can forget to hide IP addresses and paths."""
    if not r.headers.get("content-type", "").startswith("application/json"):
        return r
    body = b"".join([part async for part in r.body_iterator])
    out = Response(json.dumps(mask.everything(json.loads(body)), ensure_ascii=False).encode() if body else b"", r.status_code)
    out.raw_headers = [(k, v) for k, v in r.raw_headers if k != b"content-length"] + [(b"content-length", str(len(out.body)).encode())]
    return out


@app.middleware("http")
async def protect(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin != f"{request.url.scheme}://{request.headers.get('host')}":
        r = JSONResponse({"detail": "This request did not come from the portal."}, 403)
    else:
        r = await masked(await call_next(request))
    r.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self';"
        " form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cache-Control"] = "no-store"
    return r


# Only answer to the portal's own names, so another website cannot reach in through a browser
app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)


def iso(t):
    return t.isoformat() + "Z" if t else None


def address(request):
    return request.client.host if request.client else None


# --- who is asking ----------------------------------------------------------------

def signed_in(request: Request):
    user = auth.user_for(request.cookies.get(COOKIE), "x-background" not in request.headers)
    if user is None:
        raise HTTPException(401, "Sign in first.")
    return user


def viewer(user=Depends(signed_in)):
    if user["must_change_password"]:
        raise HTTPException(403, "Choose your own password first.")
    if user["user_role"] not in a.ROLES:
        raise HTTPException(403, "Your account has no role.")
    return user


def admin(request: Request, user=Depends(viewer)):
    if user["user_role"] != "admin":
        auth.note(a.entry(user["user_name"], "refused", "refused", f"{request.method} {request.url.path}"[:500],
                          "Only an Admin may do this", address(request)))
        raise HTTPException(403, "Only an Admin can do this.")
    return user


def about(user):
    return {"user_name": user["user_name"], "display_name": user["display_name"], "role": user["user_role"],
            "must_change_password": user["must_change_password"], "version": VERSION}


def set_cookie(response, value):
    response.set_cookie(COOKIE, value, max_age=a.LIFE_SECONDS, secure=True, httponly=True, samesite="strict", path="/")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SignIn(Body):
    user_name: str = Field(max_length=200)
    password: str = Field(max_length=1000)


@app.post("/api/signin")
def signin(body: SignIn, request: Request, response: Response):
    ip, name = address(request), body.user_name.strip().lower()
    if auth.blocked(name, ip):
        raise HTTPException(429, "Too many wrong attempts. Wait 10 minutes and try again.")
    if not auth.loaded:
        raise HTTPException(503, "The portal cannot read its users yet, because its database is not reachable.")
    cookie, user = auth.sign_in(name, body.password, ip)
    if not cookie:
        auth.note(a.entry(name, "sign_in", "failed", error="Wrong name or password, or a disabled account", address=ip))
        raise HTTPException(401, "The user name or password is wrong.")
    auth.note(a.entry(name, "sign_in", address=ip))
    with contextlib.suppress(Exception):      # not worth refusing a sign-in for
        store.change_user(user["user_id"], {"last_sign_in_at": c.utcnow()})
    set_cookie(response, cookie)
    return about(user)


@app.post("/api/signout")
def signout(request: Request, response: Response, user=Depends(signed_in)):
    auth.end_session(request.cookies.get(COOKIE))
    auth.note(a.entry(user["user_name"], "sign_out", address=address(request)))
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")


@app.get("/api/me")
def me(user=Depends(signed_in)):
    return about(user)


class NewPassword(Body):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


@app.post("/api/me/password")
def my_password(body: NewPassword, request: Request, response: Response, user=Depends(signed_in)):
    ip = address(request)
    if auth.blocked(user["user_name"], ip):
        raise HTTPException(429, "Too many wrong attempts. Wait 10 minutes and try again.")
    cookie, _ = auth.sign_in(user["user_name"], body.current, ip)
    if not cookie:
        auth.note(a.entry(user["user_name"], "change_password", "failed", error="Wrong current password", address=ip))
        raise HTTPException(400, "Your current password is wrong.")
    auth.end_session(cookie)
    problem = a.password_problem(body.new, user["user_name"])
    if body.new == body.current:
        problem = "Choose a password you are not using now."
    if problem:
        raise HTTPException(400, problem)
    saved(lambda: store.change_user(user["user_id"], {"password_hash": a.hash_password(body.new),
                                                      "must_change_password": False},
                                    a.entry(user["user_name"], "change_password", address=ip)))
    auth.end_sessions_of(user["user_id"])     # signs out everywhere else
    set_cookie(response, auth.start_session(user["user_id"]))


def saved(work):
    """Runs a change and reloads users. Says so clearly if the database is not reachable."""
    try:
        work()
        auth.load()
    except HTTPException:
        raise
    except Exception:
        log.exception("change not saved")
        raise HTTPException(503, "Not saved. The portal's database is not reachable.") from None


# --- users (Admin) ------------------------------------------------------------------

class NewUser(Body):
    user_name: str = Field(max_length=50)
    display_name: str = Field(max_length=200)
    role: str


class UserChange(Body):
    role: str | None = None
    enabled: bool | None = None


@app.get("/api/users")
def list_users(_=Depends(admin)):
    with auth.lock:
        return [{"id": u["user_id"], "user_name": u["user_name"], "display_name": u["display_name"],
                 "role": u["user_role"], "enabled": u["is_enabled"], "must_change_password": u["must_change_password"],
                 "last_sign_in": iso(u["last_sign_in_at"])}
                for u in sorted(auth.users.values(), key=lambda u: u["user_name"])]


@app.post("/api/users")
def new_user(body: NewUser, request: Request, me=Depends(admin)):
    name, display = body.user_name.strip().lower(), body.display_name.strip()
    if not USER_NAME.fullmatch(name):
        raise HTTPException(400, "For the user name, use 2 to 50 letters, digits, dots, - or _.")
    if body.role not in a.ROLES:
        raise HTTPException(400, "Choose Admin or Viewer.")
    with changing_users:
        if any(u["user_name"] == name for u in auth.users.values()):
            raise HTTPException(409, "That user name is taken.")
        password = a.temporary_password()
        saved(lambda: store.add_user(name, display or name, body.role, a.hash_password(password), True,
                                     a.entry(me["user_name"], "create_user", detail=f"{name} as {body.role}",
                                             address=address(request))))
    return {"user_name": name, "temporary_password": password}


def existing(user_id):
    user = auth.users.get(user_id)
    if user is None:
        raise HTTPException(404, "That user does not exist.")
    return user


@app.patch("/api/users/{user_id}")
def edit_user(user_id: int, body: UserChange, request: Request, me=Depends(admin)):
    with changing_users:
        user, changes, words = existing(user_id), {}, []
        if body.role is not None and body.role != user["user_role"]:
            if body.role not in a.ROLES:
                raise HTTPException(400, "Choose Admin or Viewer.")
            changes["user_role"] = body.role
            words.append(f"role {body.role}")
        if body.enabled is not None and body.enabled != user["is_enabled"]:
            changes["is_enabled"] = body.enabled
            words.append("enabled" if body.enabled else "disabled")
        if not changes:
            return
        loses_admin = changes.get("user_role") == "viewer" or changes.get("is_enabled") is False
        if user["user_role"] == "admin" and user["is_enabled"] and loses_admin and not auth.other_admins(user_id):
            raise HTTPException(409, "This is the last Admin. Make someone else Admin first.")
        saved(lambda: store.change_user(user_id, changes, a.entry(
            me["user_name"], "change_user", detail=f"{user['user_name']}: {', '.join(words)}", address=address(request))))
    if changes.get("is_enabled") is False:
        auth.end_sessions_of(user_id)


@app.post("/api/users/{user_id}/reset")
def reset_user(user_id: int, request: Request, me=Depends(admin)):
    with changing_users:
        user = existing(user_id)
        if user_id == me["user_id"]:
            raise HTTPException(400, "Use Change password for your own account.")
        password = a.temporary_password()
        saved(lambda: store.change_user(user_id, {"password_hash": a.hash_password(password), "must_change_password": True},
                                        a.entry(me["user_name"], "reset_password", detail=user["user_name"],
                                                address=address(request))))
    auth.end_sessions_of(user_id)
    return {"user_name": user["user_name"], "temporary_password": password}


# --- audit log and settings (Admin) ------------------------------------------------------

@app.get("/api/audit")
def audit(search: str = "", before: int = 2 ** 62, _=Depends(admin)):
    try:
        auth.save_notes()
        rows = store.audit(search.strip()[:200], before, 50)
    except Exception:
        log.exception("cannot read the audit log")
        raise HTTPException(503, "The audit log is not reachable.") from None
    return [{**r, "at": iso(r["at"])} for r in rows]


class Settings(Body):
    query_history_days: int = Field(ge=1, le=3650)


@app.get("/api/settings")
def settings(_=Depends(admin)):
    try:
        found = store.settings()
        last = json.loads(found.get("last_clean_up", "null"))
        return {"query_history_days": int(found.get("query_history_days", h.DEFAULT_DAYS)),
                "default_query_history_days": h.DEFAULT_DAYS,
                "last_clean_up": last and {"at": last["at"] + "Z", "removed": last["removed"], "days": last["days"]}}
    except Exception:
        log.exception("cannot read settings")
        raise HTTPException(503, "The settings are not reachable.") from None


@app.get("/api/settings/preview")
def settings_preview(days: int, _=Depends(admin)):
    if not 1 <= days <= 3650:
        raise HTTPException(400, "Choose between 1 and 3650 days.")
    try:
        return {"to_remove": store.query_history_older_than(c.utcnow() - dt.timedelta(days=days))}
    except Exception:
        raise HTTPException(503, "The query history is not reachable.") from None


@app.get("/api/server-settings")
def server_settings(_=Depends(admin)):
    found = ask_helper("server")
    try:
        found["version"] = store.monetdb_version()
    except Exception as e:                    # show the rest
        log.warning("cannot read the version of MonetDB: %s", e)
        found["version"] = None
    found["local_only"] = (found.get("settings") or {}).get("listenaddr") in ("localhost", "127.0.0.1", "::1")           # the page sees no addresses
    return found


@app.put("/api/settings")
def save_settings(body: Settings, request: Request, me=Depends(admin)):
    saved(lambda: store.save_setting("query_history_days", str(body.query_history_days), me["user_name"], a.entry(
        me["user_name"], "change_setting", detail=f"query history period: {body.query_history_days} days",
        address=address(request))))


# --- email for alerts (Admin) ----------------------------------------------------------------

class Email(Body):
    on: bool
    send: Literal["all", "critical"]
    to: list[str] = Field(max_length=20)
    host: str = Field(max_length=253)
    port: int = Field(ge=1, le=65535)
    security: Literal["starttls", "tls", "none"]
    sender: str = Field(max_length=254)
    user: str = Field(max_length=254)


def checked_email(body, needed):
    """The settings for email, tidied up. needed: whether they must be complete."""
    if body.host.strip() == mask.IP:          # it was shown hidden, so it stays as it is
        body.host = alert_mail.show()["host"]
    new = {**body.model_dump(), "to": list(dict.fromkeys(x.strip() for x in body.to if x.strip())),
           **{k: getattr(body, k).strip() for k in ("host", "sender", "user")}}
    for bad in [x for x in new["to"] + [new["sender"]] if x and (len(x) > 254 or not mail.ADDRESS.fullmatch(x))]:
        raise HTTPException(400, f"This is not an email address: {bad[:100]}")
    if new["host"] and not mail.HOST.fullmatch(new["host"]):
        raise HTTPException(400, "This is not the name of a mail server.")
    if not new["user"].isprintable():
        raise HTTPException(400, "The user name has characters that cannot be used.")
    if needed:
        for key, text in (("to", "Enter at least one address in To."), ("host", "Enter the mail server."), ("sender", "Enter the address in From.")):
            if not new[key]:
                raise HTTPException(400, text)
    if len(json.dumps(new)) > 2000:
        raise HTTPException(400, "These addresses are too long together. Use fewer, or a mailing list.")
    return new


@app.get("/api/email")
def email_settings(_=Depends(admin)):
    try:
        alert_mail.load()
    except Exception:
        log.exception("cannot read the settings for email")
        raise HTTPException(503, "The settings are not reachable.") from None
    return alert_mail.show()


@app.put("/api/email")
def change_email(body: Email, request: Request, me=Depends(admin)):
    new = checked_email(body, body.on)
    detail = (f"{'on' if new['on'] else 'off'}, {'critical alerts' if new['send'] == 'critical' else 'all alerts'} to {', '.join(new['to']) or 'nobody'}, "
              f"from {new['sender'] or 'nobody'}, over {new['host'] or 'no mail server'}:{new['port']}, security {new['security']}, user {new['user'] or 'none'}")
    saved(lambda: alert_mail.save(new, me["user_name"], a.entry(me["user_name"], "change_email", detail=detail[:4000], address=address(request))))
    return alert_mail.show()


@app.post("/api/email/test")
def test_email(body: Email, request: Request, me=Depends(admin)):
    new = checked_email(body, True)
    detail = f"to {', '.join(new['to'])}, over {new['host']}:{new['port']}"[:4000]
    try:
        refused = alert_mail.test(new)
    except mail.MailError as e:
        auth.note(a.entry(me["user_name"], "send_test_email", "failed", detail, str(e)[:2000], address(request)))
        raise HTTPException(502, str(e)) from None
    auth.note(a.entry(me["user_name"], "send_test_email", detail=detail, address=address(request)))
    return {"refused": refused, "count": len(new["to"]) - len(refused)}


# --- MonetDB's server log (Admin) ---------------------------------------------------------------

LOG_PERIODS = {"1h": 1, "24h": 24, "7d": 168, "all": None}


@app.get("/api/server-log")
def server_log(show: Literal["useful", "errors", "starts", "all"] = "useful", source: str | None = Query(None, max_length=255), period: str = "24h",
               text: str = Query("", max_length=200), before: int | None = Query(None, ge=0), _=Depends(admin)):
    """source: a database, or empty for the MonetDB service itself."""
    if period not in LOG_PERIODS:
        raise HTTPException(400, "Unknown period")
    hours = LOG_PERIODS[period]
    since = (c.utcnow() - dt.timedelta(hours=hours)).isoformat() if hours else None
    return ask_helper("server_log", show=show, source=source, text=text.strip(), since=since, before=before)


class DetailedLogging(Body):
    database: str = Field(max_length=255)
    kind: Literal["queries", "saving", "files", "loading"]
    minutes: Literal[5, 15, 30, 60]


def detailed_logging_state():
    try:
        d = detailed_logging.show()
    except Exception:
        log.exception("cannot read about detailed logging")
        raise HTTPException(503, "The portal's database is not reachable, so this cannot be shown or turned on now.") from None
    now = d["current"]
    if now:
        ends = now["started"] + dt.timedelta(minutes=now["minutes"])
        d["current"] = {**{k: now[k] for k in ("database", "kind", "minutes", "by")}, "started": iso(now["started"]), "ends": iso(ends),
                        "left": max(0, round((ends - c.utcnow()).total_seconds()))}
    d["last"] = [{**r, "started": iso(r["started"]), "ended": iso(r["ended"])} for r in d["last"]]
    return d


@app.get("/api/detailed-logging")
def show_detailed_logging(_=Depends(admin)):
    return detailed_logging_state()


@app.post("/api/detailed-logging")
def start_detailed_logging(body: DetailedLogging, request: Request, me=Depends(admin)):
    what = f"{body.database}: {detailed.KINDS[body.kind]}, for {body.minutes} minutes"
    try:
        detailed_logging.start(body.database, body.kind, body.minutes, me["user_name"])
    except helper_client.HelperError as e:
        auth.note(a.entry(me["user_name"], "detailed_logging_on", "failed", what, str(e), address(request)))
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e)) from None
    except Exception:
        log.exception("cannot turn on detailed logging")
        raise HTTPException(503, "The portal's database is not reachable, so detailed logging was not turned on.") from None
    auth.note(a.entry(me["user_name"], "detailed_logging_on", detail=what, address=address(request)))
    return detailed_logging_state()


@app.post("/api/detailed-logging/stop")
def stop_detailed_logging(me=Depends(admin)):
    try:
        detailed_logging.stop(me["user_name"])
    except helper_client.HelperError as e:
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e)) from None
    except Exception:
        log.exception("cannot store the end of detailed logging")
        raise HTTPException(503, "The portal's database is not reachable. The helper still ends it when the time is over.") from None
    return detailed_logging_state()


# --- readings (Viewer and Admin) -----------------------------------------------------------

@app.get("/api/now")
def now(_=Depends(viewer)):
    r = collector.latest
    if r is None:
        raise HTTPException(503, "The first reading is not ready yet.")
    with collector.lock:
        waiting = len(collector.waiting)
    return {"server": c.SERVER_NAME, "cores": c.CORES, "dbfarm": c.DBFARM, "at": iso(r["at"]),
            "host": r["host"], "alerts": [{**x, "raised_at": iso(x["raised_at"])} for x in alerts.now()], "databases": r["databases"], "deleting": dict(DELETING), "maintaining": upkeeping.now, "mail_error": alert_mail.problem(), "status_error": collector.status_error,
            "certificate_days": (CERTIFICATE_ENDS - c.utcnow()).days if CERTIFICATE_ENDS else None,
            "store": {"error": collector.store_error, "last": iso(collector.last_stored), "waiting": waiting}}


@app.get("/api/about")
def about_page(_=Depends(viewer)):
    return details.everything(VERSION, collector.latest, dict(collector.db_ids))


@app.get("/api/history")
def history(range: str = "1h", _=Depends(viewer)):
    if range not in RANGES:
        raise HTTPException(400, "Unknown range")
    length, step = RANGES[range]
    end = c.utcnow()
    start = end - dt.timedelta(seconds=length)
    rows, error = [], None
    try:
        with contextlib.closing(c.connect()) as conn:
            cur = conn.cursor()
            cur.arraysize = 10000
            cur.execute("SELECT m.collected_at, m.cpu_pct, m.io_wait_pct, m.memory_used_bytes, m.disk_used_bytes"
                        " FROM webadmin.host_metrics m JOIN webadmin.servers s ON s.server_id = m.server_id"
                        " WHERE s.server_name = %s AND m.collected_at >= %s", (c.SERVER_NAME, start))
            rows = cur.fetchall()
    except Exception as e:
        log.warning("cannot read history: %s", e)
        error = "The history database cannot be reached. Showing only readings still in memory."
    stored = {r[0] for r in rows}
    with collector.lock:                       # add readings that are not stored yet
        rows += [(r["at"], r["host"]["cpu_pct"], r["host"]["io_wait_pct"], r["host"]["memory_used"],
                  r["host"]["disk_used"]) for r in collector.waiting if r["at"] >= start and r["at"] not in stored]
    buckets = {}
    for at, *vals in rows:
        buckets.setdefault(int((at - start).total_seconds() // step), []).append(vals)
    points = []
    for b in sorted(buckets):
        avg = []
        for col in zip(*buckets[b]):
            known = [v for v in col if v is not None]
            avg.append(round(sum(known) / len(known), 2) if known else None)
        points.append([(b + 0.5) * step / length] + avg)       # position from 0 (start) to 1 (now)
    return {"range": range, "start": iso(start), "end": iso(end), "gap": 4 * step / length,
            "points": points, "readings": len(rows), "error": error}


# --- queries and sessions (Viewer looks, Admin acts) ------------------------------------------

HELPER_STATUS = {"unknown": 404, "protected": 403, "stopped": 409, "gone": 409, "not_set_up": 409, "invalid": 400,
                 "maintenance": 409, "busy": 409, "running": 409, "first_password": 409, "wrong": 400}


def ask_helper(do, **details):
    try:
        return helper_client.ask(do, **details)
    except helper_client.HelperError as e:
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e), headers={"X-Reason": e.code}) from None


@app.get("/api/activity")
def activity(database: str, _=Depends(viewer)):
    return {"now": iso(c.utcnow()), **ask_helper("activity", database=database)}


class QueryAction(Body):
    database: str = Field(max_length=255)
    tag: int
    user: str = Field(max_length=1000)
    started: str = Field(max_length=40)


@app.post("/api/queries/{action}")
def change_query(action: Literal["pause", "resume", "stop"], body: QueryAction, request: Request, me=Depends(admin)):
    what = f"{body.database}: call sys.{action}({body.tag}, '{body.user}')"
    try:
        done = ask_helper(action, database=body.database, tag=body.tag, user=body.user, started=body.started)
    except HTTPException as e:
        auth.note(a.entry(me["user_name"], f"{action}_query", "failed", what, e.detail, address(request)))
        raise
    auth.note(a.entry(me["user_name"], f"{action}_query", detail=f"{what}  {done['query'] or ''}"[:4000],
                      address=address(request)))


# --- whole databases (Admin only) ---------------------------------------------------------------

DELETING = {}                                 # per database: how deleting it goes, or went
DATABASE_ACTIONS = {"kill": "kill_database", "start": "start_database", "stop": "stop_database", "lock": "start_maintenance", "release": "end_maintenance"}


class DatabaseAction(Body):
    database: str = Field(max_length=255)


@app.get("/api/storage")
def show_storage(database: str, _=Depends(viewer)):
    try:
        return table_sizes.show(database)
    except Exception as e:
        log.warning("cannot read the sizes of tables: %s", e)
        raise HTTPException(503, "The sizes of tables cannot be read now.") from None


@app.get("/api/storage/columns")
def show_columns(database: str, schema: str, table: str, _=Depends(viewer)):
    return ask_helper("columns", wait=200, database=database, schema=schema, table=table)


@app.post("/api/storage/measure", status_code=204)
def measure_storage(body: DatabaseAction, _=Depends(admin)):
    try:
        table_sizes.measure_now(body.database)
    except helper_client.HelperError as e:
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e)) from None
    except Exception as e:
        log.warning("cannot store the sizes of tables: %s", e)
        raise HTTPException(503, "The sizes cannot be stored now.") from None


# --- table maintenance (Viewer looks, Admin acts) ---------------------------------------------

@app.get("/api/maintenance")
def show_maintenance(database: str, _=Depends(viewer)):
    try:
        return upkeeping.show(database)
    except Exception as e:
        log.warning("cannot read the maintenance of tables: %s", e)
        raise HTTPException(503, "The portal's database is not reachable, so maintenance cannot be shown now.") from None


@app.get("/api/maintenance/running")
def maintenance_running(_=Depends(viewer)):
    """From memory only, because the database can be slow exactly while maintenance runs."""
    return {"running": upkeeping.now}


@app.get("/api/maintenance/results")
def maintenance_results(database: str, before: int = 2 ** 62, _=Depends(viewer)):
    try:
        return upkeeping.results(database, before)
    except Exception as e:
        log.warning("cannot read the results of maintenance: %s", e)
        raise HTTPException(503, "The results cannot be read now.") from None


class MaintenanceStart(Body):
    database: str = Field(max_length=255)
    action: Literal["analyze", "vacuum"]
    table_schema: str | None = Field(default=None, min_length=1, max_length=1024)
    table: str | None = Field(default=None, min_length=1, max_length=1024)


@app.post("/api/maintenance/start", status_code=202)
def start_maintenance(body: MaintenanceStart, request: Request, me=Depends(admin)):
    """Only starts it, because it can take hours. The page asks how it goes."""
    if body.table and not body.table_schema:
        raise HTTPException(400, "Choose the schema of this table.")
    try:
        upkeeping.start(body.database, body.action, body.table_schema, body.table, me["user_name"], address(request))
    except helper_client.HelperError as e:
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e)) from None
    return {}


@app.post("/api/maintenance/stop", status_code=202)
def stop_maintenance(request: Request, me=Depends(admin)):
    try:
        name = upkeeping.stop()
    except helper_client.HelperError as e:
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e)) from None
    auth.note(a.entry(me["user_name"], "stop_table_maintenance", detail=name, address=address(request)))
    return {}


class Turn(Body):
    day: int | None = Field(default=None, ge=0, le=6)            # 0: Sunday. None: every day
    hour: int = Field(ge=0, le=23)


class MaintenanceSchedule(Body):
    database: str = Field(max_length=255)
    analyze: Turn | None                      # None: off
    vacuum: Turn | None


DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")


@app.put("/api/maintenance/schedule", status_code=204)
def change_maintenance_schedule(body: MaintenanceSchedule, request: Request, me=Depends(admin)):
    number = collector.db_ids.get(body.database)
    if number is None or body.database == c.DATABASE:
        raise HTTPException(404, "There is no such database, or it cannot have maintenance.")

    def words(turn):
        return "off" if turn is None else f"every {'day' if turn.day is None else DAYS[turn.day]} at {turn.hour:02}:00"
    detail = f"{body.database}: update statistics {words(body.analyze)}, clean up texts {words(body.vacuum)}"
    jobs = {kind: turn and maintenance.cron(turn.day, turn.hour) for kind, turn in (("analyze", body.analyze), ("vacuum", body.vacuum))}
    saved(lambda: store.save_maintenance_jobs(number, jobs, a.entry(me["user_name"], "change_maintenance_schedule", detail=detail, address=address(request))))


# --- users, roles and rights of the databases (Admin) --------------------------------------

Name = Annotated[str, Field(min_length=1, max_length=1024)]


class OfDatabase(Body):
    database: str = Field(max_length=255)
    name: Name


class NewDatabaseUser(OfDatabase):
    full: str = Field(min_length=1, max_length=200)
    start_schema: Name | None = None          # None: one of its own
    role: Name | None = None
    password: str = Field(max_length=1000)


class DatabaseUserPassword(OfDatabase):
    password: str = Field(max_length=1000)
    admin_password: str = Field(max_length=1000)


class DatabaseUserRoles(OfDatabase):
    roles: list[Name] = Field(max_length=1000)
    default: Name | None
    sysadmin: bool = False                    # confirmed


class DeleteDatabaseUser(OfDatabase):
    also: list[Name] = Field(max_length=10000)           # who else MonetDB deletes, as it was shown
    schemas: list[Name] = Field(max_length=1000)         # its own empty schemas, as shown


class NewSchema(OfDatabase):
    owner: Name


class Rights(OfDatabase):
    table_schema: Name
    tables: dict[Name, int] = Field(max_length=5000)
    functions: dict[str, bool] = Field(max_length=5000)
    later_tables: int | None = Field(default=None, ge=0, le=79)              # None: as it is
    later_functions: bool | None = None
    known_tables: list[int] = Field(default=[], max_length=1000000)          # what the page showed. Anything else is new
    known_functions: list[int] = Field(default=[], max_length=1000000)


def change_access(request, me, action, detail, do, body, **details):
    """Asks the helper and notes it. Never put a password into `detail`."""
    entry = dict(action=action, detail=f"{body.database}: {detail}"[:4000], address=address(request))
    try:
        done = ask_helper(do, wait=130, database=body.database, name=body.name, **details)
    except HTTPException as e:
        auth.note(a.entry(me["user_name"], outcome="failed", error=e.detail, **entry))
        raise
    auth.note(a.entry(me["user_name"], **entry))
    return done


def shown_in_access(database):
    """The helper checks this too."""
    if database == c.DATABASE:
        raise HTTPException(403, "This is the portal's own database. Its users are not managed here.")


@app.get("/api/access")
def database_access(database: str, _=Depends(admin)):
    shown_in_access(database)
    return ask_helper("access", wait=130, database=database)


@app.get("/api/access/rights")
def database_rights(database: str, name: str, table_schema: str, _=Depends(admin)):
    shown_in_access(database)
    try:
        return access_rights.rights(database, name, table_schema)
    except helper_client.HelperError as e:
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e)) from None
    except Exception:
        log.exception("cannot read the rights")
        raise HTTPException(503, "The portal's database is not reachable, so the rights cannot be shown now.") from None


@app.put("/api/access/rights", status_code=204)
def change_database_rights(body: Rights, request: Request, me=Depends(admin)):
    shown_in_access(body.database)
    user, later = me["user_name"], {}
    if body.later_tables is not None:
        later["tables"] = body.later_tables, body.known_tables
    if body.later_functions is not None:
        later["functions"] = du.EXECUTE if body.later_functions else 0, body.known_functions

    def note(text):
        for piece in du.pieces(text):
            auth.note(a.entry(user, "change_rights", detail=piece, address=address(request)))
    try:
        access_rights.change(body.database, body.name, body.table_schema, body.tables, body.functions, later, user, note)
    except helper_client.HelperError as e:
        auth.note(a.entry(user, "change_rights", "failed", f"{body.database}: {body.name} in {body.table_schema}"[:4000], str(e), address(request)))
        raise HTTPException(HELPER_STATUS.get(e.code, 503), str(e)) from None
    except Exception:
        log.exception("cannot change the rights")
        raise HTTPException(503, "Nothing was changed. The portal's database is not reachable.") from None


@app.post("/api/access/users", status_code=204)
def new_database_user(body: NewDatabaseUser, request: Request, me=Depends(admin)):
    detail = f"{body.name} ({body.full}), starts in {'its own schema' if body.start_schema is None else 'schema ' + body.start_schema}, role {body.role or 'none'}"
    change_access(request, me, "create_database_user", detail, "access_create_user", body, full=body.full.strip(), schema=body.start_schema,
                  role=body.role, password=body.password)


@app.post("/api/access/users/password", status_code=204)
def new_database_password(body: DatabaseUserPassword, request: Request, me=Depends(admin)):
    change_access(request, me, "database_user_password", body.name, "access_new_password", body, password=body.password, admin=body.admin_password)


@app.put("/api/access/users/roles", status_code=204)
def change_database_roles(body: DatabaseUserRoles, request: Request, me=Depends(admin)):
    detail = f"{body.name}: roles {', '.join(sorted(body.roles)) or 'none'}. At sign-in: {body.default or 'none'}"
    change_access(request, me, "change_database_roles", detail, "access_change_roles", body, roles=body.roles, default=body.default, sysadmin=body.sysadmin)


@app.post("/api/access/users/delete", status_code=204)
def delete_database_user(body: DeleteDatabaseUser, request: Request, me=Depends(admin)):
    detail = body.name + (f", and with it: {', '.join(body.also)}" if body.also else "") + (f", and empty schema {', '.join(body.schemas)}" if body.schemas else "")
    change_access(request, me, "delete_database_user", detail, "access_delete_user", body, also=sorted(body.also), schemas=sorted(body.schemas))
    access_rights.forget(body.database, {body.name, *body.also})
    for schema in body.schemas:
        access_rights.forget(body.database, schema=schema)


@app.post("/api/access/roles", status_code=204)
def new_role(body: OfDatabase, request: Request, me=Depends(admin)):
    change_access(request, me, "create_role", body.name, "access_create_role", body)


@app.post("/api/access/roles/delete", status_code=204)
def delete_role(body: OfDatabase, request: Request, me=Depends(admin)):
    change_access(request, me, "delete_role", body.name, "access_delete_role", body)
    access_rights.forget(body.database, {body.name})


@app.post("/api/access/schemas", status_code=204)
def new_schema(body: NewSchema, request: Request, me=Depends(admin)):
    change_access(request, me, "create_schema", f"{body.name}, owner {body.owner}", "access_create_schema", body, owner=body.owner)


@app.post("/api/access/schemas/delete", status_code=204)
def delete_schema(body: OfDatabase, request: Request, me=Depends(admin)):
    change_access(request, me, "delete_schema", body.name, "access_delete_schema", body)
    access_rights.forget(body.database, schema=body.name)


class NewDatabase(Body):
    database: str = Field(min_length=1, max_length=63)
    password: str = Field(max_length=1000)
    memory_gb: float | None = Field(default=None, ge=1, le=1024 ** 2)
    connections: int | None = Field(default=None, ge=10, le=2000)
    monitor: bool = True


@app.post("/api/databases")
def create_database(body: NewDatabase, request: Request, me=Depends(admin)):
    name, settings, words = body.database.strip(), {}, []
    problem = a.password_problem(body.password, name)
    if problem:                               # never write the password anywhere, also not here
        raise HTTPException(400, problem)
    if body.memory_gb is not None:
        settings["memmaxsize"] = str(round(body.memory_gb * 1024 ** 3))
        words.append(f"memory limit {body.memory_gb:.4g} GB")
    if body.connections is not None:
        settings["nclients"] = str(body.connections)
        words.append(f"{body.connections} connections")
    entry = dict(action="create_database", detail=": ".join([name, ", ".join(words)] if words else [name]), address=address(request))
    try:
        made = ask_helper("create", wait=600, database=name, password=body.password, settings=settings, monitor=body.monitor)
    except HTTPException as e:
        auth.note(a.entry(me["user_name"], outcome="failed", error=e.detail, **entry))
        raise
    auth.note(a.entry(me["user_name"], **entry))
    collector.note_new(name, made["status"])
    return {"monitored": made["monitored"]}


class DeleteDatabase(Body):
    database: str = Field(max_length=255)
    typed: str = Field(max_length=255)


@app.post("/api/databases/delete", status_code=202)
def delete_database(body: DeleteDatabase, request: Request, me=Depends(admin)):
    """Only starts it, because a snapshot can take hours. /api/now shows how it goes."""
    name, user = body.database, me["user_name"]
    if body.typed != name:
        raise HTTPException(400, "Type the name of the database exactly.")
    if DELETING.get(name, {}).get("state") == "working":
        raise HTTPException(409, "This database is being deleted already.")
    entry = dict(action="delete_database", address=address(request))
    DELETING[name] = {"state": "working", "error": None, "snapshot": None}
    auth.note(a.entry(user, outcome="started", detail=name, **entry))

    def work():
        try:
            done = helper_client.ask("delete", wait=10 * 3600, database=name, typed=body.typed)
            snapshot = f"{done['snapshot']['time']}, {done['snapshot']['size']}"
            detail = f"{name}: snapshot of {snapshot}. Settings: " + (", ".join(f"{k}={v}" for k, v in done["settings"].items()) or "all default")
            auth.note(a.entry(user, detail=detail[:4000], **entry))
            access_rights.forget(name)
            collector.note_gone(name)
            DELETING[name] = {"state": "done", "error": None, "snapshot": snapshot}
        except Exception as e:
            if not isinstance(e, helper_client.HelperError):
                log.exception("deleting %s", name)
            DELETING[name] = {"state": "failed", "error": str(e), "snapshot": None}
            auth.note(a.entry(user, outcome="failed", detail=name, error=str(e), **entry))
            return
        rule = queries.rules.get(name)
        if rule and rule["enabled"]:          # nothing left to collect
            try:
                store.save_query_log_rule(name, False, rule["minimum_ms"], user)
                queries.load()
            except Exception as e:
                log.warning("cannot switch off collecting for %s: %s", name, e)
    threading.Thread(target=work, name="delete " + name, daemon=True).start()
    return {}


@app.post("/api/databases/{action}")
def change_database(action: Literal["start", "stop", "lock", "release", "kill"], body: DatabaseAction, request: Request, me=Depends(admin)):
    entry = dict(action=DATABASE_ACTIONS[action], detail=body.database, address=address(request))
    try:
        # A little longer than the helper waits for MonetDB
        now = ask_helper(f"database_{action}", wait=200, database=body.database)
    except HTTPException as e:
        auth.note(a.entry(me["user_name"], outcome="failed", error=e.detail, **entry))
        raise
    auth.note(a.entry(me["user_name"], **entry))
    collector.note_state(body.database, now["state"], now["maintenance"])
    return now


SETTING_NAMES = {"memmaxsize": "memory limit", "nclients": "connections", "nthreads": "worker threads",
                 "ncopyintothreads": "threads for COPY INTO", "idletimeout": "idle timeout", "readonly": "read-only"}


@app.get("/api/database-settings")
def database_settings(database: str, _=Depends(viewer)):
    return ask_helper("settings", database=database)


Short = Annotated[str, Field(max_length=40)]


class DatabaseSettings(Body):
    """Values as MonetDB writes them. None: MonetDB's default."""
    database: str = Field(max_length=255)
    new: dict[Short, Short | None] = Field(min_length=1, max_length=20)
    was: dict[Short, Short | None] = Field(min_length=1, max_length=20)
    restart: bool = False


@app.put("/api/database-settings")
def change_database_settings(body: DatabaseSettings, request: Request, me=Depends(admin)):
    def words(key, value):
        return "default" if value is None else f"{int(value) / 1024 ** 3:.4g} GB" if key == "memmaxsize" and value.isdigit() else value
    detail = f"{body.database}: " + ", ".join(
        f"{SETTING_NAMES.get(k, k)} from {words(k, body.was.get(k))} to {words(k, v)}" for k, v in body.new.items())
    entry = dict(action="change_database_settings", detail=detail[:4000], address=address(request))
    try:
        # At worst: turn maintenance on, stop, set, start, put everything back and start again
        now = ask_helper("change_settings", wait=900, database=body.database, new=body.new, was=body.was, restart=body.restart)
    except HTTPException as e:
        auth.note(a.entry(me["user_name"], outcome="failed", error=e.detail, **entry))
        raise
    auth.note(a.entry(me["user_name"], **entry))
    collector.note_state(body.database, now["state"], now["maintenance"])
    return now


@app.get("/api/query-log")
def query_log(_=Depends(viewer)):
    """For each database: is history collected, and does that work?"""
    out = []
    for d in (collector.latest or {}).get("databases") or []:
        if d["name"] != c.DATABASE:
            rule, state = queries.rules.get(d["name"]), queries.state.get(d["name"], {})
            out.append({"database": d["name"], "enabled": bool(rule and rule["enabled"]),
                        "minimum_ms": rule["minimum_ms"] if rule else h.DEFAULT_MINIMUM_MS,
                        "read_at": iso(state.get("read_at")),
                        "error": state.get("error") or (rule and rule["enabled"] and queries.store_error
                                                        and "Queries are read but cannot be stored: " + queries.store_error) or None, "reason": state.get("reason"),
                        "skipped": state.get("skipped", 0), "messages": state.get("messages", True)})
    return out


class QueryLogRule(Body):
    database: str = Field(max_length=255)
    enabled: bool
    minimum_ms: int = Field(ge=0, le=3600000)


@app.put("/api/query-log")
def change_query_log(body: QueryLogRule, request: Request, me=Depends(admin)):
    rule = queries.rules.get(body.database)
    if body.enabled:                          # also shows at once whether it works
        ask_helper("history", database=body.database, minimum_ms=body.minimum_ms)
    elif rule and rule["enabled"]:
        try:
            ask_helper("history_off", database=body.database)
        except HTTPException as e:
            # a stopped or deleted database has forgotten the log already
            if (e.headers or {}).get("X-Reason") not in ("stopped", "unknown"):
                raise
    detail = f"{body.database}: {'on, from ' + str(body.minimum_ms) + ' ms' if body.enabled else 'off'}"

    def work():
        store.save_query_log_rule(body.database, body.enabled, body.minimum_ms, me["user_name"], a.entry(
            me["user_name"], "change_query_log", detail=detail, address=address(request)))
        queries.load()
    saved(work)
    queries.state.pop(body.database, None)


STEPS = (60, 300, 900, 1800, 3600, 3 * 3600, 6 * 3600, 86400, 7 * 86400, 30 * 86400)
MOST_STEPS = 61


def moment(text, name):
    try:
        t = dt.datetime.fromisoformat(text)
        return t.astimezone(dt.timezone.utc).replace(tzinfo=None, microsecond=0) if t.tzinfo else None
    except (ValueError, OverflowError):
        raise HTTPException(400, f"The {name} of the period is not a valid time.") from None


def chosen_queries(database: str = "", user: str = "", session: int | None = None, search: str = "", outcome: str = "",
                   hours: int = 24, start: str = "", end: str = "", minimum_ms: int = 0,
                   host: str = "", application: str = ""):
    """The filters of the query history. The list and the numbers above it use the same ones."""
    if not (0 <= hours <= 87600 and 0 <= minimum_ms <= 86400000 and (session is None or 0 <= session < 2 ** 31)
            and outcome in ("", "finished", "stopped", "failed", "ended")):
        raise HTTPException(400, "Choose other limits.")
    if start or end:
        since, until = moment(start, "start"), moment(end, "end")
        if since is None or until is None or since >= until:
            raise HTTPException(400, "Choose a period that ends after it starts.")
    else:
        since, until = c.utcnow() - dt.timedelta(hours=hours) if hours else None, None
    return {"database": database[:255], "user": user.strip()[:255], "session": session, "search": search.strip()[:500],
            "outcome": outcome, "since": since, "until": until, "minimum_ms": minimum_ms,
            "host": host.strip()[:255], "application": application.strip()[:255]}


@app.get("/api/query-history")
def query_history(chosen=Depends(chosen_queries), slowest: bool = False, offset: int = 0, _=Depends(viewer)):
    if not 0 <= offset <= 100000:
        raise HTTPException(400, "Choose other limits.")
    try:
        rows = store.find_queries(slowest, offset, 51, **chosen)
    except Exception:
        log.exception("cannot read query history")
        raise HTTPException(503, "The query history is not reachable.") from None
    return {"more": len(rows) > 50, "queries": [{**r, "started": iso(r["started"])} for r in rows[:50]]}


@app.get("/api/query-history/numbers")
def query_numbers(chosen=Depends(chosen_queries), _=Depends(viewer)):
    """How many queries and sessions there were, over time."""
    try:
        end = chosen["until"] or c.utcnow()
        since = chosen["since"] or store.first_query(**chosen) or end - dt.timedelta(hours=1)
        length = max(60, (end - since).total_seconds())
        step = next((s for s in STEPS if length / s <= MOST_STEPS - 1), None) or STEPS[-1] * -(-length // (STEPS[-1] * (MOST_STEPS - 1)))
        midnight = dt.datetime(2000, 1, 3)    # a Monday, so that steps begin at whole hours, days or weeks
        start = midnight + dt.timedelta(seconds=(since - midnight).total_seconds() // step * step)
        queries, sessions, all_sessions = store.count_queries(start, int(step), **chosen)
    except Exception:
        log.exception("cannot count the query history")
        raise HTTPException(503, "The query history is not reachable.") from None
    count = int((end - start).total_seconds() // step) + 1
    out = {k: [0] * count for k in ("queries", "sessions", "stopped", "failed")}
    for n, outcome, number in queries:
        if 0 <= n < count:
            out["queries"][n] += number
            if outcome in ("stopped", "failed"):
                out[outcome][n] += number
    for n, number in sessions:
        if 0 <= n < count:
            out["sessions"][n] = number
    return {"start": iso(start), "step": int(step), **out,
            "totals": {"sessions": all_sessions, **{k: sum(out[k]) for k in ("queries", "stopped", "failed")}}}


# --- alerts (Viewer looks, Admin changes the rules) -----------------------------------------

@app.get("/api/alerts")
def past_alerts(_=Depends(viewer)):
    try:
        return [{k: iso(x[k]) if k.endswith("_at") else x[k] for k in ("metric", "database", "severity", "message", "raised_at", "cleared_at")}
                for x in store.past_alerts()]
    except Exception:
        log.exception("cannot read alerts")
        raise HTTPException(503, "The earlier alerts are not reachable.") from None


@app.get("/api/alert-rules")
def alert_rules(_=Depends(viewer)):
    return [{"metric": m, **{k: r[k] for k in ("name", "threshold", "severity", "enabled")}, "limits": al.LIMITS.get(m)}
            for m, r in alerts.rules.items()]


class AlertRule(Body):
    threshold: int
    enabled: bool


@app.put("/api/alert-rules/{metric}")
def change_alert_rule(metric: str, body: AlertRule, request: Request, me=Depends(admin)):
    rule, limits = alerts.rules.get(metric), al.LIMITS.get(metric)
    if rule is None:
        raise HTTPException(404, "There is no such rule.")
    if limits and not limits[0] <= body.threshold <= limits[1]:
        raise HTTPException(400, f"Choose a limit between {limits[0]} and {limits[1]}.")
    threshold = body.threshold if limits else 0
    detail = f"{rule['name']}: {'on' if body.enabled else 'off'}" + (f", limit {threshold}" if limits else "")

    def work():
        store.save_alert_rule(metric, threshold, body.enabled, a.entry(me["user_name"], "change_alert_rule", detail=detail,
                                                                       address=address(request)))
        alerts.load()
    saved(work)


# --- the page itself (no data in it) --------------------------------------------------------

@app.get("/")
def index():
    with open(os.path.join(HERE, "static", "index.html"), encoding="utf-8") as f:
        return HTMLResponse(f.read().replace("{{version}}", html.escape(VERSION)))


@app.get("/logo.svg")
def logo():
    return FileResponse(os.path.join(HERE, "static", "logo.svg"), media_type="image/svg+xml")


@app.get("/waves.svg")
def waves():
    return FileResponse(os.path.join(HERE, "static", "waves.svg"), media_type="image/svg+xml")


@app.get("/access.js")
def access_script():
    return FileResponse(os.path.join(HERE, "static", "access.js"), media_type="text/javascript")


@app.get("/app.js")
def script():
    return FileResponse(os.path.join(HERE, "static", "app.js"), media_type="text/javascript")


def main():
    if not ipaddress.ip_address(BIND).is_loopback and not (CERT and KEY):
        sys.exit("Refusing to open the portal to the network without HTTPS. Set WEBADMIN_TLS_CERT and WEBADMIN_TLS_KEY.")
    uvicorn.run(app, host=BIND, port=PORT, ssl_certfile=CERT, ssl_keyfile=KEY, access_log=False,
                proxy_headers=False, server_header=False)


if __name__ == "__main__":
    main()
