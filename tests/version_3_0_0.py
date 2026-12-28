"""Writes a database the way hph 3.0.0 did: its table definitions, copied from that version, and rows that are invented here. No database is kept in git."""
import json
import random
import sqlite3

import numpy as np

from conftest import fake_embedding

MODEL = "test:fake-16"
_TABLES = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, created_at {ts} NOT NULL, agents TEXT NOT NULL, topic TEXT, status TEXT DEFAULT 'ACTIVE', notes TEXT
);
CREATE TABLE IF NOT EXISTS hypotheses (
    id {pk},
    session_id TEXT REFERENCES sessions(session_id),
    agent_name TEXT,
    title TEXT NOT NULL,
    statement TEXT NOT NULL,
    null_hypothesis TEXT NOT NULL,
    alt_hypothesis TEXT NOT NULL,
    domain TEXT NOT NULL,
    dataset_dependencies TEXT,
    methodology TEXT,
    metric_name TEXT,
    metric_value {real},
    p_value {real},
    confidence_level {real} DEFAULT 0.95,
    status TEXT NOT NULL DEFAULT 'PENDING',
    summary_findings TEXT,
    report_dir TEXT,
    pdf_path TEXT,
    created_at {ts} NOT NULL,
    updated_at {ts} NOT NULL
);
CREATE TABLE IF NOT EXISTS experiments (
    id {pk},
    hypothesis_id INTEGER REFERENCES hypotheses(id) ON DELETE CASCADE,
    session_id TEXT REFERENCES sessions(session_id),
    agent_name TEXT, code_path TEXT, start_time {ts}, end_time {ts}, duration_seconds {real}, metrics_json TEXT, status TEXT DEFAULT 'SUCCESS', log_output TEXT
);
"""
SQLITE_SCHEMA = _TABLES.format(ts="TEXT", pk="INTEGER PRIMARY KEY AUTOINCREMENT", real="REAL") + """
CREATE TABLE IF NOT EXISTS hypothesis_embeddings (
    hypothesis_id INTEGER PRIMARY KEY REFERENCES hypotheses(id) ON DELETE CASCADE,
    model_name TEXT NOT NULL, vector BLOB NOT NULL, dimensions INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS hypotheses_fts USING fts5(
    title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain, content='hypotheses', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS hypotheses_ai AFTER INSERT ON hypotheses BEGIN
    INSERT INTO hypotheses_fts(rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
    VALUES (new.id, new.title, new.statement, new.null_hypothesis, new.alt_hypothesis, new.summary_findings, new.domain);
END;
CREATE TRIGGER IF NOT EXISTS hypotheses_ad AFTER DELETE ON hypotheses BEGIN
    INSERT INTO hypotheses_fts(hypotheses_fts, rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
    VALUES ('delete', old.id, old.title, old.statement, old.null_hypothesis, old.alt_hypothesis, old.summary_findings, old.domain);
END;
CREATE TRIGGER IF NOT EXISTS hypotheses_au AFTER UPDATE ON hypotheses BEGIN
    INSERT INTO hypotheses_fts(hypotheses_fts, rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
    VALUES ('delete', old.id, old.title, old.statement, old.null_hypothesis, old.alt_hypothesis, old.summary_findings, old.domain);
    INSERT INTO hypotheses_fts(rowid, title, statement, null_hypothesis, alt_hypothesis, summary_findings, domain)
    VALUES (new.id, new.title, new.statement, new.null_hypothesis, new.alt_hypothesis, new.summary_findings, new.domain);
END;
"""
POSTGRES_SCHEMA = "CREATE EXTENSION IF NOT EXISTS vector;\n" + _TABLES.format(ts="TIMESTAMPTZ", pk="SERIAL PRIMARY KEY", real="DOUBLE PRECISION") + """
CREATE TABLE IF NOT EXISTS hypothesis_embeddings (
    hypothesis_id INTEGER PRIMARY KEY REFERENCES hypotheses(id) ON DELETE CASCADE,
    model_name TEXT NOT NULL, embedding vector(16) NOT NULL, dimensions INTEGER NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS hypothesis_embeddings_hnsw ON hypothesis_embeddings USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS hypotheses_fts_idx ON hypotheses USING gin (
    to_tsvector('english', coalesce(title,'') || ' ' || coalesce(statement,'') || ' ' || coalesce(null_hypothesis,'') || ' ' ||
                coalesce(alt_hypothesis,'') || ' ' || coalesce(summary_findings,'') || ' ' || coalesce(domain,'')));
"""
STAMP = "2026-01-02T03:04:05.000006"
WORDS = ("momentum reversal carry volatility liquidity spread curve inflation seasonality sentiment dispersion turnover earnings basis skew convexity "
         "duration credit dividend auction").split()
HYPOTHESES = ("id", "session_id", "agent_name", "title", "statement", "null_hypothesis", "alt_hypothesis", "domain", "dataset_dependencies", "methodology",
              "metric_name", "metric_value", "p_value", "confidence_level", "status", "summary_findings", "report_dir", "pdf_path", "created_at", "updated_at")


def rows(n, seed=0):
    rnd = random.Random(seed)
    out = []
    for i in range(1, n + 1):
        a, b, c = rnd.sample(WORDS, 3)
        out.append((i, "sess_old", "invented-agent", f"Invented study {i}: {a} and {b}", f"{a} predicts {c} in sample {i}", "no effect", "an effect", rnd.choice(["macro", "crypto"]),
                    json.dumps(["invented_prices_1d"]), "ordinary least squares", "t-stat", rnd.uniform(-3, 3), rnd.random(), 0.95,
                    rnd.choice(["ACCEPTED", "REJECTED", "INCONCLUSIVE", "PENDING"]), f"Findings of {i} — naïve “quotes”", f"researches/res_{i}_invented", None, STAMP, STAMP))
    return out


def text_of(row):
    """What 3.0.0 embedded of a hypothesis."""
    from hypo_harness.db import build_hypothesis_text_for_embedding

    return build_hypothesis_text_for_embedding(dict(zip(HYPOTHESES, row)))


def vector_table(conn, data):
    import sqlite_vec

    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.execute("CREATE VIRTUAL TABLE hypothesis_vec USING vec0(hypothesis_id integer primary key, embedding float[16] distance_metric=cosine)")
    conn.executemany("INSERT INTO hypothesis_vec(hypothesis_id, embedding) VALUES (?, ?)", data)


def write_sqlite(path, n, seed=0, vectors=True):
    conn = sqlite3.connect(path)
    conn.executescript(SQLITE_SCHEMA)
    conn.execute("INSERT INTO sessions VALUES ('sess_old', ?, '[\"invented-agent\"]', 'topic', 'ACTIVE', NULL)", (STAMP + "Z",))
    data = rows(n, seed)
    conn.executemany(f"INSERT INTO hypotheses ({', '.join(HYPOTHESES)}) VALUES ({', '.join('?' * len(HYPOTHESES))})", [r[:-2] + (STAMP + "Z", STAMP + "Z") for r in data])
    conn.executemany("INSERT INTO experiments (hypothesis_id, session_id, agent_name, code_path, metrics_json, status) VALUES (?, 'sess_old', 'a', 'x.py', '{}', 'SUCCESS')", [(r[0],) for r in data])
    if vectors:
        blobs = [(r[0], np.asarray(fake_embedding(text_of(r)), dtype="float32").tobytes()) for r in data]
        conn.executemany("INSERT INTO hypothesis_embeddings VALUES (?, ?, ?, 16, ?)", [(i, MODEL, b, STAMP + "Z") for i, b in blobs])
        vector_table(conn, blobs)
    conn.commit()
    conn.close()
    return data


def write_postgres(dsn, n, seed=0):
    import psycopg

    data = rows(n, seed)
    with psycopg.connect(dsn) as conn:
        conn.execute(POSTGRES_SCHEMA)
        conn.execute("INSERT INTO sessions VALUES ('sess_old', %s, '[]', 'topic', 'ACTIVE', NULL)", (STAMP + "Z",))
        with conn.cursor() as cur:
            cur.executemany(f"INSERT INTO hypotheses ({', '.join(HYPOTHESES[1:])}) VALUES ({', '.join(['%s'] * (len(HYPOTHESES) - 1))})",
                            [r[1:-2] + (STAMP + "Z", STAMP + "Z") for r in data])
            cur.executemany("INSERT INTO hypothesis_embeddings (hypothesis_id, model_name, embedding, dimensions) VALUES (%s, %s, %s::vector, 16)",
                            [(r[0], MODEL, "[" + ",".join(map(repr, map(float, fake_embedding(text_of(r))))) + "]") for r in data])
    return data
