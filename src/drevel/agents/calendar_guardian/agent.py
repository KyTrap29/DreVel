from __future__ import annotations

import inspect
import uuid
from datetime import date, datetime, time, timedelta, timezone

from drevel.contracts import (
    ApprovalRequest,
    CalendarWriteRequest,
    FreeWindow,
    PriorityLevel,
    PrivacyFreeBusyResponse,
)
from drevel.contracts.calendar import InternalCalendarEvent
from drevel.data import CalendarStorage, RoutingConnector

from .approval_store import ApprovalStore
from .redaction import build_approval_request, build_free_busy_response

_PRIORITY_RANK: dict[PriorityLevel, int] = {
    PriorityLevel.CRITICAL: 4,
    PriorityLevel.HIGH: 3,
    PriorityLevel.MEDIUM: 2,
    PriorityLevel.LOW: 1,
}


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class CalendarGuardianAgent:
    """Agent 3: Správa kalendára, detekcia prekryvu / same-day ETA, voľné okná a Privacy Boundary."""

    def __init__(
        self,
        storage: CalendarStorage,
        approval_store: ApprovalStore,
        *,
        routing_connector: RoutingConnector | None = None,
        default_same_day_eta_minutes: int = 90,
    ) -> None:
        self.storage = storage
        self.approval_store = approval_store
        self.routing_connector = routing_connector
        self.default_same_day_eta_minutes = default_same_day_eta_minutes
        self._last_issued_tokens: dict[str, str] = {}

    def get_last_issued_token(self, action_id: str) -> str | None:
        """Pomocná metóda pre lokálny TUI/orchestrátor v aktuálnom behu (nie v logu/PII)."""
        return self._last_issued_tokens.get(action_id)

    def find_free_windows(
        self,
        *,
        nights: int,
        search_start: date | None = None,
        horizon_days: int = 30,
        max_results: int = 3,
    ) -> list[FreeWindow]:
        """Nájde voľné dátumové okná bez akéhokoľvek PII (vracia iba dátumy)."""
        effective_nights = max(1, nights)
        start_day = search_start or (datetime.now(timezone.utc).date() + timedelta(days=1))
        end_day = start_day + timedelta(days=max(effective_nights + 1, horizon_days))

        range_start = datetime.combine(start_day, time.min, tzinfo=timezone.utc)
        range_end = datetime.combine(end_day, time.max, tzinfo=timezone.utc)
        events = self.storage.list_events_in_range(range_start, range_end)

        busy_days: set[date] = set()
        for ev in events:
            ev_s = _ensure_aware(ev.start)
            ev_e = _ensure_aware(ev.end)
            cur = ev_s.date()
            last = ev_e.date()
            # Polnočný koniec all-day udalosti neblokuje nasledujúci deň
            if ev_e.time() == time.min and ev_e > ev_s:
                last = last - timedelta(days=1)
            while cur <= last:
                busy_days.add(cur)
                cur += timedelta(days=1)

        windows: list[FreeWindow] = []
        cursor = start_day
        needed_days = effective_nights + 1
        while cursor + timedelta(days=effective_nights) <= end_day and len(windows) < max_results:
            span = [cursor + timedelta(days=offset) for offset in range(needed_days)]
            if all(d not in busy_days for d in span):
                windows.append(FreeWindow(start_date=span[0], end_date=span[-1]))
                cursor = span[-1] + timedelta(days=1)
            else:
                cursor += timedelta(days=1)
        return windows

    def propose_event_write(self, req: CalendarWriteRequest) -> ApprovalRequest:
        """Vytvorí auditované schválenie pre zápis novej (nekolidujúcej) udalosti do kalendára."""
        req_start = _ensure_aware(req.start_at)
        req_end = _ensure_aware(req.end_at)
        action_id = f"apr_{uuid.uuid4().hex[:12]}"
        event_date = req_start.date()
        approval_req = ApprovalRequest(
            action_id=action_id,
            event_date=event_date,
            priority=req.priority,
            reason=f"Zápis nového výletu dňa {event_date.isoformat()} do kalendára.",
            proposed_new_start=req_start,
            proposed_new_end=req_end,
            requires_explicit_confirmation=True,
        )
        raw_token = self.approval_store.create_approval(
            approval_req,
            window_start=req_start,
            window_end=req_end,
            conflict_count=0,
            highest_priority=None,
            conflict_event_id=None,
            operation="create_event",
            event_summary=req.title,
        )
        self._last_issued_tokens[action_id] = raw_token
        return approval_req

    async def _estimate_same_day_eta(
        self,
        same_day_events: list[InternalCalendarEvent],
        req: CalendarWriteRequest,
    ) -> int:
        if self.routing_connector is not None and req.location:
            req_start = _ensure_aware(req.start_at)
            events_with_location = [ev for ev in same_day_events if ev.location]
            if events_with_location:
                closest = min(
                    events_with_location,
                    key=lambda ev: abs((_ensure_aware(ev.end) - req_start).total_seconds()),
                )
                raw_result: object = self.routing_connector.estimate_leg(
                    closest.location or "",
                    req.location,
                    round_trip=False,
                    nights=0,
                )
                resolved_result = (
                    await raw_result if inspect.isawaitable(raw_result) else raw_result
                )
                eta = getattr(resolved_result, "eta_minutes", None)
                if eta is not None:
                    return max(0, int(eta))
        return max(0, self.default_same_day_eta_minutes)

    async def check_availability(
        self,
        req: CalendarWriteRequest,
        eta_minutes: int | None = None,
    ) -> tuple[PrivacyFreeBusyResponse, ApprovalRequest | None]:
        req_start = _ensure_aware(req.start_at)
        req_end = _ensure_aware(req.end_at)
        buffer = timedelta(minutes=eta_minutes) if eta_minutes else timedelta(0)
        window_start = req_start - buffer
        window_end = req_end + buffer

        events: list[InternalCalendarEvent] = self.storage.list_events_in_range(
            window_start,
            window_end,
        )

        conflicts = [
            ev
            for ev in events
            if _ensure_aware(ev.start) < window_end and _ensure_aware(ev.end) > window_start
        ]
        eta_buffer_used: int | None = eta_minutes if eta_minutes else None

        # Kolízia v ten istý deň bez priameho prekryvu -> automatické uplatnenie ETA presunu
        if not conflicts and eta_minutes is None:
            day_start = datetime.combine(req_start.date(), time.min, tzinfo=timezone.utc)
            day_end = datetime.combine(req_end.date(), time.max, tzinfo=timezone.utc)
            same_day_events = self.storage.list_events_in_range(day_start, day_end)
            if same_day_events:
                computed_eta = await self._estimate_same_day_eta(same_day_events, req)
                if computed_eta > 0:
                    buffered_start = req_start - timedelta(minutes=computed_eta)
                    buffered_end = req_end + timedelta(minutes=computed_eta)
                    eta_conflicts = [
                        ev
                        for ev in same_day_events
                        if _ensure_aware(ev.start) < buffered_end
                        and _ensure_aware(ev.end) > buffered_start
                    ]
                    if eta_conflicts:
                        window_start = buffered_start
                        window_end = buffered_end
                        conflicts = eta_conflicts
                        eta_buffer_used = computed_eta

        response = build_free_busy_response(window_start, window_end, conflicts)
        if not conflicts:
            return response, None

        highest_conflict = max(conflicts, key=lambda ev: _PRIORITY_RANK[ev.priority])
        action_id = f"apr_{uuid.uuid4().hex[:12]}"

        approval_req = build_approval_request(
            action_id=action_id,
            conflict=highest_conflict,
            requested_start=window_start,
            requested_end=window_end,
            eta_buffer_minutes=eta_buffer_used,
        )

        raw_token = self.approval_store.create_approval(
            approval_req,
            window_start=window_start,
            window_end=window_end,
            conflict_count=len(conflicts),
            highest_priority=(
                response.highest_conflict_priority.value
                if response.highest_conflict_priority
                else None
            ),
            conflict_event_id=highest_conflict.event_id,
            operation="reschedule_conflict",
            event_summary=None,
        )
        self._last_issued_tokens[action_id] = raw_token

        return response, approval_req

    async def apply_approved_change(
        self,
        approval_id: str,
        approval_token: str,
    ) -> PrivacyFreeBusyResponse:
        stored = self.approval_store.consume_approval(approval_id, approval_token)
        upsert = getattr(self.storage, "upsert_event", None)

        if (
            stored.operation == "create_event"
            and stored.request.proposed_new_start is not None
            and stored.request.proposed_new_end is not None
        ):
            if callable(upsert):
                upsert(
                    InternalCalendarEvent(
                        event_id=f"trip-{stored.action_id}",
                        start=stored.request.proposed_new_start,
                        end=stored.request.proposed_new_end,
                        priority=stored.request.priority,
                        title=stored.event_summary or "Scheduled Trip",
                    )
                )
        elif (
            stored.request.priority != PriorityLevel.CRITICAL
            and stored.request.proposed_new_start is not None
            and stored.request.proposed_new_end is not None
        ):
            reschedule = getattr(self.storage, "reschedule_event", None)
            rescheduled = False
            if stored.conflict_event_id and callable(reschedule):
                rescheduled = bool(
                    reschedule(
                        stored.conflict_event_id,
                        stored.request.proposed_new_start,
                        stored.request.proposed_new_end,
                    )
                )
            if not rescheduled and callable(upsert):
                upsert(
                    InternalCalendarEvent(
                        event_id=f"approved-{stored.action_id}",
                        start=stored.request.proposed_new_start,
                        end=stored.request.proposed_new_end,
                        priority=stored.request.priority,
                        title="Scheduled Event",
                    )
                )

        highest_prio = (
            PriorityLevel(stored.highest_priority)
            if stored.highest_priority is not None
            else None
        )

        # Pri schválení je v audit/potvrdzovacej odpovedi zachovaný dátum akcie
        # (stored.request.event_date), bez názvu, lokality a účastníkov.
        return PrivacyFreeBusyResponse(
            window_start=stored.window_start,
            window_end=stored.window_end,
            is_busy=stored.conflict_count > 0,
            highest_conflict_priority=highest_prio,
            conflict_count=stored.conflict_count,
        )
