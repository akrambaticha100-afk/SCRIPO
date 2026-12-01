"""
tests/test_upgrades.py
======================
Covers the v2 upgrade: Google Maps discovery, SerpAPI disk cache,
homepage normalization, phone canonicalization, lead score, and the
HTML/Excel outputs. All offline.
"""

import pytest
import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from openpyxl import load_workbook

import search as search_module
from company import Company
from config import ScraperConfig
from email_validator import clean_email_set
from export import export_to_excel
from extractor import clean_name_hint, decode_cfemail, extract_from_html
from master_list import MasterListStore
from report import render_report
from search import SearchEngine, build_queries, homepage_of, site_key
from utils import extract_phones

MAPS_BODY = {
    "local_results": [
        {"title": "Acme Software", "website": "https://www.acme.ma/fr/accueil", "phone": "05 22-36-10-60",
         "address": "Bd Zerktouni, Casablanca", "rating": 4.6, "reviews": 31, "type": "Software company"},
        {"title": "No Site SARL", "phone": "0600000000"},
        {"title": "FB Only", "website": "https://facebook.com/fbonly"},
    ]
}


@pytest.fixture
def cfg(tmp_path):
    c = ScraperConfig()
    c.serpapi_key = "fake-test-key"
    c.serp_cache_file = tmp_path / "serp_cache.json"
    c.output_dir = tmp_path
    return c


async def _serve(handler):
    app = web.Application()
    app.router.add_get("/search.json", handler)
    server = TestServer(app)
    await server.start_server()
    return server


def test_extract_phones_canonicalizes_to_plus212():
    assert extract_phones("0522 36 10 60") == {"+212522361060"}
    assert extract_phones("+212 5 22 36 10 60") == {"+212522361060"}
    assert extract_phones("05 22-36-10-60 / +212522361060") == {"+212522361060"}


def test_homepage_and_site_key():
    assert homepage_of("https://www.acme.ma/fr/services?x=1") == "https://www.acme.ma/"
    assert site_key("https://www.acme.ma/x") == site_key("https://acme.ma/") == "acme.ma"


def test_build_queries_puts_maps_first_only_with_key(cfg):
    queries = build_queries(cfg)
    assert queries[0].kind == "maps"
    assert {q.kind for q in queries} == {"maps", "web"}
    cfg.serpapi_key = None
    assert all(q.kind == "web" for q in build_queries(cfg))


@pytest.mark.asyncio
async def test_maps_search_parses_businesses_and_uses_city_coords(cfg, monkeypatch):
    seen_params = {}

    async def handler(request):
        seen_params.update(request.query)
        return web.json_response(MAPS_BODY)

    server = await _serve(handler)
    monkeypatch.setattr(search_module, "SERPAPI_ENDPOINT", f"http://{server.host}:{server.port}/search.json")
    try:
        async with aiohttp.ClientSession() as session:
            results = await SearchEngine(session, cfg).search_serpapi_maps("IT company Casablanca", "Casablanca")
    finally:
        await server.close()

    assert seen_params["engine"] == "google_maps"
    assert seen_params["ll"].startswith("@33.5731,-7.5898")
    assert [r.title for r in results] == ["Acme Software"]  # no-website and facebook dropped
    r = results[0]
    assert (r.source, r.rating, r.reviews, r.phone) == ("maps", 4.6, 31, "05 22-36-10-60")


@pytest.mark.asyncio
async def test_serp_cache_serves_repeat_queries_without_network(cfg, monkeypatch):
    calls = {"n": 0}

    async def handler(request):
        calls["n"] += 1
        return web.json_response({"organic_results": [{"title": "Acme", "link": "https://acme.ma"}]})

    server = await _serve(handler)
    monkeypatch.setattr(search_module, "SERPAPI_ENDPOINT", f"http://{server.host}:{server.port}/search.json")
    try:
        async with aiohttp.ClientSession() as session:
            first = await SearchEngine(session, cfg).search_serpapi("acme rabat")
            # A brand-new engine (= a new run) must read the cache from disk.
            second = await SearchEngine(session, cfg).search_serpapi("acme rabat")
    finally:
        await server.close()

    assert calls["n"] == 1
    assert [r.url for r in first] == [r.url for r in second] == ["https://acme.ma"]
    assert "fake-test-key" not in cfg.serp_cache_file.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_serp_errors_are_not_cached(cfg, monkeypatch):
    async def handler(request):
        return web.json_response({"error": "Run out of searches."}, status=429)

    server = await _serve(handler)
    monkeypatch.setattr(search_module, "SERPAPI_ENDPOINT", f"http://{server.host}:{server.port}/search.json")
    try:
        async with aiohttp.ClientSession() as session:
            assert await SearchEngine(session, cfg).search_serpapi("x") == []
    finally:
        await server.close()
    assert not cfg.serp_cache_file.exists()


def _lead(**kw) -> Company:
    c = Company(name=kw.pop("name", "Acme"), website="https://acme.ma/")
    for k, v in kw.items():
        setattr(c, k, v)
    c.finalize_score()
    return c


def test_lead_score_ranks_reachable_internship_leads_highest():
    hot = _lead(internship_listings=["Stage PFE Dev"], job_listings=["Stage PFE Dev"],
                emails={"rh@acme.ma"}, phones={"+212522361060"}, careers_url="https://acme.ma/carrieres")
    unreachable = _lead(internship_keywords={"stage"})
    empty = _lead()
    assert hot.lead_score > unreachable.lead_score > empty.lead_score == 0
    assert 0 <= hot.lead_score <= 100


def test_lead_score_penalizes_dead_sites():
    alive = _lead(emails={"contact@acme.ma"}, phones={"+212522361060"})
    dead = _lead(emails={"contact@acme.ma"}, phones={"+212522361060"}, status="dead")
    assert dead.lead_score < alive.lead_score


def test_report_escapes_script_breakout_in_scraped_text():
    evil = _lead(name="</script><script>alert(1)</script>")
    html = render_report([evil])
    assert "</script><script>alert(1)" not in html
    assert html.count("</script>") == 2  # just the data block and the app script


def test_excel_has_leads_openings_summary_sheets(cfg):
    c = _lead(job_listings=["Stage PFE Dev", "Dev Senior"], internship_listings=["Stage PFE Dev"],
              emails={"rh@acme.ma"})
    path = export_to_excel([c], cfg)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Leads", "Openings", "Summary"]
    leads = wb["Leads"]
    assert leads["A1"].value == "Lead Score"
    email_col = [cell.value for cell in leads[1]].index("Email") + 1
    assert leads.cell(row=2, column=email_col).hyperlink.target == "mailto:rh@acme.ma"
    assert wb["Openings"].max_row == 3  # header + 2 positions


def test_excel_handles_empty_company_list(cfg):
    assert export_to_excel([], cfg).exists()


def test_cloudflare_cfemail_and_obfuscated_email_decoding():
    plain = "recrutement@acme.ma"
    key = 0x42
    cf_hex = f"{key:02x}" + "".join(f"{ord(ch) ^ key:02x}" for ch in plain)
    assert decode_cfemail(cf_hex) == plain

    html = f"""
    <html><body>
      <a class="__cf_email__" data-cfemail="{cf_hex}">[email&#160;protected]</a>
      <p>Or write to rh [at] acme [dot] ma</p>
    </body></html>
    """
    res = extract_from_html(html, "https://acme.ma/contact")
    assert {"recrutement@acme.ma", "rh@acme.ma"} <= res.emails


def test_tech_detection_avoids_whatsapp_french_vue_and_javascript_false_positives():
    html = """
    <html><body>
      <p>De notre point de vue, contactez-nous sur WhatsApp ou acme.net !</p>
      <p>Stack: JavaScript, Vue.js, Python, ASP.NET, PostgreSQL.</p>
    </body></html>
    """
    res = extract_from_html(html, "https://acme.ma/")
    assert "sap" not in res.technologies
    assert "java" not in res.technologies
    assert {"javascript", "vue.js", "python", ".net", "postgresql"} <= res.technologies


def test_recrutement_role_is_not_misclassified_as_internship_listing():
    html = """
    <html><body>
      <a href="/jobs/1">Chargé de recrutement Senior</a>
      <a href="/jobs/2">Stage PFE - Ingénieur Cloud</a>
    </body></html>
    """
    res = extract_from_html(html, "https://acme.ma/carrieres", page_category="careers")
    assert "Chargé de recrutement Senior" in res.job_listings
    assert "Chargé de recrutement Senior" not in res.internship_listings
    assert "Stage PFE - Ingénieur Cloud" in res.internship_listings


def test_email_validator_blocks_sentry_subdomains_and_js_assets():
    cleaned = clean_email_set([
        "key@o450.ingest.sentry.io",
        "bundle@2.1.0.min.js",
        "pkg@1.4.2",
        "stages@acme.ma",
    ])
    assert cleaned == {"stages@acme.ma"}


def test_master_list_merges_www_and_apex_variants_and_recomputes_score():
    existing = Company(name="Acme", website="https://acme.ma")
    existing.finalize_score()
    master = {"https://acme.ma": existing}

    fresh = Company(name="Acme Maroc", website="https://www.acme.ma/")
    fresh.emails = {"rh@acme.ma"}
    fresh.internship_listings = ["Stage PFE Dev"]
    fresh.job_listings = ["Stage PFE Dev"]
    fresh.finalize_score()

    MasterListStore.merge_run_results(master, [fresh])
    assert len(master) == 1
    merged = master["https://acme.ma"]
    assert "rh@acme.ma" in merged.emails
    assert merged.lead_score >= 45


def test_hyphenated_brand_name_and_hint_cleaning():
    html = "<html><head><title>E-Solution - Digital Transformation Morocco</title></head><body></body></html>"
    res = extract_from_html(html, "https://www.e-solution.com/")
    assert res.company_name == "E-Solution"
    assert clean_name_hint("E", "https://www.e-solution.com/") == "E Solution"
    assert clean_name_hint("Digihans | Agence digital Mohammedia", "http://digihans.agency/") == "Digihans"


def test_commercial_offre_and_cta_links_are_not_job_openings():
    homepage_html = """
    <html><body>
      <a href="/tarifs">Voir l'offre site vitrine</a>
      <a href="/contact">Demander une offre</a>
      <a href="/blog">Développeur freelance Maroc</a>
      <a href="/carrieres/stage-pfe-ia">Stage PFE - Ingénieur IA</a>
    </body></html>
    """
    res = extract_from_html(homepage_html, "https://acme.ma/")
    assert res.job_listings == ["Stage PFE - Ingénieur IA"]

    careers_html = """
    <html><body>
      <h3>0 Offre</h3>
      <a href="/jobs">Voir les postes</a>
      <h3>Développeur Full Stack (H/F)</h3>
    </body></html>
    """
    res2 = extract_from_html(careers_html, "https://acme.ma/carrieres", page_category="careers")
    assert res2.job_listings == ["Développeur Full Stack (H/F)"]


