from __future__ import annotations

import calendar
import inspect
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from pydantic import BaseModel

from drevel.agents.travel_planner.budget import (
    BudgetPolicyConfig,
    FeederOption,
    evaluate_budget,
    select_best_feeder,
)
from drevel.agents.travel_planner.schemas import TravelFilterState, TravelPlanOutput
from drevel.contracts.calendar import (
    CalendarWriteRequest,
    FreeWindow,
    PrivacyFreeBusyResponse,
)
from drevel.contracts.enums import PartyMode, PriorityLevel, TransportMode
from drevel.contracts.reviews import ReviewAnalysisReport, ReviewItem
from drevel.contracts.travel import (
    BudgetEvaluation,
    LegCost,
    LodgingOption,
    PartyConfig,
    SourceCitation,
)
from drevel.core.llm_router import LLMRouter
from drevel.data.hubs import normalize_city_name
from drevel.data.protocols import AdvisoryConnector, RoutingConnector


async def _maybe_await(value: Any) -> Any:
    """Ak hodnota vyzerá ako coroutine/awaitable, počká na ňu; inak ju vráti priamo."""
    if inspect.isawaitable(value):
        return await value
    return value


class CalendarGuardianProtocol(Protocol):
    def check_availability(
        self, req: CalendarWriteRequest, eta_minutes: int | None = None
    ) -> tuple[PrivacyFreeBusyResponse, Any]: ...


class ReviewAnalystProtocol(Protocol):
    def analyze(self, subject_type: str, reviews: list[ReviewItem]) -> ReviewAnalysisReport: ...


class _NLPFilterPatch(BaseModel):
    """Voliteľný patch filtrov extrahovaný cez LLM (fallback je deterministický regex)."""

    origin: str | None = None
    destination: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    semester_context: str | None = None
    avoid_exam_periods: bool | None = None


FeederSelectorFn = Callable[[list[dict[str, Any]], PartyConfig], dict[str, Any] | None]
BudgetEvaluatorFn = Callable[[BudgetEvaluation], BudgetEvaluation]

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_SK_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_CITY_PART = r"[A-ZÁČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ][a-záäčďéíĺľňóôŕšťúýž-]+(?:\s+[A-ZÁČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ][a-záäčďéíĺľňóôŕšťúýž-]+)?"
_ARROW_ROUTE_RE = re.compile(rf"(?<!\w)({_CITY_PART})\s*(?:->|→|=>)\s*({_CITY_PART})")

_MONTH_PATTERNS: tuple[tuple[int, re.Pattern[str]], ...] = (
    (1, re.compile(r"(?<!\w)(?:januar\w*|january)(?!\w)")),
    (2, re.compile(r"(?<!\w)(?:februar\w*|february)(?!\w)")),
    (3, re.compile(r"(?<!\w)(?:marec|marc[aeiou]\w*|march)(?!\w)")),
    (4, re.compile(r"(?<!\w)(?:april\w*)(?!\w)")),
    (5, re.compile(r"(?<!\w)(?:maj|maja|maji|may)(?!\w)")),
    (6, re.compile(r"(?<!\w)(?:jun|juna|juni|june)(?!\w)")),
    (7, re.compile(r"(?<!\w)(?:jul|jula|juli|july)(?!\w)")),
    (8, re.compile(r"(?<!\w)(?:august\w*)(?!\w)")),
    (9, re.compile(r"(?<!\w)(?:septemb\w*|september)(?!\w)")),
    (10, re.compile(r"(?<!\w)(?:oktob\w*|october)(?!\w)")),
    (11, re.compile(r"(?<!\w)(?:novemb\w*|november)(?!\w)")),
    (12, re.compile(r"(?<!\w)(?:decemb\w*|december)(?!\w)")),
)


def _resolve_month_window(
    target_month: int,
    target_year: int | None = None,
    *,
    today: date | None = None,
) -> tuple[date, int]:
    """Vráti (start_date, horizon_days) pokrývajúce najbližší výskyt daného mesiaca."""
    ref = today or datetime.now(timezone.utc).date()
    if target_year is not None:
        year = target_year
    elif target_month >= ref.month:
        year = ref.year
    else:
        year = ref.year + 1

    month_start = date(year, target_month, 1)
    if year == ref.year and target_month == ref.month:
        month_start = max(month_start, ref + timedelta(days=1))
    last_day = calendar.monthrange(year, target_month)[1]
    month_end = date(year, target_month, last_day)
    if month_end < month_start:
        year += 1
        month_start = date(year, target_month, 1)
        last_day = calendar.monthrange(year, target_month)[1]
        month_end = date(year, target_month, last_day)
    horizon_days = max(1, (month_end - month_start).days)
    return month_start, horizon_days


class TravelPlannerAgent:
    """Agent 1: konverzačné upresňovanie filtrov, vyhľadávanie spojov/hotelov, rozpočet a prepojenie."""

    def __init__(
        self,
        llm_router: LLMRouter | None = None,
        routing_connector: RoutingConnector | None = None,
        advisory_connector: AdvisoryConnector | None = None,
        calendar_guardian: CalendarGuardianProtocol | None = None,
        review_analyst: ReviewAnalystProtocol | None = None,
        feeder_selector: FeederSelectorFn | None = None,
        budget_evaluator: BudgetEvaluatorFn | None = None,
        budget_policy: BudgetPolicyConfig | None = None,
        travel_search: Any | None = None,
        free_window_horizon_days: int = 30,
    ) -> None:
        self.llm_router = llm_router
        self.routing_connector = routing_connector
        self.advisory_connector = advisory_connector
        self.calendar_guardian = calendar_guardian
        self.review_analyst = review_analyst
        self.feeder_selector = feeder_selector
        self.budget_evaluator = budget_evaluator
        self.budget_policy = budget_policy or BudgetPolicyConfig()
        self.travel_search = travel_search
        self.free_window_horizon_days = free_window_horizon_days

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

    async def plan_turn(
        self,
        user_message: str,
        current_state: dict[str, Any],
        *,
        run_subagents: bool = True,
    ) -> TravelPlanOutput:
        """Spracuje konverzačný krok a aktualizuje limity bez straty predchádzajúceho kontextu."""
        state_copy = dict(current_state or {})
        raw_filters = state_copy.get("filters")
        if isinstance(raw_filters, TravelFilterState):
            filters = raw_filters.model_copy(deep=True)
        elif isinstance(raw_filters, dict):
            filters = TravelFilterState.model_validate(raw_filters)
        else:
            filters = TravelFilterState()

        prev_origin = normalize_city_name(filters.origin or "")
        prev_dest = normalize_city_name(filters.destination or "")
        prev_nights = filters.nights
        prev_headcount = filters.party.headcount
        prev_rt = filters.round_trip
        prev_month = filters.target_month

        warnings: list[str] = []
        degraded = False
        checked_sources: list[SourceCitation] = []
        fetched_reviews: list[ReviewItem] = []
        suggested_free_windows: list[FreeWindow] = []

        # 1. Priebežná deterministická aktualizácia limitov + voliteľný LLM patch
        self._apply_message_updates(user_message, filters)
        await self._apply_llm_updates(user_message, filters)

        # Ak sa zmenila trasa/počet nocí/počet osôb/smer/mesiac, zahoď zastaraných kandidátov
        route_or_scope_changed = (
            normalize_city_name(filters.origin or "") != prev_origin
            or normalize_city_name(filters.destination or "") != prev_dest
            or filters.nights != prev_nights
            or filters.party.headcount != prev_headcount
            or filters.round_trip != prev_rt
            or filters.target_month != prev_month
        )
        if route_or_scope_changed and self.travel_search is not None:
            state_copy.pop("candidates", None)
            state_copy.pop("lodging_options", None)
            state_copy.pop("lodging_options_reviews", None)

        # 1a. Upozornenie na termín v minulosti (živé API nepodporuje minulé dátumy)
        today_utc = datetime.now(timezone.utc).date()
        is_past_date = filters.start_date is not None and filters.start_date < today_utc
        if is_past_date and filters.start_date is not None:
            warnings.append(
                f"Zvolený termín ({filters.start_date.isoformat()}) je v minulosti; "
                "živé ceny letov a hotelov sa pre minulé dátumy nevyhľadávajú."
            )

        # 1b. Vyhľadávanie spojov, letov, hotelov a overených zdrojov cez travel_search
        if self.travel_search is not None and not state_copy.get("candidates") and filters.destination:
            search_fn = getattr(self.travel_search, "search_trip", None)
            if callable(search_fn):
                search_start = None if is_past_date else filters.start_date
                search_end = None if is_past_date else filters.end_date
                lookup_nights = filters.nights or 3
                if (
                    search_start is None
                    and not is_past_date
                    and self.calendar_guardian is not None
                    and callable(getattr(self.calendar_guardian, "find_free_windows", None))
                ):
                    if filters.target_month is not None:
                        win_start, win_horizon = _resolve_month_window(
                            filters.target_month,
                            filters.target_year,
                        )
                        suggested_free_windows = self.calendar_guardian.find_free_windows(
                            nights=lookup_nights,
                            search_start=win_start,
                            horizon_days=win_horizon,
                        )
                    else:
                        suggested_free_windows = self.calendar_guardian.find_free_windows(
                            nights=lookup_nights,
                            horizon_days=self.free_window_horizon_days,
                        )
                    if suggested_free_windows:
                        search_start = suggested_free_windows[0].start_date
                        search_end = suggested_free_windows[0].end_date

                search_res = await _maybe_await(
                    search_fn(
                        origin=filters.origin or "",
                        destination=filters.destination,
                        start_date=search_start,
                        end_date=search_end,
                        nights=lookup_nights,
                        party=filters.party,
                        round_trip=filters.round_trip,
                        max_budget_eur=filters.max_budget_eur,
                    )
                )
                if (
                    filters.start_date is None
                    and search_start is not None
                    and search_end is not None
                    and getattr(search_res, "used_live_api", False)
                ):
                    warnings.append(
                        f"Živé ceny vyhľadané pre 1. voľný termín z kalendára: "
                        f"{search_start.isoformat()} – {search_end.isoformat()}."
                    )
                candidates_new: dict[str, Any] = {}
                if getattr(search_res, "feeders", None):
                    candidates_new["feeders"] = search_res.feeders
                if getattr(search_res, "main_transport", None) is not None:
                    candidates_new["main_transport"] = search_res.main_transport
                if getattr(search_res, "lodging_total", None) is not None:
                    candidates_new["lodging_total"] = str(search_res.lodging_total)
                if candidates_new:
                    state_copy["candidates"] = candidates_new
                if getattr(search_res, "lodging_name", None):
                    state_copy["lodging_name"] = search_res.lodging_name
                raw_lodging_opts = list(getattr(search_res, "lodging_options", []) or [])
                if raw_lodging_opts:
                    opts_clean: list[dict[str, Any]] = []
                    opts_reviews: dict[str, list[dict[str, Any]]] = {}
                    for raw_opt in raw_lodging_opts:
                        opt_copy = dict(raw_opt)
                        opt_revs = opt_copy.pop("reviews", []) or []
                        opt_id = str(opt_copy.get("option_id") or f"opt-{len(opts_clean) + 1}")
                        opt_copy["option_id"] = opt_id
                        opts_reviews[opt_id] = list(opt_revs)
                        opts_clean.append(LodgingOption.model_validate(opt_copy).model_dump(mode="json"))
                    state_copy["lodging_options"] = opts_clean
                    state_copy["lodging_options_reviews"] = opts_reviews
                checked_sources = list(getattr(search_res, "sources", []) or [])
                fetched_reviews = list(getattr(search_res, "reviews", []) or [])
                if fetched_reviews and not state_copy.get("reviews"):
                    state_copy["reviews"] = [r.model_dump(mode="json") for r in fetched_reviews]
                for w in list(getattr(search_res, "warnings", []) or []):
                    if w not in warnings:
                        warnings.append(w)
                state_copy["checked_sources"] = [s.model_dump(mode="json") for s in checked_sources]
        elif state_copy.get("checked_sources"):
            checked_sources = [
                s if isinstance(s, SourceCitation) else SourceCitation.model_validate(s)
                for s in state_copy["checked_sources"]
            ]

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
        nights = filters.nights or 1
        if filters.start_date and filters.end_date:
            nights = max(1, (filters.end_date - filters.start_date).days)
            filters.nights = nights
        if filters.origin and filters.destination:
            cand_feeders = (state_copy.get("candidates") or {}).get("feeders") or []
            if cand_feeders and cand_feeders[0].get("duration_min") is not None:
                eta_minutes = max(0, int(cand_feeders[0]["duration_min"]))
            else:
                eta_minutes = await self.estimate_route_eta(
                    filters.origin,
                    filters.destination,
                    round_trip=filters.round_trip,
                    nights=nights,
                )
            if self.routing_connector is None and not cand_feeders:
                degraded = True
                warnings.append("Chýba RoutingConnector; ETA prípoju je odhadnutá.")

        # 4. Rozpočet a výber prípoja (deterministický budget.py)
        budget_eval, budget_degraded, budget_warnings = self._build_budget_evaluation(
            filters=filters,
            state=state_copy,
            nights=nights,
            sources=checked_sources,
        )
        degraded = degraded or budget_degraded
        for w in budget_warnings:
            if w not in warnings:
                warnings.append(w)

        # 5. Prepojenie na Agenta 2 (Review & Risk) - len ak run_subagents=True
        review_report: ReviewAnalysisReport | None = None
        if run_subagents:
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

            if run_subagents:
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

        # 7. Zhrnutie pre používateľa (prirodzená odpoveď cez LLM bez PII, fallback na deterministický výstup)
        deterministic_reply = self._format_reply(
            filters, budget_eval, review_report, free_busy, warnings
        )
        reply = await self._compose_natural_reply(
            user_message=user_message,
            filters=filters,
            budget=budget_eval,
            review=review_report,
            free_busy=free_busy,
            safety_status=safety_status,
            warnings=warnings,
            fallback_reply=deterministic_reply,
        )

        state_copy["filters"] = filters.model_dump(mode="python")
        state_copy["last_budget_evaluation"] = (
            budget_eval.model_dump(mode="python") if budget_eval else None
        )
        state_copy["degraded_data"] = degraded

        lodging_options = [
            o if isinstance(o, LodgingOption) else LodgingOption.model_validate(o)
            for o in (state_copy.get("lodging_options") or [])
        ]

        return TravelPlanOutput(
            reply=reply,
            filters=filters,
            estimated_feeder_eta_minutes=eta_minutes,
            safety_status=safety_status,
            budget_evaluation=budget_eval,
            review_report=review_report,
            calendar_free_busy=free_busy,
            proposed_calendar_write=proposed_write,
            checked_sources=checked_sources,
            fetched_reviews=fetched_reviews,
            lodging_options=lodging_options,
            suggested_free_windows=suggested_free_windows,
            degraded_data=degraded,
            warnings=warnings,
            updated_state=state_copy,
        )

    async def _apply_llm_updates(self, message: str, filters: TravelFilterState) -> None:
        """Voliteľne doplní chýbajúce polia (origin/destination/dates/semester) cez LLM."""
        if self.llm_router is None:
            return
        if filters.origin and filters.destination and filters.start_date and filters.end_date:
            return
        generate_fn = getattr(self.llm_router, "generate", None)
        if not callable(generate_fn):
            return

        prompt = (
            "Extrahuj cestovné filtre z textu ako JSON (polia: origin, destination, "
            "start_date, end_date, semester_context, avoid_exam_periods). "
            "Čo nie je v texte, nechaj null.\n"
            f"Text: {message}"
        )
        result = await _maybe_await(
            generate_fn(
                prompt,
                schema=_NLPFilterPatch,
                allow_fallback=True,
                fallback_factory=lambda: None,
            )
        )
        parsed = getattr(result, "parsed", None)
        if not isinstance(parsed, _NLPFilterPatch):
            return
        if not filters.origin and parsed.origin:
            filters.origin = parsed.origin.strip()
        if not filters.destination and parsed.destination:
            filters.destination = parsed.destination.strip()
        if filters.start_date is None and parsed.start_date is not None:
            filters.start_date = parsed.start_date
        if filters.end_date is None and parsed.end_date is not None:
            filters.end_date = parsed.end_date
        if not filters.semester_context and parsed.semester_context:
            filters.semester_context = parsed.semester_context.strip()
        if parsed.avoid_exam_periods is True:
            filters.avoid_exam_periods = True

    def _apply_message_updates(self, message: str, filters: TravelFilterState) -> None:
        text = message.strip()
        lower = text.lower()

        # 1. Rozpočet (s kľúčovým slovom alebo samostatná suma '400 eur' / '400 €')
        budget_match = re.search(
            r"(?:limit|rozpočet|rozpocet|max(?:imálne|imalne)?|budget)\D{0,12}(\d+(?:[.,]\d+)?)",
            lower,
        )
        if not budget_match:
            budget_match = re.search(
                r"(?<!\w)(\d+(?:[.,]\d+)?)\s*(?:eur|euro|€)(?!\w)",
                lower,
            )
        if budget_match:
            raw_num = budget_match.group(1).replace(",", ".")
            try:
                filters.max_budget_eur = Decimal(raw_num)
            except InvalidOperation:
                pass

        # 2. Skupina (číselný počet vrátane 'osoba'/'osoby' má prioritu)
        group_match = re.search(
            r"(?<!\w)(\d+)\s*(?:ľudí|ludi|osôb|osob|osoby|osoba|osobe|ľudia|ludia|cestujúc\w*|people|persons)(?!\w)",
            lower,
        )
        if group_match:
            count = max(1, int(group_match.group(1)))
            mode = (
                PartyMode.SOLO
                if count == 1
                else PartyMode.COUPLE if count == 2 else PartyMode.GROUP
            )
            filters.party = PartyConfig(mode=mode, headcount=count)
        elif re.search(r"(?<!\w)(?:solo|sám|sam|sama|osamote)(?!\w)", lower):
            filters.party = PartyConfig(mode=PartyMode.SOLO, headcount=1)
        elif re.search(r"(?<!\w)(?:couple|pár|par|dvojic[auy]|dvaja|dve)(?!\w)", lower):
            filters.party = PartyConfig(mode=PartyMode.COUPLE, headcount=2)

        # 3. Trasa: najprv šípková syntax (napr. 'Presov -> Rim'), potom 'z'/'do'
        arrow_match = _ARROW_ROUTE_RE.search(text)
        if arrow_match:
            filters.origin = arrow_match.group(1).strip()
            filters.destination = arrow_match.group(2).strip()
        else:
            dest_match = re.search(
                rf"(?<!\w)(?:destinácia|destinacia|do|to)\s+({_CITY_PART})",
                text,
            )
            if dest_match:
                filters.destination = dest_match.group(1).strip()

            origin_match = re.search(
                rf"(?<!\w)(?:z|zo|odkiaľ|odkial|from)\s+({_CITY_PART})",
                text,
            )
            if origin_match:
                filters.origin = origin_match.group(1).strip()

        # 4. Počet nocí / dní (napr. '3 noci' alebo '4 dni' -> 3 noci)
        nights_match = re.search(r"(?<!\w)(\d+)\s*(?:noc|noci|nocí|nights?)(?!\w)", lower)
        if nights_match:
            filters.nights = max(1, int(nights_match.group(1)))
        else:
            days_match = re.search(r"(?<!\w)(\d+)\s*(?:dni|dní|deň|den|days?)(?!\w)", lower)
            if days_match:
                filters.nights = max(1, int(days_match.group(1)) - 1)

        # 4b. Názov mesiaca (SK/EN, napr. 'februar' -> target_month=2)
        ascii_lower = normalize_city_name(lower)
        matched_month: int | None = None
        for m_num, m_pat in _MONTH_PATTERNS:
            if m_pat.search(ascii_lower):
                matched_month = m_num
                break
        if matched_month is not None:
            if filters.target_month != matched_month:
                filters.start_date = None
                filters.end_date = None
            filters.target_month = matched_month
            year_match = re.search(r"\b(202[6-9]|203[0-5])\b", text)
            if year_match:
                filters.target_year = int(year_match.group(1))

        # 5. Spiatočná vs jednosmerná cesta
        if re.search(r"(?:spiatočn\w*|spiatocn\w*|tam\s+aj\s+späť|tam\s+aj\s+spat|round[\s-]*trip)", lower):
            filters.round_trip = True
        elif re.search(r"(?:jednosmern\w*|one[\s-]*way)", lower):
            filters.round_trip = False

        # 6. Dátumy (ISO YYYY-MM-DD a slovenské DD.MM.YYYY)
        parsed_dates: list[tuple[int, date]] = []
        for m in _ISO_DATE_RE.finditer(text):
            try:
                parsed_dates.append(
                    (m.start(), date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
                )
            except ValueError:
                continue
        for m in _SK_DATE_RE.finditer(text):
            try:
                parsed_dates.append(
                    (m.start(), date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
                )
            except ValueError:
                continue
        parsed_dates.sort(key=lambda pair: pair[0])
        dates_only = [d for _, d in parsed_dates]
        if len(dates_only) >= 2:
            filters.start_date = dates_only[0]
            filters.end_date = max(dates_only[0], dates_only[1])
            filters.nights = max(1, (filters.end_date - filters.start_date).days)
        elif len(dates_only) == 1:
            if filters.nights:
                filters.start_date = dates_only[0]
                filters.end_date = dates_only[0] + timedelta(days=filters.nights)
            elif filters.start_date is None:
                filters.start_date = dates_only[0]
                filters.end_date = dates_only[0]
        elif filters.start_date is not None and filters.nights and filters.end_date is None:
            filters.end_date = filters.start_date + timedelta(days=filters.nights)

        # 7. Semestrálny kontext
        if re.search(r"(?<!\w)zimn[ýy]\s+semester(?!\w)", lower):
            filters.semester_context = "winter_semester"
        elif re.search(r"(?<!\w)letn[ýy]\s+semester(?!\w)", lower):
            filters.semester_context = "summer_semester"
        elif re.search(r"(?<!\w)(?:skúškov\w*|skuskov\w*)(?!\w)", lower):
            filters.semester_context = "exam_period"
        elif re.search(r"(?<!\w)(?:cez\s+)?(?:prázdnin\w*|prazdnin\w*)(?!\w)", lower):
            filters.semester_context = "holiday"
        elif re.search(r"(?<!\w)semester\w*(?!\w)", lower) and filters.semester_context is None:
            filters.semester_context = "semester"

        if re.search(
            r"(?:mimo\s+skúškov\w*|mimo\s+skuskov\w*|bez\s+skúš\w*|bez\s+skus\w*|po\s+skúškach|po\s+skuskach|avoid\s+exam)",
            lower,
        ):
            filters.avoid_exam_periods = True

        # 8. Preferovaný prípoj
        if re.search(r"(?<!\w)vlak\w*(?!\w)", lower) and TransportMode.TRAIN not in filters.preferred_feeder_modes:
            filters.preferred_feeder_modes.append(TransportMode.TRAIN)
        if re.search(r"(?<!\w)(?:bus|autobus\w*)(?!\w)", lower) and TransportMode.BUS not in filters.preferred_feeder_modes:
            filters.preferred_feeder_modes.append(TransportMode.BUS)

        filters.notes.append(text)

    def _build_budget_evaluation(
        self,
        filters: TravelFilterState,
        state: dict[str, Any],
        *,
        nights: int = 1,
        sources: list[SourceCitation] | None = None,
    ) -> tuple[BudgetEvaluation | None, bool, list[str]]:
        warnings: list[str] = []
        degraded = False
        candidates = state.get("candidates") or {}

        feeder_candidates = candidates.get("feeders") or []
        chosen_feeder_leg: LegCost | None = None
        if feeder_candidates:
            if self.feeder_selector is not None:
                chosen_dict = self.feeder_selector(feeder_candidates, filters.party)
                if chosen_dict is not None:
                    chosen_feeder_leg = LegCost(
                        mode=TransportMode(chosen_dict["mode"])
                        if "mode" in chosen_dict
                        else TransportMode.TRAIN,
                        amount_eur=Decimal(str(chosen_dict.get("amount_eur", "40.00"))),
                        is_total_for_party=bool(chosen_dict.get("is_total_for_party", False)),
                        is_round_trip=bool(chosen_dict.get("is_round_trip", True)),
                        provider=chosen_dict.get("provider"),
                        source_url=chosen_dict.get("source_url"),
                        is_estimated=bool(chosen_dict.get("is_estimated", False)),
                    )
            else:
                leg_options: list[LegCost] = []
                meta_options: list[FeederOption] = []
                for item in feeder_candidates:
                    leg = LegCost(
                        mode=TransportMode(item["mode"])
                        if "mode" in item
                        else TransportMode.TRAIN,
                        amount_eur=Decimal(str(item.get("amount_eur", "40.00"))),
                        is_total_for_party=bool(item.get("is_total_for_party", False)),
                        is_round_trip=bool(item.get("is_round_trip", True)),
                        provider=item.get("provider"),
                        source_url=item.get("source_url"),
                        is_estimated=bool(item.get("is_estimated", False)),
                    )
                    leg_options.append(leg)
                    dur = item.get("duration_min", item.get("eta_minutes"))
                    if dur is not None:
                        meta_options.append(
                            FeederOption(
                                leg=leg,
                                duration_min=max(0, int(dur)),
                                transfers=max(0, int(item.get("transfers", 0))),
                            )
                        )
                chosen_feeder_leg = select_best_feeder(
                    leg_options,
                    round_trip=True,
                    nights=nights,
                    party=filters.party,
                    option_metadata=meta_options or None,
                    max_extra_duration_min=self.budget_policy.max_extra_duration_min,
                    vo_t_eur_per_hour=self.budget_policy.vo_t_eur_per_hour,
                )

        if chosen_feeder_leg is None:
            chosen_feeder_leg = LegCost(
                mode=TransportMode.TRAIN,
                amount_eur=Decimal("40.00"),
                is_total_for_party=False,
                is_round_trip=True,
                is_estimated=True,
            )
            degraded = True
            warnings.append("Chýbajú kandidáti prípoja; použitý fallback odhad.")

        flight_data = candidates.get("main_transport") or {}
        flight_cost = LegCost(
            mode=TransportMode(flight_data["mode"])
            if "mode" in flight_data
            else TransportMode.FLIGHT,
            amount_eur=Decimal(str(flight_data.get("amount_eur", "180.00"))),
            is_total_for_party=bool(flight_data.get("is_total_for_party", False)),
            is_round_trip=bool(flight_data.get("is_round_trip", filters.round_trip)),
            provider=flight_data.get("provider"),
            source_url=flight_data.get("source_url"),
            is_estimated=bool(flight_data.get("is_estimated", "amount_eur" not in flight_data)),
        )
        if "amount_eur" not in flight_data:
            degraded = True
            warnings.append("Chýba cena hlavnej dopravy; použitý fallback odhad.")

        lodging_raw = candidates.get("lodging_total")
        lodging_total = (
            Decimal(str(lodging_raw)) if lodging_raw is not None else Decimal("220.00")
        )
        if lodging_raw is None:
            degraded = True
            warnings.append("Chýba cena ubytovania; použitý fallback odhad.")

        lodging_leg = LegCost(
            mode=TransportMode.OTHER,
            amount_eur=lodging_total,
            is_total_for_party=True,
            is_round_trip=True,
            is_estimated=lodging_raw is None,
        )

        evaluation = evaluate_budget(
            party=filters.party,
            nights=nights,
            feeder=chosen_feeder_leg,
            flight=flight_cost,
            lodging=lodging_leg,
            flight_limit=None,
            total_limit=None,
            policy=self.budget_policy,
        )
        if sources:
            evaluation = evaluation.model_copy(update={"sources": list(sources)})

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
        if filters.nights is not None:
            parts.append(f"Noci: {filters.nights}")
        parts.append("Spiatočná" if filters.round_trip else "Jednosmerná")
        if filters.start_date and filters.end_date:
            parts.append(f"Termín: {filters.start_date.isoformat()} - {filters.end_date.isoformat()}")
        elif filters.target_month is not None:
            yr = str(filters.target_year) if filters.target_year else "najbližší"
            parts.append(f"Mesiac: {filters.target_month:02d} ({yr})")
        if filters.semester_context:
            parts.append(f"Kontext: {filters.semester_context}")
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

    async def _compose_natural_reply(
        self,
        *,
        user_message: str,
        filters: TravelFilterState,
        budget: BudgetEvaluation | None,
        review: ReviewAnalysisReport | None,
        free_busy: PrivacyFreeBusyResponse | None,
        safety_status: dict[str, Any],
        warnings: list[str],
        fallback_reply: str,
    ) -> str:
        """Vygeneruje prirodzenú odpoveď agenta zo štruktúrovaných faktov (bez PII z kalendára)."""
        if self.llm_router is None:
            return fallback_reply
        generate_fn = getattr(self.llm_router, "generate", None)
        if not callable(generate_fn):
            return fallback_reply

        facts: list[str] = [
            f"Trasa: {filters.origin or '?'} -> {filters.destination or '?'}",
            f"Skupina: {filters.party.mode.value} ({filters.party.headcount} os.)",
            f"Typ cesty: {'spiatočná' if filters.round_trip else 'jednosmerná'}",
        ]
        if filters.nights is not None:
            facts.append(f"Počet nocí: {filters.nights}")
        if filters.start_date and filters.end_date:
            facts.append(f"Termín: {filters.start_date.isoformat()} až {filters.end_date.isoformat()}")
        elif filters.target_month is not None:
            facts.append(f"Cieľový mesiac: {filters.target_month:02d}")
        if filters.max_budget_eur is not None:
            facts.append(f"Rozpočtový limit: {filters.max_budget_eur} EUR")
        if budget is not None:
            facts.append(
                f"Rozpočet spolu: {budget.computed_total_eur} EUR "
                f"({budget.per_person_eur} EUR/os., odhad={budget.degraded_data})"
            )
        if safety_status and safety_status.get("level"):
            facts.append(
                f"Bezpečnosť destinácie: {safety_status.get('level')} "
                f"({safety_status.get('summary') or ''})".strip()
            )
        if review is not None:
            facts.append(
                f"Recenzie: hard_fail={review.has_hard_fail}, "
                f"plusy={len(review.pros)}, mínusy={len(review.cons)}"
            )
        if free_busy is not None:
            facts.append(
                f"Kalendár (bez PII): obsadené={free_busy.is_busy}, kolízie={free_busy.conflict_count}"
            )
        if warnings:
            facts.append("Upozornenia: " + "; ".join(warnings))

        prompt = (
            "Si užitočný cestovný asistent. Na základe nasledujúcich overených faktov napíš "
            "stručnú, prirodzenú odpoveď (2–4 vety) v rovnakom jazyku ako správa používateľa "
            "(slovenčina alebo angličtina). Nevymýšľaj žiadne ceny ani fakty navyše. "
            "Ak je prekročený limit, termín v minulosti, kolízia v kalendári alebo hard-fail "
            "v recenziách, jasne to zdôrazni.\n"
            f"Správa používateľa: {user_message}\n"
            "Overené fakty:\n- " + "\n- ".join(facts)
        )
        try:
            result = await _maybe_await(
                generate_fn(
                    prompt,
                    schema=None,
                    allow_fallback=True,
                    use_cache=True,
                    privacy_sensitive=False,
                )
            )
        except Exception:
            return fallback_reply

        if getattr(result, "used_fallback", True):
            return fallback_reply
        content = str(getattr(result, "content", "") or "").strip()
        if not content or content == "{}":
            return fallback_reply
        return content
