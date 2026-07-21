"""
app.py
======
Entrypoint for the Morocco Company Scraper.

Usage
-----
    python app.py
    python app.py --max-queries 40 --resume
    python app.py --config custom_config.yaml

Pipeline
--------
1. Build search queries from configured cities x industries.
2. Discover candidate company homepages via search.py.
3. Crawl each site (crawler.py) extracting public contact info.
4. Validate/de-duplicate emails, merge duplicate companies.
5. Score internship probability for every company.
6. Export results to companies.xlsx and companies.csv.
7. Persist a checkpoint after every batch so the run can resume.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Dict, List, Optional

import aiohttp
from tqdm import tqdm
from dotenv import load_dotenv

load_dotenv()

from company import Company
from config import ScraperConfig, get_config
from crawler import SiteCrawler
from export import export_to_csv, export_to_excel
from logger import RunStats, get_logger
from master_list import MasterListStore
from search import SearchResult, build_queries, discover_company_urls
from utils import CheckpointStore, HostRateLimiter, PlaywrightRenderer, RobotsChecker

logger = get_logger("app")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Morocco Company Scraper")
    parser.add_argument("--config", type=str, default=None, help="Path to a custom config.yaml")
    parser.add_argument("--max-queries", type=int, default=None, help="Limit number of search queries (useful for testing)")
    parser.add_argument("--resume", action="store_true", help="Resume from the last saved checkpoint")
    parser.add_argument("--no-crawl", action="store_true", help="Only run discovery, skip crawling (fast dry run)")
    parser.add_argument(
        "--recheck-stale", nargs="?", type=int, const=-1, default=None, metavar="DAYS",
        help=(
            "Also re-crawl companies already in the master list whose last_seen "
            "is older than DAYS (defaults to config's stale_after_days if no "
            "number is given). Companies that fail twice in a row get flagged 'dead'."
        ),
    )
    parser.add_argument(
        "--recheck-limit", type=int, default=50,
        help="Cap how many stale companies get rechecked in one run (default 50, avoids a huge master list turning every run into a full re-crawl)",
    )
    parser.add_argument(
        "--this-run-only", action="store_true",
        help="Export only companies discovered/crawled THIS run, instead of the full cross-run master list (old behavior)",
    )
    parser.add_argument(
        "--no-master-list", action="store_true",
        help="Don't read or write output/master_list.json at all - fully isolated single-run mode",
    )
    parser.add_argument(
        "--no-js-render", action="store_true",
        help="Disable the Playwright JS-rendering fallback for careers/internship pages with 0 static job listings",
    )
    return parser.parse_args()


async def run(
    cfg: ScraperConfig,
    max_queries: int | None,
    resume: bool,
    no_crawl: bool,
    recheck_companies: Optional[List[Company]] = None,
    dead_after_failures: int = 2,
    js_render_fallback: bool = True,
) -> List[Company]:
    stats = RunStats()
    checkpoint = CheckpointStore(cfg.checkpoint_file)
    state = checkpoint.load() if resume else {"completed_urls": [], "companies": []}

    companies_by_domain: Dict[str, Company] = {}
    for row in state.get("companies", []):
        c = Company(name=row["name"], website=row["website"])
        c.emails = set(row.get("emails", []))
        c.phones = set(row.get("phones", []))
        c.technologies = set(row.get("technologies", []))
        c.internship_keywords = set(row.get("internship_keywords", []))
        c.linkedin = row.get("linkedin", "")
        c.careers_url = row.get("careers_url", "")
        c.city = row.get("city", "")
        c.industry = row.get("industry", "")
        c.finalize_score()
        companies_by_domain[row["website"]] = c

    completed_urls = set(state.get("completed_urls", []))

    queries = build_queries(cfg)
    if max_queries:
        queries = queries[:max_queries]

    # Companies pulled from the master list for a freshness recheck are
    # seeded in up front (with their existing data intact) and also
    # queued for crawling below, tagged so we can tell a "never found
    # before" miss apart from a "used to work, now unreachable" miss.
    recheck_urls: set[str] = set()
    for c in recheck_companies or []:
        recheck_urls.add(c.website)
        companies_by_domain.setdefault(c.website, c)

    renderer: Optional[PlaywrightRenderer] = None
    if js_render_fallback and cfg.js_render_fallback and not no_crawl:
        renderer = PlaywrightRenderer(timeout_ms=cfg.playwright_timeout_ms, user_agent=cfg.user_agent)

    connector = aiohttp.TCPConnector(limit=cfg.concurrent_requests, ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        robots = RobotsChecker(cfg.user_agent, session)
        rate_limiter = HostRateLimiter(cfg.rate_limit_per_host_seconds)
        site_crawler = SiteCrawler(session, cfg, robots, rate_limiter, stats, renderer=renderer)
        semaphore = asyncio.Semaphore(cfg.concurrent_requests)

        pending_results = []
        async for result in discover_company_urls(session, cfg, queries):
            if result.url in completed_urls:
                continue
            stats.companies_discovered += 1
            pending_results.append(result)

        logger.info("Discovered %d candidate company sites", len(pending_results))

        for c in recheck_companies or []:
            if c.website in completed_urls:
                continue
            pending_results.append(SearchResult(title=c.name, url=c.website, city=c.city, industry=c.industry))
        if recheck_companies:
            logger.info("Queued %d stale companies from the master list for recheck", len(recheck_companies))

        if no_crawl:
            for result in pending_results:
                if result.url in recheck_urls:
                    continue  # already seeded above with real data, don't clobber it
                c = Company(name=result.title, website=result.url)
                c.city = result.city
                c.industry = result.industry
                companies_by_domain[result.url] = c
        else:
            async def crawl_one(result):
                async with semaphore:
                    try:
                        company = await site_crawler.crawl(result.url, name_hint=result.title)
                        if company is not None:
                            company.city = company.city or result.city
                            company.industry = company.industry or result.industry
                            company.finalize_score()
                        return result.url, company
                    except Exception as exc:  # noqa: BLE001
                        stats.errors += 1
                        logger.error("Crawl failed for %s: %s", result.url, exc)
                        return result.url, None

            tasks = [crawl_one(r) for r in pending_results]
            for coro in tqdm(asyncio.as_completed(tasks), total=len(tasks), desc="Crawling companies"):
                url, company = await coro
                completed_urls.add(url)
                if company is None:
                    if url in recheck_urls and url in companies_by_domain:
                        companies_by_domain[url].mark_recheck_failed(dead_after_failures)
                    continue
                if url in companies_by_domain:
                    companies_by_domain[url].merge(company)
                else:
                    companies_by_domain[url] = company

                # Persist checkpoint periodically so we can resume after interruption.
                if len(completed_urls) % 10 == 0:
                    _save_checkpoint(checkpoint, completed_urls, companies_by_domain)

    if renderer is not None:
        await renderer.close()

    _save_checkpoint(checkpoint, completed_urls, companies_by_domain)

    logger.info("Run summary:\n%s", stats.summary())
    return list(companies_by_domain.values())


def _save_checkpoint(checkpoint: CheckpointStore, completed_urls, companies_by_domain: Dict[str, Company]) -> None:
    payload = {
        "completed_urls": list(completed_urls),
        "companies": [
            {
                "name": c.name,
                "website": c.website,
                "city": c.city,
                "industry": c.industry,
                "emails": list(c.emails),
                "phones": list(c.phones),
                "technologies": list(c.technologies),
                "internship_keywords": list(c.internship_keywords),
                "linkedin": c.linkedin,
                "careers_url": c.careers_url,
            }
            for c in companies_by_domain.values()
        ],
    }
    checkpoint.save(payload)


def main() -> None:
    args = parse_args()
    cfg = ScraperConfig.load(Path(args.config)) if args.config else get_config()

    master_store = MasterListStore(cfg.master_list_file)
    master: Dict[str, Company] = {} if args.no_master_list else master_store.load()

    recheck_companies: List[Company] = []
    if args.recheck_stale is not None and not args.no_master_list:
        stale_days = args.recheck_stale if args.recheck_stale >= 0 else cfg.stale_after_days
        recheck_companies = MasterListStore.find_stale(master, stale_days, limit=args.recheck_limit)
        logger.info(
            "%d companies in the master list are stale (last_seen > %d days ago); rechecking up to %d",
            len(recheck_companies), stale_days, args.recheck_limit,
        )

    this_run_companies = asyncio.run(run(
        cfg, args.max_queries, args.resume, args.no_crawl,
        recheck_companies=recheck_companies,
        dead_after_failures=cfg.dead_after_failures,
        js_render_fallback=not args.no_js_render,
    ))

    for company in this_run_companies:
        if company.internship_score is None:
            company.finalize_score()

    if args.no_master_list:
        companies = this_run_companies
    else:
        MasterListStore.merge_run_results(master, this_run_companies)
        master_store.save(master)
        companies = this_run_companies if args.this_run_only else list(master.values())

    # Sort by internship probability (descending) so the best leads appear first.
    companies.sort(key=lambda c: c.internship_score.stars if c.internship_score else 0, reverse=True)

    csv_path = export_to_csv(companies, cfg)
    xlsx_path = export_to_excel(companies, cfg)

    print(f"\nDone. {len(companies)} companies exported"
          f"{' (this run only)' if args.this_run_only or args.no_master_list else ' (full master list)'}.")
    if not args.no_master_list:
        dead = sum(1 for c in master.values() if c.status == "dead")
        stale = sum(1 for c in master.values() if c.status == "stale")
        print(f"Master list: {len(master)} companies total ({stale} stale, {dead} dead) -> {cfg.master_list_file}")
    print(f"CSV : {csv_path}")
    print(f"XLSX: {xlsx_path}")


if __name__ == "__main__":
    main()
