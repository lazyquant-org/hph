"""HPH-R1 and HPH-R2: a database written by version 3.0.0 is opened, searched and extended, and nothing in it is lost."""
import base64
import glob
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys

import numpy as np
import pytest

import version_3_0_0 as old
from hph_process import HERE, hph
from hypo_harness import __version__, db, sqlite_backend

ROOT = os.path.dirname(HERE)
GOLDEN = json.load(open(os.path.join(HERE, "golden", "search_order_3_0_0.json"), encoding="utf-8"))
VECTORS = json.load(open(os.path.join(HERE, "golden", "model_vectors_3_0_0.json"), encoding="utf-8"))
OLD_TABLES = ("sessions", "hypotheses", "experiments", "hypothesis_embeddings")
NEW_TABLES = {"hypothesis_results", "recheck_schedule"}


def content(path, tables=OLD_TABLES):
    conn = sqlite3.connect(path)
    try:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}
    finally:
        conn.close()


def definitions(path):
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite%'").fetchall())
    finally:
        conn.close()


def copies(path):
    return sorted(glob.glob(f"{path}.before-*"))


@pytest.fixture
def old_file(tmp_path):
    path = str(tmp_path / "older.db")
    old.write_sqlite(path, 60)
    return path


# ------------------------------------------------------------------------------------------------ HPH-R1 on SQLite
def test_hph_r1_thousands_of_hypotheses_open_with_every_row_and_vector(tmp_path):
    path = str(tmp_path / "older.db")
    data = old.write_sqlite(path, 4000)
    before, tables = content(path), definitions(path)
    env = {"SQLITE_PATH": path}
    out = hph("status", "--json", env=env)
    assert out.returncode == 0, out.stderr
    info = json.loads(out.stdout)["database"]
    assert info["hypotheses"] == 4000 and info["embedded"] == 4000
    assert content(path) == before                                                  # every row, every vector, byte for byte
    after = definitions(path)
    assert {k: after[k] for k in tables} == tables and NEW_TABLES <= set(after) - set(tables)       # it only adds
    assert len(copies(path)) == 1 and copies(path)[0] in out.stderr                 # the user is told where the copy is
    assert content(copies(path)[0]) == before and definitions(copies(path)[0]) == tables
    row = data[1234]
    hits = json.loads(hph("search", old.text_of(row), "--limit", "3", "--json", env=env).stdout)
    assert hits[0]["id"] == row[0] and hits[0]["similarity_score"] > 0.99           # answered by the old vector
    assert content(path) == before                                                  # nothing was embedded again


def test_hph_r1_an_older_file_is_extended_through_the_command(old_file):
    env = {"SQLITE_PATH": old_file}
    before = content(old_file)
    assert hph("db-import", env=env).returncode == 0                                # the 22 studies of the repository come on top
    rows = json.loads(hph("list", "--json", "--limit", "200", env=env).stdout)
    assert len(rows) == 60 + 22
    after = content(old_file)
    for table in OLD_TABLES:
        assert set(before[table]) <= set(after[table]), table
    assert json.loads(hph("show", "17", "--json", env=env).stdout)["title"] == before["hypotheses"][16][3]
    hits = json.loads(hph("search", db.build_hypothesis_text_for_embedding(rows[0]), "--json", env=env).stdout)
    assert hits[0]["id"] == rows[0]["id"] and hits[0]["similarity_score"] > 0.99


def test_hph_r1_opening_it_again_changes_nothing(old_file):
    db.init_db(old_file)
    db.close_pool()
    first, made = open(old_file, "rb").read(), copies(old_file)
    db.init_db(old_file)
    assert db.get_hypothesis(1, old_file)["id"] == 1
    db.close_pool()
    assert open(old_file, "rb").read() == first and copies(old_file) == made and len(made) == 1


def test_hph_r1_a_new_file_gets_no_copy(tmp_path):
    db.init_db(str(tmp_path / "new.db"))
    assert not copies(tmp_path / "new.db")


def test_hph_r1_an_earlier_copy_keeps_its_name(old_file):
    name = f"{old_file}.before-{__version__}"
    open(name, "w").write("kept")
    db.init_db(old_file)
    assert open(name).read() == "kept" and copies(old_file) == [name, f"{name}.2"]


def test_hph_r1_the_copy_is_private_and_the_mode_of_the_file_is_kept(old_file):
    os.chmod(old_file, 0o640)
    db.init_db(old_file)
    assert stat.S_IMODE(os.stat(old_file).st_mode) == 0o640
    assert stat.S_IMODE(os.stat(copies(old_file)[0]).st_mode) == 0o600


def test_hph_r1_a_failed_change_leaves_the_file_as_it_was(old_file, monkeypatch):
    before, tables = content(old_file), definitions(old_file)
    real = sqlite_backend.SqliteFile.change

    def fails_at_the_end(self, missing):
        real(self, missing)
        raise OSError("the disk is full")

    monkeypatch.setattr(sqlite_backend.SqliteFile, "change", fails_at_the_end)
    with pytest.raises(OSError):
        db.init_db(old_file)
    assert content(old_file) == before and definitions(old_file) == tables
    monkeypatch.undo()
    db.init_db(old_file)
    assert content(old_file) == before and NEW_TABLES <= set(definitions(old_file))


KILL = """
import os, signal, sys
sys.path.insert(0, {here!r})
import conftest
from hypo_harness import db, sqlite_backend
real = getattr(sqlite_backend.SqliteFile, {step!r})
def step(self, *a):
    out = real(self, *a) if {after!r} else None
    os.kill(os.getpid(), signal.SIGKILL)
setattr(sqlite_backend.SqliteFile, {step!r}, step)
db.init_db({path!r})
"""


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("step", ["lock", "copy", "publish", "change", "commit"])
def test_hph_r1_a_process_killed_at_any_step_loses_nothing(old_file, step, after):
    before, tables = content(old_file), definitions(old_file)
    out = subprocess.run([sys.executable, "-c", KILL.format(here=HERE, step=step, after=after, path=old_file)], capture_output=True, text=True, timeout=60)
    assert out.returncode == -signal.SIGKILL, out.stderr
    assert content(old_file) == before
    now = set(definitions(old_file))
    assert now == set(tables) or NEW_TABLES <= now                                  # all of the change or none of it
    if NEW_TABLES <= now:
        assert copies(old_file)                                                     # never changed without a finished copy
    for made in copies(old_file):
        if not made.endswith(".partial"):
            assert content(made) == before
    db.init_db(old_file)                                                            # the next start finishes the work
    assert content(old_file) == before and NEW_TABLES <= set(definitions(old_file))
    assert not [c for c in copies(old_file) if c.endswith(".partial")] or step == "copy" or (step, after) == ("publish", False) or not NEW_TABLES - now


def test_hph_r1_many_first_starts_at_once_make_one_copy(old_file):
    before = content(old_file)
    running = [hph("list", "--json", env={"SQLITE_PATH": old_file}, wait=False) for _ in range(4)]
    for p in running:
        out, err = p.communicate(timeout=120)
        assert p.returncode == 0 and len(json.loads(out)) == 60, err
    assert len(copies(old_file)) == 1 and content(old_file) == before


def test_hph_r1_a_file_from_before_the_keyword_index_gets_it_filled(tmp_path):
    path = str(tmp_path / "older.db")
    conn = sqlite3.connect(path)
    conn.executescript(old.SQLITE_SCHEMA.split("CREATE TABLE IF NOT EXISTS hypothesis_embeddings", 1)[0])
    conn.executemany(f"INSERT INTO hypotheses ({', '.join(old.HYPOTHESES)}) VALUES ({', '.join('?' * len(old.HYPOTHESES))})",
                     [r[:1] + (None,) + r[2:] for r in old.rows(5)])
    conn.commit()
    conn.close()
    hits = db.search_hypotheses("Invented study", top_k=5, min_score=-1, db_path=path)
    assert len(hits) == 5 and {h["match"] for h in hits} == {"hybrid"}


# ------------------------------------------------------------------------------------------------ HPH-R1 on PostgreSQL
def test_hph_r1_tables_of_an_older_hph_in_public_are_used_where_they_are(pg_dsn):
    import psycopg

    def everything():
        with psycopg.connect(pg_dsn) as conn:
            return {t: conn.execute(f"SELECT * FROM public.{t} ORDER BY 1").fetchall() for t in ("sessions", "hypotheses", "hypothesis_embeddings")}

    def tables(schema):
        with psycopg.connect(pg_dsn) as conn:
            return {r[0] for r in conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = %s", (schema,))}

    data = old.write_postgres(pg_dsn, 300)
    before = everything()
    env = {"DATABASE_BACKEND": "postgres", "DATABASE_DSN": pg_dsn}
    out = hph("doctor", "--json", env=env)
    checks = {c["check"]: c for c in json.loads(out.stdout)["checks"]}
    assert out.returncode == 0 and checks["database schema"]["detail"].startswith("public"), out.stderr
    assert everything() == before and NEW_TABLES <= tables("public") and tables("hph") == set()
    hits = json.loads(hph("search", old.text_of(data[41]), "--json", env=env).stdout)
    assert hits[0]["id"] == data[41][0] and hits[0]["similarity_score"] > 0.99
    assert hph("db-import", env=env).returncode == 0
    info = json.loads(hph("status", "--json", env=env).stdout)["database"]
    assert info["hypotheses"] == info["embedded"] == 322
    after = everything()
    assert all(set(map(str, before[t])) <= set(map(str, after[t])) for t in before) and tables("hph") == set()


# ------------------------------------------------------------------------------------------------ HPH-R2
def _order(dsn, query):
    hits = db.search_hypotheses(query["q"], top_k=query.get("limit", 10), db_path=dsn, domain=query.get("domain"), status=query.get("status"))
    return [[os.path.basename(h["report_dir"])[:7], h["similarity_score"], h["match"]] for h in hits]


def _load_studies(dsn):
    for path in sorted(glob.glob(os.path.join(ROOT, "researches", "res_0*", "results", "hypothesis_record.json"))):
        if os.path.basename(os.path.dirname(os.path.dirname(path))) in STUDIES:
            db.import_record(json.load(open(path, encoding="utf-8")), dsn)


STUDIES = {os.path.basename(d) for d in glob.glob(os.path.join(ROOT, "researches", "res_0*")) if os.path.isfile(os.path.join(d, "main.pdf"))}


def _same(found, wanted):
    """The same studies in the same order with the same kind of match; the cosine to the last digit that is the same on every processor."""
    assert [h[0] for h in found] == [h[0] for h in wanted] and [h[2] for h in found] == [h[2] for h in wanted]
    assert [h[1] for h in found] == pytest.approx([h[1] for h in wanted], abs=2e-3)


def test_hph_r2_search_order_is_the_one_of_3_0_0(any_dsn):
    _load_studies(any_dsn)
    kind = "sqlite" if any_dsn.startswith("sqlite") else "postgres"
    for query, wanted in zip(GOLDEN["queries"], GOLDEN["fake"][kind]):
        _same(_order(any_dsn, query), wanted)


def _vector_of_3_0_0(kind):
    """The model gives other last digits on another processor, enough to swap two studies that are nearly as close. So the order is checked with the vectors
    that the real model gave when version 3.0.0 wrote the order down; a text that is not among them is a KeyError."""
    return lambda text: np.frombuffer(base64.b64decode(VECTORS[hashlib.sha256(f"{kind}:{text}".encode()).hexdigest()[:16]]), dtype="<f4")


def test_hph_r2_search_order_is_the_one_of_3_0_0_with_the_vectors_of_the_real_model(any_dsn, monkeypatch):
    monkeypatch.setattr(db, "get_embedding", _vector_of_3_0_0("document"))
    monkeypatch.setattr(db, "get_query_embedding", _vector_of_3_0_0("query"))
    monkeypatch.setattr(db, "get_model_id", lambda: "recorded:bge-small-en-v1.5")
    _load_studies(any_dsn)
    kind = "sqlite" if any_dsn.startswith("sqlite") else "postgres"
    for query, wanted in zip(GOLDEN["queries"], GOLDEN["real"][kind]):
        _same(_order(any_dsn, query), wanted)


@pytest.mark.real_model
def test_hph_r2_the_real_model_gives_the_vectors_of_3_0_0(any_dsn, monkeypatch):
    """The other half: what hph sends to the model, and what comes back, is what it was. Every study and every query, as search and import ask for them."""
    asked = []

    def watched(kind, embed):
        def one(text):
            vector = embed(text)
            asked.append(float(vector @ _vector_of_3_0_0(kind)(text)))
            return vector
        return one

    monkeypatch.setattr(db, "get_embedding", watched("document", db.get_embedding))
    monkeypatch.setattr(db, "get_query_embedding", watched("query", db.get_query_embedding))
    _load_studies(any_dsn)
    for query in GOLDEN["queries"]:
        assert _order(any_dsn, query)
    assert len(asked) == len(VECTORS) == 34 and min(asked) > 0.999


def test_hph_r2_a_warm_search_asks_the_database_only_a_few_things(any_dsn):
    """A time depends on the computer and what else runs there, so this counts what a warm search sends."""
    from sqlalchemy import event

    _load_studies(any_dsn)
    db.search_hypotheses("warm up", db_path=any_dsn)
    seen, begun = [], []
    engine = db.database(any_dsn).engine
    event.listen(engine, "before_cursor_execute", lambda conn, cur, sql, *a: seen.append(sql))
    event.listen(engine, "begin", lambda conn: begun.append(1))
    assert db.search_hypotheses("equity crash safe haven", db_path=any_dsn)
    assert len([s for s in seen if not s.startswith("BEGIN")]) <= 6 and len(begun) == 1, seen


def test_hph_r1_a_filtered_search_over_more_rows_than_one_knn_query_can_return(tmp_path):
    path = str(tmp_path / "older.db")
    data = old.write_sqlite(path, 4200)                                             # sqlite-vec answers at most 4096 neighbours at once
    row = next(r for r in data if r[7] == "crypto")
    hits = db.search_hypotheses(old.text_of(row), top_k=3, domain="crypto", db_path=path)
    assert hits[0]["id"] == row[0] and {h["domain"] for h in hits} == {"crypto"}


def test_a_file_can_be_moved_away_while_the_daemon_holds_it(tmp_path):
    path = str(tmp_path / "x.db")
    db.reuse_connections(True)
    db.record_hypothesis("first", "s", "n", "a", "d", db_path=path)
    shutil.move(path, tmp_path / "away.db")
    assert db.list_hypotheses(db_path=path) == []
    shutil.move(tmp_path / "away.db", path)
    assert [h["title"] for h in db.list_hypotheses(db_path=path)] == ["first"]
