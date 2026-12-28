"""Where the data of a study comes from, and what stands there now (rules REC-8 and REC-9).

Three ways: through dth; a file inside the data lake of dth, which counts as its table; any other local file. dth says up to which day a table has data
and which version it is; for a local file the checksum takes the place of the version. No old file name is ever mapped to a table.
"""

from __future__ import annotations

import glob
import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from . import config
from .recheck_rules import LAKE_FILE, LOCAL_FILE, THROUGH_DTH, stated_day

DATA_SUFFIXES = (".parquet", ".pq", ".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".feather", ".arrow", ".ipc", ".xlsx", ".xls", ".npy", ".npz", ".pkl", ".pickle",
                 ".h5", ".hdf5", ".db", ".sqlite", ".sqlite3", ".duckdb", ".dta", ".sav", ".xml", ".txt")
PACKED = (".gz", ".zst", ".bz2", ".xz", ".zip")
_TABLE_ID = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)+")


def is_data_file(path: str) -> bool:
    name = path.lower()
    for ending in PACKED:
        if name.endswith(ending):
            return True
    return name.endswith(DATA_SUFFIXES)


def lake_data() -> str:
    return os.path.realpath(config.dth_home() / "data")


def table_of(path: str, lake: Optional[str] = None) -> Optional[Tuple[str, Optional[str], str]]:
    """(table, market, path inside the lake) of a file or folder in `<lake>/data/<domain>/<table>/[<column>=<value>/]`, else None."""
    lake, real = lake or lake_data(), os.path.realpath(path)
    if not real.startswith(lake + os.sep):
        return None
    parts = Path(real).relative_to(lake).parts
    plain = []
    for part in parts:
        if "=" in part or glob.has_magic(part) or is_data_file(part):
            break
        plain.append(part)
    if len(plain) < 2:                       # a domain is no table
        return None
    market = next((p.split("=", 1)[1] for p in parts if p.startswith("market=")), None)
    return plain[-1], market, os.path.join("data", *parts)


def files_at(path: str) -> List[str]:
    """The files that a path names: itself, those of a folder, or those of a pattern."""
    if os.path.isfile(path):
        return [path]
    if os.path.isdir(path):
        return sorted(str(p) for p in Path(path).rglob("*") if p.is_file())
    return sorted(p for p in glob.glob(path, recursive=True) if os.path.isfile(p)) if glob.has_magic(path) else []


def checksum(path: str) -> Optional[str]:
    """SHA-256 of the content of a file, or of the names and contents of all files of a folder or pattern. None when there is nothing."""
    files = files_at(path)
    if not files:
        return None
    whole = hashlib.sha256()
    for file in files:
        one = whole if files == [path] else hashlib.sha256()
        with open(file, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                one.update(block)
        if one is not whole:
            whole.update(f"{os.path.relpath(file, os.path.dirname(path))}\0{one.hexdigest()}\n".encode())
    return whole.hexdigest()


def code_checksum(study_dir: str) -> Optional[str]:
    """One checksum over every file of the folder `code/` of a study: names and contents (REC-1, REC-3)."""
    code = os.path.join(study_dir, "code")
    whole, found = hashlib.sha256(), False
    for file in files_at(code) if os.path.isdir(code) else []:
        name = os.path.relpath(file, code)
        if "__pycache__" in name.split(os.sep) or name.endswith(".pyc") or name.endswith(".DS_Store"):
            continue
        with open(file, "rb") as f:
            whole.update(f"{name}\0{hashlib.sha256(f.read()).hexdigest()}\n".encode())
        found = True
    return whole.hexdigest() if found else None


# ------------------------------------------------------------------------------------------------ reads
def read_of(way: str, table: Optional[str] = None, market: Optional[str] = None, path: Optional[str] = None) -> Dict[str, Any]:
    return {"way": way, "table": table, "market": market, "path": path}


def unique(reads: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each read once. All markets of a table hold each single one, and a table read through dth is not named as a file of the lake too."""
    reads, out = list(reads), []
    through = {r["table"] for r in reads if r["way"] == THROUGH_DTH}
    whole = {(r["way"], r["table"]) for r in reads if r["way"] == THROUGH_DTH and r["market"] is None}
    for r in reads:
        if (r["way"] == LAKE_FILE and r["table"] in through) or (r["way"] == THROUGH_DTH and r["market"] is not None and (r["way"], r["table"]) in whole):
            continue
        if r not in out:
            out.append(r)
    return out


def declared(names: Iterable[str], root: str, known_tables: Iterable[str]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The `dataset_dependencies` of a study as reads, and the entries that name neither a table nor a file."""
    reads, unclear, known, lake = [], [], set(known_tables), lake_data()
    for name in names:
        text = str(name).strip()
        if text in known or _TABLE_ID.fullmatch(text):
            reads.append(read_of(THROUGH_DTH, table=text))
        elif not re.search(r"\s|://", text) and ("/" in text or is_data_file(text)):
            full = os.path.normpath(os.path.join(root, os.path.expanduser(text)))
            place = table_of(full, lake)
            reads.append(read_of(LAKE_FILE, place[0], place[1], place[2]) if place else read_of(LOCAL_FILE, path=shown(full, root)))
        else:
            unclear.append(text)
    return unique(reads), unclear


def shown(path: str, root: str) -> str:
    """Inside the repository a path is written from there, so it stays true when the folder moves."""
    return os.path.relpath(path, root) if path == root or path.startswith(root.rstrip(os.sep) + os.sep) else path


def tables_in_lake() -> List[str]:
    """Tables with at least one file, by their folders: for a dth that gives no data dates."""
    return sorted({place[0] for f in glob.iglob(os.path.join(lake_data(), "**", "*.parquet"), recursive=True) if (place := table_of(f))})


class Look(NamedTuple):
    sources: List[Dict[str, Any]]
    missing: List[Dict[str, Any]]


def look(reads: List[Dict[str, Any]], root: str, dates: Optional[List[Dict[str, Any]]]) -> Look:
    """What stands at each read now. `dates` is the answer of `dth dates`, None when there is none (then versions are unknown)."""
    sources, missing = [], []
    in_lake = None
    for r in reads:
        if r["way"] == LOCAL_FILE:
            sha = checksum(os.path.join(root, r["path"]))
            (sources if sha else missing).append({**r, "data_to": None, "collected_at": None, "version": None, "sha256": sha})
            continue
        file = os.path.join(os.path.dirname(lake_data()), r["path"]) if r["path"] else None
        if file and not files_at(file):
            missing.append(dict(r))
            continue
        rows = [d for d in dates or [] if d["table"] == r["table"] and (r["market"] is None or d["market"] in (r["market"], None))]
        for d in rows:
            sources.append({**r, "market": d["market"], "data_to": d["data_to"], "collected_at": d["collected_at"], "version": d["version"],
                            "sha256": checksum(file) if file and d["version"] is None else None})
        if rows:
            continue
        if in_lake is None:
            in_lake = set(tables_in_lake())
        if file or r["table"] in in_lake:
            sources.append({**r, "data_to": None, "collected_at": None, "version": None, "sha256": checksum(file) if file else None})
        else:
            missing.append(dict(r))
    return Look(sources, missing)


def label(source: Dict[str, Any]) -> str:
    """The name of a source in a sentence."""
    if source["way"] == LOCAL_FILE:
        return source["path"]
    name = source["table"] + (f" ({source['market']})" if source.get("market") else "")
    return f"{name}, file {source['path']}" if source["way"] == LAKE_FILE else name


def measured(answer: Dict[str, Any], root: str, dates: Optional[List[Dict[str, Any]]], data_to: Any = None, original=lambda path: path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The sources of a run that ended, from the answer of its tracker: checksums of the moment of reading, versions of the moment before the run.

    -> (reads, sources). `original` gives the real place of a path that was seen in a copy of the study.
    """
    known = {d["table"] for d in dates or []} | set(tables_in_lake() if answer["words"] else ())
    reads, sources = [], []
    for r in unique([*answer["reads"], *(read_of(THROUGH_DTH, w) for w in answer["words"] if w in known)]):
        if r["way"] != LOCAL_FILE:
            reads.append(r)
            found = look([r], root, dates)
            sources += found.sources + [{**m, "data_to": None, "collected_at": None, "version": None, "sha256": None} for m in found.missing]
            continue
        path = shown(original(r["path"]), root)
        reads.append(read_of(LOCAL_FILE, path=path))
        sources.append({**reads[-1], "data_to": stated_day(data_to, path), "collected_at": None, "version": None, "sha256": answer["sums"].get(r["path"])})
    return reads, sources
