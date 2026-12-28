---
name: hph-contributing
description: From an issue to a pull request in the public hypo-harness (hph) repository - branch, commits, the checks, what must be updated together, skills, version, and the table of studies in the README. Open it before you commit, open a pull request, or add or rename a skill.
---

# Contributing to hph

1. Start from the newest `main`: `git fetch origin && git switch -c <id>/<words> origin/main`. One issue, one pull request to `main`.
2. Commit as `<type>(<id>): <summary>` (`feat`, `fix`, `docs`, `test`, `refactor`, `chore`).
3. Before you push: the tests of what you changed (`hph-testing`), and `git diff --stat` shows no file you did not mean. The repository is public: read `hph-coding` on what may not be in it.
4. The checks on GitHub (`.github/workflows/ci.yml`) run the tests with the real model and PostgreSQL, the audit of the 22 studies, the compose files and the web build. All green before a review.

## Change these together
| You change | Then also |
|---|---|
| a command or an option | `EPILOG` in `cli.py`, `README.md`, `INSTALL.md` when it is an install step, the skill that uses it |
| an environment variable | `config.py`, `.env.example`, `docs/CONFIGURATION.md`, `docker-compose.yml`, `ENV_PREFIXES` in `daemon.py` |
| an API endpoint | the list at the top of `api.py`, `web/src/app/api/` |
| a table | `schema.py`, a test that opens a file of the version before |
| the version | `pyproject.toml`, `src/hypo_harness/__init__.py`, `web/package.json`, `uv lock` |

## Skills
- `skills/` is for people who **use** hph. `hph install` and the package take skills from there and nowhere else. A name starts with `hph-`, so it cannot collide with another skill in a user's agent.
- `.agents/skills/` is for **developing** this repository. Such a skill never reaches a user's agent.
- No skill stands in both, also not as a link. A new one goes into the table of `AGENTS.md`.

## The table of studies in the README
`uv run python .agents/skills/hph-contributing/scripts/update_study_table.py` rebuilds it from the database (after `hph db-import`), so every number there is read back, never typed. It holds only the 22 studies in git, never one of your own.
