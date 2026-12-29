from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from drevel.contracts.calendar import (
    ApprovalRequest,
    FreeWindow,
    PrivacyFreeBusyResponse,
)
from drevel.contracts.reviews import ReviewAnalysisReport
from drevel.contracts.travel import BudgetEvaluation, LodgingOption, SourceCitation


class OrchestratorTurnResult(BaseModel):
    """Výsledok jedného kola konverzácie alebo obnovenia schválenia."""

    thread_id: str
    status: Literal[
        "completed",
        "awaiting_approval",
        "rejected",
        "blocked_dealbreaker",
    ]
    reply: str
    approval_request: ApprovalRequest | None = None
    action_date: date | None = None
    free_busy: PrivacyFreeBusyResponse | None = None
    budget: BudgetEvaluation | None = None
    review_report: ReviewAnalysisReport | None = None
    safety_status: dict[str, Any] = Field(default_factory=dict)
    lodging_options: list[LodgingOption] = Field(default_factory=list)
    checked_sources: list[SourceCitation] = Field(default_factory=list)
    free_windows: list[FreeWindow] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
