"""The package `dth` in the environment that runs a study: `make dth`, which is also the last step of `make install`.

`dth` is a tool with an environment of its own, and a study needs `import dth` in the one of hph. When there is a `dth` command, the package comes from the
place that command was installed from, so that both are one version; else from the source archive of dth. `hph doctor` looks at the result with `state()`.
Standard library only.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from . import config

ARCHIVE = "https://github.com/lazyquant-org/dth/archive/refs/heads/main.tar.gz"
PAGE = "https://github.com/lazyquant-org/dth/blob/main/INSTALL.md"
CHECKOUT = Path(__file__).resolve().parents[2]
REPAIR = f"make -C {shlex.quote(str(CHECKOUT))} dth"
PROBE_TIMEOUT = 120

# Runs in the environment that is looked at. `dth` loads its parts on first use, so only `dth.load` shows whether its libraries are there.
PROBE = """
import hashlib, json, sys
from importlib import metadata
said = {"version": None, "origin": None, "files": None, "error": None}
try:
    package = metadata.distribution("dth")
    lines = sorted(x for x in (package.read_text("RECORD") or "").splitlines() if x.startswith("dth/") and "__pycache__" not in x)
    said.update(version=package.version, origin=json.loads(package.read_text("direct_url.json") or "null"),
                files=hashlib.sha256("\\n".join(lines).encode()).hexdigest() if lines else None)
except metadata.PackageNotFoundError:
    pass
if "load" in sys.argv:
    try:
        import dth
        dth.load
    except Exception as exc:
        said["error"] = f"{type(exc).__name__}: {exc}"
print(json.dumps(said))
"""


def _probe(python: str, *options: str, load: bool = False) -> dict | None:
    """What this Python says about its `dth`; None when it does not answer. It starts in its own folder: a folder `dth` beside the caller is no package."""
    try:
        done = subprocess.run([python, *options, "-c", PROBE, *(["load"] if load else [])], cwd=os.path.dirname(python) or None, capture_output=True, text=True,
                              timeout=PROBE_TIMEOUT, stdin=subprocess.DEVNULL)
        return json.loads(done.stdout.splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def study_python() -> str:
    """The Python a new study runs with: HPH_PYTHON, else the environment of the checkout."""
    places = (config.pipeline_python(), str(config.repo_root() / ".venv" / "bin" / "python"), str(CHECKOUT / ".venv" / "bin" / "python"))
    return next((p for p in places if p and os.access(p, os.X_OK)), sys.executable)


# ------------------------------------------------------------------------------------------------ the command dth
def _command(but: str) -> str | None:
    """The `dth` (older: `dh`) of this computer, as `datasets.dth_executable` chooses it, but never the one that lies in the folder `but`."""
    for name in ("DTH_BIN", "DH_BIN"):
        explicit = os.environ.get(name, "").strip()
        if explicit:
            return explicit if os.access(explicit, os.X_OK) else None
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p and os.path.realpath(p) != os.path.realpath(but))
    return shutil.which("dth", path=path) or shutil.which("dh", path=path)


def _python_of(command: str) -> str | None:
    """The Python of an installed command: it lies beside the command, or stands in its first line."""
    beside = os.path.join(os.path.dirname(os.path.realpath(command)), "python")
    if os.access(beside, os.X_OK):
        return beside
    try:
        with open(command, "rb") as f:
            first = f.readline(4096).decode(errors="replace").strip()
    except OSError:
        return None
    python = first[2:].strip() if first.startswith("#!") else ""
    return python if os.path.basename(python).startswith("python") and os.access(python, os.X_OK) else None


def of_command(study: str) -> dict | None:
    """The `dth` behind the command, as `_probe` gives it. None: there is no command, or it is not from the package dth (an installation with the older name)."""
    command = _command(os.path.dirname(study))
    python = _python_of(command) if command else None
    said = _probe(python, "-I") if python else None
    return said if said and said["version"] else None


# ------------------------------------------------------------------------------------------------ where a package came from
def _folder(origin: dict | None) -> str | None:
    """The folder of a package that was installed from one."""
    return url2pathname(urlsplit(origin["url"]).path) if origin and "dir_info" in origin else None


def _runs_from_folder(origin: dict | None) -> bool:
    return bool(_folder(origin) and origin["dir_info"].get("editable"))


def requirement(origin: dict | None) -> list[str]:
    """The arguments of `uv pip install` for the place that `direct_url.json` of a package names (PEP 610). An index, which it does not name, gives the archive."""
    if not origin:
        return [ARCHIVE]
    folder, inside = _folder(origin), f"#subdirectory={origin['subdirectory']}" if origin.get("subdirectory") else ""
    if folder:
        return ["--editable", folder] if _runs_from_folder(origin) else [folder]
    if "vcs_info" in origin:
        return [f"dth @ {origin['vcs_info']['vcs']}+{origin['url']}@{origin['vcs_info']['commit_id']}{inside}"]
    return [f"dth @ {origin['url']}{inside}"]


def shown(origin: dict | None) -> str:
    """The place for a person, without a name or a token that stands in an address."""
    if not origin:
        return "an index"
    parts = urlsplit(origin["url"])
    return _folder(origin) or parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()


def same(one: dict, other: dict) -> bool:
    """Is it the same code? Two that run from one folder are; else the checksums of the installed files say it."""
    if _runs_from_folder(one["origin"]) and _runs_from_folder(other["origin"]):
        return os.path.realpath(_folder(one["origin"])) == os.path.realpath(_folder(other["origin"]))
    return one["files"] is not None and one["files"] == other["files"]


# ------------------------------------------------------------------------------------------------ look, and install
def state() -> dict:
    """Can a study `import dth`, and is it the version of the command? `same` is None when there is nothing to compare."""
    python = study_python()
    said = _probe(python, load=True) or {"version": None, "origin": None, "files": None, "error": "this Python does not start"}
    command = of_command(python) if said["version"] else None
    return {"python": python, "version": said["version"], "error": said["error"], "same": same(said, command) if command else None,
            "command_version": command and command["version"], "repair": REPAIR}


def _limits() -> str:
    """What hph itself asks of the libraries that both use."""
    try:
        return "\n".join(r for r in metadata.requires("hypo-harness") or [] if "extra ==" not in r) + "\n"
    except metadata.PackageNotFoundError:
        return ""


def install(python: str = sys.executable) -> int:
    """Puts dth into the environment of `python`, always anew: the place may have a newer version with other libraries. Run again, it does the same."""
    command = of_command(python)
    wanted = requirement(command and command["origin"])
    where = shown(command["origin"]) if command and command["origin"] else ARCHIVE
    print(f">>> dth for studies, from {where}" + ("" if command else " (there is no dth command on this computer)"), flush=True)
    with tempfile.NamedTemporaryFile("w", suffix=".txt") as limits:
        limits.write(_limits())
        limits.flush()
        try:
            code = subprocess.run([os.environ.get("UV") or "uv", "pip", "install", "--python", python, "--reinstall-package", "dth", "--constraint", limits.name,
                                   *wanted], stdin=subprocess.DEVNULL).returncode
        except OSError as exc:
            print(f"hph: uv does not start: {exc}", file=sys.stderr)
            return 1
    said = _probe(python, load=True) if code == 0 else None
    if not said or said["error"]:
        print(f"hph: a study cannot read data yet: {said['error'] if said else 'dth was not installed, see above'}. The rest of hph works. "
              f"When the cause is gone, run: {REPAIR}", file=sys.stderr)
        return 1
    print(f">>> a study can `import dth` ({said['version']})")
    if command and not same(said, command):
        print(f"note: the command dth ({command['version']}) is of another day than this package. Upgrade it as {PAGE} says, then run `make dth` again.")
    return 0


if __name__ == "__main__":
    sys.exit(install())
