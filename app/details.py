"""What the page About shows: versions of the portal, MonetDB and the server, and some facts about each database."""
import concurrent.futures
import importlib.metadata
import logging
import platform
import re
import subprocess

import collector as c
import helper_client
import store

log = logging.getLogger("webadmin.details")

REPOSITORY = "https://github.com/XtreamData/monetdb-web-admin"
PROGRAMS = {"server": "mserver5", "daemon": "monetdbd"}


def printed(program):
    """What the installed program says about itself. It starts nothing."""
    try:
        return subprocess.run([program, "--version"], capture_output=True, text=True, timeout=10, cwd="/").stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def installed():
    server, daemon = (printed(p) for p in PROGRAMS.values())
    first = server.splitlines()[0] if server else ""
    version, own = re.search(r"\d+\.\d+\.\d+(?: \([^)]*\))?", first), re.search(r"\d+\.\d+\.\d+(?: \([^)]*\))?", daemon)
    kind = re.search(r"\((\d+-bit[^)]*)\)", first)
    return {"version": version and version[0], "daemon": own and own[0], "kind": kind and kind[1],
            "libraries": [f"{name} {text.split()[0]}" for name, text in re.findall(r"^  (lib\w+|openssl): (\S.*)$", server, re.M | re.I)]}


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def computer():
    system = re.search(r'^PRETTY_NAME="?([^"\n]+)', read("/etc/os-release"), re.M)
    processor = re.search(r"^model name\s*:\s*(.+)$", read("/proc/cpuinfo"), re.M)
    up = read("/proc/uptime").split()
    return {"system": system and system[1], "kernel": platform.release(), "machine": platform.machine(), "processor": processor and processor[1].strip(),
            "cores": c.CORES, "up_seconds": int(float(up[0])) if up else None}


def package(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def full(version, release):
    return version + (f" ({release})" if release else "") if version else None


def database(d, number):
    """One line of the table. What cannot be read stays empty, with the reason."""
    out = {k: d.get(k) for k in ("name", "state", "maintenance", "uptime", "starts", "crashes")}
    try:
        if d["name"] == c.DATABASE:
            out["version"] = store.monetdb_version()
        else:
            found = helper_client.ask("about", wait=15, database=d["name"])
            own = found["environment"]
            out.update(version=full(own.get("monet_version"), own.get("monet_release")), revision=own.get("revision"), counts=found["counts"],
                       **{k: int(own[name]) if own.get(name, "").isdigit() else None for k, name in
                          (("memory", "gdk_mem_maxsize"), ("clients", "max_clients"), ("threads", "gdk_nr_threads"))})
    except helper_client.HelperError as e:
        out["problem"] = str(e)
    except Exception as e:
        log.warning("cannot read about %s: %s", d["name"], e)
        out["problem"] = "This database did not answer."
    try:
        out["size"] = store.last_size(number) if number is not None else None
    except Exception:
        out["size"] = None
    return out


def everything(version, latest, db_ids):
    found = (latest or {}).get("databases") or []
    with concurrent.futures.ThreadPoolExecutor(4) as pool:                   # one slow database does not hold up the others for long
        databases = list(pool.map(lambda d: database(d, db_ids.get(d["name"])), found))
    try:
        schema = store.schema_version()
    except Exception:
        schema = None
    host = (latest or {}).get("host") or {}
    return {"portal": {"version": version, "schema": schema, "repository": REPOSITORY, "python": platform.python_version(),
                       "parts": {name: package(name) for name in ("fastapi", "uvicorn", "pymonetdb")}},
            "monetdb": installed(), "server": {**computer(), "name": c.SERVER_NAME, "memory": host.get("memory_total"), "disk": host.get("disk_total")},
            "databases": databases}
