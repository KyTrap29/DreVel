from __future__ import annotations

from datetime import date, datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from agent_suite.agents.calendar_guardian.agent import CalendarGuardianAgent
from agent_suite.agents.review_analyst.agent import ReviewAnalystAgent
from agent_suite.agents.travel_planner.planner import TravelPlannerAgent
from agent_suite.contracts.calendar import (
    ApprovalRequest,
    CalendarWriteRequest,
    PrivacyFreeBusyResponse,
)
from agent_suite.contracts.reviews import ReviewAnalysisReport, ReviewItem
from agent_suite.contracts.travel import BudgetEvaluation


class OrchestratorGraphState(TypedDict, total=False):
    thread_id: str
    message: str
    travel_state: dict[str, Any]
    calendar_request: dict[str, Any] | None
    reviews: list[dict[str, Any]]
    subject_type: str
    eta_minutes: int | None

    reply: str
    budget: dict[str, Any] | None
    review_report: dict[str, Any] | None
    free_busy: dict[str, Any] | None
    approval_request: dict[str, Any] | None
    pending_approval_id: str | None
    pending_approval_token: str | None
    action_date: str | None
    warnings: list[str]
    status: str
    dealbreaker_blocked: bool


def _extract_action_date(
    approval_req: ApprovalRequest,
    cal_req: CalendarWriteRequest | None,
) -> date:
    if cal_req is not None:
        return cal_req.start_at.date()
    # Fallback ak CalendarWriteRequest nie je v stave
    today = datetime.now().date()
    return getattr(approval_req, "event_date", today)


def build_orchestrator_graph(
    *,
    travel_planner: TravelPlannerAgent,
    review_analyst: ReviewAnalystAgent,
    calendar_guardian: CalendarGuardianAgent,
) -> Any:
    async def travel_node(state: OrchestratorGraphState) -> dict[str, Any]:
        warnings = list(state.get("warnings", []))
        current_travel_state = dict(state.get("travel_state", {}))
        plan_out = await travel_planner.plan_turn(
            state["message"],
            current_travel_state,
        )

        updated_travel_state = dict(current_travel_state)
        if getattr(plan_out, "filters", None) is not None:
            updated_travel_state["filters"] = plan_out.filters.model_dump(mode="json")

        budget_dict: dict[str, Any] | None = None
        if getattr(plan_out, "budget", None) is not None:
            budget_dict = plan_out.budget.model_dump(mode="json")

        out_warnings = list(getattr(plan_out, "warnings", []) or [])
        warnings.extend(w for w in out_warnings if w not in warnings)

        return {
            "travel_state": updated_travel_state,
            "budget": budget_dict,
            "reply": plan_out.reply,
            "warnings": warnings,
            "status": "completed",
        }

    async def review_node(state: OrchestratorGraphState) -> dict[str, Any]:
        raw_reviews = state.get("reviews") or []
        warnings = list(state.get("warnings", []))
        if not raw_reviews:
            return {}

        items = [ReviewItem.model_validate(r) for r in raw_reviews]
        subject_type = state.get("subject_type", "accommodation")
        report: ReviewAnalysisReport = await review_analyst.analyze(subject_type, items)

        if report.has_hard_fail:
            categories = ", ".join(
                sorted({f.category.value for f in report.dealbreakers})
            )
            msg = (
                f"Návrh bol zastavený kvôli dealbreakeru v recenziách ({categories}). "
                "Kolíziu v kalendári ani schválenie presunu nespúšťam."
            )
            warnings.append(f"HARD_FAIL_DEALBREAKER: {categories}")
            return {
                "review_report": report.model_dump(mode="json"),
                "warnings": warnings,
                "reply": msg,
                "status": "blocked_dealbreaker",
                "dealbreaker_blocked": True,
            }

        return {
            "review_report": report.model_dump(mode="json"),
            "dealbreaker_blocked": False,
        }

    async def calendar_node(state: OrchestratorGraphState) -> dict[str, Any]:
        if state.get("dealbreaker_blocked"):
            return {}

        raw_cal = state.get("calendar_request")
        if not raw_cal:
            return {"status": "completed"}

        req = CalendarWriteRequest.model_validate(raw_cal)
        free_busy, approval_req = await calendar_guardian.check_availability(
            req,
            eta_minutes=state.get("eta_minutes"),
        )

        warnings = list(state.get("warnings", []))
        free_busy_dict = free_busy.model_dump(mode="json")

        if approval_req is not None:
            action_dt = _extract_action_date(approval_req, req)
            token = calendar_guardian.get_last_issued_token(approval_req.action_id)
            reply = (
                f"{state.get('reply', '')}\n\n"
                f"Zistený prekryv v kalendári pre akciu dňa {action_dt.isoformat()}. "
                f"Vyžadujem schválenie (ID: {approval_req.action_id})."
            ).strip()
            return {
                "free_busy": free_busy_dict,
                "approval_request": approval_req.model_dump(mode="json"),
                "pending_approval_id": approval_req.action_id,
                "pending_approval_token": token,
                "action_date": action_dt.isoformat(),
                "warnings": warnings,
                "reply": reply,
                "status": "awaiting_approval",
            }

        return {
            "free_busy": free_busy_dict,
            "approval_request": None,
            "pending_approval_id": None,
            "pending_approval_token": None,
            "status": "completed",
        }

    def route_after_review(state: OrchestratorGraphState) -> str:
        if state.get("dealbreaker_blocked"):
            return END
        return "calendar_node"

    graph = StateGraph(OrchestratorGraphState)
    graph.add_node("travel_node", travel_node)
    graph.add_node("review_node", review_node)
    graph.add_node("calendar_node", calendar_node)

    graph.add_edge(START, "travel_node")
    graph.add_edge("travel_node", "review_node")
    graph.add_conditional_edges(
        "review_node",
        route_after_review,
        {
            "calendar_node": "calendar_node",
            END: END,
        },
    )
    graph.add_edge("calendar_node", END)

    return graph.compile()