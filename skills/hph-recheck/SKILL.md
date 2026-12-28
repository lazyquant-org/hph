---
name: hph-recheck
description: Test a saved hypothesis again on newer data and tell what changed. Use when somebody says "check it again", "is it still true", "check this idea again next week" or "what is due", and when a scheduler of the agent harness starts the weekly check. Covers `hph recheck` (now, with new data, on a day, all that are due) and `hph history` (every result with its data dates).
---

# hph-recheck: does the finding still hold?

A saved hypothesis remembers the data it was tested on. A recheck runs **the same test** on the data of today and saves a new result beside the old ones. It never changes the test, a threshold or a period, and never an earlier result.

```bash
hph recheck 14 --update              # dth loads new days of the tables of this study, then the same test runs
hph recheck 14                       # the same without loading anything
hph recheck 14 --every 7d            # look again every week (runs nothing now);  --on 2027-01-04 for one day;  --on none clears it
hph recheck --due --update           # every hypothesis whose day has come
hph history 14                       # all results: data dates, versions, decision, what changed
```
Add `--json` for the full answer. hph has no scheduler: a day that has come is tested when somebody runs `hph recheck --due`. Do that when the person asks, or let the scheduler of your agent harness run it.

## What you tell the person
1. **The decision first.** If it changed, that is the first sentence, **also when a finding no longer holds**: "It was ACCEPTED on data to 3 January; on data to 10 January it is REJECTED." Never leave out a finding that is gone, and never look for another test, period or threshold that brings it back.
2. The data dates of both results, the metric and the p-value.
3. The new days and the days both results share, when the answer has them (`days`). A few new days alone say little: tell how many there are.
4. Everything under `notes`, and `code_changed`: when the code of the pipeline changed, the two results are not comparable.

| `outcome` | It means | You |
|---|---|---|
| `tested` | a new result is saved | report as above |
| `no_newer_data` | code, sources and versions are those of the last result; nothing ran | say so; `--update` asks dth for new days, `--force` runs it anyway |
| `source_missing` | a table or file is not there; nothing ran | name it. The 22 studies in git always answer this: they read files that are no longer in the repository. Do not put a table of dth in their place: that is another study |
| `failed` | the run failed and is saved as failed; the earlier result still counts | give the reason. `No module named 'dth'`: run `make dth` in the checkout, then the recheck again. Fix the pipeline only for a fault in the code, never to change the decision |
| `busy` | the same hypothesis is being tested right now | wait; do not start it again |

## An example
> **Person:** Save this idea and check it again next week.
>
> **Agent:** runs the study with `hph-loop` until `hph audit` passes, then `hph recheck 23 --every 7d`.
> "Saved as #23: ACCEPTED on data to 3 January (t = 2.8, p = 0.005). I have set the next check for 11 January. Ask me then, or let your scheduler run `hph recheck --due --update`."
>
> **Person** (a week later): Check it.
>
> **Agent:** `hph recheck --due --update --json`
> "The decision changed: #23 was ACCEPTED, now it is REJECTED, so the finding no longer holds. The data now goes to 10 January (t = 1.4, p = 0.16). On the days both results share the test still says ACCEPTED; the five new days alone are too few to say anything. The code is the same, so the two results are comparable. The first result is still there: `hph history 23`."

## Where the data comes from decides what a recheck can do
The answer names the way of each source.

| Way | How hph knows that it changed | `--update` |
|---|---|---|
| through dth | the version and data date of the table | loads new days |
| a file inside the data lake of dth | counts as its table | loads new days |
| any other local file | its checksum; the data date is what the pipeline states (`finalize(..., data_to="2027-01-03")`), else `unknown` | dth cannot update it: its owner renews the file, then `hph recheck` runs on the new content |

**In every new study read all data through dth** (`import dth; dth.load(...)`): only then can `--update` bring new days.

To see new days and shared days apart, the pipeline asks for the period and tests only the days in it:
```python
from hypo_harness.pipeline import period
first, last = period()                       # (None, None) in every ordinary run
if first: tested = tested.filter(pl.col("date") >= pl.lit(first).str.to_date())
if last:  tested = tested.filter(pl.col("date") <= pl.lit(last).str.to_date())
```
Filter the days that are tested, after rolling windows are filled. Without it the answer says that this is not possible for the study.
A pipeline finds its folder from its own `__file__`: a recheck runs it in a copy, so that the first result stays.
