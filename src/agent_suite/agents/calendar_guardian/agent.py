from __future__ import annotations

import uuid
from datetime import timedelta

from agent_suite.contracts import (
    ApprovalRequest,
    CalendarWriteRequest,
    PriorityLevel,
    PrivacyFreeBusyResponse,
)
from agent_suite.contracts.calendar import InternalCalendarEvent
from agent_suite.data import CalendarStorage

from .approval_store import ApprovalStore
from .redaction import build_approval_request, build_free_busy_response

_PRIORITY_RANK: dict[PriorityLevel, int] = {
    PriorityLevel.CRITICAL: 4,
    PriorityLevel.HIGH: 3,
    PriorityLevel.MEDIUM: 2,
    PriorityLevel.LOW: 1,
}


class CalendarGuardianAgent:
    """Agent 3: Správa kalendára, detekcia prekryvu a prísna Privacy Boundary."""

    def __init__(
        self,
        storage: CalendarStorage,
        approval_store: ApprovalStore,
    ) -> None:
        self.storage = storage
        self.approval_store = approval_store
        self._last_issued_tokens: dict[str, str] = {}

    def get_last_issued_token(self, action_id: str) -> str | None:
        """Pomocná metóda pre lokálny TUI/orchestrátor v aktuálnom behu (nie v logu/PII)."""
        return self._last_issued_tokens.get(action_id)

    async def check_availability(
        self,
        req: CalendarWriteRequest,
        eta_minutes: int | None = None,
    ) -> tuple[PrivacyFreeBusyResponse, ApprovalRequest | None]:
        buffer = timedelta(minutes=eta_minutes) if eta_minutes else timedelta(0)
        window_start = req.start_at - buffer
        window_end = req.end_at + buffer

        events: list[InternalCalendarEvent] = self.storage.list_events_in_range(
            window_start,
            window_end,
        )

        conflicts = [
            ev
            for ev in events
            if ev.start < window_end and ev.end > window_start
        ]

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
        )

        raw_token = self.approval_store.create_approval(
            approval_req,
            window_start=window_start,
            window_end=window_end,
            conflict_count=len(conflicts),
            highest_priority=response.highest_conflict_priority.value
            if response.highest_conflict_priority
            else None,
        )
        self._last_issued_tokens[action_id] = raw_token

        return response, approval_req

    async def apply_approved_change(
        self,
        approval_id: str,
        approval_token: str,
    ) -> PrivacyFreeBusyResponse:
        stored = self.approval_store.consume_approval(approval_id, approval_token)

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