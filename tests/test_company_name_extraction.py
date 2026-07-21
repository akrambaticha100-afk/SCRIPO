import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from extractor import extract_from_html  # noqa: E402


def test_prefers_jsonld_organization_name_over_title():
    html = """
    <html><head>
    <title>Best Cybersecurity Services in Rabat | Some Random Title</title>
    <script type="application/ld+json">
    {"@context":"https://schema.org","@type":"Organization","name":"Two7Square"}
    </script>
    </head><body></body></html>
    """
    result = extract_from_html(html, "https://two7square.com/services/cybersecurity")
    assert result.company_name == "Two7Square"


def test_prefers_og_site_name_when_no_jsonld_org():
    html = """
    <html><head>
    <title>Accueil - Some SEO Filler Text</title>
    <meta property="og:site_name" content="NOMATIS" />
    </head><body></body></html>
    """
    result = extract_from_html(html, "https://nomatis.com/")
    assert result.company_name == "NOMATIS"


def test_domain_matched_title_segment_real_regression_cases():
    # These are real <title> values observed in production output where the
    # raw title was previously used verbatim as the company name.
    cases = [
        ("Agence de Développement Logiciel Rabat - Maroc - INOVAT",
         "https://inovat.ma/fr/services/software-development", "INOVAT"),
        ("Best Cybersecurity Services in Rabat | Two7Square",
         "https://two7square.com/services/cybersecurity/in/ratt", "Two7Square"),
        ("Software Development Agency in Rabat | Willowcy",
         "https://www.willowcy.com/locations/rabat", "Willowcy"),
        ("Zenithsoft - Ingénierie Informatique | Rabat, Maroc",
         "https://zenithsoft.ma/", "Zenithsoft"),
        ("Cybersecurity in Rabat - RMG Solutions",
         "https://rmgsolutions.ma/en/solutions/cybersecurite-rabat", "RMG Solutions"),
        ("Accueil - NOMATIS",
         "https://nomatis.com/", "NOMATIS"),
        ("Digitis Consulting \u2013 Cabinet de conseil IT au Maroc",
         "https://www.digitis.ma/", "Digitis Consulting"),
        ("HCLTech Morocco: Supercharging Progress | AI, Engineering and Cloud",
         "https://www.hcltech.com/geo-presence/morocco", "HCLTech Morocco"),
    ]
    for title, url, expected in cases:
        html = f"<html><head><title>{title}</title></head><body></body></html>"
        result = extract_from_html(html, url)
        assert result.company_name == expected, f"{title!r} -> {result.company_name!r}, expected {expected!r}"


def test_falls_back_to_domain_when_title_is_purely_generic():
    # No separator, no domain match, and the title is a generic descriptor
    # phrase rather than a brand name at all - domain-derived name is a
    # better guess than "Informaticien sur RABAT".
    html = "<html><head><title>Informaticien sur RABAT</title></head><body></body></html>"
    result = extract_from_html(html, "https://www.itrabat.ma/")
    assert result.company_name == "Itrabat"


def test_rejects_wordpress_placeholder_site_name():
    # A barely-configured WordPress install leaking its default
    # "My Site 1" theme name into og:site_name is worse than just
    # falling back to a domain-derived guess.
    html = """
    <html><head>
    <title>Informaticien sur RABAT</title>
    <meta property="og:site_name" content="My Site 1" />
    </head><body></body></html>
    """
    result = extract_from_html(html, "https://www.itrabat.ma/")
    assert result.company_name == "Itrabat"


def test_cleans_tagline_stuck_onto_jsonld_org_name():
    # Structured data isn't automatically clean - a JSON-LD Organization
    # name can itself be SEO-stuffed with a tagline.
    html = """
    <html><head>
    <title>Modcod | Keeping you Securely Connected</title>
    <script type="application/ld+json">
    {"@type":"Organization","name":"Modcod | Keeping you Securely Connected"}
    </script>
    </head><body></body></html>
    """
    result = extract_from_html(html, "https://www.modcod.ma/")
    assert result.company_name == "Modcod"


def test_cleans_stuffed_og_site_name_matching_full_title():
    # Some large corporate sites set og:site_name to the entire page
    # title rather than a real short site name - still needs cleaning.
    title = "HCLTech Morocco: Supercharging Progress | AI, Engineering and Cloud"
    html = f"""
    <html><head>
    <title>{title}</title>
    <meta property="og:site_name" content="{title}" />
    </head><body></body></html>
    """
    result = extract_from_html(html, "https://www.hcltech.com/geo-presence/morocco")
    assert result.company_name == "HCLTech Morocco"


def test_raw_title_still_populated_separately_from_company_name():
    html = "<html><head><title>Accueil - NOMATIS</title></head><body></body></html>"
    result = extract_from_html(html, "https://nomatis.com/")
    assert result.title == "Accueil - NOMATIS"
    assert result.company_name == "NOMATIS"
