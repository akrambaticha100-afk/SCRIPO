"""
utils.py
========
Shared helper functions: phone-number extraction, robots.txt compliance
checking, URL normalization, checkpoint save/resume, and a simple
per-host async rate limiter.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.robotparser as robotparser
from pathlib import Path
from typing import Dict, Optional, Set
from urllib.parse import urljoin, urlparse

import aiohttp

from logger import get_logger

logger = get_logger(__name__)

# Matches Moroccan landlines/mobiles and generic international formats,
# e.g. +212 5XX-XXXXXX, 06XX-XXXXXX, 0522XXXXXX, +212522XXXXXX
PHONE_REGEX = re.compile(
    r"(?:\+212[\s.\-]?|0)(?:[5-7])(?:[\s.\-]?\d){8}"
)


class PlaywrightRenderer:
    """Lazily-launched headless Chromium instance used as a fallback when a
    careers/internship page's static HTML yields zero job listings.

    Many small agency/SaaS career pages render their openings client-side
    (React/Vue SPA, no JSON-LD, no static <li>/<a> job list) - the plain
    aiohttp fetch sees an almost-empty shell. This renders the page with a
    real browser and returns the post-JS HTML instead.

    The browser is launched once per run (not per page - launching Chromium
    per URL would be far too slow) and reused. If Playwright or its browser
    binaries aren't installed, launch() fails once, logs a single warning,
    and every call to render() after that returns None immediately - the
    rest of the crawl proceeds exactly as before, just without this fallback.
    """

    def __init__(self, timeout_ms: int = 12000, user_agent: str = ""):
        self.timeout_ms = timeout_ms
        self.user_agent = user_agent
        self._playwright = None
        self._browser = None
        self._disabled = False
        self._warned = False

    async def start(self) -> None:
        if self._disabled or self._browser is not None:
            return
        try:
            from playwright.async_api import async_playwright
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001
            self._disabled = True
            if not self._warned:
                self._warned = True
                logger.warning(
                    "Playwright unavailable (%s) - JS-rendered career pages "
                    "will be skipped. Run `playwright install chromium` to enable.",
                    exc,
                )

    async def render(self, url: str) -> Optional[str]:
        """Return post-JS HTML for a URL, or None if rendering isn't possible."""
        if self._disabled:
            return None
        if self._browser is None:
            await self.start()
        if self._disabled or self._browser is None:
            return None

        page = None
        try:
            page = await self._browser.new_page(user_agent=self.user_agent or None)
            await page.goto(url, timeout=self.timeout_ms, wait_until="networkidle")
            return await page.content()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Playwright render failed for %s: %s", url, exc)
            return None
        finally:
            if page is not None:
                await page.close()

    async def close(self) -> None:
        try:
            if self._browser is not None:
                await self._browser.close()
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:  # noqa: BLE001
            pass


def extract_phones(text: str) -> Set[str]:
    """Extract candidate Moroccan phone numbers from raw text."""
    found = set()
    for match in PHONE_REGEX.finditer(text):
        raw = match.group(0)
        digits = re.sub(r"[^\d+]", "", raw)
        if 9 <= len(digits.lstrip("+")) <= 13:
            # Canonical +212 form so "0522..." and "+212522..." dedupe.
            if digits.startswith("00212"):
                digits = "+" + digits[2:]
            elif digits.startswith("212"):
                digits = "+" + digits
            elif digits.startswith("0") and len(digits) == 10:
                digits = "+212" + digits[1:]
            found.add(digits)
    return found


def normalize_url(url: str, base: Optional[str] = None) -> str:
    """Resolve relative URLs against a base and strip fragments."""
    if base:
        url = urljoin(base, url)
    parsed = urlparse(url)
    return parsed._replace(fragment="").geturl()


def same_domain(url_a: str, url_b: str) -> bool:
    return urlparse(url_a).netloc.lower().lstrip("www.") == urlparse(url_b).netloc.lower().lstrip("www.")


PAGE_KEYWORDS = {
    "contact": ["contact", "contactez", "nous-contacter"],
    "about": ["about", "a-propos", "qui-sommes-nous", "about-us"],
    "careers": ["career", "carriere", "carrieres", "job", "emploi", "recrut", "recruitment"],
    "internship": ["stage", "internship", "pfe", "pfa", "alternance"],
}

# Common career/internship page paths worth trying directly even when not
# discovered via a crawled <a> link - catches sites with JS-rendered nav
# menus (React/Vue SPAs) where the static HTML crawl never sees the link,
# but the page itself still exists at a predictable path. Kept short
# deliberately: each guess consumes one slot of max_pages_per_site (default
# 12), and a 404 guess is cheap but still counts against that budget.
COMMON_CAREER_PATHS = [
    "/carrieres", "/careers", "/emploi", "/recrutement", "/stages", "/jobs",
]


def guess_career_urls(homepage_url: str) -> Set[str]:
    """Build absolute URLs for common career-page paths under a homepage's origin."""
    parsed = urlparse(homepage_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    return {urljoin(origin, path) for path in COMMON_CAREER_PATHS}


def classify_link(url: str, link_text: str = "") -> Optional[str]:
    """Classify a link as contact/about/careers/internship based on URL + anchor text."""
    haystack = f"{url} {link_text}".lower()
    for category, keywords in PAGE_KEYWORDS.items():
        if any(kw in haystack for kw in keywords):
            return category
    return None


class RobotsChecker:
    """Caches robots.txt parsers per domain and checks fetch permission.

    Fetches robots.txt via the shared aiohttp session instead of Python's
    built-in urllib.robotparser.RobotFileParser.read(). That method is a
    BLOCKING call (urllib.request.urlopen under the hood) with NO timeout
    of its own, so it used to be run in a thread executor wrapped in
    asyncio.wait_for() as a workaround. The problem: wait_for() timing out
    only makes *us* stop waiting - it does not, and cannot, kill the
    underlying blocking call, since Python threads aren't forcibly
    killable. If a site's TCP connection accepted but never responded
    (exactly what happened with hcltech.com in production), that thread
    just sat there blocked forever in the background. The script itself
    finished fine, but on exit Python tries to join every outstanding
    thread before the process can end, so the whole run appeared to hang
    for up to 300s after "Run summary" printed (see the
    "executor did not finish joining its threads" RuntimeWarning).

    Fetching over aiohttp instead means the same timeout that stops us
    waiting also actually cancels the in-flight request at the socket
    level - no orphaned thread, no shutdown hang.
    """

    def __init__(self, user_agent: str, session: aiohttp.ClientSession, timeout_seconds: float = 8.0):
        self.user_agent = user_agent
        self.session = session
        self.timeout_seconds = timeout_seconds
        self._cache: Dict[str, Optional[robotparser.RobotFileParser]] = {}
        self._locks: Dict[str, asyncio.Lock] = {}

    async def can_fetch(self, url: str) -> bool:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"

        if origin not in self._cache:
            lock = self._locks.setdefault(origin, asyncio.Lock())
            async with lock:
                # Re-check after acquiring the lock in case another
                # concurrent task already populated the cache while we waited.
                if origin not in self._cache:
                    self._cache[origin] = await self._fetch_robots(origin)

        rp = self._cache.get(origin)
        if rp is None:
            return True
        try:
            return rp.can_fetch(self.user_agent, url)
        except Exception:  # noqa: BLE001
            return True

    async def _fetch_robots(self, origin: str) -> Optional[robotparser.RobotFileParser]:
        robots_url = urljoin(origin, "/robots.txt")
        try:
            timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
            async with self.session.get(robots_url, timeout=timeout, ssl=False) as resp:
                if resp.status >= 400:
                    return None
                text = await resp.text(errors="replace")
        except asyncio.TimeoutError:
            logger.debug(
                "robots.txt fetch for %s timed out after %ss - defaulting to allow",
                origin, self.timeout_seconds,
            )
            return None
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not fetch robots.txt for %s: %s", origin, exc)
            return None

        rp = robotparser.RobotFileParser()
        rp.set_url(robots_url)
        try:
            rp.parse(text.splitlines())
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not parse robots.txt for %s: %s", origin, exc)
            return None
        return rp


class HostRateLimiter:
    """Simple async rate limiter that enforces a minimum delay per host."""

    def __init__(self, delay_seconds: float):
        self.delay_seconds = delay_seconds
        self._last_request: Dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def wait(self, url: str) -> None:
        host = urlparse(url).netloc
        async with self._lock:
            last = self._last_request.get(host, 0.0)
            now = time.time()
            elapsed = now - last
            wait_time = max(0.0, self.delay_seconds - elapsed)
            self._last_request[host] = now + wait_time
        if wait_time > 0:
            await asyncio.sleep(wait_time)


class CheckpointStore:
    """Persists progress to disk so a crawl can resume after interruption."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> dict:
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Failed to load checkpoint: %s", exc)
        return {"completed_urls": [], "companies": []}

    def save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(".tmp")
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        tmp_path.replace(self.path)
