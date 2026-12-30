"""Follows the same steps as the n8n workflow, without n8n, so the rules can be tested quickly."""
import json
from pathlib import Path

from app import mock_ai, packages, web

RESUME = "http://n8n:5678/webhook-waiting/1"


def brief(**changes):
    return {**json.loads(json.dumps(web.SAMPLES[0])), **changes}


class Driver:
    def __init__(self, store, package_dir: Path):
        self.store, self.package_dir = store, package_dir
        self.executions = 0
        self.waits = 0

    def start(self, data):
        self.executions += 1
        self.execution = str(self.executions)
        result = self.store.register(data, self.execution)
        if result["outcome"] == "accepted":
            self.run = result["run_id"]
            self.write()
        return result

    def write(self):
        while True:
            request = self.store.prepare_prompt(self.run)["request"]
            status, body = mock_ai.generate(json.loads(json.dumps(request)))
            outcome = self.store.save_ai_result(self.run, status, body)["outcome"]
            self.waits += outcome == "retry"
            if outcome == "ready":
                return self.check()
            if outcome == "review":
                return self.ask()
            if outcome == "stopped":
                return None

    def check(self):
        if self.store.check_quality(self.run, self.execution)["outcome"] == "retry":
            return self.write()
        return self.ask()

    def ask(self):
        self.store.request_review(self.run, self.execution, RESUME)

    def resume(self):
        """What the workflow does after the wait."""
        action = self.store.pending_action(self.execution)["action"]
        if action == "approve":
            if self.package() == "outdated":
                self.check()
        elif action == "revise":
            self.write()
        elif action == "edit":
            self.check()
        elif action == "none":
            self.ask()

    def package(self):
        return self.store.package(self.run, lambda *a: packages.build(self.package_dir, *a))["outcome"]

    # Reading and reviewing
    @property
    def details(self):
        return self.store.details(self.run)

    @property
    def status(self):
        return self.details["run"]["status"]

    @property
    def latest(self):
        return self.details["versions"][0]

    def decide(self, action, comment="", version=None):
        v = version or self.latest
        self.store.decide(self.run, v["number"], v["sha256"], action, comment)

    def edit(self, change=lambda t: t + " Truly."):
        c = self.latest["content"]
        texts = [p["text"] for p in c["paragraphs"]]
        self.store.edit(self.run, self.latest["number"], c["title"], [change(texts[0]), *texts[1:]])

    def log(self):
        return "\n".join(e["text"] for e in self.details["events"])
