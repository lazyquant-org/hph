# Install and upgrade hph

hph is one command (`hph`), a set of skills for your agent, and a database on your own computer. It needs [uv](https://docs.astral.sh/uv/) and `git`.
[Tectonic](https://tectonic-typesetting.github.io/) builds the papers (only for new studies), and [dth](https://github.com/lazyquant-org/dth) owns the data a study reads.

## Let your agent do it
Give your agent this text:

```text
Install hph for me. Read https://github.com/lazyquant-org/hph/blob/main/INSTALL.md and follow the section "Install" step by step, or "Upgrade" if `hph --version`
already answers. Ask me first where to put the checkout, and before you change anything that is not part of hph. Never move, copy or delete a database file.
At the end run `hph doctor`, tell me in plain words what is ready and what is missing, and which database file or server is used.
```

## Install
```bash
git clone https://github.com/lazyquant-org/hph.git
cd hph
make install
hph doctor
```
`make install` makes the environment (`uv sync`), puts `hph` on your PATH (`uv tool install`), copies the skills into every agent harness it finds (Claude Code, Codex, ...) and loads the
22 studies of this repository into the database. Keep the checkout: `hph` runs from it, and your own studies go into its `researches/` (git ignores them).

The first search loads the embedding model once (about 67 MB). A study needs data: install [dth](https://github.com/lazyquant-org/dth) as its own page says, then `hph doctor` shows it.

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
