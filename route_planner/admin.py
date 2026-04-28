from django.contrib import admin
from .models import FuelStation, GeocodeCache


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "state", "retail_price", "geocoded", "lat", "lng")
    list_filter = ("state", "geocoded")
    search_fields = ("name", "city", "state")
    ordering = ("state", "retail_price")


@admin.register(GeocodeCache)
class GeocodeCacheAdmin(admin.ModelAdmin):
    list_display = ("city", "state", "lat", "lng", "found", "created_at")
    list_filter = ("state", "found")
    search_fields = ("city", "state")
