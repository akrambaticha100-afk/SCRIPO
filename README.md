# Morocco Company Scraper

Automatically discover Moroccan tech companies (Rabat, Salé, Technopolis,
Casablanca, Mohammedia, Kénitra) and collect **publicly available**
business contact information — built to help students find internship
(stage/PFE/PFA) opportunities.

> ⚖️ **Ethical use only.** This tool only collects information that is
> already public (company websites, public LinkedIn company pages, etc).
> It respects `robots.txt`, does not bypass logins or CAPTCHAs, and skips
> any site that blocks automated access. See [Constraints](#constraints).

---

## Features

- 🔎 **Automatic discovery** via DuckDuckGo/Bing search across every
  city × industry combination — no hardcoded company list.
- 🕷️ **Async crawler** (aiohttp + BeautifulSoup) that follows internal
  links (contact, about, careers, internship pages) up to a configurable
  depth, with retries, timeouts, and per-host rate limiting.
- 📧 **Email extraction & validation** — finds `contact@`, `hr@`,
  `jobs@`, `careers@`, `internship@`, `recrutement@`, `support@`,
  `admin@`-style addresses, deduplicates, normalizes, and filters fakes.
- ☎️ Moroccan phone number extraction.
- 🔗 Social links: LinkedIn company page, Facebook, Instagram.
- 🧠 **Technology & internship keyword detection** (Python, Laravel,
  Django, React, AWS, Docker, "Stage", "PFE", "Alternance", etc).
- ⭐ **Internship Probability scoring** (1–5 stars) with a plain-language
  reason for every company.
- 📊 Exports to `companies.xlsx` (styled, filterable) and `companies.csv`.
- 💾 Checkpoint/resume — interrupt the crawl any time and pick up where
  you left off with `--resume`.
- 📈 Progress bars, structured logging, and a run summary.

---

## Project Structure

```
morocco-company-scraper/
├── app.py               # Entrypoint / orchestrator
├── crawler.py            # Async site crawler
├── search.py              # Search-engine based discovery
├── extractor.py           # HTML -> structured data extraction
├── company.py              # Company dataclass + scoring logic
├── linkedin.py              # Public LinkedIn company URL helpers
├── export.py                # Excel / CSV export
├── email_validator.py        # Email syntax validation & dedup
├── config.py                  # Config loader (YAML + env)
├── logger.py                   # Logging + run statistics
├── utils.py                     # Phones, robots.txt, rate limiter, checkpoints
├── requirements.txt
├── config.yaml
├── output/                       # companies.xlsx / companies.csv / checkpoint.json
├── logs/                          # scraper.log
└── tests/                          # pytest unit tests
```

---

## Installation

```bash
git clone <this-repo-url> morocco-company-scraper
cd morocco-company-scraper

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt

# Optional, only needed if you extend the crawler to use Playwright
# for JS-heavy sites:
playwright install chromium
```

---

## Configuration

Edit `config.yaml` to change target cities, industries, crawl depth,
concurrency, or output filenames:

```yaml
cities:
  - Rabat
  - Casablanca
industries:
  - Software Development
  - Cybersecurity
max_crawl_depth: 2
max_pages_per_site: 12
concurrent_requests: 8
```

Environment variable overrides (optional, see `.env.example`):

| Variable               | Purpose                          |
|-------------------------|-----------------------------------|
| `SCRAPER_LOG_LEVEL`      | `DEBUG` / `INFO` / `WARNING`      |
| `SCRAPER_CONCURRENCY`     | Overrides `concurrent_requests`   |

---

## Running

```bash
# Full run using config.yaml
python app.py

# Quick smoke test — limit to 10 search queries
python app.py --max-queries 10

# Discovery only, skip crawling (fast dry run)
python app.py --max-queries 20 --no-crawl

# Resume an interrupted run from the last checkpoint
python app.py --resume

# Use a custom config file
python app.py --config my_config.yaml
```

Outputs land in `output/companies.xlsx` and `output/companies.csv`.
Logs are written to `logs/scraper.log` and echoed to the console.

---

## Example Output (Excel columns)

| Company | Website | City | Industry | Email | Phone | LinkedIn | Careers | Facebook | Instagram | Internship Probability | Technologies | Notes | Date Crawled |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Acme Tech | https://acmetech.ma | Rabat | Software Development | hr@acmetech.ma | +212522123456 | linkedin.com/company/acmetech | acmetech.ma/careers | | | ★★★★☆ | Python; Django; AWS | internship-related terms found (pfe, stage); dedicated careers page detected | 2026-07-13 |

---

## Running Tests

```bash
pytest tests/ -v
```

---

## Troubleshooting

| Issue | Likely Cause | Fix |
|---|---|---|
| No companies discovered | Search engines are rate-limiting/blocking your IP | Lower `search_delay_seconds` increase, reduce `max_results_per_query`, or wait and retry |
| Many `Failed to fetch` warnings | Site blocks bots or is behind Cloudflare | Expected — the scraper skips protected sites per its ethical constraints |
| Excel file won't open | Run interrupted mid-export | Re-run `python app.py --resume`; the writer always writes a fresh file on success |
| Very few emails found | Company hides contact info behind a form/JS widget | Expected for JS-heavy SPA sites; consider extending `crawler.py` with Playwright rendering |
| `ModuleNotFoundError` | Dependencies not installed | Re-run `pip install -r requirements.txt` inside your virtualenv |

---

## Screenshots

_placeholder — add screenshots of `companies.xlsx` and console output here._

```
[ progress bar screenshot ]
[ excel output screenshot ]
```

---

## Constraints

This project intentionally **does not**:

- Bypass authentication, CAPTCHAs, or other technical protections.
- Scrape private LinkedIn profile data or any non-public information.
- Ignore `robots.txt` (crawler respects it by default; see `respect_robots_txt`).
- Attempt to evade anti-bot protections — sites that block automated
  access are simply skipped.

Always confirm you are complying with each target site's Terms of Use
before running large-scale crawls.

---

## License

MIT — see [LICENSE](LICENSE).
