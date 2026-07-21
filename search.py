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
  most reliable engine since it performs the actual Bing fetch on their
  end and returns clean JSON - no scraping/bot-wall issues on our side.
  It is tried first, then Bing and DuckDuckGo scraping are still
  attempted as free fallbacks/supplements.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, List, Set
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


@dataclass
class SearchQuery:
    text: str
    city: str = ""
    industry: str = ""


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    city: str = ""
    industry: str = ""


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
        """Query Bing results via SerpAPI - bypasses Bing's Turnstile bot wall entirely
        since SerpAPI performs the fetch on their end. Costs 1 search against your
        SerpAPI plan quota per call.
        """
        if not self.cfg.serpapi_key:
            logger.debug("SerpAPI skipped: no serpapi_key configured.")
            return []

        self._serpapi_calls_this_run += 1
        if self._serpapi_calls_this_run > self.cfg.serpapi_monthly_query_budget:
            logger.warning(
                "SerpAPI call #%d this run exceeds configured budget of %d - "
                "continuing anyway, but check your SerpAPI dashboard usage.",
                self._serpapi_calls_this_run, self.cfg.serpapi_monthly_query_budget,
            )

        # NOTE: Morocco (MA) is not in Bing's official supported market
        # list at all - fr-MA is rejected outright ("Unsupported market"),
        # and cc=MA is rejected too. We deliberately send neither cc nor
        # mkt and instead rely on "Maroc" already being present in every
        # query string to bias results toward Morocco.
        params = {
            "engine": "bing",
            "q": query,
            "api_key": self.cfg.serpapi_key,
            "count": self.cfg.max_results_per_query,
        }
        try:
            async with self.session.get(
                SERPAPI_ENDPOINT, params=params,
                timeout=aiohttp.ClientTimeout(total=self.cfg.request_timeout),
            ) as resp:
                data = await resp.json()
                logger.info("SerpAPI fetch status=%s query=%s", resp.status, query)
                if resp.status != 200:
                    err = data.get("error") if isinstance(data, dict) else None
                    logger.warning("SerpAPI error (status=%s): %s", resp.status, err)
                    return []
        except Exception as exc:  # noqa: BLE001
            logger.warning("SerpAPI fetch failed for query %r: %s", query, exc)
            return []

        results: List[SearchResult] = []
        for item in data.get("organic_results", [])[: self.cfg.max_results_per_query]:
            href = item.get("link", "")
            title = item.get("title", "")
            snippet = item.get("snippet", "")
            if href and _looks_like_company_site(href) and not _looks_like_listicle_title(title):
                results.append(SearchResult(title=title, url=href, snippet=snippet))

        logger.info("SerpAPI parsed %d usable results for query: %s", len(results), query)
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

        # SerpAPI first: the one reliable, ToS-compliant engine right now
        # (Bing scraping hits a Cloudflare Turnstile wall; DuckDuckGo
        # soft-blocks under repeated automated traffic). If it's not
        # configured or fails, we still fall through to scraping below.
        if "serpapi" in self.cfg.search_engines and self.cfg.serpapi_key:
            results.extend(await self.search_serpapi(query))
            await asyncio.sleep(self.cfg.search_delay_seconds)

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
        logger.info("Searching: %s", sq.text)
        try:
            results = await engine.search(sq.text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Query failed '%s': %s", sq.text, exc)
            continue

        for result in results:
            netloc = urlparse(result.url).netloc.lower()
            if netloc and netloc not in seen:
                seen.add(netloc)
                result.city = sq.city
                result.industry = sq.industry
                yield result
