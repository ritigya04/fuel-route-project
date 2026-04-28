from django.db import models


class FuelStation(models.Model):
    """
    Represents a fuel station loaded from the OPIS CSV dataset.
    Coordinates are populated lazily via the geocode_stations management command.
    """
    opis_id = models.IntegerField(db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=10, db_index=True)
    rack_id = models.IntegerField(null=True, blank=True)
    retail_price = models.FloatField()

    # Populated after geocoding
    lat = models.FloatField(null=True, blank=True, db_index=True)
    lng = models.FloatField(null=True, blank=True, db_index=True)
    geocoded = models.BooleanField(default=False, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["state", "geocoded"]),
            models.Index(fields=["retail_price"]),
        ]

    def __str__(self):
        return f"{self.name} — {self.city}, {self.state} @ ${self.retail_price:.3f}"


class GeocodeCache(models.Model):
    """
    Caches Nominatim geocoding results for city+state combos to avoid
    re-querying the API for the same location.
    """
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=10)
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    found = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("city", "state")]

    def __str__(self):
        return f"{self.city}, {self.state} → ({self.lat}, {self.lng})"
