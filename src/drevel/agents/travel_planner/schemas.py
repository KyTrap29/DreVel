from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from drevel.contracts.calendar import (
    CalendarWriteRequest,
    FreeWindow,
    PrivacyFreeBusyResponse,
)
from drevel.contracts.enums import TransportMode
from drevel.contracts.reviews import ReviewAnalysisReport, ReviewItem
from drevel.contracts.travel import BudgetEvaluation, LodgingOption, PartyConfig, SourceCitation


class TravelFilterState(BaseModel):
    """Priebežný stav filtrov, ktorý sa prepisuje len pri explicitnej zmene."""

    origin: str | None = None
    destination: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    target_month: int | None = Field(default=None, ge=1, le=12)
    target_year: int | None = Field(default=None, ge=2020, le=2100)
    nights: int | None = Field(default=None, ge=1)
    round_trip: bool = True
    party: PartyConfig = Field(default_factory=PartyConfig)
    max_budget_eur: Decimal | None = Field(default=None, ge=0)
    preferred_feeder_modes: list[TransportMode] = Field(default_factory=list)
    semester_context: str | None = None
    avoid_exam_periods: bool = False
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
    checked_sources: list[SourceCitation] = Field(default_factory=list)
    fetched_reviews: list[ReviewItem] = Field(default_factory=list)
    lodging_options: list[LodgingOption] = Field(default_factory=list)
    suggested_free_windows: list[FreeWindow] = Field(default_factory=list)
    degraded_data: bool = False
    warnings: list[str] = Field(default_factory=list)
    updated_state: dict[str, Any] = Field(default_factory=dict)
