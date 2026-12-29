from __future__ import annotations

import re
from dataclasses import dataclass

from drevel.data.airports import AirportIndex, AirportRecord, normalize_city_name

__all__ = [
    "CityHubInfo",
    "canonical_city_key",
    "normalize_city_name",
    "resolve_city_info",
    "resolve_destination_airports",
    "resolve_origin_hubs",
    "slovak_inflection_candidates",
]


@dataclass(frozen=True)
class CityHubInfo:
    canonical_name: str
    country_code: str
    iata_codes: tuple[str, ...]
    coords: tuple[float, float] | None = None


_CITY_REGISTRY: dict[str, CityHubInfo] = {
    "presov": CityHubInfo("Prešov", "SK", ("KSC", "KRK", "BUD", "VIE", "BTS"), (49.0018, 21.2393)),
    "kosice": CityHubInfo("Košice", "SK", ("KSC", "BUD", "KRK", "VIE"), (48.7164, 21.2611)),
    "bratislava": CityHubInfo("Bratislava", "SK", ("BTS", "VIE"), (48.1486, 17.1077)),
    "zilina": CityHubInfo("Žilina", "SK", ("BTS", "VIE", "KRK"), (49.2231, 18.7394)),
    "banska bystrica": CityHubInfo("Banská Bystrica", "SK", ("BTS", "BUD", "VIE", "KSC"), (48.7363, 19.1462)),
    "poprad": CityHubInfo("Poprad", "SK", ("TAT", "KSC", "KRK", "VIE"), (49.0510, 20.2950)),
    "vienna": CityHubInfo("Vienna", "AT", ("VIE",), (48.2082, 16.3738)),
    "krakow": CityHubInfo("Kraków", "PL", ("KRK",), (50.0647, 19.9450)),
    "budapest": CityHubInfo("Budapest", "HU", ("BUD",), (47.4979, 19.0402)),
    "rome": CityHubInfo("Rome", "IT", ("FCO", "CIA"), (41.9028, 12.4964)),
    "paris": CityHubInfo("Paris", "FR", ("CDG", "ORY", "BVA"), (48.8566, 2.3522)),
    "lisbon": CityHubInfo("Lisbon", "PT", ("LIS",), (38.7223, -9.1393)),
    "prague": CityHubInfo("Prague", "CZ", ("PRG",), (50.0755, 14.4378)),
    "barcelona": CityHubInfo("Barcelona", "ES", ("BCN",), (41.3874, 2.1686)),
    "madrid": CityHubInfo("Madrid", "ES", ("MAD",), (40.4168, -3.7038)),
    "milan": CityHubInfo("Milan", "IT", ("BGY", "MXP", "LIN"), (45.4642, 9.1900)),
    "london": CityHubInfo("London", "GB", ("STN", "LTN", "LGW", "LHR"), (51.5072, -0.1276)),
    "berlin": CityHubInfo("Berlin", "DE", ("BER",), (52.5200, 13.4050)),
    "athens": CityHubInfo("Athens", "GR", ("ATH",), (37.9838, 23.7275)),
}

_ALIASES: dict[str, str] = {
    "presov": "presov",
    "presova": "presov",
    "presove": "presov",
    "kosice": "kosice",
    "kosic": "kosice",
    "ksc": "kosice",
    "bratislava": "bratislava",
    "bratislavy": "bratislava",
    "bts": "bratislava",
    "zilina": "zilina",
    "ziliny": "zilina",
    "banska bystrica": "banska bystrica",
    "banskej bystrice": "banska bystrica",
    "poprad": "poprad",
    "popradu": "poprad",
    "vieden": "vienna",
    "viedne": "vienna",
    "vienna": "vienna",
    "vie": "vienna",
    "krakov": "krakow",
    "krakova": "krakow",
    "krakow": "krakow",
    "krk": "krakow",
    "budapest": "budapest",
    "budapesti": "budapest",
    "bud": "budapest",
    "rim": "rome",
    "rima": "rome",
    "rime": "rome",
    "rome": "rome",
    "roma": "rome",
    "fco": "rome",
    "cia": "rome",
    "pariz": "paris",
    "pariza": "paris",
    "paris": "paris",
    "cdg": "paris",
    "ory": "paris",
    "lisabon": "lisbon",
    "lisabonu": "lisbon",
    "lisbon": "lisbon",
    "lis": "lisbon",
    "praha": "prague",
    "prahy": "prague",
    "prague": "prague",
    "prg": "prague",
    "barcelona": "barcelona",
    "barcelony": "barcelona",
    "bcn": "barcelona",
    "madrid": "madrid",
    "madridu": "madrid",
    "mad": "madrid",
    "milano": "milan",
    "milana": "milan",
    "milan": "milan",
    "bgy": "milan",
    "mxp": "milan",
    "londyn": "london",
    "londyna": "london",
    "london": "london",
    "stn": "london",
    "ltn": "london",
    "berlin": "berlin",
    "berlina": "berlin",
    "ber": "berlin",
    "ateny": "athens",
    "aten": "athens",
    "athens": "athens",
    "ath": "athens",
    # Krajiny (SK + EN) -> hlavné mestské / letiskové huby
    "taliansko": "rome",
    "talianska": "rome",
    "italy": "rome",
    "madarsko": "budapest",
    "madarska": "budapest",
    "hungary": "budapest",
    "rakusko": "vienna",
    "rakuska": "vienna",
    "austria": "vienna",
    "polsko": "krakow",
    "polska": "krakow",
    "poland": "krakow",
    "cesko": "prague",
    "ceska": "prague",
    "czechia": "prague",
    "czech republic": "prague",
    "spanielsko": "barcelona",
    "spanielska": "barcelona",
    "spain": "barcelona",
    "francuzsko": "paris",
    "francuzska": "paris",
    "france": "paris",
    "portugalsko": "lisbon",
    "portugalska": "lisbon",
    "portugal": "lisbon",
    "grecko": "athens",
    "grecka": "athens",
    "greece": "athens",
    "nemecko": "berlin",
    "nemecka": "berlin",
    "germany": "berlin",
    "anglicko": "london",
    "velka britania": "london",
    "uk": "london",
}

_DEFAULT_ORIGIN_HUBS: tuple[str, ...] = ("VIE", "BTS", "BUD", "KRK", "KSC")

_STRIP_SUFFIXES: tuple[str, ...] = (
    "iami",
    "iach",
    "iam",
    "ami",
    "och",
    "ach",
    "ich",
    "ou",
    "om",
    "ov",
    "am",
    "im",
    "em",
    "u",
    "a",
    "e",
    "y",
    "i",
)
_FEMININE_TO_A_SUFFIXES: tuple[str, ...] = ("ou", "u", "e", "y", "i")
_NEUTER_TO_O_SUFFIXES: tuple[str, ...] = ("om", "u", "a", "e")
_PLURAL_TO_E_SUFFIXES: tuple[str, ...] = ("iami", "iach", "iam", "ami", "ach", "och")
_MIN_STEM_LEN = 3


def slovak_inflection_candidates(norm: str) -> list[str]:
    """Vygeneruje kandidátne základné tvary odstránením slovenských pádových prípon.

    Konzervatívne: vyžaduje kmeň aspoň dĺžky 3 znaky a volajúci prijme iba kľúč,
    ktorý existuje v registri aliasov alebo v indexe letísk.
    """
    cleaned = normalize_city_name(norm)
    if not cleaned:
        return []

    candidates: list[str] = []

    def _add(cand: str) -> None:
        if cand and cand != cleaned and cand not in candidates:
            candidates.append(cand)

    # 1. Priame odseknutie pádovej prípony (napr. "splitu" -> "split", "londyna" -> "londyn")
    for suffix in _STRIP_SUFFIXES:
        if cleaned.endswith(suffix) and len(cleaned) - len(suffix) >= _MIN_STEM_LEN:
            _add(cleaned[: -len(suffix)])

    # 2. Obnovenie koncovky -a (ženský rod, napr. "barcelone" -> "barcelona", "malagy" -> "malaga")
    for suffix in _FEMININE_TO_A_SUFFIXES:
        if cleaned.endswith(suffix) and len(cleaned) - len(suffix) >= _MIN_STEM_LEN:
            _add(cleaned[: -len(suffix)] + "a")

    # 3. Obnovenie koncovky -o (stredný rod, napr. "portu" -> "porto", "brne" -> "brno")
    for suffix in _NEUTER_TO_O_SUFFIXES:
        if cleaned.endswith(suffix) and len(cleaned) - len(suffix) >= _MIN_STEM_LEN:
            _add(cleaned[: -len(suffix)] + "o")

    # 4. Obnovenie pomnožnej koncovky -e / -y (napr. "kosiciach" -> "kosice")
    for suffix in _PLURAL_TO_E_SUFFIXES:
        if cleaned.endswith(suffix) and len(cleaned) - len(suffix) >= _MIN_STEM_LEN:
            stem = cleaned[: -len(suffix)]
            _add(stem + "e")
            _add(stem + "y")

    return candidates


def _same_country_records(records: list[AirportRecord]) -> list[AirportRecord]:
    """Zoskupí letiská podľa krajiny najvyššie hodnoteného (prvého) záznamu."""
    if not records:
        return []
    primary_country = records[0].iso_country
    if not primary_country:
        return list(records)
    return [rec for rec in records if rec.iso_country == primary_country]


def _city_info_from_records(
    records: list[AirportRecord],
    *,
    canonical_override: str | None = None,
) -> tuple[str, CityHubInfo, list[AirportRecord]]:
    scoped = _same_country_records(records)
    primary = scoped[0]
    canonical_display = canonical_override or primary.primary_municipality
    canonical_key = normalize_city_name(canonical_display) or primary.iata.lower()
    iata_codes = tuple(rec.iata for rec in scoped)
    info = CityHubInfo(
        canonical_name=canonical_display,
        country_code=primary.iso_country,
        iata_codes=iata_codes,
        coords=(primary.latitude, primary.longitude),
    )
    return canonical_key, info, scoped


def _resolve_city_internal(
    city: str,
    index: AirportIndex | None = None,
) -> tuple[str, str, CityHubInfo, list[AirportRecord] | None] | None:
    """Interné rozlíšenie mesta.

    Vráti `(source, canonical_key, CityHubInfo, matched_records)` kde `source` je
    `"registry"` alebo `"index"`.

    Poradie (presná zhoda má vždy prednosť pred skloňovaním):
      1. Kurátorský register / aliasy (presná zhoda)
      2. AirportIndex: municipality -> 3-písmenový IATA -> keywords (presná zhoda)
      3. Slovenský inflection fallback: najprv aliasy, potom AirportIndex (municipality -> keywords)
    """
    norm = normalize_city_name(city)
    if not norm:
        return None

    # 1. Presná zhoda v kurátorskom registri / aliasoch
    reg_key = _ALIASES.get(norm)
    if reg_key is not None:
        return ("registry", reg_key, _CITY_REGISTRY[reg_key], None)

    # 2. Presná zhoda v AirportIndex (municipality -> 3-písmenový IATA -> keywords)
    if index is not None:
        muni_hits = index.by_municipality(norm)
        if muni_hits:
            ckey, info, scoped = _city_info_from_records(muni_hits)
            return ("index", ckey, info, scoped)
        if re.fullmatch(r"[a-z]{3}", norm):
            iata_hit = index.by_iata(norm)
            if iata_hit is not None:
                ckey, info, scoped = _city_info_from_records([iata_hit])
                return ("index", ckey, info, scoped)
        kw_hits = index.by_keywords(norm)
        if kw_hits:
            display = (city or "").strip() or norm.title()
            ckey, info, scoped = _city_info_from_records(kw_hits, canonical_override=display)
            return ("index", ckey, info, scoped)

    # 3. Slovenský inflection fallback (konzervatívny: prijíma iba známy kľúč)
    candidates = slovak_inflection_candidates(norm)
    for cand in candidates:
        cand_reg_key = _ALIASES.get(cand)
        if cand_reg_key is not None:
            return ("registry", cand_reg_key, _CITY_REGISTRY[cand_reg_key], None)

    if index is not None:
        for cand in candidates:
            muni_hits = index.by_municipality(cand)
            if muni_hits:
                ckey, info, scoped = _city_info_from_records(muni_hits)
                return ("index", ckey, info, scoped)
        for cand in candidates:
            kw_hits = index.by_keywords(cand)
            if kw_hits:
                ckey, info, scoped = _city_info_from_records(
                    kw_hits, canonical_override=cand.title()
                )
                return ("index", ckey, info, scoped)

    return None


def canonical_city_key(name: str, index: AirportIndex | None = None) -> str:
    """Namapuje skloňovaný alebo aliasový tvar mesta na kanonický kľúč (napr. 'Prešova' -> 'presov')."""
    norm = normalize_city_name(name)
    if not norm:
        return ""
    resolved = _resolve_city_internal(name, index=index)
    if resolved is not None:
        return resolved[1]
    return norm


def resolve_city_info(city: str, index: AirportIndex | None = None) -> CityHubInfo | None:
    resolved = _resolve_city_internal(city, index=index)
    if resolved is not None:
        return resolved[2]
    return None


def resolve_origin_hubs(city: str, index: AirportIndex | None = None) -> list[str]:
    """Vráti zoznam najbližších letiskových hubov (IATA kódov) pre mesto odchodu."""
    raw = (city or "").strip()
    resolved = _resolve_city_internal(raw, index=index)
    if resolved is not None:
        source, _, info, matched_records = resolved
        if source == "registry":
            return list(info.iata_codes)

        # Mesto nájdené v AirportIndex (mimo kurátorského registra):
        # vlastné letisko(á) prvé + najbližšie veľké letiská cez Haversine.
        hubs: list[str] = list(info.iata_codes)
        if index is not None and matched_records:
            primary = matched_records[0]
            nearby = index.nearest_airports(
                primary.latitude,
                primary.longitude,
                max_km=400.0,
                limit=4,
                large_only=True,
            )
            for rec in nearby:
                if rec.iata not in hubs:
                    hubs.append(rec.iata)
        return hubs

    if re.fullmatch(r"[A-Za-z]{3}", raw):
        return [raw.upper()]
    return list(_DEFAULT_ORIGIN_HUBS)


def resolve_destination_airports(
    city: str,
    index: AirportIndex | None = None,
) -> tuple[str, list[str]]:
    """Vráti (kanonický názov mesta, zoznam letiskových IATA kódov destinácie)."""
    raw = (city or "").strip()
    info = resolve_city_info(raw, index=index)
    if info is not None:
        return info.canonical_name, list(info.iata_codes)
    if re.fullmatch(r"[A-Za-z]{3}", raw):
        code = raw.upper()
        return code, [code]
    return raw, []
