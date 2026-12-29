"""PostgreSQL + pgvector, on a real server: HPH_TEST_POSTGRES_DSN, or a container of the image of docker-compose.yml that lives as long as the tests."""
import json
import os
import subprocess
import sys

import pytest

from hph_process import HERE, hph
from hypo_harness import config, db, postgres_backend


@pytest.fixture
def pg(pg_dsn, monkeypatch):
    """The environment points at an empty database."""
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_DSN", pg_dsn)
    return pg_dsn


def sql(dsn, query, *params):
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as conn:
        cur = conn.execute(query, params or None)
        return cur.fetchall() if cur.description else None


def add(title, **over):
    return db.record_hypothesis(**{**dict(title=title, statement="s", null_hypothesis="n", alt_hypothesis="a", domain="macro", status="ACCEPTED"), **over})


def test_connects_with_the_parts_of_the_environment(pg_dsn, monkeypatch):
    from urllib.parse import urlsplit

    at = urlsplit(pg_dsn)
    for k, v in {"HOST": at.hostname, "PORT": str(at.port), "USER": at.username, "PASSWORD": at.password, "DB": at.path[1:]}.items():
        monkeypatch.setenv(f"POSTGRES_{k}", v)
    monkeypatch.setenv("DATABASE_BACKEND", "pg")
    add("t")
    assert config.backend() == "postgres" and sql(pg_dsn, "SELECT title FROM hph.hypotheses") == [("t",)]


def test_schema_uses_pgvector_and_a_cosine_hnsw_index(pg):
    db.init_db()
    assert sql(pg, "SELECT format_type(atttypid, atttypmod) FROM pg_attribute WHERE attrelid = 'hph.hypothesis_embeddings'::regclass AND attname = 'embedding'") == [("vector(384)",)]
    indexes = dict(sql(pg, "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'hph'"))
    assert "USING hnsw" in indexes["hypothesis_embeddings_hnsw"] and "vector_cosine_ops" in indexes["hypothesis_embeddings_hnsw"]
    assert "to_tsvector('english'" in indexes["hypotheses_fts_idx"]
    assert sql(pg, "SELECT data_type FROM information_schema.columns WHERE table_schema = 'hph' AND table_name = 'hypotheses' AND column_name = 'created_at'") == [("timestamp with time zone",)]


def test_a_complete_schema_is_not_prepared_again(pg, monkeypatch):
    db.init_db()
    db.close_pool()
    monkeypatch.setattr(postgres_backend, "_create", lambda *a: pytest.fail("created twice"))
    db.init_db()


def test_many_first_starts_at_once(pg):
    code = f"import sys; sys.path.insert(0, {HERE!r}); import conftest; from hypo_harness import db; db.init_db(); print(db.describe()['schema'])"
    running = [subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(5)]
    for p in running:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0 and out.strip() == "hph", err


def test_a_new_embedding_dimension_alters_the_vector_column(pg):
    hid = add("t")                                                                 # the invented vectors have 16 dimensions, the column starts with 384
    assert sql(pg, "SELECT hypothesis_id, model_name, dimensions, vector_dims(embedding) FROM hph.hypothesis_embeddings") == [(hid, "test:fake-16", 16, 16)]
    assert db.search_hypotheses("anything", min_score=-1)[0]["id"] == hid


def test_search_fuses_cosine_and_keyword_hits(pg):
    a, b = add("Gold hedge", statement="gold hedges equity crashes"), add("Other", statement="credit spreads", domain="credit", status="REJECTED")
    hits = db.search_hypotheses("gold hedges", top_k=5, min_score=-1)
    assert {h["id"] for h in hits} == {a, b} and next(h for h in hits if h["id"] == a)["match"] == "hybrid" and next(h for h in hits if h["id"] == b)["match"] == "vector"
    wanted = dict(sql(pg, "SELECT hypothesis_id, 1 - (embedding OPERATOR(public.<=>) %s::public.vector) FROM hph.hypothesis_embeddings", db.vector_literal(db.get_query_embedding("gold hedges"))))
    assert {h["id"]: h["similarity_score"] for h in hits} == pytest.approx(wanted, abs=1e-4)
    assert [h["id"] for h in db.search_hypotheses("gold hedges", domain="CREDIT", min_score=-1)] == [b]
    assert [h["id"] for h in db.search_hypotheses("gold hedges", status="accepted", min_score=-1)] == [a]
    assert db.search_hypotheses("gold hedges", min_score=1.1) == []


def test_text_that_the_full_text_engine_cannot_read_still_finds_vectors(pg):
    add("t")
    for query in ("'", '"', ":*&|!", "a b", "%s", "\\"):
        assert len(db.search_hypotheses(query, min_score=-1)) == 1, query


def test_every_option_of_the_url_reaches_the_server(pg_dsn):
    dsn = pg_dsn + "?application_name=hph-test&options=-c%20statement_timeout%3D12345"
    with db.reading(dsn) as conn:
        assert conn.exec_driver_sql("SHOW application_name").scalar() == "hph-test" and conn.exec_driver_sql("SHOW statement_timeout").scalar() == "12345ms"


def test_vector_engine_reports_the_pgvector_version(pg):
    engine = db.vector_engine()
    assert engine["engine"] == "pgvector" and engine["available"] and engine["version"][0].isdigit()


def test_missing_pgvector_extension_has_a_clear_error(pg, monkeypatch):
    real = postgres_backend._create
    monkeypatch.setattr(postgres_backend, "_create", lambda conn, missing: (_ for _ in ()).throw(RuntimeError('extension "vector" is not available')))
    with pytest.raises(RuntimeError, match="pgvector/pgvector:pg16"):
        db.init_db()
    assert sql(pg, "SELECT nspname FROM pg_namespace WHERE nspname = 'hph'") == []        # one transaction: nothing is left of the attempt
    monkeypatch.setattr(postgres_backend, "_create", real)
    db.init_db()


def test_a_connection_that_the_server_closed_is_replaced(pg):
    db.reuse_connections(True)                                                     # as in the daemon
    add("t")
    sql(pg, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()")
    assert [h["title"] for h in db.list_hypotheses()] == ["t"]


def test_the_commands_work_on_postgresql(pg):
    assert hph("db-import").returncode == 0
    assert len(json.loads(hph("list", "--json").stdout)) == 22
    out = hph("audit")
    assert out.returncode == 0 and out.stdout.count("PASS") == 22, out.stdout
    assert "re-embedded 22/22" in hph("db-migrate", "--force").stdout


def test_compose_ships_the_pgvector_image():
    text = open(os.path.join(os.path.dirname(__file__), "..", "docker-compose.yml"), encoding="utf-8").read()
    assert "pgvector/pgvector:pg16" in text and "profiles:" in text
