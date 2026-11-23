import os
import sqlite3
from types import SimpleNamespace

import pytest

from job_bot import db, location_enrichment
from job_bot.filtering import run_hiring_rules
from job_bot.hiring_profile import load_profile
from job_bot.job_model import JobModel
from job_bot.location_enrichment import has_usable_description, parse_location_json, enrich_job_location
from job_bot.location_model import LocationDetailsModel

LONG_DESCRIPTION = "We are hiring a Unity gameplay programmer. " * 10


def details(**kwargs):
    base = dict(work_mode="remote", is_worldwide=False, summary="test", confidence="high")
    base.update(kwargs)
    return LocationDetailsModel(**base)


@pytest.fixture
def rules():
    return load_profile("test").hiring_rules  # locations: Brazil, Argentina | utc_offset -3, tolerance 2


# ── Filter ────────────────────────────────────────────────────────────────────

def test_global_card_but_germany_only_is_rejected(rules):
    d = details(allowed_countries=["Germany"], summary="Remote - Germany only")
    result = run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Global (Anywhere)", d)
    assert result["match_status"] == "NO MATCH"
    assert "Germany only" in result["reason"]


def test_us_card_but_any_country_in_timezone_passes(rules):
    d = details(allowed_countries=["United States"], any_country_within_timezone=True,
                timezone_min_utc_offset=-8, timezone_max_utc_offset=-5)
    result = run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote - US", d)
    assert result["match_status"] == "MATCH"  # -3 is within -5 + 2h tolerance


def test_timezone_out_of_range_is_rejected(rules):
    d = details(any_country_within_timezone=True, timezone_min_utc_offset=5, timezone_max_utc_offset=9)
    result = run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote", d)
    assert result["match_status"] == "NO MATCH"


def test_latam_region_matches_profile_country(rules):
    d = details(allowed_regions=["Americas"])
    assert run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote - US", d)["match_status"] == "MATCH"


def test_excluded_country_is_not_used(rules):
    d = details(allowed_regions=["South America"], excluded_countries=["Brazil", "Argentina"])
    assert run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote", d)["match_status"] == "NO MATCH"


def test_hybrid_rejected_when_remote_required(rules):
    d = details(work_mode="hybrid", allowed_countries=["Brazil"])
    assert run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote - Brazil", d)["match_status"] == "NO MATCH"


def test_low_confidence_without_constraints_falls_back_to_card_location(rules):
    d = details(work_mode="unknown", confidence="low")
    assert run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote (Anywhere)", d)["match_status"] == "MATCH"
    assert run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote - France", d)["match_status"] == "NO MATCH"


def test_low_confidence_with_timezone_is_still_used(rules):
    # workwithindies card: "US/Canada time zones" (no "remote" in the location text), body says nothing
    d = details(work_mode="unknown", confidence="low", any_country_within_timezone=True,
                allowed_countries=["United States", "Canada"],
                timezone_min_utc_offset=-8, timezone_max_utc_offset=-5, summary="US/Canada time zones")
    result = run_hiring_rules(rules, "Unity Gameplay & Tools Programmer", LONG_DESCRIPTION, "US/Canada time zones", d)
    assert result["match_status"] == "MATCH", result["reason"]


def test_without_details_behaviour_is_unchanged(rules):
    assert run_hiring_rules(rules, "Unity Developer", LONG_DESCRIPTION, "Remote - France")["match_status"] == "NO MATCH"


# ── Parsing / input selection ─────────────────────────────────────────────────

def test_parse_location_json_with_markdown_fence():
    text = '```json\n{"work_mode":"remote","is_worldwide":true,"summary":"Worldwide","confidence":"high"}\n```'
    parsed = parse_location_json(text)
    assert parsed.is_worldwide and parsed.allowed_countries == []


@pytest.mark.parametrize("description,expected", [
    (None, False), ("None", False), ("No extended details parsed.", False), ("short", False), (LONG_DESCRIPTION, True),
])
def test_has_usable_description(description, expected):
    assert has_usable_description(description) == expected


class FakeModels:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def generate_content(self, model, contents, config):
        uses_url = bool(config.tools)
        self.calls.append(uses_url)
        return self.responses[uses_url]


def _response(text, url_status=None):
    meta = None
    if url_status:
        meta = SimpleNamespace(url_metadata=[SimpleNamespace(url_retrieval_status=url_status)])
    return SimpleNamespace(text=text, candidates=[SimpleNamespace(url_context_metadata=meta)])


JSON_ANSWER = '{"work_mode":"remote","is_worldwide":false,"allowed_countries":["Germany"],"summary":"Germany","confidence":"high"}'


def test_uses_description_when_available():
    client = SimpleNamespace(models=FakeModels({False: _response(JSON_ANSWER)}))
    job = JobModel(url="https://x", title="t", company="c", location="Global", description=LONG_DESCRIPTION)
    result = enrich_job_location(job, client)
    assert result.source == "description" and client.models.calls == [False]


def test_uses_gemini_url_context_when_no_description():
    client = SimpleNamespace(models=FakeModels({True: _response(JSON_ANSWER, "URL_RETRIEVAL_STATUS_SUCCESS")}))
    job = JobModel(url="https://x", title="t", company="c", location="Global", description=None)
    result = enrich_job_location(job, client)
    assert result.source == "url" and result.allowed_countries == ["Germany"]


def test_falls_back_to_local_fetch_when_gemini_cannot_open_url(monkeypatch):
    client = SimpleNamespace(models=FakeModels({
        True: _response("", "URL_RETRIEVAL_STATUS_ERROR"),
        False: _response(JSON_ANSWER),
    }))
    monkeypatch.setattr(location_enrichment, "fetch_page_text", lambda url: "page text")
    job = JobModel(url="https://x", title="t", company="c", location="Global", description="None")
    result = enrich_job_location(job, client)
    assert result.source == "url_local_fetch" and client.models.calls == [True, False]


# ── DB ────────────────────────────────────────────────────────────────────────

def test_db_migration_and_roundtrip(tmp_path, monkeypatch):
    db_path = str(tmp_path / "jobs.db")
    # Old schema, before location enrichment
    conn = sqlite3.connect(db_path)
    conn.execute("""CREATE TABLE jobs (id TEXT PRIMARY KEY, url TEXT UNIQUE, source_site TEXT, title TEXT NOT NULL,
                    company TEXT NOT NULL, location TEXT, date_posted DATE, description TEXT,
                    scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "DATABASE_NAME", db_path)
    monkeypatch.setattr(db.globals, "base_dir", tmp_path)

    db.create_job_table()
    from datetime import date
    db.insert_jobs([JobModel(url="https://a", title="Dev", company="Co", location="Global", date_posted=date.today().isoformat())])

    pending = db.get_jobs_without_location_details(5)
    assert [j.url for j in pending] == ["https://a"]

    db.update_location_details("https://a", details(allowed_countries=["Germany"]))
    assert db.get_jobs_without_location_details(5) == []
    jobs = db.get_jobs(5)
    assert jobs[0].location_details.allowed_countries == ["Germany"]

    # Re-scraping the same URL keeps the enrichment
    db.insert_jobs([JobModel(url="https://a", title="Dev", company="Co", location="Global", date_posted=date.today().isoformat())])
    assert db.get_jobs(5)[0].location_details is not None
