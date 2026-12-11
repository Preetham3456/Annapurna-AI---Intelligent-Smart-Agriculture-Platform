"""Reverse-geocode selected farm coordinates with OpenStreetMap Nominatim."""

from __future__ import annotations

import time

import requests

_CACHE: dict[tuple[float, float], tuple[float, dict | None]] = {}
_CACHE_SECONDS = 24 * 60 * 60
_USER_AGENT = "AnnapurnaAI/1.0 (farm location lookup; contact via project README)"


def reverse_farm_location(latitude: float, longitude: float) -> dict | None:
    key = (round(float(latitude), 4), round(float(longitude), 4))
    cached = _CACHE.get(key)
    if cached and time.time() - cached[0] < _CACHE_SECONDS:
        return cached[1]
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"format": "jsonv2", "lat": key[0], "lon": key[1], "zoom": 10, "addressdetails": 1},
            headers={"User-Agent": _USER_AGENT, "Accept-Language": "en"},
            timeout=5,
        )
        response.raise_for_status()
        payload = response.json()
        address = payload.get("address", {}) if isinstance(payload, dict) else {}
        country = str(address.get("country", "")).strip()
        result = {
            "label": ", ".join(part for part in (
                address.get("village") or address.get("town") or address.get("city") or address.get("municipality"),
                address.get("state_district") or address.get("district") or address.get("county"),
                address.get("state"), country,
            ) if part),
            "city": str(address.get("village") or address.get("town") or address.get("city") or address.get("municipality") or "").strip(),
            "district": str(address.get("state_district") or address.get("district") or "").strip(),
            "state": str(address.get("state") or "").strip(),
            "country": country,
        }
        if not result["country"]:
            result = None
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        result = None
    _CACHE[key] = (time.time(), result)
    while len(_CACHE) > 256:
        _CACHE.pop(next(iter(_CACHE)))
    return result
