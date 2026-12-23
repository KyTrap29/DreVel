from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from agent_suite.agents.review_analyst import ReviewAnalystAgent
from agent_suite.contracts import ReviewItem
from agent_suite.core.llm_router import LLMResult, LLMRouter


def _make_router_fallback() -> LLMRouter:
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
    return router


@pytest.mark.asyncio
async def test_hard_fail_bedbugs_en_and_sk() -> None:
    agent = ReviewAnalystAgent(_make_router_fallback())
    reviews = [
        ReviewItem(
            source="Booking",
            text="Found bedbugs on the mattress and woke up with bites.",
            review_date=date.today() - timedelta(days=10),
            season="summer",
            rating_raw=2.0,
        ),
        ReviewItem(
            source="Google",
            text="V izbe boli ploštice, okamžite sme odišli.",
            review_date=date.today() - timedelta(days=5),
            season="summer",
            rating_raw=1.0,
        ),
    ]

    report = await agent.analyze("hotel", reviews)

    assert report.has_hard_fail is True
    assert len(report.dealbreakers) == 2
    assert {d.category for d in report.dealbreakers} == {"bedbugs"}


@pytest.mark.asyncio
async def test_hard_fail_mold_and_safety_hygiene() -> None:
    agent = ReviewAnalystAgent(_make_router_fallback())
    reviews = [
        ReviewItem(
            source="fixture",
            text="Heavy black mold in the bathroom corner.",
            rating_raw=3.0,
        ),
        ReviewItem(
            source="fixture",
            text="Rozbitý zámok na dverách a v kuchyni šváby.",
            rating_raw=2.5,
        ),
    ]

    report = await agent.analyze("apartment", reviews)

    assert report.has_hard_fail is True
    categories = {d.category for d in report.dealbreakers}
    assert {"mold", "safety", "hygiene"}.issubset(categories)


@pytest.mark.asyncio
async def test_standalone_appliance_reviews_no_hard_fail() -> None:
    agent = ReviewAnalystAgent(_make_router_fallback())
    reviews = [
        ReviewItem(
            source="Heureka",
            text="Veľmi tichá práčka, dobrý pomer cena/výkon, rýchle pranie.",
            review_date=date.today() - timedelta(days=30),
            season="winter",
            rating_raw=9.0,
        ),
        ReviewItem(
            source="Shop",
            text="Quiet washing machine, great value, though spin cycle is a bit noisy.",
            review_date=date.today() - timedelta(days=400),
            season="autumn",
            rating_raw=7.5,
        ),
    ]

    report = await agent.analyze("washing_machine", reviews)

    assert report.target_name == "washing_machine"
    assert report.has_hard_fail is False
    assert report.dealbreakers == []
    assert len(report.pros) >= 1
    assert report.freshness_note is not None
    assert report.seasonality_note is not None

@pytest.mark.asyncio
async def test_negated_dealbreaker_does_not_trigger_hard_fail() -> None:
    agent = ReviewAnalystAgent(_make_router_fallback())
    reviews = [
        ReviewItem(source="test", text="Great quiet kettle, no mold.", rating_raw=9.0),
        ReviewItem(source="test", text="Žiadne ploštice ani pleseň, čistá izba.", rating_raw=9.5),
    ]

    report = await agent.analyze("appliance", reviews)

    assert report.has_hard_fail is False
    assert report.dealbreakers == []


@pytest.mark.asyncio
async def test_empty_reviews_returns_clean_report() -> None:
    agent = ReviewAnalystAgent(_make_router_fallback())

    report = await agent.analyze("hotel", [])

    assert report.target_name == "hotel"
    assert report.pros == []
    assert report.cons == []
    assert report.dealbreakers == []
    assert report.has_hard_fail is False
    assert report.freshness_note is not None
    assert report.seasonality_note is None


@pytest.mark.asyncio
async def test_llm_branch_merges_with_deterministic_dealbreakers() -> None:
    router = AsyncMock(spec=LLMRouter)

    async def _generate(prompt, schema=None, *, allow_fallback=True, fallback_factory=None):
        return LLMResult(
            content='{"pros":["Great view"],"cons":["Small elevator"],"freshness_note":"Recent","seasonality_note":"Summer"}',
            model="qwen2.5:7b",
            used_fallback=False,
            parsed=schema(
                pros=["Great view", "Great view"],
                cons=["Small elevator"],
                freshness_note="Recent",
                seasonality_note="Summer",
            )
            if schema is not None
            else None,
            error=None,
        )

    router.generate.side_effect = _generate
    agent = ReviewAnalystAgent(router)

    reviews = [
        ReviewItem(
            source="Booking",
            text="Great view, small elevator, and bedbugs on the pillow.",
            review_date=date.today() - timedelta(days=7),
            season="summer",
            rating_raw=4.0,
        )
    ]

    report = await agent.analyze("hotel", reviews)

    assert report.pros == ["Great view"]
    assert report.cons == ["Small elevator"]
    assert report.has_hard_fail is True
    assert [d.category for d in report.dealbreakers] == ["bedbugs"]
    assert report.freshness_note == "Recent"
    assert report.seasonality_note == "Summer"


@pytest.mark.asyncio
async def test_mixed_negation_still_detects_real_dealbreaker() -> None:
    agent = ReviewAnalystAgent(_make_router_fallback())
    reviews = [
        ReviewItem(
            source="Booking",
            text="No mold in room 101, but room 102 had mold.",
            rating_raw=5.0,
        )
    ]

    report = await agent.analyze("hotel", reviews)

    assert report.has_hard_fail is True
    assert any(d.category == "mold" for d in report.dealbreakers)


@pytest.mark.asyncio
async def test_duplicate_keywords_in_single_review_are_deduplicated() -> None:
    agent = ReviewAnalystAgent(_make_router_fallback())
    reviews = [
        ReviewItem(
            source="Google",
            text="Bedbugs everywhere! Bedbugs in the sheets and bedbugs on the couch.",
            rating_raw=1.0,
        )
    ]

    report = await agent.analyze("hostel", reviews)

    assert report.has_hard_fail is True
    assert len(report.dealbreakers) == 1
    assert report.dealbreakers[0].category == "bedbugs"

