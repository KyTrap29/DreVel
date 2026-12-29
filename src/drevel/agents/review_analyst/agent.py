from __future__ import annotations

from pydantic import BaseModel, Field

from drevel.agents.review_analyst.heuristics import (
    build_freshness_note,
    build_seasonality_note,
    detect_dealbreakers,
    extract_fallback_pros_cons,
)
from drevel.contracts import DealbreakerFlag, ReviewAnalysisReport, ReviewItem
from drevel.core.llm_router import LLMRouter


class _LLMSummaryPayload(BaseModel):
    """Pomocná schéma pre štruktúrovaný výstup z LLMRouter."""

    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)
    dealbreakers: list[DealbreakerFlag] = Field(default_factory=list)
    translated_dealbreaker_excerpts: list[str] = Field(default_factory=list)
    freshness_note: str | None = None
    seasonality_note: str | None = None


def _merge_dealbreakers(
    heuristic_flags: list[DealbreakerFlag],
    llm_flags: list[DealbreakerFlag],
) -> list[DealbreakerFlag]:
    """Zjednotí deterministické a prípadné LLM dealbreakery bez duplikátov."""
    merged: list[DealbreakerFlag] = list(heuristic_flags)
    seen = {
        (f.category, f.evidence_excerpt.strip().lower(), f.review_date)
        for f in heuristic_flags
    }
    for flag in llm_flags:
        key = (flag.category, flag.evidence_excerpt.strip().lower(), flag.review_date)
        if key not in seen:
            seen.add(key)
            merged.append(flag)
    return merged


def _dedup_preserve_order(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = " ".join(item.split()).strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


class ReviewAnalystAgent:
    """Agent 2: nevážený sumár plusov/mínusov, dealbreakery, čerstvosť a sezónnosť."""

    def __init__(self, llm_router: LLMRouter) -> None:
        self._router = llm_router

    async def analyze(
        self,
        subject_type: str,
        reviews: list[ReviewItem],
        *,
        language: str = "sk",
    ) -> ReviewAnalysisReport:
        lang = "en" if str(language).strip().lower().startswith("en") else "sk"
        cleaned_subject = subject_type.strip() or "unknown"
        if not reviews:
            return ReviewAnalysisReport(
                target_name=cleaned_subject,
                pros=[],
                cons=[],
                dealbreakers=[],
                has_hard_fail=False,
                freshness_note=(
                    "No reviews available to analyze."
                    if lang == "en"
                    else "Žiadne recenzie na analýzu."
                ),
                seasonality_note=None,
            )

        heuristic_dealbreakers = detect_dealbreakers(reviews)
        heuristic_freshness = build_freshness_note(reviews, language=lang)
        heuristic_seasonality = build_seasonality_note(reviews, language=lang)
        fallback_pros, fallback_cons = extract_fallback_pros_cons(reviews)

        prompt = self._build_prompt(
            cleaned_subject,
            reviews,
            language=lang,
            heuristic_dealbreakers=heuristic_dealbreakers,
        )

        def _fallback() -> _LLMSummaryPayload:
            return _LLMSummaryPayload(
                pros=fallback_pros,
                cons=fallback_cons,
                freshness_note=heuristic_freshness,
                seasonality_note=heuristic_seasonality,
            )

        result = await self._router.generate(
            prompt,
            schema=_LLMSummaryPayload,
            allow_fallback=True,
            fallback_factory=_fallback,
        )

        payload = result.parsed if result.parsed is not None else _fallback()

        pros = _dedup_preserve_order(payload.pros or fallback_pros)
        cons = _dedup_preserve_order(payload.cons or fallback_cons)

        # Ak LLM vrátil preklady citácií deterministických dealbreakerov, použijeme ich
        localized_heuristics = list(heuristic_dealbreakers)
        if (
            heuristic_dealbreakers
            and len(payload.translated_dealbreaker_excerpts) == len(heuristic_dealbreakers)
        ):
            localized_heuristics = [
                flag.model_copy(update={"evidence_excerpt": translated.strip()})
                if translated and translated.strip()
                else flag
                for flag, translated in zip(
                    heuristic_dealbreakers,
                    payload.translated_dealbreaker_excerpts,
                    strict=True,
                )
            ]

        # Hard-fail dealbreakery vždy garantujeme deterministickou vrstvou + zlučujeme LLM zistenia
        dealbreakers = _merge_dealbreakers(localized_heuristics, payload.dealbreakers)

        freshness_note = payload.freshness_note or heuristic_freshness
        seasonality_note = payload.seasonality_note or heuristic_seasonality

        attributions: list[str] = []
        has_google_places = any(
            "google" in (r.source or "").lower() for r in reviews
        )
        if has_google_places:
            attributions.append("Powered by Google / Google Maps")
        for r in reviews:
            if r.author_name:
                label = (
                    f"{r.author_name} ({r.author_uri})"
                    if r.author_uri
                    else r.author_name
                )
                if label not in attributions:
                    attributions.append(label)

        return ReviewAnalysisReport(
            target_name=cleaned_subject,
            pros=pros,
            cons=cons,
            dealbreakers=dealbreakers,
            has_hard_fail=len(dealbreakers) > 0,
            freshness_note=freshness_note,
            seasonality_note=seasonality_note,
            attributions=attributions,
        )

    @staticmethod
    def _build_prompt(
        subject_type: str,
        reviews: list[ReviewItem],
        *,
        language: str = "sk",
        heuristic_dealbreakers: list[DealbreakerFlag] | None = None,
    ) -> str:
        formatted = "\n".join(
            f"- [{r.source} | date={r.review_date or 'n/a'} | season={r.season or 'n/a'} | rating={r.rating_raw if r.rating_raw is not None else 'n/a'}] {r.text}"
            for r in reviews
        )
        db_section = ""
        if heuristic_dealbreakers:
            db_lines = "\n".join(
                f"{idx + 1}. [{f.category.value}] {f.evidence_excerpt}"
                for idx, f in enumerate(heuristic_dealbreakers)
            )
            db_section = (
                "\nAlso translate each detected dealbreaker excerpt below into the target language "
                "in the exact same order inside `translated_dealbreaker_excerpts`:\n"
                f"{db_lines}\n"
                if language == "en"
                else "\nZároveň prelož každý nižšie uvedený úryvok dealbreakera do slovenčiny "
                "v presne rovnakom poradí do poľa `translated_dealbreaker_excerpts`:\n"
                f"{db_lines}\n"
            )

        if language == "en":
            return (
                "You are a review analyst. Create an UNWEIGHTED list of pros and cons "
                "without scores or weights. Translate ALL review points, notes, and excerpts "
                "into natural English regardless of the original language of the reviews. "
                "Return ONLY valid JSON with keys: pros, cons, freshness_note, seasonality_note, "
                "translated_dealbreaker_excerpts.\n"
                f"Subject: {subject_type}\n"
                "Reviews:\n"
                f"{formatted}"
                f"{db_section}"
            )

        return (
            "Si analytik recenzií. Vytvor NEVÁŽENÝ zoznam plusov (pros) a mínusov (cons) "
            "bez skórovania alebo váh. VŠETKY plusy, mínusy, poznámky aj citácie povinne prelož "
            "do prirodzenej slovenčiny bez ohľadu na pôvodný jazyk recenzií (napr. z angličtiny). "
            "Vráť iba platný JSON s kľúčmi: pros, cons, freshness_note, seasonality_note, "
            "translated_dealbreaker_excerpts.\n"
            f"Typ objektu: {subject_type}\n"
            "Recenzie:\n"
            f"{formatted}"
            f"{db_section}"
        )
