import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from extractor import extract_from_html  # noqa: E402
from utils import guess_career_urls  # noqa: E402


def test_extract_jsonld_job_posting_titles():
    html = """
    <html><head>
    <script type="application/ld+json">
    {"@context":"https://schema.org","@type":"JobPosting",
     "title":"Stage PFE - Ingenieur DevOps",
     "datePosted":"2026-06-01"}
    </script>
    </head><body>Some careers page content.</body></html>
    """
    result = extract_from_html(html, "https://example.ma/carrieres")
    assert "Stage PFE - Ingenieur DevOps" in result.job_listings
    assert "Stage PFE - Ingenieur DevOps" in result.internship_listings


def test_extract_jsonld_handles_graph_and_list_forms():
    html = """
    <html><head>
    <script type="application/ld+json">
    {"@graph": [
        {"@type": "JobPosting", "title": "Comptable Senior"},
        {"@type": ["JobPosting"], "name": "Stage - Data Analyst"}
    ]}
    </script>
    </head><body></body></html>
    """
    result = extract_from_html(html, "https://example.ma/carrieres")
    assert "Comptable Senior" in result.job_listings
    assert "Stage - Data Analyst" in result.job_listings
    assert "Stage - Data Analyst" in result.internship_listings
    assert "Comptable Senior" not in result.internship_listings


def test_extract_jsonld_ignores_malformed_json():
    html = """
    <html><head>
    <script type="application/ld+json">{not valid json at all</script>
    </head><body>Contact us at info@example.ma</body></html>
    """
    result = extract_from_html(html, "https://example.ma/carrieres")
    assert result.job_listings == []
    assert "info@example.ma" in result.emails


def test_extract_link_based_job_titles_filters_nav_noise():
    html = """
    <html><body>
    <a href="/carrieres">Carrieres</a>
    <a href="/carrieres">Nos offres</a>
    <a href="/job/123">Stage PFE - Developpeur Backend</a>
    <a href="/job/124">Stages</a>
    </body></html>
    """
    result = extract_from_html(html, "https://example.ma/carrieres")
    assert "Stage PFE - Developpeur Backend" in result.job_listings
    assert "Carrieres" not in result.job_listings
    assert "Nos offres" not in result.job_listings
    assert "Stages" not in result.job_listings  # single word, filtered


def test_extract_text_based_job_titles_on_careers_page():
    # A common pattern: openings listed as plain headings/bullets with no
    # <a> wrapping them at all (no ATS, just static HTML).
    html = """
    <html><body>
    <h3>Stagiaire PFE - Developpeur Web</h3>
    <ul>
      <li>Stage PFA - Data Analyst</li>
      <li>Comptable Senior</li>
    </ul>
    </body></html>
    """
    result = extract_from_html(html, "https://example.ma/carrieres", page_category="careers")
    assert "Stagiaire PFE - Developpeur Web" in result.job_listings
    assert "Stage PFA - Data Analyst" in result.job_listings
    assert "Stagiaire PFE - Developpeur Web" in result.internship_listings
    assert "Stage PFA - Data Analyst" in result.internship_listings


def test_extract_text_based_job_titles_not_run_on_non_careers_pages():
    # The same heading text on a generic page (page_category not set)
    # should NOT trigger the plain-text scan - too noisy/false-positive
    # prone outside a page we already know is careers-related.
    html = "<html><body><h3>Stage PFE - Developpeur Web</h3></body></html>"
    result = extract_from_html(html, "https://example.ma/blog/some-post")
    assert result.job_listings == []


def test_extract_text_based_job_titles_avoids_double_counting_linked_headings():
    # A heading wrapped in <a> should be caught once (by the link-based
    # extractor), not duplicated by the text-based scan.
    html = """
    <html><body>
    <h3><a href="/job/1">Stage PFE - Developpeur Web</a></h3>
    </body></html>
    """
    result = extract_from_html(html, "https://example.ma/carrieres", page_category="careers")
    assert result.job_listings.count("Stage PFE - Developpeur Web") == 1


def test_guess_career_urls_builds_absolute_urls_under_origin():
    urls = guess_career_urls("https://example.ma/some/deep/page")
    assert "https://example.ma/carrieres" in urls
    assert "https://example.ma/recrutement" in urls
    assert all(u.startswith("https://example.ma/") for u in urls)
