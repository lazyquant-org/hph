"""Who can reach the dashboard: `hph web` as a process, and the port that Docker publishes. This computer only, unless HPH_HOST opens it.
And the link to the dashboard of dth that it shows.

127.0.0.2 stands for "another address of the computer": Linux answers on all of 127.0.0.0/8, so a server on every address answers there and one on 127.0.0.1 does not.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from hph_process import hph
from hypo_harness import webstack

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
# listens as the server of the Docker image does: on HOSTNAME and PORT
SERVER = "require('http').createServer((q, r) => r.end('dashboard')).listen(+process.env.PORT, process.env.HOSTNAME);"


def _answers(address, port):
    with socket.socket() as sock:
        sock.settimeout(2)
        return sock.connect_ex((address, port)) == 0


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="127.0.0.2 is an address of the computer on Linux only")
@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run a server")
@pytest.mark.parametrize("setting, option, elsewhere", [
    (None, (), False),
    ("0.0.0.0", (), True),
    (None, ("--host", "0.0.0.0"), True),
    ("0.0.0.0", ("--host", "127.0.0.1"), False),
])
def test_hph_web_answers_on_other_addresses_only_when_it_is_opened(tmp_path, setting, option, elsewhere):
    (tmp_path / "root" / "web").mkdir(parents=True)
    (tmp_path / "root" / "web" / "server.js").write_text(SERVER)
    port = _free_port()
    env = {"HPH_ROOT": tmp_path / "root", "HPH_PORT": port, **({"HPH_HOST": setting} if setting else {})}
    process = hph("web", *option, env=env, wait=False)
    try:
        until = time.monotonic() + 30
        while not _answers("127.0.0.1", port):
            assert process.poll() is None and time.monotonic() < until, "hph web did not start"
            time.sleep(0.05)
        assert _answers("127.0.0.2", port) is elsewhere
    finally:
        process.terminate()
        said = process.communicate(timeout=20)[0]
    assert ("no login" in said) is elsewhere


def _compose(tmp_path, *files, **settings):
    if not shutil.which("docker") or subprocess.run(["docker", "compose", "version"], capture_output=True).returncode:
        pytest.skip("docker compose is not on this computer")
    words = [w for f in files for w in ("-f", f)]
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), **settings}
    out = subprocess.run(["docker", "compose", "--env-file", os.devnull, *words, "config", "--format", "json"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)["services"]["hph-web"]


@pytest.mark.parametrize("settings, address, port", [
    ({}, "127.0.0.1", "9877"),
    ({"HPH_HOST": ""}, "127.0.0.1", "9877"),
    ({"HPH_HOST": "0.0.0.0", "HPH_PORT": "9000"}, "0.0.0.0", "9000"),
])
def test_docker_publishes_the_port_where_hph_host_says(tmp_path, settings, address, port):
    published, = _compose(tmp_path, "docker-compose.yml", **settings)["ports"]
    assert (published["host_ip"], published["published"], published["target"]) == (address, port, int(port))


def test_the_server_in_the_image_listens_on_every_address_of_the_container(tmp_path):
    """A published port reaches the container from outside of it, so HPH_HOST of the host must not get in."""
    image = open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
    assert re.search(r"\bHOSTNAME=0\.0\.0\.0\b", image) and re.search(r"\bHPH_HOST=0\.0\.0\.0\b", image)
    assert not {"HOSTNAME", "HPH_HOST"} & set(_compose(tmp_path, "docker-compose.yml", HPH_HOST="127.0.0.1")["environment"])


def test_behind_traefik_no_port_is_published(tmp_path):
    for settings in ({}, {"HPH_HOST": "0.0.0.0"}):
        service = _compose(tmp_path, "docker-compose.yml", "compose.traefik.yaml", **settings)
        assert not service.get("ports") and service["labels"]["traefik.http.services.hph.loadbalancer.server.port"] == "9877"


# ------------------------------------------------------------------------------------------------ the link to the dashboard of dth
LINK, TRAEFIK_LINK = "http://localhost:9876", "http://dth.equitysi.local"


@pytest.mark.parametrize("files, default", [(("docker-compose.yml",), LINK), (("docker-compose.yml", "compose.traefik.yaml"), TRAEFIK_LINK)])
def test_docker_gives_the_link_to_dth_that_works_there(tmp_path, files, default):
    for settings, url in [({}, default), ({"NEXT_PUBLIC_DTH_URL": ""}, default), ({"NEXT_PUBLIC_DH_URL": "http://older.example.test"}, "http://older.example.test"),
                          ({"NEXT_PUBLIC_DH_URL": "http://older.example.test", "NEXT_PUBLIC_DTH_URL": "http://dth.example.test"}, "http://dth.example.test")]:
        assert _compose(tmp_path, *files, **settings)["environment"]["NEXT_PUBLIC_DTH_URL"] == url


def test_a_copied_env_example_keeps_the_default_of_both_compose_files():
    text = open(os.path.join(ROOT, ".env.example"), encoding="utf-8").read()
    assert not re.search(r"^NEXT_PUBLIC_DTH_URL=", text, re.M) and f"# NEXT_PUBLIC_DTH_URL={LINK}\n" in text


def _status(port, alive):
    """What GET /api/status answers, as soon as the dashboard does."""
    until = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=30) as answer:
                return json.load(answer)
        except OSError:
            assert alive() and time.monotonic() < until, "the dashboard did not answer"
            time.sleep(0.1)


@pytest.fixture
def built_dashboard(tmp_path):
    """The built dashboard of this checkout, laid out as in the Docker image: `hph web` starts it and builds nothing."""
    web = os.path.join(ROOT, "web")
    server = os.path.join(web, ".next", "standalone", "server.js")
    if shutil.which("node") is None or not os.path.exists(server) or os.stat(server).st_mtime < webstack._newest(os.path.join(web, "src"), ()):
        pytest.skip("the dashboard is not built from these sources: cd web && npm ci && npm run build")
    (tmp_path / "root").mkdir()
    (tmp_path / "root" / "web").symlink_to(os.path.dirname(server))
    return tmp_path / "root"


@pytest.mark.parametrize("setting, url", [({}, LINK), ({"NEXT_PUBLIC_DTH_URL": "http://dth.example.test"}, "http://dth.example.test")])
def test_the_status_route_of_hph_web_gives_the_link_to_dth(built_dashboard, setting, url):
    port = _free_port()
    path = os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"]      # the routes run the `hph` of this environment
    process = hph("web", env={"HPH_ROOT": built_dashboard, "HPH_PORT": port, "PATH": path, **setting}, wait=False)
    try:
        assert _status(port, lambda: process.poll() is None)["dth_url"] == url
    finally:
        process.terminate()
        process.communicate(timeout=20)


@pytest.mark.skipif(not os.environ.get("HPH_TEST_IMAGE"), reason="HPH_TEST_IMAGE names no image of this checkout (docker build -t <name> .)")
@pytest.mark.parametrize("setting, url", [((), LINK), (("-e", "NEXT_PUBLIC_DTH_URL=http://dth.example.test"), "http://dth.example.test")])
def test_the_status_route_of_the_container_gives_the_link_to_dth(setting, url):
    """The setting wins in an image that is already built: nothing of it is fixed at build time."""
    def docker(*words):
        return subprocess.run(["docker", *words], capture_output=True, text=True, timeout=60, check=True).stdout.strip()

    box = docker("run", "--rm", "-d", "-p", "127.0.0.1::9877", *setting, os.environ["HPH_TEST_IMAGE"])
    try:
        port = docker("port", box, "9877").rsplit(":", 1)[1]
        assert _status(port, lambda: docker("inspect", "-f", "{{.State.Running}}", box) == "true")["dth_url"] == url
    finally:
        docker("rm", "-f", box)


def test_the_scripts_of_the_web_app_listen_on_this_computer_only():
    scripts = json.load(open(os.path.join(ROOT, "web", "package.json"), encoding="utf-8"))["scripts"]
    assert all("-H 127.0.0.1" in scripts[name] for name in ("dev", "start"))
