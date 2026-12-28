"""`hph` as a process of its own, as a user runs it. The one difference: the embeddings are the invented ones of conftest, so no model is loaded.

    python tests/hph_process.py <arguments of hph>
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def hph(*argv, env=None, cwd=None, timeout=120, wait=True, **kw):
    """Runs it with the environment of the test (its own home) plus `env`."""
    cmd = [sys.executable, os.path.abspath(__file__), *map(str, argv)]
    full = {**os.environ, **{k: str(v) for k, v in (env or {}).items()}}
    if not wait:
        return subprocess.Popen(cmd, env=full, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)
    return subprocess.run(cmd, env=full, cwd=cwd, capture_output=True, text=True, timeout=timeout, **kw)


def main():
    sys.path.insert(0, HERE)
    import conftest  # noqa: F401  (puts src/ on the path)
    from hypo_harness import cli, db

    db.get_embedding = db.get_query_embedding = conftest.fake_embedding
    db.get_model_id = lambda: "test:fake-16"
    sys.exit(cli.main(sys.argv[1:]))


if __name__ == "__main__":
    main()
