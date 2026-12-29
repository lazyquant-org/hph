import pytest

from hypo_harness import config


def test_defaults_are_sqlite_in_the_state_directory(tmp_path):
    assert config.backend() == "sqlite"
    assert config.sqlite_path() == str(tmp_path / "hph-home" / "hph.db")
    assert config.dsn() == f"sqlite:///{tmp_path / 'hph-home' / 'hph.db'}"
    assert config.embedding_model() == "BAAI/bge-small-en-v1.5"


def test_default_home_is_the_equitysi_hph_cache(monkeypatch):
    monkeypatch.delenv("HPH_HOME")
    assert str(config.home()).endswith("/.cache/equitysi-hph")
    assert str(config.run_dir()).endswith("/.cache/equitysi-hph/run")


def test_sqlite_path_precedence(monkeypatch, tmp_path):
    monkeypatch.setenv("HYPOQ_DB", str(tmp_path / "legacy.db"))
    assert config.sqlite_path() == str(tmp_path / "legacy.db")          # legacy variable honoured
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "new.db"))
    assert config.sqlite_path() == str(tmp_path / "new.db")             # the new one wins
    assert config.dsn() == f"sqlite:///{tmp_path / 'new.db'}"


def test_explicit_dsn_wins_over_everything(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("POSTGRES_HOST", "ignored")
    monkeypatch.setenv("DATABASE_DSN", "postgresql://u:p@db.example:6543/x")
    assert config.dsn() == "postgresql://u:p@db.example:6543/x"


# ------------------------------------------------------------------------------------------------ DB-1: DATABASE_BACKEND decides, as in dth and fsh
SQLITE_DSN, POSTGRES_DSN = "sqlite:////data/mine.db", "postgresql://u:hunter2secret@h:5/d"
PARTS_DSN = "postgresql://lazyquant@127.0.0.1:5432/lazyquant"
PAIRS = [                                                   # DATABASE_BACKEND, DSN -> the backend, the database (None: the default file), the setting to change
    (None, None, "sqlite", None, None),
    (None, SQLITE_DSN, "sqlite", SQLITE_DSN, None),
    (None, POSTGRES_DSN, "sqlite", None, "set DATABASE_BACKEND=postgres"),
    ("sqlite", None, "sqlite", None, None),
    ("sqlite", SQLITE_DSN, "sqlite", SQLITE_DSN, None),
    ("sqlite", POSTGRES_DSN, "sqlite", None, "set DATABASE_BACKEND=postgres"),
    ("postgres", None, "postgres", PARTS_DSN, None),
    ("postgres", SQLITE_DSN, "postgres", PARTS_DSN, "DATABASE_BACKEND is postgres"),
    ("postgres", POSTGRES_DSN, "postgres", POSTGRES_DSN, None),
]


@pytest.mark.parametrize("name", ["DATABASE_DSN", "DATABASE_URL"])
@pytest.mark.parametrize("backend, given, kind, used, advice", PAIRS)
def test_every_pair_of_backend_and_dsn(name, backend, given, kind, used, advice, tmp_path):
    env = {"HPH_HOME": str(tmp_path), **({"DATABASE_BACKEND": backend} if backend else {}), **({name: given} if given else {})}
    assert (config.backend(env), config.dsn(env)) == (kind, used or f"sqlite:///{tmp_path / 'hph.db'}")
    said = config.unused_dsn(env)
    if advice is None:
        assert said == ""
    else:
        assert said.startswith(f"{name} names ") and "is not used" in said and advice in said and "\n" not in said
        assert "hunter2secret" not in said and given not in said


def test_a_dsn_that_is_not_used_is_not_checked_and_its_password_is_never_shown():
    env = {"DATABASE_DSN": "postgresql://u:hun/ter2#sec@ret@h:x/d"}               # no valid address: with DATABASE_BACKEND=postgres that is an error
    assert config.backend(env) == "sqlite" and "ter2" not in config.dsn(env) + config.unused_dsn(env)
    with pytest.raises(config.ConfigError, match="no valid URL") as exc:
        config.dsn({**env, "DATABASE_BACKEND": "postgres"})
    assert "ter2" not in str(exc.value)


@pytest.mark.parametrize("backend", ["", "sqlite", "postgres"])
def test_a_dsn_of_no_known_kind_is_an_error_with_every_backend(backend):
    for given in ("mysql://u:hunter2secret@h/d", "host=h user=u password=hunter2secret"):
        with pytest.raises(config.ConfigError) as exc:
            config.dsn({"DATABASE_BACKEND": backend, "DATABASE_DSN": given})
        assert "hunter2secret" not in str(exc.value)
        assert config.unused_dsn({"DATABASE_BACKEND": backend, "DATABASE_DSN": given}) == ""      # the error says it


def test_the_scheme_is_read_as_dth_reads_it():
    env = {"DATABASE_BACKEND": "pg", "DATABASE_DSN": "PostgreSQL://u@h/d"}
    assert config.parse_dsn(config.dsn(env)) == ("postgres", "postgresql://u@h/d")
    assert config.unused_dsn({"DATABASE_DSN": "PostgreSQL://u@h/d"})


# ------------------------------------------------------------------------------------------------ the link to the dashboard of dth
@pytest.mark.parametrize("env, url", [
    ({}, "http://localhost:9876"),
    ({"NEXT_PUBLIC_DTH_URL": " "}, "http://localhost:9876"),
    ({"NEXT_PUBLIC_DH_URL": "http://older.example.test"}, "http://older.example.test"),
    ({"NEXT_PUBLIC_DH_URL": "http://older.example.test", "NEXT_PUBLIC_DTH_URL": "http://dth.example.test"}, "http://dth.example.test"),
])
def test_the_link_to_dth(env, url):
    assert config.dth_url(env) == url


def test_postgres_dsn_defaults(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    assert config.dsn() == "postgresql://lazyquant@127.0.0.1:5432/lazyquant"


def test_postgres_dsn_from_parts_quotes_special_characters(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("POSTGRES_HOST", "pg.internal")
    monkeypatch.setenv("POSTGRES_PORT", "6543")
    monkeypatch.setenv("POSTGRES_USER", "quant")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss/w:rd#1")
    monkeypatch.setenv("POSTGRES_DB", "research")
    monkeypatch.setenv("POSTGRES_SSLMODE", "require")
    assert config.dsn() == "postgresql://quant:p%40ss%2Fw%3Ard%231@pg.internal:6543/research?sslmode=require"
    from urllib.parse import urlsplit

    parts = urlsplit(config.dsn())
    assert parts.password == "p%40ss%2Fw%3Ard%231" and parts.hostname == "pg.internal" and parts.port == 6543


def test_backend_value_is_validated(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "mysql")
    with pytest.raises(config.ConfigError, match="sqlite' or 'postgres"):
        config.backend()


def test_postgres_port_must_be_numeric(monkeypatch):
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("POSTGRES_PORT", "five")
    with pytest.raises(config.ConfigError, match="POSTGRES_PORT"):
        config.dsn()


@pytest.mark.parametrize("value,expected", [
    ("sqlite:////abs/path/x.db", ("sqlite", "/abs/path/x.db")),
    ("sqlite:///rel/x.db", ("sqlite", "rel/x.db")),
    ("sqlite://x.db", ("sqlite", "x.db")),
    ("plain.db", ("sqlite", "plain.db")),
    ("postgresql://u@h/db", ("postgres", "postgresql://u@h/db")),
    ("postgres://u@h/db", ("postgres", "postgres://u@h/db")),
])
def test_parse_dsn(value, expected):
    assert config.parse_dsn(value) == expected


def test_parse_dsn_rejects_unknown_schemes():
    with pytest.raises(config.ConfigError):
        config.parse_dsn("mysql://u:secret@h/db")


def test_redact_hides_the_password_only():
    assert config.redact("postgresql://quant:s3cret@pg:5432/db?sslmode=require") == "postgresql://quant:***@pg:5432/db?sslmode=require"
    assert config.redact("postgresql://quant@pg/db") == "postgresql://quant@pg/db"
    assert config.redact("sqlite:////x/y.db") == "sqlite:////x/y.db"
    assert "s3cret" not in config.redact("postgresql://u:s3cret@[::1]:5432/db")


def test_daemon_and_web_settings(monkeypatch):
    assert not config.daemon_disabled() is False or config.daemon_disabled()      # conftest sets HPH_NO_DAEMON=1
    monkeypatch.delenv("HPH_NO_DAEMON")
    assert config.daemon_disabled() is False and config.daemon_idle_secs() == 1800
    monkeypatch.setenv("HPH_DAEMON_IDLE_SECS", "42")
    assert config.daemon_idle_secs() == 42
    monkeypatch.setenv("HPH_DAEMON_IDLE_SECS", "nonsense")
    assert config.daemon_idle_secs() == 1800
    assert config.web_settings() == ("127.0.0.1", 9877)
    monkeypatch.setenv("HPH_PORT", "9000")
    monkeypatch.setenv("HPH_HOST", "0.0.0.0")
    assert config.web_settings() == ("0.0.0.0", 9000)
    monkeypatch.setenv("HPH_HOST", " ")                                           # empty counts as not set
    assert config.web_settings() == ("127.0.0.1", 9000)
    monkeypatch.setenv("HPH_PORT", "70000")
    with pytest.raises(config.ConfigError):
        config.web_settings()


def _listens_on(monkeypatch, *argv):
    """The address that `hph web <argv>` gives to the server, and what it prints. No server is started."""
    from hypo_harness import cli, webstack

    seen, printed = [], []
    monkeypatch.setattr(webstack, "_node_command", lambda host, port, dev, log: (seen.append(host) or ["true"], "."))
    monkeypatch.setattr(webstack, "_in_use", lambda port: False)
    monkeypatch.setattr(webstack.shutil, "which", lambda name: name)
    monkeypatch.setattr(webstack.signal, "signal", lambda *a: None)
    monkeypatch.setattr("builtins.print", lambda *a, **k: printed.append(" ".join(map(str, a))))
    assert cli.main(["web", *argv]) == 0
    return seen[0], "\n".join(printed)


def test_hph_web_is_for_this_computer_unless_the_setting_or_the_option_opens_it(monkeypatch):
    assert _listens_on(monkeypatch)[0] == "127.0.0.1"
    assert _listens_on(monkeypatch, "--host", "0.0.0.0")[0] == "0.0.0.0"
    monkeypatch.setenv("HPH_HOST", "0.0.0.0")
    assert _listens_on(monkeypatch)[0] == "0.0.0.0"
    assert _listens_on(monkeypatch, "--host", "127.0.0.1")[0] == "127.0.0.1"      # the option wins over the setting


@pytest.mark.parametrize("host, is_open", [("127.0.0.1", False), ("localhost", False), ("::1", False), ("0.0.0.0", True), ("::", True), ("192.0.2.7", True)])
def test_hph_web_says_that_there_is_no_login_when_others_can_reach_it(monkeypatch, host, is_open):
    assert ("no login" in _listens_on(monkeypatch, "--host", host)[1]) is is_open


def test_a_key_value_dsn_is_refused_without_repeating_it():
    with pytest.raises(config.ConfigError) as exc:
        config.parse_dsn("host=h user=u password=s3cret dbname=d")
    assert "s3cret" not in str(exc.value) and "must be a URL" in str(exc.value)


def test_dsn_builds_the_database_the_code_opens(monkeypatch, tmp_path):
    from hypo_harness import db

    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "sub" / "x.db"))
    db.init_db()
    assert (tmp_path / "sub" / "x.db").exists()
