from __future__ import annotations

import asyncio
import hmac
import inspect
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel

from drevel.agents.review_analyst import ReviewAnalystAgent
from drevel.contracts.reviews import ReviewItem
from drevel.core.settings_store import (
    SettingsStore,
    run_google_calendar_oauth,
    save_google_credentials_json,
)
from drevel.data.product_reviews import ProductReviewSearchConnector
from drevel.interfaces.web.ui_template import HTML_SHELL
from drevel.orchestrator import OrchestratorTurnResult, SuiteOrchestrator


@dataclass
class WebUiConfig:
    """Konfigurácia oddeleného lokálneho webového UI (voliteľný extra balík)."""

    title: str = "DreVel — Dream traVel (Local UI)"
    host: str = "127.0.0.1"
    port: int = 8765


_ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", "testserver"})


def _extract_host_only(host_header: str) -> str:
    raw = host_header.strip().lower()
    if raw.startswith("["):
        end = raw.find("]")
        return raw[: end + 1] if end != -1 else raw
    return raw.split(":", 1)[0]


class TurnPayload(BaseModel):
    thread_id: str
    message: str
    eta_minutes: int | None = None
    language: str = "sk"


class ApprovalPayload(BaseModel):
    thread_id: str
    approval_id: str
    approved: bool
    approval_token: str | None = None


class ResetPayload(BaseModel):
    thread_id: str


class CalendarConfirmPayload(BaseModel):
    thread_id: str
    calendar_request: dict[str, Any]


class BookFreeWindowPayload(BaseModel):
    thread_id: str
    start_date: date
    end_date: date


class StandaloneReviewsPayload(BaseModel):
    target_name: str
    reviews: list[dict[str, Any]]
    language: str = "sk"


class ProductReviewSearchPayload(BaseModel):
    query_or_url: str
    manual_reviews: list[str] = []
    language: str = "sk"


class LodgingSelectPayload(BaseModel):
    thread_id: str
    option_id: str


class SettingsSavePayload(BaseModel):
    llm: dict[str, Any] | None = None
    calendar: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    ui: dict[str, Any] | None = None
    secrets: dict[str, str | None] | None = None


class ServiceTestPayload(BaseModel):
    service: str
    api_key: str | None = None
    base_url: str | None = None


class GoogleCredentialsPayload(BaseModel):
    credentials_json: str


def create_web_app(
    orchestrator: SuiteOrchestrator,
    *,
    review_analyst: ReviewAnalystAgent | None = None,
    product_review_search: ProductReviewSearchConnector | None = None,
    config: WebUiConfig | None = None,
    settings_store: SettingsStore | None = None,
    bundle_factory: Callable[[], Any] | None = None,
) -> Any:
    """Vytvorí ľahkú lokálnu FastAPI aplikáciu volajúcu výhradne SuiteOrchestrator.

    Jadro `drevel` nevyžaduje FastAPI; inštaluje sa len ako voliteľný extra `[web]`.
    """
    try:
        import fastapi
        from fastapi import FastAPI
        from fastapi.responses import HTMLResponse
    except ImportError as exc:
        raise RuntimeError(
            "Webové UI vyžaduje voliteľný balík 'fastapi'. "
            "Nainštalujte ho cez: pip install -e '.[web]'"
        ) from exc

    http_exception_cls = getattr(fastapi, "HTTPException", None)
    cfg = config or WebUiConfig()
    app = FastAPI(title=cfg.title)
    csrf_token = secrets.token_urlsafe(32)

    # Bezpečnostný middleware pre reálny FastAPI server (ochrana proti DNS rebindingu a cross-site CSRF)
    if hasattr(app, "middleware"):
        from fastapi.responses import JSONResponse

        @app.middleware("http")
        async def drevel_security_middleware(request: Any, call_next: Any) -> Any:
            host_hdr = request.headers.get("host", "")
            if host_hdr and _extract_host_only(host_hdr) not in _ALLOWED_LOCAL_HOSTS:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Forbidden Host header (local-only server)."},
                )

            if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
                if sec_fetch == "cross-site":
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Cross-site POST request blocked."},
                    )
                origin = (request.headers.get("origin") or "").strip()
                if origin:
                    origin_host = (urlparse(origin).hostname or "").lower()
                    if origin_host not in {"127.0.0.1", "localhost", "::1", "testserver"}:
                        return JSONResponse(
                            status_code=403,
                            content={"detail": "Cross-origin POST request blocked."},
                        )
                    sent_csrf = request.headers.get("x-drevel-csrf") or ""
                    if not hmac.compare_digest(sent_csrf, csrf_token):
                        return JSONResponse(
                            status_code=403,
                            content={"detail": "Invalid or missing X-DreVel-CSRF token."},
                        )

            response = await call_next(request)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self'; base-uri 'self'; frame-ancestors 'none';"
            )
            return response

    # Držíme aktívny orchestrátor a analytika v mutovateľnom kontajneri pre hot-reload po uložení nastavení.
    runtime: dict[str, Any] = {
        "orchestrator": orchestrator,
        "review_analyst": review_analyst,
        "product_review_search": product_review_search,
        "bundle": None,
    }
    store = settings_store or SettingsStore()

    def _raise_bad_request(msg: str) -> dict[str, Any]:
        if http_exception_cls is not None:
            raise http_exception_cls(status_code=400, detail=msg)
        return {"error": msg}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        eff_cfg = store.load_config()
        return (
            HTML_SHELL.replace("__DREVEL_CSRF_TOKEN__", csrf_token)
            .replace("__DREVEL_REPO_URL__", eff_cfg.ui.repo_url)
        )

    def _accepts_kw(fn: Any, kw: str) -> bool:
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        return kw in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )

    @app.post("/api/turn")
    async def post_turn(payload: TurnPayload) -> dict[str, Any]:
        orch: SuiteOrchestrator = runtime["orchestrator"]
        lang = getattr(payload, "language", "sk") or "sk"
        if _accepts_kw(orch.handle_message, "language"):
            result: OrchestratorTurnResult = await orch.handle_message(
                payload.thread_id,
                payload.message,
                eta_minutes=payload.eta_minutes,
                language=lang,
            )
        else:
            result = await orch.handle_message(
                payload.thread_id,
                payload.message,
                eta_minutes=payload.eta_minutes,
            )
        return result.model_dump(mode="json")

    @app.post("/api/reset")
    async def post_reset(payload: ResetPayload) -> dict[str, Any]:
        orch: SuiteOrchestrator = runtime["orchestrator"]
        reset_fn = getattr(orch, "reset_thread", None)
        if callable(reset_fn):
            reset_fn(payload.thread_id)
        return {"ok": True, "thread_id": payload.thread_id}

    @app.post("/api/approval")
    async def post_approval(payload: ApprovalPayload) -> dict[str, Any]:
        orch: SuiteOrchestrator = runtime["orchestrator"]
        try:
            approval_token = getattr(payload, "approval_token", None)
            if approval_token is not None:
                result: OrchestratorTurnResult = await orch.resume_approval(
                    payload.thread_id,
                    payload.approval_id,
                    payload.approved,
                    approval_token=approval_token,
                )
            else:
                result = await orch.resume_approval(
                    payload.thread_id,
                    payload.approval_id,
                    payload.approved,
                )
        except ValueError as exc:
            return _raise_bad_request(str(exc))
        return result.model_dump(mode="json")

    @app.post("/api/calendar/confirm")
    async def post_calendar_confirm(payload: CalendarConfirmPayload) -> dict[str, Any]:
        orch: SuiteOrchestrator = runtime["orchestrator"]
        confirm_fn = getattr(orch, "confirm_new_calendar_event", None)
        if not callable(confirm_fn):
            return _raise_bad_request("Zápis novej udalosti do kalendára nie je podporovaný.")
        try:
            result: OrchestratorTurnResult = await confirm_fn(
                payload.thread_id,
                payload.calendar_request,
            )
        except Exception as exc:
            return _raise_bad_request(str(exc))
        return result.model_dump(mode="json")

    @app.post("/api/calendar/book-window")
    async def post_calendar_book_window(payload: BookFreeWindowPayload) -> dict[str, Any]:
        orch: SuiteOrchestrator = runtime["orchestrator"]
        book_fn = getattr(orch, "book_free_window", None)
        if not callable(book_fn):
            return _raise_bad_request("Priamy zápis voľného termínu do kalendára nie je podporovaný.")
        try:
            result: OrchestratorTurnResult = await book_fn(
                payload.thread_id,
                payload.start_date,
                payload.end_date,
            )
        except Exception as exc:
            return _raise_bad_request(str(exc))
        return result.model_dump(mode="json")

    @app.post("/api/lodging/select")
    async def post_lodging_select(payload: LodgingSelectPayload) -> dict[str, Any]:
        orch: SuiteOrchestrator = runtime["orchestrator"]
        select_fn = getattr(orch, "select_lodging_option", None)
        if not callable(select_fn):
            return _raise_bad_request("Výber ubytovania nie je podporovaný.")
        try:
            result: OrchestratorTurnResult = await select_fn(
                payload.thread_id,
                payload.option_id,
            )
        except ValueError as exc:
            return _raise_bad_request(str(exc))
        return result.model_dump(mode="json")

    @app.post("/api/reviews/search")
    async def post_product_reviews_search(payload: ProductReviewSearchPayload) -> dict[str, Any]:
        searcher: ProductReviewSearchConnector | None = runtime.get("product_review_search")
        if searcher is None:
            analyst: ReviewAnalystAgent | None = runtime["review_analyst"]
            if analyst is None:
                return _raise_bad_request("ReviewAnalystAgent nie je nakonfigurovaný.")
            cfg_eff = store.load_config()
            searcher = ProductReviewSearchConnector(
                review_analyst=analyst,
                gemini_model=(
                    cfg_eff.llm.model
                    if cfg_eff.llm.provider == "gemini"
                    else "gemini-flash-latest"
                ),
                serpapi_api_key_env=cfg_eff.search.serpapi_api_key_env,
                serpapi_base_url=cfg_eff.search.serpapi_base_url,
            )
            runtime["product_review_search"] = searcher
        try:
            res = await searcher.search_and_analyze(
                payload.query_or_url,
                manual_reviews=payload.manual_reviews,
                language=payload.language,
            )
        except ValueError as exc:
            return _raise_bad_request(str(exc))
        return res.model_dump(mode="json")

    @app.post("/api/reviews/standalone")
    async def post_standalone_reviews(payload: StandaloneReviewsPayload) -> dict[str, Any]:
        analyst: ReviewAnalystAgent | None = runtime["review_analyst"]
        if analyst is None:
            return {"error": "ReviewAnalystAgent nie je nakonfigurovaný."}
        items = [
            r
            if isinstance(r, ReviewItem)
            else ReviewItem.model_validate({"source": r.get("source") or "web", **r})
            for r in payload.reviews
        ]
        lang = getattr(payload, "language", "sk") or "sk"
        if _accepts_kw(analyst.analyze, "language"):
            report = await analyst.analyze(payload.target_name, items, language=lang)
        else:
            report = await analyst.analyze(payload.target_name, items)
        return report.model_dump(mode="json")

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        """Vráti aktuálne nastavenia s maskovanými API kľúčmi (nikdy plné tajné hodnoty)."""
        return store.get_redacted_state()

    @app.post("/api/settings")
    async def post_settings(payload: SettingsSavePayload) -> dict[str, Any]:
        config_updates: dict[str, Any] = {}
        if payload.llm is not None:
            config_updates["llm"] = payload.llm
        if payload.calendar is not None:
            config_updates["calendar"] = payload.calendar
        if payload.budget is not None:
            config_updates["budget"] = payload.budget
        if payload.ui is not None:
            config_updates["ui"] = payload.ui

        try:
            store.save_settings(
                config_updates=config_updates or None,
                secret_updates=payload.secrets or None,
            )
        except Exception as exc:
            return _raise_bad_request(str(exc))

        if bundle_factory is not None:
            old_bundle = runtime.get("bundle")
            new_bundle = bundle_factory()
            runtime["orchestrator"] = new_bundle.orchestrator
            runtime["review_analyst"] = new_bundle.review_analyst
            runtime["product_review_search"] = getattr(new_bundle, "product_review_search", None)
            runtime["bundle"] = new_bundle
            if old_bundle is not None:
                try:
                    prs = getattr(old_bundle, "product_review_search", None)
                    if prs is not None:
                        await prs.aclose()
                    await old_bundle.travel_search.aclose()
                    await old_bundle.llm_router.aclose()
                except Exception:
                    pass

        return store.get_redacted_state()

    @app.post("/api/settings/test")
    async def post_settings_test(payload: ServiceTestPayload) -> dict[str, Any]:
        res = await store.check_service(
            payload.service,
            api_key=payload.api_key,
            base_url=payload.base_url,
        )
        return res.model_dump(mode="json")

    @app.post("/api/settings/doctor")
    async def post_settings_doctor() -> dict[str, Any]:
        checks = await store.run_doctor()
        return {"checks": [c.model_dump(mode="json") for c in checks]}

    @app.post("/api/settings/google-credentials")
    def post_google_credentials(payload: GoogleCredentialsPayload) -> dict[str, Any]:
        creds_path, _ = store.google_oauth_paths(for_write=True)
        try:
            dest = save_google_credentials_json(
                creds_path,
                payload.credentials_json,
            )
        except ValueError as exc:
            return _raise_bad_request(str(exc))
        return {
            "ok": True,
            "message": f"Credentials uložené do {dest.as_posix()}.",
        }

    @app.post("/api/settings/google-oauth")
    async def post_google_oauth() -> dict[str, Any]:
        cfg_eff = store.load_config()
        creds_path, token_path = store.google_oauth_paths(for_write=True)
        res = await asyncio.to_thread(
            run_google_calendar_oauth,
            creds_path,
            token_path,
            cfg_eff.calendar.calendar_id,
        )
        return res.model_dump(mode="json")

    return app


def run_web_server(
    orchestrator: SuiteOrchestrator,
    *,
    review_analyst: ReviewAnalystAgent | None = None,
    product_review_search: ProductReviewSearchConnector | None = None,
    config: WebUiConfig | None = None,
    settings_store: SettingsStore | None = None,
    bundle_factory: Callable[[], Any] | None = None,
) -> None:
    """Voliteľný spúšťač pre lokálny Web UI server (viazaný na 127.0.0.1)."""
    try:
        import uvicorn
    except ImportError as exc:
        raise RuntimeError(
            "Spustenie webového servera vyžaduje balík 'uvicorn'. "
            "Nainštalujte ho cez: pip install -e '.[web]'"
        ) from exc

    cfg = config or WebUiConfig()
    app = create_web_app(
        orchestrator,
        review_analyst=review_analyst,
        product_review_search=product_review_search,
        config=cfg,
        settings_store=settings_store,
        bundle_factory=bundle_factory,
    )
    uvicorn.run(app, host=cfg.host, port=cfg.port)
