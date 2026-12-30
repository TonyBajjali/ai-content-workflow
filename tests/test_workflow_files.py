"""The n8n files may contain only known step types and local addresses, and no credentials."""
import json
import re
from pathlib import Path

import pytest

FOLDER = Path(__file__).parent.parent / "workflows"
FILES = sorted(FOLDER.glob("*.json"))
ALLOWED_NODES = {f"n8n-nodes-base.{n}" for n in (
    "webhook", "respondToWebhook", "httpRequest", "switch", "wait", "set", "noOp", "stickyNote", "errorTrigger")}
ALLOWED_KEYS = {"id", "name", "nodes", "connections", "settings", "active"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_both_workflows_are_present():
    assert [f.name for f in FILES] == ["content-workflow.json", "report-errors.json"]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_only_safe_steps_and_local_addresses(path):
    workflow = load(path)
    assert set(workflow) <= ALLOWED_KEYS  # No saved test data, owners or instance details
    for node in workflow["nodes"]:
        assert node["type"] in ALLOWED_NODES, node["name"]
        assert "credentials" not in node
        if node["type"].endswith("httpRequest"):
            assert re.match(r"=?http://service:8001/", node["parameters"]["url"]), node["name"]
            assert node["parameters"].get("authentication") is None
    addresses = set(re.findall(r"https?://[^/\"\s]+", path.read_text(encoding="utf-8")))
    assert addresses == {"http://service:8001"}
    assert not re.search(r"(?i)password|secret|api.?key|token|bearer|[\w.]+@[\w-]+\.\w+", path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_step_is_connected(path):
    workflow = load(path)
    names = [n["name"] for n in workflow["nodes"]]
    assert len(names) == len(set(names))
    connections = workflow["connections"]
    targets = {t["node"] for c in connections.values() for output in c["main"] for t in output}
    assert targets | set(connections) <= set(names)
    for node in workflow["nodes"]:
        kind = node["type"].split(".")[1]
        if kind in ("webhook", "errorTrigger", "stickyNote"):
            continue
        assert node["name"] in targets, node["name"]
        if kind == "switch":  # Every possible answer leads somewhere
            outputs = connections[node["name"]]["main"]
            assert len(outputs) == len(node["parameters"]["rules"]["values"]) and all(outputs)


def test_switches_know_every_answer_of_the_service():
    nodes = {n["name"]: n for n in load(FILES[0])["nodes"]}
    source = (FOLDER.parent / "service/app/store.py").read_text(encoding="utf-8")
    answers = set(re.findall(r'"outcome": "(\w+)"', source)) - {"waiting"}
    known = {v["outputKey"] for n in nodes.values() if n["type"].endswith("switch") and n["name"] != "Decision"
             for v in n["parameters"]["rules"]["values"]}
    assert answers == known
    decision = {v["outputKey"] for v in nodes["Decision"]["parameters"]["rules"]["values"]}
    assert decision == {"approve", "revise", "edit", "reject", "none"}


def test_health_check_asks_for_the_webhook_of_the_content_workflow():
    path = re.search(r'"/webhook/([\w-]+)"', (FOLDER / "ready.js").read_text(encoding="utf-8"))[1]
    assert path in {n["parameters"].get("path") for n in load(FILES[0])["nodes"] if n["type"].endswith(".webhook")}


def test_third_party_notices_name_every_package():
    root = FOLDER.parent
    packages = re.findall(r"^(\S+)==", (root / "service/requirements.txt").read_text(encoding="utf-8"), re.M)
    table = (root / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8").split("| Package | License |")[1]
    assert sorted(re.findall(r"^\| ([\w-]+) \| \S+ \|$", table, re.M)) == sorted(packages)


def test_start_script_publishes_both_workflows():
    script = (FOLDER / "start.sh").read_text(encoding="utf-8")
    assert set(re.findall(r"publish:workflow --id=(\w+)", script)) == {load(f)["id"] for f in FILES}
    assert load(FILES[0])["settings"]["errorWorkflow"] == load(FILES[1])["id"]
