"""
master_list.py
===============
Persistent, cross-run company list + freshness tracking.

Unlike `output/checkpoint.json` (utils.CheckpointStore), which only lives
for the duration of one run and is meant to be resumed/discarded,
`output/master_list.json` is meant to be kept forever and grow across many
separate invocations of `python app.py` run weeks apart. Every run merges
its results into it: new companies are added, previously-seen companies
get their data refreshed and `last_seen` bumped, and nothing already in
the master list is ever silently dropped just because this particular run
didn't happen to re-discover it (a company doesn't stop existing just
because this run's queries didn't surface it again).

Freshness tracking piggybacks on the same file: `Company.status` /
`first_seen` / `last_seen` / `recheck_failures` (see company.py) let the
user ask "what haven't I re-verified in a while?" via `--recheck-stale`
and get dead leads flagged instead of silently stale data.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, List

from company import Company

logger = logging.getLogger("master_list")


class MasterListStore:
    """Loads/saves the cross-run master list, keyed by website URL."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Dict[str, Company]:
        """Return {website: Company} for every company ever seen."""
        if not self.path.exists():
            return {}
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Failed to load master list at %s: %s - starting fresh", self.path, exc)
            return {}

        companies: Dict[str, Company] = {}
        for row in raw.get("companies", []):
            c = Company(name=row["name"], website=row["website"])
            c.emails = set(row.get("emails", []))
            c.phones = set(row.get("phones", []))
            c.technologies = set(row.get("technologies", []))
            c.internship_keywords = set(row.get("internship_keywords", []))
            c.job_listings = row.get("job_listings", [])
            c.internship_listings = row.get("internship_listings", [])
            c.linkedin = row.get("linkedin", "")
            c.careers_url = row.get("careers_url", "")
            c.recruitment_url = row.get("recruitment_url", "")
            c.city = row.get("city", "")
            c.industry = row.get("industry", "")
            c.notes = row.get("notes", "")
            c.first_seen = row.get("first_seen", row.get("date_crawled", c.first_seen))
            c.last_seen = row.get("last_seen", row.get("date_crawled", c.last_seen))
            c.status = row.get("status", "active")
            c.recheck_failures = row.get("recheck_failures", 0)
            c.date_crawled = row.get("date_crawled", c.date_crawled)
            c.finalize_score()
            companies[row["website"]] = c
        return companies

    def save(self, companies_by_website: Dict[str, Company]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "companies": [
                {
                    "name": c.name,
                    "website": c.website,
                    "city": c.city,
                    "industry": c.industry,
                    "emails": sorted(c.emails),
                    "phones": sorted(c.phones),
                    "technologies": sorted(c.technologies),
                    "internship_keywords": sorted(c.internship_keywords),
                    "job_listings": c.job_listings,
                    "internship_listings": c.internship_listings,
                    "linkedin": c.linkedin,
                    "careers_url": c.careers_url,
                    "recruitment_url": c.recruitment_url,
                    "notes": c.notes,
                    "first_seen": c.first_seen,
                    "last_seen": c.last_seen,
                    "status": c.status,
                    "recheck_failures": c.recheck_failures,
                    "date_crawled": c.date_crawled,
                }
                for c in companies_by_website.values()
            ],
        }
        tmp_path = self.path.with_suffix(".tmp")
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        tmp_path.replace(self.path)
        logger.info("Saved master list: %s (%d companies)", self.path, len(companies_by_website))

    @staticmethod
    def merge_run_results(
        master: Dict[str, Company], run_companies: List[Company]
    ) -> Dict[str, Company]:
        """Fold this run's freshly-crawled companies into the master dict.

        A company discovered/crawled again just merges in (last_seen
        bumps, status -> active). A company that's brand new to the
        master list gets added as-is. Mutates and returns `master`.
        """
        for company in run_companies:
            existing = master.get(company.website)
            if existing is None:
                master[company.website] = company
            else:
                existing.merge(company)
        return master

    @staticmethod
    def find_stale(
        master: Dict[str, Company], stale_after_days: int, limit: int | None = None
    ) -> List[Company]:
        """Return companies due for a freshness recheck, oldest last_seen first.

        Skips companies already marked "dead" - a dead site doesn't need
        to be re-hammered every run; the user can manually reset a
        specific one by deleting its entry from master_list.json if they
        believe it's back.
        """
        for c in master.values():
            c.refresh_status(stale_after_days)
        stale = [c for c in master.values() if c.status == "stale"]
        stale.sort(key=lambda c: c.last_seen)
        return stale[:limit] if limit else stale
