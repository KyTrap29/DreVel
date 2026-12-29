# OurAirports Dataset Source

- **Dataset file**: `data/fixtures/airports.csv`
- **Source URL**: https://davidmegginson.github.io/ourairports-data/airports.csv
- **Upstream info page**: https://ourairports.com/data/
- **Download date (UTC)**: 2026-12-29
- **Filtered row count**: 3,245 airports (3,246 lines including CSV header)
- **File size**: 312,219 bytes (~305 KB)

## License / Terms of Use

Verified verbatim on https://ourairports.com/data/ (section *Terms of use*):

> All data is released to the Public Domain, and comes with no guarantee of accuracy or fitness for use.

And in section *Downloads*:

> We'd love you to give us credit, like we give credit to our sources, but you're not required to.

## Filter Criteria

Generated from the upstream `airports.csv` using `scripts/build_airports_dataset.py` with:

- `type` in `{"large_airport", "medium_airport"}`
- `scheduled_service == "yes"`
- non-empty `iata_code` (deduplicated, uppercase) and non-empty `latitude_deg` / `longitude_deg`
- kept columns: `iata,name,municipality,iso_country,latitude,longitude,type,keywords`
- sorted deterministically by `iata`

## How to Regenerate

```bash
python3 scripts/build_airports_dataset.py
```

Or to write to a custom path:

```bash
python3 scripts/build_airports_dataset.py --output data/fixtures/airports.csv
```
