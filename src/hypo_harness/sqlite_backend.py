"""Everything that only SQLite knows: the file, pragmas, sqlite-vec (`vec0` KNN with an exact NumPy fallback), FTS5, and the upgrade of an older file.

`postgres_backend` has the same functions. Both are called by `db` only.
"""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.dialects.sqlite import insert  # noqa: F401  (part of the interface)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool, QueuePool, StaticPool

from . import __version__, config, schema
from .embeddings import blob_to_vector, cosine_similarity, vector_to_blob

NAME = "sqlite"
BUSY_SECS = 30
VEC_MAX_K = 4096          # sqlite-vec answers no KNN query with more

_OWN_DDL = {
    "hypothesis_embeddings": ["""
        CREATE TABLE IF NOT EXISTS hypothesis_embeddings (
            hypothesis_id INTEGER PRIMARY KEY REFERENCES hypotheses(id) ON DELETE CASCADE,
            model_name TEXT NOT NULL,
            vector BLOB NOT NULL,
            dimensions INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )"""],
    "hypotheses_fts": ["""
        CREATE VIRTUAL TABLE IF NOT EXISTS hypotheses_fts USING fts5(
            title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain, content='hypotheses', content_rowid='id'
        )""",
        "INSERT INTO hypotheses_fts(hypotheses_fts) VALUES ('rebuild')"],       # a file older than its index: fill it from the rows
    "hypotheses_ai": ["""
        CREATE TRIGGER IF NOT EXISTS hypotheses_ai AFTER INSERT ON hypotheses BEGIN
            INSERT INTO hypotheses_fts(rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
            VALUES (new.id, new.title, new.statement, new.null_hypothesis, new.alt_hypothesis, new.summary_findings, new.domain);
        END"""],
    "hypotheses_ad": ["""
        CREATE TRIGGER IF NOT EXISTS hypotheses_ad AFTER DELETE ON hypotheses BEGIN
            INSERT INTO hypotheses_fts(hypotheses_fts, rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
            VALUES ('delete', old.id, old.title, old.statement, old.null_hypothesis, old.alt_hypothesis, old.summary_findings, old.domain);
        END"""],
    "hypotheses_au": ["""
        CREATE TRIGGER IF NOT EXISTS hypotheses_au AFTER UPDATE ON hypotheses BEGIN
            INSERT INTO hypotheses_fts(hypotheses_fts, rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
            VALUES ('delete', old.id, old.title, old.statement, old.null_hypothesis, old.alt_hypothesis, old.summary_findings, old.domain);
            INSERT INTO hypotheses_fts(rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
            VALUES (new.id, new.title, new.statement, new.null_hypothesis, new.alt_hypothesis, new.summary_findings, new.domain);
        END"""],
}
REQUIRED = [*(t.name for t in schema.metadata.sorted_tables), *_OWN_DDL]


# ------------------------------------------------------------------------------------------------ connections
def make_engine(target: str, pooled: bool):
    def connect():
        raw = sqlite3.connect(target, timeout=BUSY_SECS, isolation_level=None, check_same_thread=False)     # transactions are opened by `_begin` alone
        raw.execute("PRAGMA foreign_keys = ON")
        return raw

    pool = {"poolclass": StaticPool} if target == ":memory:" else {"poolclass": QueuePool, "pool_size": 1} if pooled else {"poolclass": NullPool}
    engine = create_engine("sqlite://", creator=connect, hide_parameters=True, **pool)

    @event.listens_for(engine, "connect")
    def _load_vec(raw, record):
        record.info["vec"] = load_vec(raw)

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE" if conn.get_execution_options().get("hph_write") else "BEGIN")

    return engine


def load_vec(raw) -> bool:
    try:
        import sqlite_vec

        raw.enable_load_extension(True)
        try:
            sqlite_vec.load(raw)
        finally:
            raw.enable_load_extension(False)
        return True
    except Exception:
        return False


def _has_vec(conn) -> bool:
    return bool(conn.connection.info.get("vec"))


def identity(target: str) -> Any:
    """Changes when the file is another one than before (removed, replaced); None when it is not there."""
    if target == ":memory:":
        return target
    try:
        st = os.stat(target)
        return st.st_dev, st.st_ino
    except OSError:
        return None


# ------------------------------------------------------------------------------------------------ whose file is it, and is it complete (DB-2, DB-5, HPH-R1)
def create_private_file(target: str) -> None:
    """A new file gets 0600 and each folder made for it 0700, before SQLite writes a byte into it. What exists is left as it is."""
    path = Path(target).absolute()
    for folder in reversed([p for p in path.parents if not p.exists()]):
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            pass
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass


def objects(raw) -> dict[str, str]:
    """name -> type of everything in the file, without SQLite's own tables."""
    return {n: t for n, t in raw.execute("SELECT name, type FROM sqlite_master WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\'").fetchall()}


def _columns(raw, table: str) -> set[str]:
    return {r[1] for r in raw.execute(f"PRAGMA table_info({table})").fetchall()}


def check_owner(raw, target: str) -> dict[str, str]:
    """The objects of the file when it is empty or one of hph, else an error (DB-5).

    A file of hph is known by its table `hypotheses` with the columns that make a hypothesis; the name alone is not enough, another tool may use it too.
    `sessions` alone is a file whose first creation by an older version was cut off after its first table.
    """
    try:
        found = objects(raw)
    except sqlite3.DatabaseError as exc:
        if "not a database" in str(exc):
            raise config.ConfigError(f"{target} is not a SQLite database: hph leaves it as it is") from None
        raise
    tables = {n for n, t in found.items() if t in ("table", "view")}
    if not tables:
        return found
    if "hypotheses" in tables and schema.HYPOTHESES_SIGNATURE <= _columns(raw, "hypotheses"):
        return found
    if tables == {"sessions"} and _columns(raw, "sessions") == schema.SESSIONS_SIGNATURE:
        return found
    raise config.ConfigError(f"{target} holds the tables of another program ({', '.join(sorted(tables)[:3])}), not those of hph: nothing was changed. "
                             "Name another file with SQLITE_PATH, or a folder with DATABASE_DIR")


class SqliteFile:
    """The steps of an upgrade, each one thing that happens at once to the outside. Tests play a crash between any two of them."""

    def __init__(self, target: str):
        self.target = target
        self.raw = sqlite3.connect(target, timeout=BUSY_SECS, isolation_level=None)

    def lock(self) -> list[str]:
        """Takes the write lock, then looks: who waited for another upgrade sees that nothing is missing any more."""
        self.raw.execute("BEGIN IMMEDIATE")
        found = check_owner(self.raw, self.target)
        return [name for name in REQUIRED if name not in found]

    def holds_rows(self) -> bool:
        return bool(objects(self.raw))

    def copy(self) -> str:
        """The whole file as it is under our lock, beside it and under a name that says it is not finished."""
        partial = f"{self.target}.before-{__version__}.partial"
        Path(partial).unlink(missing_ok=True)                    # of a run that died: only the holder of the lock writes this name
        os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        source, copy = sqlite3.connect(self.target, timeout=BUSY_SECS), sqlite3.connect(partial)
        try:
            source.backup(copy)
        finally:
            source.close()
            copy.close()
        with open(partial, "rb") as f:
            os.fsync(f.fileno())
        return partial

    def publish(self, partial: str) -> str:
        """Gives the copy its name. An earlier copy keeps its own."""
        base = partial.removesuffix(".partial")
        name, n = base, 1
        while os.path.exists(name):
            n += 1
            name = f"{base}.{n}"
        os.rename(partial, name)
        return name

    def change(self, missing: list[str]) -> None:
        from sqlalchemy.dialects import sqlite
        from sqlalchemy.schema import CreateIndex, CreateTable

        dialect = sqlite.dialect()
        for table in schema.metadata.sorted_tables:
            if table.name in missing:
                self.raw.execute(str(CreateTable(table).compile(dialect=dialect)))
                for index in table.indexes:
                    self.raw.execute(str(CreateIndex(index).compile(dialect=dialect)))
        for name, statements in _OWN_DDL.items():
            if name in missing:
                for sql in statements:
                    self.raw.execute(sql)

    def commit(self) -> None:
        self.raw.execute("COMMIT")

    def close(self) -> None:
        self.raw.close()             # ends an open transaction without a change


def upgrade(file: SqliteFile) -> str | None:
    """Adds what a file of an older version lacks, in one transaction, after a copy of the file lies beside it (HPH-R1). -> the copy, if one was needed."""
    try:
        missing, copy = file.lock(), None
        if not missing:
            return None
        if file.holds_rows():
            copy = file.publish(file.copy())
        file.change(missing)
        file.commit()
        return copy
    finally:
        file.close()


def prepare(engine, target: str) -> str | None:
    """Makes the file usable by this version; -> a line to tell the user, if any."""
    if target == ":memory:":
        with engine.connect() as conn:
            if not set(REQUIRED) <= set(objects(conn.connection)):
                memory = SqliteFile.__new__(SqliteFile)
                memory.target, memory.raw = target, conn.connection
                memory.change(REQUIRED)
        return None
    create_private_file(target)
    raw = sqlite3.connect(target, timeout=BUSY_SECS)
    try:
        found = check_owner(raw, target)
    finally:
        raw.close()
    if all(name in found for name in REQUIRED):
        return None
    copy = upgrade(SqliteFile(target))
    return f"the database was extended for hph {__version__}; as it was before: {copy}" if copy else None


def describe(engine, target: str) -> dict[str, Any]:
    return {}


# ------------------------------------------------------------------------------------------------ vectors
def vector_engine(conn) -> dict[str, Any]:
    if _has_vec(conn):
        return {"engine": "sqlite-vec", "version": conn.execute(text("SELECT vec_version()")).scalar(), "available": True}
    return {"engine": "numpy", "version": None, "available": False, "note": "sqlite-vec could not be loaded: exact NumPy cosine is used"}


def _vec_dim(conn) -> int | None:
    sql = conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name = 'hypothesis_vec'").scalar()
    m = re.search(r"float\[(\d+)\]", sql) if sql else None
    return int(m.group(1)) if m else None


def _ensure_vec_table(conn, dim: int) -> None:
    if _vec_dim(conn) == dim:
        return
    conn.execute(text("DROP TABLE IF EXISTS hypothesis_vec"))
    conn.execute(text(f"CREATE VIRTUAL TABLE hypothesis_vec USING vec0(hypothesis_id integer primary key, embedding float[{int(dim)}] distance_metric=cosine)"))


def store_vector(conn, hypothesis_id: int, model_id: str, vec, now: str) -> None:
    blob, dim = vector_to_blob(vec), len(vec)
    conn.execute(text("INSERT OR REPLACE INTO hypothesis_embeddings (hypothesis_id, model_name, vector, dimensions, updated_at) VALUES (:id, :model, :vec, :dim, :now)"),
                 {"id": hypothesis_id, "model": model_id, "vec": blob, "dim": dim, "now": now})
    if _has_vec(conn):
        _ensure_vec_table(conn, dim)
        conn.execute(text("DELETE FROM hypothesis_vec WHERE hypothesis_id = :id"), {"id": hypothesis_id})
        conn.execute(text("INSERT INTO hypothesis_vec(hypothesis_id, embedding) VALUES (:id, :vec)"), {"id": hypothesis_id, "vec": blob})


def rebuild_index(conn, model_id: str) -> None:
    """Make hypothesis_vec mirror hypothesis_embeddings (covers a file written while sqlite-vec was unavailable)."""
    if not _has_vec(conn):
        return
    stored = conn.execute(text("SELECT hypothesis_id, vector, dimensions FROM hypothesis_embeddings WHERE model_name = :model"), {"model": model_id}).all()
    if not stored:
        return
    dim = stored[0].dimensions
    _ensure_vec_table(conn, dim)
    have = set(conn.execute(text("SELECT hypothesis_id FROM hypothesis_vec")).scalars())
    for r in stored:
        if r.hypothesis_id not in have and r.dimensions == dim:
            conn.execute(text("INSERT INTO hypothesis_vec(hypothesis_id, embedding) VALUES (:id, :vec)"), {"id": r.hypothesis_id, "vec": r.vector})


def _ids(ids) -> str:
    return ",".join(str(int(i)) for i in ids)


def vector_hits(conn, qvec, model_id: str, k: int, where: str, params: dict[str, Any]) -> list[tuple[int, float]]:
    """[(hypothesis_id, cosine)] best first, vectors of the active model only. `where` filters the table h (hypotheses)."""
    allowed = set(conn.execute(text(f"SELECT h.id FROM hypotheses h WHERE 1=1{where}"), params).scalars()) if where else None
    if _has_vec(conn) and _vec_dim(conn) == len(qvec):
        k_eff = k if allowed is None else max(1, conn.exec_driver_sql("SELECT COUNT(*) FROM hypothesis_vec").scalar())
        if k_eff <= VEC_MAX_K:
            found = conn.exec_driver_sql("SELECT hypothesis_id, distance FROM hypothesis_vec WHERE embedding MATCH ? AND k = ?", (vector_to_blob(qvec), k_eff)).all()
            model_ok = set(conn.exec_driver_sql(f"SELECT hypothesis_id FROM hypothesis_embeddings WHERE model_name = ? AND hypothesis_id IN ({_ids(i for i, _ in found)})", (model_id,)).scalars())
            return [(hid, 1.0 - float(d)) for hid, d in found if hid in model_ok and (allowed is None or hid in allowed)][:k]
    rows = conn.execute(text("SELECT hypothesis_id, vector FROM hypothesis_embeddings WHERE model_name = :model AND dimensions = :dim"),
                        {"model": model_id, "dim": len(qvec)}).all()
    rows = [r for r in rows if allowed is None or r.hypothesis_id in allowed]
    if not rows:
        return []
    import numpy as np

    sims = cosine_similarity(qvec, np.vstack([blob_to_vector(r.vector) for r in rows]))
    order = np.argsort(-sims)[:k]
    return [(rows[i].hypothesis_id, float(sims[i])) for i in order]


def cosines(conn, ids: list[int], qvec, model_id: str) -> dict[int, float]:
    if not ids:
        return {}
    rows = conn.execute(text(f"SELECT hypothesis_id, vector FROM hypothesis_embeddings WHERE model_name = :model AND dimensions = :dim AND hypothesis_id IN ({_ids(ids)})"),
                        {"model": model_id, "dim": len(qvec)}).all()
    return {r.hypothesis_id: float(cosine_similarity(qvec, blob_to_vector(r.vector)[None, :])[0]) for r in rows}


# ------------------------------------------------------------------------------------------------ full text
def _keyword_query(words: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9]{3,}", words)
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(t.lower() for t in tokens))


def keyword_hits(conn, words: str, k: int, where: str, params: dict[str, Any]) -> list[int]:
    """What FTS5 cannot read gives no hits; the vectors still answer."""
    match = _keyword_query(words)
    if not match:
        return []
    try:
        return list(conn.execute(text(f"""SELECT h.id FROM hypotheses_fts JOIN hypotheses h ON h.id = hypotheses_fts.rowid
                                          WHERE hypotheses_fts MATCH :match{where} ORDER BY bm25(hypotheses_fts) LIMIT :k"""), {**params, "match": match, "k": k}).scalars())
    except DBAPIError:
        return []


# ------------------------------------------------------------------------------------------------ one run per hypothesis at a time (REC-7)
class RunLock:
    """One byte per hypothesis in a file beside the database. The system frees it when the process ends, however it ends.

    The system also frees every lock of a process on a file when that process closes the file once: never open two of these in one process at a time.
    """

    def __init__(self, engine, target: str, hypothesis_id: int):
        self.path, self.offset, self.fd = f"{os.path.realpath(target)}.recheck.lock", int(hypothesis_id), None

    def acquire(self) -> bool:
        import fcntl

        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, self.offset)
        except OSError:
            os.close(fd)
            return False
        self.fd = fd
        return True

    def release(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
