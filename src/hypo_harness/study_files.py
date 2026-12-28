"""The files of a study: a copy to run it in, and the folder that keeps the files of each result. An earlier result is never written to (rule REC-1).

    researches/<study>/                 the study as its author works on it; the last direct run of the pipeline writes here
    researches/<study>/history/003/     the files of result 3: code, results, figures and paper as they were
    runs/recheck-<id>-xxxx/             where a recheck runs; deleted when it ends
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Iterable, List, Optional

HISTORY = "history"
_SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def _copy(study: str, target: str, leave_out: Iterable[str] = ()) -> None:
    out = {os.path.abspath(p) for p in leave_out}

    def ignore(folder: str, names: List[str]) -> set:
        skipped = set(_SKIP(folder, names))
        if os.path.abspath(folder) == os.path.abspath(study):
            skipped.add(HISTORY)
        return skipped | {n for n in names if os.path.abspath(os.path.join(folder, n)) in out}

    shutil.copytree(study, target, ignore=ignore, ignore_dangling_symlinks=True)


def keep(study: str, home: str, name: str, leave_out: Iterable[str] = ()) -> str:
    """Copies the files of a result to `<home>/history/<name>` and returns that folder. It appears complete or not at all, and replaces nothing.

    `leave_out` names its local data files: a result keeps their checksums, not a copy of the data.
    """
    history = Path(home) / HISTORY
    history.mkdir(parents=True, exist_ok=True)
    partial = tempfile.mkdtemp(prefix=".partial-", dir=history)
    try:
        inside = os.path.join(partial, "files")
        _copy(study, inside, leave_out)
        n, target = 1, history / name
        while True:
            try:
                if target.exists():
                    raise FileExistsError(target)
                os.rename(inside, target)
                return str(target)
            except OSError:
                if not target.exists() or n > 1000:
                    raise
                n += 1
                target = history / f"{name}-{n}"
    finally:
        shutil.rmtree(partial, ignore_errors=True)


def same_content(a: str, b: str) -> bool:
    try:
        return Path(a).read_bytes() == Path(b).read_bytes()
    except OSError:
        return False


def kept_copy(study: str) -> Optional[str]:
    """The folder in the history that holds the results that stand in the study now, if there is one."""
    mine = os.path.join(study, "results", "empirical_results.json")
    for folder in sorted(Path(study, HISTORY).glob("[!.]*"), reverse=True):
        if same_content(mine, str(folder / "results" / "empirical_results.json")):
            return str(folder)
    return None


def fingerprint(study: str) -> dict:
    """Size and time of each file of a study, without its history: to see that a run in the copy left the study alone."""
    out = {}
    for folder, dirs, files in os.walk(study):
        dirs[:] = [d for d in dirs if d != "__pycache__" and not (folder == study and d == HISTORY)]
        for f in files:
            try:
                st = os.stat(os.path.join(folder, f))
            except OSError:
                continue
            out[os.path.relpath(os.path.join(folder, f), study)] = (st.st_size, st.st_mtime_ns)
    return out


class Workspace:
    """A copy of one study in a folder that looks like the repository around it.

    A pipeline finds its files from its own place: `../results` is in the copy, and `../../../data` or a folder beside the repository is a link to the real
    one. So an old pipeline that writes to fixed places beside its code writes into the copy, and the first result stays.
    """

    def __init__(self, study: str, runs: str, hypothesis_id: int):
        self.study = os.path.realpath(study)
        self.root = os.path.dirname(os.path.dirname(self.study))
        os.makedirs(runs, exist_ok=True)
        self.base = os.path.realpath(tempfile.mkdtemp(prefix=f"recheck-{hypothesis_id}-", dir=runs))
        self._alive = open(os.path.join(self.scratch, "alive"), "w")
        fcntl.flock(self._alive, fcntl.LOCK_EX | fcntl.LOCK_NB)          # until this process ends, however it ends
        self.copy_root = os.path.join(self.base, os.path.basename(self.root) or "root")
        self.copy = os.path.join(self.copy_root, os.path.relpath(self.study, self.root))
        try:
            os.makedirs(os.path.dirname(self.copy))
            _copy(self.study, self.copy)
            self._link(os.path.dirname(self.study), os.path.dirname(self.copy), {os.path.basename(self.study)})
            self._link(self.root, self.copy_root, {os.path.basename(os.path.dirname(self.study)), os.path.basename(os.path.realpath(runs))})
            self._link(os.path.dirname(self.root), self.base, {os.path.basename(self.root)})
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _link(real: str, here: str, but: set) -> None:
        for name in os.listdir(real) if os.access(real, os.R_OK) else []:
            if name not in but and not os.path.lexists(os.path.join(here, name)):
                os.symlink(os.path.join(real, name), os.path.join(here, name))

    @property
    def scratch(self) -> str:
        """A folder for what the run tells us; no name of a neighbour."""
        folder = os.path.join(self.base, ".hph")
        os.makedirs(folder, exist_ok=True)
        return folder

    def original(self, path: str) -> str:
        """The real place of a path that the pipeline saw in the copy."""
        for here, real in ((self.copy, self.study), (self.copy_root, self.root), (self.base, os.path.dirname(self.root))):
            if path == here or path.startswith(here + os.sep):
                return real + path[len(here):]
        return path

    def seen(self, path: str) -> str:
        """The other way round: where the pipeline sees a real path."""
        for here, real in ((self.copy, self.study), (self.copy_root, self.root), (self.base, os.path.dirname(self.root))):
            if path == real or path.startswith(real.rstrip(os.sep) + os.sep):
                return here + path[len(real.rstrip(os.sep)):]
        return path

    def close(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)         # links are removed, never followed
        self._alive.close()


def remove_left_over(runs: str, hypothesis_id: int) -> None:
    """Folders of a recheck of this hypothesis that was killed. One that still runs, for another database, holds its file `alive`."""
    for folder in Path(runs).glob(f"recheck-{hypothesis_id}-*") if os.path.isdir(runs) else []:
        if folder.is_symlink() or not re.fullmatch(rf"recheck-{hypothesis_id}-[A-Za-z0-9_]+", folder.name):
            continue
        try:
            with open(folder / ".hph" / "alive") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            continue
