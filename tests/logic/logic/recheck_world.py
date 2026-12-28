"""The real `Recheck` and the real store, in a world where any step can go wrong. The tests and the recorder share it.

Each write of a recheck goes through `Ports`: taking the lock, `begin`, the run of the pipeline, `finish`. There the script of the story says what
happens: the call works, the process dies just before or after it, another process asks at the same moment, or the lock is lost and another process does
a whole recheck first. The product code is not changed for this. The run of the pipeline, with its files, is a stand-in here.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from collections.abc import Iterable

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path[:0] = [p for p in (os.path.join(ROOT, "src"), ROOT) if p not in sys.path]

os.environ.setdefault("HPH_HOME", os.path.join(tempfile.gettempdir(), "hph-logic-has-no-home"))      # nobody's own database is looked at

from hypo_harness import db, recheck_rules, results, schema, sources  # noqa: E402
from hypo_harness.recheck import Recheck, RunFailed  # noqa: E402

MOMENTS = ("ok", "dies_before", "dies_after", "another_asks", "lock_is_lost")
RUNS = (*MOMENTS, "fails")                      # the pipeline can also end with an error
CALLS = ("lock", "begin", "run", "finish")
STUDY = "researches/res_900_invented"
_REPO: list[str] = []


def repo() -> str:
    """A folder with one invented study that has a result, made once in each process."""
    if not _REPO:
        _REPO.append(tempfile.mkdtemp(prefix="hph-logic-"))
        atexit.register(shutil.rmtree, _REPO[0], True)
        for name in ("code/run_pipeline.py", "results/empirical_results.json"):
            path = os.path.join(_REPO[0], STUDY, name)
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write("{}\n")
    return _REPO[0]


class Died(BaseException):
    """Not an Exception, so no `except Exception` in the product can survive it: a dead process runs nothing."""


class Lock:
    """The lock of the system: gone with its process."""

    def __init__(self, world: World, name: str):
        self.world, self.name = world, name

    def acquire(self) -> bool:
        def action() -> bool:
            ok = self.world.holder is None
            self.world.log("lock", self.name, ok=ok)
            if ok:
                self.world.holder = self.name
            return ok

        return self.world.call(self.name, "lock", action)

    def release(self) -> None:
        if self.name in self.world.dead:
            return
        self.world.log("release", self.name)
        if self.world.holder == self.name:
            self.world.holder = None


class Ports(results.Results):
    """The store as one process sees it."""

    def __init__(self, world: World, name: str):
        super().__init__(world.dsn)
        self.world, self.name = world, name

    def lock(self, hypothesis_id: int) -> Lock:
        return Lock(self.world, self.name)

    def begin(self, hypothesis_id: int, first_dir: str | None = None) -> int:
        def action() -> int:
            number = super(Ports, self).begin(hypothesis_id, first_dir)
            self.world.log("begin", self.name, number=number)
            return number

        return self.world.call(self.name, "begin", action)

    def finish(self, hypothesis_id, number, result, experiment=None) -> bool:
        def action() -> bool:
            ok = super(Ports, self).finish(hypothesis_id, number, result, None)
            shown = int(self.hypothesis(1)["metric_value"])          # each result has its number as its metric
            self.world.log("finish", self.name, number=number, ok=ok, shown=shown)
            return ok

        return self.world.call(self.name, "finish", action)

    def fail(self, hypothesis_id, number, reason) -> bool:
        ok = super().fail(hypothesis_id, number, reason)
        self.world.log("fail", self.name, number=number, ok=ok)
        return ok

    def reap(self, hypothesis_id) -> int:
        return 0                                                     # `begin` does it as well, and in one transaction with the new row

    def _embed(self, hypothesis_id) -> None:
        pass


class NewData:
    """Each recheck finds data that nobody has seen."""

    def __init__(self, world: World):
        self.world = world

    def dates(self) -> dict:
        return {"ok": True, "data": []}

    def look(self, reads, root, dates):
        self.world.version += 1
        source = {**sources.read_of("dth", "invented_prices", "us"), "data_to": None, "collected_at": None, "version": self.world.version, "sha256": None}
        return sources.Look([source], [])

    def tables(self) -> list[str]:
        return ["invented_prices"]


class Process(Recheck):
    def __init__(self, world: World, name: str):
        super().__init__(Ports(world, name), NewData(world), runner=object(), root=repo())
        self.world, self.name = world, name

    def _result(self, h, last, study, dates, reads, number):
        def action():
            result = {"decision": "ACCEPTED" if number % 2 else "REJECTED", "metric_name": "number", "metric_value": float(number), "p_value": None, "summary_findings": None,
                      "pdf_path": None, "result_dir": "no-such-folder", "code_sha256": "c", "sources": self.world.sources(number), "comparison": None}
            return {**result, "comparison": {**_changes(last, result), "days": None}}, None

        if self.world.moment(self.name, "run") == "fails":
            raise RunFailed("an invented fault")
        return self.world.call(self.name, "run", action, drawn=True)


def _changes(last, result) -> dict:
    from hypo_harness.recheck import changes

    return changes(last, result)


class World:
    dsn = "sqlite:///:memory:"

    def __init__(self, script: Iterable[str] = ()):
        db.get_model_id = lambda: "test:none"
        with db.writing(self.dsn) as conn:
            for table in (schema.results, schema.hypotheses):
                conn.execute(table.delete())
            conn.execute(schema.hypotheses.insert().values(id=1, title="t", statement="s", null_hypothesis="h0", alt_hypothesis="h1", domain="invented", metric_name="number",
                                                           metric_value=1.0, status="ACCEPTED", dataset_dependencies="[]", report_dir=STUDY, created_at=db.now(), updated_at=db.now()))
        self.script, self.holder, self.version, self.started = iter(script), None, 0, 0
        self.dead: set[str] = set()
        self.events: list[dict[str, object]] = []
        self.drawn: dict[str, str] = {}
        self.seen: list[dict[int, tuple]] = [self.rows()]             # the ended rows after each step
        self.shown: list[tuple[int, str]] = []

    # ---------------------------------------------------------------- what is there
    def rows(self) -> dict[int, tuple]:
        return {r["number"]: (r["state"], r["decision"], r["metric_value"], r["reason"]) for r in results.Results(self.dsn).all(1)}

    def sources(self, number: int) -> list:
        return [{**sources.read_of("dth", "invented_prices", "us"), "data_to": None, "collected_at": None, "version": number * 1000, "sha256": None}]

    def log(self, event: str, process: str, **values: object) -> None:
        self.events.append({"event": event, "process": process, **values})
        self.seen.append(self.rows())
        h = results.Results(self.dsn).hypothesis(1)
        self.shown.append((int(h["metric_value"]), h["status"]))

    # ---------------------------------------------------------------- the story
    def moment(self, name: str, call: str) -> str:
        """What the script says about this call; only the first process of a round follows it."""
        self.drawn[name] = next(self.script, "ok") if name == self.main else "ok"
        return self.drawn[name]

    def call(self, name: str, call: str, action, drawn: bool = False):
        moment = self.drawn[name] if drawn else self.moment(name, call)
        if moment == "dies_before":
            self.die(name)
        if moment == "another_asks":
            self.one("another")
        if moment == "lock_is_lost" and self.holder == name and call in ("run", "finish"):
            self.log("lose", name)
            self.holder = None
            self.one("another")
        answer = action()
        if moment == "dies_after":
            self.die(name)
        return answer

    def die(self, name: str) -> None:
        self.dead.add(name)
        if self.holder == name:
            self.holder = None
        self.log("crash", name)
        raise Died

    def one(self, kind: str = "main") -> str:
        """One process rechecks; -> the outcome, or `died`."""
        self.started += 1
        name = f"p{self.started}"
        if kind == "main":
            self.main = name
        try:
            return Process(self, name).run(1)["outcome"]
        except Died:
            return "died"

    def play(self, rounds: int) -> World:
        """`rounds` rounds of the script, then a healthy one."""
        self.outcomes = [self.one() for _ in range(rounds)]
        self.script = iter(())
        self.outcomes.append(self.one())
        return self


current = recheck_rules.current
