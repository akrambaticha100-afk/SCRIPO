# AGENTS.md — Co-Authoring Guidelines for SCRIPO

## Project Overview
SCRIPO discovers Moroccan tech companies (via SerpAPI Google Maps + Google Search with a 14-day disk cache in `output/serp_cache.json`), crawls their public websites (`aiohttp` + `BeautifulSoup` + optional Playwright fallback for SPA career pages), scores internship leads (`0-100` `lead_score` + `1-5` `InternshipScore`), persists cross-run state in `output/master_list.json`, and exports `output/report.html`, `output/companies.xlsx`, and `output/companies.csv`.

## Guardrails
- **Secrets & generated files:** Never stage or commit `.env`, API keys, `output/*.json`, `output/*.xlsx`, `output/*.csv`, `output/*.html`, or `logs/*`.
- **Ethical crawling:** Never bypass logins, CAPTCHAs, or `robots.txt`. Only extract publicly available business contact and job-posting data.
- **SerpAPI quota:** Free tier is 250 searches/month. Prefer `--max-queries N` when live-testing, or `--export-only` when testing `report.py` / `export.py` changes (0 credits). Unit tests in `tests/` must stay 100% offline with `serp_cache_days = 0` or `tmp_path`.
- **HTML safety:** Scraped company names, snippets, and job titles are untrusted input. In `report.py`, render scraped text via `textContent` (never `innerHTML`), allow only `http(s)` hrefs, and keep `</` escaped inside embedded JSON.

## Verification Checklist Before Committing
1. Run `python -m pytest tests -q` and ensure every test passes.
2. Check `git status` and `git diff` to verify `.env` and `output/` artifacts are untracked/ignored.
3. Include clear commit messages (and `Co-Authored-By:` trailers when co-authoring commits).
