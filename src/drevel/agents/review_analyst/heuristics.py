from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Literal

from drevel.contracts import DealbreakerCategory, DealbreakerFlag, ReviewItem

DealbreakerCategoryLiteral = Literal["bedbugs", "mold", "safety", "hygiene"]

# Rozšírenie na ďalšie jazyky (napr. CS, DE, PL, FR):
# Pridaj celé slová/frázy do _EXACT_KEYWORDS a slovné kmene (napr. skloňované SK/CS)
# do _PREFIX_KEYWORDS nižšie.

_NEGATION_PREFIXES: tuple[str, ...] = (
    # EN
    "no ",
    "not ",
    "never ",
    "without ",
    "zero ",
    "free of ",
    # SK
    "žiadn",
    "bez ",
    "žiadne ",
    "žiadny ",
    "žiadna ",
    "nikdy ",
    "neboli ",
    "nebola ",
    "nie je ",
)

_EXACT_KEYWORDS: dict[DealbreakerCategoryLiteral, tuple[str, ...]] = {
    "bedbugs": (
        # EN
        "bed bug",
        "bedbugs",
        "bed-bug",
        "bed mites",
        # SK
        "ploštice",
        "ploštíc",
        "štípance v posteli",
    ),
    "mold": (
        # EN
        "mold",
        "mould",
        "mildew",
        "black mold",
        "fungus",
        # SK
        "pleseň",
        "plesne",
        "plesňou",
    ),
    "safety": (
        # EN
        "broken lock",
        "no lock",
        "unsafe",
        "theft",
        "stolen",
        "assault",
        "gas leak",
        "fire hazard",
        "exposed wiring",
        "shock hazard",
        "sparking",
        # SK
        "krádež",
        "ukradli",
        "rozbitý zámok",
        "bez zámku",
        "únik plynu",
        "požiarne riziko",
        "trčiace káble",
        "kopal prúd",
        "iskrenie",
    ),
    "hygiene": (
        # EN
        "cockroach",
        "cockroaches",
        "roaches",
        "rodent",
        "rat",
        "rats",
        "mice",
        "feces",
        "excrement",
        "vomit",
        "filthy",
        "biohazard",
        "contaminated",
        # SK
        "šváb",
        "šváby",
        "hlodavec",
        "hlodavce",
        "potkan",
        "potkany",
        "myši",
        "hnusná špina",
    ),
}

_PREFIX_KEYWORDS: dict[DealbreakerCategoryLiteral, tuple[str, ...]] = {
    "bedbugs": ("ploštic",),
    "mold": ("plesniv",),
    "safety": ("nebezpeč",),
    "hygiene": ("výkal", "exkrement", "zvratk", "kontamin", "hlodav"),
}

_POSITIVE_HINTS: tuple[str, ...] = (
    "great",
    "good",
    "clean",
    "reliable",
    "quiet",
    "fast",
    "recommend",
    "value",
    "super",
    "skvel",
    "dobr",
    "čist",
    "spoľahliv",
    "tich",
    "rýchl",
    "odporúč",
)

_NEGATIVE_HINTS: tuple[str, ...] = (
    "bad",
    "terrible",
    "awful",
    "noisy",
    "slow",
    "broken",
    "expensive",
    "disappointed",
    "zlý",
    "zlá",
    "hrozn",
    "hlučn",
    "pomal",
    "pokazen",
    "drah",
    "sklam",
)

_CLAUSE_BREAK_PATTERN = re.compile(
    r"[.!?;,\n]|\b(?:but|however|though|although|yet|ale|avšak|avsak|lenže|lenze)\b",
    re.IGNORECASE,
)


def _compile_patterns() -> dict[DealbreakerCategoryLiteral, list[re.Pattern[str]]]:
    compiled: dict[DealbreakerCategoryLiteral, list[re.Pattern[str]]] = {}
    categories: tuple[DealbreakerCategoryLiteral, ...] = ("bedbugs", "mold", "safety", "hygiene")
    for category in categories:
        patterns: list[re.Pattern[str]] = []
        for phrase in _EXACT_KEYWORDS.get(category, ()):
            patterns.append(re.compile(rf"(?<!\w){re.escape(phrase.lower())}(?!\w)"))
        for stem in _PREFIX_KEYWORDS.get(category, ()):
            patterns.append(re.compile(rf"(?<!\w){re.escape(stem.lower())}"))
        compiled[category] = patterns
    return compiled


_COMPILED_PATTERNS = _compile_patterns()


def _is_negated_match(lowered_text: str, match_start: int) -> bool:
    """Overí, či bezprostredný kontext v tej istej klauzule nepopiera výskyt problému."""
    prefix_start = max(0, match_start - 48)
    window = lowered_text[prefix_start:match_start]

    parts = _CLAUSE_BREAK_PATTERN.split(window)
    normalized = " ".join(parts[-1].lower().split())

    if not normalized:
        return False

    padded = f" {normalized} "
    return any(
        normalized.endswith(neg.strip()) or f" {neg}" in padded
        for neg in _NEGATION_PREFIXES
    )


def _extract_excerpt(text: str, start: int, end: int, radius: int = 45) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    excerpt = " ".join(text[left:right].split())
    if left > 0:
        excerpt = "..." + excerpt
    if right < len(text):
        excerpt = excerpt + "..."
    return excerpt or text.strip()


def detect_dealbreakers(reviews: list[ReviewItem]) -> list[DealbreakerFlag]:
    """Deterministicky vyhľadá hard-fail dealbreakery v zozname recenzií."""
    flags: list[DealbreakerFlag] = []
    seen: set[tuple[str, str, str | None]] = set()

    for item in reviews:
        text = item.text
        lowered = text.lower()
        for category, patterns in _COMPILED_PATTERNS.items():
            for pattern in patterns:
                non_negated_match = None
                for match in pattern.finditer(lowered):
                    if not _is_negated_match(lowered, match.start()):
                        non_negated_match = match
                        break

                if non_negated_match is not None:
                    excerpt = _extract_excerpt(
                        text,
                        non_negated_match.start(),
                        non_negated_match.end(),
                    )
                    date_str = item.review_date.isoformat() if item.review_date else None
                    dedup_key = (category, excerpt.lower(), date_str)
                    if dedup_key not in seen:
                        seen.add(dedup_key)
                        flags.append(
                            DealbreakerFlag(
                                category=DealbreakerCategory(category),
                                evidence_excerpt=excerpt,
                                review_date=item.review_date,
                            )
                        )
                    break  # jedna vlajka na kategóriu v rámci jednej recenzie stačí
    return flags


def build_freshness_note(
    reviews: list[ReviewItem],
    *,
    reference_date: date | None = None,
    language: str = "sk",
) -> str | None:
    """Vráti stručnú poznámku o čerstvosti recenzií (alebo None, ak chýbajú dátumy)."""
    dated = [r.review_date for r in reviews if r.review_date is not None]
    if not dated:
        return None

    ref = reference_date or datetime.now(timezone.utc).date()
    recent_count = sum(1 for d in dated if (ref - d).days <= 180)
    newest = max(dated)
    oldest = min(dated)
    ratio = recent_count / len(dated)

    if language == "en":
        if ratio >= 0.6:
            return (
                f"Most reviews ({recent_count}/{len(dated)}) are from the last 6 months "
                f"(range {oldest.isoformat()} to {newest.isoformat()})."
            )
        return (
            f"Older data: only {recent_count}/{len(dated)} reviews are from the last 6 months "
            f"(range {oldest.isoformat()} to {newest.isoformat()})."
        )

    if ratio >= 0.6:
        return (
            f"Väčšina recenzií ({recent_count}/{len(dated)}) je z posledných 6 mesiacov "
            f"(rozsah {oldest.isoformat()} až {newest.isoformat()})."
        )
    return (
        f"Staršie dáta: len {recent_count}/{len(dated)} recenzií je z posledných 6 mesiacov "
        f"(rozsah {oldest.isoformat()} až {newest.isoformat()})."
    )


def build_seasonality_note(
    reviews: list[ReviewItem],
    *,
    language: str = "sk",
) -> str | None:
    """Vráti poznámku o sezónnosti, ak sú uvedené sezóny."""
    seasons = sorted({r.season.strip().lower() for r in reviews if r.season and r.season.strip()})
    if not seasons:
        return None
    if language == "en":
        return "Seasons mentioned in reviews: " + ", ".join(seasons) + "."
    return "Zachytené sezóny v recenziách: " + ", ".join(seasons) + "."


def extract_fallback_pros_cons(reviews: list[ReviewItem]) -> tuple[list[str], list[str]]:
    """Jednoduchý nevážený fallback sumár plusov/mínusov bez LLM."""
    pros: list[str] = []
    cons: list[str] = []

    for item in reviews:
        lowered = item.text.lower()
        snippet = " ".join(item.text.split())
        if len(snippet) > 120:
            snippet = snippet[:117] + "..."

        is_pos = any(h in lowered for h in _POSITIVE_HINTS) or (
            item.rating_raw is not None and item.rating_raw >= 7.5
        )
        is_neg = any(h in lowered for h in _NEGATIVE_HINTS) or (
            item.rating_raw is not None and item.rating_raw <= 4.0
        )

        if is_pos and snippet not in pros:
            pros.append(snippet)
        if is_neg and snippet not in cons:
            cons.append(snippet)

    return pros[:8], cons[:8]
