# The `hph` CLI and its warm daemon

`hph` is two layers.

**Layer 1: the lazy front end.** `hph` itself imports only the standard library. `--help`, `--version` and the dispatch to the daemon never import `fastembed`, `onnxruntime`, `numpy`, `polars`, `sqlalchemy`, `psycopg` or `torch`; each command imports what it needs when it runs.

**Layer 2: the warm daemon.** The read commands (`search`, `list`, `show`, `history`, `datasets`, `dataset`, `reports`, `api`, `status`, `doctor`) are sent over a Unix socket to a background process that keeps the embedding model, the database connection and the dth bridge loaded. The first read command starts the daemon and answers cold; later ones are served warm. If the daemon is missing, stale or refuses, the command silently runs in-process: the output is the same.

| | |
|---|---|
| socket, pid | `~/.cache/equitysi-hph/run/hph.sock` (directory `0700`, socket `0600`), `hph.pid`, next to the state in `HPH_HOME` |
| security | the daemon accepts only the same user (peer uid check); it forwards the client's `HPH_*`, `DATABASE_*`, `SQLITE_*`, `POSTGRES_*`, `DTH_*` environment (and the older `DH_*`) and working directory per request and restores them after |
| idle exit | `HPH_DAEMON_IDLE_SECS` (default 1800) |
| upgrade | a daemon whose code changed on disk exits and is respawned by the next call |
| off | `HPH_NO_DAEMON=1`; the commands that write (`recheck`, `audit`, `db-*`, `run`, `install`, `web`) never use it |
| control | `hph daemon start | stop | status | run` |

## `hph recheck` and `hph history`

```bash
hph recheck ID [--update] [--force] [--json]        hph recheck --due [--update] [--json]
hph recheck ID --on 2027-01-04 | --every 7d | --on none        hph history ID [--json]
```
A saved hypothesis is tested again: the same pipeline runs on the data of today, and the new result stands beside the old ones. Exit 0: tested, or there is no newer data. Exit 1: a source is missing, the run failed, or another process tests the same hypothesis; the answer says which. With `--json` the answer says it in `outcome`: `tested`, `no_newer_data`, `source_missing`, `failed` or `busy`.

| Rule | |
|---|---|
| `REC-1` | Each test is a new result: number, time, data date and version per table, checksum of the folder `code/`. The files of each result are kept in `researches/<study>/history/<number>/`; nothing writes to them again. |
| `REC-2` | The same code, tables and versions as the last result: nothing runs. `--force` runs it. An unknown version is never the same. |
| `REC-3` | Changed code is said: the two results are then not comparable. |
| `REC-4` | A failed or stopped run is saved as failed with its reason and never counts. A run that was killed is found by the next recheck. |
| `REC-5` | The status of the hypothesis is the decision of its last good result. A changed decision is the first sentence of the answer. |
| `REC-6` | The test also runs on the days both results share and on the new days alone, when the pipeline asks `hypo_harness.pipeline.period()`. Else the answer says that this is not possible. |
| `REC-7` | One test of a hypothesis at a time; a second one stops. |
| `REC-8` | Three ways to read data: through dth, a file in the data lake of dth (counts as its table), any other local file (its checksum is its version; its data date is what `finalize(data_to=...)` states, else `unknown`; `--update` cannot renew it). |
| `REC-9` | A missing source: nothing runs, and the answer names it. The 22 studies in git answer this; no old file name is mapped to a table. |

**How it runs.** The pipeline runs in a copy of its study under `runs/`, where the repository around it is there as links, so a pipeline that writes beside its own code writes into the copy. It uses the Python the study was saved with (`HPH_PYTHON` names another), and a scratch database: only `hph recheck` writes to yours. A pipeline with the full path of its own folder in its code is stopped, because it would write over the first result.

**What it reads** is seen while it runs: the readers of polars, pandas, pyarrow and duckdb, everything that Python itself opens, and calls of the command `dth`. Not seen: a file that another program or a worker process opens, and a database behind a network. When nothing was seen, the `dataset_dependencies` of the study count.

**Saved by hand.** Running `run_pipeline.py` yourself also saves a result, with the same facts. A result of before version 3.1 has no data date: it is shown as `unknown`.

**The days** are kept in the database (`recheck_schedule`). hph has no scheduler: run `hph recheck --due` yourself or from the scheduler of your agent harness.

## Measured timings

Machine: 16 cores, shared and loaded (load average about 15 while measuring), SQLite + sqlite-vec, `BAAI/bge-small-en-v1.5`, the 22 studies imported. 5 runs each.

| command | before (v2, `python run.py ...`) | after (`hph`) min / median |
|---|---|---|
| `--help` | 0.50 to 0.65 s | **48 / 54 ms** (daemon up: 43 / 45 ms) |
| cold `search "equity crash safe haven treasuries"` (no daemon) | not measured: needs PyTorch and the MiniLM weights, which are no longer part of the install | 850 / 930 ms |
| cold `list` (no daemon) | not measured | 105 / 178 ms |
| **warm `search` via the daemon** | no equivalent | **47 / 51 ms** |
| **warm `list` via the daemon** | no equivalent | **36 / 40 ms** |
| warm `api hypotheses` | no equivalent | 40 / 45 ms |

Targets from the design: `--help` < 100 ms, warm `search`, `list`, `api` < 150 ms (search < 200 ms).
The daemon needs a few seconds after the first call to load the model before the socket serves; calls in that window run in-process.
The spawn is rate limited (30 s) so a broken installation does not fork a process per call.

## Reproduce

```bash
export HPH_HOME=$(mktemp -d); hph db-import
time hph --help; time HPH_NO_DAEMON=1 hph search "equity crash safe haven treasuries"
hph search "equity crash safe haven treasuries"; sleep 5; time hph search "equity crash safe haven treasuries"
hph daemon status; hph daemon stop
```
