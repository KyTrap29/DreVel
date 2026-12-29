from __future__ import annotations

import csv
import importlib.util
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from drevel.contracts.travel import PartyConfig, PartyMode
from drevel.data.airports import AirportIndex, AirportRecord, haversine_km
from drevel.data.hubs import (
    canonical_city_key,
    normalize_city_name,
    resolve_city_info,
    resolve_destination_airports,
    resolve_origin_hubs,
    slovak_inflection_candidates,
)
from drevel.data.travel_search import CompositeTravelSearchConnector
from drevel.data.trust import SourceTrustPolicy

DATA_FIXTURES = Path("data/fixtures")
AIRPORTS_CSV = DATA_FIXTURES / "airports.csv"
BUILD_SCRIPT = Path("scripts/build_airports_dataset.py")


def _load_build_script():
    spec = importlib.util.spec_from_file_location("build_airports_dataset", BUILD_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_script_filters_in_memory_csv_without_network() -> None:
    builder = _load_build_script()
    raw_csv = "\n".join(
        [
            "id,ident,type,name,latitude_deg,longitude_deg,elevation_ft,continent,iso_country,iso_region,municipality,scheduled_service,icao_code,iata_code,gps_code,local_code,home_link,wikipedia_link,keywords",
            '1,LDSP,large_airport,"Split Saint Jerome Airport",43.5389,16.2980,79,EU,HR,HR-17,"Split",yes,LDSP,SPU,LDSP,,,,"Resnik"',
            '2,LFMN,large_airport,"Nice-Côte d\'Azur Airport",43.6584,7.2159,12,EU,FR,FR-PAC,"Nice, Alpes-Maritimes",yes,LFMN,NCE,LFMN,,,,""',
            '3,LKTB,medium_airport,"Brno-Tuřany Airport",49.1513,16.6944,778,EU,CZ,CZ-64,"Brno",yes,LKTB,BRQ,LKTB,,,,""',
            '4,XXXX,small_airport,"Tiny Strip",49.0,21.0,100,EU,SK,SK-PV,"Prešov",yes,XXXX,TNY,XXXX,,,,""',
            '5,YYYY,large_airport,"No Scheduled",48.0,17.0,100,EU,SK,SK-BL,"Ghost",no,YYYY,GHO,YYYY,,,,""',
            '6,ZZZZ,medium_airport,"No IATA",48.1,17.1,100,EU,SK,SK-BL,"NoCode",yes,ZZZZ,,ZZZZ,,,,""',
            '7,DUPL,medium_airport,"Duplicate SPU",43.5,16.3,50,EU,HR,HR-17,"Split",yes,DUPL,SPU,DUPL,,,,""',
        ]
    )
    dest = io.StringIO()
    count = builder.filter_airports_csv(io.StringIO(raw_csv), dest)
    assert count == 3

    dest.seek(0)
    reader = csv.DictReader(dest)
    assert reader.fieldnames == [
        "iata",
        "name",
        "municipality",
        "iso_country",
        "latitude",
        "longitude",
        "type",
        "keywords",
    ]
    rows = list(reader)
    assert [r["iata"] for r in rows] == ["BRQ", "NCE", "SPU"]
    assert rows[0]["type"] == "medium_airport"
    assert rows[2]["municipality"] == "Split"
    assert rows[2]["keywords"] == "Resnik"


def test_airport_index_missing_file_is_empty_and_safe(tmp_path: Path) -> None:
    missing = AirportIndex.from_csv(tmp_path / "does_not_exist.csv")
    assert len(missing) == 0
    assert not missing
    assert missing.by_iata("SPU") is None
    assert missing.by_municipality("Split") == []
    assert missing.by_keywords("Ljubljana") == []
    assert missing.nearest_airports(49.0, 21.0) == []

    none_idx = AirportIndex.from_csv(None)
    assert len(none_idx) == 0


def test_airport_index_lookups_large_before_medium_and_haversine() -> None:
    idx = AirportIndex(
        [
            AirportRecord(
                iata="WMI",
                name="Warsaw Modlin Airport",
                municipality="Warsaw",
                iso_country="PL",
                latitude=52.4511,
                longitude=20.6518,
                airport_type="medium_airport",
                keywords=("Modlin",),
            ),
            AirportRecord(
                iata="WAW",
                name="Warsaw Chopin Airport",
                municipality="Warsaw",
                iso_country="PL",
                latitude=52.1657,
                longitude=20.9671,
                airport_type="large_airport",
                keywords=("Okęcie", "Warszawa"),
            ),
            AirportRecord(
                iata="LJU",
                name="Ljubljana Jože Pučnik Airport",
                municipality="Zgornji Brnik",
                iso_country="SI",
                latitude=46.2237,
                longitude=14.4576,
                airport_type="large_airport",
                keywords=("Ljubljana", "Kranj"),
            ),
            AirportRecord(
                iata="VIE",
                name="Vienna International Airport",
                municipality="Vienna",
                iso_country="AT",
                latitude=48.1103,
                longitude=16.5697,
                airport_type="large_airport",
            ),
            AirportRecord(
                iata="BRQ",
                name="Brno-Tuřany Airport",
                municipality="Brno",
                iso_country="CZ",
                latitude=49.1513,
                longitude=16.6944,
                airport_type="medium_airport",
            ),
            AirportRecord(
                iata="PRG",
                name="Václav Havel Airport Prague",
                municipality="Prague",
                iso_country="CZ",
                latitude=50.1008,
                longitude=14.2600,
                airport_type="large_airport",
            ),
        ]
    )

    # Large airport musí byť pred medium airport
    warsaw = idx.by_municipality("Warsaw")
    assert [r.iata for r in warsaw] == ["WAW", "WMI"]

    # Lookup cez IATA a cez keywords
    assert idx.by_iata("waw") is not None
    assert idx.by_iata("waw").iata == "WAW"  # type: ignore[union-attr]
    assert [r.iata for r in idx.by_keywords("Ljubljana")] == ["LJU"]
    assert [r.iata for r in idx.by_keywords("Warszawa")] == ["WAW"]
    assert [r.iata for r in idx.lookup("LJU")] == ["LJU"]

    # Haversine: Brno -> Viedeň je približne 116 km
    dist_brq_vie = haversine_km(49.1513, 16.6944, 48.1103, 16.5697)
    assert 100.0 < dist_brq_vie < 130.0

    # Nearest airports z Brna (large_only=True preskočí BRQ, vráti VIE pred PRG)
    near_large = idx.nearest_airports(49.1513, 16.6944, max_km=300.0, limit=4, large_only=True)
    assert [r.iata for r in near_large] == ["VIE", "PRG"]

    near_all = idx.nearest_airports(49.1513, 16.6944, max_km=300.0, limit=4, large_only=False)
    assert [r.iata for r in near_all] == ["BRQ", "VIE", "PRG"]


def test_real_dataset_destination_resolution_and_inflection() -> None:
    assert AIRPORTS_CSV.exists(), "Vyfiltrovaný dataset data/fixtures/airports.csv musí existovať"
    assert AIRPORTS_CSV.stat().st_size < 1_000_000

    idx = AirportIndex.from_csv(AIRPORTS_CSV)
    assert len(idx) > 2500

    # Re-export normalize_city_name z hubs.py funguje
    assert normalize_city_name("Prešova") == "presova"

    # Neznáme (mimo 19 kurátorských) destinácie sa rozlíšia cez OurAirports index
    assert resolve_destination_airports("Split", index=idx) == ("Split", ["SPU"])
    assert resolve_destination_airports("Nice", index=idx) == ("Nice", ["NCE"])
    assert resolve_destination_airports("Porto", index=idx) == ("Porto", ["OPO"])
    assert resolve_destination_airports("Ljubljana", index=idx) == ("Ljubljana", ["LJU"])

    # Slovenské skloňovanie: Splitu -> Split, Prešova -> Prešov, Londýna -> London, Nice ostáva Nice
    assert "split" in slovak_inflection_candidates("Splitu")
    assert "londyn" in slovak_inflection_candidates("Londýna")
    assert resolve_destination_airports("Splitu", index=idx) == ("Split", ["SPU"])
    assert resolve_destination_airports("Portu", index=idx) == ("Porto", ["OPO"])
    assert resolve_destination_airports("Londýna", index=idx) == ("London", ["STN", "LTN", "LGW", "LHR"])
    assert resolve_destination_airports("Londýnom", index=idx) == ("London", ["STN", "LTN", "LGW", "LHR"])
    assert resolve_destination_airports("Berlíne", index=idx) == ("Berlin", ["BER"])
    assert resolve_destination_airports("Barcelone", index=idx) == ("Barcelona", ["BCN"])

    # Kurátorské priority (exonymá, krajiny, SK huby) ostávajú nedotknuté
    assert resolve_destination_airports("Rím", index=idx) == ("Rome", ["FCO", "CIA"])
    assert resolve_destination_airports("Paríž", index=idx) == ("Paris", ["CDG", "ORY", "BVA"])
    assert resolve_destination_airports("Viedeň", index=idx) == ("Vienna", ["VIE"])
    assert resolve_destination_airports("Taliansko", index=idx) == ("Rome", ["FCO", "CIA"])
    assert resolve_origin_hubs("Prešov", index=idx) == ["KSC", "KRK", "BUD", "VIE", "BTS"]
    assert resolve_origin_hubs("Prešova", index=idx) == ["KSC", "KRK", "BUD", "VIE", "BTS"]

    # canonical_city_key mapuje skloňovanie aj aliasy
    assert canonical_city_key("Prešova", index=idx) == "presov"
    assert canonical_city_key("Prešovom", index=idx) == "presov"
    assert canonical_city_key("PRESOV", index=idx) == "presov"
    assert canonical_city_key("Ríma", index=idx) == "rome"
    assert canonical_city_key("Londýna", index=idx) == "london"
    assert canonical_city_key("Splitu", index=idx) == "split"
    assert canonical_city_key("Nice", index=idx) == "nice"

    # Konzervatívny fallback: neznáme slovo nezmatchuje náhodné letisko
    assert resolve_city_info("Atlantis", index=idx) is None
    assert resolve_destination_airports("Atlantis", index=idx) == ("Atlantis", [])


def test_origin_hubs_nearest_large_airports_for_index_city() -> None:
    idx = AirportIndex.from_csv(AIRPORTS_CSV)

    # Brno nie je v kurátorskom registri -> vlastné letisko BRQ prvé + najbližšie veľké huby
    brno_hubs = resolve_origin_hubs("Brno", index=idx)
    assert brno_hubs[0] == "BRQ"
    assert "BTS" in brno_hubs
    assert "VIE" in brno_hubs
    assert len(brno_hubs) == len(set(brno_hubs))
    for neighbor in brno_hubs[1:]:
        rec = idx.by_iata(neighbor)
        assert rec is not None and rec.is_large

    # Aj skloňované "Brna" nájde Brno
    assert resolve_origin_hubs("Brna", index=idx) == brno_hubs

    # Split má vlastné large_airport SPU -> SPU prvé bez duplikácie + blízke veľké letiská
    split_hubs = resolve_origin_hubs("Split", index=idx)
    assert split_hubs[0] == "SPU"
    assert len(split_hubs) > 1
    assert len(split_hubs) == len(set(split_hubs))

    # Neznáme mesto si zachová pôvodný predvolený zoznam hubov
    assert resolve_origin_hubs("Atlantis", index=idx) == ["VIE", "BTS", "BUD", "KRK", "KSC"]


@pytest.mark.asyncio
async def test_inflected_origin_presova_to_rima_matches_catalog_422_not_674(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)

    idx = AirportIndex.from_csv(AIRPORTS_CSV)
    connector = CompositeTravelSearchConnector(
        routing_fixtures_path=DATA_FIXTURES / "routing_fixtures.json",
        flight_catalog_path=DATA_FIXTURES / "flight_catalog.json",
        lodging_catalog_path=DATA_FIXTURES / "lodging_catalog.json",
        reviews_fixtures_path=DATA_FIXTURES / "reviews_fixtures.json",
        trust_policy=SourceTrustPolicy(),
        airport_index=idx,
    )

    party = PartyConfig(mode=PartyMode.COUPLE, headcount=2)
    res_inflected = await connector.search_trip(
        "Prešova",
        "Ríma",
        start_date=None,
        end_date=None,
        nights=3,
        party=party,
        round_trip=True,
    )
    res_base = await connector.search_trip(
        "Prešov",
        "Rím",
        start_date=None,
        end_date=None,
        nights=3,
        party=party,
        round_trip=True,
    )

    assert res_inflected.used_live_api is False
    assert res_inflected.origin_hub == "BUD"
    assert res_inflected.dest_airport == "CIA"
    assert res_inflected.feeders
    assert res_inflected.main_transport is not None
    assert res_inflected.lodging_total == Decimal("234.00")

    feeder_total = Decimal(res_inflected.feeders[0]["amount_eur"]) * Decimal(party.headcount)
    flight_total = Decimal(res_inflected.main_transport["amount_eur"]) * Decimal(party.headcount)
    grand_total = feeder_total + flight_total + res_inflected.lodging_total

    # PRESOV->BUD (36*2=72) + BUD->CIA (58*2=116) + Rome hotel (78*3=234) = 422.00 EUR
    assert grand_total == Decimal("422.00")
    assert res_inflected.origin_hub == res_base.origin_hub
    assert res_inflected.dest_airport == res_base.dest_airport
    assert res_inflected.feeders[0]["amount_eur"] == res_base.feeders[0]["amount_eur"]
    assert res_inflected.main_transport["amount_eur"] == res_base.main_transport["amount_eur"]
    assert res_inflected.lodging_total == res_base.lodging_total


@pytest.mark.asyncio
async def test_unknown_destination_splitu_triggers_live_serpapi_with_airport_index() -> None:
    seen_flight_params: list[dict[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        if params.get("engine") == "google_flights":
            seen_flight_params.append(params)
            return httpx.Response(
                200,
                json={
                    "best_flights": [
                        {
                            "price": 190,
                            "flights": [
                                {
                                    "airline": "Croatia Airlines",
                                    "departure_airport": {"id": "VIE"},
                                    "arrival_airport": {"id": "SPU"},
                                }
                            ],
                        }
                    ]
                },
            )
        if params.get("engine") == "google_hotels":
            return httpx.Response(
                200,
                json={
                    "properties": [
                        {
                            "name": "Hotel Split Center",
                            "total_rate": {"extracted_lowest": 240},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    idx = AirportIndex.from_csv(AIRPORTS_CSV)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        connector = CompositeTravelSearchConnector(
            routing_fixtures_path=DATA_FIXTURES / "routing_fixtures.json",
            flight_catalog_path=DATA_FIXTURES / "flight_catalog.json",
            lodging_catalog_path=DATA_FIXTURES / "lodging_catalog.json",
            trust_policy=SourceTrustPolicy(),
            serpapi_api_key="test-key",
            http_client=client,
            airport_index=idx,
        )
        res = await connector.search_trip(
            "Prešova",
            "Splitu",
            start_date=date(2027, 7, 10),
            end_date=date(2027, 7, 13),
            nights=3,
            party=PartyConfig(mode=PartyMode.COUPLE, headcount=2),
            round_trip=True,
        )

    assert seen_flight_params
    assert seen_flight_params[0]["arrival_id"] == "SPU"
    assert res.dest_airport == "SPU"
    assert res.used_live_api is True
    assert res.main_transport is not None
    assert res.main_transport["amount_eur"] == "190.00"
    # Prípoj Prešov -> VIE z katalógu sa našiel aj napriek skloňovaniu "Prešova"
    assert res.feeders
    assert res.feeders[0]["provider"] == "FlixBus"
    assert res.feeders[0]["amount_eur"] == "68.00"

