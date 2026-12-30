"""Environment configuration. Standard library only; every value is read when asked for, never at import time.

The database settings are the contract that dth, hph and fsh share (rules DB-1 to DB-7, docs/CONFIGURATION.md):

    DATABASE_BACKEND   sqlite (default) | postgres (also: postgresql, pg). It alone decides the backend
    DATABASE_DSN       explicit DSN (sqlite:///<path> or postgresql://...). Wins over everything below; one of the other backend is not used
    DATABASE_DIR       folder of the SQLite files of the three tools (default ~/.lazyquant/db); the file of this one is hph.db
    POSTGRES_HOST / POSTGRES_PORT / POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB / POSTGRES_SSLMODE    (user and database default to lazyquant)

Settings of hph alone:

    SQLITE_PATH, HYPOQ_DB    the SQLite file (older variables, still honoured)
    HPH_PYTHON            the Python that `hph recheck` runs a pipeline with (default: the one the study was saved with)
    HPH_HOME              state directory (default ~/.cache/equitysi-hph): model cache, daemon socket; when it is set, the database is in it too
    HPH_EMBEDDING_MODEL   fastembed model (default BAAI/bge-small-en-v1.5)
    HPH_NO_DAEMON / HPH_DAEMON_IDLE_SECS
    HPH_HOST / HPH_PORT   where the dashboard listens (default 127.0.0.1:9877, this computer only; HPH_HOST=0.0.0.0 opens it to the network, without a login)
    HPH_PUBLISHED_HOST    the names it answers at besides localhost, addresses and HPH_HOST, with a comma between two (read by web/address.mjs)
    DTH_BIN / DTH_HOME / NEXT_PUBLIC_DTH_URL    where dth is; the older DH_BIN / DH_HOME / NEXT_PUBLIC_DH_URL are read when these are not set
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote, unquote, urlsplit

DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_DTH_URL = "http://localhost:9876"        # where dth answers with its own defaults; compose.traefik.yaml has the name behind Traefik
DEFAULT_HOST, DEFAULT_PORT = "127.0.0.1", 9877
SQLITE_BACKEND, POSTGRES_BACKEND = "sqlite", "postgres"
DB_FILE = "hph.db"
DEFAULT_POSTGRES_NAME = "lazyquant"        # user and database (DB-3)
OLDER_POSTGRES_NAME = "hph"                # what both defaulted to up to version 3.0


class ConfigError(ValueError):
    """An environment variable combination that cannot work (reported as one line by the CLI)."""


def _env(name: str, env=None) -> str:
    return ((os.environ if env is None else env).get(name) or "").strip()


# ------------------------------------------------------------------------------------------------ directories
def home(env=None) -> Path:
    raw = _env("HPH_HOME", env)
    return Path(raw).expanduser() if raw else Path.home() / ".cache" / "equitysi-hph"


def run_dir(env=None) -> Path:
    raw = _env("HPH_RUN_DIR", env)
    return Path(raw).expanduser() if raw else home(env) / "run"


def model_cache_dir(env=None) -> Path:
    raw = _env("HPH_MODEL_CACHE", env)
    return Path(raw).expanduser() if raw else home(env) / "models"


def repo_root(env=None) -> Path:
    """The checkout that holds researches/, templates/ and skills/: HPH_ROOT, else the source tree of this package, else the current directory or a parent."""
    raw = _env("HPH_ROOT", env)
    if raw:
        return Path(raw).expanduser().resolve()
    here = Path(__file__).resolve().parents[2]
    if (here / "researches").is_dir():
        return here
    for p in (Path.cwd(), *Path.cwd().parents):
        if (p / "researches").is_dir():
            return p
    return here


def holds_lake(folder: Path) -> bool:
    """Is there a data lake in this folder? An empty one, or one with only a cache or a daemon socket, is none. The same rule as `dth.paths.holds_lake`."""
    try:
        with os.scandir(folder / "data") as entries:
            return any(not e.name.startswith(".") for e in entries)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:                                          # there, but not readable
        return True


def dth_home(env=None) -> Path:
    """The folder of the data lake, chosen as dth chooses it: DTH_HOME (older: DH_HOME), else the older default place when it holds a lake, else the new one."""
    raw = _env("DTH_HOME", env) or _env("DH_HOME", env)
    if raw:
        return Path(raw).expanduser()
    older = Path.home() / ".cache" / "equitysi-dh"
    return older if holds_lake(older) else Path.home() / ".lazyquant" / "dth"


def pipeline_python(env=None) -> str:
    return _env("HPH_PYTHON", env)


def tectonic(env=None) -> str | None:
    """The program that builds the papers: TECTONIC_BIN, else `tectonic` on PATH. None when there is none."""
    return shutil.which(_env("TECTONIC_BIN", env) or "tectonic")


def scratch_database(env=None) -> bool:
    """True in the pipeline that `hph recheck` runs in a copy of its study."""
    return bool(_env("HPH_SCRATCH_DSN", env))


def dth_url(env=None) -> str:
    return _env("NEXT_PUBLIC_DTH_URL", env) or _env("NEXT_PUBLIC_DH_URL", env) or DEFAULT_DTH_URL


# ------------------------------------------------------------------------------------------------ database
def _given_dsn(env=None) -> tuple[str, str]:
    """-> (variable, DSN) as it is set, whichever backend it is for; two empty words when there is none.

    HPH_SCRATCH_DSN is set by `hph recheck` alone, for the pipeline it runs in a copy. It is no DATABASE_* variable, because dth reads those too."""
    return next(((n, _env(n, env)) for n in ("HPH_SCRATCH_DSN", "DATABASE_DSN", "DATABASE_URL") if _env(n, env)), ("", ""))


def _explicit_dsn(env=None) -> tuple[str, str]:
    """-> (variable, DSN) when the one that is set is for the backend in use."""
    name, raw = _given_dsn(env)
    return (name, raw) if raw and _dsn_backend(raw) == backend(env) else ("", "")


def backend(env=None) -> str:
    """The configured backend (DB-1), as dth and fsh choose it: DATABASE_BACKEND alone decides, never the scheme of a DSN."""
    declared = _env("DATABASE_BACKEND", env).lower() or SQLITE_BACKEND
    if declared in ("postgresql", "pg"):
        declared = POSTGRES_BACKEND
    if declared not in (SQLITE_BACKEND, POSTGRES_BACKEND):
        raise ConfigError(f"DATABASE_BACKEND must be 'sqlite' or 'postgres', got {declared!r}")
    scratch = _env("HPH_SCRATCH_DSN", env)
    return _dsn_backend(scratch) if scratch else declared


def unused_dsn(env=None) -> str:
    """One line for a person whose DSN is for the other backend: it names the setting and never the value. Empty when there is nothing to say; never raises."""
    name, raw = _given_dsn(env)
    try:
        if not raw or _dsn_backend(raw) == backend(env):
            return ""
    except ConfigError:                                      # said where the database is opened
        return ""
    if backend(env) == SQLITE_BACKEND:
        return f"{name} names PostgreSQL and is not used: set DATABASE_BACKEND=postgres to use it"
    return f"{name} names a SQLite file and is not used: DATABASE_BACKEND is postgres"


def default_database_dir() -> Path:
    return Path.home() / ".lazyquant" / "db"


def older_sqlite_path() -> Path:
    """Where version 3.0 and before kept the database when nothing was set."""
    return Path.home() / ".cache" / "equitysi-hph" / DB_FILE


class SqliteChoice(NamedTuple):
    path: str
    why: str


def sqlite_choice(env=None) -> SqliteChoice:
    """Which SQLite file, first match wins (DB-4). An older file is used where it is: nothing here moves, copies or deletes one."""
    name, explicit = _explicit_dsn(env)
    if explicit and _dsn_backend(explicit) == SQLITE_BACKEND:
        return SqliteChoice(parse_dsn(explicit)[1], name)
    for name in ("SQLITE_PATH", "HYPOQ_DB"):
        if _env(name, env):
            return SqliteChoice(str(Path(_env(name, env)).expanduser()), name)
    if _env("HPH_HOME", env):
        return SqliteChoice(str(home(env) / DB_FILE), "HPH_HOME")
    if _env("DATABASE_DIR", env):
        return SqliteChoice(str(Path(_env("DATABASE_DIR", env)).expanduser() / DB_FILE), "DATABASE_DIR")
    default, older = default_database_dir() / DB_FILE, older_sqlite_path()
    if default.is_file():
        return SqliteChoice(str(default), "the default folder")
    if older.is_file():
        return SqliteChoice(str(older), "the older default place, used where it is")
    return SqliteChoice(str(default), "the default folder, a new file")


def sqlite_path(env=None) -> str:
    return sqlite_choice(env).path


def other_sqlite_files(env=None) -> list[str]:
    """The files at the two default places that exist and are NOT the one in use: `hph doctor` names them, so nobody searches in the wrong one."""
    used = os.path.realpath(sqlite_path(env))
    return [str(p) for p in (default_database_dir() / DB_FILE, older_sqlite_path()) if p.is_file() and os.path.realpath(p) != used]


def postgres_defaults_used(env=None) -> list[str]:
    """Which of POSTGRES_USER / POSTGRES_DB fall back to the default, whose value changed from hph to lazyquant after version 3.0."""
    if _explicit_dsn(env)[1]:
        return []
    return [name for name in ("POSTGRES_USER", "POSTGRES_DB") if not _env(name, env)]


def older_postgres_hint(target: str, env=None) -> str:
    """One sentence for a person whose setup leaned on the older defaults; empty when nothing was left to a default, or `target` was given in full."""
    names = postgres_defaults_used(env)
    if not names or target != postgres_dsn(env):
        return ""
    return (f"{' and '.join(names)} not set: '{DEFAULT_POSTGRES_NAME}' is used, up to version 3.0 it was '{OLDER_POSTGRES_NAME}'. "
            f"To keep using a database of that time set {' '.join(f'{n}={OLDER_POSTGRES_NAME}' for n in names)} (docs/MIGRATION.md)")


def postgres_dsn(env=None) -> str:
    host = _env("POSTGRES_HOST", env) or "127.0.0.1"
    port = _env("POSTGRES_PORT", env) or "5432"
    user = _env("POSTGRES_USER", env) or DEFAULT_POSTGRES_NAME
    password = _env("POSTGRES_PASSWORD", env)
    name = _env("POSTGRES_DB", env) or DEFAULT_POSTGRES_NAME
    sslmode = _env("POSTGRES_SSLMODE", env)
    if not port.isdigit():
        raise ConfigError(f"POSTGRES_PORT must be a number, got {port!r}")
    auth = quote(user, safe="") + (":" + quote(password, safe="") if password else "")
    dsn = f"postgresql://{auth}@{host}:{port}/{quote(name, safe='')}"
    return dsn + (f"?sslmode={quote(sslmode, safe='')}" if sslmode else "")


def dsn(env=None) -> str:
    """DATABASE_DSN when it is for the backend in use, otherwise built from the SQLite file (DB-4) or the POSTGRES_* variables (DB-3)."""
    explicit = _explicit_dsn(env)[1]
    if explicit:
        parse_dsn(explicit)                                  # a mistake in it is said here
        return explicit
    return f"sqlite:///{sqlite_path(env)}" if backend(env) == SQLITE_BACKEND else postgres_dsn(env)


def _dsn_backend(raw: str) -> str:
    """The backend a DSN is for, by its scheme alone. A bare path is a sqlite file."""
    scheme, url, _ = raw.partition("://")
    if url:
        if scheme.lower() not in ("sqlite", "postgresql", "postgres"):
            raise ConfigError(f"unsupported database scheme {scheme!r} (sqlite:/// or postgresql://)")
        return SQLITE_BACKEND if scheme.lower() == "sqlite" else POSTGRES_BACKEND
    if re.search(r"\b(host|user|password|dbname)\s*=", raw):
        raise ConfigError("DATABASE_DSN must be a URL (postgresql://user:password@host:port/database), not key=value words")
    return SQLITE_BACKEND


def parse_dsn(value: str) -> tuple[str, str]:
    """-> (backend, target). The target is a file path for sqlite and the full URL for postgres. A bare path is a sqlite file."""
    raw = value.strip()
    kind = _dsn_backend(raw)
    scheme, url, rest = raw.partition("://")
    if kind == POSTGRES_BACKEND:
        _check_url(raw)
        return kind, scheme.lower() + url + rest             # the driver knows the scheme in small letters only
    return kind, rest.removeprefix("/") if url else raw      # sqlite:////abs/path -> /abs/path, sqlite:///rel.db -> rel.db


def _check_url(raw: str) -> None:
    """A password with an unescaped / # ? @ [ breaks the URL, and the error of a library then quotes a part of it: say it here, without the value."""
    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018  (raises when the port is no number)
        broken = "@" in parts.path + parts.query.split("=", 1)[0] + parts.fragment or (parts.netloc.count("@") > 1)
    except ValueError:
        broken = True
    if broken:
        raise ConfigError("DATABASE_DSN is no valid URL: write special characters of the user and the password as %XX (for example / as %2F, @ as %40)")


# ------------------------------------------------------------------------------------------------ no password leaves (DB-7)
_SECRET_PARAMS = re.compile(r"([?&](?:password|sslpassword)=)[^&#\s]*", re.I)


def redact(value: str) -> str:
    """The DSN without its password, for logs, `hph status` and API answers."""
    if "://" not in value:
        return value
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return f"{value.split('://', 1)[0]}://***"
    if "@" in parts.path or "@" in parts.query or "@" in parts.fragment or parts.netloc.count("@") > 1:      # the password holds an unescaped / ? # or @
        return f"{parts.scheme}://***"
    value = _SECRET_PARAMS.sub(r"\1***", value)
    if parts.password is None:
        return value
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{parts.username or ''}:***@{host}" + (f":{port}" if port else "")
    return urlsplit(value)._replace(netloc=netloc).geturl()


def secrets(env=None) -> list[str]:
    """Every form of the database password this environment holds, longest first."""
    found = {_env("POSTGRES_PASSWORD", env), _env("PGPASSWORD", env)}
    for name in ("DATABASE_DSN", "DATABASE_URL"):
        raw = _env(name, env)
        if "://" not in raw:
            found.update(re.findall(r"password\s*=\s*'?([^'\s]+)", raw))
            continue
        found.update(m.group(0).split("=", 1)[1] for m in _SECRET_PARAMS.finditer(raw))
        rest = raw.split("://", 1)[1]
        if "@" in rest:
            auth = rest.rsplit("@", 1)[0]
            if ":" in auth:
                found.add(auth.split(":", 1)[1])
    found |= {unquote(s) for s in found} | {quote(s, safe="") for s in found}
    return sorted((s for s in found if s), key=len, reverse=True)


def scrub(text: str, env=None) -> str:
    """`text` without any database password: for errors of drivers and libraries, before they are printed, logged or answered."""
    for secret in secrets(env):
        text = text.replace(secret, "***")
    return re.sub(r"(postgres(?:ql)?(?:\+\w+)?://[^:/@\s]*):[^@\s]+@", r"\1:***@", text)


# ------------------------------------------------------------------------------------------------ embeddings, daemon, web
def embedding_model(env=None) -> str:
    return _env("HPH_EMBEDDING_MODEL", env) or DEFAULT_EMBEDDING_MODEL


def _flag(name: str, env=None) -> bool:
    return _env(name, env).lower() not in ("", "0", "false", "no", "off")


def daemon_disabled(env=None) -> bool:
    return _flag("HPH_NO_DAEMON", env)


def daemon_idle_secs(env=None) -> int:
    try:
        n = int(_env("HPH_DAEMON_IDLE_SECS", env))
    except ValueError:
        return 1800
    return n if n > 0 else 1800


def web_settings(host: str | None = None, port: int | None = None, env=None) -> tuple[str, int]:
    host = host or _env("HPH_HOST", env) or DEFAULT_HOST
    raw = port if port is not None else _env("HPH_PORT", env)
    try:
        number = int(raw) if raw not in (None, "") else DEFAULT_PORT
    except ValueError:
        raise ConfigError(f"HPH_PORT must be a number, got {raw!r}") from None
    if not 0 < number < 65536:
        raise ConfigError(f"port {number} is out of range")
    return host, number
