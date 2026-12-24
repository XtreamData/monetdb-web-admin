"""MonetDB Web Admin, first slice: a read-only view of one server.

Listens on this machine only. Run with: python server.py
"""
import contextlib
import datetime as dt
import logging
import os

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

import collector as c

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
HERE = os.path.dirname(os.path.abspath(__file__))
RANGES = {"1h": (3600, 15), "24h": (86400, 300), "7d": (7 * 86400, 1800)}   # length, bucket
collector = c.Collector()


@contextlib.asynccontextmanager
async def lifespan(_):
    collector.start()
    yield
    collector.stop()


app = FastAPI(title="MonetDB Web Admin", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Only answer when addressed as this machine, so another website cannot reach in through the browser
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.middleware("http")
async def headers(request, call_next):
    r = await call_next(request)
    r.headers["Content-Security-Policy"] = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline';"
                                            " connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Cache-Control"] = "no-store"
    return r


def iso(t):
    return t.isoformat() + "Z" if t else None


@app.get("/api/now")
def now():
    r = collector.latest
    if r is None:
        raise HTTPException(503, "The first reading is not ready yet.")
    with collector.lock:
        waiting = len(collector.waiting)
    return {"server": c.SERVER_NAME, "cores": c.CORES, "dbfarm": c.DBFARM, "at": iso(r["at"]),
            "host": r["host"], "databases": r["databases"],
            "status_error": collector.status_error,
            "store": {"error": collector.store_error, "last": iso(collector.last_stored), "waiting": waiting}}


@app.get("/api/history")
def history(range: str = "1h"):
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
    except Exception:
        logging.getLogger("webadmin").exception("cannot read history")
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


@app.get("/")
def index():
    return FileResponse(os.path.join(HERE, "static", "index.html"))


@app.get("/app.js")
def script():
    return FileResponse(os.path.join(HERE, "static", "app.js"), media_type="text/javascript")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("WEBADMIN_PORT", "8090")), access_log=False)
