"""`hph recheck` and `hph history` through the command, on both backends: a study is saved, its data gets new days, and it is tested again (HPH-05)."""
import json
import os
import signal
import subprocess
import time

import pytest

from small_study import TABLE, World, days

OUTSIDE = {"dth": "through dth", "lake_file": "file in the data lake of dth", "local_file": "local file"}


@pytest.fixture
def world(tmp_path, any_dsn):
    return World(tmp_path / "w", any_dsn)


@pytest.fixture(params=list(OUTSIDE))
def each_way(request, tmp_path):
    """The three ways a study reads its data (REC-8)."""
    w = World(tmp_path / "w", f"sqlite:///{tmp_path / 'any.db'}", way=request.param)
    w.save()
    return w


def test_a_study_is_saved_and_tested_again_after_new_days(world):
    world.save()
    before, study = world.ask("history", 1)["results"], world.files()
    assert [(r["number"], r["decision"], r["data_to"], r["current"]) for r in before] == [(1, "ACCEPTED", "2027-01-03", True)]
    kept = os.path.join(world.root, before[0]["result_dir"])
    assert {k: v for k, v in world.files(kept).items()} == {k: v for k, v in study.items() if not k.startswith("history")}, "the result keeps its own files"

    world.new_days([-9, -9])
    text = world.hph("recheck", 1, "--update")
    assert text.returncode == 0, text.stderr
    assert text.stdout.splitlines()[1].startswith("The decision changed: it was ACCEPTED in result 1, now it is REJECTED. The finding no longer holds."), text.stdout
    assert f"update {TABLE}" in world.calls()

    after = world.ask("history", 1)
    first, second = after["results"]
    assert {k: v for k, v in first.items() if k != "current"} == {k: v for k, v in before[0].items() if k != "current"} and not first["current"]
    assert (second["number"], second["decision"], second["data_to"], second["current"]) == (2, "REJECTED", "2027-01-05", True)
    assert [s["version"] for r in (first, second) for s in r["sources"]] == [4, 5]
    assert second["code_sha256"] == first["code_sha256"] and second["changes"]["decision_changed"] is True and second["changes"]["changed_sources"] == [f"{TABLE} (us)"]
    assert second["changes"]["days"] == {"possible": True, "shared_to": "2027-01-03", "new_from": "2027-01-04",
                                         "shared": {"decision": "ACCEPTED", "metric_name": "mean", "metric_value": 2.0, "p_value": 0.01},
                                         "new": {"decision": "REJECTED", "metric_name": "mean", "metric_value": -9.0, "p_value": 0.5}}
    now = world.files()
    assert {k: now[k] for k in study} == study, "no file of the first result changed"
    assert after["status"] == world.ask("show", 1)["status"] == "REJECTED"
    assert os.listdir(os.path.join(world.root, "runs")) == [], "the copy it ran in is gone"

    again = world.ask("recheck", 1)
    assert again["outcome"] == "no_newer_data" and "no newer data" in again["message"] and len(world.ask("history", 1)["results"]) == 2
    forced = world.ask("recheck", 1, "--force")
    assert (forced["outcome"], forced["result"]["number"], forced["decision_changed"]) == ("tested", 3, False)


def test_changed_code_is_said(world):
    world.save()
    world.write_pipeline(extra="df = df.head(2)")
    answer = world.ask("recheck", 1)                                  # the data is the same: the code alone is a reason to run
    assert answer["outcome"] == "tested" and answer["code_changed"] is True
    assert answer["message"] == "The decision is still ACCEPTED. The code of the pipeline changed since result 1, so the two results are not comparable."


def test_a_crash_is_saved_as_failed_and_never_counts(world):
    world.save()
    study, shown = world.files(), world.ask("show", 1)
    world.write_pipeline(extra="raise ValueError('an invented fault')")
    answer = world.ask("recheck", 1, code=1)
    assert answer["outcome"] == "failed" and "ValueError: an invented fault" in answer["message"] and "Result 1 (ACCEPTED) still counts" in answer["message"]
    first, failed = world.ask("history", 1)["results"]
    assert first["current"] and not failed["current"]
    assert (failed["state"], failed["reason"], failed["decision"]) == ("FAILED", "ValueError: an invented fault", None)
    assert world.ask("show", 1) == shown
    assert {k: v for k, v in world.files().items() if not k.startswith("code")} == {k: v for k, v in study.items() if not k.startswith("code")}
    world.write_pipeline()
    assert world.ask("recheck", 1)["outcome"] == "no_newer_data", "the failed test is not the last result"


def _wait_for(path, process):
    end = time.monotonic() + 60
    while not os.path.exists(path):
        assert process.poll() is None and time.monotonic() < end, process.communicate()
        time.sleep(0.05)


def _runs(pid):
    try:
        with open(f"/proc/{pid}/stat") as stat:
            return stat.read().split()[2] != "Z"
    except (FileNotFoundError, ProcessLookupError):                   # it ended before the file was opened, or between that and the read
        return False


def test_two_at_once_and_a_stop(world):
    world.save()
    here, go = os.path.join(world.base, "here"), os.path.join(world.base, "go")
    world.write_pipeline(extra=f"open({here!r}, 'w').write(str(os.getpid()))\n    while not os.path.exists({go!r}): time.sleep(0.05)")
    first = world.hph("recheck", 1, "--json", wait=False)
    _wait_for(here, first)
    second = world.ask("recheck", 1, code=1)                          # REC-7
    assert second["outcome"] == "busy" and "being tested right now" in second["message"]
    open(go, "w").close()
    out, err = first.communicate(timeout=120)
    assert first.returncode == 0, err
    assert json.loads(out)["result"]["number"] == 2

    os.remove(here), os.remove(go)                                    # REC-4: ended by a signal, then by a kill that nobody can catch
    stopped = world.hph("recheck", 1, "--force", wait=False)
    _wait_for(here, stopped)
    stopped.send_signal(signal.SIGTERM)
    assert stopped.wait(60) == 130
    assert world.ask("history", 1)["results"][-1]["reason"] == "stopped by signal SIGTERM"

    os.remove(here)
    killed = world.hph("recheck", 1, "--force", wait=False)
    _wait_for(here, killed)
    time.sleep(0.2)
    pipeline = int(open(here).read())
    killed.kill()
    killed.wait(60)
    end = time.monotonic() + 30
    while _runs(pipeline):
        assert time.monotonic() < end, "the pipeline outlived the command"
        time.sleep(0.05)
    open(go, "w").close()
    answer = world.ask("recheck", 1, "--force")
    assert answer["result"]["number"] == 5 and any("was stopped" in n for n in answer["notes"])
    rows = world.ask("history", 1)["results"]
    assert [(r["number"], r["state"]) for r in rows] == [(1, "DONE"), (2, "DONE"), (3, "FAILED"), (4, "FAILED"), (5, "DONE")]
    assert "stopped" in rows[3]["reason"] and os.listdir(os.path.join(world.root, "runs")) == []


def test_each_way_of_reading(each_way):
    """REC-8: without a change, with new content, and with the source gone (REC-9)."""
    w, name = each_way, OUTSIDE[each_way.way]
    (source,) = w.ask("history", 1)["results"][0]["sources"]
    assert source["way"] == name
    if w.way == "local_file":
        assert (source["path"], source["version"], source["data_to"]) == ("mine/numbers.csv", None, "unknown") and len(source["sha256"]) == 64
    else:
        assert (source["table"], source["market"], source["version"], source["data_to"]) == (TABLE, "us", 4, "2027-01-03")

    assert w.ask("recheck", 1)["outcome"] == "no_newer_data"

    w.new_days([-9, -9])
    answer = w.ask("recheck", 1, "--update")
    assert (answer["outcome"], answer["decision_changed"], answer["result"]["decision"]) == ("tested", True, "REJECTED")
    assert [s["way"] for s in answer["sources"]] == [name]
    if w.way == "local_file":
        assert any("dth cannot update mine/numbers.csv" in n for n in answer["notes"]) and not any(c.startswith("update") for c in w.calls())
        assert answer["sources"][0]["sha256"] != source["sha256"] and answer["days"]["possible"] is False
    else:
        assert answer["sources"][0]["version"] == 5 and answer["days"]["possible"] is True

    gone = {"dth": lambda: (w.register([]), os.remove(os.path.join(w.home, "data", "market", TABLE, "market=us", "part.parquet"))),
            "lake_file": lambda: os.remove(os.path.join(w.home, "data", "market", TABLE, "market=us", "part.parquet")), "local_file": lambda: os.remove(w.numbers)}
    gone[w.way]()
    for more in ((), ("--force",)):
        answer = w.ask("recheck", 1, *more, code=1)
        assert answer["outcome"] == "source_missing" and answer["message"].startswith("Nothing was run: a source is missing: ")
        assert (TABLE if w.way != "local_file" else "mine/numbers.csv") in answer["message"]
    assert len(w.ask("history", 1)["results"]) == 2, "nothing ran, so there is no new result"


def test_a_pipeline_may_state_the_data_date_of_a_local_file(tmp_path):
    w = World(tmp_path / "w", f"sqlite:///{tmp_path / 'any.db'}", way="local_file")
    w.write_pipeline(data_to={"numbers.csv": "2027-01-03"})
    w.save()
    assert w.ask("history", 1)["results"][0]["data_to"] == "2027-01-03"


def test_an_older_study_gets_unknown_and_keeps_its_result(world):
    """A result of before 3.1: no data date, no checksum. Nothing is guessed, and an old pipeline that knows no period says so."""
    world.write_pipeline(with_period=False)
    world.save()
    from hypo_harness import db
    from hypo_harness.schema import results

    with db.writing(world.env["DATABASE_DSN"]) as conn:                # as version 3.0 left it
        conn.execute(results.delete())
    db.close_pool()
    import shutil

    shutil.rmtree(os.path.join(world.study, "history"))
    (old,) = world.ask("history", 1)["results"]
    assert (old["data_to"], old["sources"], old["code_sha256"], old["decision"]) == ("unknown", "unknown", "unknown", "ACCEPTED")
    study = world.files()
    world.new_days([-9, -9])
    answer = world.ask("recheck", 1, "--update")
    assert answer["message"].startswith("The decision changed") and "unknown" in answer["message"] and answer["code_changed"] is None
    assert answer["days"]["possible"] is False and "cannot be run for a period" in answer["days"]["reason"]
    now = world.files()
    assert {k: now[k] for k in study} == study
    first, second = world.ask("history", 1)["results"]
    assert first["data_to"] == "unknown" and first["result_dir"].endswith("history/001") and second["data_to"] == "2027-01-05"
    assert open(os.path.join(world.root, first["pdf_path"]), "rb").read() == study["main.pdf"]


def test_a_failed_update_tests_nothing(tmp_path):
    w = World(tmp_path / "w", f"sqlite:///{tmp_path / 'any.db'}")
    w.save()
    open(os.path.join(w.home, "refuse"), "w").close()
    answer = w.ask("recheck", 1, "--update", code=1)
    assert answer["outcome"] == "failed" and "source answered 500" in answer["message"] and len(w.ask("history", 1)["results"]) == 1


def test_the_day_to_look_again(world):
    world.save()
    assert world.ask("recheck", "--due") == {"checked": 0, "answers": []}
    assert world.ask("recheck", 1, "--every", "7d")["every_days"] == 7
    assert world.ask("recheck", "--due")["checked"] == 0, "a week from now"
    world.ask("recheck", 1, "--on", "2020-01-01", "--every", "2w")
    world.new_days([4])
    done = world.ask("recheck", "--due", "--update")
    assert done["checked"] == 1 and done["answers"][0]["outcome"] == "tested"
    moved = world.ask("history", 1)
    assert moved["next_on"] == done["answers"][0]["next_on"] > "2026-01-01" and moved["every_days"] == 14
    world.ask("recheck", 1, "--on", "2020-01-01")
    world.write_pipeline(extra="raise SystemExit(3)")
    assert world.ask("recheck", "--due", code=1)["answers"][0]["next_on"] == "2020-01-01", "a failed test stays due"
    world.write_pipeline()
    assert world.ask("recheck", "--due")["answers"][0]["next_on"] is None, "asked for once"
    world.ask("recheck", 1, "--every", "1d")
    assert world.ask("recheck", 1, "--on", "none")["next_on"] is None


def test_wrong_calls(tmp_path):
    w = World(tmp_path / "w", f"sqlite:///{tmp_path / 'any.db'}")
    for words in ((), ("1", "--due"), ("1", "--on", "tomorrow"), ("1", "--every", "week"), ("--due", "--every", "7d"), ("1", "--on", "2027-01-04", "--update")):
        done = w.hph("recheck", *words)
        assert done.returncode == 2 and done.stderr.startswith("hph recheck: ") and len(done.stderr.splitlines()) == 1, (words, done.stderr)
    for words in (("recheck", 7), ("history", 7), ("recheck", 7, "--every", "7d")):
        done = w.hph(*words)
        assert done.returncode == 1 and "no hypothesis with id 7" in done.stderr


def test_a_direct_run_is_a_result_too(world):
    """Somebody runs the pipeline again by hand: it writes over the files in the study, and the earlier result keeps its own."""
    world.save()
    first = world.files(os.path.join(world.study, "history", "001"))
    world.save()
    assert len(world.ask("history", 1)["results"]) == 1, "the same test on the same data with the same answer"
    world.new_days([-9, -9])
    subprocess.run([world.env["DTH_BIN"], "update", TABLE], env=world.env, check=True)
    world.save()
    rows = world.ask("history", 1)["results"]
    assert [(r["decision"], r["data_to"], r["current"]) for r in rows] == [("ACCEPTED", "2027-01-03", False), ("REJECTED", "2027-01-05", True)]
    assert world.files(os.path.join(world.study, "history", "001")) == first
    assert world.ask("recheck", 1)["outcome"] == "no_newer_data"


def test_the_records_and_the_audit_after_a_recheck(world):
    """`hph db-import` and `hph db-export` do not undo what a recheck found, and the audit reads the files of the current result."""
    world.save()
    world.new_days([-9, -9])
    world.ask("recheck", 1, "--update")
    study = world.files()
    assert world.hph("db-import").returncode == 0 and world.hph("db-export").returncode == 0
    assert world.ask("show", 1)["status"] == "REJECTED" and world.files() == study
    audit = world.hph("audit")
    assert audit.returncode == 0, audit.stdout


def test_a_pipeline_with_the_full_path_of_its_folder_does_not_touch_the_first_result(tmp_path):
    w = World(tmp_path / "w", f"sqlite:///{tmp_path / 'any.db'}")
    w.write_pipeline(extra=f"os.makedirs({w.study!r} + '/figures', exist_ok=True); open({w.study!r} + '/figures/fixed.png', 'w').write(str(df.height))")
    w.save()
    study = w.files()
    w.new_days([5])
    answer = w.ask("recheck", 1, "--update", code=1)
    assert answer["outcome"] == "failed" and "__file__" in answer["message"]
    assert w.files() == study


def test_the_22_studies_name_their_missing_files(tmp_path):
    """REC-9: they read files that are no longer in the repository. The answer names them, and no table of dth takes their place."""
    import glob

    from conftest import ROOT
    from hph_process import hph
    from hypo_harness import db

    dsn = f"sqlite:///{tmp_path / 'any.db'}"
    paths = sorted(glob.glob(os.path.join(ROOT, "researches", "*", "results", "hypothesis_record.json")))[:22]
    from hypo_harness import recheck
    from hypo_harness.results import Results

    os.environ["HPH_ROOT"] = ROOT
    try:
        for path in paths:
            record = json.load(open(path))
            hid = db.import_record(record, dsn)
            answer = recheck.Recheck(Results(dsn), root=ROOT).run(hid)
            named = [m["path"] for m in answer["missing"]]
            assert answer["outcome"] == "source_missing" and named == record["hypothesis"]["dataset_dependencies"], (path, answer)
            assert not os.path.exists(os.path.join(os.path.dirname(os.path.dirname(path)), "history"))
        db.close_pool()
        done = hph("recheck", 1, env={"DATABASE_DSN": dsn, "HPH_ROOT": ROOT})
        assert done.returncode == 1 and "Nothing was run" in done.stdout and named[0].startswith("data/")
    finally:
        del os.environ["HPH_ROOT"]
