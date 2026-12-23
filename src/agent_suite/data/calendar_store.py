from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timezone
from pathlib import Path

from agent_suite.contracts.calendar import InternalCalendarEvent
from agent_suite.contracts.enums import PriorityLevel


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _parse_ics_datetime(value: str) -> datetime | None:
    v = value.strip()
    if re.fullmatch(r"\d{8}", v):
        d = date(int(v[0:4]), int(v[4:6]), int(v[6:8]))
        return datetime.combine(d, time.min, tzinfo=timezone.utc)
    v_clean = v.rstrip("Z")
    is_utc = v.endswith("Z")
    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M"):
        try:
            parsed = datetime.strptime(v_clean, fmt)
            return parsed.replace(tzinfo=timezone.utc if is_utc else timezone.utc)
        except ValueError:
            continue
    return None


def _map_priority(raw: str | None) -> PriorityLevel:
    if not raw:
        return PriorityLevel.MEDIUM
    val = raw.strip().upper()
    if val in PriorityLevel.__members__:
        return PriorityLevel[val]
    if val == "1":
        return PriorityLevel.CRITICAL
    if val in {"2", "3", "4"}:
        return PriorityLevel.HIGH
    if val in {"5", "6"}:
        return PriorityLevel.MEDIUM
    return PriorityLevel.LOW


class IcsCalendarStorage:
    """Plnohodnotný lokálny .ics adaptér (bez externých závislostí)."""

    def __init__(self, ics_path: Path) -> None:
        self._ics_path = ics_path

    def list_events_in_range(
        self,
        start: datetime,
        end: datetime,
    ) -> list[InternalCalendarEvent]:
        if not self._ics_path.exists():
            return []

        range_start = _ensure_aware(start)
        range_end = _ensure_aware(end)
        text = self._ics_path.read_text(encoding="utf-8")
        # Rozbalenie zalomených riadkov podľa RFC 5545
        unfolded = re.sub(r"\r?\n[ \t]", "", text)

        blocks = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfolded, flags=re.DOTALL)
        events: list[InternalCalendarEvent] = []

        for idx, block in enumerate(blocks):
            fields: dict[str, str] = {}
            for line in block.splitlines():
                if ":" not in line:
                    continue
                prop, val = line.split(":", 1)
                prop_name = prop.split(";", 1)[0].strip().upper()
                fields[prop_name] = val.strip()

            dt_start = _parse_ics_datetime(fields.get("DTSTART", ""))
            if dt_start is None:
                continue
            dt_end = _parse_ics_datetime(fields.get("DTEND", "")) or dt_start

            if dt_end < range_start or dt_start > range_end:
                continue

            event_id = fields.get("UID") or f"ics-event-{idx}"
            priority_raw = fields.get("X-PRIORITY") or fields.get("PRIORITY")
            events.append(
                InternalCalendarEvent(
                    event_id=event_id,
                    start=dt_start,
                    end=dt_end,
                    priority=_map_priority(priority_raw),
                    title=fields.get("SUMMARY"),
                    location=fields.get("LOCATION"),
                )
            )
        return events


class FixtureCalendarStorage:
    """Offline fixture adaptér pre kalendár."""

    def __init__(self, fixtures_path: Path) -> None:
        self._fixtures_path = fixtures_path

    def list_events_in_range(
        self,
        start: datetime,
        end: datetime,
    ) -> list[InternalCalendarEvent]:
        if not self._fixtures_path.exists():
            return []
        range_start = _ensure_aware(start)
        range_end = _ensure_aware(end)

        raw = json.loads(self._fixtures_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []

        events: list[InternalCalendarEvent] = []
        for item in raw:
            ev = InternalCalendarEvent.model_validate(item)
            ev_start = _ensure_aware(ev.start)
            ev_end = _ensure_aware(ev.end)
            if ev_end >= range_start and ev_start <= range_end:
                events.append(
                    ev.model_copy(update={"start": ev_start, "end": ev_end})
                )
        return events


class CalDavCalendarStorage:
    """Ľahká kostra pre CalDAV s bezpečným fallbackom na lokálny/fixture storage."""

    def __init__(
        self,
        endpoint_url: str,
        fallback: CalendarStorage | None = None,
    ) -> None:
        self._endpoint_url = endpoint_url
        self._fallback = fallback

    def list_events_in_range(
        self,
        start: datetime,
        end: datetime,
    ) -> list[InternalCalendarEvent]:
        if self._fallback is not None:
            return self._fallback.list_events_in_range(start, end)
        return []


class GoogleCalendarStorage:
    """Ľahká kostra pre Google Calendar s bezpečným fallbackom na lokálny/fixture storage."""

    def __init__(
        self,
        calendar_id: str = "primary",
        fallback: CalendarStorage | None = None,
    ) -> None:
        self._calendar_id = calendar_id
        self._fallback = fallback

    def list_events_in_range(
        self,
        start: datetime,
        end: datetime,
    ) -> list[InternalCalendarEvent]:
        if self._fallback is not None:
            return self._fallback.list_events_in_range(start, end)
        return []