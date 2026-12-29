from __future__ import annotations

import logging
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

from drevel.contracts.calendar import InternalCalendarEvent
from drevel.contracts.enums import PriorityLevel
from drevel.data.protocols import CalendarStorage

logger = logging.getLogger(__name__)

DEFAULT_GCAL_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
)

# Mapovanie Google Calendar colorId na interné priority Agenta 3.
_COLOR_TO_PRIORITY: dict[str, PriorityLevel] = {
    "11": PriorityLevel.CRITICAL,  # Tomato (red)
    "6": PriorityLevel.HIGH,       # Tangerine (orange)
    "5": PriorityLevel.MEDIUM,     # Banana (yellow)
    "8": PriorityLevel.LOW,        # Graphite
    "2": PriorityLevel.LOW,        # Sage
}


def _ensure_aware_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_gcal_time(part: dict[str, Any]) -> datetime | None:
    if "dateTime" in part and part["dateTime"]:
        raw = str(part["dateTime"]).replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        return _ensure_aware_utc(dt)
    if "date" in part and part["date"]:
        d = date.fromisoformat(str(part["date"]))
        return datetime.combine(d, time.min, tzinfo=timezone.utc)
    return None


def _extract_priority(item: dict[str, Any]) -> PriorityLevel:
    ext = (item.get("extendedProperties") or {}).get("private") or {}
    priv_prio = str(ext.get("agent_priority", "")).strip().upper()
    if priv_prio in PriorityLevel.__members__:
        return PriorityLevel[priv_prio]

    text = f"{item.get('summary', '')} {item.get('description', '')}".upper()
    for prio in (
        PriorityLevel.CRITICAL,
        PriorityLevel.HIGH,
        PriorityLevel.MEDIUM,
        PriorityLevel.LOW,
    ):
        if f"[{prio.value}]" in text:
            return prio

    color_id = str(item.get("colorId", "")).strip()
    if color_id in _COLOR_TO_PRIORITY:
        return _COLOR_TO_PRIORITY[color_id]

    return PriorityLevel.MEDIUM


class GoogleCalendarStorage:
    """Reálny Google Calendar v3 adaptér s OAuth 2.0 (lazy auth) a bezpečným fallbackom.

    Súkromné polia (summary, location) ostávajú čisto vnútri Agenta 3.
    """

    def __init__(
        self,
        calendar_id: str = "primary",
        fallback: CalendarStorage | None = None,
        *,
        credentials_path: str | Path | None = None,
        token_path: str | Path | None = None,
        scopes: tuple[str, ...] = DEFAULT_GCAL_SCOPES,
        service: Any | None = None,
        interactive_auth: bool = True,
    ) -> None:
        self._calendar_id = calendar_id
        self._fallback = fallback
        self._credentials_path = Path(credentials_path) if credentials_path else None
        self._token_path = Path(token_path) if token_path else None
        self._scopes = scopes
        self._service = service
        self._interactive_auth = interactive_auth

    def _has_auth_source(self) -> bool:
        if self._service is not None:
            return True
        if self._token_path is not None and self._token_path.exists():
            return True
        if self._credentials_path is not None and self._credentials_path.exists():
            return True
        return False

    def authenticate(self, *, interactive: bool | None = None) -> Any:
        """Vykoná lazy OAuth 2.0 autentifikáciu a uloží refresh token lokálne."""
        if self._service is not None:
            return self._service

        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        allow_interactive = (
            self._interactive_auth if interactive is None else interactive
        )
        creds = None

        if self._token_path is not None and self._token_path.exists():
            creds = Credentials.from_authorized_user_file(
                str(self._token_path),
                list(self._scopes),
            )

        if creds is None or not creds.valid:
            if creds is not None and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            elif (
                allow_interactive
                and self._credentials_path is not None
                and self._credentials_path.exists()
            ):
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(self._credentials_path),
                    list(self._scopes),
                )
                creds = flow.run_local_server(port=0)
            else:
                raise RuntimeError(
                    "Google Calendar OAuth credentials/token nie sú dostupné."
                )

            if self._token_path is not None:
                self._token_path.parent.mkdir(parents=True, exist_ok=True)
                self._token_path.write_text(creds.to_json(), encoding="utf-8")

        self._service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return self._service

    def _ensure_service(self) -> Any | None:
        if self._service is not None:
            return self._service
        if not self._has_auth_source():
            return None
        return self.authenticate()

    def list_events_in_range(
        self,
        start: datetime,
        end: datetime,
    ) -> list[InternalCalendarEvent]:
        if not self._has_auth_source():
            if self._fallback is not None:
                return self._fallback.list_events_in_range(start, end)
            return []

        try:
            service = self._ensure_service()
            if service is None:
                return self._fallback.list_events_in_range(start, end) if self._fallback else []

            time_min = _ensure_aware_utc(start).isoformat()
            time_max = _ensure_aware_utc(end).isoformat()

            events: list[InternalCalendarEvent] = []
            page_token: str | None = None
            while True:
                kwargs: dict[str, Any] = {
                    "calendarId": self._calendar_id,
                    "timeMin": time_min,
                    "timeMax": time_max,
                    "singleEvents": True,
                    "orderBy": "startTime",
                }
                if page_token:
                    kwargs["pageToken"] = page_token
                resp = service.events().list(**kwargs).execute()
                for item in resp.get("items") or []:
                    if item.get("status") == "cancelled":
                        continue
                    dt_start = _parse_gcal_time(item.get("start") or {})
                    dt_end = _parse_gcal_time(item.get("end") or {})
                    if dt_start is None or dt_end is None:
                        continue
                    ev_id = str(item.get("id") or "")
                    if not ev_id:
                        continue
                    events.append(
                        InternalCalendarEvent(
                            event_id=ev_id,
                            start=dt_start,
                            end=dt_end,
                            priority=_extract_priority(item),
                            title=item.get("summary"),
                            location=item.get("location"),
                        )
                    )
                page_token = resp.get("nextPageToken")
                if not page_token:
                    break
            return events
        except Exception as exc:
            logger.warning("Google Calendar read failed, falling back: %s", exc)
            if self._fallback is not None:
                return self._fallback.list_events_in_range(start, end)
            return []

    def reschedule_event(
        self,
        event_id: str,
        new_start: datetime,
        new_end: datetime,
    ) -> bool:
        if not self._has_auth_source():
            reschedule = getattr(self._fallback, "reschedule_event", None)
            if callable(reschedule):
                return bool(reschedule(event_id, new_start, new_end))
            return False

        service = self._ensure_service()
        if service is None:
            return False

        body = {
            "start": {"dateTime": _ensure_aware_utc(new_start).isoformat()},
            "end": {"dateTime": _ensure_aware_utc(new_end).isoformat()},
        }
        service.events().patch(
            calendarId=self._calendar_id,
            eventId=event_id,
            body=body,
        ).execute()
        return True

    def upsert_event(self, event: InternalCalendarEvent) -> None:
        if not self._has_auth_source():
            upsert = getattr(self._fallback, "upsert_event", None)
            if callable(upsert):
                upsert(event)
            return

        service = self._ensure_service()
        if service is None:
            return

        body: dict[str, Any] = {
            "summary": event.title or "Scheduled Trip",
            "start": {"dateTime": _ensure_aware_utc(event.start).isoformat()},
            "end": {"dateTime": _ensure_aware_utc(event.end).isoformat()},
            "extendedProperties": {
                "private": {"agent_priority": event.priority.value}
            },
        }
        if event.location is not None:
            body["location"] = event.location

        try:
            service.events().patch(
                calendarId=self._calendar_id,
                eventId=event.event_id,
                body=body,
            ).execute()
        except Exception:
            service.events().insert(
                calendarId=self._calendar_id,
                body=body,
            ).execute()
