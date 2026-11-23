"""Matches a job's AI-extracted location details against a hiring profile."""

from dataclasses import dataclass

from .hiring_rules import HiringRulesModel
from .location_model import LocationDetailsModel

_LATAM = {
    "argentina", "bolivia", "brazil", "chile", "colombia", "costa rica", "cuba", "dominican republic",
    "ecuador", "el salvador", "guatemala", "honduras", "mexico", "nicaragua", "panama", "paraguay",
    "peru", "puerto rico", "uruguay", "venezuela",
}
_SOUTH_AMERICA = {
    "argentina", "bolivia", "brazil", "chile", "colombia", "ecuador", "guyana", "paraguay", "peru",
    "suriname", "uruguay", "venezuela",
}
_NORTH_AMERICA = {"united states", "canada", "mexico"}
_EU = {
    "austria", "belgium", "bulgaria", "croatia", "cyprus", "czech republic", "czechia", "denmark",
    "estonia", "finland", "france", "germany", "greece", "hungary", "ireland", "italy", "latvia",
    "lithuania", "luxembourg", "malta", "netherlands", "poland", "portugal", "romania", "slovakia",
    "slovenia", "spain", "sweden",
}
_EUROPE = _EU | {
    "united kingdom", "norway", "switzerland", "iceland", "serbia", "ukraine", "albania",
    "bosnia and herzegovina", "montenegro", "north macedonia", "moldova",
}

# Region name (lowercase) -> countries it contains. Regions not listed here only match by name.
REGION_COUNTRIES: dict[str, set[str]] = {
    "latam": _LATAM,
    "latin america": _LATAM,
    "south america": _SOUTH_AMERICA,
    "north america": _NORTH_AMERICA,
    "americas": _LATAM | _NORTH_AMERICA | _SOUTH_AMERICA,
    "eu": _EU,
    "european union": _EU,
    "europe": _EUROPE,
}

_COUNTRY_ALIASES = {
    "us": "united states", "usa": "united states", "united states of america": "united states",
    "uk": "united kingdom", "great britain": "united kingdom", "brasil": "brazil", "méxico": "mexico",
    "perú": "peru",
}


def _norm(name: str) -> str:
    name = name.lower().strip()
    return _COUNTRY_ALIASES.get(name, name)


@dataclass
class LocationCheck:
    passed: bool
    reason: str


def check_location_details(rules: HiringRulesModel, details: LocationDetailsModel) -> LocationCheck:
    label = f"AI location [{details.summary}]"

    if rules.require_remote and details.work_mode in ("onsite", "hybrid"):
        return LocationCheck(False, f"{label} is {details.work_mode}, not remote")
    if not rules.require_remote and details.work_mode == "remote":
        return LocationCheck(False, f"{label} is remote and we're looking for on-site")

    has_tz = details.timezone_min_utc_offset is not None or details.timezone_max_utc_offset is not None
    tz_ok = None  # None = can't tell (no constraint or profile has no utc_offset)
    if has_tz and rules.utc_offset is not None:
        low = details.timezone_min_utc_offset if details.timezone_min_utc_offset is not None else -12
        high = details.timezone_max_utc_offset if details.timezone_max_utc_offset is not None else 14
        tol = rules.timezone_tolerance_hours
        tz_ok = (low - tol) <= rules.utc_offset <= (high + tol)

    if details.is_worldwide or details.any_country_within_timezone:
        if tz_ok is False:
            return LocationCheck(False, f"{label}: timezone UTC{rules.utc_offset:+g} is outside the accepted range")
        return LocationCheck(True, f"{label} accepts any country" + (" in our timezone" if tz_ok else ""))

    allowed_countries = {_norm(c) for c in details.allowed_countries}
    allowed_regions = {_norm(r) for r in details.allowed_regions}
    excluded = {_norm(c) for c in details.excluded_countries}

    if not allowed_countries and not allowed_regions:
        if tz_ok is False:
            return LocationCheck(False, f"{label}: timezone UTC{rules.utc_offset:+g} is outside the accepted range")
        return LocationCheck(True, f"{label} has no country restriction")

    # Countries covered by the job's regions
    region_countries = set()
    for region in allowed_regions:
        region_countries |= REGION_COUNTRIES.get(region, set())

    wanted = [_norm(loc) for loc in rules.locations] + [_norm(loc) for loc in rules.insta_win_locations]
    for loc in wanted:
        if not loc or loc in excluded:
            continue
        country_match = loc in allowed_countries or loc in region_countries
        region_match = loc in allowed_regions
        if country_match or region_match:
            if tz_ok is False:
                return LocationCheck(False, f"{label} accepts [{loc}] but timezone UTC{rules.utc_offset:+g} is outside the accepted range")
            return LocationCheck(True, f"{label} accepts [{loc}]")

    return LocationCheck(False, f"{label} does not include any of our locations")
