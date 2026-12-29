"""One test or more per rule of the database contract that dth, hph and fsh share: DB-1 to DB-7 (docs/CONFIGURATION.md)."""
import ast
import glob
import json
import os
import re
import sqlite3
import stat

import pytest

import version_3_0_0 as old
from hph_process import HERE, hph
from hypo_harness import api, cli, config, db

ROOT = os.path.dirname(HERE)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home where nothing is set: DB-4 decides alone."""
    monkeypatch.delenv("HPH_HOME")
    return tmp_path / "home"


def make(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    old.write_sqlite(str(path), 3)
    return path


# ------------------------------------------------------------------------------------------------ DB-1
@pytest.mark.parametrize("value,kind", [("", "sqlite"), ("sqlite", "sqlite"), ("SQLite", "sqlite"), ("postgres", "postgres"), ("postgresql", "postgres"), ("pg", "postgres"), (" PG ", "postgres")])
def test_db_1_names_of_the_backend(value, kind, monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", value)
    assert config.backend() == kind


def test_db_1_anything_else_is_one_clear_error_line():
    out = hph("list", env={"DATABASE_BACKEND": "mysql"})
    assert out.returncode != 0 and out.stdout == ""
    assert out.stderr.strip().splitlines() == ["hph: DATABASE_BACKEND must be 'sqlite' or 'postgres', got 'mysql'"]


# ------------------------------------------------------------------------------------------------ DB-2
def test_db_2_the_default_is_hph_db_in_a_private_folder(home, monkeypatch):
    before = os.umask(0)
    try:
        db.init_db()
    finally:
        os.umask(before)
    path = home / ".lazyquant" / "db" / "hph.db"
    assert config.sqlite_path() == str(path) and path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700 and stat.S_IMODE(path.parent.parent.stat().st_mode) == 0o700


def test_db_2_database_dir_names_the_folder(home, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_DIR", str(tmp_path / "mine"))
    db.init_db()
    assert (tmp_path / "mine" / "hph.db").is_file() and not (home / ".lazyquant").exists()
    monkeypatch.setenv("DATABASE_DIR", "~/other")
    assert config.sqlite_path() == str(home / "other" / "hph.db")


def test_db_2_the_mode_of_an_existing_folder_is_kept(home, monkeypatch, tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared").chmod(0o755)
    monkeypatch.setenv("DATABASE_DIR", str(tmp_path / "shared"))
    db.init_db()
    assert stat.S_IMODE((tmp_path / "shared").stat().st_mode) == 0o755


# ------------------------------------------------------------------------------------------------ DB-3
def test_db_3_the_dsn_from_its_parts(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    assert config.dsn() == "postgresql://lazyquant@127.0.0.1:5432/lazyquant"
    for k, v in {"HOST": "pg.internal", "PORT": "6543", "USER": "quant", "PASSWORD": "p@ss/w:rd#1", "DB": "research", "SSLMODE": "require"}.items():
        monkeypatch.setenv(f"POSTGRES_{k}", v)
    assert config.dsn() == "postgresql://quant:p%40ss%2Fw%3Ard%231@pg.internal:6543/research?sslmode=require"
    monkeypatch.setenv("DATABASE_DSN", "postgresql://a@b/c")
    assert config.dsn() == "postgresql://a@b/c"


def test_db_3_hph_makes_its_own_schema_and_touches_no_other(pg_dsn):
    import psycopg

    def others():
        with psycopg.connect(pg_dsn) as conn:
            return conn.execute("""SELECT n.nspname, c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                                   WHERE n.nspname IN ('dth', 'fsh', 'public') ORDER BY 1, 2""").fetchall(), conn.execute("SELECT * FROM dth.hypotheses").fetchall()

    with psycopg.connect(pg_dsn) as conn:
        conn.execute("CREATE SCHEMA dth; CREATE TABLE dth.sources (id int); CREATE TABLE dth.hypotheses (id int, title text); INSERT INTO dth.hypotheses VALUES (1, 'theirs');"
                     "CREATE SCHEMA fsh; CREATE TABLE fsh.hypotheses (id int, title text); CREATE TABLE public.sessions (mine int)")
    before = others()
    db.record_hypothesis("ours", "s", "n", "a", "d", session_id="s1", db_path=pg_dsn)
    assert [h["title"] for h in db.list_hypotheses(db_path=pg_dsn)] == ["ours"]
    assert others() == before
    assert db.describe(pg_dsn)["schema"] == "hph"


# ------------------------------------------------------------------------------------------------ DB-4: first match wins
def test_db_4_order_of_the_places(home, monkeypatch, tmp_path):
    default, older = home / ".lazyquant" / "db" / "hph.db", home / ".cache" / "equitysi-hph" / "hph.db"
    assert config.sqlite_path() == str(default)                                     # 6. a new file in the default folder
    make(older)
    assert config.sqlite_path() == str(older)                                       # 5. the older default place
    make(default)
    assert config.sqlite_path() == str(default)                                     # 4. an existing file in the default folder
    steps = [("DATABASE_DIR", tmp_path / "dir", tmp_path / "dir" / "hph.db"), ("HPH_HOME", tmp_path / "state", tmp_path / "state" / "hph.db"),
             ("HYPOQ_DB", tmp_path / "a.db", tmp_path / "a.db"), ("SQLITE_PATH", tmp_path / "b.db", tmp_path / "b.db"),
             ("DATABASE_DSN", f"sqlite:///{tmp_path / 'c.db'}", tmp_path / "c.db")]
    for name, value, wanted in steps:                                               # each one wins over all before it, whether its file exists or not
        monkeypatch.setenv(name, str(value))
        assert (config.sqlite_path(), config.sqlite_choice().why) == (str(wanted), name)


def test_db_4_an_older_file_is_used_where_it_is(home):
    older = make(home / ".cache" / "equitysi-hph" / "hph.db")
    out = hph("list", "--json")
    assert len(json.loads(out.stdout)) == 3, out.stderr
    assert older.is_file() and not (home / ".lazyquant").exists()                   # not moved, not copied to the new place


def test_db_4_doctor_says_which_of_two_files_is_used(home):
    older, default = make(home / ".cache" / "equitysi-hph" / "hph.db"), make(home / ".lazyquant" / "db" / "hph.db")
    before = older.read_bytes()
    out = hph("doctor").stdout
    line = next(x for x in out.splitlines() if "database file" in x)
    assert "default folder" in line and f"NOT used, but there: {older}" in line and str(default) in out
    assert older.read_bytes() == before
    assert str(older) in hph("status").stdout


# ------------------------------------------------------------------------------------------------ DB-5
@pytest.mark.parametrize("sql", ["CREATE TABLE sources (id INTEGER)", "CREATE TABLE hypotheses (id INTEGER, name TEXT)",
                                 "CREATE TABLE sessions (id INTEGER, user TEXT)", "CREATE TABLE collection_runs (id INTEGER); CREATE TABLE sessions (session_id TEXT)"])
def test_db_5_a_file_of_another_tool_is_refused_and_not_touched(tmp_path, sql):
    path = tmp_path / "dth.db"
    conn = sqlite3.connect(path)
    conn.executescript(sql + "; INSERT INTO " + re.search(r"TABLE (\w+)", sql).group(1) + " DEFAULT VALUES;")
    conn.close()
    before = path.read_bytes()
    out = hph("list", env={"SQLITE_PATH": path})
    assert out.returncode != 0 and "holds the tables of another program" in out.stderr and "Traceback" not in out.stderr
    assert path.read_bytes() == before and os.listdir(tmp_path).count("dth.db") == 1 and not glob.glob(f"{path}.*")


def test_db_5_a_file_that_is_no_database_is_refused(tmp_path):
    path = tmp_path / "notes.db"
    path.write_text("these are my notes " * 100)
    out = hph("list", env={"SQLITE_PATH": path})
    assert out.returncode != 0 and "is not a SQLite database" in out.stderr and path.read_text().startswith("these are my notes")


# ------------------------------------------------------------------------------------------------ DB-6
def test_db_6_sqlalchemy_is_the_one_interface_and_each_backend_one_module():
    src = os.path.join(ROOT, "src", "hypo_harness")
    drivers = {"sqlite3": {"sqlite_backend.py"}, "sqlite_vec": {"sqlite_backend.py"}, "psycopg": {"postgres_backend.py"}}
    for path in glob.glob(os.path.join(src, "*.py")):
        for node in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for name in names:
                allowed = drivers.get(name.split(".")[0])
                assert allowed is None or os.path.basename(path) in allowed, f"{path} imports {name}"
    text = open(os.path.join(src, "db.py"), encoding="utf-8").read()
    for word in ("PRAGMA", "sqlite_master", "fts5", "bm25", "vec0", "<=>", "tsvector", "search_path", "pg_"):
        assert word not in text, f"db.py knows a backend: {word}"


def test_db_6_both_backends_have_the_same_functions():
    from hypo_harness import postgres_backend, sqlite_backend

    used = {n.attr for n in ast.walk(ast.parse(open(os.path.join(ROOT, "src", "hypo_harness", "db.py"), encoding="utf-8").read()))
            if isinstance(n, ast.Attribute) and (isinstance(n.value, ast.Name) and n.value.id == "backend" or isinstance(n.value, ast.Attribute) and n.value.attr == "backend")}
    assert {"make_engine", "prepare", "vector_hits", "keyword_hits", "store_vector"} <= used
    for name in used:
        assert hasattr(sqlite_backend, name) and hasattr(postgres_backend, name), name


def test_db_6_the_same_calls_give_the_same_rows_on_both_backends(any_dsn):
    db.create_session("s1", ["claude"], topic="t", db_path=any_dsn)
    db.create_session("s1", ["claude", "codex"], topic="again", db_path=any_dsn)
    a = db.upsert_hypothesis("One", any_dsn, statement="s", null_hypothesis="n", alt_hypothesis="a", domain="Macro", status="pending", session_id="s1", metric_value=0.1 + 0.2)
    b = db.upsert_hypothesis("Two", any_dsn, statement="s", null_hypothesis="n", alt_hypothesis="a", domain="crypto", status="ACCEPTED", report_dir="researches/x")
    assert db.upsert_hypothesis("One", any_dsn, status="REJECTED", p_value=0.5, summary_findings=None) == a != b
    one = db.get_hypothesis(a, any_dsn)
    assert one["status"] == "REJECTED" and one["metric_value"] == 0.1 + 0.2 and one["p_value"] == 0.5 and one["confidence_level"] == 0.95 and isinstance(one["created_at"], str)
    assert [h["id"] for h in db.list_hypotheses(db_path=any_dsn)] == [b, a]
    assert [h["id"] for h in db.list_hypotheses(domain="MACRO", status="rejected", db_path=any_dsn)] == [a]
    assert db.status_by_report_dir("researches/x", any_dsn) == "ACCEPTED" and db.status_by_report_dir("no", any_dsn) is None
    assert db.get_hypothesis(99, any_dsn) is None and db.find_hypothesis_id_by_title("Two", any_dsn) == b
    db.record_experiment(a, "s1", "x", "p.py", 1.5, {"k": 1}, db_path=any_dsn)
    db.replace_experiments(a, "s1", "x", "p.py", {"k": 2}, db_path=any_dsn)
    with db.reading(any_dsn) as conn:
        from sqlalchemy import text

        assert conn.execute(text("SELECT metrics_json FROM experiments")).scalars().all() == ['{"k": 2}']
        assert conn.execute(text("SELECT topic FROM sessions")).scalars().all() == ["again"]
    with pytest.raises(Exception), db.writing(any_dsn) as conn:                     # one transaction: all of it or nothing
        conn.execute(text("UPDATE hypotheses SET title = 'lost'"))
        conn.execute(text("INSERT INTO hypotheses (title) VALUES (NULL)"))
    assert db.get_hypothesis(b, any_dsn)["title"] == "Two"


# ------------------------------------------------------------------------------------------------ DB-7
SECRETS = ["hunter2secret", "p@ss/w:rd#1", "with space%", "ü?&=x"]
COMMANDS = [["status"], ["status", "--json"], ["doctor"], ["doctor", "--json"], ["list"], ["search", "x"], ["show", "1"], ["audit"], ["db-import"], ["db-migrate"], ["db-export"],
            ["api", "status"], ["api", "hypotheses"], ["api", "search", '{"q": "x"}'], ["run", "--agent", "claude", "--topic", "t"]]


def _shown(text, secret):
    from urllib.parse import quote, unquote

    return [form for form in {secret, quote(secret, safe=""), unquote(secret)} if form in text]


@pytest.mark.parametrize("secret", SECRETS)
@pytest.mark.parametrize("way", ["parts", "dsn", "dsn-raw", "query", "not-used"])
def test_db_7_no_command_or_answer_shows_the_password(secret, way, monkeypatch, capsys, tmp_path):
    from urllib.parse import quote

    from hypo_harness import harness

    monkeypatch.setattr(harness, "RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("PGCONNECT_TIMEOUT", "2")
    monkeypatch.setenv("HPH_DEBUG", "1")
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite" if way == "not-used" else "postgres")
    if way == "parts":
        for k, v in {"PORT": "1", "PASSWORD": secret}.items():
            monkeypatch.setenv(f"POSTGRES_{k}", v)
    elif way == "query":
        monkeypatch.setenv("DATABASE_DSN", f"postgresql://quant@127.0.0.1:1/x?password={quote(secret, safe='')}")
    else:
        monkeypatch.setenv("DATABASE_DSN", f"postgresql://quant:{quote(secret, safe='') if way == 'dsn' else secret}@127.0.0.1:1/x")
    for argv in COMMANDS:
        try:
            cli.run(argv)
        except SystemExit:
            pass
        out = capsys.readouterr()
        assert not _shown(out.out + out.err, secret), argv


def test_db_7_a_wrong_password_is_not_repeated_by_the_server_error(pg_server):
    from urllib.parse import urlsplit

    at = urlsplit(pg_server)
    out = hph("list", env={"DATABASE_BACKEND": "postgres", "DATABASE_DSN": f"postgresql://{at.username}:wrong-hunter2@{at.hostname}:{at.port}{at.path}"})
    assert out.returncode != 0 and "PostgreSQL does not let hph in" in out.stderr and "hunter2" not in out.stdout + out.stderr


def test_db_7_the_daemon_log_shows_no_password(monkeypatch, tmp_path, capsys):
    from hypo_harness import daemon

    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_DSN", "postgresql://quant:hunter2secret@127.0.0.1:1/x")
    monkeypatch.setenv("PGCONNECT_TIMEOUT", "2")
    server = daemon.Server(tmp_path / "run", idle=1, warm_model=False)
    server.warm()
    resp = server._execute({"argv": ["list"], "cwd": str(tmp_path), "env": dict(os.environ)})
    out = capsys.readouterr()
    assert "database not ready" in out.err and "hunter2secret" not in out.out + out.err + json.dumps(resp)


def test_older_postgres_defaults_are_named_when_they_may_be_the_reason(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("POSTGRES_PORT", "1")
    monkeypatch.setenv("PGCONNECT_TIMEOUT", "2")
    error = api.call("hypotheses", {})["error"]
    assert "POSTGRES_USER=hph POSTGRES_DB=hph" in error and "MIGRATION" in error
    monkeypatch.setenv("POSTGRES_USER", "me")
    monkeypatch.setenv("POSTGRES_DB", "mine")
    assert "POSTGRES_USER=hph" not in api.call("hypotheses", {})["error"]
