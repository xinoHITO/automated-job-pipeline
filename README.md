# Automated Job Pipeline

**Config-driven job discovery and AI-assisted application pipeline.**
Scrape job postings across multiple platforms into a local SQLite database, let Gemini read where each job can really be done from, filter them per candidate profile with a rule-based scoring engine, and generate tailored cover letters with LLMs — all from declarative JSON configuration.

[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-ready-blue.svg)](#docker)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-green.svg)](#api)
[![Tests](https://img.shields.io/badge/tests-pytest-yellow.svg)](#running-tests)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## Why this exists

Job hunting is repetitive: visit the same boards daily, read every posting, discard 90% of them, and rewrite the same cover letter over and over. This pipeline automates the entire loop in two stages:

**Stage 1 — Scrape (shared by all profiles)**

1. **Discover** — crawls every configured job board.
2. **Store** — skips old or already-seen postings and saves the new ones to SQLite (`db/scraped_jobs.db`).
3. **Enrich** — Gemini reads each new posting to find its real location constraints (countries, regions, timezone).

**Stage 2 — Run (once per profile)**

4. **Filter** — scores the stored jobs against a profile's hiring rules (title gates, description keywords, location).
5. **Apply** — optionally writes a tailored cover letter per match, grounded in that profile's resume and portfolio.
6. **Deliver** — exports the matches to Notion and sends a Discord notification.

Because scraping and filtering are decoupled, the same scraped data can be filtered for several job-search targets (e.g. "Unity developer" and "Python backend") without hitting the job boards twice.

---

## Key features

- **Multi-engine scraping**: static sites via `requests` + `BeautifulSoup`, JavaScript-rendered SPAs via async **Playwright** with automated interactions (button clicks, modals, pagination).
- **Deep crawling**: visits each posting's detail page to extract the full description and posting date.
- **SQLite persistence + dedup**: posting-age cutoff and an in-memory dedup index (URL, and title + company + date) loaded from SQLite, so known jobs are skipped before spending resources on deep crawls.
- **Multi-profile filtering**: each profile in `profiles/<name>/` has its own hiring rules, documents and cover letter template. Pick one with `--profile`.
- **Rule-based scoring engine**: instant-win / target / exclude title keywords, weighted description keyword rules with caps, a required score, and location rules. Keywords are matched on word boundaries (so "java" doesn't match "javascript").
- **AI location check**: after scraping, Gemini reads each new posting (or opens its URL when no description was scraped) to find where the job can *really* be done from — e.g. a "Global" card that is Germany-only, or a "Remote - US" card that accepts any country in a US-compatible timezone. The filter uses that instead of the card location.
- **AI cover letters**: generated with Google Gemini, grounded in the profile's resume/portfolio PDFs and personal template.
- **Resilient LLM integration**: exponential-backoff retries, selective retry on HTTP 429/5xx, and automatic fallback to a backup model.
- **Memory profiling**: tracks Python + Chromium footprint during scraping runs (psutil).
- **CLI + API**: run as a terminal tool (`python -m job_bot ...`) or as a REST API (FastAPI) with async job ticketing and score-filtered queries.
- **Notifications**: Discord webhook messages with the run log and results attached.
- **Cron-friendly**: `run_daily.sh` builds the Docker image and runs the full pipeline on a schedule, on Linux and macOS, with the database kept in a Docker volume between runs.

---

## Architecture

```mermaid
flowchart LR
    subgraph S1["Stage 1: scrape"]
        A["Scraping rules<br/>(JSON)"] --> B["Scraping engine"]
        B --> C{"Site type?"}
        C -->|"Static HTML"| D["requests + BeautifulSoup"]
        C -->|"JS-rendered SPA"| E["async Playwright"]
        D --> F["Parse job cards"]
        E --> F
        F --> G["Age filter<br/>(dateparser)"]
        G --> H["Dedup index<br/>(SQLite)"]
        H --> I["Deep-crawl<br/>detail pages"]
        I --> DB[("SQLite<br/>scraped_jobs.db")]
        DB --> L["Gemini location<br/>enrichment"]
        L --> DB
    end
    subgraph S2["Stage 2: run (per profile)"]
        DB --> J["Hiring rules<br/>(profile JSON)"]
        J --> K{"Match?"}
        K -->|"Yes"| O{"Write cover<br/>letter?"}
        O -->|"Yes"| P["Gemini cover letter<br/>(profile PDFs)"]
        O -->|"No"| Q["job_matches.json<br/>→ Notion"]
        P --> Q
        Q --> N["Discord<br/>notification"]
        K -->|"No"| Z["Skip"]
    end
```

### Design decisions

| Decision | Rationale |
|---|---|
| Declarative per-site configs | Job boards change layouts constantly; selectors live in JSON so maintenance never touches core code. |
| Two scraping backends | Playwright is heavyweight — only used for SPAs that require JS rendering or interaction. Static sites get the fast path. |
| Scrape once, filter per profile | Scraping is the slow, fragile part. Storing jobs in SQLite lets every profile reuse the same data and lets filters be re-run without scraping again. |
| SQLite dedup index | Known URLs and (title, company, date) keys are loaded once into memory, so dedup is a set lookup instead of a remote API call per job. |
| AI only where rules can't reach | Keyword rules are fast and free; Gemini is used for what keywords get wrong (real location constraints) and for writing. |
| Retry only where it pays | LLM calls and Playwright retry with exponential backoff (429/5xx); scraping failures are logged and skipped so one bad page never kills a run. |
| **Local execution over cloud CI** | GitHub Actions and other cloud CI use datacenter IPs that job boards detect and block with CAPTCHAs. This pipeline is designed to run from residential IPs (local machine, home server, or VPN). |

---

## Quickstart

Requires **Python 3.11+**.

```bash
git clone https://github.com/xinoHITO/automated-job-pipeline.git
cd automated-job-pipeline
python -m venv .venv
source .venv/bin/activate   # On Windows: .\.venv\Scripts\activate.bat
pip install -r requirements.txt
playwright install chromium
```

### Environment variables

Copy `.env.example` to `.env`:

```bash
cp .env.example .env  # On Windows: copy .env.example .env
```

Then fill in the values:

| Variable | Purpose |
|---|---|
| `NOTION_TOKEN` | Notion integration token (results database) |
| `DATABASE_ID` | Target Notion database ID |
| `DATA_SOURCE_ID` | Notion data source ID |
| `GEMINI_API_KEY` | Google Gemini API key (location check + cover letters). Without it the location check is skipped. |
| `WEB_SCRAPING_CONFIG_PATH` | Optional: scraping rules file, relative to the repo root (default `config/scraping_rules.json`) |
| `LOCATION_ENRICHMENT` | Optional: set to `false` to skip the Gemini location check after scraping (default `true`) |
| `LOCATION_ENRICHMENT_MAX_JOBS` | Optional: max jobs checked per run (default: all new jobs) |
| `DISCORD_WEBHOOK_URL` | Optional: notifications when a scrape or run finishes |
| `API_SECRET_TOKEN` | Shared secret for API auth — clients send it as the `X-API-Key` header on `POST /run` (API mode only) |
| `MAX_CONCURRENT_TICKETS` | Max pipeline runs processed at the same time (default: `2`) (API mode only) |
| `SLEEP_AFTER_RUN` | For cron jobs (through `run_daily.sh`): set to `1` to put the host to sleep after the pipeline runs |

### Scraping rules and profile

1. Create your scraping rules from the example: `cp config/scraping_rules.example.json config/scraping_rules.json` (see [Adding a new job board](#adding-a-new-job-board)).
2. Use the shipped `test` profile, or create your own (see [Profiles](#profiles)).

> The PDFs in `profiles/test/data/` are **fictional samples** so the project runs out of the box. Replace them with your own documents (CVs, portfolios, etc.).

### Run the pipeline

```bash
# Full pipeline: scrape all sites, then filter with a profile
python -m job_bot scrape-and-run --profile test --max-days 10

# Stage 1 only: scrape into SQLite + Gemini location check
python -m job_bot scrape --max-days 10
python -m job_bot scrape --no-enrich-location --profiling   # skip Gemini, measure memory

# Stage 2 only: filter jobs already in SQLite with a profile
python -m job_bot run --profile test --max-days 10 --write-cover --notification

# Location check only, on stored jobs that don't have it yet
python -m job_bot enrich-locations --max-days 15 --max-jobs 50

# API server
python -m job_bot serve --port 8080
```

| Option | Commands | Purpose |
|---|---|---|
| `-d`, `--max-days` | all | Ignore postings older than N days (default `15`) |
| `-p`, `--profile` | `run`, `scrape-and-run` | Profile folder under `profiles/` (default `test`) |
| `-w`, `--write-cover` | `run`, `scrape-and-run` | Write a cover letter for each match |
| `-n`, `--notification` | `run`, `scrape`, `scrape-and-run` | Send a Discord notification at the end |
| `-e`, `--profiling` | `scrape`, `scrape-and-run` | Track memory usage (psutil) |
| `--no-enrich-location` | `scrape`, `scrape-and-run` | Skip the Gemini location check |

Outputs:

- `db/scraped_jobs.db` — every scraped job (SQLite), with its AI location details.
- `scraped_jobs.json` — jobs found by the last scrape.
- `profiles/<name>/job_matches.json` — matches from the last run of that profile (also uploaded to Notion).
- `output/job_bot.log` — run log.

---

## API

Interactive docs available at `http://127.0.0.1:8080/docs` (Swagger UI).

Runs are handled as **tickets**: `POST /run` enqueues a filtering run (stage 2) and returns immediately with a ticket id; you then poll `/jobs` with that id until the ticket is done. Scraping is not triggered by the API — run `scrape` on a schedule (see [Scheduled runs](#scheduled-runs-cron)).

`POST /run` is protected by an API key: the client must send the `API_SECRET_TOKEN` value in the **`X-API-Key` HTTP header**. `GET /jobs` and `GET /health` are open. If `API_SECRET_TOKEN` is not set, the server generates a random one at startup and prints it to the console — set it explicitly in `.env` for anything beyond local testing.

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/run` | Enqueue a run; returns the ticket id and a `poll_url` |
| `GET` | `/jobs?ticket_id=<id>&min_score=70` | While the ticket is not done: its status (`in queue` / `running` / `failed`). When done: its matches, filtered by score |
| `GET` | `/health` | Liveness check |

`POST /run` body (auth via `X-API-Key` header, not in the body):

| Field | Default | Purpose |
|---|---|---|
| `max_days` | `15` | Ignore postings older than N days |
| `hiring_profile` | `"test"` | Profile folder under `profiles/` |
| `write_cover_letters` | `false` | Generate cover letters for matches |
| `profiling` | `false` | Run with memory profiling (psutil) |
| `send_notification` | `false` | Send a Discord notification when finished |

Example:

```bash
# 1. Enqueue a run (API key goes in the X-API-Key header)
curl -X POST http://127.0.0.1:8080/run \
  -H "Content-Type: application/json" \
  -H "X-API-Key: YOUR_TOKEN" \
  -d '{"max_days": 10, "hiring_profile": "test", "write_cover_letters": true}'
# → {"id": "<ticket_id>", "status": "in queue", "poll_url": "http://127.0.0.1:8080/jobs?ticket_id=<ticket_id>"}

# 2. Poll until done, then read the filtered results
curl "http://127.0.0.1:8080/jobs?ticket_id=<ticket_id>&min_score=70"
```

Ticket state persists in a local SQLite database (`tickets.db`), so queued runs survive an API restart.

---

## Docker

```bash
# Build
docker build -t job-pipeline .

# Full pipeline (default CMD: scrape-and-run --notification), keeping the DB in a named volume
docker run --rm --env-file .env -v scraper_db:/app/db job-pipeline

# Any other command
docker run --rm --env-file .env -v scraper_db:/app/db job-pipeline python -m job_bot run --profile test

# API mode
docker run --rm --env-file .env -v scraper_db:/app/db -p 8080:8080 job-pipeline \
  python -m job_bot serve --host 0.0.0.0
```

The Dockerfile uses the official Playwright base image (`mcr.microsoft.com/playwright/python`) with a non-root user for security. Mount a volume on `/app/db` or the SQLite database (and the dedup history) is lost when the container exits.

---

## Scheduled runs (cron)

`run_daily.sh` starts Docker if needed, pulls the latest code, rebuilds the image, and runs the pipeline — designed to be called from cron on a Linux or macOS machine:

```bash
crontab -e
# Run every day at 9:00
0 9 * * * /path/to/job-pipeline/run_daily.sh >> /path/to/job-pipeline/scraper_logs/cron.log 2>&1
```

Notes:

- Requires a `.env` file in the repo root.
- On Linux, starting the Docker daemon may need passwordless sudo (cron has no TTY). If Docker is already running, that step is skipped.
- Set `SLEEP_AFTER_RUN=1` to put the machine to sleep after the run (e.g. waking a Mac just for the scrape).
- The container runs `scrape-and-run --notification` with the default `test` profile. Logs go to `scraper_logs/`, and the SQLite database lives in the `scraper_db` Docker volume so dedup history survives between runs.

---

## Configuration

Configuration is split in two:

- **Scraping rules** (`config/scraping_rules.json`, or the path in `WEB_SCRAPING_CONFIG_PATH`) — which job boards to crawl and how. Shared by all profiles.
- **Profiles** (`profiles/<name>/`) — what one job search is looking for.

Personal files in `config/` and `data/` are git-ignored; only the `*.example.*` files are committed.

### Profiles

A profile is a folder under `profiles/`. It needs all three of these, or the run stops:

```
profiles/<name>/
├── hiring_rules.json          # filtering rules
├── coverLetterTemplate.txt    # your cover letter template
└── data/                      # at least one file: resume, portfolio... (sent to Gemini)
```

Create one by copying the `test` profile and run it with `--profile <name>`. `job_matches.json` is written into the same folder.

`hiring_rules.json` fields:

| Field | What it does |
|---|---|
| `title_exclude_keywords` | Reject at once if the title contains any of these. |
| `title_instant_win_keywords` | Match at once (score 100) if the title contains any of these and the location passes. |
| `title_target_keywords` | The title must contain one of these for the description to be scored. |
| `description_scoring_rules` | List of `{topic, target_keywords, score_per_match, score_cap}`: points per keyword found in the description, capped per topic. |
| `required_description_score` | Minimum total description score for a match. |
| `require_remote` | `true` to accept only remote jobs, `false` to accept only on-site ones. |
| `locations` | Card locations accepted (substring match). |
| `insta_win_locations` | Card locations that skip the remote/location check. |
| `utc_offset` / `timezone_tolerance_hours` | Optional: your UTC offset and tolerance, used with the AI location details (see below). |

All keywords are matched case-insensitively on word boundaries.

### Adding a new job board

Each site is one entry in `config/scraping_rules.json`. No Python required:

```json
{
  "site_name": "https://example-jobs.com",
  "starting_url": "https://example-jobs.com/engineering?remote=true",
  "use_playwright": false,
  "job_item": ".job-card",
  "job_url": ".job-card a.title",
  "job_title": ".job-card a.title",
  "job_company": ".job-card .company",
  "job_location": ".job-card .location",
  "job_description": ".job-description",
  "is_date_in_detail": true,
  "job_post_date": ".posted-date",
  "job_post_date_prefix": "Posted on ",
  "pagination": "a.next",
  "max_page": 5,
  "jobs_cap": -1
}
```

| Field | What it does |
|---|---|
| `use_playwright` | `true` for JS-rendered sites (uses headless Chromium); `false` for static HTML. |
| `job_item` | CSS selector for the job card container. |
| `job_url` / `job_title` / `job_company` / `job_location` | Selectors for each field inside a card. |
| `job_description` | Selector on the **detail page** for the full description. |
| `is_date_in_detail` | Whether the posting date lives on the card or the detail page. |
| `job_post_date_prefix` / `suffix` | Fixed text stripped before date parsing (e.g. `"On board since "`). |
| `pagination` | Selector for the "next page" control. |
| `max_page` / `jobs_cap` | Safety limits (`-1` = unlimited). |

#### Playwright-only extras

```json
"use_playwright": true,
"layer_to_wait_for": ".jobs-loaded",
"click_each_job": true,
"clicks_per_job_before_parsing": [
  { "description": "Read more", "target": ".read-more", "optional": true },
  { "description": "Close modal", "position": { "x": 0, "y": 0 } }
]
```


### AI location check

After every scrape, `job_bot/location_enrichment.py` asks Gemini to read each job that has no location details yet:

1. If the scraper got a description, Gemini reads it (structured JSON output).
2. If not, Gemini opens the job URL itself (`url_context` tool). If it can't, the page is fetched locally and sent as text.

The result is stored as JSON in `jobs.location_details` (SQLite): work mode, worldwide or not, allowed countries/regions, excluded countries, accepted UTC offset range, whether any country in that timezone is fine, a short summary, quoted evidence and a confidence level. Failed jobs stay `NULL` and are retried on the next run.

When the details are conclusive (confidence not `low`), the hiring rules use them instead of the card location. Two optional fields in the profile's `hiring_rules.json` enable the timezone check:

```json
"utc_offset": -3,
"timezone_tolerance_hours": 2
```

Run only this step on jobs already in the DB with `python -m job_bot enrich-locations --max-days 15`.

---

## Project structure

```
├── config/
│   ├── scraping_rules.example.json   # per-site scraping configs (copy to scraping_rules.json)
│   ├── hiring_rules.example.json     # older single-profile rules example
│   ├── ai_filter_rules.example.json  # LLM scoring matrix (currently unused)
│   └── coverLetterTemplate.example.txt
├── profiles/
│   └── test/                  # sample profile: hiring_rules.json, coverLetterTemplate.txt, data/
├── db/scraped_jobs.db         # created at runtime (SQLite)
├── job_bot/
│   ├── __main__.py            # python -m job_bot entrypoint
│   ├── cli.py                 # typer CLI (run / scrape / scrape-and-run / enrich-locations / serve)
│   ├── JobBot.py              # pipeline orchestrator (scrape + per-profile run)
│   ├── webscraper.py          # scraping engine (BS4 + Playwright)
│   ├── webscraping_rules.py   # scraping config models
│   ├── db.py                  # SQLite storage + dedup index
│   ├── job_model.py           # job data model
│   ├── hiring_profile.py      # profile loader
│   ├── hiring_rules.py        # hiring rules model
│   ├── filtering.py           # rule-based scoring + location checks
│   ├── location_enrichment.py # Gemini location step
│   ├── location_model.py      # location details model
│   ├── location_matching.py   # country / region / timezone matching
│   ├── coverletterwriter.py   # Gemini cover letters
│   ├── notion.py              # Notion export
│   ├── notification.py        # Discord webhook notifications
│   ├── profiler.py            # memory profiling (psutil)
│   ├── debug.py               # logging helpers
│   └── globals.py             # default paths
├── test/
│   ├── test_webscraper.py
│   ├── test_location_enrichment.py
│   └── sample_*.json          # sample site configs for tests
├── api.py                     # FastAPI app
├── run_daily.sh               # cron-friendly daily run (Linux/macOS)
├── Dockerfile
├── requirements.txt
└── README.md
```

---

## Tech stack

**Python 3.11+** · **Playwright** (async) · **BeautifulSoup / requests** · **SQLite** · **pydantic** · **FastAPI / uvicorn** · **typer** · **dateparser** · **google-genai** (Gemini) · **tenacity** (retry/backoff) · **notion-client** · **psutil** · **python-dotenv** · **colorama**

---

## Running tests

```bash
python -m pytest test/ -v
```

Tests cover date parsing, age filtering, dedup logic, hiring rules, and the AI location parsing and matching. Tests that hit live websites or external APIs (Notion, Gemini) require network access and valid credentials in `.env`.

---

## Why not cloud CI?

GitHub Actions, GitLab CI, and similar services use **datacenter IP ranges** that job boards detect and block with CAPTCHAs. This pipeline is designed to run from **residential IPs** (your machine, a home server, or a VPN with residential exit nodes). For automation, use:

- **Local cron** + Docker (`run_daily.sh`)
- **A VPS with residential IP** (Mullvad, ProtonVPN, or similar)

---

## Roadmap

- [x] CLI entrypoint (`run` / `scrape` / `scrape-and-run` / `enrich-locations` / `serve`)
- [x] Docker + containerized execution
- [x] FastAPI service with job ticketing (`POST /run`, `GET /jobs`)
- [x] SQLite persistence + dedup index
- [x] Multi-profile filtering (switch job-search targets via `profiles/<name>/`)
- [x] AI location enrichment with Gemini (countries, regions, timezone)
- [x] Memory profiling (psutil)
- [x] pytest coverage for core parsing logic
- [ ] Use an LLM to auto-generate a profile (`hiring_rules.json`) from a CV/portfolio
- [ ] Run several profiles in one command
- [ ] PostgreSQL persistence layer (replace SQLite)
- [ ] Cloud deployment of API (Railway/Render) with local scraping
- [ ] Expanded pytest coverage (Playwright mocks)

---

## Disclaimer

Built for **personal use**. Scraping targets are configured manually and accessed at low volume; respect each site's Terms of Service and `robots.txt`. Cover letters are AI-assisted drafts — always review before sending.

---

## License

[MIT](LICENSE)
