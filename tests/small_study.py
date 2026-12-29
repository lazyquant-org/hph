"""A small invented world for the tests of `hph recheck`: a repository with one study, a data lake, a stand-in for dth and one for Tectonic.

The stand-in answers what hph asks of dth: `dth dates --json` (the data date contract), `dth update TABLE ...` and the Python package with `load`.
New days wait in a file until `dth update` brings them into the lake.
"""
import json
import os
import stat
import subprocess
import sys
from datetime import date, timedelta

import polars as pl

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src")
TABLE = "invented_prices"

DTH = '''#!{python}
import json, os, sys
home = os.environ["DTH_HOME"]
register, waiting = os.path.join(home, "register.json"), os.path.join(home, "waiting.json")
with open(os.path.join(home, "calls.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
rows = json.load(open(register))
if sys.argv[1] == "dates":
    print(json.dumps(rows))
elif sys.argv[1] == "update":
    if os.path.exists(os.path.join(home, "refuse")):
        print("source answered 500"); sys.exit(1)
    new = json.load(open(waiting)) if os.path.exists(waiting) else {{}}
    for row in rows:
        if row["table"] in sys.argv[2:]:
            row["collected_at"] = "2027-01-11T06:00:00Z"
            days = new.pop(row["table"], None)
            if days:
                sys.path.insert(0, {tests!r})
                import small_study
                small_study.write_days(home, row["table"], days, add=True)
                row.update(data_to=days[-1][0], version=row["version"] + 1, rows=row["rows"] + len(days))
    json.dump(rows, open(register, "w")); json.dump(new, open(waiting, "w"))
else:
    sys.exit(2)
'''

DTH_PACKAGE = '''import os
import polars as pl

def _files(table):
    return [os.path.join(os.environ["DTH_HOME"], "data", "market", table, "market=us", "part.parquet")]

def scan(table, *, market=None):
    return pl.scan_parquet(_files(table))

def load(table, **kw):
    return scan(table, **kw).collect()
'''

TECTONIC = '''#!{python}
import os, sys
text = open("main.tex").read()
open("main.pdf", "w").write("%PDF- of " + text)
'''

PIPELINE = '''"""An invented study: is the mean of the invented numbers above zero?"""
import os
import sys
import time

import polars as pl

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
from hypo_harness.pipeline import finalize, period

LAKE = os.path.join(os.environ.get("DTH_HOME", ""), "data", "market")


def read():
    {read}


def run():
    started = time.time()
    df = read()
    {period}
    {extra}
    study = os.path.join(HERE, "..")
    os.makedirs(os.path.join(study, "figures"), exist_ok=True)
    open(os.path.join(study, "figures", "fig1.png"), "w").write(str(df.height))
    mean = float(df["value"].mean())
    decision = "ACCEPTED" if mean > 0 else "REJECTED"
    finalize(research_dir=os.path.abspath(study), started_at=started, title={title!r}, decision=decision, results={{"mean": mean, "days": df.height}},
             abstract={{"Finding": f"mean {{mean:.4f}}"}}, body="text", bib="", statement="s", null_hypothesis="the mean is not above 0", alt_hypothesis="the mean is above 0",
             domain="invented", datasets={datasets!r}, methodology="mean", metric_name="mean", metric_value=mean, p_value=0.5 if mean <= 0 else 0.01,
             summary_findings=f"mean {{mean:.4f}} over {{df.height}} days"{data_to})


if __name__ == "__main__":
    run()
'''

READ = {"dth": 'import dth\n    return dth.load("' + TABLE + '", market="us")',
        "lake_file": f'return pl.read_parquet(os.path.join(LAKE, "{TABLE}", "market=us", "part.parquet"))',
        "local_file": 'return pl.read_csv(os.path.join(PROJECT_ROOT, "mine", "numbers.csv"), try_parse_dates=True)'}
PERIOD = '''first, last = period()
    df = df.filter(pl.col("date") >= pl.lit(first).str.to_date()) if first else df
    df = df.filter(pl.col("date") <= pl.lit(last).str.to_date()) if last else df'''


def days(first, values):
    start = date.fromisoformat(first)
    return [((start + timedelta(days=i)).isoformat(), float(v)) for i, v in enumerate(values)]


def frame(rows):
    return pl.DataFrame({"date": [date.fromisoformat(d) for d, _ in rows], "value": [v for _, v in rows]}, schema={"date": pl.Date, "value": pl.Float64})


def write_days(home, table, rows, add=False):
    file = os.path.join(home, "data", "market", table, "market=us", "part.parquet")
    os.makedirs(os.path.dirname(file), exist_ok=True)
    new = frame(rows)
    (pl.concat([pl.read_parquet(file), new]) if add else new).write_parquet(file + ".new")
    os.replace(file + ".new", file)


class World:
    """`dsn`: the database of the tests, on either backend. All paths are below `base`."""

    title = "The invented numbers have a mean above zero"

    def __init__(self, base, dsn, way="dth", with_period=True):
        self.base, self.way = str(base), way
        self.root, self.home = os.path.join(self.base, "repo"), os.path.join(self.base, "lake")
        self.study = os.path.join(self.root, "researches", "res_900_invented")
        self.package = os.path.join(self.base, "packages")
        self.numbers = os.path.join(self.root, "mine", "numbers.csv")
        for folder in (os.path.join(self.study, "code"), self.home, os.path.join(self.package, "dth"), os.path.dirname(self.numbers)):
            os.makedirs(folder)
        self._program("dth-stand-in", DTH.format(python=sys.executable, tests=HERE))
        self._program("tectonic-stand-in", TECTONIC.format(python=sys.executable))
        with open(os.path.join(self.package, "dth", "__init__.py"), "w") as f:
            f.write(DTH_PACKAGE)
        with open(os.path.join(self.package, "fastembed.py"), "w") as f:
            f.write("raise ImportError('no embedding model in this test')\n")
        first = days("2027-01-01", [1, 2, 3])
        write_days(self.home, TABLE, first)
        self.register([{"table": TABLE, "market": "us", "data_to": "2027-01-03", "collected_at": "2027-01-04T06:00:00Z", "version": 4, "rows": 3, "source": "invented"}])
        self.write_numbers(first)
        self.write_pipeline(with_period=with_period)
        self.env = {**os.environ, "HPH_ROOT": self.root, "DTH_HOME": self.home, "DTH_BIN": os.path.join(self.base, "dth-stand-in"), "DATABASE_BACKEND": dsn.split(":")[0], "DATABASE_DSN": dsn, "HPH_NO_DAEMON": "1",
                    "TECTONIC_BIN": os.path.join(self.base, "tectonic-stand-in"), "PYTHONPATH": os.pathsep.join([self.package, SRC])}

    # ---------------------------------------------------------------- the files
    def _program(self, name, text):
        path = os.path.join(self.base, name)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def register(self, rows=None):
        path = os.path.join(self.home, "register.json")
        if rows is not None:
            json.dump(rows, open(path, "w"))
        return json.load(open(path))

    def write_numbers(self, rows):
        frame(rows).write_csv(self.numbers)

    def write_pipeline(self, read=None, with_period=True, extra="", datasets=None, data_to=None, title=None):
        given = {"dth": [TABLE], "lake_file": [os.path.join(self.home, "data", "market", TABLE, "market=us", "part.parquet")], "local_file": ["mine/numbers.csv"]}
        text = PIPELINE.format(read=read or READ[self.way], period=PERIOD if with_period else "", extra=extra, title=title or self.title,
                               datasets=datasets if datasets is not None else given[self.way], data_to=f", data_to={data_to!r}" if data_to else "")
        with open(os.path.join(self.study, "code", "run_pipeline.py"), "w") as f:
            f.write(text)

    def new_days(self, values, first="2027-01-04"):
        """They wait for `dth update`; in a local file their owner writes them."""
        rows = days(first, values)
        if self.way == "local_file":
            self.write_numbers(days("2027-01-01", [1, 2, 3]) + rows)
        else:
            json.dump({TABLE: rows}, open(os.path.join(self.home, "waiting.json"), "w"))

    def calls(self):
        path = os.path.join(self.home, "calls.log")
        return open(path).read().splitlines() if os.path.exists(path) else []

    def files(self, folder=None):
        """The content of every file of the study, or of one folder of it."""
        top, out = folder or self.study, {}
        for where, dirs, names in os.walk(top):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in names:
                path = os.path.join(where, name)
                out[os.path.relpath(path, top)] = open(path, "rb").read()
        return out

    # ---------------------------------------------------------------- the programs
    def save(self):
        """What an agent does at the end of a study: it runs the pipeline."""
        done = subprocess.run([sys.executable, os.path.join(self.study, "code", "run_pipeline.py")], env=self.env, cwd=self.root, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        return done

    def hph(self, *argv, wait=True, **kw):
        from hph_process import hph

        return hph(*argv, env=self.env, cwd=self.root, wait=wait, **kw)

    def ask(self, *argv, code=0):
        """An `hph` command with --json, as data."""
        done = self.hph(*argv, "--json")
        assert done.returncode == code, f"exit {done.returncode}\n{done.stdout}\n{done.stderr}"
        return json.loads(done.stdout)
