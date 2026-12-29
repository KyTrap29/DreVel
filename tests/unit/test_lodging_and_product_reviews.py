from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from drevel.agents.calendar_guardian import ApprovalStore, CalendarGuardianAgent
from drevel.agents.review_analyst import ReviewAnalystAgent
from drevel.agents.travel_planner import TravelPlannerAgent
from drevel.core.cache import SQLiteTTLCache
from drevel.core.llm_router import LLMResult
from drevel.data import (
    CompositeTravelSearchConnector,
    IcsCalendarStorage,
    ProductReviewSearchConnector,
    SourceTrustPolicy,
)
from drevel.data.product_reviews import (
    extract_product_name_from_url_slug,
    parse_product_metadata_from_html,
)
from drevel.interfaces.web import create_web_app
from drevel.orchestrator import SuiteOrchestrator

DATA_FIXTURES = Path("data/fixtures")


class _FallbackLLM:
    async def generate(self, prompt, schema=None, *, allow_fallback=True, fallback_factory=None, **kwargs):
        return LLMResult(
            content="{}",
            model="offline",
            used_fallback=True,
            parsed=fallback_factory() if fallback_factory else None,
        )


@pytest.mark.asyncio
async def test_three_lodging_options_guarantee_at_least_one_clean_and_user_can_choose_dealbreaker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prvé 3 najlacnejšie hotely majú dealbreaker, 4. je čistý -> vráti 3 možnosti (min. 1 čistú),
    predvolí čistú a používateľ si napriek tomu môže vybrať aj lacnejšiu s dealbreakerom."""
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search.json":
            engine = request.url.params.get("engine")
            if engine == "google_flights":
                return httpx.Response(
                    200,
                    json={
                        "best_flights": [
                            {
                                "price": 120,
                                "flights": [
                                    {
                                        "airline": "Ryanair",
                                        "departure_airport": {"id": "BUD"},
                                        "arrival_airport": {"id": "FCO"},
                                    }
                                ],
                            }
                        ]
                    },
                )
            if engine == "google_hotels":
                return httpx.Response(
                    200,
                    json={
                        "properties": [
                            {
                                "name": "Cheap Hostel Buggy",
                                "total_rate": {"extracted_lowest": 110},
                                "reviews_snippets": ["Found bedbugs in the mattress!"],
                            },
                            {
                                "name": "Budget Mold Inn",
                                "total_rate": {"extracted_lowest": 140},
                                "reviews_snippets": ["Black mold all over the bathroom."],
                            },
                            {
                                "name": "Dirty Roach Motel",
                                "total_rate": {"extracted_lowest": 160},
                                "reviews_snippets": ["Saw cockroaches near the bed."],
                            },
                            {
                                "name": "Clean Roma Comfort",
                                "total_rate": {"extracted_lowest": 210},
                                "reviews_snippets": ["Spotless clean room, quiet and friendly staff."],
                            },
                        ]
                    },
                )
        return httpx.Response(404)

    ics_path = tmp_path / "cal.ics"
    ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        search = CompositeTravelSearchConnector(
            routing_fixtures_path=DATA_FIXTURES / "routing_fixtures.json",
            flight_catalog_path=DATA_FIXTURES / "flight_catalog.json",
            lodging_catalog_path=DATA_FIXTURES / "lodging_catalog.json",
            trust_policy=SourceTrustPolicy(),
            cache=SQLiteTTLCache(tmp_path / "cache.sqlite"),
            serpapi_api_key="test-serp",
            http_client=client,
        )
        cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(tmp_path / "appr.sqlite"))
        ra = ReviewAnalystAgent(_FallbackLLM())  # type: ignore[arg-type]
        tp = TravelPlannerAgent(
            calendar_guardian=cg,
            review_analyst=ra,
            travel_search=search,
        )
        orch = SuiteOrchestrator(
            travel_planner=tp,
            review_analyst=ra,
            calendar_guardian=cg,
            checkpoint_db_path=tmp_path / "cp.sqlite",
        )

        turn = await orch.handle_message(
            "t-3hotels",
            "Prešov -> Rím 2027-06-10 až 2027-06-13, 2 osoby",
        )
        assert turn.status == "completed"
        assert len(turn.lodging_options) == 3

        clean_opts = [o for o in turn.lodging_options if not o.has_dealbreaker]
        db_opts = [o for o in turn.lodging_options if o.has_dealbreaker]
        assert len(clean_opts) >= 1
        assert clean_opts[0].hotel_name == "Clean Roma Comfort"
        assert clean_opts[0].is_selected is True
        assert turn.budget is not None
        assert turn.budget.lodging_total == Decimal("210.00")

        # Používateľ sa vedome rozhodne pre najlacnejší hotel aj s dealbreakerom
        app = create_web_app(orch, review_analyst=ra)
        web = TestClient(app)
        resp = web.post(
            "/api/lodging/select",
            json={"thread_id": "t-3hotels", "option_id": db_opts[0].option_id},
        )
        assert resp.status_code == 200
        selected_turn = resp.json()
        assert selected_turn["status"] == "completed"
        assert Decimal(selected_turn["budget"]["lodging_total"]) == Decimal("110.00")
        assert any("DEALBREAKER_WARNING" in w for w in selected_turn["warnings"])
        chosen_cards = [o for o in selected_turn["lodging_options"] if o["is_selected"]]
        assert len(chosen_cards) == 1
        assert chosen_cards[0]["hotel_name"] == "Cheap Hostel Buggy"


def test_url_slug_and_html_metadata_parsing() -> None:
    slug = extract_product_name_from_url_slug(
        "https://www.alza.sk/sony-wh-1000xm5-cierne-d7198744.htm"
    )
    assert slug.lower() == "sony wh 1000xm5 cierne"

    html_doc = """
    <html><head><title>Sony WH-1000XM5 | Alza.sk</title>
    <script type="application/ld+json">
    {"@context":"https://schema.org","@type":"Product","name":"Sony WH-1000XM5 Black",
     "review":[{"reviewBody":"Great ANC and battery life.","reviewRating":{"ratingValue":5}}]}
    </script></head><body></body></html>
    """
    name, revs = parse_product_metadata_from_html(html_doc)
    assert name == "Sony WH-1000XM5 Black"
    assert len(revs) == 1

    # Anti-bot / Cloudflare challenge page must NOT be parsed as a product title
    cf_html = "<html><head><title>Just a moment...</title></head><body>cf-browser-verification</body></html>"
    cf_name, cf_revs = parse_product_metadata_from_html(cf_html)
    assert cf_name is None
    assert cf_revs == []


@pytest.mark.asyncio
async def test_product_review_search_gemini_grounding_and_serpapi_fallback(tmp_path: Path) -> None:
    ra = ReviewAnalystAgent(_FallbackLLM())  # type: ignore[arg-type]

    # 1. Gemini Google Search Grounding (URL vstup s 403 -> slug -> Gemini grounding naprieč stránkami)
    async def gemini_handler(request: httpx.Request) -> httpx.Response:
        if "alza.sk" in str(request.url):
            return httpx.Response(403, text="Forbidden")
        if ":generateContent" in request.url.path:
            body = json.loads(request.content.decode("utf-8"))
            assert body.get("tools") == [{"google_search": {}}]
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "pros": ["Výborné ANC", "Dlhá výdrž batérie 30 h"],
                                                "cons": ["Nedajú sa zložiť do kompaktnej veľkosti"],
                                                "dealbreaker_excerpts": [],
                                                "freshness_note": "Recenzie z rokov 2025–2026.",
                                            }
                                        )
                                    }
                                ]
                            },
                            "groundingMetadata": {
                                "groundingChunks": [
                                    {"web": {"uri": "https://www.rtings.com/headphones/reviews/sony/wh-1000xm5", "title": "RTINGS Review"}},
                                    {"web": {"uri": "https://www.reddit.com/r/headphones/sony_xm5", "title": "Reddit r/headphones"}},
                                ]
                            },
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)) as client:
        searcher = ProductReviewSearchConnector(
            review_analyst=ra,
            cache=SQLiteTTLCache(tmp_path / "p_cache1.sqlite"),
            gemini_api_key="gem-key",
            http_client=client,
        )
        res = await searcher.search_and_analyze(
            "https://www.alza.sk/sony-wh-1000xm5-cierne-d7198744.htm",
            language="sk",
        )
        assert res.search_mode == "gemini_grounding"
        assert "sony" in res.product_name.lower()
        assert "Výborné ANC" in res.report.pros
        assert len(res.sources) >= 3  # zadaný odkaz + RTINGS + Reddit
        assert any("rtings.com" in s.domain for s in res.sources)
        assert any("reddit.com" in s.domain for s in res.sources)

    # 2. Fallback na SerpApi ak Gemini Grounding vráti 403
    async def fallback_handler(request: httpx.Request) -> httpx.Response:
        if ":generateContent" in request.url.path:
            return httpx.Response(403, json={"error": {"message": "Grounding requires paid tier"}})
        if request.url.path == "/search.json":
            return httpx.Response(
                200,
                json={
                    "organic_results": [
                        {
                            "title": "Dyson V15 Review - TechRadar",
                            "link": "https://www.techradar.com/reviews/dyson-v15",
                            "snippet": "Great suction power and clean filtration, but expensive.",
                        },
                        {
                            "title": "Dyson V15 Long-term - Reddit",
                            "link": "https://www.reddit.com/r/VacuumCleaners/dyson_v15",
                            "snippet": "Reliable motor, battery is good, a bit noisy on boost.",
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fallback_handler)) as client:
        searcher = ProductReviewSearchConnector(
            review_analyst=ra,
            cache=SQLiteTTLCache(tmp_path / "p_cache2.sqlite"),
            gemini_api_key="gem-key",
            serpapi_api_key="serp-key",
            http_client=client,
        )
        res = await searcher.search_and_analyze("Dyson V15 Detect", language="en")
        assert res.search_mode == "serpapi"
        assert len(res.sources) == 2
        assert len(res.report.pros) >= 1

        # Over aj cez Web API endpoint /api/reviews/search
        ics_path = tmp_path / "cal2.ics"
        ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")
        cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(tmp_path / "a2.sqlite"))
        tp = TravelPlannerAgent(calendar_guardian=cg, review_analyst=ra)
        orch = SuiteOrchestrator(
            travel_planner=tp,
            review_analyst=ra,
            calendar_guardian=cg,
            checkpoint_db_path=tmp_path / "c2.sqlite",
        )
        app = create_web_app(orch, review_analyst=ra, product_review_search=searcher)
        web = TestClient(app)
        api_resp = web.post("/api/reviews/search", json={"query_or_url": "Dyson V15 Detect", "language": "en"})
        assert api_resp.status_code == 200
        assert api_resp.json()["search_mode"] == "serpapi"


@pytest.mark.asyncio
async def test_review_analyst_translates_reviews_to_selected_language() -> None:
    from drevel.contracts.reviews import ReviewItem

    seen_prompts: list[str] = []

    class _TranslatingRouter:
        async def generate(self, prompt, schema=None, *, allow_fallback=True, fallback_factory=None, **kwargs):
            seen_prompts.append(prompt)
            assert schema is not None
            if "natural English" in prompt:
                return LLMResult(
                    content="{}",
                    model="gemini-test",
                    used_fallback=False,
                    parsed=schema(
                        pros=["Clean room near the center"],
                        cons=["Black mold in the bathroom"],
                        translated_dealbreaker_excerpts=["Black mold found in the bathroom."],
                        freshness_note="Recent reviews.",
                    ),
                )
            return LLMResult(
                content="{}",
                model="gemini-test",
                used_fallback=False,
                parsed=schema(
                    pros=["Čistá izba blízko centra"],
                    cons=["Čierna pleseň v kúpeľni"],
                    translated_dealbreaker_excerpts=["V kúpeľni bola čierna pleseň."],
                    freshness_note="Aktuálne recenzie.",
                ),
            )

    analyst = ReviewAnalystAgent(_TranslatingRouter())  # type: ignore[arg-type]

    # EN review translated into Slovak when language="sk"
    sk_report = await analyst.analyze(
        "Hotel Roma",
        [ReviewItem(source="Google", text="Clean room near center, but black mold in the bathroom.")],
        language="sk",
    )
    assert "prelož" in seen_prompts[0].lower()
    assert sk_report.pros == ["Čistá izba blízko centra"]
    assert sk_report.has_hard_fail is True
    assert sk_report.dealbreakers[0].evidence_excerpt == "V kúpeľni bola čierna pleseň."

    # SK review translated into English when language="en"
    en_report = await analyst.analyze(
        "Hotel Roma",
        [ReviewItem(source="Google", text="Čistá izba, ale v kúpeľni bola pleseň.")],
        language="en",
    )
    assert "natural english" in seen_prompts[1].lower()
    assert en_report.pros == ["Clean room near the center"]
    assert en_report.has_hard_fail is True
    assert en_report.dealbreakers[0].evidence_excerpt == "Black mold found in the bathroom."
