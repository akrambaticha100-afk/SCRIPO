"""
crawler.py
==========
Async site crawler. For each discovered company homepage, follows
internal links (contact/about/careers/internship pages preferred) up to
a configurable depth, respecting robots.txt and applying retries,
timeouts, and per-host rate limiting.
"""

from __future__ import annotations

import asyncio
from typing import List, Optional, Set
from urllib.parse import urlparse

import aiohttp
from bs4 import BeautifulSoup

from company import Company
from config import ScraperConfig
from extractor import clean_name_hint, extract_from_html
from logger import RunStats, get_logger
from utils import HostRateLimiter, PlaywrightRenderer, RobotsChecker, classify_link, guess_career_urls, normalize_url, same_domain

logger = get_logger(__name__)

# Visit priority: these page types are always crawled first because
# they are most likely to contain internship/contact information.
PRIORITY_ORDER = ["home", "contact", "careers", "internship", "about"]


class SiteCrawler:
    """Crawls a single company's website up to `max_crawl_depth`."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        cfg: ScraperConfig,
        robots: RobotsChecker,
        rate_limiter: HostRateLimiter,
        stats: RunStats,
        renderer: Optional[PlaywrightRenderer] = None,
    ):
        self.session = session
        self.cfg = cfg
        self.robots = robots
        self.rate_limiter = rate_limiter
        self.stats = stats
        # Optional JS-rendering fallback for careers/internship pages that
        # come back with zero job listings from the static HTML fetch -
        # see PlaywrightRenderer docstring. None/disabled = old behavior.
        self.renderer = renderer

    async def _fetch(self, url: str) -> Optional[str]:
        """Fetch a URL with retry/backoff, returning HTML text or None."""
        if self.cfg.respect_robots_txt and not await self.robots.can_fetch(url):
            logger.debug("Blocked by robots.txt: %s", url)
            return None

        headers = {"User-Agent": self.cfg.user_agent}
        last_exc: Optional[Exception] = None

        for attempt in range(1, self.cfg.max_retries + 1):
            await self.rate_limiter.wait(url)
            try:
                async with self.session.get(
                    url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=self.cfg.request_timeout),
                    allow_redirects=True,
                    ssl=False,
                ) as resp:
                    if resp.status >= 400:
                        logger.debug("HTTP %s for %s", resp.status, url)
                        return None
                    content_type = resp.headers.get("Content-Type", "")
                    if "text/html" not in content_type and "text" not in content_type:
                        return None
                    return await resp.text(errors="ignore")
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                self.stats.retries += 1
                logger.debug("Retry %s/%s for %s (%s)", attempt, self.cfg.max_retries, url, exc)
                await asyncio.sleep(self.cfg.retry_backoff * attempt)

        if last_exc:
            self.stats.errors += 1
            logger.warning("Failed to fetch %s after %s attempts: %s", url, self.cfg.max_retries, last_exc)
        return None

    def _discover_links(self, html: str, base_url: str) -> List[tuple]:
        """Return (url, category) tuples for internal links worth following."""
        soup = BeautifulSoup(html, "html.parser")
        links = []
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.startswith(("mailto:", "tel:", "javascript:", "#")):
                continue
            full_url = normalize_url(href, base_url)
            if not full_url.startswith(("http://", "https://")):
                continue
            if not same_domain(full_url, base_url):
                continue
            category = classify_link(full_url, a.get_text(strip=True)) or "other"
            links.append((full_url, category))
        return links

    async def crawl(self, homepage_url: str, name_hint: str = "") -> Company:
        """Crawl a company's website and return a populated Company object."""
        company = Company(name=clean_name_hint(name_hint, homepage_url), website=homepage_url)
        visited: Set[str] = set()
        to_visit: List[tuple] = [(homepage_url, "home", 0)]

        while to_visit and len(visited) < self.cfg.max_pages_per_site:
            # Prioritize contact/careers/internship pages over generic ones.
            to_visit.sort(key=lambda item: PRIORITY_ORDER.index(item[1]) if item[1] in PRIORITY_ORDER else len(PRIORITY_ORDER))
            url, category, depth = to_visit.pop(0)

            if url in visited or depth > self.cfg.max_crawl_depth:
                continue
            visited.add(url)

            html = await self._fetch(url)
            if html is None:
                company.crawl_errors.append(url)
                continue

            company.pages_visited.append(url)
            result = extract_from_html(html, url, page_category=category)

            # JS-rendered fallback: if this is a careers/internship page and
            # the static HTML fetch found zero job listings, some sites
            # render their openings client-side (SPA, no JSON-LD, no static
            # list) and the static fetch just saw an empty shell. Re-fetch
            # with a real browser and re-extract before giving up on it.
            if (
                self.renderer is not None
                and category in ("careers", "internship")
                and not result.job_listings
            ):
                rendered_html = await self.renderer.render(url)
                if rendered_html:
                    self.stats.js_renders += 1
                    rendered_result = extract_from_html(rendered_html, url, page_category=category)
                    if rendered_result.job_listings:
                        result = rendered_result

            company.emails |= result.emails
            company.phones |= result.phones
            company.technologies |= result.technologies
            company.internship_keywords |= result.internship_keywords
            company.linkedin = company.linkedin or result.linkedin

            existing_lower = {t.lower() for t in company.job_listings}
            for title in result.job_listings:
                if title.lower() not in existing_lower:
                    existing_lower.add(title.lower())
                    company.job_listings.append(title)
            existing_intern_lower = {t.lower() for t in company.internship_listings}
            for title in result.internship_listings:
                if title.lower() not in existing_intern_lower:
                    existing_intern_lower.add(title.lower())
                    company.internship_listings.append(title)

            if category == "careers":
                company.careers_url = company.careers_url or url
            if category == "internship":
                company.recruitment_url = company.recruitment_url or url

            if not company.name or company.name == urlparse(homepage_url).netloc:
                if result.company_name:
                    company.name = result.company_name
            elif url == homepage_url and result.company_name:
                # A later merge/recheck may have set a stale name from a
                # subpage; always trust the homepage's own name over that.
                company.name = result.company_name

            self.stats.emails_found += len(result.emails)

            discovered_links = (
                self._discover_links(html, homepage_url)
                if depth < self.cfg.max_crawl_depth
                else []
            )
            for link_url, link_category in discovered_links:
                if link_url not in visited:
                    to_visit.append((link_url, link_category, depth + 1))

            # Right after the homepage loads, also queue a handful of
            # common career-page paths (plus /contact if no contact link
            # was in static HTML) to catch sites with JS-rendered nav menus.
            if url == homepage_url and depth == 0 and depth < self.cfg.max_crawl_depth:
                already_queued = {u for u, _c, _d in to_visit} | visited
                guessed_careers = guess_career_urls(homepage_url)
                for guessed_url in guessed_careers:
                    if guessed_url not in already_queued:
                        to_visit.append((guessed_url, "careers", depth + 1))
                        already_queued.add(guessed_url)
                if guessed_careers and not any(cat == "contact" for _u, cat in discovered_links):
                    contact_guess = normalize_url("/contact", homepage_url)
                    if contact_guess not in already_queued:
                        to_visit.append((contact_guess, "contact", depth + 1))

        self.stats.companies_crawled += 1
        company.finalize_score()
        return company
