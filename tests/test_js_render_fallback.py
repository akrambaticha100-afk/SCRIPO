"""
Tests for the JS-rendered career page fallback (utils.PlaywrightRenderer +
its integration in crawler.SiteCrawler.crawl()).

All mocked/offline - no real browser is launched.
"""
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from company import Company  # noqa: E402
from config import ScraperConfig  # noqa: E402
from crawler import SiteCrawler  # noqa: E402
from logger import RunStats  # noqa: E402
from utils import PlaywrightRenderer  # noqa: E402

STATIC_EMPTY_CAREERS_HTML = """
<html><body>
<div id="root"></div>
<script src="/app.js"></script>
</body></html>
"""

RENDERED_CAREERS_HTML = """
<html><body>
<div id="root">
<h3>Stage PFE - Developpeur Frontend</h3>
</div>
</body></html>
"""


class _FakeCrawlerHarness:
    """Minimal SiteCrawler stand-in wiring: patches _fetch to return fixed
    HTML per URL, and _discover_links to return no further links, so crawl()
    exercises exactly one page without needing a real network/session."""


def _make_crawler(renderer):
    cfg = ScraperConfig()
    cfg.max_pages_per_site = 1
    cfg.max_crawl_depth = 0
    stats = RunStats()
    crawler = SiteCrawler(
        session=MagicMock(), cfg=cfg, robots=MagicMock(), rate_limiter=MagicMock(),
        stats=stats, renderer=renderer,
    )
    return crawler, stats


@pytest.mark.asyncio
async def test_renderer_used_when_static_careers_page_has_no_listings():
    # crawl() always tags its entry URL "home" - to exercise the "careers"
    # category branch, seed a homepage that links to a separate careers URL.
    careers_url = "https://example.ma/carrieres"
    renderer = PlaywrightRenderer()
    renderer.render = AsyncMock(return_value=RENDERED_CAREERS_HTML)

    cfg = ScraperConfig()
    cfg.max_pages_per_site = 5
    cfg.max_crawl_depth = 1
    stats = RunStats()
    crawler = SiteCrawler(
        session=MagicMock(), cfg=cfg, robots=MagicMock(), rate_limiter=MagicMock(),
        stats=stats, renderer=renderer,
    )

    async def fetch_side_effect(url):
        if url == careers_url:
            return STATIC_EMPTY_CAREERS_HTML
        return "<html><body>Home page.</body></html>"

    crawler._fetch = AsyncMock(side_effect=fetch_side_effect)
    crawler._discover_links = MagicMock(return_value=[(careers_url, "careers")])

    with patch("crawler.guess_career_urls", return_value=[]):
        company = await crawler.crawl("https://example.ma/", name_hint="Example")

    renderer.render.assert_awaited_once_with(careers_url)
    assert stats.js_renders == 1
    assert "Stage PFE - Developpeur Frontend" in company.job_listings


@pytest.mark.asyncio
async def test_renderer_not_called_when_static_html_already_has_listings():
    html_with_listing = "<html><body><h3>Stage PFE - Data Analyst</h3></body></html>"
    renderer = PlaywrightRenderer()
    renderer.render = AsyncMock(return_value=RENDERED_CAREERS_HTML)

    crawler, stats = _make_crawler(renderer)
    crawler._fetch = AsyncMock(return_value=html_with_listing)
    crawler._discover_links = MagicMock(return_value=[])

    with patch("crawler.guess_career_urls", return_value=[]):
        await crawler.crawl("https://example.ma/carrieres", name_hint="Example")

    renderer.render.assert_not_awaited()
    assert stats.js_renders == 0


@pytest.mark.asyncio
async def test_renderer_not_called_on_non_careers_pages():
    renderer = PlaywrightRenderer()
    renderer.render = AsyncMock(return_value=RENDERED_CAREERS_HTML)

    crawler, stats = _make_crawler(renderer)
    crawler._fetch = AsyncMock(return_value="<html><body>About us.</body></html>")
    crawler._discover_links = MagicMock(return_value=[])

    # homepage/"home" category, not careers/internship
    await crawler.crawl("https://example.ma/", name_hint="Example")

    renderer.render.assert_not_awaited()
    assert stats.js_renders == 0


@pytest.mark.asyncio
async def test_no_renderer_configured_behaves_like_before():
    crawler, stats = _make_crawler(renderer=None)
    crawler._fetch = AsyncMock(return_value=STATIC_EMPTY_CAREERS_HTML)
    crawler._discover_links = MagicMock(return_value=[])

    company = await crawler.crawl("https://example.ma/carrieres", name_hint="Example")

    assert stats.js_renders == 0
    assert company.job_listings == []


@pytest.mark.asyncio
async def test_render_falls_back_gracefully_when_playwright_missing():
    renderer = PlaywrightRenderer()

    with patch("builtins.__import__", side_effect=ImportError("no module named playwright")):
        result = await renderer.render("https://example.ma/carrieres")

    assert result is None
    assert renderer._disabled is True

    # Subsequent calls short-circuit without trying to import again.
    result2 = await renderer.render("https://example.ma/carrieres")
    assert result2 is None
