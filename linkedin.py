"""
linkedin.py
===========
Very limited LinkedIn helper.

IMPORTANT SCOPE NOTE
---------------------
LinkedIn requires authentication to browse most content and its Terms of
Service prohibit automated scraping. This module therefore does **not**
log in, does not bypass any authentication/CAPTCHA, and does not scrape
member profiles or gated pages.

All it does is:
1. Build a best-effort public search-engine query to help a human locate
   a company's official LinkedIn page (e.g. via DuckDuckGo).
2. If a `linkedin.com/company/...` URL is already discovered elsewhere
   (e.g. found as a link on the company's own website in extractor.py),
   normalize and store it.

If you need richer LinkedIn data, use LinkedIn's official API / Partner
Program instead of scraping.
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote_plus

LINKEDIN_COMPANY_PATTERN = re.compile(r"linkedin\.com/company/([^/?#]+)", re.I)


def build_linkedin_search_query(company_name: str, city: str = "") -> str:
    """Build a search-engine query to help locate a company's LinkedIn page."""
    parts = [company_name, "LinkedIn", "company"]
    if city:
        parts.append(city)
    return quote_plus(" ".join(parts))


def normalize_linkedin_url(url: str) -> Optional[str]:
    """Return a clean `linkedin.com/company/<slug>` URL, or None if not a company page."""
    match = LINKEDIN_COMPANY_PATTERN.search(url)
    if not match:
        return None
    slug = match.group(1)
    return f"https://www.linkedin.com/company/{slug}/"
