from __future__ import annotations

import html
import ipaddress
import json
import logging
import os
import re
import socket
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import unquote, urljoin, urlparse

import httpx
from pydantic import BaseModel, Field

from drevel.contracts.reviews import ReviewAnalysisReport, ReviewItem
from drevel.core.user_paths import redact_secrets_in_text
from drevel.data.protocols import CacheProtocol

if TYPE_CHECKING:
    from drevel.agents.review_analyst.agent import ReviewAnalystAgent

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_JSONLD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_OG_TITLE_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_OG_TITLE_REV_RE = re.compile(
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:title["\']',
    re.IGNORECASE,
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "challenge-platform",
    "just a moment...",
    "verify you are human",
    "captcha",
    "g-recaptcha",
    "hcaptcha",
    "turnstile",
)
_SITE_SUFFIX_RE = re.compile(
    r"\s*(?:\||–|—|-)\s*(?:alza\.\w+|heureka\.\w+|amazon\.\w+|mall\.\w+|nay\.sk|datart\.\w+|planeo\.\w+|allegro\.\w+|ebay\.\w+|recenzie|reviews?)\b.*$",
    re.IGNORECASE,
)


class ProductSourceLink(BaseModel):
    title: str
    url: str
    domain: str


class ProductReviewSearchResult(BaseModel):
    product_name: str
    input_url: str | None = None
    search_mode: Literal["gemini_grounding", "serpapi", "manual", "fallback"]
    report: ReviewAnalysisReport
    sources: list[ProductSourceLink] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _extract_domain(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        return host
    except ValueError:
        return ""


_MAX_HTML_BYTES = 512 * 1024


def is_safe_public_http_url(url: str, *, resolve_dns: bool = True) -> bool:
    """Ochrana proti SSRF: povolí len verejné HTTP/HTTPS adresy mimo lokálnych a privátnych sietí."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False

    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        return False

    try:
        ip = ipaddress.ip_address(host)
        return ip.is_global
    except ValueError:
        pass

    if not resolve_dns:
        return True

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        return False

    if not infos:
        return False
    for _, _, _, _, sockaddr in infos:
        addr_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(addr_str)
            if not ip.is_global:
                return False
        except ValueError:
            return False
    return True


def extract_product_name_from_url_slug(url: str) -> str:
    """Extrahuje čitateľný názov produktu zo samotnej URL cesty bez sieťového volania."""
    parsed = urlparse(url)
    segments = [unquote(seg) for seg in parsed.path.split("/") if seg.strip()]
    if not segments:
        return parsed.hostname or url

    # Preskoč čisto numerické alebo technické segmenty (napr. /dp/B09XS7JWHH)
    candidate = ""
    for seg in reversed(segments):
        cleaned = re.sub(r"\.(?:html?|php|aspx?)$", "", seg, flags=re.IGNORECASE)
        # Odstráň koncové ID typu -d7198744 alebo -p123456
        cleaned = re.sub(r"[-_][dp]\d{4,}$", "", cleaned, flags=re.IGNORECASE)
        if re.fullmatch(r"[A-Z0-9]{8,12}", cleaned):
            continue
        if len(cleaned) >= 4:
            candidate = cleaned
            break

    if not candidate:
        candidate = segments[-1]
    words = re.sub(r"[-_+]+", " ", candidate).strip()
    return " ".join(words.split()) or url


def parse_product_metadata_from_html(
    raw_html: str,
) -> tuple[str | None, list[ReviewItem]]:
    """Bezpečne extrahuje názov produktu a prípadné JSON-LD recenzie z verejného HTML."""
    lower_head = raw_html[:8000].lower()
    if any(marker in lower_head for marker in _CHALLENGE_MARKERS):
        return None, []

    product_name: str | None = None
    extracted_reviews: list[ReviewItem] = []

    def _visit_ld(node: Any) -> None:
        nonlocal product_name
        if isinstance(node, list):
            for item in node:
                _visit_ld(item)
            return
        if not isinstance(node, dict):
            return
        if "@graph" in node:
            _visit_ld(node["@graph"])
        node_type = node.get("@type")
        types = node_type if isinstance(node_type, list) else [node_type]
        if any(str(t).lower() == "product" for t in types if t):
            raw_name = node.get("name")
            if isinstance(raw_name, str) and raw_name.strip() and not product_name:
                product_name = html.unescape(raw_name.strip())
            revs = node.get("review") or node.get("reviews") or []
            if isinstance(revs, dict):
                revs = [revs]
            if isinstance(revs, list):
                for r in revs[:10]:
                    if not isinstance(r, dict):
                        continue
                    body = str(r.get("reviewBody") or r.get("description") or "").strip()
                    if body:
                        rating_val = None
                        rr = r.get("reviewRating")
                        if isinstance(rr, dict) and rr.get("ratingValue") is not None:
                            try:
                                rating_val = min(10.0, max(0.0, float(rr["ratingValue"]) * 2.0))
                            except (TypeError, ValueError):
                                rating_val = None
                        extracted_reviews.append(
                            ReviewItem(
                                source="Product page",
                                text=html.unescape(body),
                                rating_raw=rating_val,
                            )
                        )

    for match in _JSONLD_RE.finditer(raw_html):
        try:
            data = json.loads(match.group(1).strip())
            _visit_ld(data)
        except Exception:
            continue

    if not product_name:
        m = _OG_TITLE_RE.search(raw_html) or _OG_TITLE_REV_RE.search(raw_html)
        if m:
            product_name = html.unescape(m.group(1)).strip()

    if not product_name:
        m = _TITLE_RE.search(raw_html)
        if m:
            product_name = " ".join(html.unescape(m.group(1)).split()).strip()

    if product_name:
        product_name = _SITE_SUFFIX_RE.sub("", product_name).strip()

    return product_name or None, extracted_reviews


def _parse_json_object_from_text(raw_text: str) -> dict[str, Any] | None:
    cleaned = raw_text.strip()
    if "```" in cleaned:
        blocks = re.findall(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL)
        for blk in blocks:
            try:
                parsed = json.loads(blk.strip())
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


class ProductReviewSearchConnector:
    """0 EUR hybridné vyhľadávanie recenzií produktov naprieč viacerými stránkami.

    Poradie zdrojov:
    1. Ak je vstup URL, jednorazovo (bez obchádzania bot-ochrany) extrahuje názov produktu.
    2. Primárne použije Gemini API s `google_search` groundingom (mesačná bezplatná kvóta).
    3. Fallback na SerpApi `engine=google` (bezplatný plán 250 vyhľadávaní/mesiac).
    4. Všetky nájdené podklady prechádzajú deterministickou detekciou dealbreakerov a Agentom 2.
    """

    def __init__(
        self,
        *,
        review_analyst: ReviewAnalystAgent,
        cache: CacheProtocol | None = None,
        cache_ttl_sec: int = 86400,
        gemini_api_key: str | None = None,
        gemini_api_key_env: str = "GEMINI_API_KEY",
        gemini_base_url: str = "https://generativelanguage.googleapis.com",
        gemini_model: str = "gemini-flash-latest",
        serpapi_api_key: str | None = None,
        serpapi_api_key_env: str = "SERPAPI_API_KEY",
        serpapi_base_url: str = "https://serpapi.com",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._review_analyst = review_analyst
        self._cache = cache
        self._cache_ttl_sec = cache_ttl_sec
        self._gemini_api_key = gemini_api_key
        self._gemini_api_key_env = gemini_api_key_env
        self._gemini_base_url = gemini_base_url.rstrip("/")
        self._gemini_model = gemini_model
        self._serpapi_api_key = serpapi_api_key
        self._serpapi_api_key_env = serpapi_api_key_env
        self._serpapi_base_url = serpapi_base_url.rstrip("/")
        self._external_http = http_client is not None
        self._http = http_client

    def _resolved_gemini_key(self) -> str | None:
        return self._gemini_api_key or os.environ.get(self._gemini_api_key_env) or None

    def _resolved_serpapi_key(self) -> str | None:
        return self._serpapi_api_key or os.environ.get(self._serpapi_api_key_env) or None

    async def _get_http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(25.0),
                follow_redirects=True,
            )
        return self._http

    async def aclose(self) -> None:
        if self._http is not None and not self._external_http:
            await self._http.aclose()

    async def _resolve_url_product(
        self,
        url: str,
        warnings: list[str],
    ) -> tuple[str, list[ReviewItem]]:
        slug_name = extract_product_name_from_url_slug(url)
        # SSRF ochrana: pre externé reálne HTTP spojenia povolíme len verejné adresy (v testoch s MockTransport preskočíme DNS).
        resolve_dns = not self._external_http
        if not is_safe_public_http_url(url, resolve_dns=resolve_dns):
            warnings.append(
                "Zadaná URL ukazuje na lokálnu alebo nepovolenú sieťovú adresu (SSRF ochrana); "
                "priame načítanie stránky bolo preskočené."
            )
            return slug_name, []

        try:
            client = await self._get_http()
            current_url = url
            resp: httpx.Response | None = None
            for _ in range(3):
                resp = await client.get(
                    current_url,
                    headers={"User-Agent": "DreVel/1.0 (product metadata lookup)"},
                    timeout=8.0,
                    follow_redirects=False,
                )
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    next_url = urljoin(current_url, resp.headers["location"])
                    if not is_safe_public_http_url(next_url, resolve_dns=resolve_dns):
                        warnings.append("Presmerovanie na nepovolenú lokálnu adresu bolo zablokované (SSRF ochrana).")
                        return slug_name, []
                    current_url = next_url
                    continue
                break

            if resp is None:
                return slug_name, []
            if resp.status_code in (401, 403, 429, 503):
                warnings.append(
                    f"Stránka ({_extract_domain(url)}) vyžaduje overenie/blokuje priame čítanie; "
                    f"názov produktu bol odvodený z URL: '{slug_name}'."
                )
                return slug_name, []
            resp.raise_for_status()
            body = resp.text[:_MAX_HTML_BYTES]
            parsed_name, page_reviews = parse_product_metadata_from_html(body)
            if parsed_name:
                return parsed_name, page_reviews
        except Exception as exc:
            logger.info(
                "Direct product URL metadata fetch skipped (%s): %s",
                url,
                redact_secrets_in_text(str(exc)),
            )
        return slug_name, []

    async def _search_via_gemini_grounding(
        self,
        product_name: str,
        *,
        language: str,
        warnings: list[str],
    ) -> tuple[ReviewAnalysisReport | None, list[ProductSourceLink]]:
        api_key = self._resolved_gemini_key()
        if not api_key:
            return None, []

        lang = "en" if str(language).strip().lower().startswith("en") else "sk"
        if lang == "en":
            prompt = (
                f"Search independent reviews and user experiences across multiple websites "
                f"(review sites, shops, forums like Reddit/RTINGS/Trustpilot, etc.) for product: {product_name}.\n"
                "Translate ALL findings into natural English regardless of the source website language.\n"
                "Return ONLY a valid JSON object (no extra text) with these keys:\n"
                "{\n"
                '  "pros": ["concise concrete pros in English without scores"],\n'
                '  "cons": ["concise concrete cons in English without scores"],\n'
                '  "dealbreaker_excerpts": ["only serious safety/hygiene/severe defect excerpts in English, else []"],\n'
                '  "freshness_note": "short note on review recency in English",\n'
                '  "seasonality_note": null\n'
                "}"
            )
        else:
            prompt = (
                f"Vyhľadaj nezávislé recenzie a skúsenosti používateľov naprieč viacerými stránkami "
                f"(recenzné weby, e-shopy, fóra ako Reddit/Heureka/RTINGS a pod.) pre produkt: {product_name}.\n"
                "VŠETKY zistenia, plusy, mínusy, dealbreakery aj poznámky povinne prelož do prirodzenej slovenčiny "
                "(aj keď boli pôvodné recenzie po anglicky alebo v inom jazyku).\n"
                "Vráť iba platný JSON objekt (bez komentárov navyše) s týmito kľúčmi:\n"
                "{\n"
                '  "pros": ["krátke konkrétne plusy v slovenčine bez skórovania"],\n'
                '  "cons": ["krátke konkrétne mínusy v slovenčine bez skórovania"],\n'
                '  "dealbreaker_excerpts": ["iba vážne bezpečnostné/hygienické/závažné chyby v slovenčine ak existujú, inak []"],\n'
                '  "freshness_note": "krátka poznámka k aktuálnosti recenzií v slovenčine",\n'
                '  "seasonality_note": null\n'
                "}"
            )
        model_id = self._gemini_model.strip().removeprefix("models/")
        if "gemini" not in model_id.lower():
            model_id = "gemini-flash-latest"

        try:
            client = await self._get_http()
            resp = await client.post(
                f"{self._gemini_base_url}/v1beta/models/{model_id}:generateContent",
                headers={"x-goog-api-key": api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {"temperature": 0.2},
                },
            )
            if resp.status_code in (400, 401, 403, 429):
                warnings.append(
                    f"Gemini Google Search Grounding nebol dostupný (HTTP {resp.status_code}); "
                    "skúšam záložné vyhľadávanie."
                )
                return None, []
            resp.raise_for_status()
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return None, []

            cand = candidates[0]
            parts = (cand.get("content") or {}).get("parts") or []
            raw_text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()

            # Extrahuj overené grounding zdroje (viacero stránok)
            sources: list[ProductSourceLink] = []
            seen_urls: set[str] = set()
            gm = cand.get("groundingMetadata") or {}
            for chunk in gm.get("groundingChunks") or []:
                web = chunk.get("web") if isinstance(chunk, dict) else None
                if not isinstance(web, dict):
                    continue
                uri = str(web.get("uri") or "").strip()
                title = str(web.get("title") or _extract_domain(uri) or "Web source").strip()
                if uri and uri.startswith("http") and uri not in seen_urls:
                    seen_urls.add(uri)
                    sources.append(
                        ProductSourceLink(title=title, url=uri, domain=_extract_domain(uri))
                    )

            parsed = _parse_json_object_from_text(raw_text)
            if parsed is None:
                # Ak model nevrátil čistý JSON, posuň grounded text Agentovi 2
                if raw_text:
                    report = await self._review_analyst.analyze(
                        product_name,
                        [ReviewItem(source="Gemini Google Search", text=raw_text)],
                        language=lang,
                    )
                    return report, sources
                return None, sources

            pros = [str(x).strip() for x in (parsed.get("pros") or []) if str(x).strip()]
            cons = [str(x).strip() for x in (parsed.get("cons") or []) if str(x).strip()]
            excerpts = [
                str(x).strip()
                for x in (parsed.get("dealbreaker_excerpts") or [])
                if str(x).strip()
            ]
            synthetic_items = [
                ReviewItem(source="Gemini Google Search", text=t)
                for t in (excerpts + cons)
            ]
            from drevel.agents.review_analyst.heuristics import detect_dealbreakers

            dealbreakers = detect_dealbreakers(synthetic_items)
            attributions = ["Grounded with Google Search"]
            if sources:
                attributions.append(
                    f"{len(sources)} verified web sources"
                    if lang == "en"
                    else f"{len(sources)} overených webových zdrojov"
                )

            report = ReviewAnalysisReport(
                target_name=product_name,
                pros=pros,
                cons=cons,
                dealbreakers=dealbreakers,
                has_hard_fail=len(dealbreakers) > 0,
                freshness_note=parsed.get("freshness_note")
                or (
                    "Summarized from recent web reviews."
                    if lang == "en"
                    else "Zhrnuté z aktuálnych webových recenzií."
                ),
                seasonality_note=parsed.get("seasonality_note"),
                attributions=attributions,
            )
            return report, sources
        except Exception as exc:
            safe_err = redact_secrets_in_text(str(exc))
            logger.warning("Gemini grounding product search failed (%s): %s", product_name, safe_err)
            warnings.append(f"Gemini Google Search Grounding zlyhal: {safe_err}")
            return None, []

    async def _search_via_serpapi(
        self,
        product_name: str,
        *,
        warnings: list[str],
    ) -> tuple[list[ReviewItem], list[ProductSourceLink]]:
        api_key = self._resolved_serpapi_key()
        if not api_key:
            return [], []

        try:
            client = await self._get_http()
            resp = await client.get(
                f"{self._serpapi_base_url}/search.json",
                params={
                    "engine": "google",
                    "q": f'"{product_name}" review pros cons',
                    "num": 8,
                    "hl": "en",
                    "api_key": api_key,
                },
            )
            resp.raise_for_status()
            organic = resp.json().get("organic_results") or []
            items: list[ReviewItem] = []
            sources: list[ProductSourceLink] = []
            seen_urls: set[str] = set()

            for entry in organic:
                if not isinstance(entry, dict):
                    continue
                link = str(entry.get("link") or "").strip()
                title = str(entry.get("title") or "").strip()
                snippet = str(entry.get("snippet") or "").strip()
                domain = _extract_domain(link)
                if snippet:
                    items.append(
                        ReviewItem(
                            source=domain or "Web",
                            text=f"{title}: {snippet}" if title else snippet,
                        )
                    )
                if link and link.startswith("http") and link not in seen_urls:
                    seen_urls.add(link)
                    sources.append(
                        ProductSourceLink(
                            title=title or domain or "Web",
                            url=link,
                            domain=domain,
                        )
                    )
            return items, sources
        except Exception as exc:
            safe_err = redact_secrets_in_text(str(exc))
            logger.warning("SerpApi product review search failed (%s): %s", product_name, safe_err)
            warnings.append(f"SerpApi vyhľadávanie recenzií zlyhalo: {safe_err}")
            return [], []

    async def search_and_analyze(
        self,
        query_or_url: str,
        *,
        manual_reviews: list[str] | None = None,
        language: str = "sk",
    ) -> ProductReviewSearchResult:
        raw_input = query_or_url.strip()
        if not raw_input:
            raise ValueError("Zadaj názov produktu alebo URL odkaz.")

        warnings: list[str] = []
        input_url: str | None = None
        page_reviews: list[ReviewItem] = []
        sources: list[ProductSourceLink] = []

        if _URL_RE.match(raw_input):
            input_url = raw_input
            product_name, page_reviews = await self._resolve_url_product(raw_input, warnings)
            sources.append(
                ProductSourceLink(
                    title=f"Zadaný odkaz ({_extract_domain(raw_input)})",
                    url=raw_input,
                    domain=_extract_domain(raw_input),
                )
            )
        else:
            product_name = raw_input

        manual_items = [
            ReviewItem(source="manual", text=t.strip())
            for t in (manual_reviews or [])
            if t and t.strip()
        ]

        # Ak používateľ zadal ručné texty a nechcel web search alebo chýbajú API kľúče, vždy ich zohľadníme
        cache_key = f"product_reviews:v1:{product_name.lower()}:{language}"
        if self._cache is not None and not manual_items:
            cached = self._cache.get(cache_key)
            if isinstance(cached, dict) and "report" in cached:
                restored = ProductReviewSearchResult.model_validate(cached)
                if input_url and not any(s.url == input_url for s in restored.sources):
                    restored.sources.insert(
                        0,
                        ProductSourceLink(
                            title=f"Zadaný odkaz ({_extract_domain(input_url)})",
                            url=input_url,
                            domain=_extract_domain(input_url),
                        ),
                    )
                restored.input_url = input_url
                return restored

        # 1. Primárne: Gemini Google Search Grounding (0 € v rámci mesačnej bezplatnej kvóty)
        gemini_report, gemini_sources = await self._search_via_gemini_grounding(
            product_name,
            language=language,
            warnings=warnings,
        )
        if gemini_report is not None and (gemini_report.pros or gemini_report.cons):
            all_sources = list(sources)
            seen = {s.url for s in all_sources}
            for src in gemini_sources:
                if src.url not in seen:
                    seen.add(src.url)
                    all_sources.append(src)
            res = ProductReviewSearchResult(
                product_name=product_name,
                input_url=input_url,
                search_mode="gemini_grounding",
                report=gemini_report,
                sources=all_sources,
                warnings=warnings,
            )
            if self._cache is not None and not manual_items:
                self._cache.set(cache_key, res.model_dump(mode="json"), ttl_sec=self._cache_ttl_sec)
            return res

        # 2. Fallback: SerpApi Google Search (0 € v rámci 250 vyhľadávaní/mesiac)
        serp_items, serp_sources = await self._search_via_serpapi(
            product_name,
            warnings=warnings,
        )
        combined_items = [*page_reviews, *serp_items, *manual_items]
        if serp_items:
            all_sources = list(sources)
            seen = {s.url for s in all_sources}
            for src in serp_sources:
                if src.url not in seen:
                    seen.add(src.url)
                    all_sources.append(src)
            report = await self._review_analyst.analyze(
                product_name,
                combined_items,
                language=language,
            )
            res = ProductReviewSearchResult(
                product_name=product_name,
                input_url=input_url,
                search_mode="serpapi",
                report=report,
                sources=all_sources,
                warnings=warnings,
            )
            if self._cache is not None and not manual_items:
                self._cache.set(cache_key, res.model_dump(mode="json"), ttl_sec=self._cache_ttl_sec)
            return res

        # 3. Manuálne alebo extrahované recenzie zo stránky
        if combined_items:
            report = await self._review_analyst.analyze(
                product_name,
                combined_items,
                language=language,
            )
            return ProductReviewSearchResult(
                product_name=product_name,
                input_url=input_url,
                search_mode="manual",
                report=report,
                sources=sources,
                warnings=warnings,
            )

        warnings.append(
            "Automatic review search returned no results (set GEMINI_API_KEY or SERPAPI_API_KEY in Settings, or paste review text manually)."
            if str(language).strip().lower().startswith("en")
            else "Automatické vyhľadanie recenzií nenašlo výsledky (nastav GEMINI_API_KEY alebo "
            "SERPAPI_API_KEY v Nastaveniach, alebo vlož text recenzií ručne)."
        )
        empty_report = await self._review_analyst.analyze(
            product_name,
            [],
            language=language,
        )
        return ProductReviewSearchResult(
            product_name=product_name,
            input_url=input_url,
            search_mode="fallback",
            report=empty_report,
            sources=sources,
            warnings=warnings,
        )
