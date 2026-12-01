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

from company import INTERNSHIP_KEYWORDS, INTERNSHIP_LISTING_KEYWORDS, TECH_KEYWORDS
from email_validator import clean_email_set, extract_emails
from linkedin import normalize_linkedin_url
from utils import classify_link, extract_phones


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

# Anchor/heading text under a careers page that looks like an actual
# job/internship posting title rather than commercial agency copy.
# Note: bare "offre" / "poste" are intentionally excluded because in French
# "Notre offre" / "Voir l'offre" almost always mean commercial pricing/services.
JOB_TITLE_MARKERS = INTERNSHIP_LISTING_KEYWORDS + [
    "recrute", "développeur", "developpeur", "developer", "ingénieur",
    "ingenieur", "engineer", "devops", "architecte", "technicien",
    "consultant", "analyste", "analyst", "data scientist", "chef de projet",
    "product owner", "scrum master", "full stack", "fullstack", "full-stack",
    "frontend", "front-end", "front end", "backend", "back-end", "back end",
    "ui/ux", "ux/ui", "testeur",
]

# Generic nav/footer link text and commercial/CTA button copy that must NOT
# be treated as a job title.
JOB_TITLE_NAV_NOISE = {
    "carrieres", "carrières", "careers", "recrutement", "nos offres",
    "offres d'emploi", "offres de stage", "voir toutes les offres",
    "voir plus", "en savoir plus", "postuler", "candidature spontanée",
    "espace recrutement", "rejoignez-nous", "nous rejoindre",
    "postes ouverts", "postes ouverts.", "voir les postes", "voir les offres",
    "recrutement it",
}

_JOB_NOISE_RE = re.compile(
    r"^(?:0\s+|aucune?\s+|voir\b|découvrir\b|decouvrir\b|consulter\b|consultez\b|"
    r"postuler\b|demander\b|contactez\b|suivez\b|organisez\b|recruter\s+un\b|"
    r"notre\s+offre\b|nos\s+offres\b|offres?\s+(?:de|et|vip|locale|multi)\b)|"
    r"\b(?:freelance|tarifs?|devis|site\s+vitrine|site\s+e-commerce|"
    r"developer\s+stories|spontaneous\s+application|open\s+sollicitaties)\b",
    re.I,
)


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


_TITLE_SEP_RE = re.compile(r"\s*\|\s*|\s+[–—\-]\s+|\s*:\s+")


def _best_segment(text: str, domain_label: str) -> str:
    """Split text on common title separators and return the segment that
    best matches the site's domain (brand names usually show up in both).
    In-word hyphens (e.g. 'E-Solution') are preserved because hyphens
    only split when surrounded by whitespace."""
    segments = [s.strip() for s in _TITLE_SEP_RE.split(text) if s.strip()]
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
    laden (a tagline stuck onto an otherwise-good name, e.g. 'Modcod |
    Keeping you Securely Connected') through segment-matching while
    preserving hyphenated brand names like 'E-Solution'."""
    candidate = candidate.strip()
    if len(candidate) < 2 or _is_placeholder_name(candidate):
        return ""
    if len(candidate) <= 40 and not _TITLE_SEP_RE.search(candidate):
        return candidate
    segment = _best_segment(candidate, domain_label)
    if segment and not _is_placeholder_name(segment):
        return segment
    return "" if len(candidate) > 40 else candidate


def clean_name_hint(name_hint: str, url: str) -> str:
    """Clean a search-result title hint for a given URL before crawling."""
    domain = re.sub(r"^www\.", "", urlparse(url).netloc.lower())
    domain_label = domain.split(".")[0] if domain else ""
    cleaned = _clean_name_candidate(name_hint, domain_label) if name_hint else ""
    if cleaned:
        return cleaned
    if domain_label:
        return re.sub(r"[-_]+", " ", domain_label).title()
    return name_hint or domain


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
        if not found["linkedin"] and SOCIAL_PATTERNS["linkedin"].search(href):
            found["linkedin"] = normalize_linkedin_url(href) or href.split("?")[0]
    return found


_CF_EMAIL_HREF_RE = re.compile(r"/cdn-cgi/l/email-protection#([0-9a-fA-F]{4,})")
_OBFUSCATED_EMAIL_RE = re.compile(
    r"\b([a-zA-Z0-9._%+\-]{2,64})\s*(?:\[at\]|\(at\)|\{at\}|\s+at\s+|\s*@\s*)\s*"
    r"([a-zA-Z0-9.\-]{2,120})\s*(?:\[dot\]|\(dot\)|\{dot\}|\s+dot\s+|\.)\s*([a-zA-Z]{2,12})\b",
    re.I,
)

# Word-boundary patterns prevent classic French/web false positives:
# "whatsapp" -> sap, "point de vue" -> vue, "javascript" -> java, "acme.net" -> .net.
_TECH_PATTERNS = {
    "python": re.compile(r"\bpython\b", re.I),
    "java": re.compile(r"\bjava\b", re.I),
    "javascript": re.compile(r"\bjavascript\b", re.I),
    "typescript": re.compile(r"\btypescript\b", re.I),
    "php": re.compile(r"\bphp\b", re.I),
    "laravel": re.compile(r"\blaravel\b", re.I),
    "django": re.compile(r"\bdjango\b", re.I),
    "fastapi": re.compile(r"\bfastapi\b", re.I),
    ".net": re.compile(r"(?:(?<![\w.\-])\.net\b|\bdotnet\b|\basp\.net\b|\bc#(?![\w]))", re.I),
    "node.js": re.compile(r"\bnode\.?js\b", re.I),
    "react": re.compile(r"\breact(?:\.?js|\s+native)?\b", re.I),
    "next.js": re.compile(r"\bnext\.?js\b", re.I),
    "angular": re.compile(r"\bangular(?:\.?js)?\b", re.I),
    "vue.js": re.compile(r"\b(?:vue\.?js|nuxt(?:\.?js)?)\b", re.I),
    "spring": re.compile(r"\bspring(?:\s*boot)?\b", re.I),
    "flutter": re.compile(r"\bflutter\b", re.I),
    "kotlin": re.compile(r"\bkotlin\b", re.I),
    "swift": re.compile(r"\bswift(?:ui)?\b", re.I),
    "aws": re.compile(r"\baws\b|\bamazon web services\b", re.I),
    "azure": re.compile(r"\bazure\b", re.I),
    "gcp": re.compile(r"\bgcp\b|\bgoogle cloud\b", re.I),
    "docker": re.compile(r"\bdocker\b", re.I),
    "kubernetes": re.compile(r"\bkubernetes\b|\bk8s\b", re.I),
    "postgresql": re.compile(r"\bpostgres(?:ql)?\b", re.I),
    "mongodb": re.compile(r"\bmongodb\b", re.I),
    "oracle": re.compile(r"\boracle\b", re.I),
    "sap": re.compile(r"\bsap\b", re.I),
    "cisco": re.compile(r"\bcisco\b", re.I),
}

_INTERNSHIP_PAGE_PATTERNS = {
    kw: re.compile(rf"\b{re.escape(kw)}s?\b", re.I) for kw in INTERNSHIP_KEYWORDS
}
_INTERNSHIP_LISTING_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(k) for k in INTERNSHIP_LISTING_KEYWORDS) + r")\b",
    re.I,
)


def decode_cfemail(hex_blob: str) -> str:
    """Decode Cloudflare's XOR-encoded `data-cfemail` hex string."""
    hex_blob = hex_blob.strip()
    if len(hex_blob) < 6 or len(hex_blob) % 2 != 0:
        return ""
    try:
        key = int(hex_blob[:2], 16)
        raw = bytes(int(hex_blob[i : i + 2], 16) ^ key for i in range(2, len(hex_blob), 2))
        return raw.decode("utf-8", errors="ignore").strip()
    except ValueError:
        return ""


def _extract_cloudflare_and_obfuscated_emails(soup: BeautifulSoup, text_content: str) -> Set[str]:
    found: Set[str] = set()
    for tag in soup.find_all(attrs={"data-cfemail": True}):
        decoded = decode_cfemail(str(tag.get("data-cfemail") or ""))
        if decoded:
            found.add(decoded)
    for a in soup.find_all("a", href=True):
        m = _CF_EMAIL_HREF_RE.search(a["href"])
        if m:
            decoded = decode_cfemail(m.group(1))
            if decoded:
                found.add(decoded)
    for m in _OBFUSCATED_EMAIL_RE.finditer(text_content):
        if any(tok in m.group(0).lower() for tok in ("[at]", "(at)", "{at}", " at ", "[dot]", "(dot)")):
            found.add(f"{m.group(1)}@{m.group(2)}.{m.group(3)}")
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


def _is_plausible_job_title(raw_text: str) -> str:
    """Return normalized job title if `raw_text` looks like a real opening, else ''."""
    text = " ".join(raw_text.split()).strip(" —–-|•→↗")
    if not text or len(text) > 95:
        return ""
    words = text.split()
    if len(words) < 2 or len(words) > 12:
        return ""
    text_lower = text.lower()
    if text_lower in JOB_TITLE_NAV_NOISE or _JOB_NOISE_RE.search(text_lower):
        return ""
    if not any(marker in text_lower for marker in JOB_TITLE_MARKERS):
        return ""
    return text


def _link_points_to_job(href: str) -> bool:
    cat = classify_link(href)
    if cat in ("careers", "internship"):
        return True
    low = href.lower()
    return any(tok in low for tok in ("/offre", "/poste", "/vacanc", "/opening", "/position"))


def _extract_link_based_job_titles(soup: BeautifulSoup, on_careers_page: bool = False) -> List[str]:
    """Fallback: anchor-link text that plausibly names a specific job/
    internship posting rather than generic nav or commercial service links."""
    titles: List[str] = []
    seen_lower: Set[str] = set()

    for a in soup.find_all("a", href=True):
        if not on_careers_page and not _link_points_to_job(a["href"]):
            continue
        title = _is_plausible_job_title(a.get_text(" ", strip=True))
        if not title:
            continue
        key = title.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            titles.append(title)

    return titles[:30]


# Tags worth scanning for plain-text (non-linked) job titles on career pages.
_TEXT_JOB_TITLE_TAGS = ("h1", "h2", "h3", "h4", "li", "strong", "b")


def _extract_text_based_job_titles(soup: BeautifulSoup) -> List[str]:
    """Scan heading/list-item text for job-title-shaped strings on career pages."""
    titles: List[str] = []
    seen_lower: Set[str] = set()

    for tag in soup.find_all(_TEXT_JOB_TITLE_TAGS):
        if tag.find_parent("a"):
            continue
        title = _is_plausible_job_title(tag.get_text(" ", strip=True))
        if not title:
            continue
        key = title.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            titles.append(title)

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
    cf_emails = _extract_cloudflare_and_obfuscated_emails(soup, text_content)
    emails = clean_email_set(mailto_emails | cf_emails | text_emails)

    phones = extract_phones(text_content)

    technologies = {name for name, pat in _TECH_PATTERNS.items() if pat.search(text_content)}
    internship_hits = {kw for kw, pat in _INTERNSHIP_PAGE_PATTERNS.items() if pat.search(text_content)}

    socials = _find_social_links(soup)

    title = soup.title.get_text(strip=True) if soup.title else urlparse(url).netloc
    company_name = _extract_company_name(soup, url, title)

    # Structured job listing extraction: JSON-LD first (highest
    # confidence), then anchor-text-based titles, then - only on pages
    # already known to be careers-related - plain-text heading/list-item
    # titles that were never wrapped in a link at all.
    is_careers_page = page_category in ("careers", "internship") or classify_link(url) in ("careers", "internship")
    jsonld_titles = _extract_jsonld_job_postings(soup)
    link_titles = _extract_link_based_job_titles(soup, on_careers_page=is_careers_page)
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
        t for t in job_listings if _INTERNSHIP_LISTING_RE.search(t)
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
