"""Pages, sign-in and unauthorized attempts, with n8n replaced by the test driver."""
import io
import re
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from app import web, workflow_api
from driver import brief


@pytest.fixture
def n8n(flow):
    """Answers the new-brief webhook the way the workflow does."""
    return httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=flow.start(__import__("json").loads(request.content)))))


@pytest.fixture
def client(store, flow, n8n):
    return TestClient(web.create(store, flow.package_dir, n8n), base_url="http://localhost", follow_redirects=False)


@pytest.fixture
def csrf(client, store):
    """Signs in as the reviewer."""
    assert client.post("/sign-in", data={"code": store.code_path.read_text()}).status_code == 303
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/").text)[1]


def form(**changes):
    b = brief(**changes)
    return {**b, "facts": "\n".join(b["facts"]), "avoid": ", ".join(b["avoid"])}


def decision(flow, action="approve", **changes):
    return {"action": action, "version": flow.latest["number"], "sha256": flow.latest["sha256"], "comment": "", **changes}


def test_send_review_and_download(client, flow, csrf):
    answer = client.post("/new", data=form())
    url = answer.headers["location"]
    assert answer.status_code == 303 and "Waiting for review" in client.get(url).text
    assert client.post(f"{url}/decision", data=decision(flow, csrf=csrf)).status_code == 303
    flow.resume()
    assert "Download ZIP" in client.get(url).text
    archive = zipfile.ZipFile(io.BytesIO(client.get(f"{url}/package/1.zip").content))
    assert len(archive.namelist()) == 5
    preview = client.get(f"{url}/package/1/preview")
    assert "sandbox" in preview.headers["content-security-policy"]


def test_invalid_brief_shows_the_reasons_and_keeps_the_input(client):
    answer = client.post("/new", data=form(title="Hi"))
    assert answer.status_code == 422 and "title:" in answer.text and "Orla Venn" in answer.text


def test_duplicate_leads_to_the_existing_run(client):
    first = client.post("/new", data=form()).headers["location"]
    second = client.post("/new", data=form()).headers["location"]
    assert second == f"{first}?duplicate=1" and "already sent" in client.get(second).text


def test_n8n_not_ready_gives_a_clear_message(store, flow):
    def down(request):
        raise httpx.ConnectError("refused")
    app = web.create(store, flow.package_dir, httpx.Client(transport=httpx.MockTransport(down)))
    answer = TestClient(app, base_url="http://localhost").post("/new", data=form())
    assert answer.status_code == 503 and "not available" in answer.text


@pytest.mark.parametrize("action", ["approve", "revise", "reject"])
def test_decisions_need_a_reviewer(client, flow, action):
    url = client.post("/new", data=form()).headers["location"]
    for cookies in ({}, {"reviewer_session": "guess"}):
        client.cookies.update(cookies)
        assert client.post(f"{url}/decision", data=decision(flow, action, csrf="x")).status_code == 403
        assert client.post(f"{url}/edit", data={"version": 1, "title": "Other title", "csrf": "x"}).status_code == 403
    assert flow.status == "awaiting_review" and flow.details["decisions"] == []
    assert "Approve version" not in client.get(url).text


def test_signed_in_reviewer_still_needs_the_form_token(client, flow, csrf):
    url = client.post("/new", data=form()).headers["location"]
    for token in ("", "wrong", csrf[:-1]):
        assert client.post(f"{url}/decision", data=decision(flow, csrf=token)).status_code == 403
    assert flow.status == "awaiting_review"


def test_other_websites_cannot_send_forms(client, flow, csrf):
    url = client.post("/new", data=form()).headers["location"]
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
        assert client.post(f"{url}/decision", data=decision(flow, csrf=csrf), headers=headers).status_code == 403
        assert client.post("/new", data=form(tone="neutral"), headers=headers).status_code == 403
    assert flow.status == "awaiting_review"


def test_unknown_host_names_are_refused(client):
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/", headers={"Host": "127.0.0.1:8088"}).status_code == 200


def test_stale_or_wrong_version_cannot_be_approved(client, flow, csrf):
    url = client.post("/new", data=form()).headers["location"]
    for changes in ({"sha256": "0" * 64}, {"version": 2}, {"action": "publish"}):
        assert client.post(f"{url}/decision", data=decision(flow, csrf=csrf) | changes).status_code == 409
    assert flow.status == "awaiting_review"


def test_edit_page_makes_a_new_version(client, flow, csrf):
    url = client.post("/new", data=form()).headers["location"]
    texts = [p["text"] for p in flow.latest["content"]["paragraphs"]]
    data = {"version": 1, "title": "A clock with a mind of its own", "text": texts, "csrf": csrf}
    assert "Save as version 2" in client.get(f"{url}/edit").text
    assert client.post(f"{url}/edit", data=data).status_code == 303
    assert flow.latest["number"] == 2 and flow.latest["source"] == "reviewer"
    assert client.post(f"{url}/edit", data=data).status_code == 409


def test_wrong_codes_are_limited(client, store):
    for _ in range(5):
        assert client.post("/sign-in", data={"code": "wrong"}).status_code == 403
    assert client.post("/sign-in", data={"code": store.code_path.read_text()}).status_code == 429


def test_session_cookie_and_sign_out(client, store, csrf):
    cookie = client.post("/sign-in", data={"code": store.code_path.read_text()}).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    csrf = re.search(r'name="csrf" value="([^"]+)"', client.get("/").text)[1]
    token = client.cookies["reviewer_session"]
    client.post("/sign-out", data={"csrf": csrf})
    assert store.session(token) is None


def test_text_is_escaped(client, flow):
    facts = brief()["facts"][:3] + ["The sign says <script>alert(1)</script> in chalk"]
    url = client.post("/new", data=form(facts=facts)).headers["location"]
    assert "<script>alert" not in client.get(url).text and "&lt;script&gt;alert" in client.get(url).text
    from app import packages
    assert "<script>" not in packages.preview(flow.latest["content"])


def test_security_headers_and_large_requests(client):
    answer = client.get("/")
    assert "default-src 'none'" in answer.headers["content-security-policy"]
    assert answer.headers["x-frame-options"] == "DENY"
    assert client.post("/new", data={"facts": "x" * 70_000}).status_code == 413


@pytest.mark.parametrize("path", ["/runs/unknown", "/runs/../../etc/passwd", "/runs/unknown/package/1.zip"])
def test_unknown_runs(client, path):
    assert client.get(path).status_code == 404


def test_workflow_api_is_not_part_of_the_public_pages(client):
    for path in ("/runs", "/mock-ai/generate", "/failures", "/runs/x/package", "/runs/x/quality-check"):
        assert client.post(path, json={}).status_code in (404, 405)


def test_workflow_api_refuses_steps_out_of_order(store, flow):
    api = TestClient(workflow_api.create(store, flow.package_dir))
    flow.start(brief())
    assert api.post(f"/runs/{flow.run}/package").status_code == 409
    assert api.post(f"/runs/{flow.run}/prompt").status_code == 409
    assert api.get("/executions/other/decision").status_code == 409
    assert api.get("/executions/1/decision").json()["action"] == "none"


def test_forms_work_with_the_headers_of_a_real_browser(client):
    page = client.get("/new")
    assert page.headers["referrer-policy"] == "same-origin"  # "no-referrer" would turn the Origin into "null"
    browser = {"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate"}
    assert client.post("/new", data=form(), headers=browser).status_code == 303


def test_failed_check_is_visible_and_blocks_approval(client, csrf):
    page = client.get(client.post("/new", data=form(test_mode="invented_fact_always")).headers["location"]).text
    assert '<li class="stopped">Quality checks</li>' in page and "it cannot be approved" in page
    assert re.search(r'value="approve" disabled', page)
