"""SKL-1 to SKL-5: which skills reach a user's agent, and that INSTALL.md names commands that exist."""
import os
import re
import shlex
import subprocess
import sys
import zipfile

import pytest

from hypo_harness import cli, install

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
USERS, DEVELOPERS = os.path.join(ROOT, "skills"), os.path.join(ROOT, ".agents", "skills")
DEVELOPMENT = {"hph-architecture", "hph-coding", "hph-testing", "hph-contributing"}


def names(folder):
    return {d for d in os.listdir(folder) if os.path.isfile(os.path.join(folder, d, "SKILL.md"))}


def _read(*path):
    return open(os.path.join(ROOT, *path), encoding="utf-8").read()


def test_skl_1_no_skill_stands_in_both_folders_and_none_is_a_link():
    assert names(USERS) and names(DEVELOPERS) and not names(USERS) & names(DEVELOPERS)
    for top in (USERS, DEVELOPERS):
        assert not os.path.islink(top) and set(os.listdir(top)) == names(top)
        for base, dirs, files in os.walk(top):
            for entry in dirs + files:
                assert not os.path.islink(os.path.join(base, entry)), entry


def test_skl_2_the_development_skills_and_the_table_in_agents_md():
    assert names(DEVELOPERS) == DEVELOPMENT
    agents = _read("AGENTS.md")
    for name in DEVELOPMENT:
        assert re.search(rf"\| \[`{name}`\]\(\.agents/skills/{name}/SKILL\.md\) \| \w", agents), name
    for name in names(USERS):
        assert re.search(rf"\| \[`{name}`\]\(skills/{name}/SKILL\.md\) \| \w", agents), name
    assert "[`skills/`](skills/) are for you. Start with" in agents and "They never reach a user's agent" in agents


@pytest.fixture(scope="module")
def wheel(tmp_path_factory):
    out = tmp_path_factory.mktemp("wheel")
    run = subprocess.run([sys.executable, "-m", "hatchling", "build", "-t", "wheel", "-d", str(out)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr
    return next(out.glob("*.whl"))


def test_skl_3_the_package_holds_the_skills_for_users_and_no_other(wheel):
    files = zipfile.ZipFile(wheel).namelist()
    assert {f.split("/")[2] for f in files if f.startswith("hypo_harness/skills/")} == names(USERS)
    for name in DEVELOPMENT:
        assert not [f for f in files if name in f]
    assert "hypo_harness/skills/hph-hypothesis-testing-stats/scripts/quant_metrics.py" in files


def test_skl_3_an_installed_package_gives_an_agent_these_skills(wheel, tmp_path):
    site, home = tmp_path / "site", tmp_path / "home"
    zipfile.ZipFile(wheel).extractall(site)
    (home / ".claude").mkdir(parents=True)
    env = {"HOME": str(home), "PATH": str(tmp_path), "PYTHONPATH": str(site)}
    run = subprocess.run([sys.executable, "-S", "-c", "import sys; from hypo_harness import cli; sys.exit(cli.main(['install']))"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    assert names(home / ".claude" / "skills") == names(USERS)


def test_skl_3_install_never_writes_into_the_development_skills(monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    before = sorted(os.listdir(DEVELOPERS))
    assert install.install("codex", False, "project", False) == 0
    assert "skills for developing hph are there" in capsys.readouterr().out and sorted(os.listdir(DEVELOPERS)) == before


# ------------------------------------------------------------------------------------------------ SKL-4
def _commands():
    out = []
    for block in re.findall(r"```bash\n(.*?)```", _read("INSTALL.md"), re.S):
        out += [shlex.split(line, comments=True) for line in block.splitlines() if line.strip()]
    return out


def test_skl_4_the_commands_of_install_md_are_the_real_ones():
    commands = _commands()
    project = re.search(r'^name = "(.+)"', _read("pyproject.toml"), re.M).group(1)
    targets = set(re.findall(r"^([\w-]+):", _read("Makefile"), re.M))
    seen = set()
    for argv in commands:
        seen.add(argv[0])
        if argv[0] == "hph":
            cli.build_parser().parse_args(argv[1:])             # leaves the test when a command or an option does not exist
        elif argv[0] == "make":
            assert len(argv) == 2 and argv[1] in targets, argv
        elif argv[0] == "git":
            assert argv[1:] in (["clone", "https://github.com/lazyquant-org/hph.git"], ["pull", "--ff-only"]), argv
        elif argv[0] == "cd":
            assert argv[1:] == ["hph"]
        elif argv[0] in ("mkdir", "curl"):                       # Tectonic, as its own page installs it
            assert " ".join(argv) in ("mkdir -p ~/.local/bin && cd ~/.local/bin", "curl --proto =https --tlsv1.2 -fsSL https://drop-sh.fullyjustified.net | sh"), argv
        elif argv[:2] == ["uv", "run"]:
            assert argv[2:] == ["--no-sync", "python", "researches/res_NNN_<slug>/code/run_pipeline.py"], argv
        else:
            assert argv == ["uv", "tool", "uninstall", project], argv
    assert {"hph", "make", "git", "uv"} <= seen
    recipe = re.search(r"^install:\n((?:\t.*\n)+)", _read("Makefile"), re.M).group(1)
    assert "tool install" in recipe and "hph install" in recipe and "hph db-import" in recipe        # what the page says `make install` does


def test_skl_4_install_md_has_a_text_for_an_agent_and_the_steps_to_upgrade():
    text = _read("INSTALL.md")
    prompt = re.search(r"```text\n(.*?)```", text, re.S).group(1)
    for section in re.findall(r'"(Install|Upgrade)"', prompt):
        assert f"\n## {section}\n" in text
    assert "https://github.com/lazyquant-org/hph/blob/main/INSTALL.md" in prompt and "hph doctor" in prompt and "Never move, copy or delete a database" in prompt
    assert ["git", "pull", "--ff-only"] in _commands()
    assert "(INSTALL.md)" in _read("README.md")


# ------------------------------------------------------------------------------------------------ SKL-5
def test_skl_5_every_skill_for_users_has_the_prefix_and_is_reached_from_the_manager():
    manager = _read("skills", "hph-manager", "SKILL.md")
    for name in names(USERS):
        assert name.startswith("hph-") and re.search(rf"^name: {name}$", _read("skills", name, "SKILL.md"), re.M), name
        assert name == "hph-manager" or f"`{name}`" in manager, f"{name} is not routed to by hph-manager"
    assert "data-exploration-js" not in " ".join(names(USERS) | names(DEVELOPERS))
    assert "hph api <endpoint>" in _read(".agents", "skills", "hph-architecture", "SKILL.md")


def test_skl_5_a_skill_mentions_only_skills_and_files_that_exist():
    for top in (USERS, DEVELOPERS):
        for name in names(top):
            text = _read(os.path.relpath(top, ROOT), name, "SKILL.md")
            for word in re.findall(r"`(hph-[a-z-]+)`", text):
                assert word in names(USERS) | names(DEVELOPERS) or word == "hph-", f"{name}: {word}"
            if top == USERS:
                assert ".agents/skills" not in text, name
