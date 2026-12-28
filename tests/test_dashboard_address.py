"""Who can reach the dashboard: `hph web` as a process, and the port that Docker publishes. This computer only, unless HPH_HOST opens it.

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

import pytest

from hph_process import hph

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


def test_the_scripts_of_the_web_app_listen_on_this_computer_only():
    scripts = json.load(open(os.path.join(ROOT, "web", "package.json"), encoding="utf-8"))["scripts"]
    assert all("-H 127.0.0.1" in scripts[name] for name in ("dev", "start"))
