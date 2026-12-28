"""The real upgrade of a SQLite file of version 3.0, where a process may die at any step. The tests and the recorder share it.

`Steps` is `SqliteFile` with a script: a step works, the process dies just before or after it, or it dies in the middle of the copy. A dead process
closes nothing by itself; the system closes its file, which is what `sqlite3.Connection.close` does here.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterable

from logic.recheck_world import ROOT, Died

sys.path.insert(0, os.path.join(ROOT, "tests"))

import version_3_0_0  # noqa: E402

from hypo_harness import sqlite_backend  # noqa: E402

MOMENTS = ("ok", "dies_before", "dies_after")
STEPS = ("lock", "holds_rows", "copy", "publish", "change", "commit")
_OLD: dict[str, str] = {}


def old_file() -> str:
    """One file of version 3.0 with invented rows, made once in each process."""
    if "path" not in _OLD:
        folder = tempfile.mkdtemp(prefix="hph-logic-")
        import atexit

        atexit.register(shutil.rmtree, folder, True)
        _OLD["path"] = os.path.join(folder, "old.db")
        version_3_0_0.write_sqlite(_OLD["path"], 3)
        _OLD["rows"] = old_rows(_OLD["path"])
    return _OLD["path"]


def old_rows(path: str) -> str:
    """Every row and vector that version 3.0 wrote."""
    raw = sqlite3.connect(path)
    try:
        return repr([raw.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in ("sessions", "hypotheses", "experiments", "hypothesis_embeddings")])
    finally:
        raw.close()


def content(path: str) -> str:
    """`old`: every old row and no new table; `new`: every old row and the new tables; else `part`."""
    old_file()
    raw = sqlite3.connect(path)
    try:
        names = set(sqlite_backend.objects(raw))
        whole = old_rows(path) == _OLD["rows"]
    except sqlite3.DatabaseError:
        return "part"
    finally:
        raw.close()
    if not whole:
        return "part"
    missing = [n for n in sqlite_backend.REQUIRED if n not in names]
    return "new" if not missing else "old" if {"hypothesis_results", "recheck_schedule"} <= set(missing) else "part"


class Steps(sqlite_backend.SqliteFile):
    def __init__(self, world: World, name: str):
        super().__init__(world.path)
        self.world, self.name, self.over = world, name, False

    def step(self, name: str, action, **values):
        moment = next(self.world.script, "ok")
        if moment == "dies_before":
            self.die()
        answer = action()
        if name != "holds_rows":                                     # it only looks
            self.world.log(name, self.name, **{k: v(answer) for k, v in values.items()})
        if moment == "dies_after":
            self.die()
        return answer

    def die(self):
        self.raw.close()                                             # by the system
        self.over = True
        self.world.log("crash", self.name)
        raise Died

    def lock(self):
        return self.step("lock", super().lock, missing=bool)

    def holds_rows(self):
        return self.step("holds_rows", super().holds_rows)

    def copy(self):
        return self.step("copy", super().copy)

    def publish(self, partial):
        return self.step("publish", lambda: super(Steps, self).publish(partial), content=content)

    def change(self, missing):
        return self.step("change", lambda: super(Steps, self).change(missing), seen=lambda _: content(self.target))

    def commit(self):
        return self.step("commit", super().commit, seen=lambda _: content(self.target))

    def close(self):
        if not self.over:
            super().close()
            self.world.log("close", self.name)


class World:
    def __init__(self, script: Iterable[str] = ()):
        self.folder = tempfile.mkdtemp(prefix="hph-upgrade-")
        self.path = os.path.join(self.folder, "hph.db")
        shutil.copyfile(old_file(), self.path)
        self.script, self.events, self.started = iter(script), [], 0

    def log(self, event: str, process: str, **values) -> None:
        self.events.append({"event": event, "process": process, **values})

    def one(self) -> None:
        self.started += 1
        try:
            sqlite_backend.upgrade(Steps(self, f"p{self.started}"))
        except Died:
            pass

    def copies(self) -> list[str]:
        """The content of each copy that has its final name."""
        return [content(os.path.join(self.folder, n)) for n in sorted(os.listdir(self.folder)) if ".before-" in n and not n.endswith((".partial", "-wal", "-shm", "-journal"))]

    def play(self, rounds: int) -> World:
        """`rounds` openings by the script, then two healthy ones."""
        for _ in range(rounds):
            self.one()
        self.script = iter(())
        self.one()
        self.one()
        return self

    def __enter__(self) -> World:
        return self

    def __exit__(self, *exc) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)
