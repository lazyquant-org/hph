"""Database and semantic search for hypo-harness.

One interface for both backends: SQLAlchemy 2 (Core) on the tables of `schema`. What only one backend knows stands behind the same functions in
`sqlite_backend` (with `sqlite-vec`) and `postgres_backend` (with `pgvector`). `config` chooses the backend.

`search_hypotheses` is hybrid: the vector neighbours and the keyword matches are fused by reciprocal rank (vectors weigh more); the reported
`similarity_score` is always the cosine of the query to the hypothesis. Every function takes an optional DSN (`db_path`) that overrides the environment.
"""

from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .embeddings import (  # noqa: F401  (monkeypatched by tests, re-exported for the compatibility shim)
    blob_to_vector,
    cosine_similarity,
    get_embedding,
    get_model_id,
    get_query_embedding,
    vector_literal,
    vector_to_blob,
)

RRF_K = 60
KEYWORD_WEIGHT = 0.3
RECORD_SCHEMA = "hypoq.record/1"          # on-disk format of researches/*/results/hypothesis_record.json (unchanged since the first studies)


def _default_dsn() -> str:
    try:
        return config.dsn()
    except config.ConfigError:
        return ""


DEFAULT_DB_URI = DEFAULT_DB_PATH = _default_dsn()     # read by two historical pipelines through the `hypoq.db` alias; new code passes nothing and lets the environment decide


# ------------------------------------------------------------------------------------------------ connections
def parse_db_uri(db_uri: Optional[str] = None) -> Tuple[str, str]:
    """-> (backend, target) for an explicit DSN or path, or for the environment when None."""
    return config.parse_dsn(db_uri) if db_uri else config.parse_dsn(config.dsn())


def _module(kind: str):
    if kind == config.POSTGRES_BACKEND:
        from . import postgres_backend as backend
    else:
        from . import sqlite_backend as backend
    return backend


class _Database:
    """One engine per DSN and process, made when it is first used."""

    def __init__(self, kind: str, target: str):
        self.backend, self.target, self.ready = _module(kind), target, None
        self.engine = self.backend.make_engine(target, pooled=_REUSE)

    def prepare(self) -> None:
        now = self.backend.identity(self.target)
        if self.ready is not None and self.ready == now:
            return
        self.engine.dispose()                 # another file than before, or the first use
        note = self.backend.prepare(self.engine, self.target)
        if note:
            print(f"hph: {note}", file=sys.stderr)
        self.ready = self.backend.identity(self.target)


_DATABASES: Dict[Tuple[str, str], _Database] = {}
_REUSE = False


def reuse_connections(on: bool = True) -> None:
    """The daemon keeps one open connection per DSN; every other process opens and closes its own."""
    global _REUSE
    close_pool()
    _REUSE = on


def close_pool() -> None:
    for d in list(_DATABASES.values()):
        d.engine.dispose()
    _DATABASES.clear()


def database(db_uri: Optional[str] = None) -> _Database:
    """The database, complete for this version: its tables are created on first use, or extended when an older version made them."""
    key = parse_db_uri(db_uri)
    if key not in _DATABASES:
        _DATABASES[key] = _Database(*key)
    found = _DATABASES[key]
    found.prepare()
    return found


def init_db(db_uri: Optional[str] = None) -> None:
    """Creates the tables on first use (once per process and database)."""
    database(db_uri)


@contextmanager
def reading(db_uri: Optional[str] = None):
    """A connection in one read transaction."""
    with database(db_uri).engine.connect() as conn, conn.begin():
        yield conn


@contextmanager
def writing(db_uri: Optional[str] = None):
    """A connection in one write transaction: all of it is saved at the end, or nothing."""
    with database(db_uri).engine.connect().execution_options(hph_write=True) as conn, conn.begin():
        yield conn


def now() -> datetime:
    return datetime.now(timezone.utc)


def _rows(result) -> List[Dict[str, Any]]:
    return [dict(r) for r in result.mappings()]


def vector_engine(db_uri: Optional[str] = None) -> Dict[str, Any]:
    """Which engine answers the KNN query: `sqlite-vec`, `numpy` (exact fallback) or `pgvector`."""
    d = database(db_uri)
    with d.engine.connect() as conn:
        return d.backend.vector_engine(conn)


def describe(db_uri: Optional[str] = None) -> Dict[str, Any]:
    """Counts and, on PostgreSQL, the schema in use: what `hph status` and `hph doctor` show."""
    from sqlalchemy import text

    d = database(db_uri)
    with reading(db_uri) as conn:
        return {"hypotheses": conn.execute(text("SELECT COUNT(*) FROM hypotheses")).scalar(),
                "embedded": conn.execute(text("SELECT COUNT(*) FROM hypothesis_embeddings WHERE model_name = :m"), {"m": get_model_id()}).scalar(),
                **d.backend.describe(d.engine, d.target)}


# ------------------------------------------------------------------------------------------------ embeddings
def build_hypothesis_text_for_embedding(hypo: Dict[str, Any]) -> str:
    """Structured English text of a hypothesis, the document that is embedded."""
    return (
        f"Domain: {hypo.get('domain', '')}. Title: {hypo.get('title', '')}. "
        f"Statement: {hypo.get('statement', '')}. "
        f"Null Hypothesis (H0): {hypo.get('null_hypothesis', '')}. "
        f"Alternative Hypothesis (H1): {hypo.get('alt_hypothesis', '')}. "
        f"Empirical Findings: {hypo.get('summary_findings') or ''}"
    ).strip()


def _store_embedding(hypothesis_id: int, text: str, db_uri: Optional[str] = None) -> None:
    """Embeds `text` with the active model and upserts the vector with the id of the model that produced it."""
    vec, stamp = get_embedding(text), now().replace(tzinfo=None).isoformat() + "Z"
    with writing(db_uri) as conn:
        database(db_uri).backend.store_vector(conn, hypothesis_id, get_model_id(), vec, stamp)


def stale_count(db_uri: Optional[str] = None) -> int:
    """Hypotheses without a vector from the active model."""
    with reading(db_uri) as conn:
        return _stale(conn, get_model_id())


def _stale(conn, model_id: str) -> int:
    from sqlalchemy import text

    return conn.execute(text("SELECT COUNT(*) FROM hypotheses h LEFT JOIN hypothesis_embeddings e ON h.id = e.hypothesis_id "
                             "WHERE e.model_name IS NULL OR e.model_name != :m"), {"m": model_id}).scalar()


def reembed_all(db_uri: Optional[str] = None, force: bool = False) -> Dict[str, Any]:
    """Recomputes every vector that is missing or was made by another model (`force=True`: all of them). Raises if the model cannot run."""
    from sqlalchemy import text

    model_id = get_model_id()
    with reading(db_uri) as conn:
        rows = _rows(conn.execute(text("SELECT h.*, e.model_name AS emb_model FROM hypotheses h LEFT JOIN hypothesis_embeddings e ON h.id = e.hypothesis_id ORDER BY h.id")))
    previous: Dict[str, int] = {}
    todo = []
    for r in rows:
        previous[r["emb_model"] or "none"] = previous.get(r["emb_model"] or "none", 0) + 1
        if force or r["emb_model"] != model_id:
            todo.append(r)
    for r in todo:
        _store_embedding(r["id"], build_hypothesis_text_for_embedding(r), db_uri)
    if not todo:
        with writing(db_uri) as conn:
            database(db_uri).backend.rebuild_index(conn, model_id)
    return {"model": model_id, "total": len(rows), "re_embedded": len(todo), "previous_models": previous}


def sync_all_embeddings(db_uri: Optional[str] = None) -> int:
    return reembed_all(db_uri)["re_embedded"]


def refresh_embedding(hypothesis_id: int, db_uri: Optional[str] = None) -> None:
    hypo = get_hypothesis(hypothesis_id, db_uri)
    if hypo:
        _store_embedding(hypothesis_id, build_hypothesis_text_for_embedding(hypo), db_uri)


def _try_embedding(hypothesis_id: int, db_uri: Optional[str]) -> None:
    try:
        refresh_embedding(hypothesis_id, db_uri)
    except Exception as err:
        print(f"[Warning] no embedding for hypothesis {hypothesis_id}: {config.scrub(str(err))} (run `hph db-migrate` later)")


# ------------------------------------------------------------------------------------------------ CRUD
def _add_session(conn, db_uri: Optional[str], replace: bool = False, **values: Any) -> None:
    from .schema import sessions

    add = database(db_uri).backend.insert(sessions).values(created_at=now(), status="ACTIVE", **values)
    fresh = {k: add.excluded[k] for k in ("created_at", "agents", "topic", "status", "notes")}
    conn.execute(add.on_conflict_do_update(index_elements=["session_id"], set_=fresh) if replace else add.on_conflict_do_nothing())


def create_session(session_id: str, agents: List[str], topic: Optional[str] = None, notes: Optional[str] = None, db_path: Optional[str] = None) -> str:
    with writing(db_path) as conn:
        _add_session(conn, db_path, replace=True, session_id=session_id, agents=json.dumps(agents) if isinstance(agents, list) else str(agents), topic=topic, notes=notes)
    return session_id


def record_hypothesis(title: str, statement: str, null_hypothesis: str, alt_hypothesis: str, domain: str, session_id: Optional[str] = None,
                      agent_name: Optional[str] = None, dataset_dependencies: Optional[List[str]] = None, methodology: Optional[str] = None,
                      metric_name: Optional[str] = None, metric_value: Optional[float] = None, p_value: Optional[float] = None,
                      confidence_level: float = 0.95, status: str = "PENDING", summary_findings: Optional[str] = None,
                      report_dir: Optional[str] = None, pdf_path: Optional[str] = None, db_path: Optional[str] = None) -> int:
    """Inserts a hypothesis and creates its embedding."""
    from .schema import hypotheses

    stamp = now()
    with writing(db_path) as conn:
        if session_id:
            _add_session(conn, db_path, session_id=session_id, agents=json.dumps([agent_name or "harness"]), topic=title)
        hypo_id = conn.execute(hypotheses.insert().values(
            session_id=session_id, agent_name=agent_name, title=title, statement=statement, null_hypothesis=null_hypothesis, alt_hypothesis=alt_hypothesis,
            domain=domain, dataset_dependencies=json.dumps(dataset_dependencies or []), methodology=methodology, metric_name=metric_name,
            metric_value=metric_value, p_value=p_value, confidence_level=confidence_level, status=status.upper(), summary_findings=summary_findings,
            report_dir=report_dir, pdf_path=pdf_path, created_at=stamp, updated_at=stamp)).inserted_primary_key[0]
    _try_embedding(hypo_id, db_path)
    return hypo_id


_UPDATABLE = ("agent_name", "statement", "null_hypothesis", "alt_hypothesis", "domain", "dataset_dependencies", "methodology", "metric_name",
              "metric_value", "p_value", "confidence_level", "status", "summary_findings", "report_dir", "pdf_path")


def update_hypothesis_fields(hypothesis_id: int, db_path: Optional[str] = None, **fields: Any) -> bool:
    """Updates any of `_UPDATABLE` (None values are skipped) and refreshes the embedding."""
    from .schema import hypotheses

    cols = {k: v for k, v in fields.items() if k in _UPDATABLE and v is not None}
    if "dataset_dependencies" in cols and not isinstance(cols["dataset_dependencies"], str):
        cols["dataset_dependencies"] = json.dumps(cols["dataset_dependencies"])
    if "status" in cols:
        cols["status"] = cols["status"].upper()
    if not cols:
        return False
    with writing(db_path) as conn:
        ok = conn.execute(hypotheses.update().where(hypotheses.c.id == hypothesis_id).values(**cols, updated_at=now())).rowcount > 0
    if ok:
        _try_embedding(hypothesis_id, db_path)
    return ok


def update_hypothesis_status(hypothesis_id: int, status: str, metric_name: Optional[str] = None, metric_value: Optional[float] = None,
                             p_value: Optional[float] = None, summary_findings: Optional[str] = None, report_dir: Optional[str] = None,
                             pdf_path: Optional[str] = None, db_path: Optional[str] = None) -> bool:
    return update_hypothesis_fields(hypothesis_id, db_path, status=status, metric_name=metric_name, metric_value=metric_value, p_value=p_value,
                                    summary_findings=summary_findings, report_dir=report_dir, pdf_path=pdf_path)


def get_hypothesis(hypothesis_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    from .schema import hypotheses

    with reading(db_path) as conn:
        rows = _rows(conn.execute(hypotheses.select().where(hypotheses.c.id == hypothesis_id)))
    return rows[0] if rows else None


def list_hypotheses(status: Optional[str] = None, domain: Optional[str] = None, agent: Optional[str] = None, limit: int = 100,
                    db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    from sqlalchemy import func

    from .schema import hypotheses

    query = hypotheses.select().order_by(hypotheses.c.id.desc()).limit(int(limit))
    for col, val in ((hypotheses.c.status, status), (hypotheses.c.domain, domain), (hypotheses.c.agent_name, agent)):
        if val:
            query = query.where(func.upper(col) == val.upper())
    with reading(db_path) as conn:
        return _rows(conn.execute(query))


def _newest(column: str, value: str, wanted: str, db_path: Optional[str]) -> Any:
    from sqlalchemy import select

    from .schema import hypotheses

    with reading(db_path) as conn:
        return conn.execute(select(hypotheses.c[wanted]).where(hypotheses.c[column] == value).order_by(hypotheses.c.id.desc()).limit(1)).scalar()


def find_hypothesis_id_by_title(title: str, db_path: Optional[str] = None) -> Optional[int]:
    return _newest("title", title, "id", db_path)


def find_hypothesis_id_by_report_dir(report_dir: str, db_path: Optional[str] = None) -> Optional[int]:
    return _newest("report_dir", report_dir, "id", db_path)


def status_by_report_dir(report_dir: str, db_path: Optional[str] = None) -> Optional[str]:
    """Status of the newest hypothesis registered for a research folder (used by the audit)."""
    return _newest("report_dir", report_dir, "status", db_path)


def upsert_hypothesis(title: str, db_path: Optional[str] = None, **fields: Any) -> int:
    """Idempotent registration: re-running a pipeline or re-importing a record updates its row instead of duplicating it."""
    existing = find_hypothesis_id_by_title(title, db_path)
    if existing is None:
        return record_hypothesis(title=title, db_path=db_path, **fields)
    if direct_run:
        direct_run.before_upsert(existing, db_path)
    update_hypothesis_fields(existing, db_path, **fields)
    return existing


def _add_experiment(conn, hypothesis_id: int, session_id: Optional[str], agent_name: str, code_path: str, duration_seconds: float, metrics: Dict[str, Any],
                    status: str, log_output: Optional[str]) -> int:
    from .schema import experiments

    stamp = now()
    return conn.execute(experiments.insert().values(
        hypothesis_id=hypothesis_id, session_id=session_id, agent_name=agent_name, code_path=code_path, start_time=stamp, end_time=stamp,
        duration_seconds=duration_seconds, metrics_json=json.dumps(metrics, default=str), status=status, log_output=log_output)).inserted_primary_key[0]


def record_experiment(hypothesis_id: int, session_id: Optional[str], agent_name: str, code_path: str, duration_seconds: float, metrics: Dict[str, Any],
                      status: str = "SUCCESS", log_output: Optional[str] = None, db_path: Optional[str] = None) -> int:
    with writing(db_path) as conn:
        added = _add_experiment(conn, hypothesis_id, session_id, agent_name, code_path, duration_seconds, metrics, status, log_output)
    if direct_run and status == "SUCCESS":
        direct_run.after_experiment(hypothesis_id, metrics, db_path)
    return added


def replace_experiments(hypothesis_id: int, session_id: Optional[str], agent_name: str, code_path: str, metrics: Dict[str, Any], status: str = "SUCCESS",
                        duration_seconds: float = 0.0, db_path: Optional[str] = None) -> int:
    """Makes `metrics` the single experiment of a hypothesis (idempotent import; `record_experiment` appends run history instead)."""
    from .schema import experiments

    with writing(db_path) as conn:
        conn.execute(experiments.delete().where(experiments.c.hypothesis_id == hypothesis_id))
        return _add_experiment(conn, hypothesis_id, session_id, agent_name, code_path, duration_seconds, metrics, status, None)


# ------------------------------------------------------------------------------------------------ semantic + keyword search
def _filters(domain: Optional[str], status: Optional[str]) -> Tuple[str, Dict[str, Any]]:
    sql, params = "", {}
    if domain:
        sql += " AND UPPER(h.domain) = :domain"
        params["domain"] = domain.upper()
    if status:
        sql += " AND UPPER(h.status) = :status"
        params["status"] = status.upper()
    return sql, params


def search_hypotheses(query: str, top_k: int = 5, min_score: float = 0.0, db_path: Optional[str] = None, domain: Optional[str] = None,
                      status: Optional[str] = None) -> List[Dict[str, Any]]:
    """Hybrid search (vector KNN + keywords), English queries. Each hit carries `similarity_score` (cosine) and `match` (hybrid | vector | keyword)."""
    clean = (query or "").strip()
    if not clean:
        return []
    where, params = _filters(domain, status)
    d, model_id = database(db_path), get_model_id()
    try:
        qvec = get_query_embedding(clean)
    except Exception as exc:
        print(f"[Semantic Search] Embedding model unavailable: {config.scrub(str(exc))}")
        return []
    with reading(db_path) as conn:
        stale = _stale(conn, model_id)
        hits = [] if stale else _ranked(d.backend, conn, clean, qvec, model_id, top_k, min_score, where, params)
    if stale:
        try:
            stats = reembed_all(db_path)
        except Exception as exc:
            print(f"[Semantic Search] Embedding model unavailable: {config.scrub(str(exc))}")
            return []
        print(f"[hph] re-embedded {stats['re_embedded']} hypotheses with {stats['model']} (previous: {stats['previous_models']})")
        with reading(db_path) as conn:
            hits = _ranked(d.backend, conn, clean, qvec, model_id, top_k, min_score, where, params)
    return hits


def _ranked(backend, conn, words: str, qvec, model_id: str, top_k: int, min_score: float, where: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    from .schema import hypotheses

    pool = max(top_k * 5, 50)
    vec_hits = backend.vector_hits(conn, qvec, model_id, pool, where, params)
    kw_hits = backend.keyword_hits(conn, words, pool, where, params)
    cos = dict(vec_hits)
    cos.update(backend.cosines(conn, [i for i in kw_hits if i not in cos], qvec, model_id))
    fused: Dict[int, float] = {}
    for rank, (hid, _) in enumerate(vec_hits):
        fused[hid] = fused.get(hid, 0.0) + 1.0 / (RRF_K + rank + 1)
    for rank, hid in enumerate(kw_hits):
        if hid in cos:
            fused[hid] = fused.get(hid, 0.0) + KEYWORD_WEIGHT / (RRF_K + rank + 1)
    ranked = [hid for hid, _ in sorted(fused.items(), key=lambda kv: (-kv[1], -cos.get(kv[0], 0.0))) if cos.get(hid, -1.0) >= min_score][:top_k]
    if not ranked:
        return []
    by_id = {r["id"]: r for r in _rows(conn.execute(hypotheses.select().where(hypotheses.c.id.in_(ranked))))}
    kw_set, vec_set = set(kw_hits), {h for h, _ in vec_hits}
    out = []
    for hid in ranked:
        if hid in by_id:
            item = dict(by_id[hid])
            item["similarity_score"] = round(cos[hid], 4)
            item["match"] = "hybrid" if hid in kw_set and hid in vec_set else ("keyword" if hid in kw_set else "vector")
            out.append(item)
    return out


# ------------------------------------------------------------------------------------------------ raw records
RECORD_FIELDS = ("title", "statement", "null_hypothesis", "alt_hypothesis", "domain", "dataset_dependencies", "methodology", "metric_name",
                 "metric_value", "p_value", "confidence_level", "status", "summary_findings", "report_dir", "pdf_path", "agent_name", "session_id")


_OF_A_RESULT = ("status", "metric_name", "metric_value", "p_value", "summary_findings", "report_dir", "pdf_path")


def _saved_results(hypothesis_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    from .results import saved

    return saved(hypothesis_id, db_path)


def build_record(hypothesis: Dict[str, Any], results: Dict[str, Any], code_path: str) -> Dict[str, Any]:
    """Raw record of one study: hypothesis metadata and computed results, with no vectors, ids or timestamps (stable under version control)."""
    h = {k: hypothesis.get(k) for k in RECORD_FIELDS}
    if isinstance(h["dataset_dependencies"], str):
        h["dataset_dependencies"] = json.loads(h["dataset_dependencies"] or "[]")
    return {"schema": RECORD_SCHEMA, "hypothesis": h, "experiment": {"code_path": code_path, "status": "SUCCESS", "metrics": results}}


def import_record(record: Dict[str, Any], db_path: Optional[str] = None) -> int:
    """Loads one raw record (insert or update by title) and creates its embedding. Returns the hypothesis id."""
    if record.get("schema") != RECORD_SCHEMA:
        raise ValueError(f"unsupported record schema {record.get('schema')!r}; expected {RECORD_SCHEMA!r}")
    h = {k: v for k, v in record["hypothesis"].items() if k in RECORD_FIELDS}
    title = h.pop("title")
    existing = find_hypothesis_id_by_title(title, db_path)
    tested = existing is not None and bool(_saved_results(existing, db_path))
    if tested:                       # the record is of an earlier result: it must not write over what `hph recheck` found since
        h = {k: v for k, v in h.items() if k not in _OF_A_RESULT}
    hid = upsert_hypothesis(title, db_path=db_path, **h)
    exp = record.get("experiment")
    if exp and not tested:
        replace_experiments(hid, h.get("session_id"), h.get("agent_name") or "hypoq-pipeline", exp.get("code_path", ""), exp.get("metrics", {}),
                            status=exp.get("status", "SUCCESS"), db_path=db_path)
    return hid


# ------------------------------------------------------------------------------------------------ a pipeline that runs directly saves what it read
def _direct_run():
    from . import direct_run as module

    return module.start()


direct_run = _direct_run()           # None but in the process of a `code/run_pipeline.py`
