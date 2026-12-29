from __future__ import annotations

import asyncio
import inspect
import json
from datetime import date, datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from drevel.agents.calendar_guardian.agent import CalendarGuardianAgent
from drevel.agents.review_analyst.agent import ReviewAnalystAgent
from drevel.agents.travel_planner.planner import TravelPlannerAgent
from drevel.contracts.calendar import ApprovalRequest, CalendarWriteRequest
from drevel.contracts.reviews import ReviewAnalysisReport, ReviewItem


class OrchestratorGraphState(TypedDict, total=False):
    thread_id: str
    message: str
    travel_state: dict[str, Any]
    calendar_request: dict[str, Any] | None
    proposed_calendar_write: dict[str, Any] | None
    reviews: list[dict[str, Any]]
    subject_type: str
    language: str
    eta_minutes: int | None
    nights: int | None

    reply: str
    budget: dict[str, Any] | None
    review_report: dict[str, Any] | None
    safety_status: dict[str, Any]
    lodging_options: list[dict[str, Any]]
    lodging_options_reviews: dict[str, list[dict[str, Any]]]
    free_busy: dict[str, Any] | None
    free_windows: list[dict[str, Any]]
    checked_sources: list[dict[str, Any]]
    approval_request: dict[str, Any] | None
    pending_approval_id: str | None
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
    today = datetime.now().date()
    return getattr(approval_req, "event_date", today)


def _json_safe_dict(data: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(data, default=str, ensure_ascii=False))


def _accepts_kwarg(fn: Any, kwarg: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    if kwarg in sig.parameters:
        return True
    return any(
        p.kind == inspect.Parameter.VAR_KEYWORD
        for p in sig.parameters.values()
    )


def build_orchestrator_graph(
    *,
    travel_planner: TravelPlannerAgent,
    review_analyst: ReviewAnalystAgent,
    calendar_guardian: CalendarGuardianAgent,
    free_window_horizon_days: int = 30,
) -> Any:
    async def travel_node(state: OrchestratorGraphState) -> dict[str, Any]:
        warnings = list(state.get("warnings", []))
        current_travel_state = dict(state.get("travel_state", {}))
        if _accepts_kwarg(travel_planner.plan_turn, "run_subagents"):
            plan_out = await travel_planner.plan_turn(
                state["message"],
                current_travel_state,
                run_subagents=False,
            )
        else:
            plan_out = await travel_planner.plan_turn(
                state["message"],
                current_travel_state,
            )

        updated_travel_state = dict(current_travel_state)
        plan_updated_state = getattr(plan_out, "updated_state", None)
        if isinstance(plan_updated_state, dict):
            updated_travel_state.update(_json_safe_dict(plan_updated_state))
        if getattr(plan_out, "filters", None) is not None:
            updated_travel_state["filters"] = plan_out.filters.model_dump(mode="json")

        # Čítame `budget_evaluation` (skutočný kontrakt TravelPlanOutput) aj fallback `budget`.
        budget_obj = getattr(plan_out, "budget_evaluation", None)
        if budget_obj is None:
            budget_obj = getattr(plan_out, "budget", None)
        budget_dict: dict[str, Any] | None = (
            budget_obj.model_dump(mode="json") if budget_obj is not None else None
        )

        out_warnings = list(getattr(plan_out, "warnings", []) or [])
        warnings.extend(w for w in out_warnings if w not in warnings)

        sources_list = [
            s.model_dump(mode="json")
            for s in (getattr(plan_out, "checked_sources", []) or [])
        ]

        safety_status = dict(getattr(plan_out, "safety_status", None) or {})
        lodging_opts_list = [
            o.model_dump(mode="json")
            for o in (getattr(plan_out, "lodging_options", []) or [])
        ]
        lodging_opts_reviews = dict(
            updated_travel_state.get("lodging_options_reviews") or {}
        )

        updates: dict[str, Any] = {
            "travel_state": updated_travel_state,
            "budget": budget_dict,
            "safety_status": safety_status,
            "lodging_options": lodging_opts_list,
            "lodging_options_reviews": lodging_opts_reviews,
            "checked_sources": sources_list,
            "reply": plan_out.reply,
            "warnings": warnings,
            "status": "completed",
        }

        filters_obj = getattr(plan_out, "filters", None)
        if filters_obj is not None and getattr(filters_obj, "nights", None) is not None:
            updates["nights"] = int(filters_obj.nights)

        suggested_windows = getattr(plan_out, "suggested_free_windows", None) or []
        if suggested_windows:
            updates["free_windows"] = [w.model_dump(mode="json") for w in suggested_windows]

        if not state.get("reviews"):
            fetched = getattr(plan_out, "fetched_reviews", None) or []
            if fetched:
                updates["reviews"] = [r.model_dump(mode="json") for r in fetched]
                lodging_name = updated_travel_state.get("lodging_name")
                if lodging_name:
                    updates["subject_type"] = str(lodging_name)

        if state.get("calendar_request") is None:
            proposed = getattr(plan_out, "proposed_calendar_write", None)
            if proposed is not None:
                updates["calendar_request"] = proposed.model_dump(mode="json")

        if state.get("eta_minutes") is None:
            eta = getattr(plan_out, "estimated_feeder_eta_minutes", None)
            if eta is not None:
                updates["eta_minutes"] = int(eta)

        return updates

    async def review_node(state: OrchestratorGraphState) -> dict[str, Any]:
        warnings = list(state.get("warnings", []))
        reply = str(state.get("reply", ""))
        lang = str(state.get("language") or "sk")
        supports_lang = _accepts_kwarg(review_analyst.analyze, "language")
        raw_lodging_opts = list(state.get("lodging_options") or [])
        opts_reviews_map = dict(state.get("lodging_options_reviews") or {})

        async def _run_analyze(name: str, items: list[ReviewItem]) -> ReviewAnalysisReport:
            if supports_lang:
                return await review_analyst.analyze(name, items, language=lang)
            return await review_analyst.analyze(name, items)

        # 1. Ak máme zoznam až 3 možností ubytovania, vyhodnotíme recenzie pre každú z nich
        selected_report: ReviewAnalysisReport | None = None
        updated_opts: list[dict[str, Any]] = []
        if raw_lodging_opts:
            async def _analyze_opt(opt_dict: dict[str, Any]) -> dict[str, Any]:
                opt = dict(opt_dict)
                opt_id = str(opt.get("option_id", ""))
                hotel_name = str(opt.get("hotel_name") or "accommodation")
                opt_raw_revs = opts_reviews_map.get(opt_id) or []
                if opt_raw_revs:
                    items = [ReviewItem.model_validate(r) for r in opt_raw_revs]
                    rep = await _run_analyze(hotel_name, items)
                    opt["review_report"] = rep.model_dump(mode="json")
                    opt["has_dealbreaker"] = bool(rep.has_hard_fail)
                return opt

            updated_opts = list(await asyncio.gather(*(_analyze_opt(o) for o in raw_lodging_opts)))

            for opt in updated_opts:
                rep_dict = opt.get("review_report")
                if opt.get("is_selected") and rep_dict:
                    selected_report = ReviewAnalysisReport.model_validate(rep_dict)
                if opt.get("has_dealbreaker") and rep_dict:
                    rep_obj = ReviewAnalysisReport.model_validate(rep_dict)
                    cats = ", ".join(sorted({f.category.value for f in rep_obj.dealbreakers}))
                    warn = (
                        f"DEALBREAKER ({opt.get('hotel_name')}): {cats} — "
                        "ak chceš, môžeš si toto ubytovanie napriek tomu vybrať, "
                        "alebo zvoliť inú z ponúknutých možností."
                    )
                    if warn not in warnings:
                        warnings.append(warn)

            if selected_report is None:
                for opt in updated_opts:
                    if opt.get("review_report"):
                        selected_report = ReviewAnalysisReport.model_validate(opt["review_report"])
                        break

        # 2. Ak boli recenzie dodané priamo (bez lodging_options), zanalyzuj ich štandardne
        raw_reviews = state.get("reviews") or []
        if selected_report is None and raw_reviews:
            items = [ReviewItem.model_validate(r) for r in raw_reviews]
            subject_type = state.get("subject_type", "accommodation")
            selected_report = await _run_analyze(subject_type, items)

        if selected_report is None:
            return {"lodging_options": updated_opts} if updated_opts else {}

        # Neblokujúce upozornenie na dealbreaker: používateľ sa vždy rozhoduje sám,
        # kontrola a zápis do kalendára pokračujú normálne.
        if selected_report.has_hard_fail:
            categories = ", ".join(
                sorted({f.category.value for f in selected_report.dealbreakers})
            )
            warn_msg = f"DEALBREAKER_WARNING ({selected_report.target_name}): {categories}"
            if warn_msg not in warnings:
                warnings.append(warn_msg)
            note = (
                f"Upozornenie na dealbreaker ({selected_report.target_name}: {categories}). "
                "Rozhodnutie je na tebe – môžeš si ubytovanie ponechať alebo zvoliť inú možnosť."
            )
            reply = f"{reply}\n\n{note}".strip()

        out: dict[str, Any] = {
            "review_report": selected_report.model_dump(mode="json"),
            "warnings": warnings,
            "reply": reply,
            "dealbreaker_blocked": False,
        }
        if updated_opts:
            out["lodging_options"] = updated_opts
            travel_state = dict(state.get("travel_state") or {})
            travel_state["lodging_options"] = updated_opts
            out["travel_state"] = travel_state
        return out

    async def calendar_node(state: OrchestratorGraphState) -> dict[str, Any]:
        if state.get("dealbreaker_blocked"):
            return {}

        raw_cal = state.get("calendar_request")
        if not raw_cal:
            nights = state.get("nights")
            existing_windows = state.get("free_windows") or []
            if existing_windows:
                win_text = ", ".join(
                    f"{w['start_date']} – {w['end_date']}"
                    for w in existing_windows
                )
                label = f" ({int(nights)} n.)" if nights else ""
                reply = (
                    f"{state.get('reply', '')}\n\n"
                    f"Voľné termíny v kalendári{label}: {win_text}"
                ).strip()
                return {
                    "free_windows": list(existing_windows),
                    "reply": reply,
                    "status": "completed",
                }
            find_fn = getattr(calendar_guardian, "find_free_windows", None)
            flt = (state.get("travel_state") or {}).get("filters") or {}
            target_month = flt.get("target_month")
            if (nights or target_month) and callable(find_fn):
                lookup_nights = int(nights or 3)
                if target_month is not None:
                    from drevel.agents.travel_planner.planner import _resolve_month_window

                    win_start, win_horizon = _resolve_month_window(
                        int(target_month),
                        flt.get("target_year"),
                    )
                    windows = find_fn(
                        nights=lookup_nights,
                        search_start=win_start,
                        horizon_days=win_horizon,
                    )
                else:
                    windows = find_fn(
                        nights=lookup_nights,
                        horizon_days=free_window_horizon_days,
                    )
                if windows:
                    win_dicts = [w.model_dump(mode="json") for w in windows]
                    win_text = ", ".join(
                        f"{w.start_date.isoformat()} – {w.end_date.isoformat()}"
                        for w in windows
                    )
                    reply = (
                        f"{state.get('reply', '')}\n\n"
                        f"Voľné termíny v kalendári ({lookup_nights} n.): {win_text}"
                    ).strip()
                    return {
                        "free_windows": win_dicts,
                        "reply": reply,
                        "status": "completed",
                    }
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
            reply = (
                f"{state.get('reply', '')}\n\n"
                f"Zistený prekryv v kalendári pre akciu dňa {action_dt.isoformat()}. "
                f"Vyžadujem schválenie (ID: {approval_req.action_id})."
            ).strip()
            # Bezpečnostná hranica: raw approval_token sa NIKDY neukladá do checkpoint DB.
            return {
                "free_busy": free_busy_dict,
                "approval_request": approval_req.model_dump(mode="json"),
                "pending_approval_id": approval_req.action_id,
                "proposed_calendar_write": None,
                "action_date": action_dt.isoformat(),
                "warnings": warnings,
                "reply": reply,
                "status": "awaiting_approval",
            }

        return {
            "free_busy": free_busy_dict,
            "approval_request": None,
            "pending_approval_id": None,
            "proposed_calendar_write": raw_cal,
            "action_date": None,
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
