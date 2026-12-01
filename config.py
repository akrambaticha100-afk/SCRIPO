"""
config.py
=========
Central configuration for the Morocco Company Scraper.

Loads settings from `config.yaml` (if present) and environment variables,
falling back to sensible defaults. All other modules should import the
`get_config()` singleton rather than re-parsing the YAML file themselves.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import yaml

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.yaml"


@dataclass
class ScraperConfig:
    """Runtime configuration for the scraper."""

    # --- Target scope -----------------------------------------------
    cities: List[str] = field(default_factory=lambda: [
        "Rabat", "Salé", "Technopolis", "Casablanca", "Mohammedia", "Kénitra",
    ])
    industries: List[str] = field(default_factory=lambda: [
        "Software Development", "IT Services", "Cybersecurity",
        "Cloud Computing", "Telecommunications", "AI", "Data",
        "Engineering", "Digital Transformation",
    ])

    # Cities listed here get full industry coverage plus a query-template
    # count proportional to their weight (see search.py build_queries()) -
    # e.g. the defaults give Casablanca:Rabat roughly a 60:40 query-count
    # ratio. Any city in `cities` NOT listed here gets light coverage
    # instead (light_coverage_industries industries, 1 template) so it
    # still surfaces some results without diluting the primary split.
    city_weights: dict = field(default_factory=lambda: {"Casablanca": 0.6, "Rabat": 0.4})
    light_coverage_industries: int = 2

    # --- Search ---------------------------------------------------------
    search_engines: List[str] = field(default_factory=lambda: ["serpapi", "duckduckgo", "bing"])
    max_results_per_query: int = 25
    search_delay_seconds: float = 1.5
    serpapi_key: Optional[str] = None
    # Soft per-run budget guard - just logs a warning past this count, never blocks a run.
    serpapi_monthly_query_budget: int = 250
    # "google" supports Morocco localization (gl=ma); "bing" does not.
    serpapi_engine: str = "google"
    # Google Maps local results: the highest-yield source of real companies.
    serpapi_maps: bool = True
    # Identical SerpAPI queries within this many days are served from disk (0 = off).
    serp_cache_file: Path = BASE_DIR / "output" / "serp_cache.json"
    serp_cache_days: int = 14

    # --- Crawling ---------------------------------------------------------
    max_crawl_depth: int = 2
    max_pages_per_site: int = 12
    request_timeout: int = 15
    max_retries: int = 3
    retry_backoff: float = 2.0
    concurrent_requests: int = 8
    rate_limit_per_host_seconds: float = 1.0
    respect_robots_txt: bool = True
    user_agent: str = (
        "MoroccoCompanyScraperBot/1.0 (+internship-research; contact: student@example.com)"
    )

    # --- Output -----------------------------------------------------------
    output_dir: Path = BASE_DIR / "output"
    logs_dir: Path = BASE_DIR / "logs"
    checkpoint_file: Path = BASE_DIR / "output" / "checkpoint.json"
    excel_filename: str = "companies.xlsx"
    csv_filename: str = "companies.csv"
    report_filename: str = "report.html"

    # --- Master list / freshness -------------------------------------------
    # master_list_file persists across runs (weeks apart) unlike
    # checkpoint_file, which is per-run resume state. stale_after_days is
    # how old last_seen has to be before `--recheck-stale` will pick a
    # company back up for re-crawling.
    master_list_file: Path = BASE_DIR / "output" / "master_list.json"
    stale_after_days: int = 30
    # How many consecutive failed rechecks before a company is flagged
    # "dead" instead of just "stale" (transient downtime tolerance).
    dead_after_failures: int = 2

    # --- JS-rendered career pages -----------------------------------------
    # Careers/internship pages that come back with zero static-HTML job
    # listings get one re-fetch through a headless Chromium (Playwright)
    # before being counted as "genuinely no openings". Off entirely if
    # Playwright/its browser binaries aren't installed - see utils.py's
    # PlaywrightRenderer.
    js_render_fallback: bool = True
    playwright_timeout_ms: int = 12000

    # --- Misc -----------------------------------------------------------
    log_level: str = "INFO"

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "ScraperConfig":
        """Load configuration from a YAML file, overlaying defaults."""
        cfg = cls()
        yaml_path = path or DEFAULT_CONFIG_PATH
        if yaml_path.exists():
            with open(yaml_path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            for key, value in data.items():
                if hasattr(cfg, key) and value is not None:
                    setattr(cfg, key, value)

        # Environment variable overrides (useful for CI / secrets-free deploys)
        env_level = os.getenv("SCRAPER_LOG_LEVEL")
        if env_level:
            cfg.log_level = env_level

        env_concurrency = os.getenv("SCRAPER_CONCURRENCY")
        if env_concurrency:
            cfg.concurrent_requests = int(env_concurrency)

        # SerpAPI key: environment variable always wins over config.yaml,
        # so nobody accidentally commits a real key into version control.
        env_serpapi_key = os.getenv("SERPAPI_KEY")
        if env_serpapi_key:
            cfg.serpapi_key = env_serpapi_key

        env_serpapi_budget = os.getenv("SERPAPI_MONTHLY_QUERY_BUDGET")
        if env_serpapi_budget:
            cfg.serpapi_monthly_query_budget = int(env_serpapi_budget)

        env_stale_days = os.getenv("SCRAPER_STALE_AFTER_DAYS")
        if env_stale_days:
            cfg.stale_after_days = int(env_stale_days)

        cfg.output_dir = Path(cfg.output_dir)
        cfg.logs_dir = Path(cfg.logs_dir)
        cfg.checkpoint_file = Path(cfg.checkpoint_file)
        cfg.master_list_file = Path(cfg.master_list_file)
        cfg.serp_cache_file = Path(cfg.serp_cache_file)

        cfg.output_dir.mkdir(parents=True, exist_ok=True)
        cfg.logs_dir.mkdir(parents=True, exist_ok=True)
        return cfg


_CONFIG_SINGLETON: Optional[ScraperConfig] = None


def get_config() -> ScraperConfig:
    """Return a cached, process-wide ScraperConfig instance."""
    global _CONFIG_SINGLETON
    if _CONFIG_SINGLETON is None:
        _CONFIG_SINGLETON = ScraperConfig.load()
    return _CONFIG_SINGLETON
