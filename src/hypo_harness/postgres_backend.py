"""Everything that only PostgreSQL knows: the schema of hph in the shared database, pgvector (`<=>`, HNSW) and `to_tsvector`.

`sqlite_backend` has the same functions. Both are called by `db` only.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.dialects.postgresql import insert  # noqa: F401  (part of the interface)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool, QueuePool

from . import config, schema
from .embeddings import vector_literal

NAME = "postgres"
SCHEMA = "hph"                  # DB-3: each tool has its own
OLDER_SCHEMA = "public"         # where version 3.0 and before put the tables; used where they are
DEFAULT_DIM = 384
UPGRADE_LOCK, RUN_LOCK = 0x68706801, 0x68706802      # advisory locks: "hph" and a number

_FTS_EXPR = ("to_tsvector('english', coalesce(title,'') || ' ' || coalesce(statement,'') || ' ' || coalesce(null_hypothesis,'') || ' ' || "
             "coalesce(alt_hypothesis,'') || ' ' || coalesce(summary_findings,'') || ' ' || coalesce(domain,''))")
_OWN_DDL = {
    "hypothesis_embeddings": [f"""
        CREATE TABLE hypothesis_embeddings (
            hypothesis_id INTEGER PRIMARY KEY REFERENCES hypotheses(id) ON DELETE CASCADE,
            model_name TEXT NOT NULL,
            embedding vector({DEFAULT_DIM}) NOT NULL,
            dimensions INTEGER NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )"""],
    "hypothesis_embeddings_hnsw": ["CREATE INDEX hypothesis_embeddings_hnsw ON hypothesis_embeddings USING hnsw (embedding vector_cosine_ops)"],
    "hypotheses_fts_idx": [f"CREATE INDEX hypotheses_fts_idx ON hypotheses USING gin ({_FTS_EXPR})"],
}
REQUIRED = [*(t.name for t in schema.metadata.sorted_tables), *_OWN_DDL]


# ------------------------------------------------------------------------------------------------ connections
def make_engine(target: str, pooled: bool):
    import psycopg

    state = {"path": ""}

    def connect():
        try:
            raw = psycopg.connect(target)
        except psycopg.Error as exc:
            hint = config.older_postgres_hint(target)
            raise config.ConfigError(f"PostgreSQL does not let hph in: {config.scrub(str(exc).strip())}" + (f". {hint}" if hint else "")) from None
        if state["path"]:
            raw.execute(state["path"])
            raw.commit()
        return raw

    # the driver gets the URL as it is written, so every option of libpq works
    engine = create_engine("postgresql+psycopg://", creator=connect, hide_parameters=True,
                           **({"poolclass": QueuePool, "pool_size": 1, "pool_pre_ping": True} if pooled else {"poolclass": NullPool}))
    engine.hph_state = state
    return engine


def identity(target: str) -> Any:
    return target


# ------------------------------------------------------------------------------------------------ the schema (DB-3, HPH-R1)
def _objects(conn, schema_name: str) -> set[str]:
    return set(conn.execute(text("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :s"), {"s": schema_name}).scalars())


def _holds_hypotheses(conn, schema_name: str) -> bool:
    columns = set(conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema = :s AND table_name = 'hypotheses'"), {"s": schema_name}).scalars())
    return schema.HYPOTHESES_SIGNATURE <= columns


def choose_schema(conn) -> str:
    """The schema of hph; the tables an older hph made in `public` are used there."""
    if _holds_hypotheses(conn, SCHEMA):
        return SCHEMA
    return OLDER_SCHEMA if _holds_hypotheses(conn, OLDER_SCHEMA) else SCHEMA


def _use(engine, conn, schema_name: str) -> None:
    """Names without a schema mean ours; the second entry is only for the type `vector` and its operators."""
    home = conn.execute(text("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'")).scalar()
    names = [schema_name] + ([home] if home and home != schema_name else [])
    engine.hph_state["path"] = "SET search_path TO " + ", ".join('"' + n.replace('"', '""') + '"' for n in names)
    engine.hph_state["schema"] = schema_name
    conn.execute(text(engine.hph_state["path"]))


def _create(conn, missing: list[str]) -> None:
    from sqlalchemy.schema import CreateIndex, CreateTable

    for table in schema.metadata.sorted_tables:
        if table.name in missing:
            conn.execute(CreateTable(table))
            for index in table.indexes:
                conn.execute(CreateIndex(index))
    for name, statements in _OWN_DDL.items():
        if name in missing:
            for sql in statements:
                conn.execute(text(sql))


def prepare(engine, target: str) -> str | None:
    """Makes the schema usable by this version: one transaction that only adds. -> a line to tell the user, if any."""
    with engine.begin() as conn:
        chosen = choose_schema(conn)
        if set(REQUIRED) <= _objects(conn, chosen):
            _use(engine, conn, chosen)
            return None
        conn.execute(text("SELECT pg_advisory_xact_lock(:n)"), {"n": UPGRADE_LOCK})
        chosen = choose_schema(conn)
        found = _objects(conn, chosen)
        try:
            if not conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar():
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public"))
            if not conn.execute(text("SELECT 1 FROM pg_namespace WHERE nspname = :s"), {"s": chosen}).scalar():
                conn.execute(text(f"CREATE SCHEMA {chosen}"))
            _use(engine, conn, chosen)
            _create(conn, [name for name in REQUIRED if name not in found])
        except Exception as exc:
            raise RuntimeError(f"cannot create the PostgreSQL schema ({config.scrub(str(getattr(exc, 'orig', exc)).strip())}); the server needs the pgvector extension "
                               "(image pgvector/pgvector:pg16) and a role allowed to CREATE EXTENSION vector") from None
    if "hypotheses" not in found and (hint := config.older_postgres_hint(target)):
        return f"a new, empty schema {chosen} was made. {hint}"
    return None


def describe(engine, target: str) -> dict[str, Any]:
    return {"schema": engine.hph_state.get("schema")}


# ------------------------------------------------------------------------------------------------ vectors
def vector_engine(conn) -> dict[str, Any]:
    version = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()
    return {"engine": "pgvector", "version": version, "available": bool(version)}


def _ensure_dim(conn, dim: int) -> None:
    now = conn.execute(text("SELECT atttypmod FROM pg_attribute WHERE attrelid = 'hypothesis_embeddings'::regclass AND attname = 'embedding'")).scalar()
    if now is None or now == dim:
        return
    # another model with another dimension: old vectors are meaningless, `hph db-migrate` refills them
    for sql in ("DROP INDEX IF EXISTS hypothesis_embeddings_hnsw", "DELETE FROM hypothesis_embeddings",
                f"ALTER TABLE hypothesis_embeddings ALTER COLUMN embedding TYPE vector({int(dim)})", *_OWN_DDL["hypothesis_embeddings_hnsw"]):
        conn.execute(text(sql))


def store_vector(conn, hypothesis_id: int, model_id: str, vec, now: str) -> None:
    _ensure_dim(conn, len(vec))
    conn.execute(text("""INSERT INTO hypothesis_embeddings (hypothesis_id, model_name, embedding, dimensions, updated_at)
                         VALUES (:id, :model, CAST(:vec AS vector), :dim, NOW())
                         ON CONFLICT (hypothesis_id) DO UPDATE SET model_name = EXCLUDED.model_name, embedding = EXCLUDED.embedding,
                             dimensions = EXCLUDED.dimensions, updated_at = NOW()"""),
                 {"id": hypothesis_id, "model": model_id, "vec": vector_literal(vec), "dim": len(vec)})


def rebuild_index(conn, model_id: str) -> None:
    """The index follows the table by itself."""


def vector_hits(conn, qvec, model_id: str, k: int, where: str, params: dict[str, Any]) -> list[tuple[int, float]]:
    """[(hypothesis_id, cosine)] best first, vectors of the active model only. `where` filters the table h (hypotheses)."""
    rows = conn.execute(text(f"""SELECT h.id AS id, 1 - (e.embedding <=> CAST(:vec AS vector)) AS cos FROM hypotheses h JOIN hypothesis_embeddings e ON h.id = e.hypothesis_id
                                 WHERE e.model_name = :model AND e.dimensions = :dim{where} ORDER BY e.embedding <=> CAST(:vec AS vector) LIMIT :k"""),
                        {**params, "vec": vector_literal(qvec), "model": model_id, "dim": len(qvec), "k": k}).all()
    return [(r.id, float(r.cos)) for r in rows]


def cosines(conn, ids: list[int], qvec, model_id: str) -> dict[int, float]:
    if not ids:
        return {}
    marks = ",".join(str(int(i)) for i in ids)
    rows = conn.execute(text(f"""SELECT hypothesis_id AS id, 1 - (embedding <=> CAST(:vec AS vector)) AS cos FROM hypothesis_embeddings
                                 WHERE model_name = :model AND dimensions = :dim AND hypothesis_id IN ({marks})"""),
                        {"vec": vector_literal(qvec), "model": model_id, "dim": len(qvec)}).all()
    return {r.id: float(r.cos) for r in rows}


# ------------------------------------------------------------------------------------------------ full text
def keyword_hits(conn, words: str, k: int, where: str, params: dict[str, Any]) -> list[int]:
    """What the parser cannot read gives no hits (in a savepoint, so the transaction goes on); the vectors still answer."""
    try:
        with conn.begin_nested():
            return list(conn.execute(text(f"""SELECT h.id FROM hypotheses h WHERE {_FTS_EXPR} @@ websearch_to_tsquery('english', :words){where}
                                              ORDER BY ts_rank({_FTS_EXPR}, websearch_to_tsquery('english', :words)) DESC LIMIT :k"""), {**params, "words": words, "k": k}).scalars())
    except DBAPIError:
        return []


# ------------------------------------------------------------------------------------------------ one run per hypothesis at a time (REC-7)
class RunLock:
    """An advisory lock of a connection of its own. The server frees it when the connection ends, however the process ends."""

    def __init__(self, engine, target: str, hypothesis_id: int):
        self.engine, self.id, self.conn = engine, int(hypothesis_id), None
        self.kind = RUN_LOCK + (0x100 if engine.hph_state.get("schema") == OLDER_SCHEMA else 0)

    def acquire(self) -> bool:
        conn = self.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        if conn.execute(text("SELECT pg_try_advisory_lock(:kind, :id)"), {"kind": self.kind, "id": self.id}).scalar():
            self.conn = conn
            return True
        conn.close()
        return False

    def release(self) -> None:
        if self.conn is not None:
            try:
                self.conn.execute(text("SELECT pg_advisory_unlock(:kind, :id)"), {"kind": self.kind, "id": self.id})
            except Exception:           # the connection is gone, and the lock with it
                pass
            self.conn.close()
            self.conn = None
