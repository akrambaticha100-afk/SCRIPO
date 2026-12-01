"""
company.py
==========
Defines the core `Company` dataclass used throughout the pipeline, plus
the `InternshipScore` helper that computes a 1-5 star internship
probability rating with a human-readable reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional, Set
from urllib.parse import urlparse


INTERNSHIP_KEYWORDS = [
    "stage", "pfe", "pfa", "stage d'observation", "internship",
    "graduate", "junior developer", "alternance", "recrutement",
    "stagiaire", "jeune diplômé",
]

# Stricter subset used to decide whether a job posting title is specifically
# an internship/entry-level role (excludes generic "recrutement" so e.g.
# "Chargé de recrutement Senior" isn't counted as an internship offer).
INTERNSHIP_LISTING_KEYWORDS = [
    "stage", "stages", "stagiaire", "pfe", "pfa", "internship", "intern",
    "alternance", "apprenti", "graduate", "junior", "jeune diplômé", "jeune diplome",
]

TECH_KEYWORDS = [
    "python", "java", "php", "laravel", "django", "fastapi", ".net", "dotnet",
    "node.js", "nodejs", "react", "next.js", "angular", "vue.js", "aws", "azure",
    "docker", "kubernetes", "cisco", "oracle", "sap", "javascript",
    "typescript", "spring", "flutter", "kotlin", "swift", "gcp",
    "postgresql", "mongodb",
]

# Used by Company.best_email() to rank which single email is worth
# surfacing as the primary contact when a company has several. Lower
# rank = more likely to actually reach someone relevant to hiring.
_ROLE_PREFIX_RANK = {
    "hr": 0, "jobs": 0, "careers": 0, "recrutement": 0, "recruitment": 0,
    "internship": 0, "stage": 0, "stages": 0, "rh": 0, "emploi": 0,
    "contact": 1, "info": 1,
}


@dataclass
class InternshipScore:
    """Represents the 1-5 star internship-probability rating."""

    stars: int
    reason: str

    def as_stars_string(self) -> str:
        return "★" * self.stars + "☆" * (5 - self.stars)

    @classmethod
    def compute(
        cls,
        internship_keyword_hits: Set[str],
        has_careers_page: bool,
        has_hr_email: bool,
        industry_match: bool,
        internship_listing_count: int = 0,
        job_listing_count: int = 0,
    ) -> "InternshipScore":
        """Heuristic scoring based on discovered signals.

        Actual internship postings (from structured JobPosting data or
        job-title-shaped links) are a much stronger signal than a bare
        keyword appearing somewhere on the page, so they're weighted
        heavily and checked first.
        """
        score = 1
        reasons = []

        if internship_listing_count > 0:
            score += 3
            reasons.append(
                f"{internship_listing_count} internship-specific posting(s) found"
            )
        elif job_listing_count > 0:
            score += 1
            reasons.append(f"{job_listing_count} open position(s) listed (none internship-specific)")

        if internship_keyword_hits:
            score += 1
            reasons.append(
                f"internship-related terms found ({', '.join(sorted(internship_keyword_hits))[:80]})"
            )
        if has_careers_page:
            score += 1
            reasons.append("dedicated careers/recruitment page detected")
        if has_hr_email:
            score += 1
            reasons.append("HR/jobs contact email available")
        if industry_match:
            reasons.append("industry matches target sectors")

        score = max(1, min(5, score))
        reason = "; ".join(reasons) if reasons else "no strong internship signals found"
        return cls(stars=score, reason=reason)


@dataclass
class Company:
    """A single discovered company and all extracted public information."""

    name: str
    website: str
    city: str = ""
    industry: str = ""
    emails: Set[str] = field(default_factory=set)
    phones: Set[str] = field(default_factory=set)
    linkedin: str = ""
    careers_url: str = ""
    recruitment_url: str = ""
    technologies: Set[str] = field(default_factory=set)
    internship_keywords: Set[str] = field(default_factory=set)
    job_listings: List[str] = field(default_factory=list)
    internship_listings: List[str] = field(default_factory=list)
    internship_score: Optional[InternshipScore] = None
    notes: str = ""
    date_crawled: str = field(default_factory=lambda: date.today().isoformat())
    pages_visited: List[str] = field(default_factory=list)
    crawl_errors: List[str] = field(default_factory=list)

    # --- Google Maps business data (only for companies found via Maps) ----
    address: str = ""
    rating: Optional[float] = None
    reviews: int = 0
    source: str = "web"
    # 0-100 ranking score, finer-grained than the 1-5 stars (see lead_score()).
    lead_score: int = 0

    # --- Freshness / master-list tracking ---------------------------------
    # first_seen: the run that first discovered this company (never changes
    # once set). last_seen: the most recent run that successfully crawled
    # it. status: "new" (never crawled - shouldn't normally end up in the
    # master list in this state), "active" (crawled successfully at least
    # once), "stale" (last_seen older than the configured threshold, not
    # yet rechecked), "dead" (rechecked and failed to load
    # `dead_after_failures` times in a row - see master_list.py).
    first_seen: str = field(default_factory=lambda: date.today().isoformat())
    last_seen: str = field(default_factory=lambda: date.today().isoformat())
    status: str = "new"
    recheck_failures: int = 0

    def merge(self, other: "Company") -> None:
        """Merge extracted data from a duplicate discovery of the same company."""
        self.emails |= other.emails
        self.phones |= other.phones
        self.technologies |= other.technologies
        self.internship_keywords |= other.internship_keywords
        self.linkedin = self.linkedin or other.linkedin
        self.careers_url = self.careers_url or other.careers_url
        self.recruitment_url = self.recruitment_url or other.recruitment_url
        self.industry = self.industry or other.industry
        self.city = self.city or other.city
        self.address = other.address or self.address
        self.rating = other.rating if other.rating is not None else self.rating
        self.reviews = other.reviews or self.reviews
        if other.source == "maps":
            self.source = "maps"
        # A fresh crawl's name extraction always wins over whatever was
        # already stored - the master list can persist a name found by an
        # older/worse extraction heuristic for months otherwise, since
        # this is the only place a company already in the list gets
        # updated. Only keep the old name if this crawl didn't produce
        # one at all (e.g. a failed fetch merged in for bookkeeping).
        self.name = other.name or self.name
        self.pages_visited.extend(other.pages_visited)
        self.crawl_errors.extend(other.crawl_errors)
        # Earliest first_seen wins; latest last_seen wins; a fresh
        # successful crawl always resets failure count and goes active.
        self.first_seen = min(self.first_seen, other.first_seen)
        self.last_seen = max(self.last_seen, other.last_seen)
        self.status = "active"
        self.recheck_failures = 0
        existing_lower = {t.lower() for t in self.job_listings}
        for title in other.job_listings:
            if title.lower() not in existing_lower:
                existing_lower.add(title.lower())
                self.job_listings.append(title)
        existing_intern_lower = {t.lower() for t in self.internship_listings}
        for title in other.internship_listings:
            if title.lower() not in existing_intern_lower:
                existing_intern_lower.add(title.lower())
                self.internship_listings.append(title)
        self.finalize_score()

    def best_email(self) -> str:
        """Pick the single most useful email to lead with, when several were found.

        Ranked by: (1) same domain as the company website over an
        unrelated domain (guards against noise picked up from directory/
        aggregator pages that partially slipped through filtering),
        (2) a role-based local part (hr@, jobs@, recrutement@, etc.) over
        a generic contact@/info@, over anything else, (3) shorter/simpler
        address as a tiebreaker.
        """
        if not self.emails:
            return ""

        site_domain = urlparse(self.website).netloc.lower()
        if site_domain.startswith("www."):
            site_domain = site_domain[4:]

        def score(email: str) -> tuple:
            local, _, domain = email.partition("@")
            domain = domain.lower()
            if domain.startswith("www."):
                domain = domain[4:]
            same_domain = domain == site_domain
            local_lower = local.lower()
            prefix_rank = 3
            for prefix, rank in _ROLE_PREFIX_RANK.items():
                if local_lower == prefix or local_lower.startswith(prefix):
                    prefix_rank = min(prefix_rank, rank)
                    break
            return (0 if same_domain else 1, prefix_rank, len(email))

        return min(self.emails, key=score)

    def finalize_score(self) -> None:
        """Compute the internship probability score once crawling is complete."""
        industry_match = bool(self.industry)
        has_hr_email = any(
            e.startswith(("hr@", "jobs@", "careers@", "internship@", "recrutement@", "rh@", "stage@"))
            for e in self.emails
        )
        self.internship_score = InternshipScore.compute(
            internship_keyword_hits=self.internship_keywords,
            has_careers_page=bool(self.careers_url or self.recruitment_url),
            has_hr_email=has_hr_email,
            industry_match=industry_match,
            internship_listing_count=len(self.internship_listings),
            job_listing_count=len(self.job_listings),
        )
        self.lead_score = self.compute_lead_score(has_hr_email)

    def compute_lead_score(self, has_hr_email: bool) -> int:
        """0-100 "how worth emailing is this company" score.

        Stars saturate at 5 quickly, so ties are everywhere in a big list;
        this keeps the same signal priorities but separates companies you
        can actually reach (email/phone) from ones you can't.
        """
        pts = 0
        n_intern = len(self.internship_listings)
        if n_intern:
            pts += 30 + min(15, 5 * (n_intern - 1))
        elif self.job_listings:
            pts += 15 + min(5, len(self.job_listings) - 1)
        if self.internship_keywords:
            pts += 10
        if self.careers_url or self.recruitment_url:
            pts += 10
        if has_hr_email:
            pts += 15
        elif self.emails:
            pts += 10
        if self.phones:
            pts += 5
        if self.linkedin:
            pts += 3
        if len(self.technologies) >= 3:
            pts += 4
        if self.rating is not None and self.rating >= 4.0 and self.reviews >= 5:
            pts += 3
        if self.status == "dead":
            pts //= 4
        return max(0, min(100, pts))

    def mark_recheck_failed(self, dead_after_failures: int = 2) -> None:
        """Called when a scheduled freshness recheck fails to reach the site.

        A single failure just bumps the counter (sites have transient
        downtime); only after `dead_after_failures` consecutive failed
        rechecks do we call it "dead" so it stops being retried every run.
        `last_seen` is deliberately NOT updated on failure - it should
        keep reflecting the last time the site was actually confirmed up.
        """
        self.recheck_failures += 1
        self.status = "dead" if self.recheck_failures >= dead_after_failures else "stale"

    def refresh_status(self, stale_after_days: int) -> None:
        """Recompute status from last_seen if it hasn't been rechecked recently.

        Doesn't touch companies already marked "dead" - those only come
        back to life via a successful crawl (handled in merge()).
        """
        if self.status == "dead":
            return
        try:
            days_old = (date.today() - date.fromisoformat(self.last_seen)).days
        except ValueError:
            days_old = 0
        self.status = "stale" if days_old > stale_after_days else "active"

    def to_row(self) -> dict:
        """Flatten the company into a dict suitable for CSV/Excel export."""
        return {
            "Lead Score": self.lead_score,
            "Company": self.name,
            "Website": self.website,
            "City": self.city,
            "Industry": self.industry,
            "Email": self.best_email(),
            "All Emails Found": "; ".join(sorted(self.emails)),
            "Phone": "; ".join(sorted(self.phones)),
            "Address": self.address,
            "Google Rating": f"{self.rating} ({self.reviews})" if self.rating is not None else "",
            "LinkedIn": self.linkedin,
            "Careers": self.careers_url or self.recruitment_url,
            "Internship Probability": (
                self.internship_score.as_stars_string() if self.internship_score else ""
            ),
            "Open Positions": len(self.job_listings),
            "Internship Listings": "; ".join(self.internship_listings[:5]),
            "Technologies": "; ".join(sorted(self.technologies)),
            "Notes": (
                self.notes
                or (self.internship_score.reason if self.internship_score else "")
            ),
            "Status": self.status,
            "First Seen": self.first_seen,
            "Last Seen": self.last_seen,
            "Date Crawled": self.date_crawled,
        }
