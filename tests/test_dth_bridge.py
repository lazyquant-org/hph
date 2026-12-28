import json
import os
import stat
import subprocess
import sys
import types

import pytest

from hypo_harness import api, cli, config, datasets

TABLES = [{"id": "us_equities_daily", "title": "US equities, daily", "domain": "equities", "freq": "1d", "rows": 1000, "from": "2000-01-03", "to": "2026-12-17",
           "symbols": 10, "mb": 1.5, "columns": 9, "stale": False, "age_days": 1, "grain": ["market", "symbol", "date"], "sources": [{"id": "x"}]}]


def _fake_dth(tmp_path, answers, log=None):
    """A `dth` executable that answers `dth api <endpoint> <json>` from a table and records every call."""
    script = tmp_path / "fake-dth"
    log = log or tmp_path / "dth-calls.log"
    script.write_text(f"""#!{sys.executable}
import json, sys
argv = sys.argv[1:]
open({str(log)!r}, "a").write(json.dumps(argv) + "\\n")
answers = json.loads({json.dumps(json.dumps(answers))})
assert argv[0] == "api", argv
print(json.dumps(answers.get(argv[1], {{"ok": False, "error": "unknown endpoint " + argv[1]}})))
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script, log


@pytest.fixture(autouse=True)
def _fresh_cache():
    datasets.clear_cache()
    yield
    datasets.clear_cache()


def test_no_dth_gives_a_clear_error_not_a_crash():
    res = datasets.list_tables()
    assert res["ok"] is False and "dth is not available" in res["error"] and "never keeps market data" in res["error"]
    assert datasets.lake_info()["available"] is False


def test_tables_are_listed_through_dth_api_and_trimmed(tmp_path, monkeypatch):
    script, log = _fake_dth(tmp_path, {"tables": {"ok": True, "data": TABLES}})
    monkeypatch.setenv("DTH_BIN", str(script))
    res = datasets.list_tables("equities")
    assert res["ok"] and res["data"][0]["id"] == "us_equities_daily" and "grain" not in res["data"][0] and "sources" not in res["data"][0]
    assert json.loads(log.read_text().splitlines()[0]) == ["api", "tables", '{"domain": "equities"}']


def test_answers_are_cached_for_a_short_time(tmp_path, monkeypatch):
    script, log = _fake_dth(tmp_path, {"tables": {"ok": True, "data": TABLES}})
    monkeypatch.setenv("DTH_BIN", str(script))
    datasets.list_tables()
    datasets.list_tables()
    assert len(log.read_text().splitlines()) == 1
    datasets.clear_cache()
    datasets.list_tables()
    assert len(log.read_text().splitlines()) == 2


def test_errors_are_not_cached(tmp_path, monkeypatch):
    script, log = _fake_dth(tmp_path, {})
    monkeypatch.setenv("DTH_BIN", str(script))
    assert datasets.list_tables()["ok"] is False
    datasets.list_tables()
    assert len(log.read_text().splitlines()) == 2


def test_preview_passes_table_market_and_limit(tmp_path, monkeypatch):
    rows = {"ok": True, "data": {"table": "us_equities_daily", "total": 123, "returned": 2, "columns": [{"name": "symbol", "type": "String"}], "rows": [{"symbol": "A"}, {"symbol": "B"}],
                                 "sql": "SELECT ..."}}
    script, log = _fake_dth(tmp_path, {"rows": rows})
    monkeypatch.setenv("DTH_BIN", str(script))
    res = datasets.preview("us_equities_daily", market="us", limit=2)
    assert res["ok"] and res["data"]["total"] == 123 and "sql" not in res["data"]
    assert json.loads(json.loads(log.read_text().splitlines()[0])[2]) == {"table": "us_equities_daily", "limit": 2, "market": "us"}


@pytest.mark.parametrize("bad", ["a b", "x;rm -rf /", "../etc", "", "t'--"])
def test_preview_rejects_unsafe_table_ids_before_calling_dth(bad, tmp_path, monkeypatch):
    script, log = _fake_dth(tmp_path, {"rows": {"ok": True, "data": {}}})
    monkeypatch.setenv("DTH_BIN", str(script))
    assert datasets.preview(bad)["ok"] is False
    assert not log.exists()


@pytest.mark.parametrize("name", ["dth", "data_harness"])
def test_the_python_package_is_preferred_when_importable(name, monkeypatch):
    calls = []
    fake = types.ModuleType(name)
    fake_api = types.ModuleType(f"{name}.api")
    fake_api.call = lambda endpoint, params=None, actions=True: calls.append((endpoint, params, actions)) or {"ok": True, "data": TABLES}
    fake.api = fake_api
    monkeypatch.setitem(sys.modules, name, fake)
    monkeypatch.setitem(sys.modules, f"{name}.api", fake_api)
    res = datasets.list_tables()
    assert res["ok"] and calls == [("tables", {}, False)]                 # actions=False: hypo-harness can never start an update
    assert datasets.lake_info()["python_package"] is True


def test_dth_that_prints_garbage_is_reported(tmp_path, monkeypatch):
    script = tmp_path / "bad-dth"
    script.write_text(f"#!{sys.executable}\nprint('not json at all')\n")
    script.chmod(0o755)
    monkeypatch.setenv("DTH_BIN", str(script))
    res = datasets.call("tables", {})
    assert res["ok"] is False and "not JSON" in res["error"]


def test_lake_info_reads_directories_only(tmp_path, monkeypatch):
    home = tmp_path / "lake"
    (home / "data" / "equities__us").mkdir(parents=True)
    monkeypatch.setenv("DTH_HOME", str(home))
    info = datasets.lake_info()
    assert info["lake"] is True and info["table_dirs"] == 1 and info["dashboard"] == "http://dth.equitysi.local"


def test_cli_datasets_and_preview_delegate_to_dth(tmp_path, monkeypatch, capsys):
    rows = {"ok": True, "data": {"table": "us_equities_daily", "total": 5, "returned": 1, "columns": [{"name": "symbol", "type": "String"}, {"name": "close", "type": "Float64"}],
                                 "rows": [{"symbol": "AAPL", "close": 123.5}]}}
    script, log = _fake_dth(tmp_path, {"tables": {"ok": True, "data": TABLES}, "rows": rows})
    monkeypatch.setenv("DTH_BIN", str(script))
    assert cli.run(["datasets", "--domain", "equities"]) == 0
    assert "us_equities_daily" in capsys.readouterr().out
    assert cli.run(["datasets", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["rows"] == 1000
    assert cli.run(["dataset", "preview", "us_equities_daily", "--market", "us", "--limit", "1"]) == 0
    assert "AAPL" in capsys.readouterr().out
    assert cli.run(["dataset", "preview", "bad table"]) == 1


def test_api_endpoints_wrap_dth_errors_into_the_envelope(tmp_path, monkeypatch):
    res = api.call("datasets", {})
    assert res["ok"] is False and "dth is not available" in res["error"]
    assert api.call("dataset_preview", {})["error"] == "'table' is required"


def test_no_market_data_is_stored_in_the_repository():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert not os.path.isdir(os.path.join(root, "data"))
    leftovers = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", ".venv", "node_modules", ".next", ".pytest_cache")]
        leftovers += [os.path.join(base, f) for f in files if f.endswith(".parquet")]
    assert not leftovers, leftovers
    for name in ("download_all.py", "build_datasets.py", "verify_datasets.py", "update_data_docs.py"):
        assert not os.path.exists(os.path.join(root, "scripts", name))


DTH_ARCHIVE = "https://github.com/lazyquant-org/dth/archive/refs/heads/main.tar.gz"


def _repo_file(name):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, name), encoding="utf-8") as fh:
        return fh.read()


def test_docker_build_installs_dth_by_default():
    assert f'ARG DTH_SPEC="{DTH_ARCHIVE}"' in _repo_file("Dockerfile")
    compose = _repo_file("docker-compose.yml")
    assert "DTH_SPEC: ${DTH_SPEC-${DATA_HARNESS_SPEC-" + DTH_ARCHIVE + "}}" in compose          # an empty value builds an image without dth
    assert "DTH_SPEC=" + DTH_ARCHIVE in _repo_file(".env.example")


def test_runtime_image_has_no_git():
    runtime = _repo_file("Dockerfile").split("AS runtime", 1)[1]
    assert "git" not in runtime.replace("github", "").lower()


# ------------------------------------------------------------------------------------------------ the older name data-harness (`dh`)
def _on_path(folder, *names):
    folder.mkdir(exist_ok=True)
    for name in names:
        (folder / name).write_text(f"#!{sys.executable}\nprint('{{\"ok\": true, \"data\": \"{name}\"}}')\n")
        (folder / name).chmod(0o755)
    return folder


def test_dth_is_looked_for_first_then_the_older_dh(tmp_path, monkeypatch):
    monkeypatch.delenv("DTH_BIN")
    monkeypatch.setenv("PATH", str(_on_path(tmp_path / "old", "dh")))
    assert datasets.call("x", cache=False) == {"ok": True, "data": "dh"}
    monkeypatch.setenv("PATH", f"{tmp_path / 'old'}{os.pathsep}{_on_path(tmp_path / 'new', 'dth')}")
    assert datasets.call("x", cache=False) == {"ok": True, "data": "dth"}
    monkeypatch.setenv("DH_BIN", str(tmp_path / "old" / "dh"))                     # an explicit choice of the older variable is kept
    assert datasets.call("x", cache=False)["data"] == "dh"
    monkeypatch.setenv("DTH_BIN", str(tmp_path / "new" / "dth"))                   # the newer variable wins
    assert datasets.call("x", cache=False)["data"] == "dth"


def test_older_variables_and_the_older_place_of_the_lake_are_still_read(tmp_path, monkeypatch):
    home = tmp_path / "home"
    assert config.dth_home() == home / ".lazyquant" / "dth"
    (home / ".cache" / "equitysi-dh" / "data").mkdir(parents=True)
    (home / ".cache" / "equitysi-dh" / "run").mkdir()
    assert config.dth_home() == home / ".lazyquant" / "dth"                       # the folder is there, but it holds no lake
    (home / ".cache" / "equitysi-dh" / "data" / "market").mkdir()
    assert config.dth_home() == home / ".cache" / "equitysi-dh"
    monkeypatch.setenv("DH_HOME", str(tmp_path / "older"))
    assert config.dth_home() == tmp_path / "older"
    monkeypatch.setenv("DTH_HOME", str(tmp_path / "newer"))
    assert config.dth_home() == tmp_path / "newer"
    assert config.dth_url() == "http://dth.equitysi.local"
    monkeypatch.setenv("NEXT_PUBLIC_DH_URL", "http://localhost:1")
    assert config.dth_url() == "http://localhost:1"
    monkeypatch.setenv("NEXT_PUBLIC_DTH_URL", "http://localhost:2")
    assert config.dth_url() == "http://localhost:2"


def test_status_still_answers_the_older_keys():
    info = api.status_info()
    assert info["dh_url"] == info["dth_url"] and info["data_harness"]["available"] == info["dth"]["available"] and "dh_command" in info["data_harness"]


def test_the_older_name_stands_only_in_compatibility_code_and_the_note_on_it():
    """`git grep -nIiE "data-harness|EquitySI/|kimnt93" -- . ":!researches"`"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    words = "data-har" + "ness|Equity" + "SI/|kimnt" + "93"
    out = subprocess.run(["git", "grep", "-lIiE", words, "--", ".", ":!researches"], cwd=root, capture_output=True, text=True)
    if out.returncode > 1:
        pytest.skip("not a git checkout")
    assert set(out.stdout.split()) <= {"docs/MIGRATION.md", "tests/test_dth_bridge.py"}
