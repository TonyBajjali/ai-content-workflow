"""The complete process, driven step by step without n8n."""
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.settings import MAX_AI_ATTEMPTS, MAX_QUALITY_RETRIES, MAX_REVISIONS, STALLED_SECONDS
from app.store import Refused, now
from driver import brief


def test_successful_run_makes_a_package(flow):
    assert flow.start(brief())["outcome"] == "accepted"
    assert flow.status == "awaiting_review"
    flow.decide("approve")
    flow.resume()
    assert flow.status == "completed"
    folder = flow.package_dir / flow.details["packages"][0]["folder"]
    assert {f.name for f in folder.iterdir()} == {"script.md", "subtitles.srt", "scenes.json", "preview.html", "manifest.json"}
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["content_sha256"] == flow.latest["sha256"] and manifest["ai"] == "mock"
    for name, digest in manifest["files"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest
    assert not list(flow.package_dir.glob(".building-*"))


def test_subtitles_are_continuous_and_cover_the_script(flow):
    from app import packages
    flow.start(brief())
    content = flow.latest["content"]
    blocks = packages.subtitles(content).strip().split("\n\n")
    times = [b.split("\n")[1].split(" --> ") for b in blocks]
    assert times[0][0] == "00:00:00,000"
    assert all(a[1] == b[0] for a, b in zip(times, times[1:]))
    text = " ".join(line for b in blocks for line in b.split("\n")[2:])
    assert text.split() == " ".join(p["text"] for p in content["paragraphs"]).split()


def test_invalid_brief_creates_no_run(flow, store):
    assert flow.start(brief(title=""))["outcome"] == "invalid"
    assert store.runs() == []


@pytest.mark.parametrize("mode, text", [("malformed_once", "not valid JSON"), ("unavailable_once", "error 503")])
def test_one_ai_failure_is_retried(flow, mode, text):
    flow.start(brief(test_mode=mode))
    assert flow.status == "awaiting_review" and flow.waits == 1
    assert text in flow.log()


def test_retries_are_limited(flow):
    flow.start(brief(test_mode="malformed_always"))
    assert flow.status == "failed" and flow.waits == MAX_AI_ATTEMPTS - 1
    assert "A person needs to look at it" in flow.log()
    with pytest.raises(Refused):
        flow.store.prepare_prompt(flow.run)
    with pytest.raises(Refused):
        flow.store.save_ai_result(flow.run, 200, {"text": "{}"})


def test_invented_fact_is_found_and_rewritten(flow):
    flow.start(brief(test_mode="invented_fact_once"))
    newest, oldest = flow.details["versions"]
    assert not oldest["passed"] and newest["passed"] and flow.status == "awaiting_review"


def test_content_that_keeps_failing_goes_to_a_person_who_cannot_approve_it(flow):
    flow.start(brief(test_mode="invented_fact_always"))
    assert len(flow.details["versions"]) == MAX_QUALITY_RETRIES + 1
    assert flow.status == "awaiting_review"
    with pytest.raises(Refused, match="quality"):
        flow.decide("approve")
    c = flow.latest["content"]
    flow.store.edit(flow.run, flow.latest["number"], c["title"],
                    [p["text"].replace(" Exactly 98765 people came to watch.", "") for p in c["paragraphs"]])
    flow.resume()
    flow.decide("approve")
    flow.resume()
    assert flow.status == "completed"


def test_rejection_ends_the_run_without_a_package(flow):
    flow.start(brief())
    flow.decide("reject", "Not our style")
    flow.resume()
    assert flow.status == "rejected" and not flow.package_dir.exists()
    with pytest.raises(Refused):
        flow.decide("approve")
    with pytest.raises(Refused):
        flow.package()


def test_revision_makes_a_new_version_that_follows_the_comment(flow):
    flow.start(brief())
    first = flow.latest
    flow.decide("revise", "Please make it shorter")
    flow.resume()
    second = flow.latest
    assert second["number"] == 2 and flow.status == "awaiting_review"
    length = lambda v: sum(len(p["text"]) for p in v["content"]["paragraphs"])
    assert length(second) < length(first)
    with pytest.raises(Refused, match="changed"):
        flow.decide("approve", version=first)


def test_revisions_need_a_comment_and_are_limited(flow):
    flow.start(brief())
    with pytest.raises(Refused, match="Describe"):
        flow.decide("revise", " ")
    for i in range(MAX_REVISIONS):
        flow.decide("revise", f"Another try please {i}")
        flow.resume()
    with pytest.raises(Refused, match="limit"):
        flow.decide("revise", "One more please")
    flow.decide("approve")


def test_failed_revision_returns_the_previous_version(flow, store):
    flow.start(brief())
    flow.decide("revise", "Something else please")
    for _ in range(MAX_AI_ATTEMPTS):
        store.prepare_prompt(flow.run)
        outcome = store.save_ai_result(flow.run, 200, {"text": "broken"})["outcome"]
    assert outcome == "review"
    flow.ask()
    assert flow.latest["number"] == 1 and flow.status == "awaiting_review"


def test_edit_between_approval_and_packaging_blocks_the_package(flow):
    flow.start(brief())
    flow.decide("approve")
    flow.edit()
    assert flow.package() == "outdated" and not flow.package_dir.exists()
    flow.check()
    assert flow.status == "awaiting_review"


def test_edit_after_completion_needs_a_new_approval(flow, store):
    flow.start(brief())
    flow.decide("approve")
    flow.resume()
    flow.edit()
    assert flow.details["packages"][0]["outdated"]
    assert [c["url"] for c in store.due_calls()][-1].endswith("/webhook/content-changed")
    assert flow.package() == "outdated"
    flow.execution = "second"
    flow.check()
    assert flow.status == "awaiting_review"
    flow.decide("approve")
    flow.resume()
    assert flow.status == "completed"
    assert [(p["version"], p["outdated"]) for p in flow.details["packages"]] == [(2, 0), (1, 1)]


def test_content_changed_directly_in_the_database_is_not_packaged(flow, store):
    flow.start(brief())
    flow.decide("approve")
    db = sqlite3.connect(store.path)
    db.execute("UPDATE versions SET content = replace(content, 'clock', 'cloak')")
    db.commit()
    db.close()
    assert flow.package() == "outdated" and not flow.package_dir.exists()


def test_edit_that_breaks_a_rule_goes_back_to_the_reviewer(flow):
    flow.start(brief())
    flow.edit(lambda t: t + " It cost 500 coins.")
    flow.resume()
    assert flow.status == "awaiting_review" and not flow.latest["passed"] and flow.latest["number"] == 2


def test_duplicates_are_not_processed_twice(flow, store):
    first = flow.start(brief())["run_id"]
    assert flow.start(brief()) == {"outcome": "duplicate", "run_id": first}
    assert flow.start(brief(title=" The CLOCK that ran backwards"))["outcome"] == "duplicate"
    assert len(store.runs()) == 1


def test_simultaneous_duplicates_make_one_run(store):
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda i: store.register(brief(), str(i))["outcome"], range(16)))
    assert sorted(set(results)) == ["accepted", "duplicate"] and results.count("accepted") == 1


@pytest.mark.parametrize("action", ["reject", "approve"])
def test_a_brief_can_be_sent_again_only_after_rejection(flow, action):
    flow.start(brief())
    flow.decide(action)
    flow.resume()
    assert flow.start(brief())["outcome"] == ("accepted" if action == "reject" else "duplicate")


def test_simultaneous_decisions_count_once(flow):
    flow.start(brief())
    version = flow.latest

    def attempt(action):
        try:
            flow.decide(action, version=version)
            return 1
        except Refused:
            return 0
    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(attempt, ["approve", "reject"] * 6)) == 1
    assert len(flow.details["decisions"]) == 1


def test_resuming_without_a_decision_changes_nothing(flow):
    flow.start(brief())
    flow.resume()
    assert flow.status == "awaiting_review" and flow.latest["number"] == 1
    with pytest.raises(Refused):
        flow.package()


def test_resume_address_must_belong_to_n8n(flow, store):
    flow.start(brief())
    for url in ("http://evil.example/webhook-waiting/1", "http://n8n:5678.evil.example/webhook-waiting/1", "file:///etc/passwd"):
        with pytest.raises(Refused):
            store.request_review(flow.run, "1", url)


def test_calls_to_n8n_are_repeated_until_they_arrive(flow, store):
    flow.start(brief())
    flow.decide("approve")
    call = store.due_calls()[0]
    store.call_finished(call, delivered=False)
    assert store.due_calls() == []  # Waits before the next try
    store.call_finished({**call, "attempts": 1}, delivered=True)
    assert flow.status == "approved"


def test_unreachable_n8n_is_reported_in_the_end(flow, store):
    flow.start(brief())
    flow.decide("approve")
    store.call_finished({**store.due_calls()[0], "attempts": 59}, delivered=False)
    assert flow.status == "failed"


def test_workflow_error_is_shown_on_the_run(flow, store):
    flow.start(brief())
    store.workflow_failed("1", "Something broke")
    assert flow.status == "failed" and "Something broke" in flow.log()
    store.workflow_failed("unknown", "No such run")


def test_state_survives_a_restart(flow, store, tmp_path):
    from app.store import Store
    flow.start(brief())
    code = store.code_path.read_text()
    again = Store(tmp_path / "data")
    assert again.details(flow.run)["run"]["status"] == "awaiting_review" and again.code_path.read_text() == code


def test_pages_can_be_read_while_a_change_is_being_saved(flow, store):
    flow.start(brief())
    with store.transaction() as db:  # Holds the write lock, as a slow disk would
        db.execute("UPDATE runs SET status_detail = 'x'")
        assert store.runs() and store.details(flow.run) and store.due_calls() == []


def test_repeated_registration_by_the_same_execution_is_not_a_duplicate(flow, store):
    first = flow.start(brief())
    assert store.register(brief(), flow.execution) == first
    assert store.register(brief(), "another")["outcome"] == "duplicate"
    assert len(store.runs()) == 1


@pytest.fixture
def make_old(store):
    def change(run):
        with store.transaction() as db:
            db.execute("UPDATE runs SET updated_at = ? WHERE id = ?", (now(STALLED_SECONDS + 5), run))
    return change


def test_run_without_progress_is_closed(store, make_old):
    run = store.register(brief(), "1")["run_id"]
    store.close_stalled()
    assert store.details(run)["run"]["status"] == "generating"
    make_old(run)
    store.close_stalled()
    assert store.details(run)["run"]["status"] == "failed"
    assert store.register(brief(), "2")["outcome"] == "accepted"  # The brief can be sent again


def test_waiting_for_people_or_for_n8n_is_not_a_stall(flow, store, make_old):
    flow.start(brief())
    make_old(flow.run)
    store.close_stalled()
    assert flow.status == "awaiting_review"
    flow.decide("approve")
    make_old(flow.run)
    store.close_stalled()  # The decision has not been delivered yet
    assert flow.status == "approved"
    store.call_finished(store.due_calls()[0], delivered=True)
    store.close_stalled()  # Delivered just now
    assert flow.status == "approved"


def test_late_delivery_problem_does_not_harm_a_run_that_continued(flow, store):
    flow.start(brief())
    flow.decide("revise", "Make it shorter")
    call = store.due_calls()[0]
    flow.resume()
    store.call_finished({**call, "attempts": 59}, delivered=False)
    assert flow.status == "awaiting_review"
