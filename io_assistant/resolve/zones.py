"""Place / abbreviation -> IANA time zone, from the tz database itself (zoneinfo)
plus a short table of abbreviations and countries. Pure; no network, no model.

Every city the tz database names ("tokyo", "los angeles", "kolkata") resolves;
the table adds what the database spells differently (abbreviations, countries,
big cities that share a zone)."""
from __future__ import annotations

import re
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

__all__ = ["zone_for", "ZONE_RE_PART"]

_ABBR = {
    "est": "America/New_York", "edt": "America/New_York", "et": "America/New_York", "eastern": "America/New_York",
    "cst": "America/Chicago", "cdt": "America/Chicago", "ct": "America/Chicago", "central": "America/Chicago",
    "mst": "America/Denver", "mdt": "America/Denver", "mt": "America/Denver", "mountain": "America/Denver",
    "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles", "pt": "America/Los_Angeles",
    "pacific": "America/Los_Angeles", "akst": "America/Anchorage", "hst": "Pacific/Honolulu",
    "gmt": "Etc/GMT", "utc": "UTC", "zulu": "UTC", "bst": "Europe/London", "wet": "Europe/Lisbon",
    "cet": "Europe/Berlin", "cest": "Europe/Berlin", "eet": "Europe/Athens", "eest": "Europe/Athens",
    "msk": "Europe/Moscow", "ist": "Asia/Kolkata", "pkt": "Asia/Karachi", "jst": "Asia/Tokyo", "kst": "Asia/Seoul",
    "sgt": "Asia/Singapore", "hkt": "Asia/Hong_Kong", "aest": "Australia/Sydney", "aedt": "Australia/Sydney",
    "acst": "Australia/Adelaide", "awst": "Australia/Perth", "nzst": "Pacific/Auckland", "nzdt": "Pacific/Auckland",
    "gst": "Asia/Dubai", "sast": "Africa/Johannesburg", "wat": "Africa/Lagos", "eat": "Africa/Nairobi",
}
_PLACES = {
    "uk": "Europe/London", "england": "Europe/London", "britain": "Europe/London", "scotland": "Europe/London",
    "wales": "Europe/London", "ireland": "Europe/Dublin", "manchester": "Europe/London",
    "edinburgh": "Europe/London", "france": "Europe/Paris", "germany": "Europe/Berlin", "munich": "Europe/Berlin",
    "frankfurt": "Europe/Berlin", "hamburg": "Europe/Berlin", "spain": "Europe/Madrid", "barcelona": "Europe/Madrid",
    "italy": "Europe/Rome", "milan": "Europe/Rome", "netherlands": "Europe/Amsterdam", "holland": "Europe/Amsterdam",
    "switzerland": "Europe/Zurich", "geneva": "Europe/Zurich", "poland": "Europe/Warsaw", "russia": "Europe/Moscow",
    "turkey": "Europe/Istanbul", "greece": "Europe/Athens", "portugal": "Europe/Lisbon", "sweden": "Europe/Stockholm",
    "norway": "Europe/Oslo", "denmark": "Europe/Copenhagen", "finland": "Europe/Helsinki",
    "india": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata", "new delhi": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata", "bengaluru": "Asia/Kolkata", "chennai": "Asia/Kolkata", "pakistan": "Asia/Karachi",
    "lahore": "Asia/Karachi", "islamabad": "Asia/Karachi", "japan": "Asia/Tokyo", "osaka": "Asia/Tokyo",
    "kyoto": "Asia/Tokyo", "china": "Asia/Shanghai", "beijing": "Asia/Shanghai", "korea": "Asia/Seoul",
    "south korea": "Asia/Seoul", "uae": "Asia/Dubai", "abu dhabi": "Asia/Dubai", "saudi arabia": "Asia/Riyadh",
    "israel": "Asia/Jerusalem", "tel aviv": "Asia/Jerusalem", "egypt": "Africa/Cairo", "nigeria": "Africa/Lagos",
    "kenya": "Africa/Nairobi", "south africa": "Africa/Johannesburg", "cape town": "Africa/Johannesburg",
    "australia": "Australia/Sydney", "canberra": "Australia/Sydney", "new zealand": "Pacific/Auckland",
    "wellington": "Pacific/Auckland", "singapore": "Asia/Singapore", "hong kong": "Asia/Hong_Kong",
    "thailand": "Asia/Bangkok", "vietnam": "Asia/Ho_Chi_Minh", "hanoi": "Asia/Ho_Chi_Minh",
    "indonesia": "Asia/Jakarta", "bali": "Asia/Makassar", "philippines": "Asia/Manila",
    "ny": "America/New_York", "nyc": "America/New_York", "boston": "America/New_York", "washington": "America/New_York",
    "dc": "America/New_York", "miami": "America/New_York", "atlanta": "America/New_York",
    "philadelphia": "America/New_York", "la": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
    "sf": "America/Los_Angeles", "seattle": "America/Los_Angeles", "california": "America/Los_Angeles",
    "las vegas": "America/Los_Angeles", "portland": "America/Los_Angeles", "dallas": "America/Chicago",
    "houston": "America/Chicago", "austin": "America/Chicago", "texas": "America/Chicago",
    "minneapolis": "America/Chicago", "salt lake city": "America/Denver", "colorado": "America/Denver",
    "hawaii": "Pacific/Honolulu", "alaska": "America/Anchorage", "toronto": "America/Toronto",
    "montreal": "America/Toronto", "ottawa": "America/Toronto", "vancouver": "America/Vancouver",
    "calgary": "America/Edmonton", "canada": "America/Toronto", "brazil": "America/Sao_Paulo",
    "rio": "America/Sao_Paulo", "rio de janeiro": "America/Sao_Paulo", "argentina": "America/Argentina/Buenos_Aires",
    "buenos aires": "America/Argentina/Buenos_Aires", "mexico": "America/Mexico_City", "peru": "America/Lima",
    "colombia": "America/Bogota", "chile": "America/Santiago",
}


@lru_cache(maxsize=1)
def _db_cities() -> dict[str, str]:
    out: dict[str, str] = {}
    for z in available_timezones():
        if "/" not in z or z.startswith(("Etc/", "SystemV/", "posix/", "right/")):
            continue
        city = z.rsplit("/", 1)[1].replace("_", " ").lower()
        out.setdefault(city, z)
    return out


def zone_for(name: str | None) -> ZoneInfo | None:
    """The zone a place name or abbreviation means, or None."""
    if not name:
        return None
    n = re.sub(r"\s+", " ", name.strip().lower().replace(".", "")).removeprefix("the ")
    n = re.sub(r"\s+(?:time|time zone|timezone)$", "", n)
    key = _ABBR.get(n) or _PLACES.get(n) or _db_cities().get(n)
    return ZoneInfo(key) if key else None


# for regexes elsewhere: an abbreviation token
ZONE_RE_PART = r"(?:" + "|".join(sorted(_ABBR, key=len, reverse=True)) + r")"
