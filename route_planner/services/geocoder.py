"""
geocoder.py
-----------
Geocodes fuel stations by city+state using Nominatim with a local DB cache.
Rate-limits requests to respect Nominatim's 1 req/sec policy.
"""

import time
import logging
import requests
from django.conf import settings

logger = logging.getLogger(__name__)

_LAST_REQUEST_TIME = 0.0
_MIN_INTERVAL = 1.1  # seconds between Nominatim requests


def _rate_limited_get(url: str, params: dict) -> dict | None:
    """Make a Nominatim GET request, respecting rate limits."""
    global _LAST_REQUEST_TIME
    elapsed = time.time() - _LAST_REQUEST_TIME
    if elapsed < _MIN_INTERVAL:
        time.sleep(_MIN_INTERVAL - elapsed)

    headers = {"User-Agent": settings.NOMINATIM_USER_AGENT}
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        resp.raise_for_status()
        _LAST_REQUEST_TIME = time.time()
        return resp.json()
    except requests.RequestException as exc:
        logger.warning("Nominatim request failed: %s", exc)
        _LAST_REQUEST_TIME = time.time()
        return None


def geocode_city_state(city: str, state: str) -> tuple[float, float] | None:
    """
    Geocode a city+state combination.
    First checks the DB cache (GeocodeCache), then queries Nominatim.
    Returns (lat, lng) or None if not found.
    """
    # Avoid circular import - import here
    from route_planner.models import GeocodeCache

    city_clean = city.strip()
    state_clean = state.strip().upper()

    # Check cache first
    try:
        cached = GeocodeCache.objects.get(city=city_clean, state=state_clean)
        if cached.found:
            return cached.lat, cached.lng
        return None
    except GeocodeCache.DoesNotExist:
        pass

    # Query Nominatim
    url = f"{settings.NOMINATIM_BASE_URL}/search"
    params = {
        "q": f"{city_clean}, {state_clean}, USA",
        "format": "json",
        "limit": 1,
        "countrycodes": "us",
    }

    data = _rate_limited_get(url, params)

    if data and len(data) > 0:
        lat = float(data[0]["lat"])
        lng = float(data[0]["lon"])
        GeocodeCache.objects.update_or_create(
            city=city_clean,
            state=state_clean,
            defaults={"lat": lat, "lng": lng, "found": True},
        )
        return lat, lng
    else:
        # Cache the miss so we don't re-query
        GeocodeCache.objects.update_or_create(
            city=city_clean,
            state=state_clean,
            defaults={"lat": None, "lng": None, "found": False},
        )
        logger.debug("Geocoding failed for: %s, %s", city_clean, state_clean)
        return None


def geocode_stations_for_states(state_list: list[str], verbose: bool = False) -> int:
    """
    Geocode all ungeocoded fuel stations belonging to the given states.
    Returns the count of newly geocoded stations.
    """
    from route_planner.models import FuelStation

    stations = FuelStation.objects.filter(
        state__in=state_list, geocoded=False
    )

    # Build unique city+state pairs to minimise API calls
    unique_pairs = list(
        stations.values_list("city", "state").distinct()
    )

    if verbose:
        print(f"Geocoding {len(unique_pairs)} unique city/state combos "
              f"across {len(state_list)} states …")

    count = 0
    for city, state in unique_pairs:
        coords = geocode_city_state(city, state)
        if coords:
            lat, lng = coords
            updated = FuelStation.objects.filter(
                city=city, state=state, geocoded=False
            ).update(lat=lat, lng=lng, geocoded=True)
            count += updated
        else:
            # Mark as attempted (geocoded=True, lat/lng=None) so we skip next time
            FuelStation.objects.filter(
                city=city, state=state, geocoded=False
            ).update(geocoded=True)

    return count
