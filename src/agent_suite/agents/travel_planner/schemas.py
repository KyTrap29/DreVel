from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from agent_suite.contracts.calendar import CalendarWriteRequest, PrivacyFreeBusyResponse
from agent_suite.contracts.enums import PartyMode, TransportMode
from agent_suite.contracts.reviews import ReviewAnalysisReport
from agent_suite.contracts.travel import BudgetEvaluation, PartyConfig


class TravelFilterState(BaseModel):
    """Priebežný stav filtrov, ktorý sa prepisuje len pri explicitnej zmene."""

    origin: str | None = None
    destination: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    party: PartyConfig = Field(default_factory=PartyConfig)
    max_budget_eur: Decimal | None = Field(default=None, ge=0)
    preferred_feeder_modes: list[TransportMode] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class TravelPlanOutput(BaseModel):
    """Výstup jedného konverzačného kola Agenta 1."""

    reply: str = Field(..., min_length=1)
    filters: TravelFilterState = Field(default_factory=TravelFilterState)
    estimated_feeder_eta_minutes: int | None = Field(default=None, ge=0)
    safety_status: dict[str, Any] = Field(default_factory=dict)
    budget_evaluation: BudgetEvaluation | None = None
    review_report: ReviewAnalysisReport | None = None
    calendar_free_busy: PrivacyFreeBusyResponse | None = None
    proposed_calendar_write: CalendarWriteRequest | None = None
    degraded_data: bool = False
    warnings: list[str] = Field(default_factory=list)
    updated_state: dict[str, Any] = Field(default_factory=dict)