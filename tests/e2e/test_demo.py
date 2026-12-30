"""
Starts the complete demo from nothing, in its own Compose project, and uses it over HTTP.

    python -m pytest tests/e2e

It needs Docker. Each run has its own name for the project and the image, so it does not touch a demo
that is already running. Everything it creates is removed afterwards.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

import httpx
import pytest

from app import web
from app.settings import MAX_AI_ATTEMPTS

pytestmark = pytest.mark.e2e
ROOT = Path(__file__).parents[2]
WEB, EDITOR = os.environ.get("E2E_WEB_PORT", "8089"), os.environ.get("E2E_EDITOR_PORT", "5689")
CONTAINERS = ("service", "n8n", "web", "editor")
PROJECT = f"acw-e2e-{uuid.uuid4().hex[:8]}"
IMAGE = f"{PROJECT}-service"


def docker(*args, check=True, timeout=600):
    result = subprocess.run(["docker", *args], cwd=ROOT, timeout=timeout, capture_output=True, text=True, encoding="utf-8",
                            env={**os.environ, "WEB_PORT": WEB, "EDITOR_PORT": EDITOR, "SERVICE_IMAGE": IMAGE})
    if check and result.returncode:
        raise RuntimeError(f"docker {' '.join(args[:8])} failed:\n{result.stderr[-4000:]}")
    return result.stdout.strip()


def compose(*args, **options):
    return docker("compose", "-f", "compose.yaml", "-p", PROJECT, "--profile", "editor", *args, **options)


@pytest.fixture(scope="session", autouse=True)
def demo():
    print(f"Compose project of this test run: {PROJECT}")
    try:
        try:
            compose("up", "-d", "--build", "--wait", "--wait-timeout", "900", timeout=1500)
        except Exception:  # Without this, nobody could see why the start failed
            print(compose("ps", "-a", check=False), compose("logs", "--timestamps", "--tail", "40", check=False), sep="\n")
            raise
        yield
    finally:
        compose("down", "-v")
        docker("image", "rm", IMAGE, check=False)


@pytest.fixture
def visitor():
    # The server closes a connection that is idle for 5 seconds. A request at that moment would be lost,
    # so every request uses a new connection.
    with httpx.Client(base_url=f"http://127.0.0.1:{WEB}", timeout=60, limits=httpx.Limits(max_keepalive_connections=0)) as client:
        yield client


@pytest.fixture
def reviewer(visitor):
    code = compose("exec", "-T", "service", "python", "-m", "app.reviewer_code")
    assert visitor.post("/sign-in", data={"code": code}).status_code == 303
    return visitor


counter = iter(range(1, 1000))


def form(**changes):
    """A new brief each time, so that tests do not count as duplicates of each other."""
    b = {**web.SAMPLES[0], "title": f"The clock story, take {next(counter)}", **changes}
    return {**b, "facts": "\n".join(b["facts"]), "avoid": ", ".join(b["avoid"])}


def send(client, **changes):
    answer = client.post("/new", data=form(**changes))
    assert answer.status_code == 303, answer.text
    return answer.headers["location"]


def wait_for(client, url, *statuses, seconds=120):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        status = client.get(f"{url}/state").json()["state"].split()[0]
        if status in statuses:
            return client.get(url).text
        time.sleep(0.3)
    pytest.fail(f"Status is {status}, expected {statuses}")


def wait_until(condition, seconds=120):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "Nothing happened in time"
        time.sleep(0.3)


def hidden(page, name):
    return re.search(rf'name="{name}" value="([^"]+)"', page)[1]


def decide(client, url, action, comment=""):
    page = wait_for(client, url, "awaiting_review")
    return client.post(f"{url}/decision", data={"action": action, "comment": comment, **{
        n: hidden(page, n) for n in ("csrf", "version", "sha256")}}).status_code


def edit(client, url, extra):
    page = client.get(f"{url}/edit").text
    texts = re.findall(r'<textarea name="text"[^>]*>(.*?)</textarea>', page, re.S)
    return client.post(f"{url}/edit", data={"title": "A changed title", "text": [texts[0] + extra, *texts[1:]],
                                            "csrf": hidden(page, "csrf"), "version": hidden(page, "version")}).status_code


def database(code):
    """Runs a statement in the service container, to simulate damage."""
    return compose("exec", "-T", "service", "python", "-c", f"import sqlite3; db = sqlite3.connect('/data/workflow.db'); {code}; db.commit()")


def test_complete_run_and_package(reviewer):
    url = send(reviewer)
    assert decide(reviewer, url, "approve") == 303
    wait_for(reviewer, url, "completed")
    archive = zipfile.ZipFile(io.BytesIO(reviewer.get(f"{url}/package/1.zip").content))
    files = {name.split("/")[1]: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])
    assert set(files) == {"manifest.json", "script.md", "subtitles.srt", "scenes.json", "preview.html"}
    assert all(hashlib.sha256(files[n]).hexdigest() == h for n, h in manifest["files"].items())
    assert reviewer.get(f"{url}/package/1/preview").status_code == 200


def test_invalid_input(visitor):
    answer = visitor.post("/new", data=form(facts=["Too few facts here"]))
    assert answer.status_code == 422 and "facts" in answer.text


@pytest.mark.parametrize("mode, text", [
    ("malformed_once", "not valid JSON"), ("unavailable_once", "error 503"), ("invented_fact_once", "Not in the brief: 98765")])
def test_problems_that_are_repaired_automatically(visitor, mode, text):
    page = wait_for(visitor, send(visitor, test_mode=mode), "awaiting_review")
    assert text in page


def test_retries_run_out(visitor):
    page = wait_for(visitor, send(visitor, test_mode="malformed_always"), "failed")
    assert f"attempt {MAX_AI_ATTEMPTS} of {MAX_AI_ATTEMPTS}" in page and "Needs attention" in page


def test_rejection(reviewer):
    url = send(reviewer)
    assert decide(reviewer, url, "reject", "Not suitable") == 303
    page = wait_for(reviewer, url, "rejected")
    assert "Not suitable" in page and "Download ZIP" not in page


def test_revision_then_approval(reviewer):
    url = send(reviewer)
    assert decide(reviewer, url, "revise", "Make it shorter please") == 303
    page = wait_for(reviewer, url, "awaiting_review")
    assert "Version 2" in page
    assert decide(reviewer, url, "approve") == 303
    wait_for(reviewer, url, "completed")


def test_edit_while_waiting_and_after_approval(reviewer):
    url = send(reviewer)
    wait_for(reviewer, url, "awaiting_review")
    assert edit(reviewer, url, " Truly.") == 303
    assert "Version 2" in wait_for(reviewer, url, "awaiting_review")
    decide(reviewer, url, "approve")
    wait_for(reviewer, url, "completed")
    assert edit(reviewer, url, " Really.") == 303
    page = wait_for(reviewer, url, "awaiting_review")
    assert "Version 3" in page and "Outdated" in page
    assert reviewer.get(f"{url}/package/3.zip").status_code == 409
    decide(reviewer, url, "approve")
    wait_for(reviewer, url, "completed")
    assert reviewer.get(f"{url}/package/3.zip").status_code == 200


def test_duplicate(visitor):
    data = form()
    first, second = (visitor.post("/new", data=data).headers["location"] for _ in range(2))
    assert second == f"{first}?duplicate=1"


def test_unauthorized_approvals(visitor):
    url = send(visitor)
    wait_for(visitor, url, "awaiting_review")
    sha256 = database(f"print(db.execute(\"SELECT sha256 FROM versions WHERE run_id = '{url[6:]}'\").fetchone()[0])")
    data = {"action": "approve", "version": 1, "sha256": sha256, "csrf": "guess"}
    assert visitor.post(f"{url}/decision", data=data).status_code == 403
    assert visitor.post(f"{url}/decision", data=data, headers={"Origin": "https://evil.example"}).status_code == 403

    # Waking the paused workflow directly, past the service, does not approve anything either.
    find = f"\"SELECT resume_url FROM runs WHERE id = '{url[6:]}'\""
    resume = database(f"print(db.execute({find}).fetchone()[0])")
    database(f"db.execute(\"UPDATE runs SET updated_at = 'before' WHERE id = '{url[6:]}'\")")
    status = compose("exec", "-T", "service", "python", "-c",
                     f"import httpx; print(httpx.post({resume!r}, json={{'action': 'approve', 'approved': True}}, timeout=60).status_code)")
    assert status == "200"
    wait_until(lambda: "before" not in visitor.get(f"{url}/state").text)  # n8n woke up and asked for a review again
    page = wait_for(visitor, url, "awaiting_review")
    assert "Approved" not in page and "Package made" not in page


def test_decision_survives_an_n8n_restart(reviewer):
    url = send(reviewer)
    wait_for(reviewer, url, "awaiting_review")
    compose("stop", "n8n")
    assert reviewer.post("/new", data=form()).status_code == 503
    assert decide(reviewer, url, "approve") == 303
    compose("up", "-d", "--no-deps", "--no-recreate", "--wait", "--wait-timeout", "600", "n8n", timeout=700)
    wait_for(reviewer, url, "completed", seconds=240)


def test_a_workflow_error_is_reported(reviewer):
    url = send(reviewer)
    wait_for(reviewer, url, "awaiting_review")
    database(f"db.execute(\"UPDATE runs SET brief = json_set(brief, '$.tone', 'broken') WHERE id = '{url[6:]}'\")")
    assert edit(reviewer, url, " Truly.") == 303
    assert "The workflow stopped with an error" in wait_for(reviewer, url, "failed")


OUTSIDE = ["1.1.1.1:443", "8.8.8.8:53", "example.com:443", "host.docker.internal:80", "api.n8n.io:443"]
PROBE_PYTHON = """
import json, socket, sys
from concurrent.futures import ThreadPoolExecutor
def probe(target):
    host, port = target.rsplit(":", 1)
    try:
        socket.create_connection((host, int(port)), 5).close()
        return "connected"
    except OSError:
        return "blocked"
with ThreadPoolExecutor() as pool:
    print(json.dumps(dict(zip(sys.argv[1:], pool.map(probe, sys.argv[1:])))))
"""
PROBE_NODE = """
const net = require("net");
const probe = target => new Promise(done => {
  const [host, port] = target.split(":");
  const s = net.connect({host, port: Number(port)});
  const end = result => { s.destroy(); done([target, result]); };
  s.setTimeout(5000, () => end("blocked"));
  s.on("connect", () => end("connected"));
  s.on("error", () => end("blocked"));
});
Promise.all(process.argv.slice(1).map(probe)).then(r => { console.log(JSON.stringify(Object.fromEntries(r))); process.exit(); });
"""


@pytest.mark.parametrize("container", CONTAINERS)
def test_no_container_can_reach_the_outside(container):
    """The service address proves that the probe itself works."""
    probe = ["node", "-e", PROBE_NODE] if container == "n8n" else ["python", "-c", PROBE_PYTHON]
    result = json.loads(compose("exec", "-T", container, *probe, "service:8001", *OUTSIDE))
    assert result == {"service:8001": "connected", **dict.fromkeys(OUTSIDE, "blocked")}


def test_containers_are_restricted():
    for name in CONTAINERS:
        info = json.loads(docker("container", "inspect", compose("ps", "-q", name)))[0]
        host = info["HostConfig"]
        assert info["Config"]["User"] in ("app", "node") and not host["Privileged"]
        assert host["CapDrop"] == ["ALL"] and not host["CapAdd"] and "no-new-privileges:true" in host["SecurityOpt"]
        published = [b["HostIp"] for ports in (host["PortBindings"] or {}).values() for b in ports]
        assert set(published) == ({"127.0.0.1"} if name in ("web", "editor") else set())
        for mount in info["Mounts"]:
            assert mount["Type"] == "volume" or (mount["Destination"] == "/workflows" and not mount["RW"])


def test_the_image_has_exactly_the_listed_packages():
    code = "import importlib.metadata as m; print(*(f\"{d.metadata['Name']}=={d.version}\" for d in m.distributions()))"
    listed = re.findall(r"^\S+==\S+$", (ROOT / "service/requirements.txt").read_text(encoding="utf-8"), re.M)
    assert sorted(compose("exec", "-T", "service", "python", "-c", code).split()) == sorted(listed)
    assert compose("exec", "-T", "service", "find", "/usr", "-name", "pip", "-o", "-name", "pip-*") == ""  # Scanners do not see a packed copy


def test_the_workflow_api_is_not_reachable_from_this_computer(visitor):
    assert visitor.post("/mock-ai/generate", json={}).status_code == 404
    assert visitor.post("/runs/x/package", json={}).status_code == 404


def test_editor_is_available_when_asked_for():
    assert httpx.get(f"http://127.0.0.1:{EDITOR}/healthz").status_code == 200
