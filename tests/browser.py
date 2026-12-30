"""A real browser for the tests of the dashboard: Chrome or Chromium of this computer, headless, with a profile of its own.

It is driven over a pair of pipes (`--remote-debugging-pipe`: JSON messages that end with a zero byte), so no package is needed and no port is opened.
It reaches 127.0.0.1 only: every other name is unknown to it.
"""
import json
import os
import select
import shutil
import subprocess
import sys
import time

# Chrome reads commands from file 3 and answers on file 4
LAUNCH = """import fcntl, os, sys
to, back = (fcntl.fcntl(int(n), fcntl.F_DUPFD, 10) for n in sys.argv[1:3])
os.dup2(to, 3), os.dup2(back, 4)
os.execv(sys.argv[3], sys.argv[3:])"""
NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome-headless-shell")


def find():
    """HPH_TEST_BROWSER (a path), else what is on PATH, else None."""
    return os.environ.get("HPH_TEST_BROWSER") or next(filter(None, map(shutil.which, NAMES)), None)


class Browser:
    """One page. `errors` holds what it wrote to the console as an error, and each exception that nobody caught."""

    def __init__(self, program, profile):
        for_browser, self._to = os.pipe()
        self._from, for_us = os.pipe()
        self._process = subprocess.Popen(
            [sys.executable, "-c", LAUNCH, str(for_browser), str(for_us), program, "--headless", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run",
             "--disable-background-networking", "--disable-component-update", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "--window-size=1280,900", f"--user-data-dir={profile}", "--remote-debugging-pipe", "about:blank"],
            pass_fds=(for_browser, for_us), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(for_browser)
        os.close(for_us)
        self._buffer, self._last, self._session, self.errors = b"", 0, None, []
        page = next(t for t in self._ask("Target.getTargets")["targetInfos"] if t["type"] == "page")
        self._session = self._ask("Target.attachToTarget", targetId=page["targetId"], flatten=True)["sessionId"]
        for domain in ("Page", "Runtime", "Log"):
            self._ask(f"{domain}.enable")

    def _read(self, timeout=30):
        while b"\0" not in self._buffer:
            assert select.select([self._from], [], [], timeout)[0], "the browser does not answer"
            new = os.read(self._from, 1 << 16)
            assert new, "the browser ended"
            self._buffer += new
        message, self._buffer = self._buffer.split(b"\0", 1)
        return json.loads(message)

    def _ask(self, method, **params):
        self._last += 1
        message = {"id": self._last, "method": method, "params": params, **({"sessionId": self._session} if self._session else {})}
        os.write(self._to, json.dumps(message).encode() + b"\0")
        while True:
            got = self._read()
            said = got.get("params", {})
            if got.get("method") == "Runtime.exceptionThrown":
                self.errors.append(said["exceptionDetails"].get("exception", {}).get("description") or said["exceptionDetails"]["text"])
            elif got.get("method") == "Runtime.consoleAPICalled" and said["type"] in ("error", "assert"):
                self.errors.append(" ".join(str(a.get("value", a.get("description"))) for a in said["args"]))
            elif got.get("method") == "Log.entryAdded" and said["entry"]["level"] == "error":
                self.errors.append(f"{said['entry']['text']} {said['entry'].get('url', '')}")
            if got.get("id") == self._last:
                assert "error" not in got, got
                return got["result"]

    def open(self, url):
        self._ask("Page.navigate", url=url)

    def js(self, expression):
        got = self._ask("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in got, got["exceptionDetails"]
        return got["result"].get("value")

    def wait(self, expression, timeout=30):
        """The value of the expression, as soon as it is a true one."""
        until = time.monotonic() + timeout
        while not (value := self.js(expression)):
            assert time.monotonic() < until, f"never true: {expression}\nerrors: {self.errors}\npage: {self.js('document.body.innerText')[-1500:]}"
            time.sleep(0.05)
        return value

    def click(self, element):
        """A press of the mouse in the middle of the element that this expression gives, after it is scrolled into view."""
        x, y = self.wait(f"(() => {{ const e = {element}; if (!e) return null; e.scrollIntoView({{ block: 'center' }}); const b = e.getBoundingClientRect();"
                         " return [b.x + Math.min(b.width, innerWidth) / 2, b.y + b.height / 2]; })()")
        for kind in ("mousePressed", "mouseReleased"):
            self._ask("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def close(self):
        self._process.terminate()
        self._process.wait(20)
        os.close(self._to)
        os.close(self._from)
