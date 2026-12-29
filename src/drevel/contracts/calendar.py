from __future__ import annotations

from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator

from drevel.contracts.enums import PriorityLevel


class CalendarWriteRequest(BaseModel):
    """Požiadavka na zápis novej udalosti do kalendára (vlastní Agent 3)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1)
    start_at: datetime
    end_at: datetime
    priority: PriorityLevel = PriorityLevel.MEDIUM
    location: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def validate_time_range(self) -> "CalendarWriteRequest":
        if self.end_at <= self.start_at:
            raise ValueError("end_at musí byť po start_at.")
        return self


class ApprovalRequest(BaseModel):
    """Požiadavka na ľudské schválenie (napr. presun HIGH udalosti).

    O validite presunu vždy rozhoduje používateľ. Povinne obsahuje dátum akcie.
    """

    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(..., min_length=1)
    event_date: date = Field(..., description="Dátum dotknutej akcie pre používateľa.")
    priority: PriorityLevel
    reason: str = Field(..., min_length=1)
    proposed_new_start: datetime | None = None
    proposed_new_end: datetime | None = None
    requires_explicit_confirmation: bool = True


class PrivacyFreeBusyResponse(BaseModel):
    """Data Diode – prísna typová bariéra pre výstup Agenta 3.

    ZAKAZUJE akékoľvek PII polia (mená, názvy akcií, lokality, popisy, účastníkov).
    extra='forbid' zabezpečí, že pokus o pridanie akéhokoľvek iného poľa vyhodí ValidationError.
    """

    model_config = ConfigDict(extra="forbid")

    window_start: datetime
    window_end: datetime
    is_busy: bool
    highest_conflict_priority: PriorityLevel | None = None
    conflict_count: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_window(self) -> "PrivacyFreeBusyResponse":
        if self.window_end <= self.window_start:
            raise ValueError("window_end musí byť po window_start.")
        if not self.is_busy and self.conflict_count > 0:
            raise ValueError("Ak conflict_count > 0, is_busy musí byť True.")
        return self



class FreeWindow(BaseModel):
    """Voľný dátumový rozsah v kalendári (bez akéhokoľvek PII)."""

    model_config = ConfigDict(extra="forbid")

    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_dates(self) -> "FreeWindow":
        if self.end_date < self.start_date:
            raise ValueError("end_date nesmie byť pred start_date.")
        return self


class InternalCalendarEvent(BaseModel):
    """Interný model udalosti pre Agenta 3.

    Poznámka k Privacy Boundary: polia `title` a `location` sú čisto interné
    pre vrstvu Agenta 3 a nesmú unikať do odpovedí iným agentom ani do UI.
    """

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=1)
    start: datetime
    end: datetime
    priority: PriorityLevel = PriorityLevel.MEDIUM
    title: str | None = Field(default=None, repr=False)
    location: str | None = Field(default=None, repr=False)
