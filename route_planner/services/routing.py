"""
routing.py
----------
Interfaces with the OSRM public routing API (free, no API key required).
Also provides polyline decode and haversine distance utilities.
"""

import math
import time
import requests
from django.conf import settings


# --------------------------------------------------------------------------- #
#  Maths helpers
# --------------------------------------------------------------------------- #

def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in miles between two lat/lng points."""
    R = 3_958.8  # Earth radius in miles
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def decode_polyline(encoded: str) -> list[tuple[float, float]]:
    """
    Decode a Google/OSRM encoded polyline string into a list of (lat, lng) tuples.
    Precision: 1e-5
    """
    points = []
    index = lat = lng = 0

    while index < len(encoded):
        for coord in ("lat", "lng"):
            result = shift = 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if coord == "lat":
                lat += delta
            else:
                lng += delta
        points.append((lat / 1e5, lng / 1e5))

    return points


def cumulative_distances(points: list[tuple[float, float]]) -> list[float]:
    """
    Given a list of (lat, lng) points, return a list of cumulative distances
    in miles (index i = total miles from point 0 to point i).
    """
    dists = [0.0]
    for i in range(1, len(points)):
        d = haversine(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])
        dists.append(dists[-1] + d)
    return dists


# --------------------------------------------------------------------------- #
#  Geocoding via Nominatim (start/end locations)
# --------------------------------------------------------------------------- #

def geocode_location(location_str: str) -> tuple[float, float]:
    """
    Geocode a free-text US location (e.g. 'Chicago, IL') using Nominatim.
    Returns (lat, lng). Raises ValueError if not found.
    """
    url = f"{settings.NOMINATIM_BASE_URL}/search"
    params = {
        "q": f"{location_str}, USA",
        "format": "json",
        "limit": 1,
        "countrycodes": "us",
    }
    headers = {"User-Agent": settings.NOMINATIM_USER_AGENT}

    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        raise ValueError(f"Nominatim request failed: {exc}") from exc

    if not data:
        raise ValueError(f"Could not geocode location: '{location_str}'. "
                         "Try a more specific US city or address.")

    return float(data[0]["lat"]), float(data[0]["lon"])


# --------------------------------------------------------------------------- #
#  OSRM Route Fetcher
# --------------------------------------------------------------------------- #

def get_route(
    start_lat: float,
    start_lng: float,
    end_lat: float,
    end_lng: float,
) -> dict:
    """
    Call OSRM to get the driving route between two points.

    Returns a dict:
    {
        "distance_miles": float,
        "duration_seconds": float,
        "encoded_polyline": str,
        "waypoints": [(lat, lng), ...],   # decoded from polyline
        "cumulative_miles": [float, ...], # cumulative distance per waypoint
    }
    """
    # OSRM expects coordinates as lng,lat
    coords = f"{start_lng},{start_lat};{end_lng},{end_lat}"
    url = f"{settings.OSRM_BASE_URL}/route/v1/driving/{coords}"
    params = {
        "overview": "full",
        "geometries": "polyline",  # encoded polyline
        "steps": "false",
    }

    try:
        resp = requests.get(url, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        raise ValueError(f"OSRM routing request failed: {exc}") from exc

    if data.get("code") != "Ok" or not data.get("routes"):
        raise ValueError(
            f"OSRM could not find a route. Code: {data.get('code')}. "
            "Make sure both locations are reachable by road in the USA."
        )

    route = data["routes"][0]
    distance_meters = route["distance"]
    distance_miles = distance_meters / 1609.344
    duration_seconds = route["duration"]
    encoded_poly = route["geometry"]

    waypoints = decode_polyline(encoded_poly)
    cum_miles = cumulative_distances(waypoints)

    return {
        "distance_miles": round(distance_miles, 2),
        "duration_seconds": round(duration_seconds),
        "encoded_polyline": encoded_poly,
        "waypoints": waypoints,
        "cumulative_miles": cum_miles,
    }
