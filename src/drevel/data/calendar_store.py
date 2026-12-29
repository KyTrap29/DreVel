from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import date, datetime, time, timezone
from pathlib import Path

from drevel.contracts.calendar import InternalCalendarEvent
from drevel.contracts.enums import PriorityLevel
from drevel.data.protocols import CalendarStorage


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_ics_datetime(dt: datetime) -> str:
    return _ensure_aware(dt).strftime("%Y%m%dT%H%M%SZ")


def _escape_ics_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def _parse_ics_datetime(value: str) -> datetime | None:
    v = value.strip()
    if re.fullmatch(r"\d{8}", v):
        d = date(int(v[0:4]), int(v[4:6]), int(v[6:8]))
        return datetime.combine(d, time.min, tzinfo=timezone.utc)
    v_clean = v.rstrip("Z")
    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M"):
        try:
            parsed = datetime.strptime(v_clean, fmt)
            return parsed.replace(tzinfo=timezone.utc)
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


def _prop_name(line: str) -> str:
    if ":" not in line:
        return ""
    prop, _ = line.split(":", 1)
    return prop.split(";", 1)[0].strip().upper()


def _prop_value(line: str) -> str:
    return line.split(":", 1)[1].strip() if ":" in line else ""


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _empty_calendar_text() -> str:
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//DreVel//EN\r\nEND:VCALENDAR\r\n"


class IcsCalendarStorage:
    """Plnohodnotný lokálny .ics adaptér s čítaním aj bezpečným atomickým zápisom."""

    def __init__(self, ics_path: Path) -> None:
        self._ics_path = Path(ics_path)

    def _read_unfolded(self) -> str:
        if not self._ics_path.exists():
            return _empty_calendar_text()
        text = self._ics_path.read_text(encoding="utf-8")
        return re.sub(r"\r?\n[ \t]", "", text)

    def list_events_in_range(
        self,
        start: datetime,
        end: datetime,
    ) -> list[InternalCalendarEvent]:
        if not self._ics_path.exists():
            return []

        range_start = _ensure_aware(start)
        range_end = _ensure_aware(end)
        unfolded = self._read_unfolded()

        blocks = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfolded, flags=re.DOTALL)
        events: list[InternalCalendarEvent] = []

        for idx, block in enumerate(blocks):
            fields: dict[str, str] = {}
            for line in block.splitlines():
                name = _prop_name(line)
                if not name:
                    continue
                fields[name] = _prop_value(line)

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

    def reschedule_event(
        self,
        event_id: str,
        new_start: datetime,
        new_end: datetime,
    ) -> bool:
        """Presunie existujúcu udalosť podľa UID; mení len DTSTART a DTEND."""
        if not self._ics_path.exists():
            return False

        unfolded = self._read_unfolded()
        start_val = _format_ics_datetime(new_start)
        end_val = _format_ics_datetime(new_end)
        updated = False

        def _replace_block(match: re.Match[str]) -> str:
            nonlocal updated
            raw_block = match.group(1)
            lines = [ln for ln in raw_block.splitlines() if ln.strip()]
            uid = None
            for ln in lines:
                if _prop_name(ln) == "UID":
                    uid = _prop_value(ln)
                    break
            if uid != event_id:
                return match.group(0)

            updated = True
            new_lines: list[str] = []
            saw_start = False
            saw_end = False
            for ln in lines:
                name = _prop_name(ln)
                if name == "DTSTART":
                    new_lines.append(f"DTSTART:{start_val}")
                    saw_start = True
                elif name == "DTEND":
                    new_lines.append(f"DTEND:{end_val}")
                    saw_end = True
                else:
                    new_lines.append(ln)
            if not saw_start:
                new_lines.append(f"DTSTART:{start_val}")
            if not saw_end:
                new_lines.append(f"DTEND:{end_val}")
            return "BEGIN:VEVENT\r\n" + "\r\n".join(new_lines) + "\r\nEND:VEVENT"

        new_text = re.sub(
            r"BEGIN:VEVENT(.*?)END:VEVENT",
            _replace_block,
            unfolded,
            flags=re.DOTALL,
        )
        if updated:
            _atomic_write_text(self._ics_path, new_text)
        return updated

    def upsert_event(self, event: InternalCalendarEvent) -> None:
        """Vytvorí novú udalosť alebo aktualizuje existujúcu podľa UID v .ics súbore."""
        unfolded = self._read_unfolded()
        start_val = _format_ics_datetime(event.start)
        end_val = _format_ics_datetime(event.end)
        prio_val = event.priority.value
        found = False

        def _replace_block(match: re.Match[str]) -> str:
            nonlocal found
            raw_block = match.group(1)
            lines = [ln for ln in raw_block.splitlines() if ln.strip()]
            uid = None
            for ln in lines:
                if _prop_name(ln) == "UID":
                    uid = _prop_value(ln)
                    break
            if uid != event.event_id:
                return match.group(0)

            found = True
            seen: set[str] = set()
            new_lines: list[str] = []
            for ln in lines:
                name = _prop_name(ln)
                if name == "DTSTART":
                    new_lines.append(f"DTSTART:{start_val}")
                    seen.add("DTSTART")
                elif name == "DTEND":
                    new_lines.append(f"DTEND:{end_val}")
                    seen.add("DTEND")
                elif name == "X-PRIORITY":
                    new_lines.append(f"X-PRIORITY:{prio_val}")
                    seen.add("X-PRIORITY")
                elif name == "SUMMARY" and event.title is not None:
                    new_lines.append(f"SUMMARY:{_escape_ics_text(event.title)}")
                    seen.add("SUMMARY")
                elif name == "LOCATION" and event.location is not None:
                    new_lines.append(f"LOCATION:{_escape_ics_text(event.location)}")
                    seen.add("LOCATION")
                else:
                    new_lines.append(ln)
                    seen.add(name)

            if "DTSTART" not in seen:
                new_lines.append(f"DTSTART:{start_val}")
            if "DTEND" not in seen:
                new_lines.append(f"DTEND:{end_val}")
            if "X-PRIORITY" not in seen:
                new_lines.append(f"X-PRIORITY:{prio_val}")
            if event.title is not None and "SUMMARY" not in seen:
                new_lines.append(f"SUMMARY:{_escape_ics_text(event.title)}")
            if event.location is not None and "LOCATION" not in seen:
                new_lines.append(f"LOCATION:{_escape_ics_text(event.location)}")
            return "BEGIN:VEVENT\r\n" + "\r\n".join(new_lines) + "\r\nEND:VEVENT"

        new_text = re.sub(
            r"BEGIN:VEVENT(.*?)END:VEVENT",
            _replace_block,
            unfolded,
            flags=re.DOTALL,
        )

        if not found:
            block_lines = [
                "BEGIN:VEVENT",
                f"UID:{event.event_id}",
                f"DTSTART:{start_val}",
                f"DTEND:{end_val}",
                f"X-PRIORITY:{prio_val}",
            ]
            if event.title is not None:
                block_lines.append(f"SUMMARY:{_escape_ics_text(event.title)}")
            if event.location is not None:
                block_lines.append(f"LOCATION:{_escape_ics_text(event.location)}")
            block_lines.append("END:VEVENT")
            event_block = "\r\n".join(block_lines) + "\r\n"

            if "END:VCALENDAR" in new_text:
                idx = new_text.rfind("END:VCALENDAR")
                prefix = new_text[:idx]
                if prefix and not prefix.endswith("\n"):
                    prefix += "\r\n"
                new_text = prefix + event_block + new_text[idx:]
            else:
                new_text = _empty_calendar_text().replace(
                    "END:VCALENDAR",
                    event_block + "END:VCALENDAR",
                )

        _atomic_write_text(self._ics_path, new_text)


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

    def upsert_event(self, event: InternalCalendarEvent) -> None:
        upsert = getattr(self._fallback, "upsert_event", None)
        if callable(upsert):
            upsert(event)

    def reschedule_event(
        self,
        event_id: str,
        new_start: datetime,
        new_end: datetime,
    ) -> bool:
        reschedule = getattr(self._fallback, "reschedule_event", None)
        if callable(reschedule):
            return bool(reschedule(event_id, new_start, new_end))
        return False


from drevel.data.google_calendar import GoogleCalendarStorage

__all__ = [
    "CalDavCalendarStorage",
    "FixtureCalendarStorage",
    "GoogleCalendarStorage",
    "IcsCalendarStorage",
]
