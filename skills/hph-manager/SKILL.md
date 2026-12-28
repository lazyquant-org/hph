---
name: hph-manager
description: Start here - the manager of all hypo-harness (hph) skills. hph runs autonomous quantitative research on top of dth: hypotheses, English semantic search, audited pipelines, reports and a dashboard, all through the `hph` command. Use before any research task, before searching past hypotheses, and whenever a market, macro or fundamental dataset is needed.
---

# hph-manager: the entry point of hypo-harness (`hph`)

`dth -> hypo-harness`: **dth** (command, Python package and skill `dth`) owns every market, macro, fundamental, flow and text dataset.
**hypo-harness** (`hph`) owns what you *do* with it: the hypotheses, the dedup search, the audited pipelines under `researches/`, the PDFs and the dashboard.
hypo-harness never downloads, copies or stores raw market data; it asks `dth`.

## Everything is one command
```bash
hph doctor                         # database, vector engine, embedding model, daemon, dth: what is missing?
hph search "<english query>"       # semantic + keyword search of past hypotheses  -> skill hph-search (translate to English first!)
hph list [--status ACCEPTED]       # hypotheses            hph show 14   # one in full
hph recheck 14 --update            # the same test on newer data    hph history 14   # all its results  -> skill hph-recheck
hph datasets [--domain macro]      # tables of dth        hph dataset preview <table> --market us --limit 5
uv run --no-sync python researches/<folder>/code/run_pipeline.py      # runs a study, in the checkout; a bare `python` has no hph and no dth
hph audit                          # integrity audit of researches/*  (must pass before you finish)
hph db-import                      # load researches/*/results/hypothesis_record.json into the database and embed them
hph reports                        # compiled PDFs            hph api <endpoint> '{"k":"v"}'   # JSON for UIs
hph web                            # dashboard on http://localhost:9877, for this computer only
hph daemon status                  # warm daemon: repeated read commands answer in milliseconds (starts itself)
```
Add `--json` to any read command for machine output. `HPH_NO_DAEMON=1` disables the daemon.

## Route the request
| You want to... | Use |
|---|---|
| run a full research cycle (idea -> plan -> code -> experiment -> analyse -> results -> conclusion -> DB sync) | `hph-loop` |
| find out whether an idea was already tested | `hph-search` (**English queries only**) |
| test a saved hypothesis again, on a day, or all that are due; see all its results | `hph-recheck` |
| find, load or understand data | `dth` skill -> `references/catalog-and-validation.md`, `references/loading-and-panels.md`, `references/point-in-time.md`, `references/domains/<group>.md` |
| choose and compute a metric or test | `hph-hypothesis-testing-stats` |
| ML / deep learning / RL pipeline | `hph-ml-dl-rl-modeling` (needs `uv sync --inexact --extra research` for torch) |
| econometrics, event studies, factors, macro, crypto | `hph-global-macro-cross-asset`, `hph-world-data-taxonomy-modeling`, `hph-global-equity-factor-modeling`, `hph-crypto-quantitative-modeling`, `hph-vip-sentiment-event-studies` |
| find tables, read large ones, build event features | `hph-data-discovery`, `hph-chunked-data-exploration`, `hph-data-explore-pit-builder`, `hph-polars-fast-data` |
| read the literature | `hph-arxiv-paper-search`, `hph-paper-pdf-to-md` |
| figures, the LaTeX paper | `hph-charts-visualization`, `hph-latex-report-generation` |

## Non-negotiable rules (enforced by `hph audit`)
1. **Computed, never typed.** Every number in a table, figure, paper, JSON or database row comes from `researches/<id>/code/run_pipeline.py`. The decision (`ACCEPTED`, `REJECTED`, `INCONCLUSIVE`) is derived from the pre-specified test. Null results are valid.
2. **Real data only, from dth.** Read it through dth in every new study, so that `hph recheck --update` can bring new days. No synthetic, interpolated or zero-filled rows. Read `references/point-in-time.md` of the `dth` skill before joining slow data: no look-ahead.
3. **English only.** Hypotheses, titles, H0/H1, findings and search queries are written in English. Translate first, then search.
4. **Hypothesis first.** Write H0, H1, the test and the multiple-testing correction before you look at results.
5. **One finishing call:** `hypo_harness.pipeline.finalize(...)` writes the results JSON, the raw record, the paper and the PDF and registers the hypothesis idempotently.
6. **The `hypo_harness/` package, `scripts/` and `web/` are frozen during research.** Study logic lives in the study's own `run_pipeline.py`.

## If something is not installed
`hph doctor` says what, with the command that repairs it. A study that ends with `No module named 'dth'`: `make dth` in the checkout. Install: `make install` in the checkout (command, skills, database), see <https://github.com/lazyquant-org/hph/blob/main/INSTALL.md>; data: `dth doctor`.
The database is configured by `DATABASE_BACKEND` (`sqlite` default, `postgres`), `DATABASE_DSN` or `DATABASE_DIR` / `POSTGRES_*`; `hph doctor` says which file or server is used.
