from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from typing import Literal
from urllib.parse import urlparse

from drevel.contracts.travel import SourceCitation

DEFAULT_TRUSTED_DOMAINS: tuple[str, ...] = (
    "zssk.sk",
    "regiojet.sk",
    "regiojet.cz",
    "flixbus.sk",
    "flixbus.com",
    "cd.cz",
    "oebb.at",
    "cp.sk",
    "idos.cz",
    "router.project-osrm.org",
    "serpapi.com",
    "amadeus.com",
    "test.api.amadeus.com",
    "api.amadeus.com",
    "ryanair.com",
    "wizzair.com",
    "austrian.com",
    "lufthansa.com",
    "lot.com",
    "google.com",
    "kiwi.com",
    "booking.com",
    "hotels.com",
    "airbnb.com",
    "expedia.com",
    "places.googleapis.com",
    "maps.google.com",
    "tripadvisor.com",
)


class UntrustedSourceError(ValueError):
    """Vyhodí sa, ak URL zdroja nepatrí medzi dôveryhodné HTTPS domény."""


class SourceTrustPolicy:
    """Prísny allowlist dôveryhodných HTTPS domén (ochrana pred podozrivými agregátormi)."""

    def __init__(self, trusted_domains: Sequence[str] = DEFAULT_TRUSTED_DOMAINS) -> None:
        normalized = []
        for dom in trusted_domains:
            cleaned = dom.strip().lower().removeprefix("www.").rstrip(".")
            if cleaned:
                normalized.append(cleaned)
        self.trusted_domains: tuple[str, ...] = tuple(dict.fromkeys(normalized))

    @staticmethod
    def extract_domain(url: str) -> str:
        try:
            parsed = urlparse(url.strip())
        except ValueError:
            return ""
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if host.startswith("www."):
            host = host[4:]
        return host

    def is_trusted_url(self, url: str) -> bool:
        try:
            parsed = urlparse(url.strip())
        except ValueError:
            return False

        if parsed.scheme.lower() != "https":
            return False
        if parsed.username or parsed.password:
            return False

        raw_host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not raw_host:
            return False

        # Zakáž IP adresy (IPv4/IPv6 literály)
        try:
            ipaddress.ip_address(raw_host)
            return False
        except ValueError:
            pass

        # Zakáž punycode homoglyfové domény
        if any(label.startswith("xn--") for label in raw_host.split(".")):
            return False

        host = raw_host[4:] if raw_host.startswith("www.") else raw_host
        return any(host == dom or host.endswith(f".{dom}") for dom in self.trusted_domains)

    def build_citation(
        self,
        *,
        category: Literal["feeder", "flight", "lodging", "reviews", "advisory"],
        provider: str,
        url: str,
        data_mode: Literal["live_api", "offline_catalog", "fallback"] = "offline_catalog",
        note: str | None = None,
    ) -> SourceCitation:
        cleaned_url = url.strip()
        if not self.is_trusted_url(cleaned_url):
            raise UntrustedSourceError(
                f"Nedôveryhodný alebo ne-HTTPS zdroj pre '{provider}': {cleaned_url}"
            )
        domain = self.extract_domain(cleaned_url)
        return SourceCitation(
            category=category,
            provider=provider,
            url=cleaned_url,
            domain=domain,
            verified_trusted=True,
            data_mode=data_mode,
            note=note,
        )
