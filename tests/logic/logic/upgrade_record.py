"""Records runs of the real upgrade for the TLA+ model, one event per line: python -m logic.upgrade_record <dir>"""

from __future__ import annotations

import sys
from pathlib import Path

from logic.recheck_record import write
from logic.upgrade_world import World

# name: one moment per step (lock, holds_rows, copy, publish, change, commit)
RUNS = {
    "calm": (),
    "dies_with_an_unfinished_copy": ("ok", "ok", "dies_after"),
    "dies_after_the_copy": ("ok", "ok", "ok", "dies_after"),
    "dies_before_the_commit": ("ok", "ok", "ok", "ok", "dies_after"),
    "dies_after_the_commit": ("ok", "ok", "ok", "ok", "ok", "dies_after"),
}


def record() -> dict[str, list[dict]]:
    """The events of every run, the same each time."""
    out = {}
    for name, script in RUNS.items():
        with World(script) as world:
            out[name] = world.play(1).events
    return out


if __name__ == "__main__":
    write(record(), Path(sys.argv[1]))
