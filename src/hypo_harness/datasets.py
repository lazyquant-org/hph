"""The bridge to dth: hypo-harness never stores or copies market data, it asks `dth`.

Order of attempts for every call: the `dth` Python package if it is importable in this environment (in-process, warm in the daemon), else the `dth`
executable (`dth api <endpoint> '<json>'`, itself fast through its own daemon). An installation that still has the older name (the package
`data_harness`, the command `dh`) is used when there is no newer one. Answers are cached for a short time, so the dashboard and repeated CLI calls do not
ask twice. When nothing is available the functions answer `{"ok": False, "error": ...}`; they never raise.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from typing import Any

from . import config

CACHE_SECS = 60.0
CALL_TIMEOUT = 120
_CACHE: dict[str, tuple[float, dict]] = {}


def dth_executable() -> str | None:
    """DTH_BIN, the older DH_BIN, then `dth` and the older `dh` on PATH. A variable that names nothing runnable means: there is none."""
    for name in ("DTH_BIN", "DH_BIN"):
        explicit = os.environ.get(name, "").strip()
        if explicit:
            return explicit if os.access(explicit, os.X_OK) else None
    environments = (os.path.dirname(sys.executable), str(config.repo_root() / ".venv" / "bin"))      # `make install` puts dth into the one that runs a study
    return shutil.which("dth") or shutil.which("dh") or next((f for f in (os.path.join(e, "dth") for e in environments) if os.access(f, os.X_OK)), None)


def _in_process():
    import importlib

    for name in ("dth", "data_harness"):
        try:
            return importlib.import_module(f"{name}.api")
        except Exception:
            continue
    return None


def lake_info() -> dict[str, Any]:
    """Is dth reachable, and is there a lake? Reads the directory only: nothing is loaded."""
    home = config.dth_home()
    data = home / "data"
    tables = 0
    try:
        tables = sum(1 for d in data.iterdir() if d.is_dir()) if data.is_dir() else 0
    except OSError:
        pass
    exe, package = dth_executable(), _in_process() is not None
    return {"command": exe, "python_package": package, "home": str(home), "lake": data.is_dir() and tables > 0,
            "table_dirs": tables, "dashboard": config.dth_url(), "available": bool(exe or package)}


def call(endpoint: str, params: dict | None = None, *, cache: bool = True) -> dict:
    """-> {"ok": True, "data": ...} or {"ok": False, "error": ...} exactly as `dth api` answers."""
    params = params or {}
    key = endpoint + "\0" + json.dumps(params, sort_keys=True)
    hit = _CACHE.get(key)
    if cache and hit and time.monotonic() - hit[0] < CACHE_SECS:
        return hit[1]
    result = _call_uncached(endpoint, params)
    if cache and result.get("ok"):
        _CACHE[key] = (time.monotonic(), result)
        if len(_CACHE) > 256:
            _CACHE.pop(next(iter(_CACHE)))
    return result


def clear_cache() -> None:
    _CACHE.clear()


def _call_uncached(endpoint: str, params: dict) -> dict:
    api = _in_process()
    if api is not None:
        try:
            return api.call(endpoint, params, actions=False)
        except Exception as exc:
            return {"ok": False, "error": f"dth: {type(exc).__name__}: {str(exc)[:300]}"}
    exe = dth_executable()
    if exe is None:
        return {"ok": False, "error": "dth is not available: install it (https://github.com/lazyquant-org/dth, the `dth` command); hypo-harness never keeps market data of its own"}
    try:
        proc = subprocess.run([exe, "api", endpoint, json.dumps(params)], capture_output=True, text=True, timeout=CALL_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"dth call failed: {type(exc).__name__}: {exc}"}
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        return {"ok": False, "error": f"dth answered something that is not JSON (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:300].strip()}"}
    return out if isinstance(out, dict) else {"ok": False, "error": "unexpected dth answer"}


# ------------------------------------------------------------------------------------------------ data dates and updates, for `hph recheck`
DATE_FIELDS = ("table", "market", "data_to", "collected_at", "version", "rows", "source")
UPDATE_EXITS = {2: "dth did not accept the request", 3: "another update of dth is running"}


def dates() -> dict:
    """The data date contract of dth, for every table and market: `dth dates --json`. Never cached: the answer is compared with an earlier one."""
    exe = dth_executable()
    if exe is None:
        return {"ok": False, "error": "dth is not available, so the data dates are unknown"}
    try:
        proc = subprocess.run([exe, "dates", "--json"], capture_output=True, text=True, timeout=CALL_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"dth dates failed: {type(exc).__name__}: {exc}"}
    try:
        rows = json.loads(proc.stdout) if proc.returncode == 0 else None
    except ValueError:
        rows = None
    if not isinstance(rows, list) or not all(isinstance(r, dict) and r.get("table") for r in rows):
        return {"ok": False, "error": f"this dth gives no data dates (exit {proc.returncode}); a newer one has `dth dates`"}
    return {"ok": True, "data": [{k: r.get(k) for k in DATE_FIELDS} for r in rows]}


def update(tables: list[str]) -> dict:
    """`dth update` of these tables. The one call of hph that makes dth load data, and only when a person asks with --update."""
    exe = dth_executable()
    if exe is None:
        return {"ok": False, "error": "dth is not available, so nothing can be updated"}
    try:
        proc = subprocess.run([exe, "update", *tables], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, stdin=subprocess.DEVNULL)
    except OSError as exc:
        return {"ok": False, "error": f"dth update failed: {exc}"}
    if proc.returncode:
        last = next((line.strip() for line in reversed(proc.stdout.splitlines()) if line.strip()), "no message")
        return {"ok": False, "error": f"{UPDATE_EXITS.get(proc.returncode, 'dth update failed')} (exit {proc.returncode}): {last[:300]}"}
    clear_cache()
    return {"ok": True, "data": {"tables": tables}}


# ------------------------------------------------------------------------------------------------ the two operations the harness offers
def list_tables(domain: str | None = None) -> dict:
    """Tables of the lake with coverage (id, title, domain, freq, rows, from, to, sources, ...)."""
    res = call("tables", {"domain": domain} if domain else {})
    if res.get("ok"):
        res = {"ok": True, "data": [{k: t.get(k) for k in ("id", "title", "domain", "freq", "rows", "from", "to", "symbols", "mb", "columns", "stale", "age_days")}
                                    for t in res["data"]]}
    return res


def preview(table: str, market: str | None = None, limit: int = 20) -> dict:
    """The first rows of one table: {"table", "total", "columns", "rows"}."""
    if not isinstance(table, str) or not table.replace("_", "").isalnum():
        return {"ok": False, "error": f"invalid table id {table!r}"}
    limit = max(1, min(int(limit), 1000))
    params: dict[str, Any] = {"table": table, "limit": limit}
    if market:
        params["market"] = market
    res = call("rows", params)
    if res.get("ok"):
        d = res["data"]
        res = {"ok": True, "data": {"table": d.get("table", table), "total": d.get("total"), "returned": d.get("returned"),
                                    "columns": d.get("columns", []), "rows": d.get("rows", [])}}
    return res
