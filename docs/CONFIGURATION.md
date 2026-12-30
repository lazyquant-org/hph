# Configuration: database, vectors, embeddings

Every variable is optional. Copy `.env.example` to `.env` (`make` and `docker compose` read it); a plain shell can `set -a; source .env; set +a`.
Values are read when needed, never at import time.

## Database

dth, hph and fsh read the same settings, so one place holds the databases of all three. The rules have numbers because the three tools keep the same ones:

- `DB-1` `DATABASE_BACKEND` is `sqlite` (default) or `postgres` (`postgresql` and `pg` mean the same). Anything else is an error. It alone decides, in all three tools: a DSN of the other backend is not used, and `hph doctor` and one line on stderr of a command say so.
- `DB-2` SQLite: one folder, `DATABASE_DIR`, default `~/.lazyquant/db`, with the files `dth.db`, `hph.db` and `fsh.db`. The folder is made with mode 0700, a new file with 0600.
- `DB-3` PostgreSQL: `DATABASE_DSN` (`postgresql://...`), else `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_SSLMODE`. The tools share one database, each in its own schema `dth`, `hph` or `fsh`, and none touches another schema.
- `DB-4` Which SQLite file, first match wins:
  1. a `sqlite:///` `DATABASE_DSN`
  2. the older variables of hph: `SQLITE_PATH`, `HYPOQ_DB`, then `HPH_HOME` (the file `hph.db` in it)
  3. `DATABASE_DIR` when it is set
  4. an existing `~/.lazyquant/db/hph.db`
  5. an existing `~/.cache/equitysi-hph/hph.db` (the default up to version 3.0)
  6. a new `~/.lazyquant/db/hph.db`

  An older file is used where it is: never moved, copied, overwritten or deleted. If both exist, `hph doctor` says which one is used.
- `DB-5` hph refuses a SQLite file that holds the tables of another program.
- `DB-6` SQLAlchemy 2 is the one interface for both backends (`src/hypo_harness/db.py`); what only one of them knows is in `sqlite_backend.py` and `postgres_backend.py`.
- `DB-7` No command, log, error or API answer shows a password.

| variable | default | meaning |
|---|---|---|
| `DATABASE_BACKEND` | `sqlite` | `sqlite` or `postgres` |
| `DATABASE_DSN` | built from the variables below | `sqlite:///<path>` (`sqlite:////abs/path.db` for an absolute path) or `postgresql://user:pass@host:port/db`. It is used when its scheme is the one of `DATABASE_BACKEND`: a `postgresql://` DSN needs `DATABASE_BACKEND=postgres`. Special characters in the password are written as `%XX`. The older `DATABASE_URL` is read when it is not set |
| `DATABASE_DIR` | `~/.lazyquant/db` | folder of the SQLite files |
| `SQLITE_PATH` | (unset) | one SQLite file, wherever it is (older: `HYPOQ_DB`) |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `127.0.0.1` / `5432` | |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `lazyquant` / (empty) / `lazyquant` | up to version 3.0 user and database defaulted to `hph`: [`MIGRATION.md`](MIGRATION.md) |
| `POSTGRES_SSLMODE` | (unset) | `disable`, `prefer`, `require`, `verify-full`, ... |

`hph status` shows the DSN with the password hidden, `hph doctor` also the file or schema in use and why it was chosen.

**An older database** is extended when a new version needs another table: nothing is dropped or rewritten, all of it happens in one transaction, and a copy of the SQLite file is saved beside it first (`hph.db.before-<version>`).
Tables that an older hph made in the PostgreSQL schema `public` are used there.

**SQLite + sqlite-vec** (default): vectors live in `hypothesis_embeddings` (BLOB, the source of truth, with the id of the model that made them) and are mirrored into a `vec0` virtual table
(`hypothesis_vec`, `distance_metric=cosine`) for native KNN. If the extension cannot be loaded the search uses an exact NumPy cosine over the stored vectors (`hph status` says `numpy`). An FTS5 index adds keyword hits.

**PostgreSQL + pgvector**: the `vector` extension, a `vector(384)` column, an HNSW index (`vector_cosine_ops`) and the cosine operator `<=>`; keyword hits come from a `to_tsvector` GIN index.
The role must be allowed to `CREATE EXTENSION vector` (the `pgvector/pgvector:pg16` image of `docker-compose.yml`, profile `postgres`, does). If you switch to a model with another dimension the column is altered and `hph db-migrate` refills it.

```bash
docker compose --profile postgres up -d postgres          # or: make install-pg
DATABASE_BACKEND=postgres POSTGRES_PASSWORD=... hph db-import
```

## Search

`hph search` fuses the vector neighbours with the keyword matches by reciprocal rank (vectors weigh more). The reported `similarity_score` is always the cosine of the query to the hypothesis; `match` says `hybrid`, `vector` or `keyword`.

## Embeddings

| variable | default | meaning |
|---|---|---|
| `HPH_EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` | a fastembed text model (English). 384 dimensions, L2-normalised. After changing it run `hph db-migrate` (vectors from another model are never mixed: each carries its model id) |
| `HPH_MODEL_CACHE` | `~/.cache/equitysi-hph/models` | where fastembed keeps the ONNX file (about 67 MB, downloaded once from Hugging Face on first use; fastembed fetches the quantised ONNX build of the model) |

## State, daemon, dashboard, dth

| variable | default | meaning |
|---|---|---|
| `HPH_HOME` | `~/.cache/equitysi-hph` | model cache and `run/` (daemon socket); when it is set, the SQLite file too (`DB-4`) |
| `HPH_NO_DAEMON` | (unset) | `1` turns the warm daemon off |
| `HPH_DAEMON_IDLE_SECS` | `1800` | the daemon exits after this many idle seconds |
| `HPH_HOST` (or `hph web --host`) | `127.0.0.1` | address of `hph web` and of the port that Docker publishes: this computer only. `0.0.0.0` opens both to the network, and there is **no login** ([`DEPLOY_TRAEFIK.md`](DEPLOY_TRAEFIK.md#who-can-reach-it)). Docker takes an IP address here, no name |
| `HPH_PUBLISHED_HOST` | (unset), with `compose.traefik.yaml` `HPH_TRAEFIK_HOST` | the name people use for the dashboard, when it is neither `localhost` nor an address: without `http://` and port, several separated by a comma ([`DEPLOY_TRAEFIK.md`](DEPLOY_TRAEFIK.md#the-names-it-answers-at)) |
| `HPH_PORT` (or `hph web --port`) | `9877` | port of the dashboard, also of the container |
| `NEXT_PUBLIC_DTH_URL` | `http://localhost:9876`, with `compose.traefik.yaml` `http://dth.equitysi.local` | link to the dashboard of dth in the status bar, as the browser reaches it (older: `NEXT_PUBLIC_DH_URL`). It is read when the dashboard runs, also in an image that is already built |
| `DTH_SPEC` | the source archive of `lazyquant-org/dth` | build-time only: what the Docker image installs to get `dth` (see `docs/DEPLOY_TRAEFIK.md`; older: `DATA_HARNESS_SPEC`) |
| `DTH_BIN` | `dth` on `PATH`, else the older `dh` | which command to ask for data (older: `DH_BIN`) |
| `DTH_HOME` | `~/.cache/equitysi-dh` when it holds a lake, else `~/.lazyquant/dth` | the folder of the lake, read only (older: `DH_HOME`). dth has the same rule |
| `DTH_OLD_LAKE` | set by `make up` | Docker only: `~/.cache/equitysi-dh` when it is there ([`DEPLOY_TRAEFIK.md`](DEPLOY_TRAEFIK.md)) |
| `HPH_ROOT` | the checkout | folder that holds `researches/`, `templates/`, `skills/` |
| `HPH_PYTHON` | the Python the study was saved with | the Python that `hph recheck` runs a pipeline with |
| `HPH_DEBUG` | (unset) | `1` prints the traceback of an unexpected error |
| `HPH_AGENT_CMD_<NAME>` | built in | command template of one agent CLI for `hph run --execute` (`{prompt_file}`, `{root}`); legacy `HYPOQ_AGENT_CMD_<NAME>` still works |
| `TECTONIC_BIN` | `tectonic` on `PATH` | LaTeX engine for the paper. Its first run on a computer takes minutes: it loads its files once |
| `ANYMD_BIN` | `anymd` on `PATH` | PDF-to-Markdown helper |
| `HPH_TRAEFIK_HOST` / `_NETWORK` / `_ENTRYPOINT` | `hph.equitysi.local` / `traefik-network` / `web` | see [`DEPLOY_TRAEFIK.md`](DEPLOY_TRAEFIK.md) |
