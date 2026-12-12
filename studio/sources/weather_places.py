"""Bounded municipality search shared by Weather setup and device location."""
import json
import math
import urllib.parse
import urllib.request
from urllib.parse import urlsplit

GEOCODING_HOST = "geocoding-api.open-meteo.com"
GEOCODING_MAX_BYTES = 65536


def search_places(query: str, *, include_identity: bool = False) -> list[dict]:
    """Up to five Open-Meteo matches for a city name or postal code, as
    `{"place", "location": "lat,lon"}`. Raises OSError, ValueError or
    UnicodeError when the lookup fails or returns something unexpected."""
    url = f"https://{GEOCODING_HOST}/v1/search?" + urllib.parse.urlencode({
        "name": query, "count": 5, "language": "en", "format": "json",
    })
    with urllib.request.urlopen(url, timeout=5) as response:
        final_url = urlsplit(response.geturl())
        if final_url.scheme != "https" or final_url.hostname != GEOCODING_HOST:
            raise ValueError("unexpected geocoding host")
        raw = response.read(GEOCODING_MAX_BYTES + 1)
    if len(raw) > GEOCODING_MAX_BYTES:
        raise ValueError("geocoding response too large")
    report = json.loads(raw.decode("utf-8"))
    results = report.get("results", []) if isinstance(report, dict) else []
    matches = []
    for item in results[:5] if isinstance(results, list) else []:
        if not isinstance(item, dict):
            continue
        name, latitude, longitude, country = (
            item.get("name"), item.get("latitude"), item.get("longitude"), item.get("country")
        )
        if not isinstance(name, str) or not isinstance(country, str):
            continue
        if (isinstance(latitude, bool) or not isinstance(latitude, (int, float))
                or isinstance(longitude, bool) or not isinstance(longitude, (int, float))
                or not math.isfinite(latitude) or not math.isfinite(longitude)
                or not -90 <= latitude <= 90 or not -180 <= longitude <= 180):
            continue
        region = item.get("admin1") if isinstance(item.get("admin1"), str) else ""
        match = {
            "place": ", ".join(part for part in (name, region, country) if part),
            "location": f"{latitude},{longitude}",
        }
        if type(item.get("id")) is int:
            context = region if item.get("country_code") == "US" else country
            match["photo_city"] = [f"{name}, {context}" if context else name, item["id"]]
        if include_identity:
            match["city"] = name
            match["country_code"] = item.get("country_code")
        matches.append(match)
    return matches
