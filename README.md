# SCRIPO — Moroccan Tech Internship Discovery & Outreach Engine

[![Tests](https://github.com/akrambaticha100-afk/SCRIPO/actions/workflows/tests.yml/badge.svg)](https://github.com/akrambaticha100-afk/SCRIPO/actions/workflows/tests.yml)

**SCRIPO** discovers Moroccan tech companies across Casablanca, Rabat, Technopolis, Salé, Mohammedia, and Kénitra, crawls their public websites and career pages, ranks every company on a **0–100 Lead Score**, and generates an interactive **HTML Outreach Cockpit** (`output/report.html`) plus a 3-sheet **Excel workbook** (`output/companies.xlsx`).

Built to turn PFE / PFA / internship hunting from manual tab-surfing into a structured, high-signal outreach pipeline.

> **Ethical & public-only:** SCRIPO collects strictly public business contact data, honors `robots.txt` by default, never logs into gated platforms, and skips sites behind bot walls or CAPTCHAs.

---

## Highlights

- **Dual SerpAPI Discovery + Disk Cache:** Queries **Google Maps** (`engine=google_maps` with GPS anchors per Moroccan city for verified business websites, phone numbers, addresses, and ratings) alongside **Morocco-localized Google Search** (`gl=ma`), with graceful fallback to DuckDuckGo/Bing. Responses are cached in `output/serp_cache.json` for 14 days so repeated runs burn **0 API credits**.
- **Weighted Round-Robin City Sampling:** Configurable city weights (`Casablanca: 0.6`, `Rabat: 0.4` + light coverage on satellite tech hubs) interleaved across queries so even short `--max-queries` runs sample cities proportionally.
- **Async Site Crawler + Playwright SPA Fallback:** Prioritizes `/contact`, `/carrieres`, `/recrutement`, and `/stages` pages with per-host rate limiting, non-blocking `robots.txt` checks, and automatic headless Chromium re-rendering when a career page is an empty JS shell.
- **High-Precision Extraction:**
  - Parses `schema.org/JobPosting` JSON-LD, anchor job titles, and static heading/bullet openings.
  - Recovers `mailto:`, Cloudflare `data-cfemail` XOR-protected addresses, and `[at]`/`[dot]` obfuscated emails while rejecting placeholders, Sentry/Wix telemetry domains, and JS/CSS asset strings.
  - Word-boundary tech stack detection (eliminating false positives such as `WhatsApp` -> `SAP` or French *point de vue* -> `Vue.js`).
  - Canonical `+212` Moroccan phone normalization and clean brand-name extraction (`JSON-LD Organization` -> `og:site_name` -> domain-matched `<title>` segment).
- **0–100 Lead Score + 1–5 Star Rating:** Separates companies actively advertising internships with a reachable HR/recruitment email from generic mentions.
- **Persistent Cross-Run Master Store:** `output/master_list.json` accumulates companies across runs (deduplicating `www.` and apex domains) and tracks freshness (`active` / `stale` / `dead`) via `--recheck-stale`.
- **Interactive HTML Outreach Cockpit (`output/report.html`):**
  - Search by company, tech stack, role, or personal note; filter by city, industry, direct email, or active internship offers.
  - **1-Click Gmail & Mail App Drafts** pre-filled in French and tailored to the company's actual internship posting and detected stack.
  - **Built-in Application CRM** (`To contact`, `Shortlisted`, `Applied`, `Interview`, `Skipped` + private notes) persisted in `localStorage` with 1-click **Tracker CSV** export.
- **3-Sheet Excel Workbook (`output/companies.xlsx`):** Styled `Leads` table with conditional-formatting data bars and clickable `mailto:`/web links, a dedicated `Openings` sheet (one row per position), and an executive `Summary` sheet.

---

## Project Layout

```text
SCRIPO/
├── app.py               # CLI entrypoint & async orchestrator
├── search.py            # Google Maps + Google Web (SerpAPI + disk cache) + fallbacks
├── crawler.py           # Async BFS site crawler + Playwright SPA career fallback
├── extractor.py         # Emails (incl. Cloudflare cfemail), jobs, clean names, stack
├── company.py           # Company model, 1–5 star score, and 0–100 Lead Score
├── master_list.py       # Cross-run master store & stale/dead lead lifecycle
├── report.py            # Self-contained HTML Outreach Cockpit generator
├── export.py            # 3-sheet Excel workbook (Leads / Openings / Summary) + CSV
├── email_validator.py   # Email de-artifacting, validation & placeholder filtering
├── linkedin.py          # Public LinkedIn company URL normalization
├── utils.py             # +212 phone parser, async robots.txt, rate limiter, Playwright
├── config.py            # Typed config loader (config.yaml + .env overrides)
├── config.yaml          # Default cities, weights, industries, and crawl settings
└── tests/               # Offline pytest suite (98 unit & regression tests)
```

---

## Quick Start

```bash
git clone https://github.com/akrambaticha100-afk/SCRIPO.git
cd SCRIPO

python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt

# Optional: enables headless Chromium fallback on JS-only career pages
playwright install chromium
```

Create a `.env` file from `.env.example` and add your [SerpAPI](https://serpapi.com/) key (free tier includes 250 searches/month):

```ini
SERPAPI_KEY=your_serpapi_key_here
```

---

## Usage

```bash
# Quick discovery + crawl run (uses at most 10 queries; cached for 14 days)
python app.py --max-queries 10

# Full run across all configured cities & industries
python app.py

# Regenerate HTML / Excel / CSV from the existing master list (0 API credits)
python app.py --export-only

# Re-verify companies not seen in the last 30 days
python app.py --recheck-stale 30 --max-queries 0

# Resume an interrupted crawl from output/checkpoint.json
python app.py --resume
```

After running, open **`output/report.html`** in any browser to filter leads, launch pre-filled Gmail drafts, and track your applications, or open **`output/companies.xlsx`** in Excel.

---

## Testing

All tests are offline and mocked (0 network calls, 0 API credits):

```bash
python -m pytest tests -v
```

---

## License

MIT — see [LICENSE](LICENSE).
