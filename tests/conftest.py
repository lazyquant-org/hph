import os
import subprocess
import sys
import time
import uuid
import zlib

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

CONFIG_ENV = ("DATABASE_BACKEND", "DATABASE_DSN", "DATABASE_URL", "DATABASE_DIR", "SQLITE_PATH", "HYPOQ_DB", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER",
              "POSTGRES_PASSWORD", "POSTGRES_DB", "POSTGRES_SSLMODE", "PGPASSWORD", "HPH_EMBEDDING_MODEL", "HPH_ROOT", "HPH_RUN_DIR", "HPH_DAEMON_IDLE_SECS",
              "DTH_BIN", "DTH_HOME", "DH_BIN", "DH_HOME", "NEXT_PUBLIC_DTH_URL", "NEXT_PUBLIC_DH_URL", "HPH_HOST", "HPH_PORT", "HPH_PUBLISHED_HOST", "HPH_DEBUG",
              "DTH_OLD_LAKE", "TECTONIC_BIN", "HPH_PYTHON", "HPH_SCRATCH_DSN", "HPH_PERIOD_FROM", "HPH_PERIOD_TO")


def pytest_configure(config):
    config.addinivalue_line("markers", "real_model: uses the real BAAI/bge-small-en-v1.5 model (downloaded once into the tmp model cache or HPH_TEST_MODEL_CACHE)")


@pytest.fixture(autouse=True)
def hph_env(tmp_path, monkeypatch):
    """Every test gets its own home and state directory, no daemon, and no configuration leaking in from the developer's shell."""
    for name in CONFIG_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HPH_HOME", str(tmp_path / "hph-home"))
    monkeypatch.setenv("HPH_NO_DAEMON", "1")
    monkeypatch.setenv("DTH_NO_DAEMON", "1")                         # a real dth in this environment would leave its own behind
    monkeypatch.setenv("DTH_BIN", str(tmp_path / "no-such-dth"))      # dth is absent unless a test installs a stand-in
    for name in ("dth", "data_harness"):                              # also when `make install` has put the real package into this environment
        monkeypatch.setitem(sys.modules, name, None)
    import hypo_harness.db as db

    db.close_pool()
    yield
    db.reuse_connections(False)


def fake_embedding(text):
    rng = np.random.default_rng(zlib.crc32(text.encode("utf-8")))
    v = rng.normal(size=16).astype("float32")
    return v / np.linalg.norm(v)


@pytest.fixture(autouse=True)
def fake_embeddings(request, monkeypatch):
    """Deterministic embeddings so tests never load a neural model (tests marked real_model use the real one)."""
    if request.node.get_closest_marker("real_model"):
        monkeypatch.setenv("HPH_MODEL_CACHE", os.environ.get("HPH_TEST_MODEL_CACHE") or os.path.join(ROOT, ".pytest_cache", "hph-models"))
        import hypo_harness.embeddings as emb

        try:
            emb.warm()
        except RuntimeError as exc:             # offline machine: the model is the one thing that needs the network
            if os.environ.get("HPH_REQUIRE_MODEL"):
                raise
            pytest.skip(f"embedding model not available: {exc}")
        return
    import hypo_harness.db as db

    monkeypatch.setattr(db, "get_embedding", fake_embedding)
    monkeypatch.setattr(db, "get_query_embedding", fake_embedding)
    monkeypatch.setattr(db, "get_model_id", lambda: "test:fake-16")


@pytest.fixture
def db_path(tmp_path):
    from hypo_harness.db import init_db

    path = str(tmp_path / "test.db")
    init_db(path)
    return path


# ------------------------------------------------------------------------------------------------ PostgreSQL with pgvector, only for tests
def _no_server(why):
    if os.environ.get("HPH_REQUIRE_POSTGRES"):
        pytest.fail(f"HPH_REQUIRE_POSTGRES is set, but there is no server: {why}")
    pytest.skip(f"no PostgreSQL for tests: {why}")


@pytest.fixture(scope="session")
def pg_server():
    """DSN of a server that belongs to the tests: HPH_TEST_POSTGRES_DSN, else a container of the image of docker-compose.yml on a free port."""
    import psycopg

    given = os.environ.get("HPH_TEST_POSTGRES_DSN")
    if given:
        yield given
        return
    compose = open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8").read()
    image = next(line.split("image:", 1)[1].strip() for line in compose.splitlines() if "pgvector/" in line)
    name = f"hph04-tests-{uuid.uuid4().hex[:8]}"
    try:
        if subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=30).returncode:
            _no_server(f"the image {image} is not on this computer (docker pull {image}), and HPH_TEST_POSTGRES_DSN is not set")
        run = subprocess.run(["docker", "run", "--rm", "-d", "--name", name, "--memory", "1g", "-p", "127.0.0.1::5432", "-e", "POSTGRES_USER=lazyquant",
                              "-e", "POSTGRES_PASSWORD=test-only", "-e", "POSTGRES_DB=lazyquant", image], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        _no_server(f"docker: {type(exc).__name__}")
    if run.returncode:
        _no_server(run.stderr.strip()[:200])
    try:
        port = subprocess.run(["docker", "port", name, "5432"], capture_output=True, text=True, timeout=30, check=True).stdout.split(":")[-1].strip()
        dsn = f"postgresql://lazyquant:test-only@127.0.0.1:{port}/lazyquant"
        end = time.monotonic() + 60
        while True:
            try:
                psycopg.connect(dsn, connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.3)
        yield dsn
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)


@pytest.fixture
def pg_dsn(pg_server):
    """A fresh, empty database; dropped at the end."""
    import psycopg

    name = f"t_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(pg_server, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")
    yield pg_server.rsplit("/", 1)[0] + "/" + name
    from hypo_harness import db

    db.close_pool()
    with psycopg.connect(pg_server, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture(params=["sqlite", "postgres"])
def any_dsn(request, tmp_path):
    """The same test on both backends: a DSN of an empty database."""
    if request.param == "sqlite":
        return f"sqlite:///{tmp_path / 'any.db'}"
    return request.getfixturevalue("pg_dsn")
