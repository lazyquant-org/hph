"""A pipeline that somebody runs directly (`python researches/<study>/code/run_pipeline.py`) saves a result as well, with what it read (rule REC-1).

`hypo_harness.db` starts this when the program is a `code/run_pipeline.py`. The files of the result that stands in the study are kept before the run
writes over them.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, Optional

from . import config, sources, study_files, track
from .recheck_rules import code_changed, current, same_data

SAME = ("decision", "metric_name", "metric_value", "p_value")


class DirectRun:
    def __init__(self, study: str):
        from . import db

        self.study, self.root, self.started_at = study, str(config.repo_root()), db.now()
        self.dates: Optional[list] = None
        self.locks: Dict[Any, Any] = {}
        self.first_dir = study_files.kept_copy(study)
        results = os.path.join(study, "results", "empirical_results.json")
        if self.first_dir is None and os.path.isfile(results):
            self.first_dir = study_files.keep(study, study, "before-" + (sources.checksum(results) or "")[:8])
        self.tracker = track.start(study, self._ask_dates)

    def _ask_dates(self) -> None:
        from . import datasets

        answer = datasets.dates()
        self.dates = answer["data"] if answer["ok"] else None

    def before_upsert(self, hypothesis_id: int, db_path: Optional[str]) -> None:
        """The hypothesis is about to show new numbers: its earlier result is saved first, and no recheck may run at the same time (REC-7)."""
        from .results import Results

        store = Results(db_path)
        if hypothesis_id not in self.locks:
            lock = store.lock(hypothesis_id)
            if not lock.acquire():
                raise RuntimeError(f"hypothesis #{hypothesis_id} is being tested by `hph recheck` right now: run this pipeline again when that has ended")
            self.locks[hypothesis_id] = lock              # until this process ends
        store.reap(hypothesis_id)
        store.save_first(hypothesis_id, self._shown(self.first_dir))

    def after_experiment(self, hypothesis_id: int, metrics: Any, db_path: Optional[str]) -> None:
        from .results import Results, saved

        store = Results(db_path)
        h = store.hypothesis(hypothesis_id)
        reads, found = sources.measured(self.tracker.answer(known_tables=[]), self.root, self.dates, metrics.get("data_to") if isinstance(metrics, dict) else None)
        result = {"decision": h["status"], **{k: h[k] for k in ("metric_name", "metric_value", "p_value", "summary_findings")}, "reads": reads, "sources": found,
                  "python": sys.executable, "code_sha256": sources.code_checksum(self.study)}
        last = current(saved(hypothesis_id, db_path))
        if last and all(last[k] == result[k] for k in SAME) and code_changed(last["code_sha256"], result["code_sha256"]) is False and same_data(last["sources"], found):
            return                                        # the same test on the same data with the same answer is the same result
        local = [os.path.join(self.root, s["path"]) for s in found if s["way"] == "local_file"]
        kept = study_files.keep(self.study, self.study, f"{(last or {'number': 0})['number'] + 1:03d}", local)
        pdf = os.path.join(kept, "main.pdf")
        store.add(hypothesis_id, {**result, "result_dir": self._shown(kept), "pdf_path": self._shown(pdf) if os.path.isfile(pdf) else None}, self.started_at)

    def _shown(self, path: Optional[str]) -> Optional[str]:
        return os.path.relpath(path, self.root) if path else None


def start() -> Optional[DirectRun]:
    study = track.pipeline_of_main()
    if study is None or config.scratch_database():
        return None
    try:
        return DirectRun(study)
    except OSError as exc:
        print(f"hph: this run is not saved as a result of its own: {exc}", file=sys.stderr)
        return None
