"""The rules WEB-R1 and WEB-R2: under which names the dashboard answers, and to which pages. The requests go over HTTP to web/address.mjs in Node, before a
server that counts what reaches it. tests/test_dashboard_address.py asks the dashboard itself."""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest
from hypothesis import strategies as st

from logic.every import every

from hypo_harness import webstack

WEB = Path(__file__).resolve().parents[2] / "web"
RULES = WEB / "address.mjs"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is needed for the rules of the page server")
# stands for Next.js: it counts what reaches it, so an answer of the rules is told from an answer of the dashboard
PAGES_BEHIND = """import http from "node:http";
let reached = 0;
const server = http.createServer({ requireHostHeader: false }, (req, res) => { reached += 1; res.end(JSON.stringify({ reached })); });
server.on("upgrade", (req, socket) => { reached += 1; socket.end("HTTP/1.1 200 OK\\r\\nConnection: close\\r\\n\\r\\n" + JSON.stringify({ reached })); });
server.listen(0, "127.0.0.1", () => console.log(server.address().port));"""
NAME, SECOND, GIVEN = "hph.example.test", "second.example.test", "given.example.test"


def raw(port: int, target: str, headers: list[tuple[str, str]], method: str = "GET", body: bytes = b"") -> tuple[int, str]:
    """One request exactly as written: no header is added, and one can be there twice."""
    lines = [f"{method} {target} HTTP/1.1", *(f"{k}: {v}" for k, v in headers), "Connection: close"] + ([f"Content-Length: {len(body)}"] if body else [])
    with socket.create_connection(("127.0.0.1", port), timeout=20) as s:
        s.sendall("\r\n".join(lines).encode("latin-1") + b"\r\n\r\n" + body)
        answer = b""
        while part := s.recv(65536):
            answer += part
    head, _, text = answer.decode().partition("\r\n\r\n")
    return int(head.split()[1]), text


@contextlib.contextmanager
def page_server(**settings):
    """The port of a counting server that was started with web/address.mjs."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HPH_", "NODE_"))} | settings
    child = subprocess.Popen([NODE, "--import", RULES.as_uri(), "--input-type=module", "-e", PAGES_BEHIND], env=env, stdout=subprocess.PIPE, text=True)
    try:
        yield int(child.stdout.readline())
    finally:
        child.terminate()
        child.wait(10)


@pytest.fixture(scope="module")
def port():
    """A dashboard that was given the host `given.example.test` and two published names."""
    if NODE is None:
        pytest.skip("node is needed for the rules of the page server")
    with page_server(HPH_HOST=GIVEN, HPH_PUBLISHED_HOST=f"{NAME}, {SECOND.upper()}") as port:
        yield port


HOSTS = [  # the Host lines of one request: does a dashboard that was given these names answer?
    *(([h], True) for h in ("127.0.0.1:9877", "127.0.0.1", "localhost:9877", "LocalHost", "[::1]:9877", "[::1]", "10.1.2.3:9877", "192.168.1.20",
                            NAME, f"{NAME}:9877", "HPH.Example.Test", SECOND, f"{SECOND}:9877", f"{GIVEN}:9877")),
    *(([h], False) for h in ("", ":9877", "other.example", "other.example:9877", f"{NAME}.other.example", f"other.{NAME}", "localhost.other.example",
                             "127.0.0.1.other.example", "127.0.0.1@other.example", "other.example@127.0.0.1", "localhost:9877:1", "localhost:port", "::1", "[localhost]",
                             "[127.0.0.1]", "[::1", "[[::1]", "[127.0.0.1", "127.0.0.1]", "[::1].other.example", "999.1.1.1", "1.2.3", "2130706433", "localhost/",
                             "localhost, other.example", ",", f"{NAME},{SECOND}", f"{NAME}, {SECOND.upper()}")),
    ([], False), (["localhost", "localhost"], False), (["localhost", "other.example"], False), (["other.example", "localhost"], False), ([NAME, NAME], False)]
FROM = [  # Host, Origin, Sec-Fetch-Site: is this the dashboard itself, or no page at all?
    ("127.0.0.1:9877", None, None, True), ("127.0.0.1:9877", "http://127.0.0.1:9877", "same-origin", True), ("localhost:9877", "http://localhost:9877", "same-origin", True),
    ("[::1]:9877", "http://[::1]:9877", "same-origin", True), (NAME, f"https://{NAME}", "same-origin", True), ("10.1.2.3:9877", "http://10.1.2.3:9877", None, True),
    ("127.0.0.1:9877", None, "none", True), ("127.0.0.1:9877", "HTTP://127.0.0.1:9877", None, True),
    ("127.0.0.1:9877", "http://other.example", "cross-site", False), ("127.0.0.1:9877", "http://localhost:9877", "cross-site", False),
    ("localhost:9877", "http://localhost:3000", "same-site", False), ("127.0.0.1:9877", "null", None, False), ("127.0.0.1:9877", None, "cross-site", False),
    ("127.0.0.1:9877", None, "same-site", False), ("127.0.0.1:9877", "127.0.0.1:9877", None, False), ("127.0.0.1:9877", "", None, False),
    ("127.0.0.1:9877", "http://127.0.0.1", None, False), ("127.0.0.1:9877", "http://127.0.0.1:9877.other.example", None, False),
    ("127.0.0.1:9877", "http://other.example/127.0.0.1:9877", None, False), ("127.0.0.1:9877", None, "", False),
    ("127.0.0.1:9877", None, "same-origin, cross-site", False), (NAME, "http://localhost:9876", "cross-site", False)]
DATA = ["/api/status", "/api/hypotheses?limit=5", "/API/status", "//api/status", "/%61pi/status", "/x/../api/status", "/./api/status", "/\\api/status", "/api", "/api/healthz",
        "/api/pdf?path=researches/a/main.pdf", "/_next/data", "/__nextjs_font"]
OPEN = ["/", "/?q=1", "/studies", "/studies/12/", "/apiary"]


def answered(port: int, target: str, headers, method: str = "GET", body: bytes = b"") -> bool:
    """Did the request reach the dashboard? One that did not gets 403 and nothing else."""
    status, text = raw(port, target, headers, method, body)
    assert status in (200, 403) and (status == 200) == ("reached" in text), (target, headers, status, text)
    return status == 200


@pytest.mark.parametrize("lines, own", HOSTS, ids=repr)
def test_web_1_the_dashboard_answers_at_its_own_names(port, lines, own):
    hosts = [("Host", h) for h in lines]
    for target, (method, body) in itertools.product(("/api/status", "/api/pdf", "/", "/_next/static/a.js", "/nowhere"), (("GET", b""), ("POST", b"{}"))):
        assert answered(port, target, hosts, method, body) == own, (target, method)
    for method in ("HEAD", "PUT", "DELETE", "OPTIONS", "PATCH"):
        assert (raw(port, "/api/status", hosts, method)[0] == 200) == own, method


def test_web_1_a_target_is_a_path(port):
    for target in ("http://localhost/api/status", "http://other.example/api/status", "*"):
        assert not answered(port, target, [("Host", "localhost")]), target


def test_web_1_the_message_names_the_setting(port):
    status, text = raw(port, "/api/status", [("Host", "other.example")])
    assert status == 403 and "HPH_PUBLISHED_HOST" in json.loads(text)["error"]
    assert raw(port, "/", [("Host", "other.example")]) == (403, json.loads(text)["error"] + "\n")


@needs_node
@pytest.mark.parametrize("settings, names", [
    ({}, ()), ({"HPH_PUBLISHED_HOST": " "}, ()), ({"HPH_PUBLISHED_HOST": ","}, ()), ({"HPH_PUBLISHED_HOST": f" {NAME.upper()} "}, (NAME,)),
    ({"HPH_PUBLISHED_HOST": f"{NAME},{SECOND}"}, (NAME, SECOND)), ({"HPH_PUBLISHED_HOST": f",{SECOND} , "}, (SECOND,)), ({"HPH_HOST": GIVEN}, (GIVEN,)),
    ({"HPH_HOST": "0.0.0.0", "HPH_PUBLISHED_HOST": NAME}, (NAME,))])
def test_web_1_the_settings_give_the_names(settings, names):
    with page_server(**settings) as port:
        for asked in (NAME, SECOND, GIVEN, "localhost:1", "127.0.0.1:1", "", ","):
            assert answered(port, "/api/status", [("Host", asked)]) == (asked in (*names, "localhost:1", "127.0.0.1:1")), asked


def test_web_1_the_server_starts_with_the_rules(monkeypatch, tmp_path):
    """Each way to start the page server loads them first."""
    monkeypatch.setattr(webstack, "web_dir", lambda: tmp_path)
    monkeypatch.setattr(webstack.shutil, "which", lambda name: name)
    monkeypatch.setattr(webstack.subprocess, "run", lambda *a, **k: None)
    for name in ("package.json", "next.config.mjs"):
        (tmp_path / name).write_text("")
    rules = ["node", "--import", (tmp_path / "address.mjs").as_uri()]
    for dev in (False, True):
        command, _ = webstack._node_command("127.0.0.1", 9877, dev, lambda m: None)
        assert command[:3] == rules and command[4:] == ["dev" if dev else "start", "-H", "127.0.0.1", "-p", "9877"]
    (tmp_path / "server.js").write_text("")
    assert webstack._node_command("127.0.0.1", 9877, False, lambda m: None)[0] == [*rules, str(tmp_path / "server.js")]
    scripts = json.loads((WEB / "package.json").read_text())["scripts"]
    assert all(scripts[s].startswith("node --import ./address.mjs ") for s in ("dev", "start"))


@pytest.mark.parametrize("host, origin, site, own", FROM)
def test_web_2_data_goes_to_the_dashboard_itself_and_to_programs(port, host, origin, site, own):
    headers = [("Host", host)] + [(k, v) for k, v in (("Origin", origin), ("Sec-Fetch-Site", site)) if v is not None]
    for target, (method, body) in itertools.product(DATA, (("GET", b""), ("POST", b"{}"))):
        assert answered(port, target, headers, method, body) == own, (target, method)
    for target in OPEN:                                    # a link to a page opens it, from wherever it is
        assert answered(port, target, headers), target
        assert answered(port, target, headers, "POST", b"{}") == own, target
    lines = "\r\n".join(["GET / HTTP/1.1", *(f"{k}: {v}" for k, v in headers), "Upgrade: websocket", "Connection: Upgrade", "", ""])
    with socket.create_connection(("127.0.0.1", port), timeout=20) as s:
        s.sendall(lines.encode())
        assert s.recv(65536).split()[1] == (b"200" if own else b"403")


PLAIN = ("localhost", "127.0.0.1", "10.1.2.3", "[::1]", "[fe80::1]", NAME, SECOND, GIVEN)
label = st.sampled_from([*PLAIN, "::1", "other.example", "1.2.3", "01.2.3.4", "256.1.1.1", "[::g]", "[::1%25a]", "0x7f.1", ""])
odd = st.text("lochst.:[]@/0127 ,%_-", max_size=12)
a_host = st.tuples(st.one_of(label, odd, label.map(str.upper), st.tuples(label, st.sampled_from([".", ".x", "@", "x."])).map("".join)),
                   st.sampled_from(["", ":9877", ":", ":x", ":1:2", " "])).map("".join)
an_origin = st.one_of(st.none(), st.sampled_from(["null", "", "http://", "http://localhost:9876", "http://other.example"]),
                      a_host.map("http://{}".format), a_host.map("https://{}".format), a_host)
a_site = st.sampled_from([None, None, "same-origin", "none", "same-site", "cross-site", "", "SAME-ORIGIN"])
_an_address = re.compile(r"\[?[0-9a-f:.]*\]?(:[0-9]+)?")


def meant(hosts: list[str], origin: str | None, site: str | None) -> bool:
    """Both rules in other words than the code: every allowed Host is written out."""
    host = hosts[0].strip(" ").lower() if len(hosts) == 1 else ""
    if host not in {h + p for h in PLAIN for p in ("", ":9877")}:
        return False
    return (origin is None or origin.strip(" ").lower() in (f"http://{host}", f"https://{host}")) and (site is None or site.lower() in ("same-origin", "none"))


def test_web_1_2_any_request(port):
    @every(st.tuples(st.lists(a_host, max_size=2) | a_host.map(lambda h: [h]), an_origin, a_site, st.booleans()),
           (["localhost"], None, None, False), (["other.example"], None, None, False))
    def one(hosts, origin, site, same):
        if same and hosts:
            origin = f"http://{hosts[0]}"
        host = hosts[0].strip(" ").lower() if len(hosts) == 1 else ""
        if _an_address.fullmatch(host) and host and not host.startswith(("127.0.0.1", "10.1.2.3", "[::1]", "[fe80::1]")):
            return                                         # another address: the cases above say which of them are one
        headers = [("Host", h) for h in hosts] + [(k, v) for k, v in (("Origin", origin), ("Sec-Fetch-Site", site)) if v is not None]
        got = answered(port, "/api/status", headers)
        assert got == meant(hosts, origin, site), f"WEB-R1, WEB-R2: headers {headers}, expected {not got}, got {got}"

    one()
