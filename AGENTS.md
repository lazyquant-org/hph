# AGENTS.md — rules for every agent in this repository

**hypo-harness** (command `hph`, formerly *hypoq*) lets agents run falsifiable quantitative research on the data of **dth**: `dth` owns every dataset, `hph` owns the research.
The repository is <https://github.com/lazyquant-org/hph>, and it is **public**.

## 1. Two kinds of work

- **You use hph** (test an idea, search past hypotheses, write a study): the skills in [`skills/`](skills/) are for you. Start with [`hph-manager`](skills/hph-manager/SKILL.md). `hph install` gives them to your harness.
- **You change hph itself** (code, dashboard, docs, tests): the skills in [`.agents/skills/`](.agents/skills/) are for you. They never reach a user's agent.

| Open this skill for developing hph | when you |
|---|---|
| [`hph-architecture`](.agents/skills/hph-architecture/SKILL.md) | add a module, a command, an API endpoint or a dashboard route, or change a table |
| [`hph-coding`](.agents/skills/hph-coding/SKILL.md) | change anything under `src/`, `hypoq/`, `scripts/`, `web/`, `skills/` or `docs/` |
| [`hph-testing`](.agents/skills/hph-testing/SKILL.md) | write or run a test, or a check on GitHub is red |
| [`hph-contributing`](.agents/skills/hph-contributing/SKILL.md) | commit, open a pull request, add or rename a skill, change the version or the README table of studies |

| Open this skill for research | when you |
|---|---|
| [`hph-manager`](skills/hph-manager/SKILL.md) | start any task with hph: it routes to the others |
| [`hph-search`](skills/hph-search/SKILL.md) | want to know if an idea was tested before |
| [`hph-loop`](skills/hph-loop/SKILL.md) | run a study from the idea to the database |
| [`hph-recheck`](skills/hph-recheck/SKILL.md) | test a saved hypothesis again on newer data, or see all its results |
| [`hph-data-discovery`](skills/hph-data-discovery/SKILL.md) | look for tables, columns, coverage and freshness |
| [`hph-chunked-data-exploration`](skills/hph-chunked-data-exploration/SKILL.md) | read tables that do not fit in memory |
| [`hph-data-explore-pit-builder`](skills/hph-data-explore-pit-builder/SKILL.md) | build point-in-time event features |
| [`hph-polars-fast-data`](skills/hph-polars-fast-data/SKILL.md) | write Polars: as-of joins, rolling windows |
| [`hph-hypothesis-testing-stats`](skills/hph-hypothesis-testing-stats/SKILL.md) | choose and compute a metric or a test |
| [`hph-ml-dl-rl-modeling`](skills/hph-ml-dl-rl-modeling/SKILL.md) | train a model (`uv sync --inexact --extra research` for torch) |
| [`hph-world-data-taxonomy-modeling`](skills/hph-world-data-taxonomy-modeling/SKILL.md) | model macro series, sectors, factors, credit, valuation |
| [`hph-global-macro-cross-asset`](skills/hph-global-macro-cross-asset/SKILL.md) | model yield curves, FX and commodity shocks across borders |
| [`hph-global-equity-factor-modeling`](skills/hph-global-equity-factor-modeling/SKILL.md) | build equity factors in several regions |
| [`hph-crypto-quantitative-modeling`](skills/hph-crypto-quantitative-modeling/SKILL.md) | study crypto regimes, spillover and tail risk |
| [`hph-vip-sentiment-event-studies`](skills/hph-vip-sentiment-event-studies/SKILL.md) | measure reactions to posts and announcements |
| [`hph-charts-visualization`](skills/hph-charts-visualization/SKILL.md) | draw figures |
| [`hph-latex-report-generation`](skills/hph-latex-report-generation/SKILL.md) | compile the paper |
| [`hph-arxiv-paper-search`](skills/hph-arxiv-paper-search/SKILL.md) | search the literature |
| [`hph-paper-pdf-to-md`](skills/hph-paper-pdf-to-md/SKILL.md) | read a paper as Markdown |

## 2. Rules that always apply

1. **This repository is public.** No data, database, credential, personal path or computer name, and no study of your own, in a file, a commit, an issue or a pull request. New folders `researches/res_*` are git-ignored; do not force them in.
2. **English only** in hypotheses, titles, findings, search queries, code and docs. Translate first, then `hph search "<english query>"`.
3. **Real data only, through dth.** Never add raw data, scripts that download markets or synthetic rows; a missing source is a request to dth.
4. **A result is never changed.** The 22 studies in git and every saved result stay as they are; `hph recheck` adds a new one beside them. Nobody changes a test, a threshold or a period to get another decision.
5. **A user's files are not ours.** Never move, copy over or delete a database, a lake or a skill folder that hph did not make.

## 3. Rules of a study (checked by `hph audit`)

Every study runs the cycle: idea, search, plan, code, experiment, analysis, results, conclusion, database. Read [`RESEARCH.md`](RESEARCH.md) (agenda, paradigms, causality) and [`DATA.md`](DATA.md) (how data reaches a study) first.

1. **Computed, never typed**: every number in a table, figure, manuscript, `results/empirical_results.json` or database row comes from `researches/<folder>/code/run_pipeline.py`. The decision (`ACCEPTED` = $H_1$ supported, `REJECTED` = not supported, `INCONCLUSIVE`) is derived from the pre-specified test. Null results are valid results.
2. **Hypothesis first**: $H_0$, $H_1$, the test and the multiple-testing correction are written *before* anybody looks at results.
3. **Search first**: `hph search "<english query>"` before any code; do not repeat a `REJECTED` idea without a new angle.
4. **Python pipelines only**: Polars, Scikit-Learn, PyTorch, Stable-Baselines3 and Statsmodels.
5. **Data through dth** in every new study (`import dth; dth.load(...)`), so that `hph recheck --update` can test it on new days. **Point in time**: features at day $t$ use what was published by $t$ (`available_at`); slow data joins with `join_asof(..., strategy="backward")`; train and test are split by time, with an embargo.
6. **One finishing call**: `hypo_harness.pipeline.finalize(...)` writes the results JSON, the raw record `results/hypothesis_record.json`, the paper and `main.pdf` (Tectonic), and registers the hypothesis.
7. **`src/hypo_harness/`, `scripts/`, `web/` and `api.py` are frozen during research.** A missing metric is copied from `skills/hph-hypothesis-testing-stats/scripts/quant_metrics.py` into the study.
8. **Done** means: `hph audit` passes for the folder, and `hph list` shows the hypothesis with its computed status.

Studies to copy the structure from (they were computed on the older data layout, see [`docs/MIGRATION.md`](docs/MIGRATION.md): load data through dth):
`res_003` (machine learning), `res_004` (deep learning), `res_005` (reinforcement learning), `res_001`, `res_002`, `res_006`, `res_007` (econometrics and event studies),
`res_008`, `res_010`, `res_012`, `res_013`, `res_015`, `res_019`, `res_021` (predictive regressions with HAC and a circular-shift placebo), `res_009`, `res_011`, `res_018` (strategies and portfolio sorts with a stationary bootstrap),
`res_014`, `res_016`, `res_017`, `res_020` (safe-haven, calendar and return-decomposition tests), `res_022` (walk-forward classification with a permutation test).

## 4. Commands

```bash
make install     # environment, `hph` command, skills, the 22 studies in the database, dth for the studies (INSTALL.md)
make dth         # `import dth` in a study: after an upgrade of dth or a plain `uv sync`
uv run --no-sync python researches/<folder>/code/run_pipeline.py      # runs a study; never a bare `python`
make up          # dashboard in Docker on http://localhost:9877, this computer only;  make down;  make up-traefik | down-traefik
make test        # pytest        make audit        make db-import | db-migrate | db-export

hph doctor | status [--json]
hph search "<english query>" [--limit N] [--domain D] [--status S] [--json]
hph list [--status S] [--domain D] [--json]     hph show ID [--json]
hph recheck ID [--update] [--force] [--json]      hph recheck ID --on DATE | --every 7d      hph recheck --due [--update]      hph history ID [--json]
hph audit      hph db-import      hph db-migrate [--force]      hph db-export
hph run --agents claude,hermes --topic "..." [--execute]
hph datasets [--domain D] [--json]      hph dataset preview TABLE [--market M] [--limit N] [--json]      hph reports [--json]
hph api ENDPOINT ['{"k":"v"}']      hph web [--host H] [--port P]      hph daemon start|stop|status|run      hph install | uninstall
```
Settings: [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md), [`.env.example`](.env.example). `python run.py ...` still works (a thin wrapper).
