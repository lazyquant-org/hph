"""`hph recheck`: the test of a saved hypothesis once more, on the data of today (rules REC-1 to REC-9, docs/CLI_AND_DAEMON.md).

The order of the steps is the promise: lock, look at the data, start the result, run the pipeline in a copy of the study, keep its files, save the result.
What can go wrong between two of them leaves the earlier result as it was. The steps talk to the outside through three ports: the store (`results.Results`),
the data (`Data`) and the runner (`Runner`), so the tests can stop them anywhere.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from datetime import date
from typing import Any, Callable, Dict, List, Optional

from . import config, sources, study_files
from .recheck_rules import (DECISIONS, FAILED, LOCAL_FILE, RUNNING, WAYS, changed_sources, code_changed, current, decision_changed, due, headline, next_day,
                            plan, split_days)

PIPELINE = os.path.join("code", "run_pipeline.py")
TESTED, NO_NEWER_DATA, SOURCE_MISSING, FAILURE, BUSY = "tested", "no_newer_data", "source_missing", "failed", "busy"
GOOD = (TESTED, NO_NEWER_DATA)


class RunFailed(Exception):
    """The pipeline ended without a result; the text is the reason that is saved."""


class Stopped(BaseException):
    """Somebody ended this process with a signal."""


# ------------------------------------------------------------------------------------------------ ports
class Data:
    """dth and the files, as they are now."""

    def dates(self) -> Dict[str, Any]:
        from . import datasets

        return datasets.dates()

    def update(self, tables: List[str]) -> Dict[str, Any]:
        from . import datasets

        return datasets.update(tables)

    def look(self, reads, root, dates):
        return sources.look(reads, root, dates)

    def tables(self) -> List[str]:
        return sources.tables_in_lake()


class Runner:
    """Runs the pipeline of a study in a workspace, in a process that ends when this one does."""

    def __init__(self, root: str):
        self.root = root

    def interpreter(self, saved_with: Optional[str]) -> str:
        """The Python the study was saved with has its libraries. HPH_PYTHON names another one."""
        for python in (config.pipeline_python(), saved_with, os.path.join(self.root, ".venv", "bin", "python")):
            if python and os.access(python, os.X_OK):
                return python
        return sys.executable

    def run(self, space: study_files.Workspace, hypothesis: Dict[str, Any], python: Optional[str], known: List[str], first: Optional[str] = None,
            last: Optional[str] = None) -> Dict[str, Any]:
        name = "period" if first or last else "run"
        spec_path, answer, log = (os.path.join(space.scratch, f"{name}.{ending}") for ending in ("spec.json", "answer.json", "log"))
        row = {k: hypothesis[k] for k in ("id", "session_id", "agent_name", "title", "statement", "null_hypothesis", "alt_hypothesis", "domain", "dataset_dependencies",
                                          "methodology", "confidence_level", "report_dir")}
        with open(spec_path, "w", encoding="utf-8") as f:
            json.dump({"package": os.path.dirname(os.path.abspath(__file__)), "script": os.path.join(space.copy, PIPELINE), "study": space.copy,
                       "original": space.study, "known": [space.seen(p) for p in known], "answer": answer, "hypothesis": row}, f)
        scratch = os.path.join(space.scratch, f"{name}.db")
        env = {k: v for k, v in os.environ.items() if k not in ("HPH_PERIOD_FROM", "HPH_PERIOD_TO")}
        env.update(HPH_ROOT=space.copy_root, HPH_SCRATCH_DSN=f"sqlite:///{scratch}", HPH_NO_DAEMON="1", MPLBACKEND=env.get("MPLBACKEND", "Agg"),
                   **({"HPH_PERIOD_FROM": first} if first else {}), **({"HPH_PERIOD_TO": last} if last else {}))
        with open(log, "w", encoding="utf-8") as out:
            child = subprocess.Popen([self.interpreter(python), os.path.join(os.path.dirname(os.path.abspath(__file__)), "recheck_child.py"), spec_path],
                                     stdin=subprocess.PIPE, stdout=out, stderr=out, cwd=space.copy_root, env=env, start_new_session=True)
            try:
                code = child.wait()
            finally:
                _end(child)
        return self._result(answer, log, code, hypothesis)

    @staticmethod
    def _result(answer: str, log: str, code: int, hypothesis: Dict[str, Any]) -> Dict[str, Any]:
        try:
            with open(answer, encoding="utf-8") as f:
                said = json.load(f)
        except (OSError, ValueError):
            with open(log, encoding="utf-8", errors="replace") as f:
                last = next((line.strip() for line in reversed(f.read().splitlines()) if line.strip()), "no message")
            raise RunFailed(f"the pipeline was ended by signal {-code}" if code < 0 else f"the pipeline did not end well (exit {code}): {last}") from None
        if said["failed"]:
            raise RunFailed(said["failed"])
        own = [h for h in said["hypotheses"] if h["id"] == hypothesis["id"] and h["status"] in DECISIONS]
        other = [h for h in said["hypotheses"] if h["id"] != hypothesis["id"] and h["status"] in DECISIONS]
        if not own and len(other) != 1:
            raise RunFailed("the pipeline gave no decision for this hypothesis")
        row = (own or other)[0]                              # the pipeline may have a new title for its one hypothesis
        runs = [e for e in said["experiments"] if e["hypothesis_id"] == row["id"]]
        metrics = json.loads(runs[-1]["metrics_json"] or "{}") if runs else {}
        return {**said, "row": row, "metrics": metrics, "duration_seconds": runs[-1]["duration_seconds"] if runs else None}


def _end(child: subprocess.Popen) -> None:
    """Nothing the pipeline started may go on after us."""
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    child.stdin.close()
    child.wait()


# ------------------------------------------------------------------------------------------------ the use case
class Recheck:
    def __init__(self, store, data=None, runner=None, root: Optional[str] = None, today: Optional[Callable[[], date]] = None, say: Callable[[str], None] = lambda text: None):
        self.root = str(root or config.repo_root())
        self.store, self.data, self.runner = store, data or Data(), runner or Runner(self.root)
        self.today, self.say = today or date.today, say

    def run(self, hypothesis_id: int, update: bool = False, force: bool = False) -> Dict[str, Any]:
        h = self.store.hypothesis(hypothesis_id)
        if h is None:
            raise ValueError(f"no hypothesis with id {hypothesis_id}")
        answer = {"hypothesis": hypothesis_id, "title": h["title"], "outcome": None, "message": "", "decision_changed": None, "code_changed": None, "previous": None,
                  "result": None, "days": None, "sources": [], "missing": [], "notes": [], "next_on": None}
        lock = self.store.lock(hypothesis_id)
        if not lock.acquire():                               # REC-7
            answer.update(outcome=BUSY, message=f"Hypothesis #{hypothesis_id} is being tested right now by another process. Nothing was started; ask again when it has ended.")
            return answer
        try:
            self._tested(h, answer, update, force)
            if answer["outcome"] in GOOD:
                self._move_the_day(hypothesis_id)
        finally:
            lock.release()
        answer["next_on"] = (self.store.schedule(hypothesis_id) or {}).get("next_on")
        return answer

    def run_due(self, update: bool = False, force: bool = False) -> List[Dict[str, Any]]:
        """Each hypothesis whose day has come. One that fails stays due and does not stop the others."""
        today = self.today().isoformat()
        return [self.run(s["hypothesis_id"], update, force) for s in self.store.schedules() if due(s["next_on"], today)]

    def _move_the_day(self, hypothesis_id: int) -> None:
        planned, today = self.store.schedule(hypothesis_id), self.today().isoformat()
        if planned and due(planned["next_on"], today):
            self.store.set_schedule(hypothesis_id, next_day(planned["next_on"], planned["every_days"], today), planned["every_days"])

    # ---------------------------------------------------------------- the steps
    def _tested(self, h: Dict[str, Any], answer: Dict[str, Any], update: bool, force: bool) -> None:
        if self.store.reap(h["id"]):
            answer["notes"].append("An earlier test of this hypothesis was stopped before it ended; it is saved as failed.")
        study = os.path.realpath(os.path.join(self.root, h["report_dir"])) if h["report_dir"] else None
        last = current(self.store.all(h["id"]))
        answer["previous"] = last and shown_result(last)
        if study is None or not os.path.isfile(os.path.join(study, PIPELINE)):
            where = os.path.join(h["report_dir"] or "?", PIPELINE)
            answer.update(outcome=SOURCE_MISSING, missing=[{"way": "pipeline", "path": where}], message=f"Nothing was run: the pipeline {where} is not there.")
            return
        dates = self._dates(answer)
        reads = self._reads(h, last, dates, answer)
        if update and not self._updated(reads, answer):
            return
        if update:
            dates = self._dates(answer)
        found = self.data.look(reads, self.root, dates)
        answer["sources"], answer["missing"] = [shown_source(s) for s in found.sources], [shown_source(s) for s in found.missing]
        code = sources.code_checksum(study)
        answer["code_changed"] = code_changed(last and last["code_sha256"], code) if last else None
        decided = plan(last, found.sources, found.missing, code, force)
        if decided.outcome == SOURCE_MISSING:
            names = ", ".join(sources.label(s) + ("" if s["way"] == LOCAL_FILE else " (not in the lake of dth)") for s in decided.missing)
            answer.update(outcome=SOURCE_MISSING, message=f"Nothing was run: {'a source is' if len(decided.missing) == 1 else 'sources are'} missing: {names}.")
        elif decided.outcome == NO_NEWER_DATA:
            answer.update(outcome=NO_NEWER_DATA, result=answer["previous"], decision_changed=False,
                          message=f"There is no newer data: code, sources and versions are those of result {last['number']} ({last['decision']}). Nothing was run; --force runs it anyway.")
        else:
            self._run(h, last, study, dates, reads, code, answer)

    def _dates(self, answer: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        said = self.data.dates()
        if not said["ok"] and said["error"] not in answer["notes"]:
            answer["notes"].append(said["error"])
        return said["data"] if said["ok"] else None

    def _reads(self, h, last, dates, answer) -> List[Dict[str, Any]]:
        """What the last run really read; else what the study says it reads."""
        if last and last["reads"]:
            return last["reads"]
        tables = {d["table"] for d in dates or []} or set(self.data.tables())
        reads, unclear = sources.declared(json.loads(h["dataset_dependencies"] or "[]"), self.root, tables)
        if unclear:
            answer["notes"].append(f"No table and no file: {', '.join(unclear)}. What the pipeline reads is seen when it runs.")
        return reads

    def _updated(self, reads, answer) -> bool:
        tables, local = sorted({r["table"] for r in reads if r["way"] != LOCAL_FILE}), [r["path"] for r in reads if r["way"] == LOCAL_FILE]
        for path in local:                                   # REC-8
            answer["notes"].append(f"dth cannot update {path}: it is a local file. Its owner has to renew it.")
        if not tables:
            if not local:
                answer["notes"].append("It is not known yet which tables this study reads, so nothing was updated.")
            return True
        self.say(f"dth update {' '.join(tables)}")
        said = self.data.update(tables)
        if not said["ok"]:
            answer.update(outcome=FAILURE, message=f"Nothing was tested: {said['error']}. Without --update the test runs on the data that is there.")
        return said["ok"]

    def _run(self, h, last, study, dates, reads, code, answer) -> None:
        hid = h["id"]
        study_files.remove_left_over(self._runs(), hid)
        first_dir = None
        if last and last["result_dir"] == h["report_dir"]:   # a result of before 3.1, whose files lie in the study itself
            first_dir = os.path.relpath(study_files.kept_copy(study) or study_files.keep(study, study, "001", self._local(reads)), self.root)
        number = self.store.begin(hid, first_dir)
        self.say(f"testing hypothesis #{hid} again, result {number}")
        try:
            result, experiment = self._result(h, last, study, dates, reads, number)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, RunFailed) else f"{type(exc).__name__}: {config.scrub(str(exc))}"
            self._failed(hid, number, reason, last, answer)
            return
        except (KeyboardInterrupt, Stopped) as exc:
            self._failed(hid, number, f"stopped by {'the user' if isinstance(exc, KeyboardInterrupt) else exc}", last, answer)
            raise
        if not self.store.finish(hid, number, result, experiment):
            shutil.rmtree(os.path.join(self.root, result["result_dir"]), ignore_errors=True)      # made a moment ago, for a result that is none
            answer.update(outcome=FAILURE, message=f"Result {number} was not saved: another test of this hypothesis took over in the meantime. Its result counts.")
            return
        saved = next(r for r in self.store.all(hid) if r["number"] == number)
        compared = result["comparison"]
        answer.update(outcome=TESTED, message=headline(last, saved, compared["code_changed"]), decision_changed=compared["decision_changed"],
                      code_changed=compared["code_changed"], result=shown_result(saved), days=compared["days"], sources=[shown_source(s) for s in saved["sources"]])

    def _failed(self, hid, number, reason, last, answer) -> None:
        self.store.fail(hid, number, reason)
        counts = f"Result {last['number']} ({last['decision']}) still counts." if last else "There is no result yet."
        answer.update(outcome=FAILURE, message=f"The test failed and is saved as failed (result {number}): {reason}. {counts}")

    def _result(self, h, last, study, dates, reads, number):
        known = self._local(reads)
        before = study_files.fingerprint(study)
        space = study_files.Workspace(study, self._runs(), h["id"])
        try:
            python = last["python"] if last else None
            ran = self.runner.run(space, h, python, known)
            read, found = sources.measured(ran, self.root, dates, ran["metrics"].get("data_to"), space.original)
            if not read:                                     # nothing was seen: what the study says then counts
                read, found = reads, self.data.look(reads, self.root, dates).sources
            code = sources.code_checksum(space.copy)
            days = self._days(h, last, study, found, ran, python, known)
            after = study_files.fingerprint(study)
            touched = sorted(f for f in {*before, *after} if before.get(f) != after.get(f) and not f.startswith("code" + os.sep) and os.path.join(study, f) not in known)
            if touched:
                raise RunFailed(f"the files of the earlier result changed while the test ran ({', '.join(touched[:3])}): the pipeline must find its folder from its own __file__")
            kept = study_files.keep(space.copy, study, f"{number:03d}", [space.seen(os.path.join(self.root, r["path"])) for r in read if r["way"] == LOCAL_FILE])
        finally:
            space.close()
        row, pdf = ran["row"], os.path.join(kept, "main.pdf")
        result = {"decision": row["status"], "metric_name": row["metric_name"], "metric_value": row["metric_value"], "p_value": row["p_value"],
                  "summary_findings": row["summary_findings"], "reads": read, "sources": found, "python": python or self.runner.interpreter(None), "code_sha256": code,
                  "result_dir": os.path.relpath(kept, self.root), "pdf_path": os.path.relpath(pdf, self.root) if os.path.isfile(pdf) else None}
        result["comparison"] = {**changes(last, result), "days": days}
        return result, {"code_path": os.path.join(result["result_dir"], PIPELINE), "duration_seconds": ran["duration_seconds"], "metrics": ran["metrics"]}

    def _days(self, h, last, study, found, ran, python, known) -> Dict[str, Any]:
        """REC-6: the test on the days both results share, and on the new ones alone. Neither is saved as a result."""
        split = split_days(last, found, ran["period_asked"])
        if split.why_not:
            return {"possible": False, "reason": split.why_not}
        out: Dict[str, Any] = {"possible": True, "shared_to": split.shared_to, "new_from": split.new_from}
        for part, first, end in (("shared", None, split.shared_to), ("new", split.new_from, None)):
            self.say(f"the same test on the {part} days alone")
            space = study_files.Workspace(study, self._runs(), h["id"])
            try:
                row = self.runner.run(space, h, python, known, first, end)["row"]
                out[part] = {"decision": row["status"], "metric_name": row["metric_name"], "metric_value": row["metric_value"], "p_value": row["p_value"]}
            except RunFailed as exc:
                out[part] = {"failed": str(exc)}
            finally:
                space.close()
        return out

    def _local(self, reads) -> List[str]:
        return [os.path.join(self.root, r["path"]) for r in reads if r["way"] == LOCAL_FILE]

    def _runs(self) -> str:
        return os.path.join(self.root, "runs")


# ------------------------------------------------------------------------------------------------ what is shown
def changes(before: Optional[Dict[str, Any]], after: Dict[str, Any]) -> Dict[str, Any]:
    """What is different between two results that ended well."""
    return {"compared_with": before["number"] if before else None, "decision_changed": decision_changed(before, after),
            "code_changed": code_changed(before["code_sha256"], after["code_sha256"]) if before else None,
            "changed_sources": [sources.label(s) for s in changed_sources(before["sources"] if before else None, after["sources"] or [])]}


def shown_source(s: Dict[str, Any]) -> Dict[str, Any]:
    """A source as the answer names it: the way in words, and `unknown` where nobody knows. A table without a time has a data date of null."""
    way = s["way"]
    out = {"way": WAYS.get(way, way), "table": s["table"], "market": s["market"], "path": s["path"]}
    if "data_to" in s:
        timeless = s["version"] is not None and s["data_to"] is None
        out.update(data_to=None if timeless else s["data_to"] or "unknown", collected_at=s["collected_at"], version=s["version"], sha256=s["sha256"])
    return out


def shown_result(r: Dict[str, Any]) -> Dict[str, Any]:
    days = [s["data_to"] for s in r["sources"] or [] if s.get("data_to")]
    return {**{k: r[k] for k in ("number", "state", "reason", "started_at", "finished_at", "decision", "metric_name", "metric_value", "p_value", "summary_findings")},
            "data_to": max(days) if days else "unknown", "sources": [shown_source(s) for s in r["sources"]] if r["sources"] else "unknown",
            "code_sha256": r["code_sha256"] or "unknown", "result_dir": r["result_dir"], "pdf_path": r["pdf_path"]}


def history(hypothesis_id: int, store) -> Dict[str, Any]:
    """Every result with its data dates and what changed since the one that counted before it. Reads only."""
    h = store.hypothesis(hypothesis_id)
    if h is None:
        raise ValueError(f"no hypothesis with id {hypothesis_id}")
    out, last, rows = [], None, store.all(hypothesis_id)
    now = current(rows)
    for r in rows:
        shown = {**shown_result(r), "current": r is now, "changes": None}
        if r["state"] == RUNNING:
            shown["reason"] = "running, or stopped without a word: the next recheck knows"
        elif r["state"] != FAILED:
            shown["changes"] = {**changes(last, r), "days": (r["comparison"] or {}).get("days")} if last else None
            last = r
        out.append(shown)
    planned = store.schedule(hypothesis_id)
    return {"hypothesis": hypothesis_id, "title": h["title"], "status": h["status"], "next_on": planned and planned["next_on"],
            "every_days": planned and planned["every_days"], "results": out}


def end_on_signals() -> None:
    """A test that is ended with a signal is saved as failed, with the signal as its reason (REC-4). A kill leaves that to the next recheck."""
    def stop(number, frame):
        raise Stopped(f"signal {signal.Signals(number).name}")

    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, stop)
