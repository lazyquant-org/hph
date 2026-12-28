"""`hph install` / `hph uninstall`: the skills for research with hph in every agent harness.

Each skill directory of `skills/` is copied to the harness' skills folder and carries a `.hph-install` marker. Re-running replaces our own copies and removes
those this version no longer has; a directory without the marker is never touched; uninstall removes only marked directories. The skills for developing
hph itself (`.agents/skills/` of the repository) are never installed. Standard library only.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

MARKER = ".hph-install"
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".git")


@dataclass(frozen=True)
class Agent:
    label: str
    user: str                      # global skills directory ("~" expanded)
    project: str                   # project-relative skills directory
    commands: tuple[str, ...] = ()  # executables whose presence means "installed"
    home_dirs: tuple[str, ...] = ()  # directories whose presence means "installed"


AGENTS: dict[str, Agent] = {
    "claude": Agent("Claude Code", "~/.claude/skills", ".claude/skills", ("claude",), ("~/.claude",)),
    "codex": Agent("Codex", "~/.agents/skills", ".agents/skills", ("codex",), ("~/.codex",)),
    "omp": Agent("oh-my-pi (omp)", "~/.omp/agent/skills", ".omp/skills", ("omp",), ("~/.omp",)),
    "hermes": Agent("Hermes Agent", "~/.hermes/skills", ".hermes/skills", ("hermes",), ("~/.hermes",)),
    "opencode": Agent("OpenCode", "~/.config/opencode/skills", ".opencode/skills", ("opencode",), ("~/.config/opencode", "~/.opencode")),
    "devin": Agent("Devin for Terminal", "~/.config/devin/skills", ".devin/skills", ("devin",), ("~/.config/devin",)),
    "gemini-cli": Agent("Gemini CLI", "~/.gemini/skills", ".agents/skills", ("gemini",), ("~/.gemini",)),
    "cursor": Agent("Cursor", "~/.cursor/skills", ".agents/skills", ("cursor-agent", "cursor"), ("~/.cursor",)),
    "github-copilot": Agent("GitHub Copilot", "~/.copilot/skills", ".agents/skills", ("copilot",), ("~/.copilot",)),
    "windsurf": Agent("Windsurf", "~/.codeium/windsurf/skills", ".windsurf/skills", ("windsurf",), ("~/.codeium/windsurf",)),
    "goose": Agent("Goose", "~/.config/goose/skills", ".goose/skills", ("goose",), ("~/.config/goose",)),
    "amp": Agent("Amp", "~/.config/agents/skills", ".agents/skills", ("amp",), ("~/.config/amp",)),
    "kilo": Agent("Kilo Code", "~/.kilo/skills", ".agents/skills", ("kilo",), ("~/.kilo",)),
    "qwen-code": Agent("Qwen Code", "~/.qwen/skills", ".qwen/skills", ("qwen",), ("~/.qwen",)),
    "pi": Agent("Pi", "~/.agents/skills", ".agents/skills", (), ("~/.pi",)),
    "universal": Agent("Universal (.agents: Amp, Cline, Warp, Zed, Pi, ...)", "~/.agents/skills", ".agents/skills"),
}


def expand(path: str) -> Path:
    return Path.home() / path[2:] if path.startswith("~/") else Path(path)


def skills_source() -> Path:
    """`skills/` of the package when it is installed, else of the checkout it runs from."""
    package = Path(__file__).resolve().parent
    packaged = package / "skills"
    return packaged if packaged.is_dir() else package.parents[1] / "skills"


def skill_names() -> list[str]:
    return sorted(p.parent.name for p in skills_source().glob("*/SKILL.md"))


def detected(agent: Agent) -> bool:
    return any(shutil.which(c) for c in agent.commands) or any(expand(d).exists() for d in agent.home_dirs)


def _ours(folder: Path) -> bool:
    return folder.is_dir() and not folder.is_symlink() and (folder / MARKER).exists() and folder.name.startswith("hph")


def _targets(agent_arg: str | None, everything: bool) -> list[str]:
    if agent_arg:
        names = [a.strip() for a in agent_arg.split(",") if a.strip()]
        unknown = [n for n in names if n not in AGENTS]
        if unknown:
            sys.exit(f"hph: unknown harness(es): {', '.join(unknown)} (known: {', '.join(AGENTS)})")
        return names
    if everything:
        return list(AGENTS)
    return [n for n, a in AGENTS.items() if n != "universal" and detected(a)]


def _skills_dir(agent: Agent, scope: str) -> Path:
    return expand(agent.user) if scope == "user" else Path.cwd() / agent.project


def install(agent_arg: str | None, everything: bool, scope: str, dry_run: bool) -> int:
    names = skill_names()
    if not names:
        print(f"hph: no skills found under {skills_source()}", file=sys.stderr)
        return 1
    targets = _targets(agent_arg, everything)
    if not targets:
        print("hph: no agent harness detected; pass --agent claude,codex,... or --all")
        return 0
    done: set[Path] = set()
    for key in targets:
        agent = AGENTS[key]
        dest_root = _skills_dir(agent, scope)
        if dest_root in done:
            print(f"  {agent.label:<28} same folder as another harness ({dest_root})")
            continue
        done.add(dest_root)
        if dest_root.resolve() == (skills_source().parent / ".agents" / "skills").resolve():
            print(f"  {agent.label:<28} skip {dest_root}: the skills for developing hph are there; use --scope user, or another folder")
            continue
        installed = skipped = 0
        for old in sorted(dest_root.iterdir()) if dest_root.is_dir() else []:
            if old.name not in names and _ours(old):
                if not dry_run:
                    shutil.rmtree(old)
                print(f"  {agent.label:<28} removed {old}: no longer part of hph" + ("  [dry run]" if dry_run else ""))
        for name in names:
            dest = dest_root / name
            if dest.exists() and not (dest / MARKER).exists():
                print(f"  {agent.label:<28} skip {dest}: not installed by hph")
                skipped += 1
                continue
            if not dry_run:
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(skills_source() / name, dest, ignore=IGNORED)
                (dest / MARKER).write_text("installed by `hph install`\n", encoding="utf-8")
            installed += 1
        print(f"  {agent.label:<28} {installed} skill(s) -> {dest_root}" + (f" ({skipped} skipped)" if skipped else "") + ("  [dry run]" if dry_run else ""))
    return 0


def uninstall(agent_arg: str | None, yes: bool, dry_run: bool) -> int:
    if not yes and not dry_run:
        print("hph uninstall removes the hph skills from every harness; re-run with --yes (or --dry-run to preview)")
        return 1
    removed = 0
    seen: set[Path] = set()
    for key in _targets(agent_arg, True):
        agent = AGENTS[key]
        for scope in ("user", "project"):
            root = _skills_dir(agent, scope)
            if root in seen or not root.is_dir():
                continue
            seen.add(root)
            for d in sorted(root.iterdir()):
                if _ours(d):
                    if not dry_run:
                        shutil.rmtree(d)
                    removed += 1
                    print(f"  removed {d}" + ("  [dry run]" if dry_run else ""))
    print(f">>> {removed} skill folder(s) removed")
    return 0
