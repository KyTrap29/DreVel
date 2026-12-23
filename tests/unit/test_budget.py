from decimal import Decimal
import pytest

from agent_suite.contracts.enums import PartyMode, TransportMode
from agent_suite.contracts.travel import LegCost, PartyConfig
from agent_suite.agents.travel_planner.budget import (
    FeederOption,
    evaluate_budget,
    select_best_feeder,
)


def test_select_best_feeder_round_trip_multiplier_and_ignores_nights() -> None:
    one_way_cheaper_raw = LegCost(
        mode=TransportMode.BUS,
        amount_eur=Decimal("18.00"),
        is_total_for_party=True,
        is_round_trip=False,
        provider="RegioJet",
    )
    already_round_trip = LegCost(
        mode=TransportMode.TRAIN,
        amount_eur=Decimal("30.00"),
        is_total_for_party=True,
        is_round_trip=True,
        provider="ZSSK",
    )

    best_n2 = select_best_feeder([one_way_cheaper_raw, already_round_trip], round_trip=True, nights=2)
    best_n10 = select_best_feeder([one_way_cheaper_raw, already_round_trip], round_trip=True, nights=10)

    # 18 * 2 = 36 > 30, takže vyhrá už obojsmerný vlak; nights nemá vplyv.
    assert best_n2 is already_round_trip
    assert best_n10 is already_round_trip


def test_select_best_feeder_party_scale_normalization() -> None:
    party = PartyConfig(mode=PartyMode.GROUP, headcount=4)
    per_person_leg = LegCost(
        mode=TransportMode.TRAIN,
        amount_eur=Decimal("20.00"),
        is_total_for_party=False,
        is_round_trip=True,
        provider="A",
    )
    group_total_leg = LegCost(
        mode=TransportMode.BUS,
        amount_eur=Decimal("100.00"),
        is_total_for_party=True,
        is_round_trip=True,
        provider="B",
    )

    # 20 * 4 = 80 < 100
    best = select_best_feeder(
        [group_total_leg, per_person_leg],
        round_trip=True,
        nights=3,
        party=party,
    )
    assert best is per_person_leg


def test_select_best_feeder_value_of_time_and_tie_breakers() -> None:
    slow_cheap = LegCost(
        mode=TransportMode.BUS,
        amount_eur=Decimal("15.00"),
        is_total_for_party=True,
        is_round_trip=True,
        provider="BusCo",
        is_estimated=False,
    )
    fast_pricier = LegCost(
        mode=TransportMode.TRAIN,
        amount_eur=Decimal("20.00"),
        is_total_for_party=True,
        is_round_trip=True,
        provider="RailCo",
        is_estimated=False,
    )
    meta = [
        FeederOption(leg=slow_cheap, duration_min=180),   # 15 + 3 * 12 = 51
        FeederOption(leg=fast_pricier, duration_min=45),  # 20 + 0.75 * 12 = 29
    ]

    best = select_best_feeder(
        [slow_cheap, fast_pricier],
        round_trip=True,
        nights=2,
        option_metadata=meta,
        vo_t_eur_per_hour=Decimal("12.00"),
    )
    assert best is fast_pricier


def test_select_best_feeder_tie_break_estimated_false_wins() -> None:
    estimated_leg = LegCost(
        mode=TransportMode.TRAIN,
        amount_eur=Decimal("25.00"),
        is_total_for_party=True,
        is_round_trip=True,
        provider="ZSSK",
        is_estimated=True,
    )
    exact_leg = LegCost(
        mode=TransportMode.TRAIN,
        amount_eur=Decimal("25.00"),
        is_total_for_party=True,
        is_round_trip=True,
        provider="ZSSK",
        is_estimated=False,
    )
    meta = [
        FeederOption(leg=estimated_leg, duration_min=60),
        FeederOption(leg=exact_leg, duration_min=60),
    ]

    best = select_best_feeder([estimated_leg, exact_leg], round_trip=True, nights=1, option_metadata=meta)
    assert best is exact_leg


def test_evaluate_budget_totals_and_degraded_flag() -> None:
    party = PartyConfig(mode=PartyMode.COUPLE, headcount=2)
    feeder = LegCost(
        mode=TransportMode.TRAIN,
        amount_eur=Decimal("15.00"),
        is_total_for_party=False,
        is_round_trip=False,  # 15 * 2 (headcount) * 2 (round_trip) = 60
        is_estimated=False,
    )
    flight = LegCost(
        mode=TransportMode.FLIGHT,
        amount_eur=Decimal("120.00"),
        is_total_for_party=False,
        is_round_trip=True,  # 120 * 2 = 240
        is_estimated=True,   # nastaví degraded_data=True
    )
    lodging = LegCost(
        mode=TransportMode.OTHER, 
        amount_eur=Decimal("200.00"),
        is_total_for_party=True,
        is_round_trip=True,
        is_estimated=False,
    )

    result = evaluate_budget(
        party=party,
        nights=3,
        feeder=feeder,
        flight=flight,
        lodging=lodging,
        flight_limit=Decimal("300.00"),
        total_limit=Decimal("600.00"),
    )

    assert result.computed_total_eur == Decimal("500.00")
    assert result.per_person_eur == Decimal("250.00")
    assert result.degraded_data is True


def test_evaluate_budget_raises_on_limit_exceeded() -> None:
    party = PartyConfig(mode=PartyMode.SOLO, headcount=1)
    feeder = LegCost(mode=TransportMode.TRAIN, amount_eur=Decimal("20.00"), is_round_trip=True)
    flight = LegCost(mode=TransportMode.FLIGHT, amount_eur=Decimal("250.00"), is_round_trip=True)
    lodging = LegCost(mode=TransportMode.TRAIN, amount_eur=Decimal("100.00"), is_round_trip=True)

    with pytest.raises(ValueError, match="flight_limit"):
        evaluate_budget(
            party=party,
            nights=2,
            feeder=feeder,
            flight=flight,
            lodging=lodging,
            flight_limit=Decimal("200.00"),
            total_limit=None,
        )