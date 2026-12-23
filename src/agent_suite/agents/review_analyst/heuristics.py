from __future__ import annotations

from datetime import date, datetime, timezone
import re
from typing import Literal

from agent_suite.contracts import DealbreakerFlag, ReviewItem

DealbreakerCategoryLiteral = Literal["bedbugs", "mold", "safety", "hygiene"]

# Rozšírenie na ďalšie jazyky (napr. CS, DE, PL, FR):
# Pridaj nové kľúčové slová/frázy do príslušnej kategórie v _KEYWORDS nižšie,
# prípadne vytvor jazykovo špecifické slovníky (napr. _CS_KEYWORDS) a zlúč ich
# v _compile_patterns() pred spustením detekcie.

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


_KEYWORDS: dict[DealbreakerCategoryLiteral, tuple[str, ...]] = {
    "bedbugs": (
        # EN
        "bed bug",
        "bedbugs",
        "bed-bug",
        "bed mites",
        # SK
        "ploštic",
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
        "plesniv",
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
        "nebezpeč",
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
        "myši",
        "výkal",
        "exkrement",
        "zvratk",
        "hnusná špina",
        "kontamin",
    ),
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


# Komentár pre ďalšie jazyky: pri rozširovaní na CS/DE/FR doplň do _NEGATION_PREFIXES a 
# _NEGATION_COORD_CONJUNCTIONS ich ekvivalenty, napr. oder, weder, ni

_NEGATION_COORD_CONJUNCTIONS: tuple[str, ...] = ("ani ", "or ", "nor ")

_CLAUSE_BREAK_PATTERN = re.compile(
    r"[.!?;,\n]|\b(?:but|however|though|although|yet|ale|avšak|avsak|lenže|lenze|avšak)\b",
    re.IGNORECASE,
)

def _is_negated_match(lowered_text: str, match_start: int) -> bool:
    """Overí, či bezprostredný kontext v tej istej klauzule nepopiera výskyt problému."""
    prefix_start = max(0, match_start - 48)
    window = lowered_text[prefix_start:match_start]

    # Odrež všetko pred posledným vetným/klauzulovým oddeľovačom alebo odporovacou spojkou
    parts = _CLAUSE_BREAK_PATTERN.split(window)
    normalized = " ".join(parts[-1].lower().split())

    if not normalized:
        return False

    padded = f" {normalized} "
    has_negation = any(
        normalized.endswith(neg.strip()) or f" {neg}" in padded
        for neg in _NEGATION_PREFIXES
    )
    if not has_negation:
        return False

    if any(f" {conj}" in padded for conj in _NEGATION_COORD_CONJUNCTIONS):
        return any(neg.strip() in padded for neg in _NEGATION_PREFIXES)
    return True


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
        for category, phrases in _KEYWORDS.items():
            for phrase in phrases:
                pattern = re.compile(re.escape(phrase.lower()))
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
                                category=category,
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

    if ratio >= 0.6:
        return (
            f"Väčšina recenzií ({recent_count}/{len(dated)}) je z posledných 6 mesiacov "
            f"(rozsah {oldest.isoformat()} až {newest.isoformat()})."
        )
    return (
        f"Staršie dáta: len {recent_count}/{len(dated)} recenzií je z posledných 6 mesiacov "
        f"(rozsah {oldest.isoformat()} až {newest.isoformat()})."
    )


def build_seasonality_note(reviews: list[ReviewItem]) -> str | None:
    """Vráti poznámku o sezónnosti, ak sú uvedené sezóny."""
    seasons = sorted({r.season.strip().lower() for r in reviews if r.season and r.season.strip()})
    if not seasons:
        return None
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