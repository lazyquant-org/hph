---
name: hph-testing
description: How hypo-harness (hph) is tested - the commands, the isolated environment, PostgreSQL in a throwaway container, the real embedding model, what each test file covers. Open it before you write or run a test, and when a check on GitHub is red.
---

# Tests

```bash
uv sync                                             # once
uv run pytest -q tests                              # everything but what needs a server or the network (those say why they were skipped)
uv run pytest -q tests/test_db_compat.py tests/test_db_postgres.py
cd web && npm ci && npm run build                   # the dashboard
```

## Never with your real installation
`tests/conftest.py` gives every test its own `HOME`, `HPH_HOME` and an environment without database settings, and turns the daemon off. A test that starts a process passes that environment on.
Trying a command by hand: set `HOME`, `HPH_HOME` and the `XDG_*` folders to an empty folder first, or your own database is the one that changes.

## PostgreSQL
The tests need a server with pgvector and take the first of these:
1. `HPH_TEST_POSTGRES_DSN=postgresql://...`: a server that is only for tests. Every test makes and drops a database of its own there. This is what the checks on GitHub do.
2. Docker: a container of the image in `docker-compose.yml`, on a free port of 127.0.0.1, removed at the end.

Without both they are skipped; with `HPH_REQUIRE_POSTGRES=1` that is an error.

## The logic proof
`tests/logic/logic.json` lists the rules of the upgrade of a database (`HPH-R1`), of `hph recheck` (`REC-1` to `REC-9`) and of the dashboard, and how each is checked. `WEB-R1` says under which names the dashboard answers, `WEB-R2` which pages get data from `/api/*`. Its property tests run with the others.
After a change to `recheck.py`, `recheck_rules.py`, `results.py`, `sqlite_backend.py`, `webstack.py` or `web/address.mjs`: `cd tests/logic && swe-logic-gate run --full`, when that command is installed. A rule is never weakened to get a pass.

## The page of the dashboard
`tests/test_dataset_preview.py` clicks in a real browser (`tests/browser.py`) against `hph web` with an invented dth. It needs the dashboard built from these sources (`cd web && npm ci && npm run build`) and Chrome or Chromium: on `PATH`, or its path in `HPH_TEST_BROWSER`. Without one of them these tests are skipped, also in the checks on GitHub, so run them here after a change to `web/`.
What a view makes of an answer stands in a module without imports (`web/src/lib/preview.mjs`), and its test runs everywhere in Node.

## The embedding model
Tests use deterministic invented vectors. Those marked `real_model` load `BAAI/bge-small-en-v1.5`, from `HPH_TEST_MODEL_CACHE` when it is set; offline they are skipped, with `HPH_REQUIRE_MODEL=1` that is an error.

## What a change needs
- A rule has a test that names it (`DB-4`, `HPH-R1`, `SKL-3`, ...). A bug gets a test that fails first.
- Behaviour is tested through the command (`hph ...` as a process), not only through the function.
- Databases, lakes and studies are made by the test, with invented rows and invented names. A committed binary database is not allowed.
- No fixed port, no fixed path outside `tmp_path`, no sleep where a condition can be waited for.
- `tests/golden/search_order_3_0_0.json` is the search order of version 3.0.0 on the 22 studies. It is not regenerated to make a test pass. `model_vectors_3_0_0.json` beside it holds the vectors of the real model that belong to that order, because the model gives other last digits on another processor.
- Never skip, delete or weaken a test to get a green check.
