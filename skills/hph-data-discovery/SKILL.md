---
name: hph-data-discovery
description: Discover what data exists in dth - tables, columns, keys, time semantics, coverage and freshness - from hypo-harness, with hph datasets, dth find, dth describe and dth doctor. Use before planning a study and whenever a dataset is missing or stale.
version: 2.0.0
author: hypo-harness
tags: [data, discovery, dth, catalog, schema, coverage, freshness]
---

# Data discovery (dth)

All market, macro, fundamental, flow and text data lives in **dth** (its own data lake). This repository only reads it. Start with the `dth` skill (`references/catalog-and-validation.md`); this skill is the short route.

## Find it
```bash
hph datasets [--domain macro] [--json]     # every table with rows, first and last date, frequency, staleness (asked of dth)
dth find "federal funds"                    # tables, macro series, instruments, sectors by words
dth instruments "usd jpy" --class fx        # tickers
dth macro "unemployment" --market us        # macro series
dth describe equity_ohlcv_1d                # columns, units, keys, time semantics (date / effective_date / available_at / snapshot_date), caveats
dth profile equity_ohlcv_1d                 # per-column nulls, distinct, min, max, quartiles
hph dataset preview equity_ohlcv_1d --market us --limit 5
```

## Check coverage and freshness before you commit to a design
- Does the table cover your market and your sample (`from`, `to`, symbols per market)? A study on a sample the lake does not have is a dth request, not a workaround.
- Is the series stale? `hph datasets` flags tables later than their cadence allows; `dth doctor` checks the lake as a whole.
- Which time word does the table use? Slow data (macro releases, fundamentals, free float, filings) must be joined on `available_at` (`dth` skill, `references/point-in-time.md`).
- Read the table's `caveats`: they say what is not safe to use.

## Missing or wrong data
Do not download or hand-build it here. Ask dth: `dth update <dataset>` refreshes, the `dth` skill (`references/ingest-and-extract.md`) adds a source, `dth validate <table>` explains quality problems.
If the lake is not installed: `dth doctor`, then `dth install` in the dth checkout. `hph doctor` reports whether `dth` and the lake are reachable, and whether a study can `import dth`.
