from decimal import Decimal, ROUND_HALF_UP
from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_suite.contracts.enums import PartyMode, TransportMode


class PartyConfig(BaseModel):
    """Konfigurácia cestovnej skupiny."""

    model_config = ConfigDict(extra="forbid")

    mode: PartyMode = PartyMode.SOLO
    headcount: int = Field(default=1, ge=1, description="Celkový počet osôb")

    @model_validator(mode="after")
    def validate_headcount_vs_mode(self) -> "PartyConfig":
        if self.mode == PartyMode.SOLO and self.headcount != 1:
            raise ValueError("Pre režim 'solo' musí byť headcount presne 1.")
        if self.mode == PartyMode.COUPLE and self.headcount != 2:
            raise ValueError("Pre režim 'couple' musí byť headcount presne 2.")
        if self.mode == PartyMode.GROUP and self.headcount < 3:
            raise ValueError("Pre režim 'group' musí byť headcount aspoň 3.")
        return self


class LegCost(BaseModel):
    """Cena za jeden dopravný úsek (môže byť jednosmerný alebo obojsmerný)."""

    model_config = ConfigDict(extra="forbid")

    mode: TransportMode
    amount_eur: Decimal = Field(..., ge=0, description="Cena za osobu alebo spolu v EUR")
    is_total_for_party: bool = Field(
        default=True,
        description="Ak True, amount_eur je už pre celú skupinu; ak False, násobí sa headcount.",
    )
    is_round_trip: bool = Field(
        default=True,
        description="Ak True, cena už pokrýva cestu tam aj späť.",
    )
    provider: str | None = None
    is_estimated: bool = Field(
        default=False,
        description="True ak ide o fallback/odhad (nastaví degraded_data na True).",
    )


class BudgetEvaluation(BaseModel):
    """Povinný rozpočtový súčet pre Agenta 1.

    Počíta obojstranný prípoj na letisko + hlavnú dopravu + ubytovanie spolu.
    """

    model_config = ConfigDict(extra="forbid")

    party: PartyConfig
    feeder_to_airport: LegCost = Field(
        ...,
        description="Obojstranný prípoj na/z letiska (vlak/bus). Ak is_round_trip=False, počíta sa 2x.",
    )
    main_transport: LegCost = Field(..., description="Hlavná doprava (napr. let).")
    lodging_total: Decimal = Field(
        ...,
        ge=0,
        description="Celková cena ubytovania pre celú skupinu v EUR.",
    )
    computed_total_eur: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        description="Automaticky vypočítaný celkový súčet.",
    )
    per_person_eur: Decimal = Field(
        default=Decimal("0.00"),
        ge=0,
        description="Automaticky vypočítaná cena na osobu.",
    )
    degraded_data: bool = Field(
        default=False,
        description="True ak niektorá položka používa odhad/fallback dáta.",
    )

    @model_validator(mode="after")
    def compute_totals(self) -> "BudgetEvaluation":
        def _leg_total(leg: LegCost) -> Decimal:
            base = leg.amount_eur
            if not leg.is_round_trip:
                base = base * Decimal("2")
            if not leg.is_total_for_party:
                base = base * Decimal(self.party.headcount)
            return base

        feeder_cost = _leg_total(self.feeder_to_airport)
        main_cost = _leg_total(self.main_transport)
        total = (feeder_cost + main_cost + self.lodging_total).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        per_person = (total / Decimal(self.party.headcount)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        self.computed_total_eur = total
        self.per_person_eur = per_person
        self.degraded_data = (
            self.degraded_data
            or self.feeder_to_airport.is_estimated
            or self.main_transport.is_estimated
        )
        return self