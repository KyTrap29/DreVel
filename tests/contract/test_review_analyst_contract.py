from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from agent_suite.agents.review_analyst import ReviewAnalystAgent
from agent_suite.contracts import ReviewAnalysisReport, ReviewItem
from agent_suite.core.llm_router import LLMResult, LLMRouter


@pytest.mark.asyncio
async def test_review_analysis_report_contract_roundtrip() -> None:
    router = AsyncMock(spec=LLMRouter)

    async def _generate(prompt, schema=None, *, allow_fallback=True, fallback_factory=None):
        parsed = fallback_factory() if fallback_factory else None
        return LLMResult(
            content="{}",
            model="fallback",
            used_fallback=True,
            parsed=parsed,
            error="offline",
        )

    router.generate.side_effect = _generate
    agent = ReviewAnalystAgent(router)

    report = await agent.analyze(
        "hotel",
        [
            ReviewItem(
                source="Booking",
                text="Clean rooms, mold in the shower.",
                review_date=date.today() - timedelta(days=14),
                season="spring",
                rating_raw=5.5,
            )
        ],
    )

    payload = report.model_dump(mode="json")
    validated = ReviewAnalysisReport.model_validate(payload)

    assert validated == report
    assert validated.has_hard_fail is True
    assert set(payload.keys()).issubset(set(ReviewAnalysisReport.model_fields.keys()))