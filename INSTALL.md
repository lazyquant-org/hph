# Install and upgrade hph

hph is one command (`hph`), a set of skills for your agent, and a database on your own computer. It needs [uv](https://docs.astral.sh/uv/) and `git`.
[Tectonic](#tectonic) builds the papers (only for new studies), and [dth](https://github.com/lazyquant-org/dth) owns the data a study reads.

## Let your agent do it
Give your agent this text:

```text
Install hph for me. Read https://github.com/lazyquant-org/hph/blob/main/INSTALL.md and follow the section "Install" step by step, or "Upgrade" if `hph --version`
already answers. Ask me first where to put the checkout, and before you change anything that is not part of hph. Never move, copy or delete a database file.
At the end run `hph doctor`, tell me in plain words what is ready and what is missing, and which database file or server is used.
```

## Install
A study reads its data through [dth](https://github.com/lazyquant-org/dth). Install it first, as [its own page](https://github.com/lazyquant-org/dth/blob/main/INSTALL.md) says. Then:
```bash
git clone https://github.com/lazyquant-org/hph.git
cd hph
make install
hph doctor
```
`make install` makes the environment (`uv sync`), puts `hph` on your PATH (`uv tool install`), copies the skills into every agent harness it finds (Claude Code, Codex, ...), loads the
22 studies of this repository into the database and makes `import dth` work for your studies ([how](#dth-in-your-studies)). When `hph` is not found afterwards, add the folder that uv names to `PATH`. Keep the checkout: `hph` runs from it, and your own studies go into its `researches/` (git ignores them).

The first search loads the embedding model once (about 67 MB). `hph doctor` says what is missing, with the command that repairs it.

### Tectonic
The paper of a new study needs [Tectonic](https://tectonic-typesetting.github.io/book/latest/installation/). With Homebrew: `brew install tectonic`. Else the command of its page, in a folder that is on your `PATH`:
```bash
mkdir -p ~/.local/bin && cd ~/.local/bin
curl --proto '=https' --tlsv1.2 -fsSL https://drop-sh.fullyjustified.net | sh
```
The first paper on a new computer takes minutes, because Tectonic then loads its fonts and styles, once. The next ones take seconds.

## Run a study
In the checkout, with the Python of hph:
```bash
uv run --no-sync python researches/res_NNN_<slug>/code/run_pipeline.py
```
A bare `python` is another environment, without hph and dth. The study may also lie in another folder, in the same layout: give the path of its `run_pipeline.py`.

## dth in your studies
dth is a command with an environment of its own, and a study runs in the environment of hph (`.venv` of the checkout). `make install` therefore puts the package dth there too: from the place your `dth` command was
installed from, so that both are one version, or from the source archive of dth when there is no such command. It is code only; the data stays in the lake of dth.

Run `make dth` in the checkout
- after you installed or upgraded dth;
- after a plain `uv sync`, which removes what `uv.lock` does not hold. `uv sync --inexact` and `uv run` leave it there;
- when `hph doctor` says so.

## Where your data is
SQLite, in `~/.lazyquant/db/hph.db`, unless you set something else. A database that an older hph made in `~/.cache/equitysi-hph` is found and used where it is.
Settings, also for PostgreSQL: [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

## Only the skills
```bash
hph install --dry-run
hph install
hph install --agent claude,codex
```
Without `--agent` they go to every harness that is installed. A skill folder that hph did not make is never touched. Start a new session of your agent afterwards, and ask it to use `hph-manager`.

## Upgrade
```bash
cd hph
git pull --ff-only
make install
hph doctor
```
Your database is kept. When a version needs a new table, hph adds it on the first command, and saves a copy of the SQLite file beside it before that. Skills that a new version no longer has are removed.
What changed between versions: [`docs/MIGRATION.md`](docs/MIGRATION.md).

## Remove
```bash
hph daemon stop
hph uninstall --dry-run
hph uninstall --yes
uv tool uninstall hypo-harness
```
This removes the skills and the command. The database, the checkout and your studies stay; delete them yourself if you want to.
