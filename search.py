"""
search.py
=========
Company discovery via public search engine result pages (Bing and
DuckDuckGo), plus an optional SerpAPI engine for reliable, ToS-compliant
Bing results when a `serpapi_key` is configured.

Only publicly rendered SERP HTML is parsed for the scraping engines - no
login, no CAPTCHA bypassing. If an engine blocks the request, it is
skipped gracefully and the next engine/query is tried.

NOTE ON RELIABILITY:
- Bing's public search page serves a Cloudflare Turnstile bot-check
  ("Une derniere etape...") to non-browser HTTP clients under its
  CC1427 rule, regardless of headers sent. This cannot be bypassed with
  headers/cookies alone - it requires solving a JS challenge. When this
  happens, search_bing() will parse 0 results and dump the raw response
  to logs/debug_bing_zero_results.html for troubleshooting.
- DuckDuckGo's main `html.duckduckgo.com` endpoint frequently returns
  HTTP 202 ("come back later") to non-browser HTTP clients under
  repeated automated traffic (IP-based soft throttling), and falls back
  to the lighter Lite endpoint.
- SerpAPI (https://serpapi.com), when configured via serpapi_key, is the
  primary source: Google Maps local results (real businesses with a
  verified website/phone/rating) plus Google organic results localized
  to Morocco (gl=ma). Responses are cached on disk (serp_cache_days) so
  re-runs don't burn the 250/month free quota. Bing/DuckDuckGo scraping
  only runs as a fallback when SerpAPI returns nothing.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, List, Optional, Set
from urllib.parse import quote_plus, parse_qs, urlparse

import aiohttp
from bs4 import BeautifulSoup

from config import ScraperConfig
from logger import get_logger

logger = get_logger(__name__)

BING_URL = "https://www.bing.com/search?q={query}&mkt=fr-MA&setlang=fr"
DUCKDUCKGO_HTML_URL = "https://html.duckduckgo.com/html/?q={query}"
DUCKDUCKGO_LITE_URL = "https://lite.duckduckgo.com/lite/?q={query}"
SERPAPI_ENDPOINT = "https://serpapi.com/search.json"

# Search engines serve a near-empty / blocked results page to obviously
# bot-like User-Agents on their public search pages. Using a normal
# browser UA here (search requests only - NOT the crawler, which
# identifies itself honestly per cfg.user_agent) is standard practice
# for reading public search results and is not an authentication or
# CAPTCHA bypass.
SEARCH_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.bing.com/",
}

# Query phrasing templates, used in order - a city's weight in
# cfg.city_weights determines how many of these get used for it (see
# build_queries()). Order matters: put the most reliably productive
# phrasings first, since low-weight cities only get templates[:1].
QUERY_TEMPLATES = [
    '"{industry}" company {city} Maroc',
    'entreprise "{industry}" {city} Maroc contact',
    '{industry} startup {city} Maroc',
    '"{industry}" recrutement stage {city}',
    '"{industry}" jobs {city} Maroc',
]

# Directories worth querying in addition to raw search engines.
DIRECTORY_QUERIES = [
    "site:technopark.ma {industry} {city}",
    "site:cnie.ma entreprise {industry}",
    "\"technopolis\" \"{industry}\" \"{city}\" entreprise Maroc",
    "annuaire entreprises {industry} {city} Maroc",
]

# Directory/aggregator/listicle domains that rank highly but are not
# themselves company homepages - filtered out so results stay clean.
BLOCKED_DOMAINS = (
    "duckduckgo.com", "bing.com", "google.com", "youtube.com",
    "wikipedia.org", "facebook.com", "instagram.com", "twitter.com",
    "x.com", "tiktok.com", "microsoft.com", "msn.com",
    "clutch.co", "goodfirms.co", "techbehemoths.com", "glassdoor.com",
    "glassdoor.fr", "f6s.com", "crunchbase.com", "g2.com", "capterra.com",
    "capterra.fr", "sortlist.com", "sortlist.fr", "kompass.com",
    "europages.fr", "europages.com", "pagesjaunes.ma", "societe.com",
    "linkedin.com", "indeed.com", "indeed.fr", "monster.com", "monster.fr",
    "rekrute.com", "emploi.ma", "marocannonces.com", "avito.ma",
    "yelp.com", "trustpilot.com", "trustpilot.fr", "designrush.com",
    # Added after observing these leak through as "companies" in exports -
    # all are directories/listicle/lead-gen sites, not real businesses.
    "intently.co", "pages-maroc.com", "telecontact.ma", "infobel.ma",
    "infobel.com", "aeroleads.com", "kerix.net", "marocannuaire.org",
    "annuaire-gratuit.ma", "semfirms.com", "expat.com", "cybo.com",
    "yellowpages.ma", "yellowpages.com", "yellow.ma", "marocpages.com",
    "pagesjaunes.fr", "goolzoom.com", "hotfrog.com", "cylex.ma",
    "infoisinfo.ma", "everychina.com", "manta.com", "tuugo.ma",
)

# Substring keywords for aggregator/directory brands where the exact
# domain varies by country TLD (glassdoor.com vs glassdoor.co.in,
# indeed.com vs indeed.fr vs indeed.co.ma, etc.) - matched against the
# full netloc rather than requiring an exact domain in BLOCKED_DOMAINS
# above, so we don't have to enumerate every country variant by hand.
BLOCKED_DOMAIN_KEYWORDS = (
    "glassdoor", "indeed", "aeroleads", "annuaire", "yellowpages",
    "pagesjaunes", "kompass", "europages", "trustpilot", "capterra",
    "sortlist", "goodfirms", "techbehemoths", "clutch.co", "crunchbase",
    "infobel", "kerix", "semfirms", "cylex", "hotfrog", "manta.com",
    "tuugo",
)

LISTICLE_TITLE_MARKERS = (
    "top 10", "top 20", "top 15", "top 25", "top 5", "meilleures",
    "meilleurs", "classement", "liste des", "liste de", "annuaire des",
    "best companies", "companies in morocco", "entreprises au maroc",
    "guide des", "comparatif",
    # Added after observing directory/listicle pages that don't use "top N"
    # phrasing but are still clearly not a company homepage - annuaire/
    # pages-jaunes-style listings, "X in Y" lead-gen listicle titles, and
    # search-engine-results-page-style titles (e.g. "X à Rabat, MA").
    "annuaire", "pages jaunes", "l'annuaire professionnel",
    "à rabat, ma", "a rabat, ma", "services de telecommunications",
    "top telecommunications companies", "top it services",
    "consulting firms in", "companies in rabat", "provider in rabat",
    " - infobel", " - cybo", " - expat.com",
)


# Map centre points for SerpAPI's google_maps engine (`ll` = @lat,lng,zoom).
# Cities missing here still work: the query text carries the city name.
CITY_COORDS = {
    "Casablanca": (33.5731, -7.5898),
    "Rabat": (34.0209, -6.8416),
    "Salé": (34.0331, -6.7985),
    "Technopolis": (33.9850, -6.7300),
    "Mohammedia": (33.6866, -7.3830),
    "Kénitra": (34.2610, -6.5802),
    "Tanger": (35.7595, -5.8340),
    "Marrakech": (31.6295, -7.9811),
    "Fès": (34.0181, -5.0078),
    "Agadir": (30.4278, -9.5981),
}

MAPS_QUERY_TEMPLATE = "{industry} company {city}"


@dataclass
class SearchQuery:
    text: str
    city: str = ""
    industry: str = ""
    kind: str = "web"  # "web" (organic SERP) or "maps" (Google Maps local results)


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    city: str = ""
    industry: str = ""
    # Only populated by Google Maps results - free, verified business data.
    phone: str = ""
    address: str = ""
    rating: Optional[float] = None
    reviews: int = 0
    source: str = "web"


def homepage_of(url: str) -> str:
    """Collapse any deep search-result link to the site's root URL."""
    p = urlparse(url)
    return f"{p.scheme or 'https'}://{p.netloc}/"


def site_key(url: str) -> str:
    """Dedup key: lowercase host without a leading www."""
    netloc = urlparse(url).netloc.lower()
    return netloc[4:] if netloc.startswith("www.") else netloc


def build_queries(cfg: ScraperConfig) -> List[SearchQuery]:
    """Build search queries covering city x industry pairs, with query
    VOLUME per city controlled by `cfg.city_weights`, and queries
    INTERLEAVED proportionally across cities.

    Cities listed in `city_weights` (default: Casablanca 0.6, Rabat 0.4)
    are "primary" - they get every industry plus a number of query
    phrasing templates proportional to their weight (so, with the
    default weights and 5 templates, Casablanca gets round(0.6*5)=3
    templates and Rabat round(0.4*5)=2 - a 3:2 = 60:40 query-count ratio
    between them). Any city in `cfg.cities` NOT listed in `city_weights`
    gets "light coverage" instead: just the first `cfg.light_coverage_industries`
    industries with a single template, so cities like Salé or Kénitra
    still get *some* results without diluting the primary 60/40 split.

    The final list is interleaved (not grouped city-by-city) so that
    `--max-queries N` truncation - common for quick test runs - still
    samples roughly the same city ratio as a full run, instead of
    exhausting whichever city happens to come first in `cfg.cities`
    (previously Rabat, listed before Casablanca) before ever reaching
    the others.
    """
    primary_weights = cfg.city_weights or {}
    total_primary_weight = sum(primary_weights.values()) or 1.0

    per_city: dict = {}
    for city in cfg.cities:
        weight = primary_weights.get(city)
        is_primary = weight is not None

        if is_primary:
            n_templates = max(1, round((weight / total_primary_weight) * len(QUERY_TEMPLATES)))
            templates = QUERY_TEMPLATES[:n_templates]
            industries = cfg.industries
            directory_templates = DIRECTORY_QUERIES
        else:
            templates = QUERY_TEMPLATES[:1]
            industries = cfg.industries[: max(1, cfg.light_coverage_industries)]
            directory_templates = DIRECTORY_QUERIES[:1]

        city_queries: List[SearchQuery] = []
        # Maps queries go first: each returns ~20 real local businesses with
        # a verified website/phone, so capped runs spend quota on them first.
        if cfg.serpapi_maps and cfg.serpapi_key:
            for industry in industries:
                city_queries.append(SearchQuery(
                    text=MAPS_QUERY_TEMPLATE.format(industry=industry, city=city),
                    city=city, industry=industry, kind="maps",
                ))
        for industry in industries:
            for template in templates:
                city_queries.append(SearchQuery(
                    text=template.format(industry=industry, city=city), city=city, industry=industry,
                ))
        for template in directory_templates:
            city_queries.append(SearchQuery(
                text=template.format(industry=cfg.industries[0], city=city),
                city=city, industry=cfg.industries[0],
            ))
        per_city[city] = city_queries

    # Weighted round-robin interleave: always emit next from whichever
    # city is furthest behind its fair share (emitted/target ratio),
    # so any prefix of the result approximates the overall city ratio.
    targets = {city: len(qs) for city, qs in per_city.items()}
    emitted = {city: 0 for city in per_city}
    queries: List[SearchQuery] = []
    remaining_total = sum(targets.values())
    while remaining_total > 0:
        eligible = [c for c, qs in per_city.items() if emitted[c] < targets[c]]
        next_city = min(eligible, key=lambda c: emitted[c] / targets[c] if targets[c] else 0)
        queries.append(per_city[next_city][emitted[next_city]])
        emitted[next_city] += 1
        remaining_total -= 1
    return queries


def _unwrap_duckduckgo_redirect(href: str) -> str:
    """DuckDuckGo wraps results as //duckduckgo.com/l/?uddg=<encoded-url>."""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path in ("/l/", "/l"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return target[0]
    return href


def _unwrap_bing_redirect(href: str) -> str:
    """Bing wraps outbound result links as bing.com/ck/a?...&u=a1<base64url-target>...

    The 'a1' prefix marks a base64-encoded target URL. We strip it and
    decode. If the link isn't a Bing redirect wrapper, it's returned as-is.
    """
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "bing.com" not in parsed.netloc or "/ck/a" not in parsed.path:
        return href
    u_param = parse_qs(parsed.query).get("u")
    if not u_param:
        return href
    raw = u_param[0]
    if raw.startswith("a1"):
        raw = raw[2:]
    padding = "=" * (-len(raw) % 4)
    try:
        decoded = base64.urlsafe_b64decode(raw + padding).decode("utf-8", errors="ignore")
        return decoded
    except Exception:  # noqa: BLE001
        return href


def _looks_like_company_site(url: str) -> bool:
    """Filter out search engines, social platforms, and aggregator noise."""
    netloc = urlparse(url).netloc.lower()
    if not netloc:
        return False
    if any(b in netloc for b in BLOCKED_DOMAINS):
        return False
    if any(kw in netloc for kw in BLOCKED_DOMAIN_KEYWORDS):
        return False
    return True


def _looks_like_listicle_title(title: str) -> bool:
    """Filter out 'Top 20 Companies in...' style article titles."""
    t = title.lower()
    return any(marker in t for marker in LISTICLE_TITLE_MARKERS)


class SearchEngine:
    """Thin async wrapper around SerpAPI, Bing, and DuckDuckGo HTML SERPs."""

    def __init__(self, session: aiohttp.ClientSession, cfg: ScraperConfig):
        self.session = session
        self.cfg = cfg
        self._serpapi_calls_this_run = 0
        self._cache_path = Path(cfg.serp_cache_file)
        self._cache: dict = {}
        if cfg.serp_cache_days > 0 and self._cache_path.exists():
            try:
                self._cache = json.loads(self._cache_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Ignoring unreadable SERP cache %s: %s", self._cache_path, exc)

    async def _serpapi_get(self, params: dict) -> Optional[dict]:
        """GET SerpAPI JSON, served from the on-disk cache when fresh.

        The free plan is 250 searches/month, so re-running the same query
        within `serp_cache_days` costs nothing. Only the fields we read
        are cached (raw responses are ~100KB each).
        """
        cache_key = json.dumps({k: v for k, v in params.items() if k != "api_key"}, sort_keys=True)
        hit = self._cache.get(cache_key)
        if hit and time.time() - hit["t"] < self.cfg.serp_cache_days * 86400:
            logger.info("SerpAPI cache hit (0 credits): %s", params.get("q"))
            return hit["data"]

        self._serpapi_calls_this_run += 1
        if self._serpapi_calls_this_run > self.cfg.serpapi_monthly_query_budget:
            logger.warning(
                "SerpAPI call #%d this run exceeds configured budget of %d - "
                "continuing anyway, but check your SerpAPI dashboard usage.",
                self._serpapi_calls_this_run, self.cfg.serpapi_monthly_query_budget,
            )
        try:
            async with self.session.get(
                SERPAPI_ENDPOINT, params=params,
                timeout=aiohttp.ClientTimeout(total=max(self.cfg.request_timeout, 30)),
            ) as resp:
                data = await resp.json(content_type=None)
                logger.info("SerpAPI %s status=%s query=%s", params.get("engine"), resp.status, params.get("q"))
                if resp.status != 200 or not isinstance(data, dict) or data.get("error"):
                    err = data.get("error") if isinstance(data, dict) else None
                    logger.warning("SerpAPI error (status=%s): %s", resp.status, err)
                    return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("SerpAPI fetch failed for query %r: %s", params.get("q"), exc)
            return None

        keep = {
            "organic_results": ("title", "link", "snippet"),
            "local_results": ("title", "website", "phone", "address", "rating", "reviews", "type"),
        }
        slim = {
            block: [{f: item.get(f) for f in fields} for item in data.get(block) or []]
            for block, fields in keep.items()
        }
        if self.cfg.serp_cache_days > 0:
            self._cache[cache_key] = {"t": time.time(), "data": slim}
            try:
                self._cache_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._cache_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self._cache_path)
            except OSError as exc:
                logger.warning("Could not write SERP cache: %s", exc)
        return slim

    async def _fetch(self, url: str, engine_name: str, headers: dict | None = None) -> str:
        try:
            async with self.session.get(
                url, headers=headers or SEARCH_HEADERS,
                timeout=aiohttp.ClientTimeout(total=self.cfg.request_timeout),
            ) as resp:
                text = await resp.text()
                logger.info(
                    "%s fetch status=%s bytes=%d url=%s",
                    engine_name, resp.status, len(text), url,
                )
                if resp.status != 200:
                    return ""
                return text
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s fetch failed for %s: %s", engine_name, url, exc)
            return ""

    def _dump_debug_html(self, html: str, engine_name: str, query: str) -> None:
        """Save raw SERP HTML to logs/ when parsing yields 0 results, for troubleshooting."""
        try:
            debug_path = Path(self.cfg.logs_dir) / f"debug_{engine_name}_zero_results.html"
            debug_path.write_text(html, encoding="utf-8", errors="ignore")
            logger.info("Saved zero-result debug HTML to %s (query: %s)", debug_path, query)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not write debug HTML dump: %s", exc)

    async def search_serpapi(self, query: str) -> List[SearchResult]:
        """Organic web results via SerpAPI (Google by default, localized to
        Morocco with gl=ma). Costs 1 credit per uncached call."""
        if not self.cfg.serpapi_key:
            logger.debug("SerpAPI skipped: no serpapi_key configured.")
            return []

        params = {"engine": self.cfg.serpapi_engine, "q": query, "api_key": self.cfg.serpapi_key}
        if self.cfg.serpapi_engine == "google":
            params.update({"gl": "ma", "hl": "fr", "google_domain": "google.co.ma", "num": self.cfg.max_results_per_query})
        else:
            # Bing has no Morocco market (fr-MA / cc=MA are rejected) - the
            # query text already says "Maroc", which is enough.
            params["count"] = self.cfg.max_results_per_query

        data = await self._serpapi_get(params)
        if data is None:
            return []

        results: List[SearchResult] = []
        for item in data.get("organic_results", [])[: self.cfg.max_results_per_query]:
            href = item.get("link") or ""
            title = item.get("title") or ""
            snippet = item.get("snippet") or ""
            if href and _looks_like_company_site(href) and not _looks_like_listicle_title(title):
                results.append(SearchResult(title=title, url=href, snippet=snippet))

        logger.info("SerpAPI parsed %d usable results for query: %s", len(results), query)
        return results

    async def search_serpapi_maps(self, query: str, city: str = "") -> List[SearchResult]:
        """Google Maps local results: real registered businesses with their
        website, phone, address and rating. Highest-yield discovery source."""
        if not self.cfg.serpapi_key:
            return []
        params = {"engine": "google_maps", "type": "search", "q": query, "hl": "fr", "api_key": self.cfg.serpapi_key}
        if city in CITY_COORDS:
            lat, lng = CITY_COORDS[city]
            params["ll"] = f"@{lat},{lng},12z"
        else:
            params["q"] = f"{query} Maroc"

        data = await self._serpapi_get(params)
        if data is None:
            return []

        results: List[SearchResult] = []
        for item in data.get("local_results", []):
            website = item.get("website") or ""
            # shortcut: businesses without a website are dropped - the whole
            # pipeline is keyed by website; keep them if phone-only leads matter.
            if not website or not _looks_like_company_site(website):
                continue
            results.append(SearchResult(
                title=item.get("title") or "",
                url=website,
                snippet=item.get("type") or "",
                phone=item.get("phone") or "",
                address=item.get("address") or "",
                rating=item.get("rating"),
                reviews=item.get("reviews") or 0,
                source="maps",
            ))
        logger.info("SerpAPI Maps parsed %d businesses with websites for: %s", len(results), query)
        return results

    async def search_bing(self, query: str) -> List[SearchResult]:
        url = BING_URL.format(query=quote_plus(query))
        html = await self._fetch(url, "Bing")
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        results = []

        items = soup.select("li.b_algo")
        for li in items[: self.cfg.max_results_per_query]:
            link = li.find("a", href=True)
            if not link:
                continue
            href = _unwrap_bing_redirect(link["href"])
            title = link.get_text(strip=True)
            if _looks_like_company_site(href) and not _looks_like_listicle_title(title):
                results.append(SearchResult(title=title, url=href))

        if not results:
            for h2 in soup.select("h2")[: self.cfg.max_results_per_query]:
                link = h2.find("a", href=True)
                if not link:
                    continue
                href = _unwrap_bing_redirect(link["href"])
                title = link.get_text(strip=True)
                if _looks_like_company_site(href) and not _looks_like_listicle_title(title):
                    results.append(SearchResult(title=title, url=href))

        logger.info("Bing parsed %d usable results for query: %s", len(results), query)
        if not results:
            self._dump_debug_html(html, "bing", query)
        return results

    async def search_duckduckgo_lite(self, query: str) -> List[SearchResult]:
        url = DUCKDUCKGO_LITE_URL.format(query=quote_plus(query))
        html = await self._fetch(url, "DuckDuckGo-Lite")
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        results = []
        for link in soup.select("a.result-link")[: self.cfg.max_results_per_query]:
            href = _unwrap_duckduckgo_redirect(link.get("href", ""))
            title = link.get_text(strip=True)
            if href and _looks_like_company_site(href) and not _looks_like_listicle_title(title):
                results.append(SearchResult(title=title, url=href))

        if not results:
            for link in soup.find_all("a", href=True):
                href = _unwrap_duckduckgo_redirect(link["href"])
                if href.startswith("http") and _looks_like_company_site(href):
                    title = link.get_text(strip=True)
                    if not _looks_like_listicle_title(title):
                        results.append(SearchResult(title=title, url=href))

        logger.info("DuckDuckGo-Lite parsed %d usable results for query: %s", len(results), query)
        return results[: self.cfg.max_results_per_query]

    async def search_duckduckgo_html(self, query: str) -> List[SearchResult]:
        url = DUCKDUCKGO_HTML_URL.format(query=quote_plus(query))
        html = await self._fetch(url, "DuckDuckGo-HTML")
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        results = []
        for link in soup.select("a.result__a")[: self.cfg.max_results_per_query]:
            href = _unwrap_duckduckgo_redirect(link.get("href", ""))
            title = link.get_text(strip=True)
            if href and _looks_like_company_site(href) and not _looks_like_listicle_title(title):
                results.append(SearchResult(title=title, url=href))
        logger.info("DuckDuckGo-HTML parsed %d usable results for query: %s", len(results), query)
        return results

    async def search(self, query: str) -> List[SearchResult]:
        results: List[SearchResult] = []

        # SerpAPI first: the one reliable, ToS-compliant engine. Bing
        # scraping hits a Cloudflare Turnstile wall and DuckDuckGo
        # soft-blocks, so they only run as a fallback when SerpAPI gave
        # nothing (no key, quota exhausted, outage).
        if "serpapi" in self.cfg.search_engines and self.cfg.serpapi_key:
            results.extend(await self.search_serpapi(query))
            if results:
                return results

        if "bing" in self.cfg.search_engines:
            results.extend(await self.search_bing(query))
            await asyncio.sleep(self.cfg.search_delay_seconds)

        if "duckduckgo" in self.cfg.search_engines:
            ddg_results = await self.search_duckduckgo_html(query)
            if not ddg_results:
                ddg_results = await self.search_duckduckgo_lite(query)
            results.extend(ddg_results)
            await asyncio.sleep(self.cfg.search_delay_seconds)

        return results


async def discover_company_urls(
    session: aiohttp.ClientSession, cfg: ScraperConfig, queries: List[SearchQuery]
) -> AsyncIterator[SearchResult]:
    """Run every query and yield unique, plausible company homepage URLs,
    tagged with the city/industry context of the query that found them."""
    engine = SearchEngine(session, cfg)
    seen: Set[str] = set()

    for sq in queries:
        logger.info("Searching (%s): %s", sq.kind, sq.text)
        try:
            if sq.kind == "maps":
                results = await engine.search_serpapi_maps(sq.text, sq.city)
            else:
                results = await engine.search(sq.text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Query failed '%s': %s", sq.text, exc)
            continue

        for result in results:
            key = site_key(result.url)
            if key and key not in seen:
                seen.add(key)
                result.url = homepage_of(result.url)
                result.city = sq.city
                result.industry = sq.industry
                yield result
