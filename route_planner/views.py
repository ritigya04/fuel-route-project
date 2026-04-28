"""
views.py
--------
Single endpoint: POST /api/route/

Request body:
    { "start": "Chicago, IL", "end": "Los Angeles, CA" }

Response:
    {
        "summary": { ... },
        "fuel_stops": [ ... ],
        "map": { "encoded_polyline": "...", "waypoints": [...] }
    }
"""

import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from route_planner.services.routing import geocode_location, get_route
from route_planner.services.fuel_optimizer import (
    states_along_route,
    map_stations_to_route,
    select_fuel_stops,
)
from route_planner.models import FuelStation

logger = logging.getLogger(__name__)


from django.db.models import Count


class RouteStatusView(APIView):
    """
    GET /api/status/

    Shows how many stations are geocoded per state.
    Use this to confirm pre-geocoding is done before hitting /api/route/.
    """

    def get(self, request):
        from django.db.models import Count, Q

        states_data = (
            FuelStation.objects
            .values("state")
            .annotate(
                total=Count("id"),
                geocoded=Count("id", filter=Q(geocoded=True, lat__isnull=False)),
            )
            .order_by("state")
        )

        result = []
        for row in states_data:
            pct = round(row["geocoded"] / row["total"] * 100, 1) if row["total"] else 0
            result.append({
                "state": row["state"],
                "total_stations": row["total"],
                "geocoded_stations": row["geocoded"],
                "geocoded_pct": pct,
                "ready": pct > 50,
            })

        ready_count = sum(1 for r in result if r["ready"])
        return Response({
            "total_states_in_db": len(result),
            "states_ready_for_routing": ready_count,
            "note": "Run `python manage.py geocode_stations --states <ST1> <ST2>` to geocode states.",
            "states": result,
        })


class RoutePlannerView(APIView):
    """
    POST /api/route/

    Accepts JSON: {"start": "<location>", "end": "<location>"}
    Returns the optimal fuel-stop plan for a cross-USA drive.
    """

    def post(self, request):
        start = (request.data.get("start") or "").strip()
        end = (request.data.get("end") or "").strip()

        if not start or not end:
            return Response(
                {"error": "Both 'start' and 'end' fields are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ------------------------------------------------------------------ #
        # 1. Geocode start and end
        # ------------------------------------------------------------------ #
        try:
            start_lat, start_lng = geocode_location(start)
            end_lat, end_lng = geocode_location(end)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # ------------------------------------------------------------------ #
        # 2. Get OSRM route
        # ------------------------------------------------------------------ #
        try:
            route_data = get_route(start_lat, start_lng, end_lat, end_lng)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        waypoints = route_data["waypoints"]
        cum_miles = route_data["cumulative_miles"]
        total_miles = route_data["distance_miles"]

        # ------------------------------------------------------------------ #
        # 3. Determine which US states the route passes through
        # ------------------------------------------------------------------ #
        route_states = states_along_route(waypoints)
        logger.info("Route states: %s", route_states)

        # ------------------------------------------------------------------ #
        # 4. Load geocoded stations in route states
        # ------------------------------------------------------------------ #
        stations_qs = FuelStation.objects.filter(
            state__in=route_states,
            geocoded=True,
            lat__isnull=False,
            lng__isnull=False,
        ).order_by("retail_price")

        if not stations_qs.exists():
            missing = " ".join(route_states)
            return Response(
                {
                    "error": (
                        f"No geocoded fuel stations found for states: {route_states}. "
                        "Pre-geocode these states by running: "
                        f"python manage.py geocode_stations --states {missing}"
                    ),
                    "states_needed": route_states,
                    "fix": f"python manage.py geocode_stations --states {missing}",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # ------------------------------------------------------------------ #
        # 5. Map stations to route — find which ones are near the route
        # ------------------------------------------------------------------ #
        stations_on_route = map_stations_to_route(waypoints, cum_miles, stations_qs)

        if not stations_on_route:
            return Response(
                {
                    "error": (
                        "No fuel stations found near this route. "
                        "The geocoding data may be incomplete. "
                        "Try running: python manage.py geocode_stations --states "
                        + " ".join(route_states)
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # ------------------------------------------------------------------ #
        # 6. Optimise fuel stops
        # ------------------------------------------------------------------ #
        try:
            fuel_stops = select_fuel_stops(stations_on_route, total_miles)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # ------------------------------------------------------------------ #
        # 7. Build response
        # ------------------------------------------------------------------ #
        total_fuel_cost = round(sum(s.cost_at_stop for s in fuel_stops), 2)
        total_gallons = round(sum(s.gallons_purchased for s in fuel_stops), 2)

        hours, mins = divmod(route_data["duration_seconds"] // 60, 60)
        duration_str = f"{int(hours)}h {int(mins)}m"

        response_payload = {
            "summary": {
                "start": start,
                "end": end,
                "start_coords": {"lat": round(start_lat, 6), "lng": round(start_lng, 6)},
                "end_coords": {"lat": round(end_lat, 6), "lng": round(end_lng, 6)},
                "total_distance_miles": total_miles,
                "estimated_drive_time": duration_str,
                "total_fuel_stops": len(fuel_stops),
                "total_gallons_purchased": total_gallons,
                "total_fuel_cost_usd": total_fuel_cost,
                "vehicle_range_miles": 500,
                "vehicle_mpg": 10,
                "states_traversed": route_states,
            },
            "fuel_stops": [
                {
                    "stop_number": idx + 1,
                    "station_name": s.station_name,
                    "address": s.address,
                    "city": s.city,
                    "state": s.state,
                    "coordinates": {"lat": round(s.lat, 6), "lng": round(s.lng, 6)},
                    "price_per_gallon_usd": s.retail_price,
                    "route_mile": s.route_mile,
                    "detour_miles": s.detour_miles,
                    "gallons_purchased": s.gallons_purchased,
                    "cost_at_stop_usd": s.cost_at_stop,
                }
                for idx, s in enumerate(fuel_stops)
            ],
            "map": {
                "encoded_polyline": route_data["encoded_polyline"],
                "waypoints_sample": [
                    {"lat": round(lat, 5), "lng": round(lng, 5)}
                    for lat, lng in waypoints[::max(1, len(waypoints) // 200)]
                ],
                "total_waypoints": len(waypoints),
            },
        }

        return Response(response_payload, status=status.HTTP_200_OK)
