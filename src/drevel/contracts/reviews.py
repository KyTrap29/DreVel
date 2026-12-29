from datetime import date
from pydantic import BaseModel, ConfigDict, Field, model_validator

from drevel.contracts.enums import DealbreakerCategory


class ReviewItem(BaseModel):
    """Jedna recenzia ubytovania alebo služby (vstup pre Agenta 2)."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(..., min_length=1, description="Zdroj (napr. Booking, Google, fixture).")
    text: str = Field(..., min_length=1)
    review_date: date | None = None
    season: str | None = Field(default=None, description="Napr. 'winter', 'summer', 'spring'.")
    rating_raw: float | None = Field(default=None, ge=0, le=10)
    author_name: str | None = Field(default=None, description="Voliteľné meno autora recenzie (pre atribúciu).")
    author_uri: str | None = Field(default=None, description="Voliteľný odkaz na profil autora (pre atribúciu).")


class DealbreakerFlag(BaseModel):
    """Hard-fail príznak zistený v recenziách."""

    model_config = ConfigDict(extra="forbid")

    category: DealbreakerCategory
    evidence_excerpt: str = Field(..., min_length=1)
    review_date: date | None = None


class ReviewAnalysisReport(BaseModel):
    """Nevážený sumár plusov a mínusov + hard-fail dealbreakery (výstup Agenta 2)."""

    model_config = ConfigDict(extra="forbid")

    target_name: str = Field(..., min_length=1)
    pros: list[str] = Field(default_factory=list, description="Nevážený zoznam pozitív.")
    cons: list[str] = Field(default_factory=list, description="Nevážený zoznam negatív.")
    dealbreakers: list[DealbreakerFlag] = Field(default_factory=list)
    has_hard_fail: bool = Field(
        default=False,
        description="Automaticky True, ak zoznam dealbreakers nie je prázdny.",
    )
    freshness_note: str | None = Field(
        default=None,
        description="Poznámka k čerstvosti dát (napr. 'Väčšina recenzií je z posledných 6 mesiacov').",
    )
    seasonality_note: str | None = Field(
        default=None,
        description="Poznámka k sezónnosti (napr. 'Zimné recenzie spomínajú chladné izby').",
    )
    attributions: list[str] = Field(
        default_factory=list,
        description="Povinné atribúcie zdrojov/autorov (napr. Google Maps & mená autorov).",
    )

    @model_validator(mode="after")
    def sync_hard_fail(self) -> "ReviewAnalysisReport":
        self.has_hard_fail = len(self.dealbreakers) > 0
        return self

    @property
    def is_acceptable(self) -> bool:
        """Computed alias kompatibilný s pôvodným plánom (`not has_hard_fail`)."""
        return not self.has_hard_fail
