from typing import Literal, Optional

from pydantic import BaseModel, Field


class LocationDetailsModel(BaseModel):
    """Where a job can really be done from, as read from the full posting by an LLM.

    The location shown on a job card is often misleading ("Global (Anywhere)" for a
    Germany-only role, "Remote - US" for a role open to any country in a US timezone).
    This model stores what the posting body actually says, so the filter can use it.
    """

    work_mode: Literal["remote", "hybrid", "onsite", "unknown"] = Field(
        description="How the job is done according to the posting body."
    )
    is_worldwide: bool = Field(
        description="True only if candidates from (almost) any country can apply."
    )
    allowed_countries: list[str] = Field(
        default_factory=list,
        description="Countries candidates must live in / be authorized to work in. English names. Empty if not restricted by country.",
    )
    allowed_regions: list[str] = Field(
        default_factory=list,
        description="Broad regions accepted, e.g. 'LATAM', 'Europe', 'EU', 'Americas', 'EMEA', 'APAC'. Empty if none mentioned.",
    )
    excluded_countries: list[str] = Field(
        default_factory=list,
        description="Countries explicitly not accepted.",
    )
    timezone_min_utc_offset: Optional[float] = Field(
        default=None,
        description="Westernmost accepted UTC offset in hours (e.g. -8 for PST), or null if no timezone constraint.",
    )
    timezone_max_utc_offset: Optional[float] = Field(
        default=None,
        description="Easternmost accepted UTC offset in hours (e.g. -5 for EST), or null if no timezone constraint.",
    )
    any_country_within_timezone: bool = Field(
        default=False,
        description="True if the posting says any country is fine as long as the timezone constraint is met.",
    )
    summary: str = Field(
        description="Short normalized location, e.g. 'Remote - Germany only' or 'Remote - any country in UTC-8..UTC-3'."
    )
    evidence: list[str] = Field(
        default_factory=list,
        description="Exact sentences from the posting that support the answer (max 3).",
    )
    confidence: Literal["high", "medium", "low"] = Field(
        description="'low' when the posting body says nothing about location beyond the card."
    )
    # Filled in by the pipeline, not by the LLM.
    source: Optional[Literal["description", "url", "url_local_fetch"]] = None

    def is_conclusive(self) -> bool:
        return self.confidence != "low"
