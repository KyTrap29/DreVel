from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from drevel.contracts.enums import PartyMode
from drevel.contracts.travel import BudgetEvaluation, LegCost, PartyConfig

CENT = Decimal("0.01")
DEFAULT_VOT_EUR_PER_HOUR = Decimal("12.00")
DEFAULT_GROUP_DISCOUNT_TIERS: tuple[tuple[int, Decimal], ...] = (
    (3, Decimal("0.05")),
    (5, Decimal("0.10")),
    (8, Decimal("0.15")),
)


@dataclass(frozen=True)
class FeederOption:
    """Obalové DTO mimo LegCost, ktoré nesie čas presunu a prestupy pre prípoj."""

    leg: LegCost
    duration_min: int
    transfers: int = 0

    def __post_init__(self) -> None:
        if self.duration_min < 0:
            raise ValueError("duration_min nemôže byť záporné.")
        if self.transfers < 0:
            raise ValueError("transfers nemôže byť záporné.")


@dataclass(frozen=True)
class BudgetPolicyConfig:
    """Konfigurovateľné parametre pre výpočet rozpočtu, zľavy a pomer cena/rýchlosť."""

    vo_t_eur_per_hour: Decimal = DEFAULT_VOT_EUR_PER_HOUR
    max_extra_duration_min: int | None = None
    enable_group_discounts: bool = False
    group_discount_tiers: tuple[tuple[int, Decimal], ...] = DEFAULT_GROUP_DISCOUNT_TIERS


def _round_eur(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _normalize_leg_total(
    leg: LegCost,
    *,
    headcount: int,
    round_trip: bool,
) -> Decimal:
    """Zjednotí cenu položky na celkovú sumu pre skupinu (s rešpektovaním round_trip)."""
    if headcount < 1:
        raise ValueError("headcount musí byť >= 1.")

    total = Decimal(leg.amount_eur)
    if not leg.is_total_for_party:
        total *= Decimal(headcount)

    if round_trip and not leg.is_round_trip:
        total *= Decimal(2)

    return _round_eur(total)


def compute_group_discount(
    party: PartyConfig,
    subtotal: Decimal,
    policy: BudgetPolicyConfig | None = None,
) -> Decimal:
    """Vypočíta skupinovú zľavu podľa konfigurácie (všetko v Decimal)."""
    if (
        policy is None
        or not policy.enable_group_discounts
        or party.mode != PartyMode.GROUP
        or subtotal <= Decimal("0")
    ):
        return Decimal("0.00")

    applicable_rate = Decimal("0.00")
    for min_headcount, rate in sorted(policy.group_discount_tiers, key=lambda t: t[0]):
        if party.headcount >= min_headcount and rate > applicable_rate:
            applicable_rate = rate

    if applicable_rate <= Decimal("0"):
        return Decimal("0.00")
    return _round_eur(subtotal * applicable_rate)


def select_best_feeder(
    options: list[LegCost],
    round_trip: bool,
    nights: int,
    *,
    party: PartyConfig | None = None,
    option_metadata: Sequence[FeederOption] | None = None,
    duration_by_leg_id: Mapping[int, int] | None = None,
    max_extra_duration_min: int | None = None,
    vo_t_eur_per_hour: Decimal = DEFAULT_VOT_EUR_PER_HOUR,
) -> LegCost:
    """Vyberie najlepší prípoj na/z letiska podľa ceny, smeru, skupiny a pomeru cena/rýchlosť.

    Poznámka: `nights` sa do ceny prípoja nezapočítava. Časy presunu sa berú z
    `option_metadata` (FeederOption) alebo `duration_by_leg_id` mimo `LegCost`.
    """
    if nights < 0:
        raise ValueError("nights nemôže byť záporné.")
    if not options:
        raise ValueError("Zoznam options nesmie byť prázdny.")
    if vo_t_eur_per_hour < Decimal("0"):
        raise ValueError("vo_t_eur_per_hour nemôže byť záporné.")
    if max_extra_duration_min is not None and max_extra_duration_min < 0:
        raise ValueError("max_extra_duration_min nemôže byť záporné.")

    effective_party = party if party is not None else PartyConfig()
    headcount = effective_party.headcount

    meta_by_id: dict[int, FeederOption] = {}
    if option_metadata is not None:
        for item in option_metadata:
            meta_by_id[id(item.leg)] = item

    durations: dict[int, int] = {}
    for leg in options:
        leg_id = id(leg)
        if leg_id in meta_by_id:
            durations[leg_id] = meta_by_id[leg_id].duration_min
        elif duration_by_leg_id is not None and leg_id in duration_by_leg_id:
            dur = duration_by_leg_id[leg_id]
            if dur < 0:
                raise ValueError("duration_min nemôže byť záporné.")
            durations[leg_id] = dur
        else:
            durations[leg_id] = 0

    candidates = list(options)
    if max_extra_duration_min is not None and option_metadata is not None:
        fastest_min = min(durations[id(leg)] for leg in candidates)
        filtered = [
            leg
            for leg in candidates
            if (durations[id(leg)] - fastest_min) <= max_extra_duration_min
        ]
        if filtered:
            candidates = filtered

    def sort_key(leg: LegCost) -> tuple[Decimal, Decimal, int, int, str, str]:
        effective_cost = _normalize_leg_total(
            leg,
            headcount=headcount,
            round_trip=round_trip,
        )
        duration_min = durations[id(leg)]
        time_cost = (Decimal(duration_min) / Decimal("60")) * vo_t_eur_per_hour
        score = _round_eur(effective_cost + time_cost)
        provider_key = (leg.provider or "").lower()
        mode_key = leg.mode.value if hasattr(leg.mode, "value") else str(leg.mode)
        return (
            score,
            effective_cost,
            duration_min,
            1 if leg.is_estimated else 0,
            mode_key,
            provider_key,
        )

    return min(candidates, key=sort_key)


def evaluate_budget(
    party: PartyConfig,
    nights: int,
    feeder: LegCost,
    flight: LegCost,
    lodging: LegCost,
    flight_limit: Decimal | None,
    total_limit: Decimal | None,
    *,
    policy: BudgetPolicyConfig | None = None,
) -> BudgetEvaluation:
    """Deterministicky vypočíta celkový rozpočet, zľavu, cenu na osobu a degraded_data."""
    if nights < 0:
        raise ValueError("nights nemôže byť záporné.")

    feeder_total = _normalize_leg_total(feeder, headcount=party.headcount, round_trip=True)
    flight_total = _normalize_leg_total(
        flight,
        headcount=party.headcount,
        round_trip=flight.is_round_trip,
    )
    lodging_total = _normalize_leg_total(
        lodging,
        headcount=party.headcount,
        round_trip=False,
    )

    subtotal = _round_eur(feeder_total + flight_total + lodging_total)
    discount = compute_group_discount(party, subtotal, policy)
    computed_total = _round_eur(max(Decimal("0.00"), subtotal - discount))
    per_person = _round_eur(computed_total / Decimal(party.headcount))

    if flight_limit is not None and flight_total > flight_limit:
        raise ValueError(
            f"Cena letu ({flight_total} EUR) prekročila flight_limit ({flight_limit} EUR)."
        )
    if total_limit is not None and computed_total > total_limit:
        raise ValueError(
            f"Celkový rozpočet ({computed_total} EUR) prekročil total_limit ({total_limit} EUR)."
        )

    degraded = any(leg.is_estimated for leg in (feeder, flight, lodging))

    # Zachováme pôvodné LegCost objekty v BudgetEvaluation, aby sa nestratila ich sémantika.
    return BudgetEvaluation(
        party=party,
        feeder_to_airport=feeder,
        main_transport=flight,
        lodging_total=lodging_total,
        discount_eur=discount,
        computed_total_eur=computed_total,
        per_person_eur=per_person,
        degraded_data=degraded,
    )
