"""The rules REC-1 to REC-9 of `hph recheck`: the decisions alone, the store on both backends, and what the tracker sees. The commands are in test_recheck_cli.py."""
import json
import os
import subprocess
import sys

import polars as pl
import pytest

from hypo_harness import config, datasets, db, recheck, recheck_rules as rules, sources, study_files
from hypo_harness.recheck import Recheck, RunFailed
from hypo_harness.results import STOPPED, Results

TABLE = "invented_prices"


def table(version=4, data_to="2027-01-03", market="us", way="dth", name=TABLE, sha=None, path=None):
    return {"way": way, "table": name, "market": market, "path": path, "data_to": data_to, "collected_at": "2027-01-04T06:00:00Z", "version": version, "sha256": sha}


def file(sha="a" * 64, path="mine/numbers.csv", data_to=None):
    return {"way": "local_file", "table": None, "market": None, "path": path, "data_to": data_to, "collected_at": None, "version": None, "sha256": sha}


def result(number=1, state="DONE", decision="ACCEPTED", found=None, code="c" * 64):
    return {"number": number, "state": state, "decision": decision, "sources": [table()] if found is None else found, "code_sha256": code}


# ------------------------------------------------------------------------------------------------ the decisions alone
def test_rec_2_the_same_code_tables_and_versions_run_nothing():
    last = result(found=[table(), file()])
    assert rules.plan(last, [file(), table(data_to="2027-01-09")], [], "c" * 64).outcome == "no_newer_data", "the version decides, and the order does not"
    assert rules.plan(last, [file(), table()], [], "c" * 64, force=True).outcome == "run"


@pytest.mark.parametrize("now", [[table(version=5), file()], [table(), file(sha="b" * 64)], [table()], [table(), file(), table(name="another_table")], [table(market="vn"), file()], []])
def test_rec_2_other_data_runs(now):
    assert rules.plan(result(found=[table(), file()]), now, [], "c" * 64).outcome == "run"


@pytest.mark.parametrize("last, now, code", [
    (None, [table()], "c"), (result(code="d" * 64), [table()], "c" * 64), (result(code=None), [table()], "c" * 64), ({**result(), "sources": None}, [table()], "c" * 64),
    (result(found=[table(version=None)]), [table(version=None)], "c" * 64), (result(found=[file(sha=None)]), [file(sha=None)], "c" * 64)])
def test_rec_2_unknown_is_never_the_same(last, now, code):
    assert rules.plan(last, now, [], code).outcome == "run"


def test_rec_3_changed_code_is_said():
    assert rules.code_changed("a", "a") is False and rules.code_changed("a", "b") is True and rules.code_changed(None, "b") is None
    assert "not comparable" in rules.headline(result(), result(2), True)
    assert "not comparable" not in rules.headline(result(), result(2), False)
    assert "unknown" in rules.headline(result(), result(2), None)


def test_rec_4_a_failed_or_running_result_is_never_the_current_one():
    assert rules.current([result(1), result(2, "FAILED", None), result(3, "RUNNING", None)])["number"] == 1
    assert rules.current([result(1, "FAILED", None)]) is None
    assert rules.next_number([result(1), result(2, "FAILED", None)]) == 3


@pytest.mark.parametrize("old, new, words", [("ACCEPTED", "REJECTED", "no longer holds"), ("ACCEPTED", "INCONCLUSIVE", "no longer holds"), ("REJECTED", "ACCEPTED", "supported now"),
                                             ("REJECTED", "INCONCLUSIVE", "changed")])
def test_rec_5_a_changed_decision_comes_first(old, new, words):
    for changed_code in (True, False, None):
        text = rules.headline(result(decision=old), result(2, decision=new), changed_code)
        assert text.startswith(f"The decision changed: it was {old} in result 1, now it is {new}.") and words in text
    assert rules.headline(result(decision=new), result(2, decision=new), False) == f"The decision is still {new}."


def test_rec_6_new_days_begin_after_the_last_day_of_the_earlier_result():
    last = result(found=[table(data_to="2027-01-03"), table(name="another_table", data_to="2026-12-31")])
    assert rules.split_days(last, [table(5, "2027-01-08")], True) == ("2027-01-03", "2027-01-04", None)
    assert "cannot be run for a period" in rules.split_days(last, [table(5, "2027-01-08")], False).why_not
    assert "unknown" in rules.split_days(result(found=[file()]), [file("b" * 64)], True).why_not
    assert "no source has a day after 2027-01-03" in rules.split_days(last, [table(5, "2027-01-03")], True).why_not
    assert rules.split_days(None, [table()], True).why_not


def test_rec_8_a_stated_day_and_else_unknown():
    assert rules.stated_day("2027-01-03", "mine/numbers.csv") == "2027-01-03"
    assert rules.stated_day({"numbers.csv": "2027-01-03"}, "mine/numbers.csv") == "2027-01-03"
    assert rules.stated_day({"other.csv": "2027-01-03"}, "mine/numbers.csv") is None
    assert rules.stated_day("last week", "mine/numbers.csv") is None and rules.stated_day(None, "x") is None
    assert recheck.shown_source(file())["data_to"] == "unknown" and recheck.shown_source(table(data_to=None))["data_to"] is None
    assert [recheck.shown_source({**table(), "way": w})["way"] for w in ("dth", "lake_file", "local_file")] == ["through dth", "file in the data lake of dth", "local file"]


def test_rec_9_a_missing_source_stops_everything():
    for force in (False, True):
        assert rules.plan(result(), [table()], [file()], "c" * 64, force) == ("source_missing", [file()])


def test_the_day_to_look_again():
    assert rules.days_of("7d") == 7 and rules.days_of("2w") == 14
    for wrong in ("7", "d", "0d", "-1d", "1.5d", "x7d", ""):
        with pytest.raises(ValueError):
            rules.days_of(wrong)
    assert rules.next_day("2027-01-04", 7, "2027-01-04") == "2027-01-11"
    assert rules.next_day("2027-01-04", 7, "2027-02-01") == "2027-02-08", "missed days are not made up for"
    assert rules.next_day("2027-01-04", 7, "2027-01-03") == "2027-01-04" and rules.next_day("2027-01-04", None, "2027-01-04") is None


# ------------------------------------------------------------------------------------------------ the steps, on the real store of both backends
class FakeData:
    def __init__(self, version=5):
        self.version, self.updated, self.missing = version, [], []

    def dates(self):
        return {"ok": True, "data": [{k: v for k, v in table(self.version, "2027-01-08").items() if k in datasets.DATE_FIELDS}]}

    def update(self, tables):
        self.updated.append(tables)
        return {"ok": True, "data": {}}

    def look(self, reads, root, dates):
        return sources.Look([table(self.version, "2027-01-08")], self.missing)

    def tables(self):
        return [TABLE]


class FakeRunner:
    """Writes other files into the copy and answers a decision."""

    def __init__(self, decision="REJECTED", then=None):
        self.decision, self.then, self.runs = decision, then, 0

    def interpreter(self, python):
        return sys.executable

    def run(self, space, hypothesis, python, known, first=None, last=None):
        self.runs += 1
        with open(os.path.join(space.copy, "main.pdf"), "w") as f:
            f.write(f"paper of run {self.runs}")
        if self.then:
            self.then(space)
        row = {"status": self.decision, "metric_name": "mean", "metric_value": -1.0, "p_value": None, "summary_findings": "new"}
        return {"row": row, "metrics": {"mean": -1.0}, "duration_seconds": 0.1, "reads": [sources.read_of("dth", TABLE, "us")], "sums": {}, "words": [], "period_asked": False}


@pytest.fixture
def saved(tmp_path, any_dsn):
    """(store, root, study): one hypothesis with a result of before 3.1 and its files."""
    root = tmp_path / "repo"
    study = root / "researches" / "res_900_invented"
    (study / "code").mkdir(parents=True)
    (study / "code" / "run_pipeline.py").write_text("print('invented')\n")
    (study / "main.pdf").write_text("paper of the first result")
    db.record_hypothesis("t", "s", "h0", "h1", "invented", dataset_dependencies=[TABLE], metric_name="mean", metric_value=2.0, p_value=0.01, status="ACCEPTED",
                         summary_findings="old", report_dir="researches/res_900_invented", pdf_path="researches/res_900_invented/main.pdf", db_path=any_dsn)
    return Results(any_dsn), str(root), study


def one(saved, runner=None, data=None):
    return Recheck(saved[0], data or FakeData(), runner or FakeRunner(), root=saved[1])


def numbers(store):
    return [(r["number"], r["state"], r["decision"]) for r in store.all(1)]


def test_rec_1_each_test_is_a_new_result_and_the_earlier_one_stays(saved):
    store, root, study = saved
    answer = one(saved).run(1)
    assert answer["outcome"] == "tested" and answer["decision_changed"] is True
    first, second = store.all(1)
    assert (first["decision"], first["metric_value"], first["sources"], first["code_sha256"]) == ("ACCEPTED", 2.0, None, None)
    assert (second["number"], second["decision"], second["sources"][0]["version"], second["sources"][0]["data_to"]) == (2, "REJECTED", 5, "2027-01-08")
    assert second["code_sha256"] == sources.code_checksum(str(study)) and second["started_at"] <= second["finished_at"]
    assert (study / "main.pdf").read_text() == open(os.path.join(root, first["result_dir"], "main.pdf")).read() == "paper of the first result"
    assert open(os.path.join(root, second["pdf_path"])).read() == "paper of run 1"
    again = one(saved, FakeRunner("ACCEPTED"), FakeData(6)).run(1)
    assert again["result"]["number"] == 3 and store.all(1)[:2] == [first, second]


def test_rec_2_nothing_runs_on_the_same_data(saved):
    one(saved).run(1)
    runner = FakeRunner()
    assert one(saved, runner).run(1)["outcome"] == "no_newer_data" and runner.runs == 0
    assert one(saved, runner).run(1, force=True)["outcome"] == "tested" and runner.runs == 1


def test_rec_4_a_failed_run_keeps_its_reason_and_changes_nothing_else(saved):
    store, _, _ = saved
    before = store.hypothesis(1)

    def fault(space):
        raise RunFailed("an invented fault")

    answer = one(saved, FakeRunner(then=fault)).run(1)
    assert answer["outcome"] == "failed" and "an invented fault" in answer["message"]
    assert numbers(store) == [(1, "DONE", "ACCEPTED"), (2, "FAILED", None)] and store.all(1)[1]["reason"] == "an invented fault"
    assert store.hypothesis(1) == before and rules.current(store.all(1))["number"] == 1


def test_rec_4_a_stopped_run_is_failed_and_the_next_one_goes_on(saved):
    store, _, _ = saved

    def power_cut(space):
        raise SystemExit                       # nothing below runs, as when the process is killed

    with pytest.raises(SystemExit):
        one(saved, FakeRunner(then=power_cut)).run(1)
    assert numbers(store)[1] == (2, "RUNNING", None) and rules.current(store.all(1))["number"] == 1
    answer = one(saved).run(1)
    assert numbers(store) == [(1, "DONE", "ACCEPTED"), (2, "FAILED", None), (3, "DONE", "REJECTED")] and store.all(1)[1]["reason"] == STOPPED
    assert "saved as failed" in answer["notes"][0]


def test_rec_5_the_hypothesis_shows_the_decision_of_the_last_test(saved):
    store, _, _ = saved
    one(saved).run(1)
    h = store.hypothesis(1)
    assert (h["status"], h["metric_value"], h["p_value"], h["summary_findings"]) == ("REJECTED", -1.0, None, "new") and "history/002" in h["pdf_path"]
    assert (h["statement"], h["null_hypothesis"], h["alt_hypothesis"], h["report_dir"]) == ("s", "h0", "h1", "researches/res_900_invented")


def test_rec_7_the_second_of_two_runs_stops(saved):
    store, _, _ = saved
    said = []

    def second(space):                          # in a process of its own: a lock is held by a process
        code = ("import sys; sys.path[:0] = sys.argv[3:]; from hypo_harness.results import Results; from hypo_harness.recheck import Recheck; "
                "print(Recheck(Results(sys.argv[1]), root=sys.argv[2]).run(1)['outcome'])")
        done = subprocess.run([sys.executable, "-c", code, store.db_path, saved[1], *sys.path], capture_output=True, text=True, timeout=60)
        said.append(done.stdout.strip() or done.stderr)

    assert one(saved, FakeRunner(then=second)).run(1)["outcome"] == "tested"
    assert said == ["busy"] and numbers(store) == [(1, "DONE", "ACCEPTED"), (2, "DONE", "REJECTED")]


def test_rec_7_who_lost_the_lock_saves_nothing(saved):
    """The connection that held the lock broke, and another test came in the meantime: the later one counts."""
    store, root, study = saved

    class NoLock(Results):
        def lock(self, hypothesis_id):
            return type("Lost", (), {"acquire": lambda self: True, "release": lambda self: None})()

    def other(space):
        assert Recheck(NoLock(store.db_path), FakeData(7), FakeRunner("INCONCLUSIVE"), root=root).run(1)["outcome"] == "tested"

    answer = Recheck(NoLock(store.db_path), FakeData(), FakeRunner(then=other), root=root).run(1)
    assert answer["outcome"] == "failed" and "took over" in answer["message"]
    assert numbers(store) == [(1, "DONE", "ACCEPTED"), (2, "FAILED", None), (3, "DONE", "INCONCLUSIVE")]
    assert store.hypothesis(1)["status"] == "INCONCLUSIVE" and sorted(os.listdir(study / "history")) == ["001", "003"]


def test_rec_8_update_asks_dth_for_the_tables_and_names_the_local_files(saved):
    store, root, _ = saved
    db.update_hypothesis_fields(1, store.db_path, dataset_dependencies=[TABLE, "mine/numbers.csv"])
    data = FakeData()
    answer = one(saved, data=data).run(1, update=True)
    assert data.updated == [[TABLE]] and "dth cannot update mine/numbers.csv: it is a local file. Its owner has to renew it." in answer["notes"]


def test_rec_9_a_missing_source_is_named_and_nothing_is_saved(saved):
    data, runner = FakeData(), FakeRunner()
    data.missing = [sources.read_of("local_file", path="mine/numbers.csv")]
    answer = one(saved, runner, data).run(1, force=True)
    assert answer["outcome"] == "source_missing" and "mine/numbers.csv" in answer["message"] and runner.runs == 0
    assert numbers(saved[0]) == [(1, "DONE", "ACCEPTED")] and not (saved[2] / "history").exists()


# ------------------------------------------------------------------------------------------------ what stands at a source (REC-8, REC-9)
@pytest.fixture
def lake(tmp_path, monkeypatch):
    """An invented lake in the empty home of the test."""
    home = tmp_path / "home" / ".lazyquant" / "dth"
    for market in ("us", "vn"):
        folder = home / "data" / "market" / TABLE / f"market={market}"
        folder.mkdir(parents=True)
        pl.DataFrame({"value": [1.0]}).write_parquet(folder / "part.parquet")
    return home


def test_declared_sources_by_their_way(lake, tmp_path):
    inside = str(lake / "data" / "market" / TABLE / "market=us" / "part.parquet")
    reads, unclear = sources.declared([TABLE, inside, "data/market/old_name.parquet", "prices of a broker, 2020"], str(tmp_path), ["shortname"])
    assert reads == [sources.read_of("dth", TABLE), sources.read_of("local_file", path="data/market/old_name.parquet")], "a file of a table that is read anyway is not named twice"
    assert unclear == ["prices of a broker, 2020"]
    (one_file,), _ = sources.declared([inside], str(tmp_path), [])
    assert one_file == sources.read_of("lake_file", TABLE, "us", f"data/market/{TABLE}/market=us/part.parquet")
    assert sources.declared(["shortname"], str(tmp_path), ["shortname"])[0] == [sources.read_of("dth", "shortname")]


def test_a_lake_file_counts_as_its_table_and_a_local_file_by_its_checksum(lake, tmp_path):
    (tmp_path / "numbers.csv").write_text("1\n")
    part = sources.read_of("lake_file", TABLE, "us", f"data/market/{TABLE}/market=us/part.parquet")
    reads = [sources.read_of("dth", TABLE), part, sources.read_of("local_file", path="numbers.csv")]
    dates = [{**table(4), "way": None}, {**table(9, market="vn"), "way": None}]
    found, missing = sources.look(reads, str(tmp_path), dates)
    assert not missing and [(s["way"], s["market"], s["version"]) for s in found] == [("dth", "us", 4), ("dth", "vn", 9), ("lake_file", "us", 4), ("local_file", None, None)]
    before = found[-1]["sha256"]
    (tmp_path / "numbers.csv").write_text("2\n")
    assert sources.look(reads, str(tmp_path), dates).sources[-1]["sha256"] != before
    unknown = sources.look(reads, str(tmp_path), None).sources
    assert [s["version"] for s in unknown] == [None] * 3 and unknown[1]["sha256"], "a dth without data dates: the file still has a checksum"


def test_a_source_that_is_gone_is_missing(lake, tmp_path):
    part = sources.read_of("lake_file", TABLE, "jp", f"data/market/{TABLE}/market=jp/part.parquet")
    reads = [sources.read_of("dth", "no_such_table"), part, sources.read_of("local_file", path="nothing.csv")]
    found, missing = sources.look(reads, str(tmp_path), [{**table(), "way": None}])
    assert not found and [m["path"] or m["table"] for m in missing] == ["no_such_table", part["path"], "nothing.csv"]


def test_the_checksum_of_the_code_sees_every_file(tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    assert sources.code_checksum(str(tmp_path)) is None
    (code / "run_pipeline.py").write_text("a")
    first = sources.code_checksum(str(tmp_path))
    (code / "__pycache__").mkdir()
    (code / "__pycache__" / "x.pyc").write_text("x")
    assert sources.code_checksum(str(tmp_path)) == first
    (code / "helper.py").write_text("b")
    assert sources.code_checksum(str(tmp_path)) != first


# ------------------------------------------------------------------------------------------------ what a pipeline reads, seen from inside
READS = """
import json, os, sys
sys.path[:0] = {path!r}
from hypo_harness import track
t = track.start({study!r})
import sqlite3, numpy as np, pandas as pd, polars as pl, pyarrow.parquet as pq
os.chdir({base!r})
{code}
print(json.dumps(t.answer()))
"""


@pytest.fixture
def seen(lake, tmp_path, monkeypatch):
    base = tmp_path / "work"
    (base / "study" / "code").mkdir(parents=True)
    (base / "study" / "results").mkdir()
    (base / "part").mkdir()
    pl.DataFrame({"value": [1.0]}).write_csv(base / "a.csv")
    pl.DataFrame({"value": [1.0]}).write_parquet(base / "a.parquet")
    pl.DataFrame({"value": [1.0]}).write_parquet(base / "part" / "b.parquet")
    (base / "a.json").write_text("[1]")
    (base / "study" / "code" / "settings.json").write_text("{}")
    import numpy as np

    np.save(base / "a.npy", np.zeros(2))
    package = tmp_path / "packages" / "dth"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(f"import polars as pl, json\nLAKE = {str(lake)!r}\ndef load(table, market=None):\n    json.load(open(LAKE + '/register.json'))\n"
                                         "    return pl.scan_parquet([LAKE + '/data/market/' + table + '/market=' + m + '/part.parquet' for m in ('us', 'vn')]).collect()\n")
    (lake / "register.json").write_text("[]")

    def run(code):
        done = subprocess.run([sys.executable, "-c", READS.format(path=[os.path.dirname(os.path.dirname(config.__file__)), str(package.parent)], study=str(base / "study"),
                                                                 base=str(base), code=code)], capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        return [(r["way"], r["table"] or os.path.relpath(r["path"], base), r["market"]) for r in json.loads(done.stdout.splitlines()[-1])["reads"]]

    run.lake = str(lake)
    return run


def test_the_tracker_sees_each_way(seen):
    lake_file = f"{seen.lake}/data/market/{TABLE}/market=us/part.parquet"
    assert seen(f"import dth; dth.load('{TABLE}', market='us')") == [("dth", TABLE, "us")], "through dth, with the market that was asked for"
    assert seen(f"import dth; dth.load('{TABLE}')") == [("dth", TABLE, None)]
    assert seen(f"pl.read_parquet({lake_file!r}); pd.read_parquet({lake_file!r})") == [("lake_file", TABLE, "us")]
    assert seen(f"pl.scan_parquet('{seen.lake}/data/**/*.parquet').collect()") == [("lake_file", TABLE, None)]
    code = "pl.read_csv('a.csv'); pd.read_parquet('a.parquet'); np.load('a.npy'); json.load(open('a.json')); pq.ParquetFile('part/b.parquet').read()"
    assert sorted(seen(code)) == sorted(("local_file", name, None) for name in ("a.csv", "a.parquet", "a.npy", "a.json", "part/b.parquet"))
    assert seen("pl.read_parquet('part/*.parquet')") == [("local_file", "part/*.parquet", None)]


def test_the_tracker_leaves_out_what_is_no_data_of_the_study(seen):
    code = ("json.load(open('study/code/settings.json')); open('study/results/out.json', 'w').write('1'); json.load(open('study/results/out.json')); "
            "pl.DataFrame({'a': [1]}).write_parquet('study/made.parquet'); pl.read_parquet('study/made.parquet'); "
            "open('made.csv', 'w').write('a\\n1\\n'); pl.read_csv('made.csv'); pl.read_csv(b'a\\n1\\n'); import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot")
    assert seen(code) == []


def test_the_tracker_reads_a_call_of_the_command_dth(seen, tmp_path):
    tool = tmp_path / "dth"
    tool.write_text("#!/bin/sh\ntrue\n")
    tool.chmod(0o755)
    assert seen(f"import subprocess; subprocess.run([{str(tool)!r}, 'get', '{TABLE}'])") == [("dth", TABLE, None)]
    assert seen(f"import subprocess; subprocess.run('{tool} get {TABLE} | cat', shell=True)") == [("dth", TABLE, None)]
    assert seen(f"import subprocess; subprocess.run([{str(tool)!r}, 'describe', '{TABLE}'])") == []


def test_the_data_dates_of_dth(tmp_path, monkeypatch):
    tool = tmp_path / "dth-stand-in"
    monkeypatch.setenv("DTH_BIN", str(tool))
    assert datasets.dates()["ok"] is False

    def answers(text, code=0):
        tool.write_text(f"#!/bin/sh\necho \"$@\" >> {tmp_path}/calls\ncat <<'X'\n{text}\nX\nexit {code}\n")
        tool.chmod(0o755)

    row = {"table": TABLE, "market": "us", "data_to": "2027-01-03", "collected_at": "2027-01-04T06:00:00Z", "version": 4, "rows": 3, "source": "invented"}
    answers(json.dumps([row]))
    assert datasets.dates() == {"ok": True, "data": [row]} and datasets.update([TABLE])["ok"] is True
    assert (tmp_path / "calls").read_text().splitlines() == ["dates --json", f"update {TABLE}"]
    for text, code in (("dth: invalid choice: 'dates'", 2), ("not json", 0), ('{"ok": true}', 0)):
        answers(text, code)
        assert datasets.dates()["ok"] is False and "no data dates" in datasets.dates()["error"]
    answers("busy", 3)
    assert "another update of dth is running" in datasets.update([TABLE])["error"]


# ------------------------------------------------------------------------------------------------ the files
def test_a_kept_result_is_never_replaced(tmp_path):
    study = tmp_path / "study"
    (study / "code").mkdir(parents=True)
    (study / "numbers.csv").write_text("1")
    (study / "main.pdf").write_text("one")
    first = study_files.keep(str(study), str(study), "002", [str(study / "numbers.csv")])
    (study / "main.pdf").write_text("two")
    second = study_files.keep(str(study), str(study), "002")
    assert (os.path.basename(first), os.path.basename(second)) == ("002", "002-2") and open(os.path.join(first, "main.pdf")).read() == "one"
    assert not os.path.exists(os.path.join(first, "numbers.csv")) and not os.path.exists(os.path.join(second, "history")), "no data and no history in it"
    assert [n for n in os.listdir(study / "history") if n.startswith(".")] == []


def test_the_copy_looks_like_the_repository(tmp_path):
    root = tmp_path / "repo"
    study = root / "researches" / "res_900_invented"
    (study / "code").mkdir(parents=True)
    (root / "mine").mkdir()
    (root / "mine" / "numbers.csv").write_text("1")
    (tmp_path / "beside").mkdir()
    (tmp_path / "beside" / "x.csv").write_text("2")
    space = study_files.Workspace(str(study), str(root / "runs"), 7)
    here = os.path.join(space.copy, "code")
    for path, real in (("../../../mine/numbers.csv", root / "mine" / "numbers.csv"), ("../../../../beside/x.csv", tmp_path / "beside" / "x.csv")):
        seen_at = os.path.normpath(os.path.join(here, path))
        assert open(seen_at).read() == real.read_text() and space.original(seen_at) == str(real) and space.seen(str(real)) == seen_at
    assert space.original(os.path.join(space.copy, "a.csv")) == str(study / "a.csv")
    study_files.remove_left_over(str(root / "runs"), 7)
    assert os.path.isdir(space.base), "it is in use"
    space.close()
    assert os.listdir(root / "runs") == [] and (root / "mine" / "numbers.csv").exists()


def test_a_period_is_for_hph_recheck_alone(monkeypatch):
    """A person who has the variables set by accident still gets a result on all days."""
    from hypo_harness.pipeline import period

    monkeypatch.setenv("HPH_PERIOD_FROM", "2027-01-04")
    assert period() == (None, None)
    monkeypatch.setenv("HPH_SCRATCH_DSN", "sqlite:////tmp/x.db")
    assert period() == ("2027-01-04", None)


def test_the_scratch_database_is_not_a_setting_of_dth(monkeypatch):
    """The pipeline runs with a database of its own. dth reads DATABASE_DSN as well, so that stays as the person set it."""
    monkeypatch.setenv("DATABASE_BACKEND", "postgres")
    monkeypatch.setenv("HPH_SCRATCH_DSN", "sqlite:////tmp/x.db")
    assert config.dsn() == "sqlite:////tmp/x.db" and config.backend() == "sqlite" and config.sqlite_choice().why == "HPH_SCRATCH_DSN"
