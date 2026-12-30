"""The web pages: send a brief, follow a run, review it and download the package."""
import hmac
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import content, packages
from .settings import ALLOWED_HOSTS, MAX_REVISIONS, N8N_URL
from .store import SESSION_SECONDS, Refused, Store

HERE = Path(__file__).parent
SAMPLES = json.loads((HERE / "samples.json").read_text(encoding="utf-8"))
COOKIE = "reviewer_session"
MAX_BODY = 64 * 1024
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; "
                               "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    # Not "no-referrer": browsers would then send "Origin: null" with every form, which is refused below.
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
}
STATUS = {
    "generating": "Generating", "checking": "Checking", "awaiting_review": "Waiting for review",
    "approved": "Approved, packaging", "completed": "Completed", "rejected": "Rejected", "failed": "Needs attention",
}
BUSY = ("generating", "checking", "approved")


def create(store: Store, package_dir: Path, n8n=None):
    app = FastAPI(title="AI Content Workflow", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.globals.update(STATUS=STATUS, BUSY=BUSY, content=content, MAX_REVISIONS=MAX_REVISIONS)
    templates.env.filters["when"] = lambda t: t[:16].replace("T", " ")
    n8n = n8n or httpx.Client(timeout=30, trust_env=False)

    def page(request, name, status=200, **values):
        session = store.session(request.cookies.get(COOKIE))
        return templates.TemplateResponse(request, name, {"session": session, **values}, status_code=status)

    def problem(request, message, status):
        return page(request, "message.html", status, message=message)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        # Unknown host names are refused, so a hostile website cannot reach the demo by DNS rebinding.
        if urlsplit(f"//{request.headers.get('host', '')}").hostname not in ALLOWED_HOSTS:
            return Response("Unknown host", 400)
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if (origin and urlsplit(origin).netloc != request.headers["host"]
                    or request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none")):
                return Response("Requests from other websites are not accepted", 403)
            length = request.headers.get("content-length", "")
            if not length.isdigit() or int(length) > MAX_BODY:
                return Response("Request is too large", 413)
        response = await call_next(request)
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    @app.exception_handler(Refused)
    def refused(request: Request, error: Refused):
        return problem(request, str(error), 404 if str(error) == "Unknown run" else 409)

    def reviewer(request, csrf):
        """Every decision needs a signed-in reviewer and the form token of that session."""
        session = store.session(request.cookies.get(COOKIE))
        return bool(session) and hmac.compare_digest(session["csrf"].encode(), csrf.encode())

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return page(request, "home.html", runs=store.runs())

    @app.get("/new", response_class=HTMLResponse)
    def new(request: Request, sample: int = 0):
        sample = sample if 0 <= sample < len(SAMPLES) else 0
        return page(request, "new.html", samples=SAMPLES, chosen=sample, brief=SAMPLES[sample], errors=[])

    @app.post("/new", response_class=HTMLResponse)
    def submit(request: Request, title: str = Form(""), audience: str = Form(""), tone: str = Form(""),
               target_seconds: str = Form(""), facts: str = Form(""), avoid: str = Form(""),
               test_mode: str = Form("none")):
        brief = {"title": title, "audience": audience, "tone": tone,
                 "target_seconds": int(target_seconds) if re.fullmatch(r"\d{1,4}", target_seconds) else 0,
                 "facts": [f.strip() for f in facts.splitlines() if f.strip()],
                 "avoid": [a.strip() for a in avoid.split(",") if a.strip()], "test_mode": test_mode}

        def again(errors, status):
            return page(request, "new.html", status, samples=SAMPLES, chosen=None, brief=brief, errors=errors)

        try:
            answer = n8n.post(f"{N8N_URL}/webhook/new-brief", json=brief)
            result = answer.json() if answer.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            result = {}
        if result.get("outcome") == "invalid":
            return again(result["errors"], 422)
        if result.get("outcome") == "duplicate":
            return RedirectResponse(f"/runs/{result['run_id']}?duplicate=1", 303)
        if result.get("outcome") == "accepted":
            return RedirectResponse(f"/runs/{result['run_id']}", 303)
        return again(["The workflow is not available. Wait until n8n has started and try again"], 503)

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def show(request: Request, run_id: str, duplicate: bool = False):
        return page(request, "run.html", duplicate=duplicate, **store.details(run_id))

    @app.get("/runs/{run_id}/state")
    def state(run_id: str):
        run = store.details(run_id)["run"]
        return JSONResponse({"state": f"{run['status']} {run['updated_at']}"})

    @app.post("/runs/{run_id}/decision")
    def decide(request: Request, run_id: str, action: str = Form(""), version: int = Form(0),
               sha256: str = Form(""), comment: str = Form(""), csrf: str = Form("")):
        if not reviewer(request, csrf):
            return problem(request, "Only a signed-in reviewer can do this", 403)
        store.decide(run_id, version, sha256, action, comment)
        return RedirectResponse(f"/runs/{run_id}", 303)

    @app.get("/runs/{run_id}/edit", response_class=HTMLResponse)
    def edit_form(request: Request, run_id: str):
        if not store.session(request.cookies.get(COOKIE)):
            return RedirectResponse("/sign-in", 303)
        return page(request, "edit.html", **store.details(run_id))

    @app.post("/runs/{run_id}/edit")
    def edit(request: Request, run_id: str, version: int = Form(0), title: str = Form(""),
             text: list[str] = Form([]), csrf: str = Form("")):
        if not reviewer(request, csrf):
            return problem(request, "Only a signed-in reviewer can do this", 403)
        store.edit(run_id, version, title, text)
        return RedirectResponse(f"/runs/{run_id}", 303)

    def folder(run_id, version):
        """Only folders recorded in the database are served, never a path from the request."""
        for p in store.details(run_id)["packages"]:
            if p["version"] == version:
                return package_dir / p["folder"]
        raise Refused("There is no package for this version")

    @app.get("/runs/{run_id}/package/{version}.zip")
    def download(run_id: str, version: int):
        path = folder(run_id, version)
        return Response(packages.as_zip(path), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{path.name}.zip"'})

    @app.get("/runs/{run_id}/package/{version}/preview")
    def preview(run_id: str, version: int):
        text = (folder(run_id, version) / "preview.html").read_text(encoding="utf-8")
        return HTMLResponse(text, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})

    @app.get("/sign-in", response_class=HTMLResponse)
    def sign_in_form(request: Request):
        return page(request, "sign_in.html", error="")

    @app.post("/sign-in", response_class=HTMLResponse)
    def sign_in(request: Request, code: str = Form("")):
        try:
            token = store.sign_in(code)
        except Refused as e:
            return page(request, "sign_in.html", 429, error=str(e))
        if not token:
            return page(request, "sign_in.html", 403, error="That code is not correct")
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="strict")
        return response

    @app.post("/sign-out")
    def sign_out(request: Request, csrf: str = Form("")):
        if reviewer(request, csrf):
            store.sign_out(request.cookies.get(COOKIE))
        response = RedirectResponse("/", 303)
        response.delete_cookie(COOKIE)
        return response

    return app
