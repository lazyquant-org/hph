"""Records runs of the real recheck for the TLA+ model, one event per line: python -m logic.recheck_record <dir>"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from logic.recheck_world import World

# name: one moment per call (lock, begin, run, finish)
RUNS = {
    "calm": (),
    "dies_while_the_pipeline_runs": ("ok", "ok", "dies_before"),
    "dies_after_the_save": ("ok", "ok", "ok", "dies_after"),
    "the_pipeline_fails": ("ok", "ok", "fails"),
    "two_at_once": ("ok", "ok", "another_asks"),
    "the_lock_is_lost": ("ok", "ok", "ok", "lock_is_lost"),
}


def record() -> dict[str, list[dict]]:
    """The events of every run, the same each time."""
    return {name: World(script).play(1).events for name, script in RUNS.items()}


def write(runs: dict[str, list[dict]], folder: Path) -> None:
    for name, events in runs.items():
        (folder / f"{name}.ndjson").write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")


if __name__ == "__main__":
    write(record(), Path(sys.argv[1]))
