from enum import Enum


class PriorityLevel(str, Enum):
    """Priorita udalostí v kalendári (Agent 3).

    Poradie dôležitosti: CRITICAL > HIGH > MEDIUM > LOW
    """

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class PartyMode(str, Enum):
    """Režim cestovnej skupiny (Agent 1)."""

    SOLO = "solo"
    COUPLE = "couple"
    GROUP = "group"


class TransportMode(str, Enum):
    """Typ dopravy pre jednotlivé úseky cesty."""

    TRAIN = "train"
    BUS = "bus"
    FLIGHT = "flight"
    CAR = "car"
    OTHER = "other"


class DealbreakerCategory(str, Enum):
    """Hard-fail kategórie pre Agenta 2."""

    BEDBUGS = "bedbugs"          # ploštice
    MOLD = "mold"                # pleseň
    SAFETY = "safety"            # bezpečnosť
    HYGIENE = "hygiene"          # hygiena
