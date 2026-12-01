"""
tests/test_search_serpapi.py
=============================
Unit tests for SearchEngine.search_serpapi() and the new
_unwrap_bing_redirect() helper. All HTTP calls are mocked - no real
network access or API key required to run these.
"""

import base64

import pytest
import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

import search as search_module
from config import ScraperConfig
from search import SearchEngine, _unwrap_bing_redirect, _looks_like_company_site, _looks_like_listicle_title


FAKE_SERPAPI_SUCCESS_BODY = {
    "organic_results": [
        {
            "title": "TechCorp Maroc - Software Development",
            "link": "https://techcorp-maroc.ma",
            "snippet": "Leading software company in Rabat.",
        },
        {
            "title": "Top 20 Companies in Morocco 2026",
            "link": "https://someblog.com/top-20-companies",
            "snippet": "A listicle that should be filtered out.",
        },
        {
            "title": "Clutch - IT Services Morocco",
            "link": "https://clutch.co/mena/morocco/it-services",
            "snippet": "A directory site that should be filtered out.",
        },
    ]
}


@pytest.fixture
def cfg():
    c = ScraperConfig()
    c.serpapi_key = "fake-test-key"
    c.serpapi_monthly_query_budget = 250
    c.max_results_per_query = 10
    c.serp_cache_days = 0  # never read/write the real output/serp_cache.json
    return c


async def _make_session_with_handler(handler):
    app = web.Application()
    app.router.add_get("/search.json", handler)
    server = TestServer(app)
    await server.start_server()
    session = aiohttp.ClientSession()
    return server, session


@pytest.mark.asyncio
async def test_search_serpapi_filters_listicles_and_directories(cfg, monkeypatch):
    async def handler(request):
        return web.json_response(FAKE_SERPAPI_SUCCESS_BODY)

    server, session = await _make_session_with_handler(handler)
    try:
        engine = SearchEngine(session, cfg)
        monkeypatch.setattr(
            search_module, "SERPAPI_ENDPOINT",
            f"http://{server.host}:{server.port}/search.json",
        )

        results = await engine.search_serpapi('"Software Development" Rabat Maroc')

        assert len(results) == 1
        assert results[0].url == "https://techcorp-maroc.ma"
        assert results[0].title == "TechCorp Maroc - Software Development"
    finally:
        await session.close()
        await server.close()


@pytest.mark.asyncio
async def test_search_serpapi_returns_empty_without_key(cfg):
    cfg.serpapi_key = None
    async with aiohttp.ClientSession() as session:
        engine = SearchEngine(session, cfg)
        results = await engine.search_serpapi("some query")
        assert results == []


@pytest.mark.asyncio
async def test_search_serpapi_handles_error_status(cfg, monkeypatch):
    async def handler(request):
        return web.json_response({"error": "Invalid API key"}, status=401)

    server, session = await _make_session_with_handler(handler)
    try:
        engine = SearchEngine(session, cfg)
        monkeypatch.setattr(
            search_module, "SERPAPI_ENDPOINT",
            f"http://{server.host}:{server.port}/search.json",
        )
        results = await engine.search_serpapi("some query")
        assert results == []
    finally:
        await session.close()
        await server.close()


@pytest.mark.asyncio
async def test_search_serpapi_logs_warning_past_budget(cfg, monkeypatch, caplog):
    cfg.serpapi_monthly_query_budget = 1

    async def handler(request):
        return web.json_response({"organic_results": []})

    server, session = await _make_session_with_handler(handler)
    try:
        engine = SearchEngine(session, cfg)
        monkeypatch.setattr(
            search_module, "SERPAPI_ENDPOINT",
            f"http://{server.host}:{server.port}/search.json",
        )
        await engine.search_serpapi("query 1")
        with caplog.at_level("WARNING"):
            await engine.search_serpapi("query 2")
        assert any("exceeds configured budget" in rec.message for rec in caplog.records)
    finally:
        await session.close()
        await server.close()


def test_unwrap_bing_redirect_decodes_base64_target():
    real_url = "https://example-company.ma/contact"
    encoded = "a1" + base64.urlsafe_b64encode(real_url.encode()).decode().rstrip("=")
    wrapped = f"https://www.bing.com/ck/a?ld=abc123&u={encoded}&p=1"
    assert _unwrap_bing_redirect(wrapped) == real_url


def test_unwrap_bing_redirect_passthrough_for_non_bing_links():
    plain = "https://example-company.ma/contact"
    assert _unwrap_bing_redirect(plain) == plain


def test_looks_like_company_site_blocks_directories():
    assert not _looks_like_company_site("https://clutch.co/mena/morocco/it-services")
    assert not _looks_like_company_site("https://www.linkedin.com/company/example")
    assert _looks_like_company_site("https://example-company.ma")


def test_looks_like_company_site_blocks_country_tld_variants_via_keywords():
    # glassdoor.com is in BLOCKED_DOMAINS but glassdoor.co.in is not an
    # exact substring match - must be caught via BLOCKED_DOMAIN_KEYWORDS
    # instead, or country-specific TLD variants slip through.
    assert not _looks_like_company_site(
        "https://www.glassdoor.co.in/Explore/top-software-development-companies-rabat_II.4"
    )
    assert not _looks_like_company_site("https://indeed.co.ma/some-listing")


def test_looks_like_company_site_blocks_observed_directory_leaks():
    # Regression cases: these all leaked through into a real export before
    # BLOCKED_DOMAINS / BLOCKED_DOMAIN_KEYWORDS were expanded to cover them.
    leaked_urls = [
        "https://intently.co/suppliers/Morocco/Rabat/Cybersecurity+Services",
        "https://www.pages-maroc.com/telecommunications,systemes,et,materiel-RABAT.html",
        "https://www.telecontact.ma/liens/cloud-computing/rabat.php",
        "https://local.infobel.ma/299/services_de_telecommunications-rabat/index_1.htm",
        "https://aeroleads.com/list/top-telecommunications-companies-in-rabat",
        "https://www.semfirms.com/ma/rabat/it-services-firms",
        "https://www.expat.com/fr/entreprises/afrique/maroc/rabat/15_communications/",
        "https://www.cybo.com/MA/rabat/telecommunications/",
        "https://www.kerix.net/fr/annuaire-entreprise/cloud-computing.html",
        "https://www.marocannuaire.org/Annuaire/Details_infos.php",
        "https://www.yellowpages.ma/places/telecommunications_service_provider/Rabat-Maroc",
        "https://www.annuaire-gratuit.ma/informatique/atos-it-services-s-a-r-l-s27022.html",
    ]
    for url in leaked_urls:
        assert not _looks_like_company_site(url), f"should be blocked: {url}"


def test_looks_like_company_site_keeps_real_companies():
    real_urls = [
        "https://inovat.ma/en/services/software-development",
        "https://crystalit.ma/",
        "https://www.willowcy.com/locations/rabat",
        "https://modcod.ma/",
    ]
    for url in real_urls:
        assert _looks_like_company_site(url), f"should NOT be blocked: {url}"


def test_looks_like_listicle_title_catches_observed_leaks():
    leaked_titles = [
        "21 Cybersecurity Companies in Rabat - Available Right Now",
        "Top Telecommunications Companies In Rabat - AeroLeads",
        "Top IT Services & Consulting Firms in Rabat, Morocco",
        "Services De Telecommunications à Rabat, MA",
        "Cloud computing Maroc | Kerix, l'annuaire professionnel du Maroc",
        "Telecommunications in Rabat, Rabat-Salé-Zemmour-Zaer - Cybo",
        "Entreprises de télécommunications à Rabat - Expat.com",
    ]
    for title in leaked_titles:
        assert _looks_like_listicle_title(title), f"should be flagged as listicle: {title}"
