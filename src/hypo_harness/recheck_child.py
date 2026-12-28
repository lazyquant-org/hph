"""Runs one pipeline for `hph recheck`, in a process of its own: python recheck_child.py <spec.json>.

The spec names the script in the copy of the study, the package to use and where to write the answer. The interpreter may be another one than that of
`hph` (the one the study was saved with), so this file starts with nothing but the standard library and takes `hypo_harness` from where it lies itself.
"""

import json
import os
import signal
import sys
import threading
import traceback


def _end_with_parent():
    """The standard input is a pipe that the parent never writes to. When it closes, the parent is gone, and so is everything started here."""
    pipe = os.dup(0)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)

    def wait():
        while os.read(pipe, 1024):
            pass
        os.killpg(os.getpgid(0), signal.SIGKILL)

    threading.Thread(target=wait, daemon=True, name="hph-parent").start()


def _load(name, folder):
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, os.path.join(folder, "__init__.py"), submodule_search_locations=[folder])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)


def _guard(study):
    """REC-1: the files of the earlier result are not for this run. A pipeline with the full path of its own folder in its code stops here."""
    inside = study + os.sep

    def hook(event, args):
        if event == "open" and isinstance(args[0], str) and (args[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            names = [args[0]]
        elif event in ("os.rename", "os.remove", "os.mkdir", "os.rmdir", "shutil.rmtree", "shutil.move"):
            names = [a for a in args[:2] if isinstance(a, str)]
        else:
            return
        for name in names:
            if os.path.abspath(name).startswith(inside):
                raise PermissionError(f"the pipeline writes to the fixed path {name}: that is a file of the earlier result, which must stay. "
                                      "Let the pipeline find its folder from its own __file__")

    sys.addaudithook(hook)


def main(spec_path):
    with open(spec_path, encoding="utf-8") as f:
        spec = json.load(f)
    _end_with_parent()
    sys.path.pop(0)                                          # the folder of this file: its modules must not hide others
    _load("hypo_harness", spec["package"])
    import importlib.util

    if importlib.util.find_spec("hypoq") is None:            # the older name of the package, for the older studies
        for folder in (os.path.dirname(spec["package"]), os.path.dirname(os.path.dirname(spec["package"]))):
            if os.path.isfile(os.path.join(folder, "hypoq", "__init__.py")):
                _load("hypoq", os.path.join(folder, "hypoq"))
                break
    from hypo_harness import db, track
    from hypo_harness.schema import hypotheses, sessions

    db._try_embedding = lambda *a, **kw: None                # nobody searches in this database
    row = spec["hypothesis"]
    with db.writing() as conn:
        if row.get("session_id"):
            conn.execute(sessions.insert().values(session_id=row["session_id"], created_at=db.now(), agents="[]"))
        conn.execute(hypotheses.insert().values(**row, status="PENDING", created_at=db.now(), updated_at=db.now()))
    tracker = track.start(spec["study"], known=spec["known"])
    _guard(spec["original"])
    script = spec["script"]
    sys.argv = [script]
    sys.path.insert(0, os.path.dirname(script))
    failed = None
    try:
        import runpy

        runpy.run_path(script, run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (None, 0):
            failed = f"the pipeline ended with exit {exc.code}"
    except BaseException as exc:
        traceback.print_exc()
        failed = "".join(traceback.format_exception_only(type(exc), exc)).strip().splitlines()[0]
    track.stop()
    sys.stdout.flush()
    with db.reading() as conn:
        from hypo_harness.schema import experiments

        rows = db._rows(conn.execute(hypotheses.select()))
        runs = db._rows(conn.execute(experiments.select().order_by(experiments.c.id)))
    track.dump(tracker, spec["answer"], failed=failed, hypotheses=rows, experiments=runs)
    os._exit(1 if failed else 0)                             # threads that a library left behind do not hold us


if __name__ == "__main__":
    main(sys.argv[1])
