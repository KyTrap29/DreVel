#!/usr/bin/env python3
"""Stiahne a vyfiltruje public-domain dataset letísk OurAirports do kompaktného CSV.

Používa iba štandardnú knižnicu Pythonu (csv + urllib).
"""
from __future__ import annotations

import argparse
import csv
import io
import urllib.request
from collections.abc import Iterable
from pathlib import Path
from typing import TextIO

OURAIRPORTS_CSV_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
ALLOWED_AIRPORT_TYPES = frozenset({"large_airport", "medium_airport"})
OUTPUT_COLUMNS = (
    "iata",
    "name",
    "municipality",
    "iso_country",
    "latitude",
    "longitude",
    "type",
    "keywords",
)


def filter_airport_rows(rows: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    """Vyfiltruje riadky OurAirports podľa typu, pravidelnej prevádzky a IATA kódu."""
    filtered: list[dict[str, str]] = []
    seen_iata: set[str] = set()

    for row in rows:
        airport_type = (row.get("type") or "").strip()
        if airport_type not in ALLOWED_AIRPORT_TYPES:
            continue
        if (row.get("scheduled_service") or "").strip().lower() != "yes":
            continue
        iata = (row.get("iata_code") or "").strip().upper()
        if not iata or iata in seen_iata:
            continue

        latitude = (row.get("latitude_deg") or "").strip()
        longitude = (row.get("longitude_deg") or "").strip()
        if not latitude or not longitude:
            continue

        seen_iata.add(iata)
        filtered.append(
            {
                "iata": iata,
                "name": (row.get("name") or "").strip(),
                "municipality": (row.get("municipality") or "").strip(),
                "iso_country": (row.get("iso_country") or "").strip().upper(),
                "latitude": latitude,
                "longitude": longitude,
                "type": airport_type,
                "keywords": (row.get("keywords") or "").strip(),
            }
        )

    filtered.sort(key=lambda item: item["iata"])
    return filtered


def filter_airports_csv(source: TextIO, dest: TextIO) -> int:
    """Vyfiltruje vstupný OurAirports CSV stream a zapíše kompaktné CSV do `dest`."""
    reader = csv.DictReader(source)
    rows = filter_airport_rows(reader)
    writer = csv.DictWriter(dest, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return len(rows)


def build_dataset(
    output_path: Path,
    *,
    url: str = OURAIRPORTS_CSV_URL,
    timeout: float = 30.0,
) -> int:
    """Stiahne OurAirports CSV z `url` a uloží vyfiltrovaný dataset do `output_path`."""
    with urllib.request.urlopen(url, timeout=timeout) as response:
        raw_text = response.read().decode("utf-8")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as dest:
        return filter_airports_csv(io.StringIO(raw_text), dest)


def main(argv: list[str] | None = None) -> int:
    default_output = Path(__file__).resolve().parent.parent / "data" / "fixtures" / "airports.csv"
    parser = argparse.ArgumentParser(
        description="Stiahne a vyfiltruje OurAirports airports.csv do data/fixtures/airports.csv."
    )
    parser.add_argument("--url", default=OURAIRPORTS_CSV_URL, help="URL zdrojového airports.csv")
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output,
        help="Cieľová cesta výstupného CSV súboru",
    )
    args = parser.parse_args(argv)

    count = build_dataset(args.output, url=args.url)
    size_bytes = args.output.stat().st_size
    print(f"Wrote {count} airports to {args.output} ({size_bytes:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
