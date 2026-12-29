from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from rich.console import Console

from drevel.agents.calendar_guardian import ApprovalStore, CalendarGuardianAgent
from drevel.agents.review_analyst import ReviewAnalystAgent
from drevel.agents.travel_planner import TravelPlannerAgent
from drevel.contracts.reviews import ReviewItem
from drevel.core.llm_router import LLMResult
from drevel.core.settings_store import ServiceCheckResult, SettingsStore
from drevel.data import IcsCalendarStorage, OfflineAdvisoryConnector
from drevel.interfaces.tui.renderer import render_turn_result
from drevel.interfaces.web import create_web_app
from drevel.orchestrator import SuiteOrchestrator


class _NaturalReplyRouter:
    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.prompts: list[str] = []

    async def generate(self, prompt, schema=None, *, allow_fallback=True, fallback_factory=None, **kwargs):
        self.prompts.append(prompt)
        if schema is not None:
            return LLMResult(
                content="{}",
                model="gemini-test",
                used_fallback=True,
                parsed=fallback_factory() if fallback_factory else None,
            )
        return LLMResult(
            content=self.reply_text,
            model="gemini-test",
            used_fallback=False,
            provider="gemini",
        )


@pytest.mark.asyncio
async def test_past_date_warning_safety_status_and_natural_reply(tmp_path: Path) -> None:
    advisory_file = tmp_path / "adv.json"
    advisory_file.write_text(
        '{"Rome": {"level": "low", "summary": "Standard tourist precautions."}}',
        encoding="utf-8",
    )
    ics_file = tmp_path / "cal.ics"
    ics_file.write_text(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
        "BEGIN:VEVENT\r\nUID:secret-1\r\nDTSTART:20200510T090000Z\r\nDTEND:20200510T110000Z\r\n"
        "SUMMARY:Tajná operácia u MUDr. Nováka\r\nLOCATION:Klinika Ružinov\r\nEND:VEVENT\r\n"
        "END:VCALENDAR\r\n",
        encoding="utf-8",
    )

    router = _NaturalReplyRouter("Výlet do Ríma je naplánovaný, no zvolený termín je v minulosti.")
    advisory = OfflineAdvisoryConnector(advisory_file)
    cg = CalendarGuardianAgent(IcsCalendarStorage(ics_file), ApprovalStore(tmp_path / "appr.sqlite"))
    ra = ReviewAnalystAgent(router)  # type: ignore[arg-type]
    tp = TravelPlannerAgent(
        llm_router=router,  # type: ignore[arg-type]
        advisory_connector=advisory,
        calendar_guardian=cg,
        review_analyst=ra,
    )
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=tmp_path / "cp.sqlite",
    )

    res = await orch.handle_message("t-past", "Chcem ísť z Košíc do Rome od 2020-05-10 do 2020-05-12")
    assert any("v minulosti" in w for w in res.warnings)
    assert res.safety_status.get("level") == "low"
    assert "Výlet do Ríma je naplánovaný" in res.reply
    # Privacy Boundary: žiadny PII text z kalendára sa nikdy nedostal do LLM promptu
    for p in router.prompts:
        assert "MUDr. Nováka" not in p
        assert "Klinika Ružinov" not in p

    console = Console(record=True, width=120)
    render_turn_result(console, res)
    rendered = console.export_text()
    assert "Bezpečnosť destinácie" in rendered
    assert "Standard tourist precautions" in rendered


@pytest.mark.asyncio
async def test_review_attributions_populated_for_google_places() -> None:
    router = _NaturalReplyRouter("")
    ra = ReviewAnalystAgent(router)  # type: ignore[arg-type]
    report = await ra.analyze(
        "Hotel Roma",
        [
            ReviewItem(
                source="Google Places",
                text="Clean room and friendly staff.",
                review_date=date(2026, 11, 1),
                author_name="Jana K.",
                author_uri="https://maps.google.com/contrib/123",
            )
        ],
    )
    assert any("Google Maps" in a for a in report.attributions)
    assert any("Jana K." in a for a in report.attributions)


def test_web_app_settings_never_leak_secrets_and_calendar_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "SERPAPI_API_KEY", "GOOGLE_PLACES_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    base_cfg = tmp_path / "default.toml"
    base_cfg.write_text(
        f'[paths]\nruntime_dir = "{(tmp_path / "rt").as_posix()}"\n'
        f'[calendar]\nbackend = "ics"\n'
        f'credentials_path = "{(tmp_path / "rt" / "creds.json").as_posix()}"\n'
        f'token_path = "{(tmp_path / "rt" / "tok.json").as_posix()}"\n',
        encoding="utf-8",
    )
    store = SettingsStore(
        config_path=base_cfg,
        user_config_path=tmp_path / "user.toml",
        env_path=tmp_path / ".env",
    )

    async def fake_check(service: str, **kwargs):
        return ServiceCheckResult(
            service=service, ok=True, status="ok", message="Mock OK", models=["gemini-flash-latest"]
        )

    monkeypatch.setattr(store, "check_service", fake_check)

    ics_file = tmp_path / "cal.ics"
    ics_file.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")
    cg = CalendarGuardianAgent(IcsCalendarStorage(ics_file), ApprovalStore(tmp_path / "appr.sqlite"))
    ra = ReviewAnalystAgent(_NaturalReplyRouter(""))  # type: ignore[arg-type]
    tp = TravelPlannerAgent(calendar_guardian=cg, review_analyst=ra)
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=tmp_path / "cp.sqlite",
    )

    rebuilt = {"count": 0}

    class _FakeBundle:
        orchestrator = orch
        review_analyst = ra

        class travel_search:
            @staticmethod
            async def aclose():
                pass

        class llm_router:
            @staticmethod
            async def aclose():
                pass

    def _factory():
        rebuilt["count"] += 1
        return _FakeBundle()

    app = create_web_app(
        orch,
        review_analyst=ra,
        settings_store=store,
        bundle_factory=_factory,
    )
    client = TestClient(app)

    # Save a secret via POST /api/settings
    resp = client.post(
        "/api/settings",
        json={
            "llm": {
                "provider": "gemini",
                "base_url": "https://generativelanguage.googleapis.com",
                "model": "gemini-flash-latest",
                "api_key_env": "GEMINI_API_KEY",
            },
            "ui": {"language": "en"},
            "secrets": {"GEMINI_API_KEY": "AIzaTopSecretWebKey7777"},
        },
    )
    assert resp.status_code == 200
    body = resp.text
    assert "TopSecretWebKey" not in body
    assert resp.json()["secrets"]["GEMINI_API_KEY"]["masked"] == "••••7777"
    assert rebuilt["count"] == 1

    # GET /api/settings never returns plaintext key
    get_resp = client.get("/api/settings")
    assert get_resp.status_code == 200
    assert "TopSecretWebKey" not in get_resp.text
    assert get_resp.json()["ui"]["language"] == "en"

    # Test service endpoint
    test_resp = client.post("/api/settings/test", json={"service": "gemini"})
    assert test_resp.status_code == 200
    assert test_resp.json()["ok"] is True

    # Google credentials endpoint rejects invalid JSON and accepts valid JSON
    bad_creds = client.post("/api/settings/google-credentials", json={"credentials_json": "nope"})
    assert bad_creds.status_code == 400
    good_creds = client.post(
        "/api/settings/google-credentials",
        json={"credentials_json": '{"installed": {"client_id": "cid-1"}}'},
    )
    assert good_creds.status_code == 200
    assert (tmp_path / "rt" / "creds.json").exists()

    # Calendar confirm endpoint writes new event
    confirm_resp = client.post(
        "/api/calendar/confirm",
        json={
            "thread_id": "web-t1",
            "calendar_request": {
                "title": "Trip: Rome",
                "start_at": datetime(2027, 7, 1, 0, 0, tzinfo=timezone.utc).isoformat(),
                "end_at": datetime(2027, 7, 4, 23, 59, tzinfo=timezone.utc).isoformat(),
                "priority": "MEDIUM",
                "location": "Rome",
            },
        },
    )
    assert confirm_resp.status_code == 200
    assert "zapísaný" in confirm_resp.json()["reply"]
    assert "Trip: Rome" in ics_file.read_text(encoding="utf-8")

    # Calendar book-window endpoint (one-click booking from free windows)
    book_resp = client.post(
        "/api/calendar/book-window",
        json={
            "thread_id": "web-t1",
            "start_date": "2027-08-10",
            "end_date": "2027-08-13",
        },
    )
    assert book_resp.status_code == 200
    assert "2027-08-10" in book_resp.json()["reply"]
    assert "zapísaný" in book_resp.json()["reply"]
    assert "20270810T000000Z" in ics_file.read_text(encoding="utf-8")

    # Reset thread endpoint
    reset_resp = client.post("/api/reset", json={"thread_id": "web-t1"})
    assert reset_resp.status_code == 200
    assert orch.store.load("web-t1") is None
