import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hypo_harness import cli, config, datasets, dth_package, install

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".hermes").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    return home


def test_install_copies_all_skills_into_detected_harnesses(fake_home, capsys):
    assert install.install(None, False, "user", False) == 0
    for root in (fake_home / ".claude" / "skills", fake_home / ".hermes" / "skills"):
        assert sorted(p.name for p in root.iterdir()) == install.skill_names() and len(install.skill_names()) >= 18
        assert (root / "hph-search" / "SKILL.md").is_file() and (root / "hph-search" / install.MARKER).is_file()
    assert not (fake_home / ".codex").exists() and not (fake_home / ".agents").exists()


def test_install_is_idempotent_and_leaves_foreign_directories_alone(fake_home, capsys):
    foreign = fake_home / ".claude" / "skills" / "hph-search"
    foreign.mkdir(parents=True)
    (foreign / "SKILL.md").write_text("someone else's skill")
    install.install(None, False, "user", False)
    install.install(None, False, "user", False)
    assert (foreign / "SKILL.md").read_text() == "someone else's skill" and not (foreign / install.MARKER).exists()
    assert "not installed by hph" in capsys.readouterr().out
    assert (fake_home / ".claude" / "skills" / "hph-manager" / install.MARKER).exists()


def test_uninstall_removes_only_marked_hph_skills(fake_home, capsys):
    install.install(None, False, "user", False)
    keep = fake_home / ".claude" / "skills" / "other-skill"
    keep.mkdir()
    (keep / "SKILL.md").write_text("x")
    assert install.uninstall(None, False, False) == 1                       # needs --yes
    assert install.uninstall(None, True, False) == 0
    assert keep.exists() and not (fake_home / ".claude" / "skills" / "hph-manager").exists()


def test_an_upgrade_removes_a_skill_that_hph_no_longer_has(fake_home, capsys):
    root = fake_home / ".claude" / "skills"
    for name, ours in (("hph-gone", True), ("hph-mine", False), ("other", True)):
        (root / name).mkdir(parents=True)
        (root / name / "SKILL.md").write_text("x")
        if ours:
            (root / name / install.MARKER).write_text("")
    install.install("claude", False, "user", True)
    assert (root / "hph-gone").exists()                                     # a dry run only says it
    install.install("claude", False, "user", False)
    assert not (root / "hph-gone").exists() and (root / "hph-mine").exists() and (root / "other").exists()


def test_dry_run_changes_nothing(fake_home):
    install.install("claude", False, "user", True)
    assert not (fake_home / ".claude" / "skills").exists()


def test_unknown_harness_is_an_error(fake_home):
    with pytest.raises(SystemExit):
        install.install("no-such-agent", False, "user", False)


# ------------------------------------------------------------------------------------------------ `import dth` in the environment of a study: `make dth`
# A small package `dth` that uv really installs, without the network: a wheel stands for the source archive, and a folder with a build of its own for a clone.
BUILD = '''
import os, zipfile
META = "Metadata-Version: 2.1\\nName: dth\\nVersion: 0.0.1\\n"
def write(folder, files):
    with zipfile.ZipFile(os.path.join(folder, NAME), "w") as z:
        for name, text in {**files, "dth-0.0.1.dist-info/METADATA": META, "dth-0.0.1.dist-info/WHEEL": "Wheel-Version: 1.0\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n",
                           "dth-0.0.1.dist-info/entry_points.txt": "[console_scripts]\\ndth = dth:main\\n", "dth-0.0.1.dist-info/RECORD": ""}.items():
            z.writestr(name, text)
    return NAME
NAME = "dth-0.0.1-py3-none-any.whl"
def build_editable(folder, config_settings=None, metadata_directory=None):
    return write(folder, {"dth.pth": os.path.join(os.getcwd(), "src")})
'''


@pytest.fixture
def place(tmp_path, monkeypatch):
    """An environment for studies, one for the tool dth, and the two places a package can come from."""
    uv = shutil.which("uv") or pytest.fail("the tests need uv, as the install does")
    monkeypatch.setenv("UV", uv)
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    monkeypatch.delenv("DTH_BIN")

    class Place:
        study, tool = tmp_path / "study", tmp_path / "tool"
        clone = tmp_path / "a clone of dth"

        def archive(self, text="load = 1"):
            build = {}
            exec(BUILD, build)
            (tmp_path / "archive").mkdir(exist_ok=True)
            return (tmp_path / "archive" / build["write"](tmp_path / "archive", {"dth/__init__.py": text + "\ndef main(): pass\n"})).as_uri()

        def install(self, *what):
            subprocess.run([uv, "pip", "install", "-q", "--python", str(self.tool / "bin" / "python"), "--reinstall", *what], check=True)

        def run(self):
            return dth_package.install(str(self.study / "bin" / "python"))

        def loads(self):
            done = subprocess.run([str(self.study / "bin" / "python"), "-c", "import dth; print(dth.load, dth.__file__, sep='\\n')"], capture_output=True, text=True)
            return done.stdout.splitlines()

    for env in (Place.study, Place.tool):
        subprocess.run([uv, "venv", "-q", "--python", sys.executable, str(env)], check=True)
    (Place.clone / "src" / "dth").mkdir(parents=True)
    (Place.clone / "src" / "dth" / "__init__.py").write_text("load = 'clone'\ndef main(): pass\n")
    (Place.clone / "build_dth.py").write_text(BUILD)
    (Place.clone / "pyproject.toml").write_text('[project]\nname = "dth"\nversion = "0.0.1"\n[build-system]\nrequires = []\nbuild-backend = "build_dth"\nbackend-path = ["."]\n')
    monkeypatch.setenv("HPH_PYTHON", str(Place.study / "bin" / "python"))
    monkeypatch.setenv("PATH", f"{Place.study / 'bin'}{os.pathsep}{Place.tool / 'bin'}{os.pathsep}/usr/bin{os.pathsep}/bin")      # as `uv run` sets it
    here = Place()
    monkeypatch.setattr(dth_package, "ARCHIVE", here.archive())
    return here


def test_the_package_comes_from_the_clone_of_the_command(place, capfd):
    place.install("--editable", str(place.clone))
    assert place.run() == 0 and place.loads() == ["clone", str(place.clone / "src" / "dth" / "__init__.py")]
    assert str(place.clone) in capfd.readouterr().out
    (place.clone / "src" / "dth" / "__init__.py").write_text("load = 'a newer one'\ndef main(): pass\n")    # `git pull` in the clone reaches both
    assert place.loads()[0] == "a newer one" and dth_package.state()["same"] is True


def test_the_package_follows_a_command_that_was_installed_from_an_archive(place, tmp_path):
    place.install("dth @ " + place.archive("load = 'first'"))
    assert place.run() == 0 and place.loads()[0] == "first" and dth_package.state()["same"] is True
    place.install("dth @ " + place.archive("load = 'second'"))                                              # the command was upgraded, at the same address
    assert dth_package.state()["same"] is False
    assert place.run() == 0 and place.loads()[0] == "second" and dth_package.state()["same"] is True
    place.archive("load = 'third'")                                                                        # only the archive is newer: the two differ, and it is said
    assert place.run() == 0 and dth_package.state()["same"] is False


def test_without_a_command_the_package_comes_from_the_source_archive(place, capfd):
    assert place.run() == 0 and place.loads()[0] == "1"
    assert "no dth command" in capfd.readouterr().out
    assert dth_package.state()["same"] is None                         # the command that lies beside the package itself is nothing to compare with


def test_a_dth_that_does_not_fit_beside_hph_is_an_error_and_not_a_broken_environment(place, capfd, monkeypatch):
    monkeypatch.setattr(dth_package, "_limits", lambda: "dth<0.0.1\n")
    assert place.run() == 1 and place.loads() == []
    assert "a study cannot read data yet" in capfd.readouterr().err
    monkeypatch.setenv("UV", str(place.study / "no-such-uv"))
    assert place.run() == 1


def test_hph_asks_for_an_sqlalchemy_below_2_1_beside_dth():
    limits = dth_package._limits().splitlines()
    assert any(re.match(r"sqlalchemy\b.*<2\.1", x) for x in limits) and not any("torch" in x for x in limits)


@pytest.mark.parametrize("origin, wanted", [
    (None, [dth_package.ARCHIVE]),
    ({"url": "file:///a%20b/dth", "dir_info": {"editable": True}}, ["--editable", "/a b/dth"]),
    ({"url": "file:///a%20b/dth", "dir_info": {}}, ["/a b/dth"]),
    ({"url": dth_package.ARCHIVE, "archive_info": {}}, ["dth @ " + dth_package.ARCHIVE]),
    ({"url": "https://example.test/dth", "vcs_info": {"vcs": "git", "commit_id": "abc", "requested_revision": "main"}}, ["dth @ git+https://example.test/dth@abc"])])
def test_each_place_a_command_can_come_from(origin, wanted):
    assert dth_package.requirement(origin) == wanted


def test_a_token_in_an_address_is_not_shown():
    assert dth_package.shown({"url": "https://me:secret@example.test/dth.zip?token=secret", "archive_info": {}}) == "https://example.test/dth.zip"


def _doctor(capsys):
    capsys.readouterr()
    code = cli.run(["doctor", "--json"])
    return code, {c["check"]: c for c in json.loads(capsys.readouterr().out)["checks"]}


def test_doctor_names_the_command_for_a_missing_dth_and_a_missing_tectonic(place, capsys, monkeypatch):
    code, checks = _doctor(capsys)
    dth, tectonic = checks["import dth in a study"], checks["tectonic"]
    assert code == 0 and not dth["ok"] and "No module named 'dth'" in dth["detail"] and f"make -C {ROOT} dth" in dth["detail"].replace("'", "")
    assert not tectonic["ok"] and not tectonic["blocking"] and re.search(r"curl .*fullyjustified|brew install tectonic", tectonic["detail"])
    assert place.run() == 0
    monkeypatch.setenv("TECTONIC_BIN", "/bin/sh")
    _, checks = _doctor(capsys)
    assert checks["import dth in a study"]["ok"] and "0.0.1" in checks["import dth in a study"]["detail"] and checks["tectonic"] == {**tectonic, "ok": True, "detail": "/bin/sh"}


def test_doctor_says_when_study_and_command_have_another_version(place, capsys):
    assert place.run() == 0
    place.install("dth @ " + place.archive("load = 'newer'"))
    _, checks = _doctor(capsys)
    assert not checks["import dth in a study"]["ok"] and "make -C" in checks["import dth in a study"]["detail"]


def test_a_folder_named_dth_beside_the_caller_is_no_package(place, tmp_path, monkeypatch):
    (tmp_path / "work" / "dth").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "work")
    assert "No module named 'dth'" in dth_package.state()["error"]


def test_the_command_of_the_studies_is_used_when_there_is_no_other(place, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    monkeypatch.setenv("HPH_ROOT", str(tmp_path / "checkout"))
    (tmp_path / "checkout").mkdir()
    (tmp_path / "checkout" / ".venv").symlink_to(place.study)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "elsewhere" / "python"))
    assert datasets.dth_executable() is None
    assert place.run() == 0
    assert datasets.dth_executable() == str(tmp_path / "checkout" / ".venv" / "bin" / "dth")


def test_make_install_keeps_what_the_lock_file_does_not_hold_and_ends_with_dth():
    done = subprocess.run(["make", "-n", "install", "UV=uv"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    steps = [done.index(s) for s in ("uv sync --inexact", "uv tool install --editable --force .", "hph install", "hph db-import", "python -m hypo_harness.dth_package")]
    assert steps == sorted(steps)


def test_every_page_runs_a_study_with_the_python_of_hph():
    bare = []
    for rel in _tracked_files():
        if rel.endswith(".md") and rel != "docs/MIGRATION.md" and not rel.startswith("researches/"):
            for line in open(os.path.join(ROOT, rel), encoding="utf-8"):
                if re.search(r"python \S*researches/", line) and "uv run --no-sync python researches/" not in line:
                    bare.append(f"{rel}: {line.strip()}")
    assert not bare, bare


# ------------------------------------------------------------------------------------------------ the lake that Docker mounts
def _mounted(home, *settings):
    """What `make up` gives to Docker with this home: {place in the container: folder of the host}, the environment, and what `folders` made."""
    env = {"HOME": str(home), "PATH": os.environ["PATH"], **dict(s.split("=", 1) for s in settings)}
    out = subprocess.run(["make", "-s", "-f", "Makefile", "-f", "-", "folders", "seen"], cwd=ROOT, env=env, capture_output=True, text=True,
                         input="seen:\n\t@docker compose config --format json\n")
    assert out.returncode == 0, out.stderr
    service = json.loads(out.stdout)["services"]["hph-web"]
    return {v["target"]: v for v in service["volumes"]}, service["environment"]


def _chosen(home, *settings):
    """The lake the container chooses with these mounts, by the rule of hph (the same as that of dth), as a folder of the host."""
    volumes, env = _mounted(home, *settings)
    inside, new, old = "/var/lib/hph", volumes["/var/lib/hph/.lazyquant/dth"], volumes["/var/lib/hph/.cache/equitysi-dh"]
    assert new["read_only"] and old["read_only"]
    if env["DTH_HOME"] or env["DH_HOME"]:
        assert (env["DTH_HOME"] or env["DH_HOME"]) == f"{inside}/.lazyquant/dth"
        return new["source"]
    return old["source"] if old["type"] == "bind" and config.holds_lake(Path(old["source"])) else new["source"]


@pytest.fixture
def docker_home(tmp_path):
    if not shutil.which("docker") or subprocess.run(["docker", "compose", "version"], capture_output=True).returncode:
        pytest.skip("docker compose is not on this computer")
    if os.path.exists(os.path.join(ROOT, ".env")):
        pytest.skip("this checkout has a .env, which would decide")
    home = tmp_path / "docker-home"
    home.mkdir()
    return home


def test_docker_shows_the_lake_that_dth_uses(docker_home, monkeypatch):
    new, old = docker_home / ".lazyquant" / "dth", docker_home / ".cache" / "equitysi-dh"
    monkeypatch.setenv("HOME", str(docker_home))
    assert _chosen(docker_home) == str(new) == str(config.dth_home())
    (old / "data").mkdir(parents=True)                                  # it is there, but it holds no lake
    assert _chosen(docker_home) == str(new) == str(config.dth_home())
    (old / "data" / "market").mkdir()
    assert _chosen(docker_home) == str(old) == str(config.dth_home())
    for name in ("DH_HOME", "DTH_HOME"):
        other = docker_home / name
        other.mkdir()
        monkeypatch.setenv(name, str(other))
        assert _chosen(docker_home, *(f"{n}={os.environ[n]}" for n in ("DH_HOME", "DTH_HOME") if n in os.environ)) == str(other) == str(config.dth_home())


def test_make_up_leaves_no_folder_for_docker_to_make_as_root(docker_home):
    volumes, _ = _mounted(docker_home)
    ours = [v for v in volumes.values() if v["type"] == "bind" and v["source"].startswith(str(docker_home))]
    assert len(ours) == 3
    for v in ours:
        assert os.path.isdir(v["source"]) and v["bind"].get("create_host_path") is not True, v


# ------------------------------------------------------------------------------------------------ the repository is public
def _tracked_files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return [f for f in out.stdout.split("\0") if f]


FORBIDDEN = [re.compile(p) for p in (r"/ho" + r"me/", r"/Us" + r"ers/", r"/ro" + r"ot/", r"viet" + r"quant", r"vq" + r"-op", r"C:\\Us" + r"ers")]
TEXT_SUFFIXES = (".py", ".md", ".ts", ".tsx", ".json", ".yml", ".yaml", ".toml", ".tex", ".bib", ".txt", ".mjs", ".css", ".sh", ".cfg", ".example", "Makefile", "Dockerfile",
                 ".gitignore", ".dockerignore")


def test_no_private_paths_or_foreign_internal_names_in_tracked_text_files():
    hits = []
    for rel in _tracked_files():
        if rel == "uv.lock" or not rel.endswith(TEXT_SUFFIXES) or not os.path.isfile(os.path.join(ROOT, rel)):
            continue
        text = open(os.path.join(ROOT, rel), encoding="utf-8", errors="ignore").read()
        for pat in FORBIDDEN:
            m = pat.search(text)
            if m:
                hits.append(f"{rel}: {m.group(0)}")
    assert not hits, hits


def test_the_historical_studies_and_templates_are_intact():
    studies = sorted({f.split("/")[1] for f in _tracked_files() if f.startswith("researches/res_0")})        # not a study of your own
    assert len(studies) == 22 and studies[0].startswith("res_001") and studies[-1].startswith("res_022")
    for d in studies:
        for f in ("results/hypothesis_record.json", "results/empirical_results.json", "main.pdf", "code/run_pipeline.py"):
            assert os.path.isfile(os.path.join(ROOT, "researches", d, f)), (d, f)
    assert os.path.isfile(os.path.join(ROOT, "templates", "main.tex"))


def test_a_new_study_cannot_be_committed_by_accident_and_the_22_stay_tracked():
    def ignored(path):
        return subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT).returncode == 0

    tracked = {f.split("/")[1] for f in _tracked_files() if f.startswith("researches/res_")}
    assert len(tracked) == 22
    for path in ("researches/res_023_mine/code/run_pipeline.py", "researches/res_900_invented/main.pdf", "hph.db.before-3.1.0", "x.db.recheck.lock"):
        assert ignored(path), path
    assert not ignored("researches/README.md")
    out = subprocess.run(["git", "ls-files", "-d", "researches"], cwd=ROOT, capture_output=True, text=True).stdout
    assert out == ""
