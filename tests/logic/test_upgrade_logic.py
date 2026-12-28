"""The rule HPH-R1 on the real upgrade of a SQLite file, with a process that dies at any step. The last test compares it with the accepted runs."""

from __future__ import annotations

import itertools

from hypothesis import strategies as st

from logic import saved
from logic.every import every
from logic.upgrade_record import record
from logic.upgrade_world import MOMENTS, STEPS, World

# a process does nothing after its first death, so these are all stories of one opening
ONE = [(), *(("ok",) * n + (moment,) for n in range(len(STEPS)) for moment in MOMENTS if moment != "ok")]


def check(script, rounds):
    with World(script) as world:
        world.play(rounds)
        for n, event in enumerate(world.events):
            if event["event"] == "publish":
                assert event["content"] == "old", f"HPH-R1: script {script}, expected the copy to be the whole old file, got {event['content']}"
            if event["event"] == "change":
                assert event["seen"] == "old", f"HPH-R1: script {script}, expected nobody to see a change before its commit, got {event['seen']}"
            if event["event"] == "commit":
                assert any(e["event"] == "publish" for e in world.events[:n]), f"HPH-R1: script {script}, expected a copy before the change, got none"
        assert world.events[-2] == {"event": "lock", "process": f"p{world.started}", "missing": False}, f"HPH-R1: script {script}, expected a complete file, got {world.events[-2]}"
        copies = world.copies()
        assert copies and set(copies) == {"old"}, f"HPH-R1: script {script}, expected copies of the old file alone, got {copies}"


def test_hph_r1_an_older_file_keeps_every_row_whatever_dies():
    for first, second in itertools.product(ONE, ONE):
        check(tuple(first) + tuple(second), 2)


@every(st.lists(st.sampled_from(ONE), min_size=3, max_size=4).map(lambda parts: (tuple(itertools.chain(*parts)), len(parts))), share=50)
def test_more_deaths_keep_hph_r1(script, rounds):
    check(script, rounds)


def test_saved_upgrade_runs():
    from test_recheck_logic import compare

    compare("upgrade", record())
