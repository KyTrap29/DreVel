from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
import inspect
import re
from typing import Any, Protocol

from agent_suite.agents.travel_planner.schemas import TravelFilterState, TravelPlanOutput
from agent_suite.contracts.calendar import CalendarWriteRequest, PrivacyFreeBusyResponse
from agent_suite.contracts.enums import PartyMode, PriorityLevel, TransportMode
from agent_suite.contracts.reviews import ReviewAnalysisReport, ReviewItem
from agent_suite.contracts.travel import BudgetEvaluation, LegCost, PartyConfig
from agent_suite.core.llm_router import LLMRouter


async def _maybe_await(value: Any) -> Any:
    """Ak hodnota vyzerá ako coroutine/awaitable, počká na ňu; inak ju vráti priamo."""
    if inspect.isawaitable(value):
        return await value
    return value


class AdvisoryConnectorProtocol(Protocol):
    def get_safety_status(self, destination: str) -> dict[str, Any]: ...


class RoutingConnectorProtocol(Protocol):
    def estimate_leg(
        self, origin: str, destination: str, round_trip: bool, nights: int
    ) -> Any: ...


class CalendarGuardianProtocol(Protocol):
    def check_availability(
        self, req: CalendarWriteRequest, eta_minutes: int | None = None
    ) -> tuple[PrivacyFreeBusyResponse, Any]: ...


class ReviewAnalystProtocol(Protocol):
    def analyze(self, subject_type: str, reviews: list[ReviewItem]) -> ReviewAnalysisReport: ...


FeederSelectorFn = Callable[[list[dict[str, Any]], PartyConfig], dict[str, Any] | None]
BudgetEvaluatorFn = Callable[[BudgetEvaluation], BudgetEvaluation]


class TravelPlannerAgent:
    """Agent 1: konverzačné upresňovanie filtrov, bezpečnosť, ETA, rozpočet a prepojenie na Agentov 2 a 3."""

    def __init__(
        self,
        llm_router: LLMRouter | None = None,
        routing_connector: RoutingConnectorProtocol | None = None,
        advisory_connector: AdvisoryConnectorProtocol | None = None,
        calendar_guardian: CalendarGuardianProtocol | None = None,
        review_analyst: ReviewAnalystProtocol | None = None,
        feeder_selector: FeederSelectorFn | None = None,
        budget_evaluator: BudgetEvaluatorFn | None = None,
    ) -> None:
        self.llm_router = llm_router
        self.routing_connector = routing_connector
        self.advisory_connector = advisory_connector
        self.calendar_guardian = calendar_guardian
        self.review_analyst = review_analyst
        self.feeder_selector = feeder_selector
        self.budget_evaluator = budget_evaluator

    async def estimate_route_eta(
        self,
        origin: str,
        destination: str,
        *,
        round_trip: bool = True,
        nights: int = 1,
    ) -> int:
        """Odhadne čas prípoju/trasy v minútach cez estimate_leg, fallback estimate_eta_minutes alebo 90."""
        if self.routing_connector is not None:
            estimate_leg = getattr(self.routing_connector, "estimate_leg", None)
            if callable(estimate_leg):
                result = await _maybe_await(
                    estimate_leg(origin, destination, round_trip, nights)
                )
                eta = getattr(result, "eta_minutes", None)
                if eta is None and isinstance(result, dict):
                    eta = result.get("eta_minutes")
                if eta is not None:
                    return max(0, int(eta))

            estimate_eta = getattr(self.routing_connector, "estimate_eta_minutes", None)
            if callable(estimate_eta):
                minutes = await _maybe_await(estimate_eta(origin, destination))
                return max(0, int(minutes))

        if origin.strip().lower() == destination.strip().lower():
            return 0
        return 90

    async def plan_turn(self, user_message: str, current_state: dict[str, Any]) -> TravelPlanOutput:
        """Spracuje konverzačný krok a aktualizuje limity bez straty predchádzajúceho kontextu."""
        state_copy = dict(current_state or {})
        raw_filters = state_copy.get("filters")
        if isinstance(raw_filters, TravelFilterState):
            filters = raw_filters.model_copy(deep=True)
        elif isinstance(raw_filters, dict):
            filters = TravelFilterState.model_validate(raw_filters)
        else:
            filters = TravelFilterState()

        warnings: list[str] = []
        degraded = False

        # 1. Priebežná aktualizácia limitov
        self._apply_message_updates(user_message, filters)

        # 2. Bezpečnostný kontext destinácie (sync aj async)
        safety_status: dict[str, Any] = {}
        if filters.destination:
            get_safety = getattr(self.advisory_connector, "get_safety_status", None)
            if callable(get_safety):
                raw_safety = await _maybe_await(get_safety(filters.destination))
                safety_status = raw_safety if isinstance(raw_safety, dict) else {"raw": raw_safety}
            else:
                degraded = True
                safety_status = {"destination": filters.destination, "status": "unknown_fallback"}
                warnings.append("Chýba AdvisoryConnector; bezpečnostný status je len orientačný.")

        # 3. ETA prípoju
        eta_minutes: int | None = None
        if filters.origin and filters.destination:
            nights = 1
            if filters.start_date and filters.end_date:
                nights = max(1, (filters.end_date - filters.start_date).days)
            eta_minutes = await self.estimate_route_eta(
                filters.origin,
                filters.destination,
                round_trip=True,
                nights=nights,
            )
            if self.routing_connector is None:
                degraded = True
                warnings.append("Chýba RoutingConnector; ETA prípoju je odhadnutá.")

        # 4. Rozpočet a výber prípoja
        budget_eval, budget_degraded, budget_warnings = self._build_budget_evaluation(
            filters=filters,
            state=state_copy,
        )
        degraded = degraded or budget_degraded
        warnings.extend(budget_warnings)

        # 5. Prepojenie na Agenta 2 (Review & Risk)
        review_report: ReviewAnalysisReport | None = None
        reviews_payload = state_copy.get("reviews") or []
        target_name = state_copy.get("lodging_name") or filters.destination
        if target_name and reviews_payload:
            review_items = [
                r if isinstance(r, ReviewItem) else ReviewItem.model_validate(r)
                for r in reviews_payload
            ]
            analyze_fn = getattr(self.review_analyst, "analyze", None)
            if callable(analyze_fn):
                review_report = await _maybe_await(analyze_fn("lodging", review_items))
            else:
                degraded = True
                review_report = ReviewAnalysisReport(target_name=target_name).sync_hard_fail()
                warnings.append("ReviewAnalystAgent nie je injektovaný; report je prázdny.")

        # 6. Prepojenie na Agenta 3 (len cez PrivacyFreeBusyResponse)
        free_busy: PrivacyFreeBusyResponse | None = None
        proposed_write: CalendarWriteRequest | None = None
        if filters.start_date and filters.end_date:
            window_start = datetime.combine(filters.start_date, time.min, tzinfo=timezone.utc)
            window_end = datetime.combine(filters.end_date, time.max, tzinfo=timezone.utc)
            proposed_write = CalendarWriteRequest(
                title=f"Trip: {filters.destination or 'Travel'}",
                start_at=window_start,
                end_at=window_end,
                priority=PriorityLevel.MEDIUM,
                location=filters.destination,
            ).validate_time_range()

            check_fn = getattr(self.calendar_guardian, "check_availability", None)
            if callable(check_fn):
                guardian_result = await _maybe_await(
                    check_fn(proposed_write, eta_minutes=eta_minutes)
                )
                if isinstance(guardian_result, tuple):
                    free_busy = guardian_result[0]
                else:
                    free_busy = guardian_result
            else:
                degraded = True
                free_busy = PrivacyFreeBusyResponse(
                    window_start=window_start,
                    window_end=window_end,
                    is_busy=False,
                    conflict_count=0,
                )
                warnings.append("CalendarGuardianAgent nie je injektovaný; dostupnosť je fallback.")

        # 7. Zhrnutie pre používateľa
        reply = self._format_reply(filters, budget_eval, review_report, free_busy, warnings)

        state_copy["filters"] = filters.model_dump(mode="python")
        state_copy["last_budget_evaluation"] = (
            budget_eval.model_dump(mode="python") if budget_eval else None
        )
        state_copy["degraded_data"] = degraded

        return TravelPlanOutput(
            reply=reply,
            filters=filters,
            estimated_feeder_eta_minutes=eta_minutes,
            safety_status=safety_status,
            budget_evaluation=budget_eval,
            review_report=review_report,
            calendar_free_busy=free_busy,
            proposed_calendar_write=proposed_write,
            degraded_data=degraded,
            warnings=warnings,
            updated_state=state_copy,
        )

    def _apply_message_updates(self, message: str, filters: TravelFilterState) -> None:
        text = message.strip()
        lower = text.lower()

        budget_match = re.search(
            r"(?:limit|rozpočet|rozpocet|max(?:imálne|imalne)?|budget)\D{0,12}(\d+(?:[.,]\d+)?)",
            lower,
        )
        if budget_match:
            raw_num = budget_match.group(1).replace(",", ".")
            try:
                filters.max_budget_eur = Decimal(raw_num)
            except InvalidOperation:
                pass

        if "solo" in lower or "sám" in lower or "sam" in lower:
            filters.party = PartyConfig(mode=PartyMode.SOLO, headcount=1)
        elif "couple" in lower or "pár" in lower or "par" in lower or "dvojica" in lower:
            filters.party = PartyConfig(mode=PartyMode.COUPLE, headcount=2)
        else:
            group_match = re.search(r"(\d+)\s*(?:ľudí|ludi|osôb|osob|ľudia|ludia)", lower)
            if group_match:
                count = max(1, int(group_match.group(1)))
                mode = (
                    PartyMode.SOLO
                    if count == 1
                    else PartyMode.COUPLE if count == 2 else PartyMode.GROUP
                )
                filters.party = PartyConfig(mode=mode, headcount=count)

        dest_match = re.search(
            r"(?:destinácia|destinacia|do)\s+([A-ZÁČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ][a-záäčďéíĺľňóôŕšťúýž]+)",
            text,
        )
        if dest_match:
            filters.destination = dest_match.group(1).strip()

        origin_match = re.search(
            r"(?:z|odkiaľ|odkial|from)\s+([A-ZÁČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ][a-záäčďéíĺľňóôŕšťúýž]+)",
            text,
        )
        if origin_match:
            filters.origin = origin_match.group(1).strip()

        if "vlak" in lower and TransportMode.TRAIN not in filters.preferred_feeder_modes:
            filters.preferred_feeder_modes.append(TransportMode.TRAIN)
        if "bus" in lower and TransportMode.BUS not in filters.preferred_feeder_modes:
            filters.preferred_feeder_modes.append(TransportMode.BUS)

        filters.notes.append(text)

    def _build_budget_evaluation(
        self, filters: TravelFilterState, state: dict[str, Any]
    ) -> tuple[BudgetEvaluation | None, bool, list[str]]:
        warnings: list[str] = []
        degraded = False
        candidates = state.get("candidates") or {}

        feeder_candidates = candidates.get("feeders") or []
        chosen_feeder: dict[str, Any] | None = None
        if feeder_candidates:
            if self.feeder_selector is not None:
                chosen_feeder = self.feeder_selector(feeder_candidates, filters.party)
            else:
                chosen_feeder = feeder_candidates[0]
                degraded = True
                warnings.append("Použitý prvý kandidát prípoja bez select_best_feeder.")

        feeder_cost = LegCost(
            mode=TransportMode(chosen_feeder["mode"])
            if chosen_feeder and "mode" in chosen_feeder
            else TransportMode.TRAIN,
            amount_eur=Decimal(str(chosen_feeder.get("amount_eur", "40.00")))
            if chosen_feeder
            else Decimal("40.00"),
            is_total_for_party=bool(chosen_feeder.get("is_total_for_party", False))
            if chosen_feeder
            else False,
            is_round_trip=bool(chosen_feeder.get("is_round_trip", True))
            if chosen_feeder
            else True,
            is_estimated=chosen_feeder is None,
        )
        if feeder_cost.is_estimated:
            degraded = True
            warnings.append("Chýbajú kandidáti prípoja; použitý fallback odhad.")

        flight_data = candidates.get("main_transport") or {}
        flight_cost = LegCost(
            mode=TransportMode(flight_data["mode"])
            if "mode" in flight_data
            else TransportMode.FLIGHT,
            amount_eur=Decimal(str(flight_data.get("amount_eur", "180.00"))),
            is_total_for_party=bool(flight_data.get("is_total_for_party", False)),
            is_round_trip=bool(flight_data.get("is_round_trip", True)),
            is_estimated="amount_eur" not in flight_data,
        )
        if flight_cost.is_estimated:
            degraded = True
            warnings.append("Chýba cena hlavnej dopravy; použitý fallback odhad.")

        lodging_raw = candidates.get("lodging_total")
        lodging_total = (
            Decimal(str(lodging_raw)) if lodging_raw is not None else Decimal("220.00")
        )
        if lodging_raw is None:
            degraded = True
            warnings.append("Chýba cena ubytovania; použitý fallback odhad.")

        evaluation = BudgetEvaluation(
            party=filters.party,
            feeder_to_airport=feeder_cost,
            main_transport=flight_cost,
            lodging_total=lodging_total,
        ).compute_totals()

        if self.budget_evaluator is not None:
            evaluation = self.budget_evaluator(evaluation)

        if (
            filters.max_budget_eur is not None
            and evaluation.computed_total_eur > filters.max_budget_eur
        ):
            warnings.append(
                f"Celkový súčet {evaluation.computed_total_eur} EUR prekračuje limit {filters.max_budget_eur} EUR."
            )

        return evaluation, degraded, warnings

    def _format_reply(
        self,
        filters: TravelFilterState,
        budget: BudgetEvaluation | None,
        review: ReviewAnalysisReport | None,
        free_busy: PrivacyFreeBusyResponse | None,
        warnings: list[str],
    ) -> str:
        parts = [
            f"Stav: {filters.origin or '?'} -> {filters.destination or '?'}",
            f"Režim: {filters.party.mode.value} ({filters.party.headcount} os.)",
        ]
        if filters.max_budget_eur is not None:
            parts.append(f"Limit: {filters.max_budget_eur} EUR")
        if budget is not None:
            parts.append(f"Súčet: {budget.computed_total_eur} EUR")
        if review is not None and review.has_hard_fail:
            parts.append("POZOR: Agent 2 hlási hard-fail dealbreaker.")
        if free_busy is not None and free_busy.is_busy:
            parts.append(f"Kalendár: kolízia ({free_busy.conflict_count}).")
        if warnings:
            parts.append("Upozornenia: " + " | ".join(warnings))
        return " | ".join(parts)