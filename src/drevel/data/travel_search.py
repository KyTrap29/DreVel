from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

from drevel.contracts.enums import TransportMode
from drevel.contracts.reviews import ReviewItem
from drevel.contracts.travel import LegCost, PartyConfig, SourceCitation
from drevel.core.user_paths import redact_secrets_in_text
from drevel.data.airports import AirportIndex
from drevel.data.hubs import (
    canonical_city_key,
    normalize_city_name,
    resolve_destination_airports,
    resolve_origin_hubs,
)
from drevel.data.protocols import CacheProtocol
from drevel.data.reviews_fixtures import load_review_fixtures
from drevel.data.trust import SourceTrustPolicy, UntrustedSourceError

logger = logging.getLogger(__name__)
CENT = Decimal("0.01")


def _round_eur(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class FeederSearchOffer:
    leg: LegCost
    duration_min: int
    hub_iata: str
    citation: SourceCitation


@dataclass(frozen=True)
class FlightSearchOffer:
    leg: LegCost
    origin_iata: str
    dest_iata: str
    citation: SourceCitation


@dataclass(frozen=True)
class LodgingSearchOffer:
    hotel_name: str
    total_eur: Decimal
    is_estimated: bool
    citation: SourceCitation


@dataclass
class TravelBundleSearchResult:
    origin_hub: str | None = None
    dest_airport: str | None = None
    feeders: list[dict[str, Any]] = field(default_factory=list)
    main_transport: dict[str, Any] | None = None
    lodging_total: Decimal | None = None
    lodging_name: str | None = None
    lodging_options: list[dict[str, Any]] = field(default_factory=list)
    reviews: list[ReviewItem] = field(default_factory=list)
    sources: list[SourceCitation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    used_live_api: bool = False


class CompositeTravelSearchConnector:
    """Vyhľadáva spoje, lety, hotely a recenzie cez SerpApi (Google Flights/Hotels),
    voliteľne Google Places, alebo cez overený offline katalóg.

    Všetky externé URL prechádzajú cez prísny `SourceTrustPolicy` allowlist.
    """

    def __init__(
        self,
        *,
        routing_fixtures_path: Path,
        flight_catalog_path: Path,
        lodging_catalog_path: Path,
        reviews_fixtures_path: Path | None = None,
        trust_policy: SourceTrustPolicy | None = None,
        cache: CacheProtocol | None = None,
        cache_ttl_sec: int = 1800,
        serpapi_api_key: str | None = None,
        serpapi_api_key_env: str = "SERPAPI_API_KEY",
        serpapi_base_url: str = "https://serpapi.com",
        max_live_hubs: int = 2,
        google_places_api_key: str | None = None,
        google_places_api_key_env: str = "GOOGLE_PLACES_API_KEY",
        live_osrm_enabled: bool = False,
        http_client: httpx.AsyncClient | None = None,
        airport_index: AirportIndex | None = None,
    ) -> None:
        self._routing_path = Path(routing_fixtures_path)
        self._flight_path = Path(flight_catalog_path)
        self._lodging_path = Path(lodging_catalog_path)
        self._reviews_path = Path(reviews_fixtures_path) if reviews_fixtures_path else None
        self.trust_policy = trust_policy or SourceTrustPolicy()
        self._cache = cache
        self._cache_ttl_sec = cache_ttl_sec
        self._serpapi_api_key = serpapi_api_key
        self._serpapi_api_key_env = serpapi_api_key_env
        self._serpapi_base_url = serpapi_base_url.rstrip("/")
        self._max_live_hubs = max(1, int(max_live_hubs))
        self._google_places_api_key = google_places_api_key
        self._google_places_api_key_env = google_places_api_key_env
        self._live_osrm_enabled = live_osrm_enabled
        self._external_http = http_client is not None
        self._http = http_client
        self._airport_index = airport_index

        self._routing_data = self._load_json_dict(self._routing_path)
        self._flight_data = self._load_json_dict(self._flight_path)
        self._lodging_data = self._load_json_dict(self._lodging_path)

    @staticmethod
    def _load_json_dict(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}

    def _resolved_serpapi_key(self) -> str | None:
        return self._serpapi_api_key or os.environ.get(self._serpapi_api_key_env) or None

    def _resolved_places_key(self) -> str | None:
        return self._google_places_api_key or os.environ.get(self._google_places_api_key_env) or None

    async def _get_http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(20.0))
        return self._http

    async def aclose(self) -> None:
        if self._http is not None and not self._external_http:
            await self._http.aclose()

    def _safe_citation(
        self,
        *,
        category: str,
        provider: str,
        url: str,
        data_mode: str,
        note: str | None = None,
        warnings: list[str] | None = None,
    ) -> SourceCitation | None:
        try:
            return self.trust_policy.build_citation(
                category=category,  # type: ignore[arg-type]
                provider=provider,
                url=url,
                data_mode=data_mode,  # type: ignore[arg-type]
                note=note,
            )
        except UntrustedSourceError as exc:
            logger.warning("Rejected untrusted URL: %s", exc)
            if warnings is not None:
                warnings.append(f"Odmietnutý nedôveryhodný zdroj: {exc}")
            return None

    async def _search_serpapi_flights(
        self,
        origin_hubs: list[str],
        dest_airports: list[str],
        *,
        start_date: date,
        end_date: date | None,
        party: PartyConfig,
        round_trip: bool,
        warnings: list[str],
    ) -> FlightSearchOffer | None:
        api_key = self._resolved_serpapi_key()
        if not api_key or not origin_hubs or not dest_airports:
            return None

        # Šetrenie mesačnej free kvóty: 1 volanie cez čiarkou oddelené IATA kódy (max_live_hubs)
        selected_hubs = origin_hubs[: self._max_live_hubs]
        dep_ids = ",".join(h.upper() for h in selected_hubs)
        arr_ids = ",".join(d.upper() for d in dest_airports)
        is_rt = round_trip and end_date is not None

        cache_key = (
            f"serpapi:flights:{dep_ids}->{arr_ids}:{start_date.isoformat()}:"
            f"{end_date.isoformat() if is_rt and end_date else ''}:rt={is_rt}:p={party.headcount}"
        )
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if isinstance(cached, dict) and "leg" in cached and "citation" in cached:
                return FlightSearchOffer(
                    leg=LegCost.model_validate(cached["leg"]),
                    origin_iata=str(cached.get("origin_iata", selected_hubs[0])),
                    dest_iata=str(cached.get("dest_iata", dest_airports[0])),
                    citation=SourceCitation.model_validate(cached["citation"]),
                )

        try:
            params: dict[str, Any] = {
                "engine": "google_flights",
                "departure_id": dep_ids,
                "arrival_id": arr_ids,
                "outbound_date": start_date.isoformat(),
                "type": "1" if is_rt else "2",
                "adults": party.headcount,
                "currency": "EUR",
                "hl": "en",
                "api_key": api_key,
            }
            if is_rt and end_date is not None:
                params["return_date"] = end_date.isoformat()

            client = await self._get_http()
            resp = await client.get(f"{self._serpapi_base_url}/search.json", params=params)
            resp.raise_for_status()
            payload = resp.json()

            itineraries = [
                item
                for item in (
                    (payload.get("best_flights") or [])
                    + (payload.get("other_flights") or [])
                )
                if isinstance(item, dict) and item.get("price") is not None
            ]
            if not itineraries:
                return None

            cheapest = min(itineraries, key=lambda o: Decimal(str(o["price"])))
            total_eur = _round_eur(Decimal(str(cheapest["price"])))
            legs = cheapest.get("flights") or []
            dep_code = (
                str((legs[0].get("departure_airport") or {}).get("id") or selected_hubs[0]).upper()
                if legs
                else selected_hubs[0].upper()
            )
            arr_code = (
                str((legs[-1].get("arrival_airport") or {}).get("id") or dest_airports[0]).upper()
                if legs
                else dest_airports[0].upper()
            )
            airline = str(legs[0].get("airline") or "Google Flights") if legs else "Google Flights"
            provider = f"Google Flights ({airline})"
            url = (
                f"https://www.google.com/travel/flights?"
                f"q=Flights+from+{dep_code}+to+{arr_code}+on+{start_date.isoformat()}"
            )
            citation = self._safe_citation(
                category="flight",
                provider=provider,
                url=url,
                data_mode="live_api",
                note=f"Live SerpApi ponuka {dep_code} -> {arr_code}",
                warnings=warnings,
            )
            if citation is None:
                return None

            leg = LegCost(
                mode=TransportMode.FLIGHT,
                amount_eur=total_eur,
                is_total_for_party=True,
                is_round_trip=is_rt,
                provider=provider,
                source_url=citation.url,
                is_estimated=False,
            )
            if self._cache is not None:
                self._cache.set(
                    cache_key,
                    {
                        "leg": leg.model_dump(mode="json"),
                        "origin_iata": dep_code,
                        "dest_iata": arr_code,
                        "citation": citation.model_dump(mode="json"),
                    },
                    ttl_sec=self._cache_ttl_sec,
                )
            return FlightSearchOffer(
                leg=leg,
                origin_iata=dep_code,
                dest_iata=arr_code,
                citation=citation,
            )
        except Exception as exc:
            safe_err = redact_secrets_in_text(str(exc))
            logger.warning("SerpApi flight search failed (%s->%s): %s", dep_ids, arr_ids, safe_err)
            warnings.append(f"Live SerpApi flight lookup zlyhal pre {dep_ids}->{arr_ids}: {safe_err}")
            return None

    async def _search_serpapi_hotels(
        self,
        canonical_dest: str,
        *,
        start_date: date,
        end_date: date,
        nights: int,
        party: PartyConfig,
        warnings: list[str],
        max_candidates: int = 8,
    ) -> list[tuple[LodgingSearchOffer, list[ReviewItem]]]:
        api_key = self._resolved_serpapi_key()
        if not api_key:
            return []

        cache_key = (
            f"serpapi:hotels:v2:{normalize_city_name(canonical_dest)}:"
            f"{start_date.isoformat()}:{end_date.isoformat()}:p={party.headcount}"
        )
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if isinstance(cached, list) and cached:
                restored: list[tuple[LodgingSearchOffer, list[ReviewItem]]] = []
                for item in cached:
                    if isinstance(item, dict) and "hotel_name" in item and "citation" in item:
                        offer = LodgingSearchOffer(
                            hotel_name=str(item["hotel_name"]),
                            total_eur=Decimal(str(item["total_eur"])),
                            is_estimated=bool(item.get("is_estimated", False)),
                            citation=SourceCitation.model_validate(item["citation"]),
                        )
                        inline_revs = [
                            ReviewItem.model_validate(r) for r in (item.get("reviews") or [])
                        ]
                        restored.append((offer, inline_revs))
                if restored:
                    return restored

        try:
            params: dict[str, Any] = {
                "engine": "google_hotels",
                "q": f"{canonical_dest} hotels",
                "check_in_date": start_date.isoformat(),
                "check_out_date": end_date.isoformat(),
                "adults": party.headcount,
                "currency": "EUR",
                "sort_by": "3",  # Lowest price
                "hl": "en",
                "api_key": api_key,
            }
            client = await self._get_http()
            resp = await client.get(f"{self._serpapi_base_url}/search.json", params=params)
            resp.raise_for_status()
            properties = resp.json().get("properties") or []

            priced: list[tuple[Decimal, dict[str, Any]]] = []
            for prop in properties:
                if not isinstance(prop, dict):
                    continue
                total_raw = (prop.get("total_rate") or {}).get("extracted_lowest")
                if total_raw is None:
                    nightly = (prop.get("rate_per_night") or {}).get("extracted_lowest")
                    if nightly is not None:
                        total_raw = Decimal(str(nightly)) * Decimal(max(1, nights))
                if total_raw is None:
                    continue
                price = _round_eur(Decimal(str(total_raw)))
                priced.append((price, prop))

            if not priced:
                return []

            priced.sort(key=lambda pair: pair[0])
            candidates: list[tuple[LodgingSearchOffer, list[ReviewItem]]] = []
            seen_names: set[str] = set()

            for total_eur, prop in priced:
                if len(candidates) >= max_candidates:
                    break
                hotel_name = str(prop.get("name") or f"Hotel {canonical_dest}").strip()
                norm_name = hotel_name.lower()
                if norm_name in seen_names:
                    continue
                seen_names.add(norm_name)

                raw_link = str(prop.get("link") or "").strip()
                citation: SourceCitation | None = None
                if raw_link:
                    citation = self._safe_citation(
                        category="lodging",
                        provider="Google Hotels",
                        url=raw_link,
                        data_mode="live_api",
                        note=f"Live SerpApi ponuka: {hotel_name}",
                        warnings=warnings,
                    )
                if citation is None:
                    fallback_url = (
                        f"https://www.google.com/travel/hotels?"
                        f"q={quote_plus(hotel_name + ' ' + canonical_dest)}"
                    )
                    citation = self._safe_citation(
                        category="lodging",
                        provider="Google Hotels",
                        url=fallback_url,
                        data_mode="live_api",
                        note=f"Live SerpApi ponuka: {hotel_name}",
                        warnings=warnings,
                    )
                if citation is None:
                    continue

                inline_reviews: list[ReviewItem] = []
                raw_snippets = prop.get("reviews_snippets") or (
                    prop.get("reviews") if isinstance(prop.get("reviews"), list) else []
                )
                for snippet in raw_snippets or []:
                    if isinstance(snippet, str) and snippet.strip():
                        inline_reviews.append(
                            ReviewItem(source="Google Hotels", text=snippet.strip())
                        )
                    elif isinstance(snippet, dict):
                        txt = str(snippet.get("text") or snippet.get("snippet") or "").strip()
                        if txt:
                            inline_reviews.append(ReviewItem(source="Google Hotels", text=txt))

                candidates.append(
                    (
                        LodgingSearchOffer(
                            hotel_name=hotel_name,
                            total_eur=total_eur,
                            is_estimated=False,
                            citation=citation,
                        ),
                        inline_reviews,
                    )
                )

            if candidates and self._cache is not None:
                self._cache.set(
                    cache_key,
                    [
                        {
                            "hotel_name": offer.hotel_name,
                            "total_eur": str(offer.total_eur),
                            "is_estimated": False,
                            "citation": offer.citation.model_dump(mode="json"),
                            "reviews": [r.model_dump(mode="json") for r in revs],
                        }
                        for offer, revs in candidates
                    ],
                    ttl_sec=self._cache_ttl_sec,
                )
            return candidates
        except Exception as exc:
            safe_err = redact_secrets_in_text(str(exc))
            logger.warning("SerpApi hotel search failed (%s): %s", canonical_dest, safe_err)
            warnings.append(f"Live SerpApi hotel lookup zlyhal pre {canonical_dest}: {safe_err}")
            return []

    async def _fetch_google_places_reviews(
        self,
        hotel_name: str,
        dest_city: str,
        warnings: list[str],
    ) -> tuple[list[ReviewItem], list[SourceCitation]]:
        # Poznámka (Google Maps Platform ToS § 3.2.3): recenzie, názvy a URI z Places API
        # sa NESMÚ ukladať do lokálnej SQLite cache; vyťahujeme ich priamo a vraciame s atribúciou.
        api_key = self._resolved_places_key()
        if not api_key:
            return [], []

        try:
            client = await self._get_http()
            resp = await client.post(
                "https://places.googleapis.com/v1/places:searchText",
                headers={
                    "X-Goog-Api-Key": api_key,
                    "X-Goog-FieldMask": "places.displayName,places.websiteUri,places.googleMapsUri,places.reviews",
                },
                json={"textQuery": f"{hotel_name} {dest_city}"},
            )
            resp.raise_for_status()
            places = resp.json().get("places") or []
            if not places:
                return [], []

            place = places[0]
            sources: list[SourceCitation] = []
            for label, uri_key in (
                ("Google Maps", "googleMapsUri"),
                ("Hotel Website", "websiteUri"),
            ):
                uri = place.get(uri_key)
                if uri:
                    cit = self._safe_citation(
                        category="reviews",
                        provider=label,
                        url=str(uri),
                        data_mode="live_api",
                        note=f"Overený zdroj pre {hotel_name}",
                        warnings=warnings,
                    )
                    if cit is not None:
                        sources.append(cit)

            reviews: list[ReviewItem] = []
            for r in place.get("reviews") or []:
                text_val = (r.get("text") or {}).get("text") or ""
                if not text_val.strip():
                    continue
                rating_5 = r.get("rating")
                rating_10 = round(float(rating_5) * 2.0, 1) if rating_5 is not None else None
                pub = str(r.get("publishTime", ""))[:10]
                rev_date: date | None = None
                if len(pub) == 10:
                    try:
                        rev_date = date.fromisoformat(pub)
                    except ValueError:
                        rev_date = None
                author = r.get("authorAttribution") or {}
                author_name = (
                    str(author.get("displayName")).strip()
                    if isinstance(author, dict) and author.get("displayName")
                    else None
                )
                author_uri = (
                    str(author.get("uri")).strip()
                    if isinstance(author, dict) and author.get("uri")
                    else None
                )
                reviews.append(
                    ReviewItem(
                        source="Google Places",
                        text=text_val.strip(),
                        review_date=rev_date,
                        rating_raw=rating_10,
                        author_name=author_name,
                        author_uri=author_uri,
                    )
                )

            return reviews, sources
        except Exception as exc:
            safe_err = redact_secrets_in_text(str(exc))
            logger.warning("Google Places lookup failed: %s", safe_err)
            warnings.append(f"Live Google Places recenzie zlyhali: {safe_err}")
            return [], []

    def _lookup_catalog_feeder(
        self,
        origin_norm: str,
        hub_iata: str,
        warnings: list[str],
    ) -> FeederSearchOffer | None:
        origin_key = canonical_city_key(origin_norm, self._airport_index)
        key_exact = f"{origin_key.upper()}->{hub_iata.upper()}"
        entry = None
        for k, v in self._routing_data.items():
            left, _, right = k.partition("->")
            if (
                canonical_city_key(left, self._airport_index) == origin_key
                and right.strip().upper() == hub_iata.upper()
            ):
                entry = v
                break
        if entry is None and key_exact in self._routing_data:
            entry = self._routing_data[key_exact]
        if not isinstance(entry, dict):
            return None

        mode_raw = str(entry.get("mode", "BUS")).upper()
        mode = TransportMode[mode_raw] if mode_raw in TransportMode.__members__ else TransportMode.BUS
        provider = str(entry.get("provider", "offline-catalog"))
        url = str(entry.get("source_url", "https://www.cp.sk/"))
        citation = self._safe_citation(
            category="feeder",
            provider=provider,
            url=url,
            data_mode="offline_catalog",
            note=f"Referenčný spoj {origin_key.title()} -> {hub_iata}",
            warnings=warnings,
        )
        if citation is None:
            return None

        leg = LegCost(
            mode=mode,
            amount_eur=Decimal(str(entry.get("amount_eur", "30.00"))),
            is_total_for_party=bool(entry.get("is_total_for_party", False)),
            is_round_trip=True,
            provider=provider,
            source_url=citation.url,
            is_estimated=bool(entry.get("is_estimated", True)),
        )
        return FeederSearchOffer(
            leg=leg,
            duration_min=int(entry.get("eta_minutes") or 90),
            hub_iata=hub_iata,
            citation=citation,
        )

    def _lookup_catalog_flight(
        self,
        hub_iata: str,
        dest_iata: str,
        *,
        round_trip: bool,
        warnings: list[str],
    ) -> FlightSearchOffer | None:
        key = f"{hub_iata.upper()}->{dest_iata.upper()}"
        entry = self._flight_data.get(key)
        if not isinstance(entry, dict):
            return None

        base_rt = Decimal(str(entry.get("amount_eur_per_person", "120.00")))
        amount = base_rt if round_trip else _round_eur(base_rt / Decimal("2"))
        provider = str(entry.get("provider", "Airline Catalog"))
        url = str(entry.get("source_url", "https://www.google.com/travel/flights"))
        citation = self._safe_citation(
            category="flight",
            provider=provider,
            url=url,
            data_mode="offline_catalog",
            note=f"Referenčný let {hub_iata} -> {dest_iata}",
            warnings=warnings,
        )
        if citation is None:
            return None

        leg = LegCost(
            mode=TransportMode.FLIGHT,
            amount_eur=amount,
            is_total_for_party=False,
            is_round_trip=round_trip,
            provider=provider,
            source_url=citation.url,
            is_estimated=True,
        )
        return FlightSearchOffer(
            leg=leg,
            origin_iata=hub_iata,
            dest_iata=dest_iata,
            citation=citation,
        )

    def _lookup_catalog_lodging(
        self,
        canonical_dest: str,
        *,
        nights: int,
        party: PartyConfig,
        warnings: list[str],
    ) -> list[LodgingSearchOffer]:
        norm_dest = normalize_city_name(canonical_dest)
        raw_entry: Any = None
        for k, v in self._lodging_data.items():
            if normalize_city_name(k) == norm_dest:
                raw_entry = v
                break
        if raw_entry is None:
            return []

        entries: list[dict[str, Any]]
        if isinstance(raw_entry, list):
            entries = [e for e in raw_entry if isinstance(e, dict)]
        elif isinstance(raw_entry, dict):
            entries = [raw_entry]
        else:
            return []

        offers: list[LodgingSearchOffer] = []
        for entry in entries:
            per_night = Decimal(str(entry.get("price_per_night_per_room_eur", "80.00")))
            max_guests = max(1, int(entry.get("max_guests_per_room", 2)))
            rooms = math.ceil(party.headcount / max_guests)
            total = _round_eur(per_night * Decimal(nights) * Decimal(rooms))
            hotel_name = str(entry.get("hotel_name", f"Hotel {canonical_dest}"))
            provider = str(entry.get("provider", "Booking.com"))
            url = str(entry.get("source_url", "https://www.booking.com/"))
            citation = self._safe_citation(
                category="lodging",
                provider=provider,
                url=url,
                data_mode="offline_catalog",
                note=f"{hotel_name} ({rooms}x izba, {nights} n.)",
                warnings=warnings,
            )
            if citation is None:
                continue
            offers.append(
                LodgingSearchOffer(
                    hotel_name=hotel_name,
                    total_eur=total,
                    is_estimated=True,
                    citation=citation,
                )
            )
        return offers

    def _local_or_catalog_feeder(
        self,
        origin_norm: str,
        hub_iata: str,
        warnings: list[str],
    ) -> FeederSearchOffer | None:
        feeder = self._lookup_catalog_feeder(origin_norm, hub_iata, warnings)
        if feeder is not None:
            return feeder
        if origin_norm == normalize_city_name(hub_iata) or (
            bool(origin_norm)
            and origin_norm == canonical_city_key(hub_iata, self._airport_index)
        ):
            cit = self._safe_citation(
                category="feeder",
                provider="Lokálny transfer",
                url="https://www.cp.sk/",
                data_mode="offline_catalog",
                note=f"Priamo v meste hubu {hub_iata}",
            )
            if cit is not None:
                return FeederSearchOffer(
                    leg=LegCost(
                        mode=TransportMode.OTHER,
                        amount_eur=Decimal("0.00"),
                        is_total_for_party=True,
                        is_round_trip=True,
                        provider="Lokálny transfer",
                        source_url=cit.url,
                        is_estimated=False,
                    ),
                    duration_min=0,
                    hub_iata=hub_iata,
                    citation=cit,
                )
        return None

    @staticmethod
    def _estimate_leg_party_total(leg: LegCost, headcount: int) -> Decimal:
        total = leg.amount_eur
        if not leg.is_round_trip:
            total *= Decimal("2")
        if not leg.is_total_for_party:
            total *= Decimal(headcount)
        return _round_eur(total)

    async def search_trip(
        self,
        origin: str,
        destination: str,
        *,
        start_date: date | None,
        end_date: date | None,
        nights: int,
        party: PartyConfig,
        round_trip: bool = True,
        max_budget_eur: Decimal | None = None,
    ) -> TravelBundleSearchResult:
        """Nájde najlepšiu kombináciu prípoj + let + hotel s overenými URL zdrojmi."""
        warnings: list[str] = []
        sources: list[SourceCitation] = []
        used_live = False

        origin_norm = canonical_city_key(origin, self._airport_index)
        origin_hubs = resolve_origin_hubs(origin, index=self._airport_index)
        canonical_dest, dest_airports = resolve_destination_airports(
            destination, index=self._airport_index
        )
        effective_nights = max(1, nights)
        effective_end = end_date or (
            start_date + timedelta(days=effective_nights) if start_date else None
        )

        # 1. Lodging lookup (live SerpApi Google Hotels až 8 kandidátov, inak overený katalóg)
        raw_lodging_candidates: list[tuple[LodgingSearchOffer, list[ReviewItem]]] = []
        if start_date is not None and effective_end is not None:
            raw_lodging_candidates = await self._search_serpapi_hotels(
                canonical_dest,
                start_date=start_date,
                end_date=effective_end,
                nights=effective_nights,
                party=party,
                warnings=warnings,
            )
            if raw_lodging_candidates:
                used_live = True
        if not raw_lodging_candidates:
            catalog_offers = self._lookup_catalog_lodging(
                canonical_dest,
                nights=effective_nights,
                party=party,
                warnings=warnings,
            )
            raw_lodging_candidates = [(offer, []) for offer in catalog_offers]

        # 2. Kontrola priamej pozemnej trasy (vlak/bus bez potreby letu, napr. Prešov -> Budapešť)
        best_combo: tuple[Decimal, FeederSearchOffer, FlightSearchOffer] | None = None
        all_feeders: list[FeederSearchOffer] = []
        direct_overland: FeederSearchOffer | None = None

        for dest_code in dest_airports:
            candidate_direct = self._lookup_catalog_feeder(origin_norm, dest_code, warnings)
            if candidate_direct is None:
                continue
            has_flight_entry = any(
                f"{h.upper()}->{dest_code.upper()}" in self._flight_data
                for h in origin_hubs
            )
            if dest_code.upper() in [h.upper() for h in origin_hubs] or not has_flight_entry:
                direct_overland = candidate_direct
                break

        if direct_overland is not None:
            direct_amount = (
                direct_overland.leg.amount_eur
                if round_trip
                else _round_eur(direct_overland.leg.amount_eur / Decimal("2"))
            )
            transport_cit = self._safe_citation(
                category="transport",
                provider=direct_overland.leg.provider or "Priamy spoj",
                url=direct_overland.citation.url,
                data_mode="offline_catalog",
                note=f"Priamy pozemný spoj {origin} -> {canonical_dest}",
                warnings=warnings,
            ) or direct_overland.citation
            zero_feeder_cit = self._safe_citation(
                category="feeder",
                provider="Priamy spoj bez prípoja na letisko",
                url=direct_overland.citation.url,
                data_mode="offline_catalog",
                note=f"Priamy spoj z {origin}",
            ) or transport_cit
            zero_feeder = FeederSearchOffer(
                leg=LegCost(
                    mode=TransportMode.OTHER,
                    amount_eur=Decimal("0.00"),
                    is_total_for_party=True,
                    is_round_trip=True,
                    provider="Priamy spoj bez prípoja na letisko",
                    source_url=zero_feeder_cit.url,
                    is_estimated=False,
                ),
                duration_min=direct_overland.duration_min,
                hub_iata=direct_overland.hub_iata,
                citation=zero_feeder_cit,
            )
            overland_main = FlightSearchOffer(
                leg=LegCost(
                    mode=direct_overland.leg.mode,
                    amount_eur=direct_amount,
                    is_total_for_party=direct_overland.leg.is_total_for_party,
                    is_round_trip=round_trip,
                    provider=direct_overland.leg.provider,
                    source_url=transport_cit.url,
                    is_estimated=direct_overland.leg.is_estimated,
                ),
                origin_iata=origin_norm.upper(),
                dest_iata=direct_overland.hub_iata,
                citation=transport_cit,
            )
            main_total = (
                overland_main.leg.amount_eur
                if overland_main.leg.is_total_for_party
                else _round_eur(overland_main.leg.amount_eur * Decimal(party.headcount))
            )
            best_combo = (main_total, zero_feeder, overland_main)

        # 2b. Live SerpApi Google Flights (1 úsporné volanie cez top max_live_hubs hubov)
        if best_combo is None and start_date is not None and dest_airports:
            # Uprednostni huby, ktoré majú známy let/prípoj v katalógu
            prioritized_hubs = sorted(
                origin_hubs,
                key=lambda h: (
                    0 if any(f"{h.upper()}->{d.upper()}" in self._flight_data for d in dest_airports) else 1,
                ),
            )
            live_flight = await self._search_serpapi_flights(
                prioritized_hubs,
                dest_airports,
                start_date=start_date,
                end_date=effective_end,
                party=party,
                round_trip=round_trip,
                warnings=warnings,
            )
            if live_flight is not None:
                used_live = True
                feeder = self._local_or_catalog_feeder(
                    origin_norm, live_flight.origin_iata, warnings
                )
                if feeder is None:
                    fallback_cit = self._safe_citation(
                        category="feeder",
                        provider="Odhad prípoju",
                        url="https://www.cp.sk/",
                        data_mode="fallback",
                        note=f"Chýba fixtúra {origin} -> {live_flight.origin_iata}",
                    )
                    if fallback_cit is not None:
                        feeder = FeederSearchOffer(
                            leg=LegCost(
                                mode=TransportMode.BUS,
                                amount_eur=Decimal("30.00"),
                                is_total_for_party=False,
                                is_round_trip=True,
                                provider="Odhad prípoju",
                                source_url=fallback_cit.url,
                                is_estimated=True,
                            ),
                            duration_min=180,
                            hub_iata=live_flight.origin_iata,
                            citation=fallback_cit,
                        )
                if feeder is not None:
                    feeder_cost = self._estimate_leg_party_total(feeder.leg, party.headcount)
                    best_combo = (feeder_cost + live_flight.leg.amount_eur, feeder, live_flight)

        # Fallback: vyhodnotenie offline hub katalógových kombinácií
        if best_combo is None:
            for hub in origin_hubs:
                feeder = self._local_or_catalog_feeder(origin_norm, hub, warnings)
                if feeder is not None:
                    all_feeders.append(feeder)
                for dest_code in dest_airports:
                    flight = self._lookup_catalog_flight(
                        hub,
                        dest_code,
                        round_trip=round_trip,
                        warnings=warnings,
                    )
                    if feeder is None or flight is None:
                        continue
                    feeder_cost = self._estimate_leg_party_total(feeder.leg, party.headcount)
                    flight_cost = (
                        flight.leg.amount_eur
                        if flight.leg.is_total_for_party
                        else _round_eur(flight.leg.amount_eur * Decimal(party.headcount))
                    )
                    combo_cost = feeder_cost + flight_cost
                    if best_combo is None or combo_cost < best_combo[0]:
                        best_combo = (combo_cost, feeder, flight)

        result = TravelBundleSearchResult(used_live_api=used_live)
        if best_combo is not None:
            _, best_feeder, best_flight = best_combo
            result.origin_hub = best_feeder.hub_iata
            result.dest_airport = best_flight.dest_iata
            result.feeders = [
                {
                    "mode": best_feeder.leg.mode.value,
                    "amount_eur": str(best_feeder.leg.amount_eur),
                    "is_total_for_party": best_feeder.leg.is_total_for_party,
                    "is_round_trip": best_feeder.leg.is_round_trip,
                    "provider": best_feeder.leg.provider,
                    "source_url": best_feeder.leg.source_url,
                    "is_estimated": best_feeder.leg.is_estimated,
                    "duration_min": best_feeder.duration_min,
                }
            ]
            result.main_transport = {
                "mode": best_flight.leg.mode.value,
                "amount_eur": str(best_flight.leg.amount_eur),
                "is_total_for_party": best_flight.leg.is_total_for_party,
                "is_round_trip": best_flight.leg.is_round_trip,
                "provider": best_flight.leg.provider,
                "source_url": best_flight.leg.source_url,
                "is_estimated": best_flight.leg.is_estimated,
            }
            sources.extend([best_feeder.citation, best_flight.citation])
        elif all_feeders:
            first = all_feeders[0]
            result.origin_hub = first.hub_iata
            result.feeders = [
                {
                    "mode": first.leg.mode.value,
                    "amount_eur": str(first.leg.amount_eur),
                    "is_total_for_party": first.leg.is_total_for_party,
                    "is_round_trip": first.leg.is_round_trip,
                    "provider": first.leg.provider,
                    "source_url": first.leg.source_url,
                    "is_estimated": first.leg.is_estimated,
                    "duration_min": first.duration_min,
                }
            ]
            sources.append(first.citation)

        # 3. Vyhodnotenie až 3 možností ubytovania s garanciou min. 1 bez dealbreakera
        if raw_lodging_candidates:
            evaluated_hotels: list[dict[str, Any]] = []
            clean_found = False

            for offer, inline_revs in raw_lodging_candidates:
                if len(evaluated_hotels) >= 3 and clean_found:
                    break

                live_reviews, review_sources = await self._fetch_google_places_reviews(
                    offer.hotel_name,
                    canonical_dest,
                    warnings,
                )
                option_reviews: list[ReviewItem] = []
                if live_reviews:
                    option_reviews = live_reviews
                    result.used_live_api = True
                elif inline_revs:
                    option_reviews = inline_revs
                elif not offer.is_estimated:
                    warnings.append(
                        f"Pre živú ponuku '{offer.hotel_name}' sa nenašli živé recenzie."
                    )
                elif self._reviews_path is not None and self._reviews_path.exists():
                    option_reviews = load_review_fixtures(self._reviews_path)

                from drevel.agents.review_analyst.heuristics import detect_dealbreakers

                db_flags = detect_dealbreakers(option_reviews)
                has_db = len(db_flags) > 0
                if not has_db:
                    clean_found = True

                evaluated_hotels.append(
                    {
                        "offer": offer,
                        "reviews": option_reviews,
                        "review_sources": review_sources,
                        "has_dealbreaker": has_db,
                    }
                )

            # Vyberieme 3 možnosti tak, aby aspoň 1 bola bez dealbreakera (ak taká existuje)
            top3 = list(evaluated_hotels[:3])
            if not any(not h["has_dealbreaker"] for h in top3):
                clean_extra = next(
                    (h for h in evaluated_hotels[3:] if not h["has_dealbreaker"]),
                    None,
                )
                if clean_extra is not None:
                    if len(top3) >= 3:
                        top3 = [top3[0], top3[1], clean_extra]
                    else:
                        top3.append(clean_extra)
                else:
                    warnings.append(
                        "Ani jedno z nájdených ubytovaní nebolo bez dealbreakera; "
                        "skontroluj upozornenia pred finálnym výberom."
                    )

            # Predvolene vyberieme najlacnejšie ubytovanie bez dealbreakera (inak najlacnejšie celkovo)
            default_idx = next(
                (i for i, h in enumerate(top3) if not h["has_dealbreaker"]),
                0,
            )

            lodging_options_payload: list[dict[str, Any]] = []
            for idx, item in enumerate(top3):
                offer = item["offer"]
                opt_reviews: list[ReviewItem] = item["reviews"]
                opt_rev_sources: list[SourceCitation] = item["review_sources"]
                is_selected = idx == default_idx
                sources.append(offer.citation)
                sources.extend(opt_rev_sources)

                lodging_options_payload.append(
                    {
                        "option_id": f"opt-{idx + 1}",
                        "hotel_name": offer.hotel_name,
                        "total_eur": str(offer.total_eur),
                        "is_estimated": offer.is_estimated,
                        "provider": offer.citation.provider,
                        "source_url": offer.citation.url,
                        "data_mode": offer.citation.data_mode,
                        "citation": offer.citation.model_dump(mode="json"),
                        "has_dealbreaker": bool(item["has_dealbreaker"]),
                        "is_selected": is_selected,
                        "reviews": [r.model_dump(mode="json") for r in opt_reviews],
                    }
                )

            chosen = top3[default_idx]
            result.lodging_total = chosen["offer"].total_eur
            result.lodging_name = chosen["offer"].hotel_name
            result.reviews = chosen["reviews"]
            result.lodging_options = lodging_options_payload

        # Deduplikuj citácie podľa URL + kategórie
        dedup_sources: list[SourceCitation] = []
        seen_src: set[tuple[str, str]] = set()
        for cit in sources:
            sk = (cit.category, cit.url)
            if sk not in seen_src:
                seen_src.add(sk)
                dedup_sources.append(cit)
        result.sources = dedup_sources

        if not used_live and not self._resolved_serpapi_key():
            warnings.append(
                "Použité overené referenčné katalógové ceny (nie live API). "
                "Pre živé ceny nastav SERPAPI_API_KEY (voliteľne aj GOOGLE_PLACES_API_KEY) "
                "do .env alebo premenných prostredia."
            )

        if max_budget_eur is not None and result.lodging_total is not None and best_combo is not None:
            est_total = best_combo[0] + result.lodging_total
            if est_total > max_budget_eur:
                warnings.append(
                    f"Najlacnejšia nájdená kombinácia ({est_total} EUR cez {result.origin_hub}->{result.dest_airport}) "
                    f"prekračuje limit {max_budget_eur} EUR."
                )

        result.warnings = warnings
        return result
