from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent_suite.contracts.calendar import ApprovalRequest, PrivacyFreeBusyResponse
from agent_suite.contracts.reviews import ReviewAnalysisReport
from agent_suite.contracts.travel import BudgetEvaluation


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
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)