from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from agent_suite.agents.calendar_guardian.agent import CalendarGuardianAgent
from agent_suite.agents.review_analyst.agent import ReviewAnalystAgent
from agent_suite.agents.travel_planner.planner import TravelPlannerAgent
from agent_suite.contracts.calendar import ApprovalRequest, PrivacyFreeBusyResponse
from agent_suite.contracts.reviews import ReviewAnalysisReport
from agent_suite.contracts.travel import BudgetEvaluation
from agent_suite.orchestrator.checkpointer import SQLiteThreadCheckpointStore
from agent_suite.orchestrator.graph import OrchestratorGraphState, build_orchestrator_graph
from agent_suite.orchestrator.models import OrchestratorTurnResult


class SuiteOrchestrator:
    """Koordinátor Agentov 1, 2 a 3 s lokálnymi SQLite checkpointami a HITL pauzou."""

    def __init__(
        self,
        *,
        travel_planner: TravelPlannerAgent,
        review_analyst: ReviewAnalystAgent,
        calendar_guardian: CalendarGuardianAgent,
        checkpoint_db_path: str | Path = "data/orchestrator_checkpoints.sqlite",
    ) -> None:
        self.travel_planner = travel_planner
        self.review_analyst = review_analyst
        self.calendar_guardian = calendar_guardian
        self.store = SQLiteThreadCheckpointStore(checkpoint_db_path)
        self._graph = build_orchestrator_graph(
            travel_planner=travel_planner,
            review_analyst=review_analyst,
            calendar_guardian=calendar_guardian,
        )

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

        return OrchestratorTurnResult(
            thread_id=thread_id,
            status=state.get("status", "completed"),
            reply=state.get("reply", ""),
            approval_request=approval_req,
            action_date=action_dt,
            free_busy=free_busy,
            budget=budget,
            review_report=review_report,
            warnings=list(state.get("warnings", [])),
            metadata={
                "pending_approval_id": state.get("pending_approval_id"),
            },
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
    ) -> OrchestratorTurnResult:
        prior = self.store.load(thread_id) or {}
        initial_state: OrchestratorGraphState = {
            "thread_id": thread_id,
            "message": message,
            "travel_state": dict(prior.get("travel_state", {})),
            "calendar_request": calendar_request,
            "reviews": reviews or [],
            "subject_type": subject_type,
            "eta_minutes": eta_minutes,
            "warnings": [],
            "dealbreaker_blocked": False,
        }

        final_state: dict[str, Any] = await self._graph.ainvoke(initial_state)
        merged_state = {**prior, **final_state}
        self.store.save(thread_id, merged_state)
        return self._to_result(thread_id, merged_state)

    async def resume_approval(
        self,
        thread_id: str,
        approval_id: str,
        approved: bool,
    ) -> OrchestratorTurnResult:
        state = self.store.load(thread_id)
        if state is None:
            raise ValueError(f"Neexistujúci checkpoint pre thread_id={thread_id!r}.")

        expected_id = state.get("pending_approval_id")
        token = state.get("pending_approval_token")
        if expected_id != approval_id or not token:
            raise ValueError(
                f"Neplatné alebo už spotrebované approval_id={approval_id!r} pre vlákno {thread_id!r}."
            )

        if not approved:
            state["status"] = "rejected"
            state["approval_request"] = None
            state["pending_approval_id"] = None
            state["pending_approval_token"] = None
            state["reply"] = (
                f"Zmena pre akciu dňa {state.get('action_date')} bola zamietnutá. "
                "Kalendár zostal nezmenený."
            )
            self.store.save(thread_id, state)
            return self._to_result(thread_id, state)

        updated_free_busy = await self.calendar_guardian.apply_approved_change(
            approval_id,
            token,
        )
        state["free_busy"] = updated_free_busy.model_dump(mode="json")
        state["status"] = "completed"
        state["approval_request"] = None
        state["pending_approval_id"] = None
        state["pending_approval_token"] = None
        state["reply"] = (
            f"Schválená zmena ({approval_id}) pre akciu dňa {state.get('action_date')} "
            "bola aplikovaná v kalendári."
        )
        self.store.save(thread_id, state)
        return self._to_result(thread_id, state)