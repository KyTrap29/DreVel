from __future__ import annotations

from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

from drevel.agents.calendar_guardian.agent import CalendarGuardianAgent
from drevel.agents.review_analyst.agent import ReviewAnalystAgent
from drevel.agents.travel_planner.planner import TravelPlannerAgent
from drevel.agents.travel_planner.schemas import TravelFilterState
from drevel.contracts.calendar import (
    ApprovalRequest,
    CalendarWriteRequest,
    FreeWindow,
    PrivacyFreeBusyResponse,
)
from drevel.contracts.enums import PriorityLevel
from drevel.contracts.reviews import ReviewAnalysisReport
from drevel.contracts.travel import BudgetEvaluation, LodgingOption, SourceCitation
from drevel.orchestrator.checkpointer import SQLiteThreadCheckpointStore
from drevel.orchestrator.graph import OrchestratorGraphState, build_orchestrator_graph
from drevel.orchestrator.models import OrchestratorTurnResult


class SuiteOrchestrator:
    """Koordinátor Agentov 1, 2 a 3 s lokálnymi SQLite checkpointami a HITL pauzou."""

    def __init__(
        self,
        *,
        travel_planner: TravelPlannerAgent,
        review_analyst: ReviewAnalystAgent,
        calendar_guardian: CalendarGuardianAgent,
        checkpoint_db_path: str | Path = "data/runtime/orchestrator_checkpoints.sqlite",
        free_window_horizon_days: int = 30,
    ) -> None:
        self.travel_planner = travel_planner
        self.review_analyst = review_analyst
        self.calendar_guardian = calendar_guardian
        self.store = SQLiteThreadCheckpointStore(checkpoint_db_path)
        self._graph = build_orchestrator_graph(
            travel_planner=travel_planner,
            review_analyst=review_analyst,
            calendar_guardian=calendar_guardian,
            free_window_horizon_days=free_window_horizon_days,
        )

    @property
    def checkpoint_db_path(self) -> Path:
        return self.store.db_path

    def reset_thread(self, thread_id: str) -> None:
        """Vymaže uložený kontext vlákna (pre príkaz 'nová cesta')."""
        self.store.delete(thread_id)

    def _to_result(self, thread_id: str, state: dict[str, Any]) -> OrchestratorTurnResult:
        approval_req = (
            ApprovalRequest.model_validate(state["approval_request"])
            if state.get("approval_request")
            else None
        )
        free_busy = (
            PrivacyFreeBusyResponse.model_validate(state["free_busy"])
            if state.get("free_busy")
            else None
        )
        budget = (
            BudgetEvaluation.model_validate(state["budget"])
            if state.get("budget")
            else None
        )
        review_report = (
            ReviewAnalysisReport.model_validate(state["review_report"])
            if state.get("review_report")
            else None
        )
        action_dt = (
            date.fromisoformat(state["action_date"])
            if state.get("action_date")
            else None
        )
        checked_sources = [
            SourceCitation.model_validate(s)
            for s in (state.get("checked_sources") or [])
        ]
        lodging_options = [
            LodgingOption.model_validate(o)
            for o in (state.get("lodging_options") or [])
        ]
        free_windows = [
            FreeWindow.model_validate(w)
            for w in (state.get("free_windows") or [])
        ]
        metadata: dict[str, Any] = {
            "pending_approval_id": state.get("pending_approval_id"),
        }
        if (
            free_busy is not None
            and not free_busy.is_busy
            and state.get("proposed_calendar_write") is not None
        ):
            metadata["proposed_calendar_write"] = state["proposed_calendar_write"]

        return OrchestratorTurnResult(
            thread_id=thread_id,
            status=state.get("status", "completed"),
            reply=state.get("reply", ""),
            approval_request=approval_req,
            action_date=action_dt,
            free_busy=free_busy,
            budget=budget,
            review_report=review_report,
            safety_status=dict(state.get("safety_status") or {}),
            lodging_options=lodging_options,
            checked_sources=checked_sources,
            free_windows=free_windows,
            warnings=list(state.get("warnings", [])),
            metadata=metadata,
        )

    async def handle_message(
        self,
        thread_id: str,
        message: str,
        *,
        calendar_request: dict[str, Any] | None = None,
        reviews: list[dict[str, Any]] | None = None,
        subject_type: str = "accommodation",
        eta_minutes: int | None = None,
        language: str = "sk",
    ) -> OrchestratorTurnResult:
        prior = self.store.load(thread_id) or {}
        # Prenášame výlučne konverzačný travel_state; per-turn výstupy sa resetujú.
        initial_state: OrchestratorGraphState = {
            "thread_id": thread_id,
            "message": message,
            "travel_state": dict(prior.get("travel_state", {})),
            "calendar_request": calendar_request,
            "proposed_calendar_write": None,
            "reviews": reviews or [],
            "subject_type": subject_type,
            "language": language,
            "eta_minutes": eta_minutes,
            "nights": None,
            "reply": "",
            "budget": None,
            "review_report": None,
            "safety_status": {},
            "lodging_options": [],
            "lodging_options_reviews": {},
            "free_busy": None,
            "free_windows": [],
            "checked_sources": [],
            "approval_request": None,
            "pending_approval_id": None,
            "action_date": None,
            "warnings": [],
            "status": "completed",
            "dealbreaker_blocked": False,
        }

        final_state: dict[str, Any] = dict(await self._graph.ainvoke(initial_state))
        final_state.pop("pending_approval_token", None)
        self.store.save(thread_id, final_state)
        return self._to_result(thread_id, final_state)

    async def confirm_new_calendar_event(
        self,
        thread_id: str,
        calendar_request: dict[str, Any],
    ) -> OrchestratorTurnResult:
        """Po výslovnom potvrdení zapíše nový nekolidujúci výlet do kalendára."""
        req = CalendarWriteRequest.model_validate(calendar_request)
        approval = self.calendar_guardian.propose_event_write(req)
        token = self.calendar_guardian.get_last_issued_token(approval.action_id)
        if not token:
            raise ValueError("Chýba schvaľovací token pre zápis novej udalosti.")
        updated_fb = await self.calendar_guardian.apply_approved_change(
            approval.action_id,
            token,
        )
        state = self.store.load(thread_id) or {}
        state["free_busy"] = updated_fb.model_dump(mode="json")
        state["proposed_calendar_write"] = None
        state["action_date"] = req.start_at.date().isoformat()
        state["status"] = "completed"
        state["reply"] = (
            f"Výlet dňa {req.start_at.date().isoformat()} – {req.end_at.date().isoformat()} "
            "bol zapísaný do kalendára."
        )
        self.store.save(thread_id, state)
        return self._to_result(thread_id, state)

    async def book_free_window(
        self,
        thread_id: str,
        start_date: date,
        end_date: date,
    ) -> OrchestratorTurnResult:
        """Jedným klikom zapíše vybrané voľné okno ako dovolenku do kalendára."""
        if end_date < start_date:
            raise ValueError("Dátum konca nesmie byť pred dátumom začiatku.")

        state = self.store.load(thread_id) or {}
        travel_state = dict(state.get("travel_state") or {})
        filters = dict(travel_state.get("filters") or {})
        destination = str(filters.get("destination") or "").strip() or None
        lodging_name = str(travel_state.get("lodging_name") or "").strip() or None

        title = f"Trip: {destination}" if destination else "Trip: Travel"
        if lodging_name:
            title = f"{title} ({lodging_name})"

        req = CalendarWriteRequest(
            title=title,
            start_at=datetime.combine(start_date, time.min, tzinfo=timezone.utc),
            end_at=datetime.combine(end_date, time.max, tzinfo=timezone.utc),
            priority=PriorityLevel.MEDIUM,
            location=destination,
        )

        filters["start_date"] = start_date.isoformat()
        filters["end_date"] = end_date.isoformat()
        travel_state["filters"] = filters
        state["travel_state"] = travel_state
        state["free_windows"] = []
        self.store.save(thread_id, state)

        return await self.confirm_new_calendar_event(
            thread_id,
            req.model_dump(mode="json"),
        )

    async def select_lodging_option(
        self,
        thread_id: str,
        option_id: str,
    ) -> OrchestratorTurnResult:
        """Prepne vybrané ubytovanie z ponúknutej trojice (vrátane možnosti s dealbreakerom) a prepočíta rozpočet."""
        state = self.store.load(thread_id)
        if state is None:
            raise ValueError(f"Neexistujúci checkpoint pre thread_id={thread_id!r}.")

        options = list(state.get("lodging_options") or [])
        chosen: dict[str, Any] | None = None
        updated_options: list[dict[str, Any]] = []
        for raw_opt in options:
            opt = dict(raw_opt)
            if opt.get("option_id") == option_id:
                opt["is_selected"] = True
                chosen = opt
            else:
                opt["is_selected"] = False
            updated_options.append(opt)

        if chosen is None:
            raise ValueError(f"Neznáme option_id={option_id!r} pre vlákno {thread_id!r}.")

        travel_state = dict(state.get("travel_state") or {})
        candidates = dict(travel_state.get("candidates") or {})
        candidates["lodging_total"] = str(chosen["total_eur"])
        travel_state["candidates"] = candidates
        travel_state["lodging_name"] = chosen["hotel_name"]
        travel_state["lodging_options"] = updated_options

        raw_filters = travel_state.get("filters") or {}
        filters = TravelFilterState.model_validate(raw_filters)
        nights = filters.nights or 1
        sources = [
            SourceCitation.model_validate(s)
            for s in (state.get("checked_sources") or [])
        ]
        budget_eval, _, budget_warnings = self.travel_planner._build_budget_evaluation(
            filters=filters,
            state=travel_state,
            nights=nights,
            sources=sources,
        )

        warnings = [
            w
            for w in list(state.get("warnings") or [])
            if not w.startswith("Celkový súčet ")
            and not w.startswith("DEALBREAKER_WARNING")
        ]
        for w in budget_warnings:
            if w not in warnings:
                warnings.append(w)

        reply = (
            f"Vybrané ubytovanie: {chosen['hotel_name']} ({chosen['total_eur']} EUR). "
            f"Aktualizovaný celkový súčet: {budget_eval.computed_total_eur} EUR "
            f"({budget_eval.per_person_eur} EUR / os.)."
            if budget_eval is not None
            else f"Vybrané ubytovanie: {chosen['hotel_name']} ({chosen['total_eur']} EUR)."
        )

        review_report = chosen.get("review_report")
        if chosen.get("has_dealbreaker"):
            cats = ""
            if review_report:
                rep_obj = ReviewAnalysisReport.model_validate(review_report)
                cats = ", ".join(sorted({f.category.value for f in rep_obj.dealbreakers}))
            warn = f"DEALBREAKER_WARNING ({chosen['hotel_name']}): {cats or 'upozornenie v recenziách'}"
            if warn not in warnings:
                warnings.append(warn)
            reply += (
                f"\nUpozornenie: Toto ubytovanie má v recenziách dealbreaker ({cats or 'riziko'}). "
                "Ponechávam ho vybrané podľa tvojho rozhodnutia."
            )

        state["travel_state"] = travel_state
        state["lodging_options"] = updated_options
        state["budget"] = budget_eval.model_dump(mode="json") if budget_eval else None
        state["review_report"] = review_report
        state["warnings"] = warnings
        state["reply"] = reply
        self.store.save(thread_id, state)
        return self._to_result(thread_id, state)

    async def resume_approval(
        self,
        thread_id: str,
        approval_id: str,
        approved: bool,
        *,
        approval_token: str | None = None,
    ) -> OrchestratorTurnResult:
        state = self.store.load(thread_id)
        if state is None:
            raise ValueError(f"Neexistujúci checkpoint pre thread_id={thread_id!r}.")

        expected_id = state.get("pending_approval_id")
        if expected_id != approval_id:
            raise ValueError(
                f"Neplatné alebo už spotrebované approval_id={approval_id!r} pre vlákno {thread_id!r}."
            )

        if not approved:
            state["status"] = "rejected"
            state["approval_request"] = None
            state["pending_approval_id"] = None
            state.pop("pending_approval_token", None)
            state["reply"] = (
                f"Zmena pre akciu dňa {state.get('action_date')} bola zamietnutá. "
                "Kalendár zostal nezmenený."
            )
            self.store.save(thread_id, state)
            return self._to_result(thread_id, state)

        token = approval_token or self.calendar_guardian.get_last_issued_token(approval_id)
        if not token:
            raise ValueError(
                f"Chýba approval_token pre schválenie {approval_id!r} "
                "(po reštarte zadajte token explicitne)."
            )

        updated_free_busy = await self.calendar_guardian.apply_approved_change(
            approval_id,
            token,
        )
        state["free_busy"] = updated_free_busy.model_dump(mode="json")
        state["status"] = "completed"
        state["approval_request"] = None
        state["pending_approval_id"] = None
        state.pop("pending_approval_token", None)
        state["reply"] = (
            f"Schválená zmena ({approval_id}) pre akciu dňa {state.get('action_date')} "
            "bola aplikovaná v kalendári."
        )
        self.store.save(thread_id, state)
        return self._to_result(thread_id, state)
