---
name: hph-architecture
description: How hypo-harness (hph) is built - the modules, who may call whom, the two database backends behind one interface, the warm daemon, the bridge to dth and the dashboard. Open it before you add a module, a command, an API endpoint or a dashboard route, or change a table.
---

# How hph is built

```text
hph (cli.py) --> daemon.py (client, standard library) ==socket==> daemon.py (server) --> cli.run
     |
     +--> api.py  the JSON API: every read of the CLI, the dashboard and agents goes through it
     |       +--> db.py  one interface: SQLAlchemy 2 Core on the tables of schema.py
     |       |       +--> sqlite_backend.py     the file, pragmas, sqlite-vec, FTS5, the upgrade of an older file
     |       |       +--> postgres_backend.py   the schema `hph`, pgvector, to_tsvector
     |       +--> datasets.py  the bridge to dth: hph stores no market data
     +--> harness.py  briefs for agents, the audit          pipeline.py + report.py  finalize(...): JSON, paper, record, database
     +--> recheck.py  `hph recheck` and `hph history`, the order of the steps; its ports:
     |       +--> recheck_rules.py  the decisions, without input or output      results.py  the saved results
     |       +--> sources.py  what stands at a table or file now                study_files.py  the copy it runs in, the kept files
     |       +--> recheck_child.py  the process of the pipeline                 track.py  what a pipeline reads
     |                                                                          direct_run.py  a pipeline that somebody runs by hand
     +--> install.py  the skills of skills/ in each agent harness          webstack.py + web/  the dashboard
config.py  every environment variable, read when asked for, never at import time
```

## Rules
1. **`db.py` knows no backend.** SQL that only one of them understands (full text, vectors, pragmas, `search_path`) stands in its module, behind a function of the same name in the other one.
2. **A table changes by adding.** `schema.py` holds every table once. A file of an older version is copied beside itself, then extended in one transaction. Nothing drops or rewrites a column of a user.
3. **The database settings are shared** with dth and fsh (`DB-1` to `DB-7`, `docs/CONFIGURATION.md`). Changing one of them needs the same change in the other tools.
4. **An older file is used where it is.** hph never moves, copies over or deletes a database.
5. **Only `config.py` reads the environment** for settings. A test sets a variable and calls; nothing is cached at import time.
6. **`--help` costs nothing.** `cli.py`, `config.py`, `daemon.py` (client) and `install.py` import the standard library only. numpy, SQLAlchemy, psycopg, polars and fastembed load inside the function that needs them.
7. **Read commands only in the daemon** (`READ_COMMANDS`). What writes runs in the process of the user. The daemon gives the same answer as the cold path.
8. **No password leaves.** Every error of a driver passes `config.scrub`, every DSN `config.redact`.
9. **`researches/` is a historical record.** No change of the code edits a study, and `hypothesis_record.json` keeps its format (`hypoq.record/1`).
10. **A saved result is written twice and never again:** when a test starts and when it ends (`results.py`). The order of the steps in `recheck.py` and `SqliteFile` is what the rules in `tests/logic` prove; change it there first.
11. `hypoq/` is a shim: each of its modules *is* the module of `hypo_harness`. Names that a pipeline in `researches/` imports stay.

## The dashboard and Node scripts
`web/` (Next.js) and every Node script talk to hph through one interface: `hph api <endpoint> '<json>'`. Node never opens a database, never reads the lake and never decodes Parquet.
The endpoints and their parameters are listed at the top of `src/hypo_harness/api.py`. An answer is `{"ok": true, "data": ...}` or `{"ok": false, "error": "..."}`.

```typescript
import { hphApi, respond } from '../../../lib/hph';     // web/src/lib/hph.ts: execFile with an array of arguments, never a shell string

export async function GET(request: NextRequest) {
  const id = parseInt(new URL(request.url).searchParams.get('id') || '', 10);
  if (!Number.isFinite(id)) return NextResponse.json({ error: "'id' (integer) is required" }, { status: 400 });
  return respond(await hphApi('hypothesis', { id }));
}
```
- Check each parameter in the route before it goes into the JSON; the command checks it again.
- Reshape small answers in the browser (plain arrays, or Arquero in a script). What is large is aggregated in dth (`dth sql`), and only the result reaches the page.
- `report_file` returns a checked path under `researches/`; stream that file, never a path from the browser.
- Configuration belongs to the environment of the `hph` process, never to the browser.
