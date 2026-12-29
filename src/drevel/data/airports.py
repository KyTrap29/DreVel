from __future__ import annotations

import csv
import math
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_EARTH_RADIUS_KM = 6371.0
_KEYWORD_SUFFIXES = (
    " international airport",
    " regional airport",
    " airport",
    " national",
)


def normalize_city_name(name: str) -> str:
    """Odstráni diakritiku, prevedie na malé písmená a zjednotí medzery."""
    decomposed = unicodedata.normalize("NFKD", name or "")
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9\s-]", " ", ascii_only.lower())
    return " ".join(cleaned.split()).strip()


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Vypočíta vzdialenosť dvoch bodov na Zemi v kilometroch (Haversine)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    )
    return 2.0 * _EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def primary_municipality_name(municipality: str) -> str:
    """Vráti čistý primárny názov mesta bez zátvoriek a regiónu za čiarkou."""
    if not municipality:
        return ""
    no_parens = re.sub(r"\([^)]*\)", " ", municipality)
    before_comma = no_parens.split(",", 1)[0]
    return " ".join(before_comma.split()).strip()


def _extract_municipality_keys(municipality: str) -> list[str]:
    """Extrahuje normalizované vyhľadávacie kľúče z poľa `municipality`."""
    if not municipality:
        return []
    keys: list[str] = []

    def _add(value: str) -> None:
        norm = normalize_city_name(value)
        if norm and norm not in keys:
            keys.append(norm)

    _add(municipality)

    primary = primary_municipality_name(municipality)
    _add(primary)
    if "/" in primary:
        for part in primary.split("/"):
            _add(part)

    # Alternatívny názov v zátvorkách (napr. "Köln (Cologne)", "Helsinki (Vantaa)"),
    # bez 2-písmenových kódov provincií (napr. "(VE)") a administratívnych oblastí s čiarkou.
    for group in re.findall(r"\(([^)]+)\)", municipality):
        if "," in group:
            continue
        norm_group = normalize_city_name(group)
        if len(norm_group) >= 3 and norm_group not in keys:
            keys.append(norm_group)

    return keys


def _extract_keyword_keys(keywords: tuple[str, ...]) -> list[str]:
    """Extrahuje normalizované kľúče z kľúčových slov letiska."""
    keys: list[str] = []

    def _add(value: str) -> None:
        norm = normalize_city_name(value)
        if norm and norm not in keys:
            keys.append(norm)

    for raw in keywords:
        norm = normalize_city_name(raw)
        if not norm:
            continue
        _add(norm)
        for suffix in _KEYWORD_SUFFIXES:
            if norm.endswith(suffix):
                stripped = norm[: -len(suffix)].strip()
                if len(stripped) >= 3:
                    _add(stripped)
                break
    return keys


def _airport_sort_key(record: AirportRecord) -> tuple[int, str]:
    """Zoradí veľké letiská pred stredné, potom podľa IATA kódu."""
    return (0 if record.is_large else 1, record.iata)


@dataclass(frozen=True)
class AirportRecord:
    iata: str
    name: str
    municipality: str
    iso_country: str
    latitude: float
    longitude: float
    airport_type: str
    keywords: tuple[str, ...] = ()

    @property
    def is_large(self) -> bool:
        return self.airport_type == "large_airport"

    @property
    def primary_municipality(self) -> str:
        return primary_municipality_name(self.municipality) or self.name or self.iata


class AirportIndex:
    """In-memory index letísk z vyfiltrovaného OurAirports CSV."""

    def __init__(self, records: Iterable[AirportRecord] = ()) -> None:
        self._records: list[AirportRecord] = []
        self._by_iata: dict[str, AirportRecord] = {}
        self._by_municipality: dict[str, list[AirportRecord]] = {}
        self._by_keywords: dict[str, list[AirportRecord]] = {}

        for record in records:
            iata = record.iata.strip().upper()
            if not iata or iata in self._by_iata:
                continue
            self._records.append(record)
            self._by_iata[iata] = record
            for muni_key in _extract_municipality_keys(record.municipality):
                self._by_municipality.setdefault(muni_key, []).append(record)
            for kw_key in _extract_keyword_keys(record.keywords):
                self._by_keywords.setdefault(kw_key, []).append(record)

        for bucket in self._by_municipality.values():
            bucket.sort(key=_airport_sort_key)
        for bucket in self._by_keywords.values():
            bucket.sort(key=_airport_sort_key)

    @classmethod
    def from_csv(cls, path: Path | str | None) -> AirportIndex:
        """Načíta index z CSV. Ak súbor chýba alebo je `None`, bezpečne vráti prázdny index."""
        if path is None:
            return cls()
        csv_path = Path(path)
        if not csv_path.exists() or not csv_path.is_file():
            return cls()

        records: list[AirportRecord] = []
        try:
            with csv_path.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                for row in reader:
                    iata = (row.get("iata") or "").strip().upper()
                    if not iata:
                        continue
                    try:
                        lat = float((row.get("latitude") or "").strip())
                        lon = float((row.get("longitude") or "").strip())
                    except ValueError:
                        continue
                    raw_kw = (row.get("keywords") or "").strip()
                    kw_items = tuple(
                        part.strip()
                        for part in re.split(r"[,;]", raw_kw)
                        if part.strip()
                    )
                    records.append(
                        AirportRecord(
                            iata=iata,
                            name=(row.get("name") or "").strip(),
                            municipality=(row.get("municipality") or "").strip(),
                            iso_country=(row.get("iso_country") or "").strip().upper(),
                            latitude=lat,
                            longitude=lon,
                            airport_type=(row.get("type") or "").strip(),
                            keywords=kw_items,
                        )
                    )
        except OSError:
            return cls()

        return cls(records)

    def __len__(self) -> int:
        return len(self._records)

    def __bool__(self) -> bool:
        return bool(self._records)

    def by_iata(self, code: str) -> AirportRecord | None:
        cleaned = (code or "").strip().upper()
        if not cleaned:
            return None
        return self._by_iata.get(cleaned)

    def by_municipality(self, city: str) -> list[AirportRecord]:
        norm = normalize_city_name(city)
        if not norm:
            return []
        return list(self._by_municipality.get(norm, ()))

    def by_keywords(self, query: str) -> list[AirportRecord]:
        norm = normalize_city_name(query)
        if not norm:
            return []
        return list(self._by_keywords.get(norm, ()))

    def lookup(self, query: str) -> list[AirportRecord]:
        """Vyhľadá letiská v poradí: municipality -> 3-písmenový IATA kód -> keywords."""
        raw = (query or "").strip()
        if not raw:
            return []
        muni_hits = self.by_municipality(raw)
        if muni_hits:
            return muni_hits
        if re.fullmatch(r"[A-Za-z]{3}", raw):
            iata_hit = self.by_iata(raw)
            if iata_hit is not None:
                return [iata_hit]
        return self.by_keywords(raw)

    def nearest_airports(
        self,
        lat: float,
        lon: float,
        *,
        max_km: float = 400.0,
        limit: int = 4,
        large_only: bool = True,
    ) -> list[AirportRecord]:
        """Vráti najbližšie letiská v okruhu `max_km` zoradené podľa vzdialenosti."""
        if limit <= 0 or max_km < 0:
            return []
        scored: list[tuple[float, int, str, AirportRecord]] = []
        for rec in self._records:
            if large_only and not rec.is_large:
                continue
            dist = haversine_km(lat, lon, rec.latitude, rec.longitude)
            if dist <= max_km:
                scored.append((dist, 0 if rec.is_large else 1, rec.iata, rec))
        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in scored[:limit]]
