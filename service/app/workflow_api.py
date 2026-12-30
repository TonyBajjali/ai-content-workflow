"""
The API that the n8n workflow calls. It listens on its own port, which the gateway does not forward,
so only containers in the internal network can reach it.
"""
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import mock_ai, packages
from .store import Refused, Store


class NewRun(BaseModel):
    execution_id: str
    brief: Any = None


class AIResult(BaseModel):
    status_code: int
    body: Any = None


class Execution(BaseModel):
    execution_id: str


class ReviewRequest(Execution):
    resume_url: str


class Failure(Execution):
    message: str = ""


def create(store: Store, package_dir):
    app = FastAPI(title="Workflow API", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(Refused)
    def refused(request: Request, error: Refused):
        return JSONResponse({"error": str(error)}, status_code=409)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/runs")
    def register(body: NewRun):
        return store.register(body.brief, body.execution_id)

    @app.post("/runs/{run_id}/prompt")
    def prompt(run_id: str):
        return store.prepare_prompt(run_id)

    @app.post("/mock-ai/generate")
    def generate(request: dict):
        status, body = mock_ai.generate(request)
        return JSONResponse(body, status_code=status)

    @app.post("/runs/{run_id}/ai-result")
    def ai_result(run_id: str, body: AIResult):
        return store.save_ai_result(run_id, body.status_code, body.body)

    @app.post("/runs/{run_id}/quality-check")
    def quality_check(run_id: str, body: Execution):
        return store.check_quality(run_id, body.execution_id)

    @app.post("/runs/{run_id}/review-request")
    def review_request(run_id: str, body: ReviewRequest):
        return store.request_review(run_id, body.execution_id, body.resume_url)

    @app.get("/executions/{execution_id}/decision")
    def decision(execution_id: str):
        return store.pending_action(execution_id)

    @app.post("/runs/{run_id}/package")
    def package(run_id: str):
        return store.package(run_id, lambda *parts: packages.build(package_dir, *parts))

    @app.post("/failures")
    def failure(body: Failure):
        store.workflow_failed(body.execution_id, body.message)
        return {"status": "recorded"}

    return app
