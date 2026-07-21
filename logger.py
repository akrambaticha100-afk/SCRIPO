"""
logger.py
=========
Central logging configuration. Provides a `get_logger(name)` factory that
writes to both the console and a rotating log file under `logs/`.

Also exposes a lightweight `RunStats` object used to track the summary
counters requested in the spec (companies discovered, crawled, emails
found, errors, retries, execution time).
"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config import get_config

_CONFIGURED = False


def _configure_root_logging() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return

    cfg = get_config()
    log_path = Path(cfg.logs_dir) / "scraper.log"

    root = logging.getLogger()
    root.setLevel(cfg.log_level)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)-20s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        log_path, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    root.addHandler(console_handler)
    root.addHandler(file_handler)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """Return a module-scoped logger, configuring handlers on first use."""
    _configure_root_logging()
    return logging.getLogger(name)


@dataclass
class RunStats:
    """Tracks summary counters for a scraping run."""

    start_time: float = field(default_factory=time.time)
    companies_discovered: int = 0
    companies_crawled: int = 0
    emails_found: int = 0
    errors: int = 0
    retries: int = 0
    js_renders: int = 0

    def elapsed_seconds(self) -> float:
        return time.time() - self.start_time

    def summary(self) -> str:
        return (
            f"Companies discovered : {self.companies_discovered}\n"
            f"Companies crawled    : {self.companies_crawled}\n"
            f"Emails found         : {self.emails_found}\n"
            f"Errors               : {self.errors}\n"
            f"Retries              : {self.retries}\n"
            f"JS renders (fallback): {self.js_renders}\n"
            f"Execution time (s)   : {self.elapsed_seconds():.1f}"
        )
