from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import sys
import types
from types import SimpleNamespace

import pytest
from rich.console import Console

from drevel.contracts import (
    ApprovalRequest,
    BudgetEvaluation,
    DealbreakerCategory,
    DealbreakerFlag,
    LegCost,
    PartyConfig,
    PartyMode,
    PriorityLevel,
    PrivacyFreeBusyResponse,
    ReviewAnalysisReport,
    TransportMode,
)
from drevel.interfaces.tui import export_checkpoint_snapshot, run_tui
from drevel.interfaces.tui.renderer import (
    render_approval_request,
    render_budget,
    render_review_report,
    render_turn_result,
)
from drevel.interfaces.web import create_web_app
from drevel.orchestrator import OrchestratorTurnResult


class FakeOrchestrator:
    def __init__(
        self,
        checkpoint_db_path: Path,
        *,
        with_approval: bool = True,
        with_rich_payloads: bool = False,
    ) -> None:
        self.checkpoint_db_path = checkpoint_db_path
        self.with_approval = with_approval
        self.with_rich_payloads = with_rich_payloads
        self.calls: list[tuple[str, str, int | None]] = []
        self.approvals: list[tuple[str, str, bool]] = []
        self._sent_approval = False

    async def handle_message(
        self,
        thread_id: str,
        message: str,
        *,
        eta_minutes: int | None = None,
        **kwargs,
    ) -> OrchestratorTurnResult:
        self.calls.append((thread_id, message, eta_minutes))
        if self.with_approval and not self._sent_approval:
            self._sent_approval = True
            return OrchestratorTurnResult(
                thread_id=thread_id,
                status="awaiting_approval",
                reply="Zistená kolízia v kalendári.",
                action_date="2027-05-10",
                approval_request=ApprovalRequest(
                    action_id="act-1",
                    event_date="2027-05-10",
                    priority=PriorityLevel.HIGH,
                    reason="Prekryv s termínom.",
                    proposed_new_start="2027-05-10T14:00:00Z",
                    proposed_new_end="2027-05-10T15:00:00Z",
                ),
            )

        budget = None
        report = None
        free_busy = None
        warnings: list[str] = []
        if self.with_rich_payloads:
            budget = BudgetEvaluation(
                party=PartyConfig(mode=PartyMode.COUPLE, headcount=2),
                feeder_to_airport=LegCost(
                    mode=TransportMode.TRAIN,
                    amount_eur="30.00",
                    is_total_for_party=False,
                    is_round_trip=True,
                ),
                main_transport=LegCost(
                    mode=TransportMode.FLIGHT,
                    amount_eur="200.00",
                    is_total_for_party=True,
                    is_round_trip=True,
                ),
                lodging_total="300.00",
            )
            report = ReviewAnalysisReport(
                target_name="Hotel Alfa",
                pros=["čistota", "lokalita"],
                cons=["hluk"],
                dealbreakers=[
                    DealbreakerFlag(
                        category=DealbreakerCategory.MOLD,
                        evidence_excerpt="Pleseň v kúpeľni",
                        review_date="2026-11-01",
                    )
                ],
                freshness_note="Recenzie z posledných 3 mesiacov",
                seasonality_note="V zime chladnejšie",
            )
            free_busy = PrivacyFreeBusyResponse(
                window_start="2027-05-10T08:00:00Z",
                window_end="2027-05-10T18:00:00Z",
                is_busy=True,
                highest_conflict_priority=PriorityLevel.HIGH,
                conflict_count=1,
            )
            warnings = ["Fallback režim aktívny"]

        return OrchestratorTurnResult(
            thread_id=thread_id,
            status="completed",
            reply="Hotovo.",
            action_date="2027-05-10" if self.with_rich_payloads else None,
            budget=budget,
            review_report=report,
            free_busy=free_busy,
            warnings=warnings,
        )

    async def resume_approval(
        self, thread_id: str, approval_id: str, approved: bool
    ) -> OrchestratorTurnResult:
        self.approvals.append((thread_id, approval_id, approved))
        return OrchestratorTurnResult(
            thread_id=thread_id,
            status="completed",
            reply="Schválené." if approved else "Zamietnuté.",
        )


@dataclass
class FakeReviewAnalyst:
    async def analyze(self, target_name: str, reviews: list[dict]) -> ReviewAnalysisReport:
        return ReviewAnalysisReport(
            target_name=target_name,
            pros=[f"počet recenzií: {len(reviews)}"],
            cons=[],
        )


def _create_sqlite_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE checkpoints (id INTEGER PRIMARY KEY, state TEXT)")
    conn.execute("INSERT INTO checkpoints (state) VALUES ('ok')")
    conn.commit()
    conn.close()


# --- Snapshot export ---


def test_export_checkpoint_snapshot_creates_backup_and_manifest(tmp_path: Path) -> None:
    db_path = tmp_path / "checkpoints.sqlite"
    _create_sqlite_db(db_path)

    out_dir = tmp_path / "gdrive_backup"
    res = export_checkpoint_snapshot(db_path, out_dir, thread_id="trip/2027 #1")

    assert res.snapshot_path.exists()
    assert res.manifest_path.exists()
    assert res.size_bytes > 0
    assert len(res.sha256) == 64
    assert "trip_2027__1" in res.snapshot_path.name

    manifest = json.loads(res.manifest_path.read_text(encoding="utf-8"))
    assert manifest["sha256"] == res.sha256
    assert manifest["thread_id"] == "trip/2027 #1"
    assert manifest["source_file"] == "checkpoints.sqlite"

    backup_conn = sqlite3.connect(str(res.snapshot_path))
    rows = backup_conn.execute("SELECT state FROM checkpoints").fetchall()
    backup_conn.close()
    assert rows == [("ok",)]


def test_export_checkpoint_snapshot_missing_db_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        export_checkpoint_snapshot(
            tmp_path / "missing.sqlite",
            tmp_path / "out",
            thread_id="t-1",
        )


# --- Renderer ---


def test_renderer_outputs_budget_report_approval_and_free_busy() -> None:
    console = Console(record=True, width=120)

    budget = BudgetEvaluation(
        party=PartyConfig(mode=PartyMode.SOLO, headcount=1),
        feeder_to_airport=LegCost(mode=TransportMode.BUS, amount_eur="20.00"),
        main_transport=LegCost(mode=TransportMode.FLIGHT, amount_eur="100.00"),
        lodging_total="150.00",
    )
    render_budget(console, budget)

    report = ReviewAnalysisReport(target_name="Hostel Beta", pros=["lacné"], cons=[])
    render_review_report(console, report)

    req = ApprovalRequest(
        action_id="act-9",
        event_date="2027-06-01",
        priority=PriorityLevel.CRITICAL,
        reason="Kolízia",
    )
    render_approval_request(console, req)

    orch = FakeOrchestrator(Path("unused.sqlite"), with_approval=False, with_rich_payloads=True)
    turn = asyncio.run(orch.handle_message("t1", "test"))
    render_turn_result(console, turn)

    text = console.export_text()
    assert "270.00 EUR" in text
    assert "Hostel Beta" in text
    assert "2027-06-01" in text
    assert "HARD-FAIL DEALBREAKER" in text
    assert "Fallback režim aktívny" in text


# --- TUI ---


def test_run_tui_handles_approval_rejection_and_invalid_choice(tmp_path: Path) -> None:
    db_path = tmp_path / "checkpoints.sqlite"
    _create_sqlite_db(db_path)

    orch = FakeOrchestrator(db_path, with_approval=True)
    console = Console(record=True, width=120)

    inputs = iter(["", "Naplánuj výlet do Prahy", "ukončiť"])
    confirms = iter(["?", "2"])

    asyncio.run(
        run_tui(
            orch,  # type: ignore[arg-type]
            "thread-1",
            console=console,
            input_fn=lambda _: next(inputs),
            confirm_fn=lambda _: next(confirms),
        )
    )

    output = console.export_text()
    assert "2027-05-10" in output
    assert "Vyberte 1 (Áno) alebo 2 (Nie)." in output
    assert orch.approvals == [("thread-1", "act-1", False)]
    assert len(orch.calls) == 1


def test_run_tui_menu_export_snapshot_and_exit(tmp_path: Path) -> None:
    db_path = tmp_path / "checkpoints.sqlite"
    _create_sqlite_db(db_path)
    out_dir = tmp_path / "snapshots"

    orch = FakeOrchestrator(db_path, with_approval=False)
    console = Console(record=True, width=120)

    inputs = iter([
        "exportovať zálohu",
        "2",
        str(out_dir),
        "pomoc",
        "3",
    ])

    asyncio.run(
        run_tui(
            orch,  # type: ignore[arg-type]
            "thread-2",
            console=console,
            input_fn=lambda _: next(inputs),
        )
    )

    output = console.export_text()
    assert "Snapshot uložený:" in output
    assert any(out_dir.glob("orchestrator_snapshot_*.sqlite"))


def test_run_tui_respects_max_turns(tmp_path: Path) -> None:
    db_path = tmp_path / "checkpoints.sqlite"
    _create_sqlite_db(db_path)

    orch = FakeOrchestrator(db_path, with_approval=False)
    console = Console(record=True, width=120)

    inputs = iter(["Prvý dotaz", "Druhý dotaz", "Tretí dotaz"])
    asyncio.run(
        run_tui(
            orch,  # type: ignore[arg-type]
            "thread-3",
            console=console,
            input_fn=lambda _: next(inputs),
            max_turns=2,
        )
    )

    assert len(orch.calls) == 2


# --- Web stub / FastAPI boundary ---


def test_create_web_app_raises_cleanly_without_fastapi_if_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "checkpoints.sqlite"
    _create_sqlite_db(db_path)
    orch = FakeOrchestrator(db_path)

    monkeypatch.delitem(sys.modules, "fastapi", raising=False)
    monkeypatch.delitem(sys.modules, "fastapi.responses", raising=False)

    orig_import = __import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "fastapi" or name.startswith("fastapi."):
            raise ImportError("No module named 'fastapi'")
        return orig_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr("builtins.__import__", fake_import)

    with pytest.raises(RuntimeError, match="fastapi"):
        create_web_app(orch)  # type: ignore[arg-type]


def test_create_web_app_routes_with_fake_fastapi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "checkpoints.sqlite"
    _create_sqlite_db(db_path)
    orch = FakeOrchestrator(db_path, with_approval=False)
    analyst = FakeReviewAnalyst()

    routes: dict[tuple[str, str], object] = {}

    class FakeFastAPI:
        def __init__(self, title: str = "") -> None:
            self.title = title

        def get(self, path: str, **kwargs):
            def deco(fn):
                routes[("GET", path)] = fn
                return fn
            return deco

        def post(self, path: str, **kwargs):
            def deco(fn):
                routes[("POST", path)] = fn
                return fn
            return deco

    class FakeHTMLResponse:
        def __init__(self, content: str = "") -> None:
            self.content = content

    from pydantic import BaseModel as _BaseModel

    fake_fastapi_mod = types.ModuleType("fastapi")
    fake_fastapi_mod.FastAPI = FakeFastAPI  # type: ignore[attr-defined]
    fake_responses_mod = types.ModuleType("fastapi.responses")
    fake_responses_mod.HTMLResponse = FakeHTMLResponse  # type: ignore[attr-defined]
    fake_pydantic_mod = types.ModuleType("pydantic")
    fake_pydantic_mod.BaseModel = _BaseModel  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "fastapi", fake_fastapi_mod)
    monkeypatch.setitem(sys.modules, "fastapi.responses", fake_responses_mod)
    monkeypatch.setitem(sys.modules, "pydantic", fake_pydantic_mod)

    app = create_web_app(orch, review_analyst=analyst)  # type: ignore[arg-type]
    assert app.title == "DreVel — Dream traVel (Local UI)"

    html = routes[("GET", "/")]()  # type: ignore[misc]
    assert "/api/turn" in html
    assert "/api/approval" in html
    assert "/api/reviews/standalone" in html
    assert "unpkg.com" not in html

    def _resolve_payload(fn, fallback_cls):
        ann = getattr(fn, "__annotations__", {}).get("payload")
        if isinstance(ann, type):
            return ann
        return fallback_cls

    class _TurnPayload(SimpleNamespace):
        pass

    class _ApprovalPayload(SimpleNamespace):
        pass

    class _ReviewsPayload(SimpleNamespace):
        pass

    turn_fn = routes[("POST", "/api/turn")]
    TurnPayload = _resolve_payload(turn_fn, _TurnPayload)
    turn_resp = asyncio.run(turn_fn(TurnPayload(thread_id="w-1", message="Ahoj", eta_minutes=45)))  # type: ignore[misc]
    assert turn_resp["status"] == "completed"
    assert orch.calls[-1] == ("w-1", "Ahoj", 45)

    approval_fn = routes[("POST", "/api/approval")]
    ApprovalPayload = _resolve_payload(approval_fn, _ApprovalPayload)
    appr_resp = asyncio.run(approval_fn(ApprovalPayload(thread_id="w-1", approval_id="act-1", approved=True)))  # type: ignore[misc]
    assert appr_resp["status"] == "completed"
    assert orch.approvals[-1] == ("w-1", "act-1", True)

    reviews_fn = routes[("POST", "/api/reviews/standalone")]
    ReviewsPayload = _resolve_payload(reviews_fn, _ReviewsPayload)
    rev_resp = asyncio.run(reviews_fn(ReviewsPayload(target_name="Penzión", reviews=[{"text": "Super"}])))  # type: ignore[misc]
    assert rev_resp["target_name"] == "Penzión"
