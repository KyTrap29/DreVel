from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from drevel.agents.calendar_guardian.agent import CalendarGuardianAgent
from drevel.agents.calendar_guardian.approval_store import (
    ApprovalAlreadyUsedError,
    ApprovalStore,
)
from drevel.agents.review_analyst.agent import ReviewAnalystAgent
from drevel.agents.travel_planner.planner import TravelPlannerAgent
from drevel.contracts.calendar import CalendarWriteRequest, InternalCalendarEvent
from drevel.contracts.enums import DealbreakerCategory, PriorityLevel
from drevel.contracts.reviews import DealbreakerFlag, ReviewAnalysisReport, ReviewItem
from drevel.orchestrator import SuiteOrchestrator

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


class _RouterResult:
    """Jednoduchý obal pre návratovú hodnotu StubLLMRouter.generate()."""

    def __init__(self, parsed) -> None:
        self.parsed = parsed


class StubLLMRouter:
    """Rýchla náhrada za Ollamu pre E2E testy."""

    class _RouterResult:
        def __init__(self, parsed) -> None:
            self.parsed = parsed

    async def complete(self, prompt: str, **kwargs) -> str:
        return json.dumps(
            {
                "pros": ["dobrá poloha"],
                "cons": ["slabšie raňajky"],
                "dealbreakers": [],
            }
        )

    async def generate(
        self,
        prompt: str,
        *,
        schema: type | None = None,
        allow_fallback: bool = True,
        fallback_factory=None,
        **kwargs,
    ):
        if fallback_factory is not None:
            return _RouterResult(fallback_factory())
        payload = {
            "pros": ["dobrá poloha"],
            "cons": ["slabšie raňajky"],
            "dealbreakers": [],
        }
        if schema is not None and hasattr(schema, "model_validate"):
            return _RouterResult(schema.model_validate(payload))
        return _RouterResult(json.dumps(payload))


class StubCalendarStorage:
    """Jednoduché úložisko v pamäti vracajúce kolízie cez list_events_in_range."""

    def __init__(self, events: list[InternalCalendarEvent] | None = None) -> None:
        self.events: list[InternalCalendarEvent] = list(events or [])

    def list_events_in_range(
        self,
        start_at: datetime,
        end_at: datetime,
    ) -> list[InternalCalendarEvent]:
        return [
            e
            for e in self.events
            if e.start < end_at and e.end > start_at
        ]


def _make_orchestrator(
    tmp_path: Path,
    storage: StubCalendarStorage,
) -> tuple[SuiteOrchestrator, ApprovalStore]:
    approval_store = ApprovalStore(tmp_path / "approvals.sqlite")
    calendar_guardian = CalendarGuardianAgent(storage=storage, approval_store=approval_store)
    review_analyst = ReviewAnalystAgent(llm_router=StubLLMRouter())
    travel_planner = TravelPlannerAgent(
        llm_router=StubLLMRouter(),
        calendar_guardian=calendar_guardian,
        review_analyst=review_analyst,
    )
    orch = SuiteOrchestrator(
        travel_planner=travel_planner,
        review_analyst=review_analyst,
        calendar_guardian=calendar_guardian,
        checkpoint_db_path=tmp_path / "checkpoints.sqlite",
    )
    return orch, approval_store


@pytest.mark.asyncio
async def test_e2e_dealbreaker_warns_without_blocking_calendar(tmp_path: Path, monkeypatch):
    cal_fixture_path = FIXTURES_DIR / "calendar_fixtures.json"
    assert cal_fixture_path.exists()

    storage = StubCalendarStorage()
    orch, _ = _make_orchestrator(tmp_path, storage)

    async def fake_analyze(subject_type: str, reviews: list[ReviewItem]) -> ReviewAnalysisReport:
        report = ReviewAnalysisReport(
            target_name=subject_type,
            pros=[],
            cons=["ploštice"],
            dealbreakers=[
                DealbreakerFlag(
                    category=DealbreakerCategory.BEDBUGS,
                    evidence_excerpt="Hostia hlásili ploštice.",
                )
            ],
            has_hard_fail=True,
        )
        return report.sync_hard_fail()

    monkeypatch.setattr(orch.review_analyst, "analyze", fake_analyze)

    start_at = datetime(2027, 5, 10, 9, 0, tzinfo=timezone.utc)
    end_at = start_at + timedelta(hours=3)
    req = CalendarWriteRequest(
        title="Trip Hold",
        start_at=start_at,
        end_at=end_at,
        priority=PriorityLevel.HIGH,
    )

    result = await orch.handle_message(
        "thread-dealbreaker",
        "Chcem ísť do Viedne na 2 noci.",
        calendar_request=req.model_dump(mode="json"),
        reviews=[{"source": "test", "rating_raw": 1.0, "text": "ploštice na izbe"}],
    )

    # Dealbreaker nezablokuje kalendár – len jasne upozorní a používateľ sa rozhodne sám.
    assert result.status == "completed"
    assert result.free_busy is not None
    assert result.review_report is not None
    assert result.review_report.has_hard_fail is True
    assert any("DEALBREAKER_WARNING" in w for w in result.warnings)


@pytest.mark.asyncio
async def test_e2e_trip_conflict_hitl_pause_and_resume(tmp_path: Path):
    start = datetime(2027, 6, 15, 8, 0, tzinfo=timezone.utc)
    end = start + timedelta(hours=4)

    existing_conflict = InternalCalendarEvent(
        event_id="evt-existing-high",
        start=start,
        end=end,
        priority=PriorityLevel.HIGH,
    )
    storage = StubCalendarStorage(events=[existing_conflict])
    orch, approval_store = _make_orchestrator(tmp_path, storage)

    req = CalendarWriteRequest(
        title="Flight + Feeder",
        start_at=start,
        end_at=end,
        priority=PriorityLevel.HIGH,
    )

    paused = await orch.handle_message(
        "thread-hitl",
        "Výlet do Ríma, solo, 3 noci.",
        calendar_request=req.model_dump(mode="json"),
    )

    assert paused.status == "awaiting_approval"
    assert paused.approval_request is not None
    assert paused.action_date == start.date()

    action_id = paused.approval_request.action_id
    token_before_resume = orch.calendar_guardian.get_last_issued_token(action_id)
    assert token_before_resume is not None

    resumed = await orch.resume_approval(
        "thread-hitl",
        action_id,
        approved=True,
    )

    # (1) Stav orchestrátora a spotrebovanie schválenia/tokenu v ApprovalStore
    assert resumed.status == "completed"
    assert resumed.approval_request is None
    with pytest.raises(ApprovalAlreadyUsedError):
        approval_store.consume_approval(action_id, token_before_resume)

    # (2) Overenie reálneho návratového objektu z apply_approved_change (bez falošného storage zápisu)
    assert resumed.free_busy is not None
    assert resumed.free_busy.window_start == start
    assert resumed.free_busy.window_end == end
    assert resumed.free_busy.is_busy is True
    assert resumed.free_busy.conflict_count == 1
    assert resumed.free_busy.highest_conflict_priority == PriorityLevel.HIGH


@pytest.mark.asyncio
async def test_e2e_hitl_reject_clears_pending_and_preserves_token(tmp_path: Path):
    start = datetime(2027, 7, 10, 9, 0, tzinfo=timezone.utc)
    end = start + timedelta(hours=2)

    existing_conflict = InternalCalendarEvent(
        event_id="evt-existing-high-reject",
        start=start,
        end=end,
        priority=PriorityLevel.HIGH,
    )
    storage = StubCalendarStorage(events=[existing_conflict])
    orch, approval_store = _make_orchestrator(tmp_path, storage)

    req = CalendarWriteRequest(
        title="Flight Hold",
        start_at=start,
        end_at=end,
        priority=PriorityLevel.HIGH,
    )

    paused = await orch.handle_message(
        "thread-reject",
        "Výlet do Prahy, solo, 2 noci.",
        calendar_request=req.model_dump(mode="json"),
    )
    assert paused.status == "awaiting_approval"
    assert paused.approval_request is not None

    action_id = paused.approval_request.action_id
    token_before = orch.calendar_guardian.get_last_issued_token(action_id)
    assert token_before is not None

    rejected = await orch.resume_approval("thread-reject", action_id, approved=False)
    assert rejected.status == "rejected"
    assert rejected.approval_request is None
    assert rejected.action_date == start.date()

    # Pri zamietnutí sa token v ApprovalStore nesmie spotrebovať
    stored = approval_store.get_approval(action_id)
    assert stored.status != "consumed"


@pytest.mark.asyncio
async def test_e2e_double_resume_raises_value_error(tmp_path: Path):
    start = datetime(2027, 8, 1, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(hours=2)

    existing_conflict = InternalCalendarEvent(
        event_id="evt-existing-double",
        start=start,
        end=end,
        priority=PriorityLevel.HIGH,
    )
    storage = StubCalendarStorage(events=[existing_conflict])
    orch, _ = _make_orchestrator(tmp_path, storage)

    req = CalendarWriteRequest(
        title="Hotel Hold",
        start_at=start,
        end_at=end,
        priority=PriorityLevel.HIGH,
    )

    paused = await orch.handle_message(
        "thread-double-resume",
        "Výlet do Berlína, 2 noci.",
        calendar_request=req.model_dump(mode="json"),
    )
    assert paused.approval_request is not None
    action_id = paused.approval_request.action_id

    first = await orch.resume_approval("thread-double-resume", action_id, approved=True)
    assert first.status == "completed"

    with pytest.raises(ValueError):
        await orch.resume_approval("thread-double-resume", action_id, approved=True)


@pytest.mark.asyncio
async def test_e2e_real_review_analyst_heuristics_and_multiturn_state(tmp_path: Path):
    storage = StubCalendarStorage()
    orch, _ = _make_orchestrator(tmp_path, storage)

    # 1. Reálny ReviewAnalystAgent bez monkeypatch musí zachytiť dealbreaker z textu
    blocked = await orch.handle_message(
        "thread-real-review",
        "Chcem ísť do Viedne na 2 noci.",
        reviews=[
            {
                "source": "booking",
                "rating_raw": 1.0,
                "text": "There were bedbugs in the mattress and mold in the bathroom.",
            }
        ],
    )
    assert blocked.status == "completed"
    assert blocked.review_report is not None
    assert blocked.review_report.has_hard_fail is True
    assert any("DEALBREAKER_WARNING" in w for w in blocked.warnings)

    # 2. Viackolový dialóg na inom vlákne si udrží travel_state v lokálnom SQLite checkpointe
    turn1 = await orch.handle_message(
        "thread-multiturn",
        "Výlet do Lisabonu, solo, 3 noci.",
    )
    assert turn1.status == "completed"

    turn2 = await orch.handle_message(
        "thread-multiturn",
        "Pridaj ešte obojstranný prípoj na letisko.",
    )
    assert turn2.status == "completed"
    saved_state = orch.store.load("thread-multiturn")
    assert saved_state is not None
    assert "filters" in saved_state.get("travel_state", {})
