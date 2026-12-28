---
name: hph-coding
description: The coding rules of hypo-harness (hph) - Python style, errors, SQL, private files, secrets, text for the user, and what the public repository must never hold. Open it before you change anything under src/, hypoq/, scripts/, web/, skills/ or docs/.
---

# Coding rules

## Python
- Python 3.10 to 3.12, `uv`, type hints on what other modules call. Functions before classes; no layer without a second user.
- Polars and NumPy for data, never pandas in new code. Heavy imports go inside the function (see `hph-architecture`).
- A docstring says what the caller cannot see: the rule, the reason, the failure. A comment that repeats the code is deleted.
- Text for a user, a study and the database is **English only**: the embedding model reads no other language.

## Database
- Queries with SQLAlchemy Core (`schema.hypotheses.select()`), or `text(...)` with named parameters. A value never goes into the SQL text.
- `with db.reading(dsn) as conn` for reads, `with db.writing(dsn) as conn` for one write transaction. What belongs together is one transaction.
- `hide_parameters=True` stays on: an error must not quote rows of a user.

## Errors
- A wrong setting is `config.ConfigError`: one line that says what to set. The CLI prints it without a traceback (`HPH_DEBUG=1` shows one).
- `api.call` never raises. `datasets.*` never raises. An error that a library made passes `config.scrub`.
- Do not catch what you cannot handle; never answer an empty list for a database that is down.

## Files
- New files of a user are private: 0600, folders 0700. What exists keeps its mode.
- Never touch a file or a skill folder that hph did not make (marker `.hph-install`).

## Numbers
- hph never makes up a number: no typed result, no simulated row, no filled gap. A missing value is `null`, a missing date is "unknown".

## This repository is public
- No data, database, new study, credential, personal path or computer name in a file, a commit, an issue or a pull request. Your own studies (`researches/res_*`) are git-ignored.
- No new outbound call, telemetry, upload or download, unless the issue names it.
