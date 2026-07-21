# STATUS.md — Morocco Company Scraper: Current State

Read this before making further changes. This supersedes all prior
HANDOFF.md/STATUS.md content — the project has evolved a lot since any
earlier version of this file. If an older HANDOFF.md still exists
alongside this one, ignore it; this file is authoritative.

## What this project does

Discovers Moroccan tech companies (via SerpAPI + Bing/DuckDuckGo
scraping), crawls their public websites, extracts contact info and
internship signals, scores internship probability, exports to
`companies.xlsx` / `companies.csv`. Built for AKRAM, a 3rd-year EMSI
Rabat student (IIR track) doing a PFA/PFE internship search.

## Current status: WORKING END-TO-END

Last verified run (`python app.py --max-queries 10`): discovers ~12-25
real companies per run (down from ~13-15 directory/listicle false
positives per run before recent fixes - see below), exports clean
CSV/XLSX with populated Email/Careers/Internship Listings columns.

## Architecture (unchanged from original build)

- `app.py` - CLI entrypoint, orchestrates search -> crawl -> export,
  handles `--max-queries`, `--resume`, `--no-crawl` flags. Calls
  `load_dotenv()` at import time so `.env` (SERPAPI_KEY) is picked up
  automatically.
- `search.py` - `SearchEngine` class wraps SerpAPI (primary), Bing
  scraping, DuckDuckGo HTML/Lite scraping (fallbacks). `build_queries()`
  generates city x industry query combos. `discover_company_urls()`
  yields deduped `SearchResult`s tagged with city/industry.
- `crawler.py` - `SiteCrawler.crawl()` does breadth-first crawl of one
  company's site (homepage -> discovered links, prioritized by category:
  contact/careers/internship first), respects robots.txt (async, with
  timeout - see fixes below), rate-limits per host.
- `extractor.py` - `extract_from_html()` pulls emails, phones, LinkedIn,
  tech stack, internship keywords, and structured job listings from a
  single page's HTML.
- `company.py` - `Company` dataclass (one row = one company),
  `InternshipScore` (1-5 star heuristic scoring), `best_email()` (picks
  ONE primary email per company).
- `email_validator.py` - email regex extraction + validation, filters
  placeholder/fake/image-asset false positives.
- `export.py` - writes CSV + XLSX with the `COLUMNS` list.
- `config.py` - `ScraperConfig` dataclass, loads `config.yaml` + env vars.
- `utils.py` - `RobotsChecker`, `HostRateLimiter`, `classify_link()`,
  `guess_career_urls()`, phone extraction.

## Fixes/upgrades applied this conversation, in order

1. **SerpAPI integration** (`search.py`, `config.py`) - primary search
   engine now, since Bing scraping hits a Cloudflare Turnstile bot-wall
   (rule CC1427) and DuckDuckGo soft-blocks (HTTP 202) under repeated
   automated traffic. Key stored in `.env` as `SERPAPI_KEY` (already
   populated in this project's `.env` - **has been shared in this chat
   log, rotate it on the SerpAPI dashboard if this project is ever made
   public**). Free tier: 250 searches/month. `serpapi_monthly_query_budget`
   config field just logs a warning past budget, never blocks.
   - IMPORTANT: SerpAPI's `bing` engine does NOT support a `mkt` or `cc`
     param for Morocco (`fr-MA`/`MA` both get rejected as "unsupported").
     We send NEITHER param now - the query text itself already says
     "Maroc" explicitly, which is enough. Do not re-add mkt/cc without
     verifying against SerpAPI's actual supported values first.

2. **Bing redirect decoding fixed** (`_unwrap_bing_redirect` in
   `search.py`) - correctly decodes `bing.com/ck/a?...&u=a1<base64url>`
   wrapped links. Doesn't fix the underlying Turnstile block, just means
   Bing scraping isn't silently broken on top of being blocked.

3. **RobotsChecker hang fixed** (`utils.py`, `crawler.py`) - Python's
   `urllib.robotparser.read()` is a BLOCKING call with no timeout, and
   was being called directly on the asyncio event loop. A single
   unresponsive server would freeze the ENTIRE crawl (all concurrent
   workers), not just that one task. Fixed by running it in a thread
   executor wrapped in `asyncio.wait_for()` with an 8s timeout.
   `can_fetch()` is now `async` - `crawler.py`'s one call site awaits it.

4. **Directory/listicle filtering** (`search.py`) - `BLOCKED_DOMAINS`
   (exact domain list) + new `BLOCKED_DOMAIN_KEYWORDS` (substring match,
   catches country-TLD variants like `glassdoor.co.in` that an exact
   `glassdoor.com` entry wouldn't catch) + expanded `LISTICLE_TITLE_MARKERS`.
   Removed ~13 directory/aggregator sites per run (intently.co,
   pages-maroc.com, telecontact.ma, infobel.ma, aeroleads.com,
   kerix.net, marocannuaire.org, yellowpages.ma, annuaire-gratuit.ma,
   semfirms.com, expat.com, cybo.com, glassdoor.co.in). Verified against
   real leaked rows from production output - see
   `tests/test_search_serpapi.py::test_looks_like_company_site_blocks_observed_directory_leaks`
   for the exact regression cases; if more leaks are found later, add
   them there too.

5. **Better internship-page detection** (`extractor.py`, `utils.py`,
   `crawler.py`):
   - JSON-LD `JobPosting` structured data parsing (highest confidence).
   - Anchor-link text that looks like a real job title (filters nav
     noise like "Nos offres").
   - NEW: plain-text heading/list-item scan (`<h1-h4>`, `<li>`,
     `<strong>`, `<b>`) for job titles that aren't wrapped in a link at
     all - common on small agency sites with static HTML job lists. Only
     runs on pages already classified `careers`/`internship` (passed via
     new `page_category` param on `extract_from_html()`) to avoid false
     positives on generic pages.
   - `guess_career_urls()` - tries 6 common paths (`/carrieres`,
     `/careers`, `/emploi`, `/recrutement`, `/stages`, `/jobs`) directly
     after homepage load, catching JS-rendered nav menus.
   - Confirmed working: inovat.ma went from 0 -> 2 open positions,
     CRYSTAL IT from 0 -> 3, after this fix (compared across two runs
     uploaded by the user).

6. **Scoring rebalanced** (`company.py`) - actual internship listings
   (+3) now weighted far above bare keyword mentions (+1). New export
   columns: "Open Positions" (count), "Internship Listings" (titles).

7. **Facebook/Instagram removed** entirely (extraction, Company fields,
   export columns) - only LinkedIn kept, per user request.

8. **Single primary email per company** - new `best_email()` method on
   `Company` picks ONE address (same-domain > role-prefix like hr@/jobs@
   > contact@/info@ > anything else) for the `Email` column. Full set
   still available in new `All Emails Found` column.

9. **Email quality fixes** (`email_validator.py`):
   - Strips `u003e`-style leftover JS unicode-escape artifacts
     (`\u003e` -> `>` that lost its backslash during text extraction,
     commonly prefixing an otherwise-valid email).
   - Rejects placeholder local-parts (john, jane, example, test, etc.)
     and domains (company.com, acme.com, etc.).
   - NEW: rejects generic placeholder domain LABELS regardless of TLD -
     if a domain's first label is a bare noun like "entreprise",
     "societe", "company", "domaine" (e.g. `vous@entreprise.ma`,
     `you@company.ma` - contact-form placeholder text that got scraped),
     it's rejected no matter what TLD it's paired with. See
     `_PLACEHOLDER_DOMAIN_LABELS` in `email_validator.py`.

## Test suite status

`pytest tests/ -q` -> **81 passed**, all mocked/offline, no live network
or real API key needed. Test files:
- `test_company.py` - scoring, merge, best_email(), to_row()
- `test_company_name_extraction.py` - JSON-LD Organization / og:site_name
  / domain-matched title segment / domain fallback, incl. real regression
  cases from the user's own output
- `test_city_weighting.py` - weighted query volume per city (primary vs
  light coverage)
- `test_email_validator.py` - cleaning, artifacts, placeholders
- `test_job_extraction.py` - JSON-LD, link-based, text-based job titles
- `test_robots_checker.py` - timeout/hang regression tests
- `test_search_serpapi.py` - SerpAPI mocking, Bing redirect unwrap,
  directory/listicle filtering (includes real leaked-URL regression cases)
- `test_master_list.py` - master list persistence, staleness, dead-marking
- `test_js_render_fallback.py` - Playwright fallback trigger conditions
  and graceful degradation when Playwright isn't installed
- `test_utils.py` - pre-existing, untouched

Run `pytest tests/ -q` after ANY change before re-zipping and handing
back to the user - this has caught real regressions multiple times this
conversation (e.g. a test using an example domain that itself became
invalid after a filter was tightened).

## Known remaining limitations / open threads

- **JS-rendered career pages — FIXED this session.** See "Next planned
  upgrade" below for details. One residual limitation: it only fires
  on pages the crawler already classified `careers`/`internship`
  (from URL/anchor text or the `guess_career_urls()` path list) - a
  fully client-side-rendered homepage whose careers link itself is
  JS-only nav wouldn't be discovered as a link at all (this is a
  separate, deeper problem than page-content rendering).
- **DuckDuckGo scraping** still soft-blocks under repeated runs in a
  short window (IP-based throttling, not fixable in code). Harmless
  now since SerpAPI is the reliable primary path.
- **Bing scraping** still hits the Turnstile wall every time. Kept as a
  free fallback but contributes ~0 results. Also harmless given SerpAPI.
- User is on a 20-queries/month mental budget but SerpAPI free tier is
  actually 250/month - a `--max-queries 10` test run burns ~6-9 SerpAPI
  calls (not all 10 queries reach SerpAPI if e.g. it's not configured
  for a given engine order). Full unthrottled run across all
  cities/industries (~132 queries) would burn significantly more -
  worth `--max-queries` capping intentionally per session, or checking
  actual usage on the SerpAPI dashboard if the user wants to run large
  batches.
- User has NOT yet asked to remove the Bing/DuckDuckGo scraping paths
  entirely - they're still in the engine list as free fallbacks. If
  SerpAPI usage becomes a concern, consider whether keeping them adds
  value or just adds noise/log spam at this point.

## Next planned upgrade (not started)

User picked these two priorities for "upgrade the scraper" this
session and BOTH are now done:
- [x] Better internship-page detection
- [x] Quality/priority scoring

Also now done (this conversation, most recent changes):
- [x] **Master list across runs** + **freshness tracking**, built
  together since freshness needs a persistent list to check against.
  New module `master_list.py` (`MasterListStore`):
  - `output/master_list.json` persists across ALL runs (unlike
    `output/checkpoint.json`, which is per-run resume state and still
    works exactly as before). Every run merges its results into it -
    new companies added, previously-seen ones get data refreshed and
    `last_seen` bumped. Nothing is ever dropped just because one run's
    queries didn't re-surface it.
  - `Company` gained `first_seen`, `last_seen`, `status`
    (new/active/stale/dead), `recheck_failures` fields, plus
    `mark_recheck_failed()` and `refresh_status()` methods. `merge()`
    now also reconciles these (earliest first_seen, latest last_seen,
    status->active, failures reset to 0 - see company.py).
  - New CLI flags on `app.py`:
    - `--recheck-stale [DAYS]` - pull companies from the master list
      whose `last_seen` is older than DAYS (defaults to
      `cfg.stale_after_days`, 30) and re-crawl them alongside this
      run's normal discovery. A failed recheck marks the company
      "stale"; `dead_after_failures` (2, in config.yaml) consecutive
      failures marks it "dead" so it stops being retried every run
      (still shows in output, just flagged). A dead company comes back
      to "active" automatically if a later crawl succeeds.
    - `--recheck-limit N` (default 50) - caps rechecks per run so a
      large master list doesn't turn every run into a full re-crawl.
    - `--this-run-only` - export only this run's companies (old
      behavior); default now exports the FULL master list.
    - `--no-master-list` - fully isolated single-run mode, skips
      reading/writing master_list.json entirely.
  - `export.py` gained "Status", "First Seen", "Last Seen" columns.
  - `config.py`/`config.yaml` gained `master_list_file`,
    `stale_after_days` (30), `dead_after_failures` (2).
  - New `tests/test_master_list.py` (10 tests) covers save/load
    round-trip, corrupt-file handling, merge semantics, staleness
    detection/ordering/limit, dead-marking, and resurrection-on-success.
    Full suite now **59 passed**.
  - Not yet exercised against a real multi-week gap in production - the
    logic is tested but the user hasn't run this across actual separate
    sessions weeks apart yet. Worth confirming after their next couple
    of real runs that `master_list.json` is growing/updating as
    expected and stale/dead counts look sane.

Also now done (this conversation, most recent change - data quality
follow-up requested after the master-list work above):
- [x] **JS-rendered career pages** (`utils.py`, `crawler.py`,
  `config.py`/`config.yaml`, `app.py`, `logger.py`):
  - New `PlaywrightRenderer` (`utils.py`) launches headless Chromium
    ONCE per run (not per page) and reuses it. If Playwright/its
    browser binaries aren't installed, `start()` fails once, logs a
    single warning, and every `render()` call after that returns
    `None` immediately - rest of the crawl is unaffected.
  - `SiteCrawler.crawl()` (`crawler.py`): after the static HTML fetch
    + extraction on a page already classified `careers`/`internship`,
    if `result.job_listings` came back empty, re-fetch that one URL
    through the renderer and re-extract. Only replaces `result` if the
    rendered version actually found listings the static one missed.
    Never fires on non-careers pages or when static extraction already
    found something - keeps the (slow) browser fetch rare.
  - New config: `js_render_fallback` (default `True`),
    `playwright_timeout_ms` (12000) in `config.py`/`config.yaml`. New
    CLI flag `--no-js-render` on `app.py` to disable per-run.
  - New `RunStats.js_renders` counter (`logger.py`), shown in the run
    summary printout.
  - Renderer is created once in `run()` and closed after the crawl
    session block, before the checkpoint save.
  - New `tests/test_js_render_fallback.py` (5 tests): renderer invoked
    only on empty-listing careers/internship pages, not invoked when
    static HTML already has listings, not invoked on non-careers
    pages, old no-renderer behavior preserved, and graceful
    degradation when Playwright itself can't be imported. Full suite
    now **64 passed**.
  - **Still requires `playwright install chromium` to be run once** on
    the user's machine (browser binaries aren't bundled by `pip
    install playwright` alone) - flag this if they report the fallback
    never triggering / a "Playwright unavailable" warning in logs.
  - Not yet verified against a real site the user knows has a
    JS-rendered career page - worth confirming on their next live run
    that `js_renders` in the summary is > 0 for at least one company
    and that previously-0 "Open Positions" companies start showing
    real counts.

Also now done (this conversation, most recent change - data quality
follow-up after the JS-render fallback above, found by inspecting the
user's actual `companies.xlsx` output):
- [x] **Clean company names** (`extractor.py`, `crawler.py`):
  - Raw `<title>` tags were being used verbatim as `Company.name`,
    producing garbage like "Best Cybersecurity Services in Rabat |
    Two7Square", "Accueil - NOMATIS", "Informaticien sur RABAT" instead
    of the actual brand name.
  - New `_extract_company_name()` pipeline in `extractor.py`, in order
    of confidence: (1) JSON-LD `Organization`/`LocalBusiness` `name`,
    (2) `og:site_name` meta tag, (3) the `<title>` segment (split on
    `| - – — :`) that shares the most characters with the site's own
    domain label, (4) a domain-derived fallback (e.g. `itrabat.ma` ->
    "Itrabat") when the title is a pure marketing descriptor with no
    domain match at all.
  - New `ExtractionResult.company_name` field, kept separate from the
    existing raw `.title` (still populated, just no longer used for
    the company name).
  - `crawler.py` now sets `company.name` from `result.company_name`
    instead of `result.title`, and re-trusts the homepage's own name
    over whatever a subpage set first (subpages sometimes have even
    noisier titles than the homepage).
  - New `tests/test_company_name_extraction.py` (6 tests) - includes
    the exact 8 real `<title>` strings observed in the user's own
    export as regression cases. Full suite now **69 passed**.
  - Verified against all 9 non-domain-fallback companies in the
    user's uploaded `companies.xlsx`; every one now resolves to the
    correct brand name.
  - **Follow-up fix (same session, after user re-ran and re-uploaded):**
    the JSON-LD Organization / og:site_name candidates were being
    trusted verbatim, which missed two real cases in the re-run output:
    a WordPress default install leaking "My Site 1" into og:site_name
    (worse than the domain fallback), and og:site_name/JSON-LD name
    fields themselves containing an unstripped tagline ("Modcod |
    Keeping you Securely Connected", HCLTech's og:site_name being the
    entire stuffed page title). `_clean_name_candidate()` now runs
    every candidate - not just the raw `<title>` - through placeholder
    rejection (`_is_placeholder_name()`, regex list incl. "My Site N",
    "Untitled", "Default Site", "Just Another WordPress Site") and the
    same domain-matched segment-splitting. 3 more regression tests
    added (`test_rejects_wordpress_placeholder_site_name`,
    `test_cleans_tagline_stuck_onto_jsonld_org_name`,
    `test_cleans_stuffed_og_site_name_matching_full_title`). Full
    suite now **72 passed**.

Also now done (this conversation, most recent change - user asked to
weight search volume toward Casablanca, ~60/40 vs Rabat, keeping the
other 4 cities at light coverage rather than dropping them):
- [x] **Weighted city search volume** (`search.py`, `config.py`,
  `config.yaml`):
  - New `cfg.city_weights: Dict[str, float]` (default
    `{"Casablanca": 0.6, "Rabat": 0.4}`). Any city listed here is
    "primary": full industry coverage, with a query-template count
    proportional to its weight (5 templates total in the new
    `QUERY_TEMPLATES` list in `search.py` - default weights give
    Casablanca `round(0.6*5)=3` templates, Rabat `round(0.4*5)=2`, a
    3:2 = 60:40 query-count ratio between them) and all 4
    `DIRECTORY_QUERIES`.
  - Any city in `cfg.cities` NOT listed in `city_weights` (Salé,
    Technopolis, Mohammedia, Kénitra with the defaults) gets "light
    coverage" instead: just the first `cfg.light_coverage_industries`
    (default 2) industries, 1 query template, 1 directory query - so
    they still surface some results without diluting the primary
    60/40 split.
  - Verified actual query-volume distribution on the real
    `config.yaml` (6 cities, 9 industries): Casablanca 31 queries
    (47.7% of all queries, 58.5% of the Casablanca+Rabat pair), Rabat
    22 (41.5% of the pair), the other 4 cities 3 each (4.6%) - close
    to the requested ~60/40 while keeping every city represented.
  - New `tests/test_city_weighting.py` (5 tests). Full suite now
    **77 passed**.
  - To retarget later (e.g. back to even coverage, or a different
    city pair/ratio), just edit `city_weights` in `config.yaml` - no
    code change needed. Setting every city's weight equal (like
    `{"Rabat": 1.0, "Salé": 1.0, ...}` for all of them) reproduces the
    old uniform-coverage behavior.
  - **Follow-up fix (same session, after user asked "where is
    Casablanca?" on a re-uploaded export showing 11/11 companies from
    Rabat, zero from Casablanca):** `build_queries()` emitted queries
    grouped by city, in `cfg.cities` list order (`Rabat` listed
    *before* `Casablanca`). A capped run (`--max-queries N` - common
    for a quick test) exhausted all of Rabat's ~22 queries before ever
    reaching Casablanca's, regardless of the 60/40 weighting. Fixed
    with a weighted round-robin interleave (`emitted/target` ratio,
    picks whichever city is furthest behind its fair share next) so
    ANY prefix of the query list - not just the full list - samples
    close to the target city ratio. Verified: a 10-query prefix now
    includes all 6 cities; a 12-query prefix already favors Casablanca
    over Rabat correctly. 2 new tests
    (`test_queries_are_interleaved_not_grouped_by_city`,
    `test_truncated_prefix_still_favors_casablanca_over_rabat`).
  - **Second follow-up fix, same investigation:** that re-uploaded
    export also showed HCLTech's name reverted to the old unclean
    `"HCLTech Morocco: Supercharging Progress | AI, Engineering and
    Cloud"` despite the earlier name-cleaning fix. Root cause:
    `Company.merge()` (`company.py`) never updated `.name` - a company
    already sitting in `output/master_list.json` keeps whatever name
    it was first crawled with, forever, even after a name-extraction
    improvement ships. `merge()` now does `self.name = other.name or
    self.name` - a fresh crawl's cleaned name replaces the stored one
    (falls back to keeping the old name only if the new crawl produced
    none at all, e.g. a bookkeeping merge after a failed fetch). 2 new
    tests (`test_company_merge_refreshes_stale_name_with_new_crawls_name`,
    `test_company_merge_keeps_old_name_if_new_crawl_has_none`).
  - **Practical implication for the user:** run WITHOUT `--max-queries`
    (or with a larger cap, 65+ for the current config) to get the full
    weighted city spread; and existing entries in
    `output/master_list.json` will pick up corrected names
    automatically the next time each company is re-crawled or
    rechecked (`--recheck-stale`) - no need to delete the master list.
  - Full suite now **81 passed**.

Other upgrade ideas discussed but NOT yet built (from earlier in this
conversation, still relevant if the user wants to continue):
- LinkedIn integration (richer company page data / hiring signals)
- Semi-automated application draft generator (discussed and explicitly
  scoped down from full auto-apply, which was correctly declined as a
  ToS/quality risk - see chat history if resuming that thread)

## Reminder: rotate the SerpAPI key

The key in `.env` (`SERPAPI_KEY=9513148803...`) has been shared in this
chat log more than once now. Rotate it on the SerpAPI dashboard before
this project is ever made public (repo, zip, screenshot).

## Environment

- Windows 11, PowerShell, Python 3.14, `pip install --user`.
- Project has moved locations across the conversation (OneDrive path
  changed a few times) - always confirm current working directory with
  the user rather than assuming a path from earlier in the chat.
- `pip install -r requirements.txt --user` after unzipping.
- `playwright install chromium` once, to enable the JS-rendered career
  page fallback (optional - the scraper runs fine without it, just
  misses JS-only job listings; logs one warning if skipped).
- Run: `python app.py --max-queries 10` for a quick test,
  `python app.py` for a full run, `python app.py --resume` to continue/
  re-export an interrupted run using its checkpoint.json.
- **Always re-zip and hand back the WHOLE project folder** after
  changes, not individual files - this user has been burned before by
  partial-file handoffs creating version-mismatch confusion. Clean
  `__pycache__`/`.pytest_cache`/`logs/*.html`/`output/*` before zipping.
