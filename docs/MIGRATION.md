# Migration

## From 3.0 to 3.1: data-harness is called dth, one place for the databases

You do nothing for a SQLite database. An existing file at `~/.cache/equitysi-hph/hph.db`, or where `SQLITE_PATH`, `HYPOQ_DB` or `HPH_HOME` points, is used where it is, with every row and vector.
On the first command it gets two new tables; before that a copy is saved beside it (`hph.db.before-3.1.0`). A new installation puts its file into `~/.lazyquant/db`, the folder that dth and fsh use too.

| 3.0 | 3.1 |
|---|---|
| data-harness, command `dh`, package `data_harness` | dth, command `dth`, package `dth`. An installation with the older name still works: hph looks for `dth` first, then for `dh`. `import data_harness` in an existing study goes on working through dth |
| `DH_BIN`, `DH_HOME`, `NEXT_PUBLIC_DH_URL`, `DATA_HARNESS_SPEC` | `DTH_BIN`, `DTH_HOME`, `NEXT_PUBLIC_DTH_URL`, `DTH_SPEC`; the older ones are read when these are not set |
| `POSTGRES_USER` and `POSTGRES_DB` default to `hph` | they default to `lazyquant`. **If you left them unset** with PostgreSQL, set `POSTGRES_USER=hph` and `POSTGRES_DB=hph` in `.env` to keep using your database; `hph` says so when it cannot log in or finds an empty database |
| a `postgresql://` `DATABASE_DSN` (or the older `DATABASE_URL`) alone chooses PostgreSQL | `DATABASE_BACKEND` alone decides, as in dth and fsh, and it is `sqlite` when it is not set. **If you set only a DSN or `DATABASE_URL`, add `DATABASE_BACKEND=postgres`**. Without it hph uses the SQLite file and says so in one line on stderr and in `hph doctor`; nothing in your PostgreSQL database changes. A DSN that does not match `DATABASE_BACKEND` was an error and is now not used |
| the link to the dashboard of dth is `http://dth.equitysi.local` | it is `http://localhost:9876`, where dth answers by default; with `make up-traefik` it stays `http://dth.equitysi.local`. **A `.env` copied from the older `.env.example` has the older address**: remove the line `NEXT_PUBLIC_DTH_URL=http://dth.equitysi.local` |
| PostgreSQL tables in the schema `public` | a new database gets the schema `hph`. Existing tables in `public` are used there |
| `status` of the API: `data_harness`, `dh_url` | `dth`, `dth_url`; the older keys are still answered |
| Docker: state in `/var/lib/hph/state`, lake in `/var/lib/hph/dh` | the container sees `~/.cache/equitysi-hph` and the database folder at the same places below its home, and the lake in `/var/lib/hph/.lazyquant/dth`. `make up` does this for you |
| the dashboard listens on every address of the computer | on `127.0.0.1` only, for `hph web` and Docker. `HPH_HOST=0.0.0.0` opens it to the network, without a login. **A `.env` copied from the older `.env.example` has that line**: remove it to close the dashboard |
| the dashboard answers at any name | at `localhost`, at an address, at the name of `HPH_TRAEFIK_HOST` behind Traefik, and at the names in `HPH_PUBLISHED_HOST`. **If you open it at another name**, such as the name of the computer in your network, set `HPH_PUBLISHED_HOST` to it ([`DEPLOY_TRAEFIK.md`](DEPLOY_TRAEFIK.md#the-names-it-answers-at)) |
| Python 3.10 | Python 3.11 or 3.12, as dth asks for; `make install` makes the new environment |
| `python .../run_pipeline.py`, with dth put into the environment by hand | `make install` puts dth there, and `uv run --no-sync python .../run_pipeline.py` runs a study ([`INSTALL.md`](../INSTALL.md#dth-in-your-studies)) |
| the research skills in `.agents/skills/` | in `skills/`, with the prefix `hph-`; run `hph install` to get them into your agent. `.agents/skills/` is for developing hph |
| new studies show up in `git status` | `researches/res_*` is git-ignored, so your own studies stay on your computer |

**Results over time are new.** A hypothesis of version 3.0 keeps its result; its data date and code are shown as `unknown`. The first `hph recheck` saves it as result 1 and copies its files to `researches/<study>/history/001/` before anything runs. Two tables are added for this (`hypothesis_results`, `recheck_schedule`); no existing row changes.

## From hypoq (v2) to hypo-harness (v3)

| v2 | v3 |
|---|---|
| package `hypoq/` | `src/hypo_harness/`; `hypoq/` is a shim whose modules *are* the `hypo_harness` ones (`import hypoq.db` still works, monkeypatching one patches both) |
| `python run.py --search/--list/--audit/--agents/--web` | `hph search/list/audit/run/web`; `run.py` and `api.py` are thin wrappers |
| `make db-import / db-migrate / db-export` | the same targets, now `hph db-import / db-migrate / db-export` |
| `hypoq.db` (SQLite file or `DATABASE_URL`) | `DATABASE_BACKEND` + `DATABASE_DSN` / `SQLITE_PATH` / `POSTGRES_*` ([`CONFIGURATION.md`](CONFIGURATION.md)); `HYPOQ_DB` and `DATABASE_URL` are still read, a PostgreSQL `DATABASE_URL` with `DATABASE_BACKEND=postgres` |
| sentence-transformers `all-MiniLM-L6-v2` (+ optional Gemini) | fastembed `BAAI/bge-small-en-v1.5`, English only, no network calls other than the one-time model download. Run `hph db-migrate` once on an old database |
| `torch`, `gymnasium`, `stable-baselines3` in the core install | `uv sync --inexact --extra research` |
| `data/` (70 Parquet files) and the ingestion scripts (`download_all`, `ingest_*`, `build_*`, `verify_datasets`, ...) | removed: all data comes from dth |
| `HYPOQ_AGENT_CMD_<NAME>` | `HPH_AGENT_CMD_<NAME>` (the old name still works) |
| skills `hypoq-loop`, `dedup-hypothesis-search` | `hph-loop`, `hph-search` (+ `hph-manager`) |

## The 22 historical studies
`researches/res_001..022` and `templates/` are unchanged. Their `hypothesis_record.json` files keep the schema string `hypoq.record/1`; `hph db-import` loads them into the configured backend.
Their pipelines read the legacy `data/` folder, which the first release built from public sources and which is no longer shipped. To re-run one:
```bash
git checkout c99ddb08 -- data/      # the legacy tree is in the git history (about 100 MB); data/ is git-ignored from now on
uv run python researches/res_003_us_megacap_ml_return_ranking/code/run_pipeline.py
```
or port its loaders to `dth` (`dth.load("equity_ohlcv_1d", ...)`; table ids and columns: `hph datasets`, `dth describe`). Results may differ slightly from the committed ones because the vendors and sample dates differ.
`scripts/seed_database.py` re-runs every pipeline when `data/` has been restored.
