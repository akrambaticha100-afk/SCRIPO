"""
extractor.py
============
Given a page's HTML, extracts every piece of publicly available business
information relevant to the spec: emails, phone numbers, social links,
technologies mentioned, internship-related keywords, and structured job
listings (JSON-LD JobPosting schema + anchor-text-based job titles).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import List, Set
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from company import INTERNSHIP_KEYWORDS, TECH_KEYWORDS
from email_validator import clean_email_set, extract_emails
from utils import extract_phones


@dataclass
class ExtractionResult:
    emails: Set[str] = field(default_factory=set)
    phones: Set[str] = field(default_factory=set)
    technologies: Set[str] = field(default_factory=set)
    internship_keywords: Set[str] = field(default_factory=set)
    linkedin: str = ""
    title: str = ""
    # Best-guess clean company name (JSON-LD Organization name /
    # og:site_name / domain-matched title segment) - see
    # _extract_company_name(). Prefer this over `title` (the raw <title>
    # tag) when populating Company.name.
    company_name: str = ""
    # Individual job/internship posting titles found on this page, from
    # JSON-LD JobPosting structured data and/or anchor-link text that
    # looks like an actual job title (not just page-level keyword hits).
    job_listings: List[str] = field(default_factory=list)
    internship_listings: List[str] = field(default_factory=list)


SOCIAL_PATTERNS = {
    "linkedin": re.compile(r"linkedin\.com/company/[^\s\"'<>]+", re.I),
}

# Anchor text under a careers page that looks like an actual job/internship
# posting title, not generic nav ("Careers", "About Us", etc.). Requires
# either an internship keyword or a recognizable job-posting marker word.
JOB_TITLE_MARKERS = INTERNSHIP_KEYWORDS + [
    "poste", "offre", "recrute", "développeur", "developer", "ingénieur",
    "ingenieur", "technicien", "consultant", "analyste", "chef de projet",
]

# Generic nav/footer link text that should NOT be treated as a job title
# even if it happens to contain a marker word (e.g. a nav link literally
# titled "Nos offres" pointing at the careers page itself).
JOB_TITLE_NAV_NOISE = {
    "carrieres", "carrières", "careers", "recrutement", "nos offres",
    "offres d'emploi", "offres de stage", "voir toutes les offres",
    "voir plus", "en savoir plus", "postuler", "candidature spontanée",
    "espace recrutement", "rejoignez-nous", "nous rejoindre",
}


# --- Company name extraction -----------------------------------------------
# Raw <title> tags are frequently SEO-stuffed ("Best Cybersecurity Services
# in Rabat | Two7Square", "Accueil - NOMATIS", "Informaticien sur RABAT")
# and make a poor company name on their own. This pipeline tries, in order
# of confidence: JSON-LD Organization/LocalBusiness structured data,
# og:site_name, then a domain-matched segment of the <title>, before
# falling back to a domain-derived name.

_ORG_TYPES = {"organization", "localbusiness", "corporation", "ngo", "ondemand"}

# Whole-title phrases that are themselves generic descriptors, not a
# brand name at all - if no segment matched the domain and the raw title
# looks like one of these, prefer the domain-derived fallback instead.
_GENERIC_TITLE_MARKERS = [
    "informaticien", "meilleur", "best ", "top ", "expert en", "specialiste",
    "spécialiste", "agence de", "agence digitale", "cabinet de", "bienvenue",
    "welcome", "accueil", "contactez-nous", "nos services",
]

# CMS/theme default placeholder names that sometimes leak into
# og:site_name or JSON-LD Organization.name on freshly-installed or
# barely-configured sites (WordPress default installs are the classic
# case: "My Site", "My Site 1"). These are worse than a domain-derived
# guess, so reject them outright rather than trusting the "structured
# data" source just because it's structured.
_PLACEHOLDER_NAME_PATTERNS = [
    re.compile(r"^my site\s*\d*$", re.I),
    re.compile(r"^(untitled|default site|sample site|new website|home)$", re.I),
    re.compile(r"^just another wordpress site$", re.I),
]


def _is_placeholder_name(name: str) -> bool:
    stripped = name.strip()
    return any(p.match(stripped) for p in _PLACEHOLDER_NAME_PATTERNS)


def _normalize_for_match(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _extract_org_name_jsonld(soup: BeautifulSoup) -> str:
    found = ""

    def _collect(obj):
        nonlocal found
        if found or isinstance(obj, str):
            return
        if isinstance(obj, dict):
            obj_type = obj.get("@type", "")
            type_names = obj_type if isinstance(obj_type, list) else [obj_type]
            if any(str(t).lower() in _ORG_TYPES for t in type_names):
                name = obj.get("name")
                if name and isinstance(name, str) and name.strip():
                    found = name.strip()
                    return
            for value in obj.values():
                _collect(value)
        elif isinstance(obj, list):
            for item in obj:
                _collect(item)

    for script in soup.find_all("script", type="application/ld+json"):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        _collect(data)
        if found:
            break

    return found[:120]


def _extract_og_site_name(soup: BeautifulSoup) -> str:
    tag = soup.find("meta", attrs={"property": "og:site_name"}) or soup.find(
        "meta", attrs={"name": "og:site_name"}
    )
    if tag and tag.get("content"):
        return tag["content"].strip()[:120]
    return ""


def _best_segment(text: str, domain_label: str) -> str:
    """Split text on common title separators and return the segment that
    best matches the site's domain (brand names usually show up in both).
    Falls back to the first segment if nothing matches the domain, unless
    that segment itself looks like a generic descriptor phrase."""
    segments = [s.strip() for s in re.split(r"\s*[|\-–—:]\s*", text) if s.strip()]
    if not segments:
        return ""

    domain_norm = _normalize_for_match(domain_label)
    if len(domain_norm) >= 3:
        for seg in segments:
            if domain_norm in _normalize_for_match(seg):
                return seg[:120]

    first = segments[0]
    if any(marker in first.lower() for marker in _GENERIC_TITLE_MARKERS):
        return ""  # whole text looks like a generic descriptor, not a brand
    return first[:120]


def _clean_name_candidate(candidate: str, domain_label: str) -> str:
    """Reject placeholder junk outright; run anything long or separator-
    laden (a tagline stuck onto an otherwise-good name, e.g. "Modcod |
    Keeping you Securely Connected") through the same segment-matching
    used for raw <title> tags. Trusted sources (JSON-LD Organization,
    og:site_name) still need this - they aren't immune to SEO-stuffing
    or leaking a full page title into a "site name" field."""
    candidate = candidate.strip()
    if not candidate or _is_placeholder_name(candidate):
        return ""
    if len(candidate) <= 40 and not re.search(r"[|\-–—:]", candidate):
        return candidate
    segment = _best_segment(candidate, domain_label)
    if segment and not _is_placeholder_name(segment):
        return segment
    return "" if len(candidate) > 40 else candidate


def _extract_company_name(soup: BeautifulSoup, url: str, raw_title: str) -> str:
    domain = urlparse(url).netloc.lower()
    domain = re.sub(r"^www\.", "", domain)
    domain_label = domain.split(".")[0] if domain else ""

    for raw_candidate in (_extract_org_name_jsonld(soup), _extract_og_site_name(soup)):
        if not raw_candidate:
            continue
        cleaned = _clean_name_candidate(raw_candidate, domain_label)
        if cleaned:
            return cleaned

    title_segment = _best_segment(raw_title, domain_label)
    if title_segment and not _is_placeholder_name(title_segment):
        return title_segment

    if domain_label:
        return re.sub(r"[-_]+", " ", domain_label).title()
    return raw_title[:120]


def _find_social_links(soup: BeautifulSoup) -> dict:
    found = {"linkedin": ""}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        for key, pattern in SOCIAL_PATTERNS.items():
            if not found[key] and pattern.search(href):
                found[key] = href.split("?")[0]
    return found


def _extract_jsonld_job_postings(soup: BeautifulSoup) -> List[str]:
    """Parse schema.org JobPosting structured data, when present.

    Many ATS-backed career pages (Workable, Greenhouse embeds, custom
    sites following SEO best practice for job listings) include this as
    JSON-LD. It's a much higher-confidence signal than page-text keyword
    matching since it's explicitly machine-readable job data.
    """
    titles: List[str] = []

    def _collect(obj) -> None:
        if isinstance(obj, dict):
            obj_type = obj.get("@type", "")
            type_names = obj_type if isinstance(obj_type, list) else [obj_type]
            if any(str(t).lower() == "jobposting" for t in type_names):
                title = obj.get("title") or obj.get("name")
                if title and isinstance(title, str):
                    titles.append(title.strip()[:150])
            # Recurse into nested structures (@graph, itemListElement, etc.)
            for value in obj.values():
                _collect(value)
        elif isinstance(obj, list):
            for item in obj:
                _collect(item)

    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        _collect(data)

    return titles


def _extract_link_based_job_titles(soup: BeautifulSoup) -> List[str]:
    """Fallback: anchor-link text that plausibly names a specific job/
    internship posting rather than a generic careers-page nav link."""
    titles: List[str] = []
    seen_lower: Set[str] = set()

    for a in soup.find_all("a", href=True):
        text = a.get_text(strip=True)
        if not text or len(text) > 120:
            continue
        text_lower = text.lower()
        if text_lower in JOB_TITLE_NAV_NOISE:
            continue
        if not any(marker in text_lower for marker in JOB_TITLE_MARKERS):
            continue
        # Require at least 2 words - filters out bare single-word nav
        # items like "Stages" (the section link) while keeping actual
        # postings like "Stage PFE - Développeur Backend".
        if len(text.split()) < 2:
            continue
        if text_lower not in seen_lower:
            seen_lower.add(text_lower)
            titles.append(text)

    return titles[:30]  # cap - a single page shouldn't realistically list more


# Tags worth scanning for plain-text (non-linked) job titles. Many small
# agency sites list current openings as a heading or bullet point rather
# than a hyperlink - e.g. "<h3>Stagiaire PFE - Développeur Web</h3>" or
# "<li>Stage PFE - Data Analyst</li>" with no <a> wrapping it at all.
_TEXT_JOB_TITLE_TAGS = ("h1", "h2", "h3", "h4", "li", "strong", "b")


def _extract_text_based_job_titles(soup: BeautifulSoup) -> List[str]:
    """Scan heading/list-item text for job-title-shaped strings.

    Only meaningful on pages already classified as careers/internship
    pages (see page_category in extract_from_html) - on a generic page,
    a heading containing "stage" is far more likely to be unrelated
    prose than an actual job posting, so this is deliberately NOT run
    on every page.
    """
    titles: List[str] = []
    seen_lower: Set[str] = set()

    for tag in soup.find_all(_TEXT_JOB_TITLE_TAGS):
        # Skip tags that are themselves inside an <a> - already covered
        # by _extract_link_based_job_titles, avoid double-counting.
        if tag.find_parent("a"):
            continue
        text = tag.get_text(strip=True)
        if not text or len(text) > 120:
            continue
        text_lower = text.lower()
        if text_lower in JOB_TITLE_NAV_NOISE:
            continue
        if not any(marker in text_lower for marker in JOB_TITLE_MARKERS):
            continue
        if len(text.split()) < 2:
            continue
        if text_lower not in seen_lower:
            seen_lower.add(text_lower)
            titles.append(text)

    return titles[:30]


def extract_from_html(html: str, url: str, page_category: str = "") -> ExtractionResult:
    """Run all extraction heuristics against a single fetched page.

    page_category (e.g. "careers", "internship", set by the crawler based
    on which link led to this page) enables the plain-text heading/list-
    item job-title scan, which is too noisy to run unconditionally on
    every page but reliable on pages already known to be careers-related.
    """
    soup = BeautifulSoup(html, "html.parser")

    # Prefer mailto: links first (highest-confidence public emails),
    # then fall back to a regex scan of visible text + raw HTML.
    mailto_emails = {
        a["href"].replace("mailto:", "").split("?")[0].strip()
        for a in soup.find_all("a", href=True)
        if a["href"].lower().startswith("mailto:")
    }
    text_content = soup.get_text(separator=" ", strip=True)
    text_emails = extract_emails(text_content) | extract_emails(html)
    emails = clean_email_set(mailto_emails | text_emails)

    phones = extract_phones(text_content)

    lower_text = text_content.lower()
    technologies = {t for t in TECH_KEYWORDS if t in lower_text}
    internship_hits = {k for k in INTERNSHIP_KEYWORDS if k in lower_text}

    socials = _find_social_links(soup)

    title = soup.title.get_text(strip=True) if soup.title else urlparse(url).netloc
    company_name = _extract_company_name(soup, url, title)

    # Structured job listing extraction: JSON-LD first (highest
    # confidence), then anchor-text-based titles, then - only on pages
    # already known to be careers-related - plain-text heading/list-item
    # titles that were never wrapped in a link at all.
    jsonld_titles = _extract_jsonld_job_postings(soup)
    link_titles = _extract_link_based_job_titles(soup)
    text_titles: List[str] = []
    if page_category in ("careers", "internship"):
        text_titles = _extract_text_based_job_titles(soup)

    job_listings: List[str] = []
    seen_lower: Set[str] = set()
    for title_text in jsonld_titles + link_titles + text_titles:
        key = title_text.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            job_listings.append(title_text)

    internship_listings = [
        t for t in job_listings
        if any(kw in t.lower() for kw in INTERNSHIP_KEYWORDS)
    ]

    return ExtractionResult(
        emails=emails,
        phones=phones,
        technologies=technologies,
        internship_keywords=internship_hits,
        linkedin=socials["linkedin"],
        title=title,
        company_name=company_name,
        job_listings=job_listings,
        internship_listings=internship_listings,
    )
