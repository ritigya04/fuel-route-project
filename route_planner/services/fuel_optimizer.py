"""
fuel_optimizer.py
-----------------
Core algorithm:

1. Given a decoded route (list of lat/lng waypoints + cumulative miles),
   find which fuel stations lie within MAX_STATION_DETOUR_MILES of the route.

2. Assign each qualifying station a "route_mile" value — its projection
   onto the route (the cumulative mileage at the nearest route point).

3. Use a greedy look-ahead algorithm to pick the optimal fuel stops:
   - Always start with a full tank (MAX_RANGE miles).
   - From current position, look at all reachable stations (within tank range).
   - Prefer stations in the "sweet-spot window" (ideally 300–500 miles ahead)
     to avoid too many stops.  Fall back to 0–300 if nothing farther exists.
   - Among candidates in the window, pick the cheapest one.
   - Refuel to full and advance.

4. Calculate total fuel cost.
"""

import math
import logging
from dataclasses import dataclass, field
from typing import Optional

from django.conf import settings

from .routing import haversine

logger = logging.getLogger(__name__)

MAX_RANGE: float = settings.VEHICLE_MAX_RANGE_MILES   # 500 miles
MPG: float = settings.VEHICLE_MPG                     # 10 mpg
MAX_DETOUR: float = settings.MAX_STATION_DETOUR_MILES # 10 miles


@dataclass
class StationOnRoute:
    """A fuel station mapped to its position along the route."""
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    retail_price: float
    lat: float
    lng: float
    route_mile: float          # mileage along route of nearest route point
    detour_miles: float        # perpendicular distance to route


@dataclass
class FuelStop:
    """One planned fuel stop in the final itinerary."""
    station_name: str
    address: str
    city: str
    state: str
    lat: float
    lng: float
    retail_price: float
    route_mile: float
    detour_miles: float
    gallons_purchased: float
    cost_at_stop: float


# --------------------------------------------------------------------------- #
#  Step 1 — Map stations to route
# --------------------------------------------------------------------------- #

def map_stations_to_route(
    route_waypoints: list[tuple[float, float]],
    route_cum_miles: list[float],
    stations,                          # QuerySet of FuelStation
) -> list[StationOnRoute]:
    """
    For every geocoded station, find the nearest route point.
    Keep only stations within MAX_DETOUR miles of the route.

    Optimisation: we down-sample route points to every 5th point
    (≈ every 0.5 mi at typical point density) for the nearest-point search,
    then refine with the immediate neighbours.
    """
    # Down-sample indices for fast initial scan
    step = max(1, len(route_waypoints) // 500)   # keep ~500 sample points
    sample_indices = list(range(0, len(route_waypoints), step))
    if sample_indices[-1] != len(route_waypoints) - 1:
        sample_indices.append(len(route_waypoints) - 1)

    results: list[StationOnRoute] = []

    for station in stations:
        if station.lat is None or station.lng is None:
            continue

        # Fast pass — find the closest sample point
        best_idx = min(
            sample_indices,
            key=lambda i: haversine(station.lat, station.lng,
                                    route_waypoints[i][0], route_waypoints[i][1])
        )

        # Refine: search ±step around best_idx
        search_start = max(0, best_idx - step)
        search_end = min(len(route_waypoints) - 1, best_idx + step)
        best_idx = min(
            range(search_start, search_end + 1),
            key=lambda i: haversine(station.lat, station.lng,
                                    route_waypoints[i][0], route_waypoints[i][1])
        )

        detour = haversine(
            station.lat, station.lng,
            route_waypoints[best_idx][0], route_waypoints[best_idx][1]
        )

        if detour <= MAX_DETOUR:
            results.append(StationOnRoute(
                opis_id=station.opis_id,
                name=station.name,
                address=station.address,
                city=station.city,
                state=station.state,
                retail_price=station.retail_price,
                lat=station.lat,
                lng=station.lng,
                route_mile=route_cum_miles[best_idx],
                detour_miles=round(detour, 2),
            ))

    # Sort by position along route
    results.sort(key=lambda s: s.route_mile)
    logger.info("Stations on route: %d (from %d geocoded)", len(results), stations.count())
    return results


# --------------------------------------------------------------------------- #
#  Step 2 — Greedy optimal stop selection
# --------------------------------------------------------------------------- #

def select_fuel_stops(
    stations_on_route: list[StationOnRoute],
    total_distance_miles: float,
) -> list[FuelStop]:
    """
    Greedy look-ahead algorithm to pick cheapest fuel stops.

    Rules
    -----
    - Start full tank (MAX_RANGE miles of fuel).
    - At each step, find all stations reachable with remaining fuel.
    - Prefer stations in the window [current + SWEET_SPOT_START, current + MAX_RANGE].
      If none exist there, fall back to any reachable station.
    - Pick the cheapest station in the candidate window.
    - Fill up to full (MAX_RANGE) at every stop.
    - Stop when remaining tank can reach the destination.
    """
    SWEET_SPOT_START = 300   # miles ahead: start of "preferred" window

    current_mile: float = 0.0
    tank_miles: float = MAX_RANGE        # start with a full tank
    stops: list[FuelStop] = []
    safety_counter = 0

    while True:
        safety_counter += 1
        if safety_counter > 200:
            raise RuntimeError("Optimisation loop did not converge — check data.")

        remaining_to_dest = total_distance_miles - current_mile

        # Can we reach the destination with the current tank?
        if tank_miles >= remaining_to_dest:
            break

        # Find all stations reachable from current position
        reachable = [
            s for s in stations_on_route
            if current_mile < s.route_mile <= current_mile + tank_miles
        ]

        if not reachable:
            raise ValueError(
                f"No fuel stations found between mile {current_mile:.0f} and "
                f"mile {current_mile + tank_miles:.0f}. "
                "The dataset may not have stations in this area of the route."
            )

        # Preferred window: SWEET_SPOT_START – MAX_RANGE ahead
        preferred = [
            s for s in reachable
            if s.route_mile >= current_mile + SWEET_SPOT_START
        ]
        candidates = preferred if preferred else reachable

        # Pick the cheapest station in the candidate window
        best: StationOnRoute = min(candidates, key=lambda s: s.retail_price)

        miles_to_stop = best.route_mile - current_mile
        tank_on_arrival = tank_miles - miles_to_stop
        gallons_to_fill = (MAX_RANGE - tank_on_arrival) / MPG
        cost = round(gallons_to_fill * best.retail_price, 2)

        stops.append(FuelStop(
            station_name=best.name,
            address=best.address,
            city=best.city,
            state=best.state,
            lat=best.lat,
            lng=best.lng,
            retail_price=round(best.retail_price, 4),
            route_mile=round(best.route_mile, 1),
            detour_miles=best.detour_miles,
            gallons_purchased=round(gallons_to_fill, 2),
            cost_at_stop=cost,
        ))

        current_mile = best.route_mile
        tank_miles = MAX_RANGE   # filled to full

    return stops


# --------------------------------------------------------------------------- #
#  Step 3 — Determine US states along the route
# --------------------------------------------------------------------------- #

# Approximate bounding boxes for all US states (lat_min, lat_max, lng_min, lng_max)
_STATE_BBOXES: dict[str, tuple[float, float, float, float]] = {
    "AL": (30.14, 35.01, -88.47, -84.89), "AK": (54.6, 71.5, -180.0, -129.99),
    "AZ": (31.33, 37.0, -114.82, -109.04), "AR": (33.0, 36.5, -94.62, -89.64),
    "CA": (32.53, 42.0, -124.41, -114.13), "CO": (36.99, 41.0, -109.06, -102.04),
    "CT": (40.95, 42.05, -73.73, -71.78), "DE": (38.45, 39.84, -75.79, -75.05),
    "FL": (24.39, 31.0, -87.63, -79.97), "GA": (30.36, 35.0, -85.61, -80.84),
    "HI": (18.86, 22.24, -160.25, -154.8), "ID": (41.99, 49.0, -117.24, -111.04),
    "IL": (36.97, 42.51, -91.51, -87.02), "IN": (37.77, 41.76, -88.1, -84.78),
    "IA": (40.37, 43.5, -96.64, -90.14), "KS": (36.99, 40.0, -102.05, -94.59),
    "KY": (36.49, 39.15, -89.57, -81.96), "LA": (28.93, 33.02, -94.04, -88.82),
    "ME": (43.06, 47.46, -71.08, -66.95), "MD": (37.91, 39.72, -79.49, -75.05),
    "MA": (41.24, 42.89, -73.51, -69.93), "MI": (41.7, 48.31, -90.42, -82.41),
    "MN": (43.5, 49.38, -97.24, -89.49), "MS": (30.18, 34.99, -91.66, -88.1),
    "MO": (35.99, 40.61, -95.77, -89.1), "MT": (44.36, 49.0, -116.05, -104.04),
    "NE": (40.0, 43.0, -104.06, -95.31), "NV": (35.0, 42.0, -120.0, -114.04),
    "NH": (42.7, 45.31, -72.56, -70.61), "NJ": (38.79, 41.36, -75.56, -73.89),
    "NM": (31.33, 37.0, -109.05, -103.0), "NY": (40.5, 45.02, -79.76, -71.86),
    "NC": (33.84, 36.59, -84.32, -75.46), "ND": (45.94, 49.0, -104.05, -96.56),
    "OH": (38.4, 42.0, -84.82, -80.52), "OK": (33.62, 37.0, -103.0, -94.43),
    "OR": (41.99, 46.24, -124.57, -116.46), "PA": (39.72, 42.27, -80.52, -74.69),
    "RI": (41.15, 42.02, -71.86, -71.12), "SC": (32.04, 35.22, -83.35, -78.54),
    "SD": (42.48, 45.94, -104.06, -96.44), "TN": (34.98, 36.68, -90.31, -81.65),
    "TX": (25.84, 36.5, -106.65, -93.51), "UT": (37.0, 42.0, -114.05, -109.04),
    "VT": (42.73, 45.02, -73.43, -71.5), "VA": (36.54, 39.47, -83.68, -75.24),
    "WA": (45.54, 49.0, -124.73, -116.92), "WV": (37.2, 40.64, -82.64, -77.72),
    "WI": (42.49, 47.08, -92.89, -86.25), "WY": (41.0, 45.01, -111.06, -104.05),
    "DC": (38.79, 38.99, -77.12, -76.91),
}


def states_along_route(
    waypoints: list[tuple[float, float]],
    sample_every: int = 10,
) -> list[str]:
    """
    Determine which US states the route passes through by checking
    sampled waypoints against state bounding boxes.
    Returns a sorted list of state abbreviations.
    """
    found_states: set[str] = set()
    sampled = waypoints[::sample_every]

    for lat, lng in sampled:
        for state, (lat_min, lat_max, lng_min, lng_max) in _STATE_BBOXES.items():
            if lat_min <= lat <= lat_max and lng_min <= lng <= lng_max:
                found_states.add(state)

    return sorted(found_states)
