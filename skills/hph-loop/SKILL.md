---
name: hph-loop
description: Execute the end-to-end hypo-harness research cycle - idea, plan, code, experiment, analyse, results, conclusion, DB sync - with English-only deduplication through hph search, data from dth, and the integrity audit (hph audit).
---

# hph-loop: the 8-stage research cycle

```text
 1. IDEA        Formulate a falsifiable hypothesis (H0 vs H1) in English.
 2. DEDUP       Translate to an English query, then `hph search "<english query>"` (skill hph-search). Duplicate? Refine the angle.
 3. PLAN        Pick tables with `hph datasets` / `dth find`; fix the test, the multiple-testing correction and the decision rule BEFORE looking at results.
 4. CODE        researches/<id>/code/run_pipeline.py is the only place numbers are produced.
 5. EXPERIMENT  Polars / statsmodels / scikit-learn (core); PyTorch and Stable-Baselines3 need `uv sync --inexact --extra research`.
 6. ANALYSE     Placebo / bootstrap robustness, HAC errors, benchmarks, PNG figures.
 7. RESULTS     Every number in main.tex comes from the results dict.  CONCLUSION: the decision is computed from the pre-specified test.
 8. DB SYNC     `hypo_harness.pipeline.finalize(...)` writes the JSON, the raw record, the paper, main.pdf and registers the hypothesis idempotently.
```
Status vocabulary: `ACCEPTED` = H1 supported by the pre-registered test, `REJECTED` = not supported, `INCONCLUSIVE` = the test could not decide. Null results are valid results.

## Ground rules
- The `hypo_harness/` package, `scripts/`, `web/` and `api.py` are frozen during research. Metrics and tests come from `hph-hypothesis-testing-stats` (copy `scripts/quant_metrics.py` or write them there).
- Data comes from dth only (skill `dth`, `references/loading-and-panels.md`): `import dth; dth.load("equity_ohlcv_1d", market=["us"], symbols=["SPY"], start="2015-01-01")`.
  Slow data (macro releases, fundamentals, free float) joins with `join_asof(..., strategy="backward")` on `available_at` after the publication lag (`dth` skill, `references/point-in-time.md`).
  Never add raw data, scripts that download markets, or synthetic rows to this repository. A missing source is a request to dth (`dth` skill, `references/ingest-and-extract.md`).
- Read **all** data through dth, never a file of your own: only then can `hph recheck --update` test the idea on new days (skill `hph-recheck`). Find the folder of the study from `__file__`.
- Hypotheses, titles, H0/H1, findings and search queries are English.

## Steps
```bash
hph search "order flow imbalance and next-day returns"       # 2. dedup
hph datasets --domain flows                                  # 3. what exists;  dth describe <table>  for columns and caveats
mkdir -p researches/res_NNN_<slug>/{code,figures,results}    # 4. scaffold; copy a reference pipeline (see AGENTS.md)
uv run --no-sync python researches/res_NNN_<slug>/code/run_pipeline.py      # 5-8. in the checkout: computes, writes the paper, registers the study
hph audit                                                    # must PASS for your folder
hph list                                                     # shows your hypothesis with its computed status
hph recheck <id> --every 7d                                  # when the person wants it checked again (skill hph-recheck)
```
Run a study with exactly that command: a bare `python` has no hph and no dth. `No module named 'dth'`: run `make dth` in the checkout (a plain `uv sync` removes dth). The first paper on a new computer takes minutes, because Tectonic loads its files once: wait for it.

Finish `run_pipeline.py` with one call (idempotent):
```python
from hypo_harness.pipeline import finalize

finalize(research_dir=RESEARCH_DIR, started_at=started_at, title=title, decision=decision, results=results, abstract=abstract, body=body, bib=bib,
         statement=statement, null_hypothesis=h0, alt_hypothesis=h1, domain=domain, datasets=["equity_ohlcv_1d"], methodology=methodology,
         metric_name="HAC t-stat", metric_value=t_stat, p_value=p_value, summary_findings=summary)
```
Reference pipelines: `res_003` (ML), `res_004` (DL), `res_005` (RL), `res_001`, `res_002`, `res_006`, `res_007` (econometrics, events), `res_008` and others (predictive regressions with HAC and a circular-shift placebo),
`res_009`, `res_011`, `res_018` (strategy tests with a stationary bootstrap), `res_022` (walk-forward ML with a permutation test). They were computed on the legacy data layout (docs/MIGRATION.md); copy their structure, load data through dth.
