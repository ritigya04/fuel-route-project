"""
Management command: geocode_stations
--------------------------------------
Geocodes fuel stations using the Nominatim API (1 req/sec — free).

Usage:
    # Geocode all stations in Illinois and Missouri:
    python manage.py geocode_stations --states IL MO

    # Geocode ALL states (slow — ~2-4 hours for full dataset):
    python manage.py geocode_stations --all

    # Show progress:
    python manage.py geocode_stations --states TX OK --verbose
"""

import time
from django.core.management.base import BaseCommand
from route_planner.models import FuelStation
from route_planner.services.geocoder import geocode_city_state


class Command(BaseCommand):
    help = "Geocode fuel stations by city/state using Nominatim (cached to DB)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--states",
            nargs="+",
            type=str,
            metavar="STATE",
            help="Two-letter state codes to geocode (e.g. --states IL MO TX).",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            help="Geocode stations in ALL states (very slow).",
        )

    def handle(self, *args, **options):
        if options["all"]:
            states = list(
                FuelStation.objects.values_list("state", flat=True).distinct()
            )
            self.stdout.write(f"Geocoding all {len(states)} states …")
        elif options["states"]:
            states = [s.upper() for s in options["states"]]
        else:
            self.stderr.write(
                self.style.ERROR(
                    "Please provide --states <ST> … or --all.\n"
                    "Example: python manage.py geocode_stations --states IL MO TX"
                )
            )
            return

        for state in states:
            qs = FuelStation.objects.filter(state=state, geocoded=False)
            unique_cities = list(qs.values_list("city", flat=True).distinct())

            if not unique_cities:
                self.stdout.write(f"  {state}: all stations already geocoded.")
                continue

            self.stdout.write(
                f"  {state}: geocoding {len(unique_cities)} unique cities …"
            )

            success = 0
            failed = 0
            for city in unique_cities:
                coords = geocode_city_state(city, state)
                if coords:
                    lat, lng = coords
                    FuelStation.objects.filter(
                        city=city, state=state, geocoded=False
                    ).update(lat=lat, lng=lng, geocoded=True)
                    success += 1
                else:
                    FuelStation.objects.filter(
                        city=city, state=state, geocoded=False
                    ).update(geocoded=True)  # mark attempted
                    failed += 1

                if options["verbosity"] > 1:
                    self.stdout.write(f"    {'✅' if coords else '❌'} {city}, {state}")

            self.stdout.write(
                self.style.SUCCESS(
                    f"  {state}: {success} cities geocoded, {failed} failed."
                )
            )

        self.stdout.write(self.style.SUCCESS("\n✅  Geocoding complete."))
