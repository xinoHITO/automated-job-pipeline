"""Post-scrape step: ask Gemini where a job can *really* be done from.

The card location of a job is often wrong or incomplete:
  - "Global (Anywhere)" on the card, "remote job for Germany-based developers" in the body.
  - "Remote - US" on the card, "any country is fine if you overlap with EST" in the body.

For every newly scraped job this module reads the scraped description (or, when the
scraper could not extract one, lets Gemini open the job URL) and stores a structured
LocationDetailsModel in the `jobs.location_details` column. The hiring rules filter
then uses it instead of the card location when it is conclusive.
"""

import json
import os
import re
import time

import requests
from bs4 import BeautifulSoup
from colorama import Fore, Style
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from .debug import log
from .job_model import JobModel
from .location_model import LocationDetailsModel

PRIMARY_MODEL = os.environ.get("LOCATION_MODEL", "gemini-3.5-flash-lite")
BACKUP_MODEL = os.environ.get("LOCATION_BACKUP_MODEL", "gemini-3.1-flash-lite")
SLEEP_BETWEEN_REQUESTS = float(os.environ.get("LOCATION_SLEEP_BETWEEN_REQUESTS", "4"))

# Descriptions shorter than this are treated as "not extracted" (card snippets, placeholders).
MIN_DESCRIPTION_LENGTH = 150
# Keep prompts small: location info is almost always in the first part or the footer.
MAX_DESCRIPTION_CHARS = 20000
PLACEHOLDER_DESCRIPTIONS = {"none", "no extended details parsed."}

PROMPT_TEMPLATE = """
You are extracting the REAL location eligibility of a job posting.
The location shown on the job board card is often wrong or incomplete, so rely on the posting body.

Examples of what to look for:
- Card says "Global (Anywhere)" but the body says "remote job for Germany-based developers" -> allowed_countries=["Germany"], is_worldwide=false.
- Card says "Remote - US" but the body says "we hire anywhere as long as you overlap 4h with EST" -> any_country_within_timezone=true with the accepted UTC offset range.
- Mentions of legal work authorization, payroll entities, "must reside in", "EU only", "LATAM", timezone overlap, hybrid/office days.

Rules:
- Use only what the posting says. Do not guess from the company's HQ.
- The card location is valid information too (e.g. "US/Canada time zones", "Remote - EU"). The body is priority over the card but if the body adds nothing, build the answer from the card.
- confidence is how sure you are about the final answer, using the card AND the body:
  "high" = a clear statement (in the card or the body) of countries, regions, timezones or worldwide;
  "medium" = inferred from partial hints (payroll entity, office city, salary currency...);
  "low" = no usable location information at all (e.g. the card only says "Remote" or is empty and the body says nothing).
- Countries in English (e.g. "Germany", "United States", "Brazil").
- UTC offsets are numbers in hours (e.g. EST = -5, CET = 1, IST = 5.5). For "overlap N hours with X", widen the range accordingly.
- evidence: up to 3 short exact quotes from the posting.

Job title: {title}
Company: {company}
Location shown on the card: {card_location}
Job URL: {url}

{body}
"""

JSON_FORMAT_INSTRUCTIONS = """
Answer ONLY with a JSON object (no markdown) with these keys:
work_mode ("remote"|"hybrid"|"onsite"|"unknown"), is_worldwide (bool), allowed_countries (list of str),
allowed_regions (list of str), excluded_countries (list of str), timezone_min_utc_offset (number|null),
timezone_max_utc_offset (number|null), any_country_within_timezone (bool), summary (str),
evidence (list of str), confidence ("high"|"medium"|"low").
"""


class LocationEnrichmentError(Exception):
    pass


def has_usable_description(description: str | None) -> bool:
    if description is None:
        return False
    cleaned = description.strip()
    if cleaned.lower() in PLACEHOLDER_DESCRIPTIONS:
        return False
    return len(cleaned) >= MIN_DESCRIPTION_LENGTH


def parse_location_json(text: str) -> LocationDetailsModel:
    """Parses the model's answer, tolerating ```json fences and text around the object."""
    if not text:
        raise LocationEnrichmentError("Empty response from Gemini")
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise LocationEnrichmentError(f"No JSON object in Gemini response: {text[:200]}")
    return LocationDetailsModel.model_validate(json.loads(cleaned[start:end + 1]))


def _should_retry(exception) -> bool:
    from google.genai import errors
    if isinstance(exception, errors.ServerError):
        return True
    if isinstance(exception, errors.ClientError) and exception.code == 429:
        log("Rate limit (429) hit. Queueing retry...")
        return True
    return False


def _log_retry(retry_state):
    log(f"Retry #{retry_state.attempt_number} failed: {retry_state.outcome.exception()}. "
        f"Sleeping {retry_state.next_action.sleep:.1f}s")


@retry(
    retry=retry_if_exception(_should_retry),
    wait=wait_exponential(multiplier=30, min=30, max=300),
    stop=stop_after_attempt(3),
    before_sleep=_log_retry,
)
def _generate(client, model: str, prompt: str, use_url_context: bool):
    from google.genai import types
    if use_url_context:
        # Gemini fetches the page itself. Structured output is not combined with tools,
        # so the JSON format goes in the prompt and is parsed by parse_location_json.
        config = types.GenerateContentConfig(
            tools=[types.Tool(url_context=types.UrlContext())],
            temperature=0,
        )
    else:
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=LocationDetailsModel,
            temperature=0,
        )
    return client.models.generate_content(model=model, contents=prompt, config=config)


def _generate_with_fallback(client, prompt: str, use_url_context: bool):
    try:
        return _generate(client, PRIMARY_MODEL, prompt, use_url_context)
    except Exception as e:
        log(f" └──> {PRIMARY_MODEL} failed, trying {BACKUP_MODEL}... Error: {e}")
        return _generate(client, BACKUP_MODEL, prompt, use_url_context)


def _url_was_retrieved(response) -> bool:
    try:
        metadata = response.candidates[0].url_context_metadata
        if metadata is None or not metadata.url_metadata:
            return False
        return any(str(m.url_retrieval_status).endswith("SUCCESS") for m in metadata.url_metadata)
    except (AttributeError, IndexError, TypeError):
        return False


def fetch_page_text(url: str, timeout: int = 30) -> str | None:
    """Local fallback when Gemini cannot open the URL (blocked, JS-heavy, etc.)."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                             "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
    try:
        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status()
    except Exception as e:
        log(f" └──> Could not fetch {url} locally: {e}")
        return None
    soup = BeautifulSoup(response.text, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "nav"]):
        tag.decompose()
    text = re.sub(r"\n\s*\n+", "\n\n", soup.get_text("\n")).strip()
    return text or None


def enrich_job_location(job: JobModel, client=None) -> LocationDetailsModel:
    """Returns the real location details of a job. Raises on failure."""
        
    def _build_prompt(job: JobModel, body: str) -> str:
        return PROMPT_TEMPLATE.format(
            title=job.title,
            company=job.company,
            card_location=job.location or "unknown",
            url=job.url,
            body=body,
        )

    if client is None:
        from google.genai import Client
        client = Client()

    if has_usable_description(job.description):
        body = f"Job posting body:\n\"\"\"{job.description[:MAX_DESCRIPTION_CHARS]}\"\"\""
        response = _generate_with_fallback(client, _build_prompt(job, body), use_url_context=False)
        details = parse_location_json(response.text)
        details.source = "description"
        return details

    # No description was scraped: let Gemini open the job page itself.
    body = f"The scraper could not extract the posting body. Open the job URL and read it: {job.url}\n{JSON_FORMAT_INSTRUCTIONS}"
    try:
        response = _generate_with_fallback(client, _build_prompt(job, body), use_url_context=True)
        if _url_was_retrieved(response):
            details = parse_location_json(response.text)
            details.source = "url"
            return details
        log(f" └──> Gemini could not open {job.url}, fetching it locally instead")
    except Exception as e:
        log(f" └──> Gemini URL reading failed ({e}), fetching it locally instead")

    page_text = fetch_page_text(job.url)
    if not page_text:
        raise LocationEnrichmentError(f"No description and the page could not be read: {job.url}")
    body = f"Job page text:\n\"\"\"{page_text[:MAX_DESCRIPTION_CHARS]}\"\"\""
    response = _generate_with_fallback(client, _build_prompt(job, body), use_url_context=False)
    details = parse_location_json(response.text)
    details.source = "url_local_fetch"
    return details


def is_enrichment__enabled() -> bool:
    if os.environ.get("LOCATION_ENRICHMENT", "true").lower() in ("0", "false", "no", "off"):
        return False
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))


def enrich_pending_jobs(days_since_job_posted: int, max_jobs: int | None = None,
                        sleep_time: float = SLEEP_BETWEEN_REQUESTS) -> list[JobModel]:
    """Enriches every job in the DB that has no location details yet. Returns how many were enriched.

    Failed jobs keep location_details = NULL, so they are retried on the next run.
    """
    from . import db

    if not is_enrichment__enabled():
        log(f"{Fore.YELLOW}[SKIP] Location enrichment disabled (set GEMINI_API_KEY, or LOCATION_ENRICHMENT=false to silence){Style.RESET_ALL}")
        return 0

    pending = db.get_jobs_without_location_details(days_since_job_posted)
    if max_jobs is None and os.environ.get("LOCATION_ENRICHMENT_MAX_JOBS"):
        max_jobs = int(os.environ["LOCATION_ENRICHMENT_MAX_JOBS"])
    if max_jobs is not None and max_jobs >= 0:
        pending = pending[:max_jobs]
    log(f"\n===== LOCATION ENRICHMENT: {len(pending)} jobs =====")
    if not pending:
        return None

    from google.genai import Client
    client = Client()
    enriched = 0
    for idx, job in enumerate(pending):
        log(f"[{idx+1}/{len(pending)}] Location of {Fore.YELLOW}{job.title}{Style.RESET_ALL} @ {Fore.CYAN}{job.company}{Style.RESET_ALL} (card: {job.location})")
        try:
            details = enrich_job_location(job, client)
            job.location_details = details.summary
            db.update_location_details(job.url, details)
            enriched += 1
            log(f" └──> {Fore.GREEN}{details.summary}{Style.RESET_ALL} [{details.confidence}, from {details.source}]")
        except Exception as e:
            log(f" └──> {Fore.RED}[ERROR] Location enrichment failed{Style.RESET_ALL} - {e}")
        if idx < len(pending) - 1 and sleep_time > 0:
            time.sleep(sleep_time)

    log(f"===== LOCATION ENRICHMENT DONE: {enriched}/{len(pending)} =====")
    return pending
