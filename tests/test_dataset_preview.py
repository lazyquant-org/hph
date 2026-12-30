"""Datasets in the dashboard: a click on a table shows its first rows, or says why there are none (HPH-10).

`readPreview` runs in Node as it is. The page itself runs in a real browser against `hph web`, with an invented dth behind it.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

import browser
from hph_process import hph
from test_dashboard_address import _free_port, _status, built_dashboard  # noqa: F401  (a fixture)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATETIME = "Datetime(time_unit='us', time_zone=None)"

# what dth answers for `rows`, per table: the columns as {name, type}, the rows as objects
PRICES = {"table": "invented_prices", "total": 3, "returned": 3,
          "columns": [{"name": "market", "type": "String"}, {"name": "date", "type": "Date"}, {"name": "close", "type": "Float64"}, {"name": "volume", "type": "Int64"}],
          "rows": [{"market": "aa", "date": "2027-01-04", "close": 1.5, "volume": 10}, {"market": "bb", "date": "2027-01-04", "close": 1.25e-7, "volume": None},
                   {"market": "bb", "date": "2027-01-01", "close": 0, "volume": 7}]}
EVENTS = {"table": "invented_events", "total": 1, "returned": 1,
          "columns": [{"name": "at", "type": DATETIME}, {"name": "final", "type": "Boolean"}, {"name": "tags", "type": "List(String)"}],
          "rows": [{"at": "2027-01-04T10:00:00", "final": False, "tags": ["x", "y"]}]}
EMPTY = {"table": "invented_empty", "total": 0, "returned": 0, "columns": [{"name": "date", "type": "Date"}, {"name": "value", "type": "Float64"}], "rows": []}
OLDER = {"table": "invented_older", "total": 1, "returned": 1, "columns": ["date", "value"], "rows": [{"date": "2027-01-04", "value": 2}]}
UNREADABLE = {"table": "invented_unreadable", "total": 1, "returned": 1, "columns": [{"title": "no name"}], "rows": [{"a": 1}]}
SLOW = {**OLDER, "table": "invented_slow"}
ANSWERS = {a["table"]: a for a in (PRICES, EVENTS, EMPTY, OLDER, UNREADABLE, SLOW)}
DOMAINS = {"invented_prices": "prices", "invented_events": "events", "invented_refused": "events"}

DTH = f"""import json, os, time
ANSWERS, DOMAINS = json.loads({json.dumps(json.dumps(ANSWERS))}), json.loads({json.dumps(json.dumps(DOMAINS))})

def call(endpoint, params=None, actions=True):
    if endpoint == "tables":
        return {{"ok": True, "data": [{{"id": t, "title": t, "domain": DOMAINS.get(t, "macro"), "freq": "1d", "rows": 1, "from": "2027-01-01", "to": "2027-01-04"}}
                                    for t in [*ANSWERS, "invented_refused"]]}}
    table = params["table"]
    if table not in ANSWERS:
        return {{"ok": False, "error": "an invented refusal"}}
    until = time.monotonic() + 30
    while table == "invented_slow" and not os.path.exists(os.environ["INVENTED_GO"]) and time.monotonic() < until:
        time.sleep(0.05)
    answer = ANSWERS[table]
    rows = [r for r in answer["rows"] if params.get("market") in (None, r.get("market"))]
    return {{"ok": True, "data": {{**answer, "rows": rows, "total": len(rows), "returned": len(rows)}}}}
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the code of the page")
def test_the_page_reads_each_answer_or_says_that_it_cannot():
    readable = {
        "objects as columns": (PRICES, {"total": 3, "columns": PRICES["columns"],
                                        "rows": [["aa", "2027-01-04", "1.5", "10"], ["bb", "2027-01-04", "1.25e-7", ""], ["bb", "2027-01-01", "0", "7"]]}),
        "a truth value and a list": (EVENTS, {"total": 1, "columns": EVENTS["columns"], "rows": [["2027-01-04T10:00:00", "false", '["x","y"]']]}),
        "no rows": (EMPTY, {"total": 0, "columns": EMPTY["columns"], "rows": []}),
        "names as columns": (OLDER, {"total": 1, "columns": [{"name": "date", "type": ""}, {"name": "value", "type": ""}], "rows": [["2027-01-04", "2"]]}),
        "rows as lists": ({"columns": ["a", "b"], "rows": [[1, 2]]}, {"total": None, "columns": [{"name": "a", "type": ""}, {"name": "b", "type": ""}], "rows": [["1", "2"]]}),
    }
    unreadable = [None, "text", 5, [], {}, {"columns": None, "rows": []}, {"columns": [], "rows": None}, {"columns": [{"type": "Date"}], "rows": []}, {"columns": [None], "rows": []},
                  {"columns": [{"name": {"name": "a"}}], "rows": []}, {"columns": ["a"], "rows": [None]}, {"columns": ["a"], "rows": ["text"]}]
    script = "import { readPreview } from './web/src/lib/preview.mjs'; console.log(JSON.stringify(JSON.parse(process.argv[1]).map(readPreview)));"
    answers = [*(answer for answer, _ in readable.values()), *unreadable]
    got = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(answers)], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr
    assert json.loads(got.stdout) == [*(shown for _, shown in readable.values()), *(None for _ in unreadable)]


@pytest.fixture
def page(built_dashboard, tmp_path):  # noqa: F811
    """The dashboard in a browser, with the Datasets page open."""
    program = browser.find()
    if program is None:
        pytest.skip("no Chrome or Chromium on this computer: HPH_TEST_BROWSER names one")
    (tmp_path / "python" / "dth").mkdir(parents=True)
    (tmp_path / "python" / "dth" / "__init__.py").touch()
    (tmp_path / "python" / "dth" / "api.py").write_text(DTH)
    port = _free_port()
    env = {"HPH_ROOT": built_dashboard, "HPH_PORT": port, "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"],
           "PYTHONPATH": tmp_path / "python", "INVENTED_GO": tmp_path / "go"}
    process = hph("web", env=env, wait=False)
    shown = None
    try:
        _status(port, lambda: process.poll() is None)
        shown = browser.Browser(program, tmp_path / "profile")
        shown.open(f"http://127.0.0.1:{port}/")
        shown.click(button("Datasets (7)"))
        yield shown
    finally:
        if shown:
            shown.close()
        process.terminate()
        process.communicate(timeout=20)


def button(words):
    return f"[...document.querySelectorAll('button')].find((b) => b.innerText === {json.dumps(words)})"


def row(table):
    return f"[...document.querySelectorAll('tr.pick')].find((r) => r.cells[0].innerText === {json.dumps(table)})"


HEADING = "[...document.querySelectorAll('h3')].at(-1)?.innerText"
SHOWN = """(() => { const t = document.querySelectorAll('table.t')[1]; return t && { head: [...t.tHead.rows[0].cells].map((c) => c.innerText.split('\\n')),
    rows: [...t.tBodies[0].rows].map((r) => [...r.cells].map((c) => c.innerText)) }; })()"""


@pytest.mark.parametrize("answer, rows", [
    (PRICES, [["aa", "2027-01-04", "1.5", "10"], ["bb", "2027-01-04", "1.25e-7", ""], ["bb", "2027-01-01", "0", "7"]]),
    (EVENTS, [["2027-01-04T10:00:00", "false", '["x","y"]']]),
    (EMPTY, []),
])
def test_a_click_on_a_table_shows_its_first_rows(page, answer, rows):
    page.click(row(answer["table"]))
    page.wait(f"{HEADING} === {json.dumps(answer['table'] + ' (' + str(len(rows)) + ' rows)')}")
    assert page.js(SHOWN) == {"head": [[c["name"], c["type"]] for c in answer["columns"]], "rows": rows}
    assert page.js("document.body.innerText.includes('This table has no rows.')") is (not rows)
    assert page.errors == []


def test_only_the_rows_of_the_market_that_is_asked_for(page):
    got = page.js("fetch('/api/dataset-preview?table=invented_prices&market=bb').then((r) => r.json())")
    assert [r["market"] for r in got["rows"]] == ["bb", "bb"] and got["columns"] == PRICES["columns"]


@pytest.mark.parametrize("table, why", [("invented_unreadable", "the page cannot read this answer"), ("invented_refused", "an invented refusal")])
def test_a_table_without_a_preview_says_why_and_the_page_goes_on(page, table, why):
    page.click(row(table))
    page.wait(f"document.querySelector('.err')?.innerText === {json.dumps(f'No preview of {table}: {why}')}")
    page.click(row("invented_older"))
    page.wait(f"{HEADING} === 'invented_older (1 rows)'")
    assert page.js(SHOWN)["rows"] == [["2027-01-04", "2"]] and page.js("document.querySelector('.err')") is None
    page.click(button("Hypotheses (0)"))
    page.wait("document.body.innerText.includes('No hypothesis found.')")
    assert [e for e in page.errors if f"dataset-preview?table={table}" not in e] == []      # the browser itself notes a refused request


def test_a_slow_answer_never_replaces_the_table_that_was_clicked_later(page, tmp_path):
    page.click(row("invented_slow"))
    page.wait("document.body.innerText.includes('Loading the first rows')")
    page.click(row("invented_prices"))
    page.wait(f"{HEADING} === 'invented_prices (3 rows)'")
    (tmp_path / "go").touch()
    page.wait("performance.getEntriesByType('resource').some((e) => e.name.includes('invented_slow'))")      # it is listed when its answer is complete
    assert page.js(f"new Promise((done) => setTimeout(() => done({HEADING}), 100))") == "invented_prices (3 rows)"
