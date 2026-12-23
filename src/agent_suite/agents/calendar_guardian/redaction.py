from __future__ import annotations

import re
from datetime import date, datetime

from agent_suite.contracts import ApprovalRequest, PriorityLevel, PrivacyFreeBusyResponse
from agent_suite.contracts.calendar import InternalCalendarEvent

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"\+?\d[\d\s\-()]{6,}\d")
_FORBIDDEN_WORDS = (
    "zubár",
    "lekár",
    "doktor",
    "pohovor",
    "meeting",
    "stretnutie",
    "nemocnica",
    "kancelária",
    "bratislava",
    "košice",
    "letisko",
    "hotel",
)


def sanitize_reason(reason: str, event_date: date, priority: PriorityLevel) -> str:
    """Vráti bezpečný dôvod bez názvov akcií, lokalít, mien a kontaktov."""
    cleaned = _EMAIL_RE.sub("[REDACTED]", reason)
    cleaned = _PHONE_RE.sub("[REDACTED]", cleaned)
    lowered = cleaned.lower()
    if any(word in lowered for word in _FORBIDDEN_WORDS) or len(cleaned) > 120:
        return (
            f"Konflikt s existujúcou udalosťou ({priority.value}) "
            f"dňa {event_date.isoformat()}. Vyžaduje sa súhlas používateľa."
        )
    return cleaned.strip() or (
        f"Konflikt s existujúcou udalosťou ({priority.value}) dňa {event_date.isoformat()}."
    )


def build_free_busy_response(
    window_start: datetime,
    window_end: datetime,
    conflicts: list[InternalCalendarEvent],
) -> PrivacyFreeBusyResponse:
    """Vytvorí PrivacyFreeBusyResponse bez akéhokoľvek úniku PII."""
    if not conflicts:
        return PrivacyFreeBusyResponse(
            window_start=window_start,
            window_end=window_end,
            is_busy=False,
            highest_conflict_priority=None,
            conflict_count=0,
        )

    order = {
        PriorityLevel.CRITICAL: 4,
        PriorityLevel.HIGH: 3,
        PriorityLevel.MEDIUM: 2,
        PriorityLevel.LOW: 1,
    }
    highest = max(conflicts, key=lambda ev: order[ev.priority]).priority

    return PrivacyFreeBusyResponse(
        window_start=window_start,
        window_end=window_end,
        is_busy=True,
        highest_conflict_priority=highest,
        conflict_count=len(conflicts),
    )


def build_approval_request(
    *,
    action_id: str,
    conflict: InternalCalendarEvent,
    requested_start: datetime,
    requested_end: datetime,
) -> ApprovalRequest:
    """Vytvorí ApprovalRequest s dátumom akcie, ale bez názvu, lokality a účastníkov."""
    event_date = conflict.start.date()
    duration = requested_end - requested_start

    proposed_start: datetime | None = None
    proposed_end: datetime | None = None

    if conflict.priority != PriorityLevel.CRITICAL:
        proposed_start = conflict.end
        proposed_end = conflict.end + duration

    reason = sanitize_reason(
        reason=f"Časový prekryv dňa {event_date.isoformat()} (priorita {conflict.priority.value}).",
        event_date=event_date,
        priority=conflict.priority,
    )

    return ApprovalRequest(
        action_id=action_id,
        event_date=event_date,
        priority=conflict.priority,
        reason=reason,
        proposed_new_start=proposed_start,
        proposed_new_end=proposed_end,
        requires_explicit_confirmation=True,
    )