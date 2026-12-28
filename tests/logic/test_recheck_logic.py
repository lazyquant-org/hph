"""The rules REC-1 to REC-9 as properties. What a crash or a second process can break is played on the real recheck with its real store: every story of one
round, and drawn ones of two. The rest are the pure decisions of `recheck_rules`. The last test compares the code with the runs the TLA+ model accepted.
In `logic.json` the rules are called REC-R1 to REC-R9, because its IDs have that form."""

from __future__ import annotations

import itertools
from datetime import date, timedelta

from hypothesis import strategies as st

from logic import saved
from logic.every import every
from logic.recheck_record import record
from logic.recheck_world import MOMENTS, RUNS, World

from hypo_harness import recheck
from hypo_harness import recheck_rules as rules

ROUND = (MOMENTS, MOMENTS, RUNS, MOMENTS)                      # lock, begin, run, finish
ONE_ROUND = list(itertools.product(*ROUND))
TWO_ROUNDS = st.tuples(*(st.sampled_from(m) for m in ROUND * 2)).map(lambda script: (script,))
ENDED = ("DONE", "FAILED")
_played: list[tuple] = []


def stories():
    """Every story of one round, with a healthy one after it. Played once for the rules together."""
    if not _played:
        for script in ONE_ROUND:
            _played.append((script, World(script).play(1)))
    return _played


# ------------------------------------------------------------------------------------------------ a crash, a second process, a lost lock
def check_rec_1(script, world):
    ended: dict = {}
    for rows in world.seen:
        for number, row in ended.items():
            assert rows.get(number) == row, f"REC-R1: script {script}, expected result {number} to stay {row}, got {rows.get(number)}"
        ended = {n: r for n, r in rows.items() if r[0] in ENDED}


def check_rec_4(script, world):
    for rows, (number, decision) in zip(world.seen[1:], world.shown):
        done = max(n for n, r in rows.items() if r[0] == "DONE")
        assert (number, decision) == (done, rows[done][1]), f"REC-R4: script {script}, expected the hypothesis to show result {done}, got {number} ({decision})"
        running = [n for n, r in rows.items() if r[0] == "RUNNING"]
        assert len(running) <= 1, f"REC-R4: script {script}, expected one running result at most, got {running}"
    last = world.seen[-1]
    assert world.outcomes[-1] == "tested" and last[max(last)][0] == "DONE", f"REC-R4: script {script}, expected the healthy recheck at the end to count, got {last}"
    left = [n for n, r in last.items() if r[0] == "RUNNING" or (r[0] == "FAILED" and not r[3])]
    assert not left, f"REC-R4: script {script}, expected each stopped run to be failed with a reason, got {left}"


def check_rec_7(script, world):
    testing: dict = {}
    lost = False
    for event in world.events:
        kind, process = event["event"], event["process"]
        if kind == "lock" and not event["ok"]:
            assert not any(e["process"] == process and e["event"] != "lock" for e in world.events), f"REC-R7: script {script}, expected {process} to do nothing, got more"
        lost = lost or kind == "lose"
        if kind == "begin":
            assert lost or not testing, f"REC-R7: script {script}, expected one test at a time, got {process} beside {list(testing)}"
            testing[process] = True
        if kind in ("finish", "fail", "crash"):
            testing.pop(process, None)


def test_rec_1_a_result_that_ended_never_changes():
    for script, world in stories():
        check_rec_1(script, world)


def test_rec_4_the_last_result_that_ended_well_counts():
    for script, world in stories():
        check_rec_4(script, world)


def test_rec_7_the_second_of_two_does_nothing():
    for script, world in stories():
        check_rec_7(script, world)
    asked = [w for s, w in stories() if s == ("ok", "ok", "another_asks", "ok")]
    assert [e["ok"] for e in asked[0].events if e["event"] == "lock"] == [True, False, True], "REC-R7: the second one was refused"


@every(TWO_ROUNDS, (("ok", "ok", "dies_before", "ok") * 2,), share=50)
def test_two_rounds_keep_rec_1_4_and_7(script):
    world = World(script).play(2)
    check_rec_1(script, world), check_rec_4(script, world), check_rec_7(script, world)


# ------------------------------------------------------------------------------------------------ the decisions
TABLES = st.builds(lambda name, market, version, end: {"way": "dth", "table": name, "market": market, "path": None, "data_to": end, "collected_at": None, "version": version, "sha256": None},
                   st.sampled_from(["prices", "rates"]), st.sampled_from([None, "us", "vn"]), st.sampled_from([None, 0, 1, 2]), st.sampled_from([None, "2027-01-03", "2027-01-09"]))
FILES = st.builds(lambda name, sha, end: {"way": "local_file", "table": None, "market": None, "path": name, "data_to": end, "collected_at": None, "version": None, "sha256": sha},
                  st.sampled_from(["a.csv", "b.csv"]), st.sampled_from([None, "x", "y"]), st.sampled_from([None, "2027-01-03"]))
SOURCES = st.lists(TABLES | FILES, max_size=4)
CODES = st.sampled_from([None, "c1", "c2"])
DECISIONS = st.sampled_from(rules.DECISIONS)


def result(number, decision, found, code):
    return {"number": number, "state": "DONE", "decision": decision, "sources": found, "code_sha256": code}


def names(found):
    return {(s["way"], s["table"], s["market"], s["path"]): (s["version"], s["sha256"]) for s in found}


@every(st.tuples(SOURCES, SOURCES | st.just("same"), CODES, CODES, st.booleans()))
def test_rec_2_nothing_runs_exactly_when_all_is_known_and_equal(before, now, old_code, code, force):
    now = [dict(s, data_to=None) for s in reversed(before)] if now == "same" else now
    got = rules.plan(result(1, "ACCEPTED", before, old_code), now, [], code, force).outcome
    pairs = lambda found: {(k, v) for s in found for k, v in names([s]).items()}  # noqa: E731
    known = bool(before) and bool(now) and all(any(x is not None for x in v) for _, v in pairs(before) | pairs(now))
    expected = "no_newer_data" if not force and old_code and old_code == code and known and pairs(before) == pairs(now) else "run"
    assert got == expected, f"REC-R2: before {before} {old_code}, now {now} {code}, force {force}, expected {expected}, got {got}"


@every(st.tuples(DECISIONS, DECISIONS, CODES, CODES))
def test_rec_3_changed_code_is_said(old, new, old_code, code):
    before, after = result(1, old, [], old_code), result(2, new, [], code)
    changed = rules.code_changed(old_code, code)
    text = rules.headline(before, after, changed)
    comparable = bool(old_code) and old_code == code
    assert changed is (None if not old_code or not code else old_code != code), f"REC-R3: {old_code} and {code}, got {changed}"
    assert ("comparable" not in text) == comparable, f"REC-R3: code {old_code} then {code}, expected it to be said unless equal, got {text!r}"


@every(st.tuples(DECISIONS, DECISIONS, CODES, CODES))
def test_rec_5_a_changed_decision_is_said_first(old, new, old_code, code):
    before, after = result(1, old, [], old_code), result(2, new, [], code)
    text, told = rules.headline(before, after, rules.code_changed(old_code, code)), rules.decision_changed(before, after)
    expected = f"The decision changed: it was {old} in result 1, now it is {new}." if old != new else f"The decision is still {new}."
    assert told == (old != new) and text.startswith(expected), f"REC-R5: {old} then {new}, expected {expected!r} first, got {text!r}"
    assert ("no longer holds" in text) == (old == "ACCEPTED" and new != old), f"REC-R5: {old} then {new}, got {text!r}"


DAYS = st.integers(0, 40).map(lambda n: (date(2027, 1, 1) + timedelta(days=n)).isoformat())
ENDS = st.lists(st.none() | DAYS, max_size=3).map(lambda ends: [{"way": "dth", "data_to": e} for e in ends])


@every(st.tuples(ENDS, ENDS, st.booleans(), DAYS))
def test_rec_6_each_day_is_new_or_shared_and_never_both(before, now, able, some_day):
    old, new = [s["data_to"] for s in before if s["data_to"]], [s["data_to"] for s in now if s["data_to"]]
    split = rules.split_days(result(1, "ACCEPTED", before, "c"), now, able)
    possible = able and bool(old) and bool(new) and max(new) > max(old)
    assert (split.why_not is None) == possible, f"REC-R6: {old} then {new}, able {able}, expected possible {possible}, got {split}"
    if possible:
        shared, fresh = some_day <= split.shared_to, some_day >= split.new_from
        assert shared != fresh and fresh == (some_day > max(old)), f"REC-R6: {some_day} with {split}, expected it in one part, got shared {shared}, new {fresh}"


@every(st.tuples(FILES, st.sampled_from(["x", "y"]), st.none() | DAYS | st.just("no day")))
def test_rec_8_a_local_file_counts_by_its_checksum(file, sha, stated):
    before, now = {**file, "sha256": "x"}, {**file, "sha256": sha}
    outcome = rules.plan(result(1, "ACCEPTED", [before], "c"), [now], [], "c").outcome
    assert outcome == ("no_newer_data" if sha == "x" else "run"), f"REC-R8: checksum x then {sha}, got {outcome}"
    end = rules.stated_day(stated, file["path"])
    shown = recheck.shown_source({**now, "data_to": end})
    expected = stated if stated and stated != "no day" else "unknown"
    assert (shown["way"], shown["data_to"]) == ("local file", expected), f"REC-R8: stated {stated}, expected {expected}, got {shown}"


@every(st.tuples(SOURCES, st.lists(TABLES | FILES, min_size=1, max_size=3), CODES, st.booleans()))
def test_rec_9_a_missing_source_stops_everything_and_is_named(now, missing, code, force):
    got = rules.plan(result(1, "ACCEPTED", now, code), now, missing, code, force)
    assert got == ("source_missing", missing), f"REC-R9: missing {missing}, force {force}, expected all of them named, got {got}"


def test_saved_recheck_runs():
    compare("recheck", record())


def compare(name, got):
    expected = saved.runs(name)
    assert sorted(got) == sorted(expected), saved.ADVICE
    for run, events in got.items():
        wrong = saved.difference(expected[run], events)
        assert not wrong, f"the run {run}, {wrong}. {saved.ADVICE}"
