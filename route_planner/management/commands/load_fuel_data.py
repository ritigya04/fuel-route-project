"""
Management command: load_fuel_data
-----------------------------------
Loads the OPIS fuel price CSV into the FuelStation table.

Usage:
    python manage.py load_fuel_data
    python manage.py load_fuel_data --path /custom/path/to/prices.csv
    python manage.py load_fuel_data --clear     # wipe existing data first
"""

import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from route_planner.models import FuelStation


class Command(BaseCommand):
    help = "Load fuel station price data from the OPIS CSV file into the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--path",
            type=str,
            default=None,
            help="Path to the CSV file (default: data/fuel_prices.csv in project root).",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Delete all existing FuelStation records before loading.",
        )

    def handle(self, *args, **options):
        csv_path = Path(options["path"] or settings.FUEL_DATA_PATH)

        if not csv_path.exists():
            raise CommandError(f"CSV file not found: {csv_path}")

        if options["clear"]:
            deleted, _ = FuelStation.objects.all().delete()
            self.stdout.write(self.style.WARNING(f"Deleted {deleted} existing stations."))

        stations_to_create = []
        skipped = 0

        with csv_path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                try:
                    price = float(row["Retail Price"])
                    opis_id = int(row["OPIS Truckstop ID"])
                except (ValueError, KeyError):
                    skipped += 1
                    continue

                stations_to_create.append(
                    FuelStation(
                        opis_id=opis_id,
                        name=(row.get("Truckstop Name") or "").strip()[:255],
                        address=(row.get("Address") or "").strip()[:255],
                        city=(row.get("City") or "").strip()[:100],
                        state=(row.get("State") or "").strip().upper()[:10],
                        rack_id=int(row["Rack ID"]) if row.get("Rack ID") else None,
                        retail_price=price,
                    )
                )

        # Bulk insert in chunks for speed
        chunk_size = 500
        total_created = 0
        for i in range(0, len(stations_to_create), chunk_size):
            chunk = stations_to_create[i : i + chunk_size]
            FuelStation.objects.bulk_create(chunk, ignore_conflicts=False)
            total_created += len(chunk)

        self.stdout.write(
            self.style.SUCCESS(
                f"✅  Loaded {total_created} fuel stations. "
                f"Skipped {skipped} rows with invalid data."
            )
        )
        self.stdout.write(
            "Next step → run:  python manage.py geocode_stations --states <ST1> <ST2> …"
        )
