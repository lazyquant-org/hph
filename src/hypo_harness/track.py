"""What a pipeline really reads (rule REC-8). Standard library only; it starts inside the process of a pipeline and changes nothing the pipeline sees.

Two things are watched. The readers of polars, pandas, pyarrow and duckdb, which open their files outside Python, are wrapped so that they name their file
first. Everything that Python itself opens (numpy, pickle, json, sqlite3, a call of the command `dth`) is seen by an audit hook. A file counts when the
study, or a reader on its behalf, opens it: not the files of installed packages, not the code of the study and not what the study wrote itself.

A checksum is made before the file is read. For the data lake the version counts instead; `on_first_table` is called before the first of its reads, so
the versions can be asked in time.
"""

from __future__ import annotations

import functools
import importlib
import json
import os
import re
import sys
import sysconfig
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from . import sources
from .recheck_rules import LAKE_FILE, LOCAL_FILE, THROUGH_DTH

READERS = {
    "polars": ("read_parquet", "scan_parquet", "read_csv", "scan_csv", "read_csv_batched", "read_ipc", "scan_ipc", "read_ipc_stream", "read_ndjson", "scan_ndjson",
               "read_json", "read_excel", "read_ods", "read_avro", "read_parquet_schema", "read_parquet_metadata"),
    "pandas": ("read_parquet", "read_csv", "read_table", "read_excel", "read_feather", "read_json", "read_pickle", "read_hdf", "read_orc", "read_stata"),
    "pyarrow.parquet": ("read_table", "read_pandas", "read_schema", "read_metadata"),
    "pyarrow.dataset": ("dataset", "parquet_dataset"),
    "pyarrow.csv": ("read_csv", "open_csv"),
    "pyarrow.feather": ("read_table", "read_feather"),
    "duckdb": ("read_parquet", "from_parquet", "read_csv", "from_csv_auto", "read_json"),
}
SQL = {"duckdb": ("sql", "query", "execute"), "duckdb.DuckDBPyConnection": ("sql", "query", "execute", "read_parquet", "from_parquet", "read_csv", "read_json")}
CLASSES = {"pyarrow.parquet": ("ParquetFile", "ParquetDataset")}
DTH_PACKAGES = ("dth", "data_harness")
ON_BEHALF = {"pandas", "numpy", "scipy", "joblib", "sklearn", "openpyxl", "xlrd", "polars", "pyarrow", "h5py", "torch"}
NO_DATA = {"find", "list", "describe", "dates", "update", "refresh", "doctor", "stats", "coverage", "status", "daemon", "install", "version"}      # commands of dth
_QUOTED = re.compile(r"'([^'\n]+)'|\"([^\"\n]+)\"")
_WORD = re.compile(r"[a-z][a-z0-9_]*")


class Tracker:
    """The reads of one run. `study` is the folder of the study that runs (in `hph recheck` the copy of it)."""

    def __init__(self, study: str, on_first_table: Optional[Callable[[], None]] = None, known: Iterable[str] = ()):
        self.study = os.path.abspath(study)
        self.reads: List[Dict[str, Any]] = []
        self.sums: Dict[str, Optional[str]] = {}
        self.words: set = set()                      # what stood in a call of the command `dth`: the table ids are among them
        self.period_asked = False
        self.on_first_table = on_first_table
        self._written: set = set()
        self._known = set(known)                     # files that are data for certain, also when their owner renews them during the run
        self._started = time.time()
        self._busy = False
        self._installed = tuple({os.path.realpath(p) + os.sep for p in (sys.prefix, sys.base_prefix, *sysconfig.get_paths().values())})

    # ---------------------------------------------------------------- what counts
    def _own(self, path: str) -> bool:
        """A file of the study that is not its data: code, results, figures, the paper, or something this run wrote."""
        if path in self._written or (path not in self._known and os.path.exists(path) and os.stat(path).st_mtime > self._started):
            return True
        if not path.startswith(self.study + os.sep):
            return False
        first = os.path.relpath(path, self.study).split(os.sep)[0]
        return first in ("code", "results", "figures", "history") or first.startswith(("main.", "references."))

    def file(self, name: Any) -> None:
        """A reader is about to read `name`: a path, a folder, a pattern or a list of them."""
        if isinstance(name, (list, tuple, set)):
            for one in name:
                self.file(one)
            return
        if isinstance(name, bytes):
            return                                    # content, not a name
        try:
            path = os.fspath(name)
        except TypeError:
            path = getattr(name, "name", None)        # an open file
        if not isinstance(path, str) or "\n" in path or re.match(r"[a-z][a-z0-9+]+://", path) or self._busy:
            return
        path = os.path.abspath(os.path.expanduser(path))
        self._busy = True                             # what we do here is no read of the study
        try:
            self._note(path)
        except Exception:                             # a study must never fail because hph watches it
            pass
        finally:
            self._busy = False

    def _note(self, path: str) -> None:
        by_dth, place = _dth_frame(), sources.table_of(path)
        if place and by_dth is not None:
            for m in _markets(by_dth.get("market")) or [None]:
                self._add(sources.read_of(THROUGH_DTH, place[0], m))
        elif place:
            self._add(sources.read_of(LAKE_FILE, *place))
        elif by_dth is not None:
            pass                                      # a file of dth itself
        elif sources.glob.has_magic(path) and (tables := {p[0] for f in sources.files_at(path) if (p := sources.table_of(f))}):
            for table in sorted(tables):              # a pattern over several tables
                self._add(sources.read_of(LAKE_FILE, table))
        elif not self._own(path) and not path.startswith(self._installed):
            if path not in self.sums:
                self.sums[path] = sources.checksum(path)
            self._add(sources.read_of(LOCAL_FILE, path=path))

    def _add(self, read: Dict[str, Any]) -> None:
        if read["way"] != LOCAL_FILE:
            self._first_table()
        if read not in self.reads:
            self.reads.append(read)

    def _first_table(self) -> None:
        call, self.on_first_table = self.on_first_table, None
        if call:
            call()

    def sql(self, text: Any) -> None:
        """Files are named in quotes in the SQL of duckdb. dth makes a view of every table first, so there the words of its query count."""
        by_dth = _dth_frame()
        if by_dth is not None:
            self._first_table()
            self.words |= set(_WORD.findall(str(by_dth.get("query") or "")))
            return
        for a, b in _QUOTED.findall(text) if isinstance(text, str) else []:
            if sources.is_data_file(a or b) or os.path.isfile(a or b):
                self.file(a or b)

    def command(self, words: List[str]) -> None:
        """`dth get TABLE`, also with the older name and inside a line for the shell."""
        line = " ".join(words)
        call = re.search(r"(?:^|[\s/;|&(])(?:dth|dh)\s+(\w+)", line)
        if call and call.group(1) not in NO_DATA and not self._busy:
            self._busy = True
            try:
                self._first_table()
            finally:
                self._busy = False
            self.words |= set(_WORD.findall(line))

    # ---------------------------------------------------------------- the audit hook
    def audit(self, event: str, args: tuple) -> None:
        if self._busy or event not in ("open", "sqlite3.connect", "subprocess.Popen", "os.rename"):
            return
        try:
            if event == "subprocess.Popen":
                given = args[1]
                self.command([given] if isinstance(given, str) else [str(w) for w in given or []])
            elif event == "os.rename":
                self._written.add(os.path.abspath(os.fsdecode(args[1])))
            elif event == "sqlite3.connect":
                if isinstance(args[0], (str, os.PathLike)) and os.path.isfile(args[0]) and _for_the_study():
                    self.file(args[0])
            elif isinstance(args[0], (str, os.PathLike)):
                path, mode, flags = args
                name = os.fspath(path)
                if (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                    self._written.add(os.path.abspath(name))
                elif isinstance(name, str) and sources.is_data_file(name) and os.path.isfile(name) and _for_the_study():
                    self.file(name)
        except (TypeError, ValueError, OSError):
            pass

    # ---------------------------------------------------------------- the answer
    def answer(self, known_tables: Optional[List[str]] = None) -> Dict[str, Any]:
        reads = list(self.reads)
        for word in sorted(self.words & set(known_tables if known_tables is not None else sources.tables_in_lake())):
            reads.append(sources.read_of(THROUGH_DTH, word))
        return {"reads": sources.unique(reads), "sums": dict(self.sums), "words": sorted(self.words), "period_asked": self.period_asked}


def _markets(value: Any) -> List[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else [str(v) for v in value]


def _package(frame) -> str:
    return str(frame.f_globals.get("__name__", "")).split(".")[0]


def _dth_frame() -> Optional[Dict[str, Any]]:
    """None when no function of dth is on the stack; else what its callers asked for: `market` and `query`."""
    frame, found, asked = sys._getframe(1), False, {}
    while frame is not None:
        if _package(frame) in DTH_PACKAGES:
            found = True
            asked.update({k: v for k, v in frame.f_locals.items() if k in ("market", "query")})
        frame = frame.f_back
    return asked if found else None


def _for_the_study() -> bool:
    """Is the code that opens a file the study itself, or a reader that works for it? A font list or a model cache is no data of the study."""
    frame = sys._getframe(1)
    stdlib = os.path.dirname(os.__file__) + os.sep
    while frame is not None:
        file, package = frame.f_code.co_filename, _package(frame)
        outside = "site-packages" in file or "dist-packages" in file
        if package != __name__.split(".")[0] and (package == "__main__" or not file.startswith("<")) and (outside or not file.startswith(stdlib)):
            return package in ON_BEHALF or package in DTH_PACKAGES or not outside
        if package == __name__.split(".")[0] and not file.endswith("track.py"):
            return False                              # hph itself
        frame = frame.f_back
    return False


# ------------------------------------------------------------------------------------------------ start
_active: Optional[Tracker] = None


def active() -> Optional[Tracker]:
    return _active


def _first_argument(kind: str, names: tuple, a: tuple, kw: dict) -> Any:
    if a:
        return a[0]
    return next((kw[n] for n in names if n in kw), None)


def _wrap(owner: Any, name: str, method: bool = False, sql: bool = False) -> None:
    plain = getattr(owner, name, None)
    if not callable(plain) or getattr(plain, "_hph_tracked", False):
        return

    @functools.wraps(plain)
    def reader(*a, **kw):
        if _active is not None:
            given = _first_argument(name, ("source", "path", "filepath_or_buffer", "io", "path_or_buf", "where", "paths", "input_file", "query"), a[1:] if method else a, kw)
            (_active.sql if sql else _active.file)(given)
        return plain(*a, **kw)

    reader._hph_tracked = True
    try:
        setattr(owner, name, reader)
    except (AttributeError, TypeError):
        pass


def _watch(module: Any) -> None:
    name = module.__name__
    for reader in READERS.get(name, ()):
        _wrap(module, reader)
    for cls in CLASSES.get(name, ()):
        if hasattr(module, cls):
            _wrap(getattr(module, cls), "__init__", method=True)
    if name == "duckdb":
        for call in SQL["duckdb"]:
            _wrap(module, call, sql=True)
        connection = getattr(module, "DuckDBPyConnection", None)
        for call in SQL["duckdb.DuckDBPyConnection"] if connection else ():
            _wrap(connection, call, method=True, sql=call in SQL["duckdb"])


class _OnImport:
    """Wraps the readers of a library in the moment the pipeline imports it."""

    wanted = set(READERS)

    def find_spec(self, name, path=None, target=None):
        if name not in self.wanted:
            return None
        self.wanted.discard(name)                     # the next finder answers, without us
        spec = importlib.util.find_spec(name)
        if spec is None or spec.loader is None or not hasattr(spec.loader, "exec_module"):
            return spec
        execute = spec.loader.exec_module

        def exec_module(module):
            execute(module)
            _watch(module)

        try:
            spec.loader.exec_module = exec_module
        except AttributeError:                        # a loader written in C
            pass
        return spec


def start(study: str, on_first_table: Optional[Callable[[], None]] = None, known: Iterable[str] = ()) -> Tracker:
    global _active
    import importlib.util  # noqa: F401  (for _OnImport)

    first = _active is None
    _active = Tracker(study, on_first_table, known)
    if first:
        finder = _OnImport()
        finder.wanted = {name for name in READERS if name not in sys.modules}
        for name in READERS:
            if name in sys.modules:
                _watch(sys.modules[name])
        sys.meta_path.insert(0, finder)
        sys.addaudithook(lambda event, args: _active.audit(event, args) if _active is not None else None)
    return _active


def stop() -> None:
    global _active
    _active = None


def pipeline_of_main() -> Optional[str]:
    """The study whose `code/run_pipeline.py` is the program that runs, else None."""
    file = getattr(sys.modules.get("__main__"), "__file__", None)
    if not file:
        return None
    file = os.path.abspath(file)
    folder = os.path.dirname(file)
    return os.path.dirname(folder) if os.path.basename(file) == "run_pipeline.py" and os.path.basename(folder) == "code" else None


def dump(tracker: Tracker, path: str, **more: Any) -> None:
    tmp = path + ".partial"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({**tracker.answer(known_tables=[]), **more}, f)
    os.replace(tmp, path)
