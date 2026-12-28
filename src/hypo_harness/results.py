"""The saved results of a hypothesis: the table `hypothesis_results`, on both backends (rules REC-1, REC-4, REC-7).

A row is written when a test starts (RUNNING) and once more when it ends (DONE or FAILED); after that nothing changes it. The hypothesis itself shows the
last result that ended well. Who tests holds the run lock of the hypothesis, which the system frees when the process ends; a RUNNING row that is there
when somebody gets the lock is therefore of a test that was stopped. If the lock is lost while a test still runs (the connection to PostgreSQL broke),
the test that came after wins: the end of the first one finds no RUNNING row of its number and saves nothing.
"""

from __future__ import annotations

import contextlib
import json
import sys
from typing import Any, Dict, List, Optional

from . import db
from .recheck_rules import DECISIONS, DONE, FAILED, RUNNING, current, next_number

STOPPED = "stopped before it ended"
ON_HYPOTHESIS = ("metric_name", "metric_value", "p_value", "summary_findings", "pdf_path")


def _parsed(row: Dict[str, Any]) -> Dict[str, Any]:
    row = {k: v for k, v in row.items() if k != "id"}
    read = json.loads(row.pop("sources_json") or "null") or {}
    row.update(reads=read.get("reads"), sources=read.get("sources"), python=read.get("python"), comparison=json.loads(row.pop("comparison_json") or "null"))
    return row


def _all(conn, hypothesis_id: int) -> List[Dict[str, Any]]:
    from .schema import results

    return [_parsed(r) for r in db._rows(conn.execute(results.select().where(results.c.hypothesis_id == hypothesis_id).order_by(results.c.number)))]


def _first_of(hypothesis: Dict[str, Any]) -> Dict[str, Any]:
    """The result a hypothesis had before results were saved one by one. What nobody wrote down then is unknown, not guessed."""
    return {"hypothesis_id": hypothesis["id"], "number": 1, "state": DONE, "reason": None, "started_at": None, "finished_at": hypothesis["updated_at"],
            "decision": hypothesis["status"], **{k: hypothesis[k] for k in ON_HYPOTHESIS}, "code_sha256": None, "result_dir": hypothesis["report_dir"],
            "reads": None, "sources": None, "python": None, "comparison": None}


def _columns(result: Dict[str, Any]) -> Dict[str, Any]:
    row = {k: v for k, v in result.items() if k not in ("reads", "sources", "python", "comparison")}
    if any(result.get(k) is not None for k in ("reads", "sources", "python")):
        row["sources_json"] = json.dumps({k: result.get(k) for k in ("reads", "sources", "python")})
    if result.get("comparison") is not None:
        row["comparison_json"] = json.dumps(result["comparison"], default=str)
    return row


class Results:
    """The store behind `hph recheck`, `hph history` and a direct run of a pipeline."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path

    # ---------------------------------------------------------------- read
    def hypothesis(self, hypothesis_id: int) -> Optional[Dict[str, Any]]:
        return db.get_hypothesis(hypothesis_id, self.db_path)

    def all(self, hypothesis_id: int) -> List[Dict[str, Any]]:
        """Every result, oldest first. For an older hypothesis its one result, which is saved as number 1 when a second one starts."""
        with db.reading(self.db_path) as conn:
            found = _all(conn, hypothesis_id)
        if found:
            return found
        h = self.hypothesis(hypothesis_id)
        return [_first_of(h)] if h and h["status"] in DECISIONS else []

    def lock(self, hypothesis_id: int):
        d = db.database(self.db_path)
        return d.backend.RunLock(d.engine, d.target, hypothesis_id)

    # ---------------------------------------------------------------- write
    @staticmethod
    def _own_row(conn, hypothesis_id: int) -> Dict[str, Any]:
        """The row of the hypothesis, locked until the end of the transaction (SQLite locks the whole file)."""
        from .schema import hypotheses

        rows = db._rows(conn.execute(hypotheses.select().where(hypotheses.c.id == hypothesis_id).with_for_update()))
        if not rows:
            raise ValueError(f"no hypothesis with id {hypothesis_id}")
        return rows[0]

    def _with_first(self, conn, hypothesis_id: int, first_dir: Optional[str]) -> List[Dict[str, Any]]:
        from .schema import results

        h, found = self._own_row(conn, hypothesis_id), _all(conn, hypothesis_id)
        if not found and h["status"] in DECISIONS:
            first = {**_first_of(h), "result_dir": first_dir or h["report_dir"]}
            conn.execute(results.insert().values(**{**_columns(first), "finished_at": _moment(h["updated_at"])}))
            found = [first]
        return found

    def save_first(self, hypothesis_id: int, first_dir: Optional[str]) -> None:
        with db.writing(self.db_path) as conn:
            self._with_first(conn, hypothesis_id, first_dir)

    def begin(self, hypothesis_id: int, first_dir: Optional[str] = None) -> int:
        """A new RUNNING result. Only for who holds the lock: a RUNNING row of before is then of a test that was stopped."""
        from .schema import results

        with db.writing(self.db_path) as conn:
            found = self._with_first(conn, hypothesis_id, first_dir)
            self._reap(conn, hypothesis_id)
            number = next_number(found)
            conn.execute(results.insert().values(hypothesis_id=hypothesis_id, number=number, state=RUNNING, started_at=db.now()))
        return number

    @staticmethod
    def _reap(conn, hypothesis_id: int) -> int:
        from .schema import results

        return conn.execute(results.update().where(results.c.hypothesis_id == hypothesis_id, results.c.state == RUNNING)
                            .values(state=FAILED, reason=STOPPED, finished_at=db.now())).rowcount

    def reap(self, hypothesis_id: int) -> int:
        """Marks what was stopped as failed (REC-4). Only for who holds the lock."""
        if not any(r["state"] == RUNNING for r in self.all(hypothesis_id)):
            return 0
        with db.writing(self.db_path) as conn:
            return self._reap(conn, hypothesis_id)

    def fail(self, hypothesis_id: int, number: int, reason: str) -> bool:
        from .schema import results

        with db.writing(self.db_path) as conn:
            return conn.execute(results.update().where(results.c.hypothesis_id == hypothesis_id, results.c.number == number, results.c.state == RUNNING)
                                .values(state=FAILED, reason=reason[:2000], finished_at=db.now())).rowcount == 1

    def finish(self, hypothesis_id: int, number: int, result: Dict[str, Any], experiment: Optional[Dict[str, Any]] = None) -> bool:
        """Saves the result and lets the hypothesis show it, in one transaction. False: another test took over, and nothing was saved."""
        from .schema import results

        with db.writing(self.db_path) as conn:
            h = self._own_row(conn, hypothesis_id)
            ended = conn.execute(results.update().where(results.c.hypothesis_id == hypothesis_id, results.c.number == number, results.c.state == RUNNING)
                                 .values(**_columns(result), state=DONE, finished_at=db.now())).rowcount
            if ended != 1:
                return False
            self._show_current(conn, h, experiment)
        self._embed(hypothesis_id)
        return True

    def add(self, hypothesis_id: int, result: Dict[str, Any], started_at) -> int:
        """The result of a pipeline that somebody ran directly. The hypothesis already shows it."""
        from .schema import results

        with db.writing(self.db_path) as conn:
            self._own_row(conn, hypothesis_id)
            number = next_number(_all(conn, hypothesis_id))
            conn.execute(results.insert().values(hypothesis_id=hypothesis_id, number=number, state=DONE, started_at=started_at, finished_at=db.now(), **_columns(result)))
        return number

    @staticmethod
    def _show_current(conn, hypothesis: Dict[str, Any], experiment: Optional[Dict[str, Any]]) -> None:
        """REC-5: the status of the hypothesis is the decision of its current result."""
        from .schema import hypotheses

        now = current(_all(conn, hypothesis["id"]))
        conn.execute(hypotheses.update().where(hypotheses.c.id == hypothesis["id"])
                     .values(status=now["decision"], **{k: now[k] for k in ON_HYPOTHESIS}, updated_at=db.now()))
        if experiment:
            db._add_experiment(conn, hypothesis["id"], hypothesis["session_id"], hypothesis["agent_name"], experiment["code_path"], experiment["duration_seconds"],
                               experiment["metrics"], "SUCCESS", None)

    def _embed(self, hypothesis_id: int) -> None:
        with contextlib.redirect_stdout(sys.stderr):          # its warning must not stand in a JSON answer
            db._try_embedding(hypothesis_id, self.db_path)

    # ---------------------------------------------------------------- the day to look again
    def schedule(self, hypothesis_id: int) -> Optional[Dict[str, Any]]:
        return next((s for s in self.schedules() if s["hypothesis_id"] == hypothesis_id), None)

    def schedules(self) -> List[Dict[str, Any]]:
        from .schema import schedule

        with db.reading(self.db_path) as conn:
            return db._rows(conn.execute(schedule.select().order_by(schedule.c.next_on, schedule.c.hypothesis_id)))

    def set_schedule(self, hypothesis_id: int, next_on: Optional[str], every_days: Optional[int] = None) -> None:
        from .schema import schedule

        with db.writing(self.db_path) as conn:
            self._own_row(conn, hypothesis_id)
            conn.execute(schedule.delete().where(schedule.c.hypothesis_id == hypothesis_id))
            if next_on:
                conn.execute(schedule.insert().values(hypothesis_id=hypothesis_id, next_on=next_on, every_days=every_days))


def _moment(text: Any):
    """A stamp as `schema.Stamp` gives it back, as a moment again."""
    from datetime import datetime

    return datetime.fromisoformat(str(text).replace("Z", "+00:00")) if text else None


def saved(hypothesis_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """The results that stand in the database one by one, without the one of an older hypothesis."""
    with db.reading(db_path) as conn:
        return _all(conn, hypothesis_id)
