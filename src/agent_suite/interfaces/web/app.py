from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_suite.agents.review_analyst import ReviewAnalystAgent
from agent_suite.orchestrator import OrchestratorTurnResult, SuiteOrchestrator


@dataclass
class WebUiConfig:
    """Konfigurácia oddeleného lokálneho webového UI (voliteľný extra balík)."""

    title: str = "travel-privacy-agents (Local UI)"
    host: str = "127.0.0.1"
    port: int = 8765


HTML_SHELL = """<!doctype html>
<html lang="sk">
<head>
  <meta charset="utf-8" />
  <title>travel-privacy-agents</title>
  <script src="https://unpkg.com/htmx.org@1.9.12"></script>
</head>
<body>
  <h1>travel-privacy-agents – lokálne rozhranie</h1>
  <form hx-post="/api/turn" hx-target="#output" hx-swap="innerHTML">
    <input type="text" name="thread_id" value="default" required />
    <input type="text" name="message" placeholder="Napíšte požiadavku..." required />
    <button type="submit">Odoslať</button>
  </form>
  <div id="output"></div>
</body>
</html>
"""


def create_web_app(
    orchestrator: SuiteOrchestrator,
    *,
    review_analyst: ReviewAnalystAgent | None = None,
    config: WebUiConfig | None = None,
) -> Any:
    """Vytvorí ľahkú FastAPI aplikáciu volajúcu výhradne SuiteOrchestrator.

    Jadro `agent_suite` nevyžaduje FastAPI; inštaluje sa len ako voliteľný extra `[web]`.
    """
    try:
        from fastapi import FastAPI
        from fastapi.responses import HTMLResponse
        from pydantic import BaseModel
    except ImportError as exc:
        raise RuntimeError(
            "Webové UI vyžaduje voliteľný balík 'fastapi'. "
            "Nainštalujte ho cez: pip install -e '.[web]'"
        ) from exc

    cfg = config or WebUiConfig()
    app = FastAPI(title=cfg.title)

    class TurnPayload(BaseModel):
        thread_id: str
        message: str
        eta_minutes: int | None = None

    class ApprovalPayload(BaseModel):
        thread_id: str
        approval_id: str
        approved: bool

    class StandaloneReviewsPayload(BaseModel):
        target_name: str
        reviews: list[dict[str, Any]]

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return HTML_SHELL

    @app.post("/api/turn")
    def post_turn(payload: TurnPayload) -> dict[str, Any]:
        result: OrchestratorTurnResult = orchestrator.handle_message(
            payload.thread_id,
            payload.message,
            eta_minutes=payload.eta_minutes,
        )
        return result.model_dump(mode="json")

    @app.post("/api/approval")
    def post_approval(payload: ApprovalPayload) -> dict[str, Any]:
        result: OrchestratorTurnResult = orchestrator.resume_approval(
            payload.thread_id,
            payload.approval_id,
            payload.approved,
        )
        return result.model_dump(mode="json")

    @app.post("/api/reviews/standalone")
    def post_standalone_reviews(payload: StandaloneReviewsPayload) -> dict[str, Any]:
        if review_analyst is None:
            return {"error": "ReviewAnalystAgent nie je nakonfigurovaný."}
        report = review_analyst.analyze(payload.target_name, payload.reviews)
        return report.model_dump(mode="json")

    return app