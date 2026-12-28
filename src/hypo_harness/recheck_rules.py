"""What `hph recheck` decides, without any input or output: no file, no database, no clock (rules REC-1 to REC-9, docs/CLI_AND_DAEMON.md).

A **read** is what a study asks for: `{"way", "table", "market", "path"}`, where a market of None means all markets of the table. A **source** is what
stood there at one moment: a read plus `data_to`, `collected_at` and `version` (a table) or `sha256` (a file). None always means unknown, and nothing is
guessed: an unknown version is equal to no version.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

DECISIONS = ("ACCEPTED", "REJECTED", "INCONCLUSIVE")
RUNNING, DONE, FAILED = "RUNNING", "DONE", "FAILED"
THROUGH_DTH, LAKE_FILE, LOCAL_FILE = "dth", "lake_file", "local_file"
WAYS = {THROUGH_DTH: "through dth", LAKE_FILE: "file in the data lake of dth", LOCAL_FILE: "local file"}


# ------------------------------------------------------------------------------------------------ the results of one hypothesis
def current(results: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The result that counts: the last one that ended well (REC-4). A failed or running one never does."""
    return max((r for r in results if r["state"] == DONE), key=lambda r: r["number"], default=None)


def next_number(results: Iterable[Dict[str, Any]]) -> int:
    return max((r["number"] for r in results), default=0) + 1


# ------------------------------------------------------------------------------------------------ is there something to test? (REC-2, REC-9)
def _name(source: Dict[str, Any]) -> tuple:
    return ("file", source.get("path")) if source["way"] == LOCAL_FILE else ("table", source.get("table"), source.get("market"))


def _stamp(source: Dict[str, Any]) -> Optional[tuple]:
    """What changes exactly when the content does; None when that is not known."""
    if source["way"] != LOCAL_FILE and source.get("version") is not None:
        return ("version", source["version"])
    return ("sha256", source["sha256"]) if source.get("sha256") else None


def same_data(before: Optional[List[Dict[str, Any]]], now: List[Dict[str, Any]]) -> bool:
    """True only when it is certain: the same sources, each with a known and equal version or checksum."""
    if not before or not now:
        return False
    old, new = {}, {}
    for side, sources in ((old, before), (new, now)):
        for s in sources:
            side.setdefault(_name(s), set()).add(_stamp(s))
    return old == new and not any(None in stamps for stamps in old.values())


def changed_sources(before: Optional[List[Dict[str, Any]]], now: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The sources of `now` that are new or not certainly as in `before`."""
    known = {(_name(s), _stamp(s)) for s in before or [] if _stamp(s)}
    return [s for s in now if (_name(s), _stamp(s)) not in known]


def code_changed(before: Optional[str], now: Optional[str]) -> Optional[bool]:
    """REC-3; None when one of the two checksums is unknown."""
    return None if not before or not now else before != now


class Plan(NamedTuple):
    outcome: str                    # source_missing | no_newer_data | run
    missing: List[Dict[str, Any]]


def plan(last: Optional[Dict[str, Any]], now: List[Dict[str, Any]], missing: List[Dict[str, Any]], code: Optional[str], force: bool = False) -> Plan:
    """A missing source stops everything, `force` too: there is nothing to run on. Then: the same code on the same data needs no second test."""
    if missing:
        return Plan("source_missing", missing)
    if not force and last and code_changed(last.get("code_sha256"), code) is False and same_data(last.get("sources"), now):
        return Plan("no_newer_data", [])
    return Plan("run", [])


# ------------------------------------------------------------------------------------------------ what is told first (REC-3, REC-5)
def decision_changed(before: Optional[Dict[str, Any]], after: Dict[str, Any]) -> Optional[bool]:
    return None if not before or not before.get("decision") else before["decision"] != after["decision"]


def headline(before: Optional[Dict[str, Any]], after: Dict[str, Any], changed_code: Optional[bool]) -> str:
    """The first sentences of the answer. A changed decision comes first, then whether the two results can be compared at all."""
    new = after["decision"]
    if not before or not before.get("decision"):
        return f"First result: {new}."
    old, number = before["decision"], before["number"]
    if old != new:
        said = f"The decision changed: it was {old} in result {number}, now it is {new}."
        if old == "ACCEPTED":
            said += " The finding no longer holds."
        elif new == "ACCEPTED":
            said += " The hypothesis is supported now."
    else:
        said = f"The decision is still {new}."
    if changed_code:
        said += f" The code of the pipeline changed since result {number}, so the two results are not comparable."
    elif changed_code is None:
        said += f" The code of result {number} is unknown, so nobody can say if the two results are comparable."
    return said


# ------------------------------------------------------------------------------------------------ new days and shared days (REC-6)
class Split(NamedTuple):
    shared_to: Optional[str]        # the last day both results cover
    new_from: Optional[str]
    why_not: Optional[str]


def split_days(before: Optional[Dict[str, Any]], now: List[Dict[str, Any]], can_run_for_a_period: bool) -> Split:
    """The day at which the data of the last result ended. Days after it are new."""
    if not can_run_for_a_period:
        return Split(None, None, "this study cannot be run for a period: its pipeline does not ask hypo_harness.pipeline.period()")
    if not before:
        return Split(None, None, "there is no earlier result")
    old = [day(s.get("data_to")) for s in before.get("sources") or []]
    if not any(old):
        return Split(None, None, "the day up to which the data of the earlier result goes is unknown")
    end = max(d for d in old if d)
    new = [d for d in (day(s.get("data_to")) for s in now) if d]
    if not new or max(new) <= end:
        return Split(None, None, f"no source has a day after {end}")
    return Split(end, (date.fromisoformat(end) + timedelta(days=1)).isoformat(), None)


def day(value: Any) -> Optional[str]:
    """`YYYY-MM-DD`, or None for everything that is no day."""
    text = str(value)[:10] if value else ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def stated_day(data_to: Any, path: str) -> Optional[str]:
    """What a pipeline states about a local file: one day for all of them, or a day by path or file name (REC-8)."""
    if isinstance(data_to, dict):
        name = path.rsplit("/", 1)[-1]
        return day(data_to.get(path) or data_to.get(name) or data_to.get(name.split(".", 1)[0]))
    return day(data_to)


# ------------------------------------------------------------------------------------------------ the next day to look again
def days_of(text: str) -> int:
    """`7d` -> 7, `2w` -> 14."""
    unit = {"d": 1, "w": 7}.get(text[-1:].lower())
    if not unit or not text[:-1].isdigit() or not 0 < int(text[:-1]) * unit <= 3660:
        raise ValueError(f"--every wants a number of days or weeks such as 7d or 2w, got {text!r}")
    return int(text[:-1]) * unit


def due(next_on: Optional[str], today: str) -> bool:
    return bool(next_on) and next_on <= today


def next_day(next_on: str, every_days: Optional[int], today: str) -> Optional[str]:
    """After a check on `today`: the next day of the rhythm that is still to come, or None when it was asked for once."""
    if not due(next_on, today):
        return next_on
    if not every_days:
        return None
    start, now = date.fromisoformat(next_on), date.fromisoformat(today)
    return (start + timedelta(days=((now - start).days // every_days + 1) * every_days)).isoformat()
