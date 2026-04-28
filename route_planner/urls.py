from django.urls import path
from .views import RoutePlannerView, RouteStatusView

urlpatterns = [
    path("route/", RoutePlannerView.as_view(), name="route-planner"),
    path("status/", RouteStatusView.as_view(), name="route-status"),
]
