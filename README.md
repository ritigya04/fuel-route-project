# ⛽ Fuel Route Optimizer — Django REST API

A Django REST API that plans the **cheapest fuel stops** for a cross-USA road trip.
Give it a start and end location; it returns the optimal gas stations to stop at,
a map polyline, and the total fuel bill.

---

## Table of Contents

1. [How It Works](#how-it-works)
2. [Project Structure](#project-structure)
3. [Step-by-Step Setup](#step-by-step-setup)
4. [Using the API](#using-the-api)
5. [Postman Demo Guide](#postman-demo-guide)
6. [Algorithm Explained](#algorithm-explained)
7. [Design Decisions](#design-decisions)

---

## How It Works

```
POST /api/route/
  { "start": "Chicago, IL", "end": "Los Angeles, CA" }

         │
         ▼
  1. Geocode start & end  ──▶  Nominatim (free OSM geocoding)
         │
         ▼
  2. Get driving route    ──▶  OSRM public API (free, no key)
         │
         ▼
  3. Find states along route  (bounding-box lookup)
         │
         ▼
  4. Lazy-geocode stations in those states  (Nominatim + DB cache)
         │
         ▼
  5. Map stations → nearest route point  (haversine + projection)
         │
         ▼
  6. Greedy look-ahead algorithm  →  cheapest stops every ≤500 miles
         │
         ▼
  7. Return JSON  (summary + fuel stops + map polyline)
```

---

## Project Structure

```
fuel_route_project/
├── manage.py
├── requirements.txt
├── .env.example
├── data/
│   └── fuel_prices.csv            ← OPIS truckstop price data
│
├── fuel_route/                    ← Django project config
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
│
└── route_planner/                 ← Main Django app
    ├── models.py                  ← FuelStation, GeocodeCache
    ├── views.py                   ← POST /api/route/ endpoint
    ├── urls.py
    ├── admin.py
    ├── apps.py
    │
    ├── services/
    │   ├── routing.py             ← OSRM + polyline decode + haversine
    │   ├── geocoder.py            ← Nominatim geocoding with DB cache
    │   └── fuel_optimizer.py      ← Core optimization algorithm
    │
    └── management/commands/
        ├── load_fuel_data.py      ← Import CSV → DB
        └── geocode_stations.py    ← Geocode stations by state
```

---

## Step-by-Step Setup

### Prerequisites

- Python 3.11+
- pip
- Internet connection (for Nominatim + OSRM calls)

---

### Step 1 — Clone / Enter the project

```bash
cd fuel_route_project
```

---

### Step 2 — Create a virtual environment

```bash
python -m venv venv

# Activate it:
# macOS / Linux:
source venv/bin/activate

# Windows:
venv\Scripts\activate
```

---

### Step 3 — Install dependencies

```bash
pip install -r requirements.txt
```

You should see Django, DRF, requests, etc. all install successfully.

---

### Step 4 — Configure environment

```bash
cp .env.example .env
```

The defaults work out of the box. You can change `SECRET_KEY` for production.

---

### Step 5 — Run database migrations

```bash
python manage.py migrate
```

This creates the SQLite database (`db.sqlite3`) with the `FuelStation` and
`GeocodeCache` tables.

---

### Step 6 — Load the fuel price data

```bash
python manage.py load_fuel_data
```

Expected output:
```
✅  Loaded 8151 fuel stations. Skipped 0 rows with invalid data.
Next step → run:  python manage.py geocode_stations --states <ST1> <ST2> …
```

---

### Step 7 — Geocode stations for the states you'll demo

> ⚠️  Nominatim rate-limits to **1 request/second**.
> Each unique city+state = 1 request, results are cached in DB.
> Pre-geocoding 3-4 states takes ~5-15 minutes depending on city count.

For a Chicago → LA demo, pre-geocode:

```bash
python manage.py geocode_stations --states IL MO KS OK TX NM AZ CA
```

This covers the **Route 66 corridor**.

For a New York → Miami demo:
```bash
python manage.py geocode_stations --states NY NJ DE MD VA NC SC GA FL
```

Watch the output — it prints each state's progress.

> 💡 **Tip:** The API also geocodes on-demand for any un-geocoded states when
> a route request hits, so you can skip this step and just wait a bit longer
> on the first API call.

---

### Step 8 — Start the development server

```bash
python manage.py runserver
```

Server starts at: **http://127.0.0.1:8000/**

---

### Step 9 — Make your first request

Using **curl**:

```bash
curl -X POST http://127.0.0.1:8000/api/route/ \
  -H "Content-Type: application/json" \
  -d '{"start": "Chicago, IL", "end": "Los Angeles, CA"}'
```

Or open **http://127.0.0.1:8000/api/route/** in a browser — DRF's browsable
API lets you POST directly from the UI.

---

## Using the API

### Endpoint

```
POST /api/route/
Content-Type: application/json
```

### Request Body

| Field   | Type   | Required | Description                              |
|---------|--------|----------|------------------------------------------|
| `start` | string | ✅       | Starting location (city, state or address) |
| `end`   | string | ✅       | Ending location (city, state or address)   |

**Example:**
```json
{
  "start": "New York, NY",
  "end": "Los Angeles, CA"
}
```

---

### Response

```json
{
  "summary": {
    "start": "New York, NY",
    "end": "Los Angeles, CA",
    "start_coords": { "lat": 40.7128, "lng": -74.006 },
    "end_coords":   { "lat": 34.0522, "lng": -118.2437 },
    "total_distance_miles": 2790.4,
    "estimated_drive_time": "41h 12m",
    "total_fuel_stops": 6,
    "total_gallons_purchased": 218.5,
    "total_fuel_cost_usd": 672.40,
    "vehicle_range_miles": 500,
    "vehicle_mpg": 10,
    "states_traversed": ["AZ", "CA", "KS", "MO", "NJ", "NM", "NY", "OK", "PA", "TX"]
  },

  "fuel_stops": [
    {
      "stop_number": 1,
      "station_name": "WOODSHED OF BIG CABIN",
      "address": "I-44, EXIT 283 & US-69",
      "city": "Big Cabin",
      "state": "OK",
      "coordinates": { "lat": 36.538, "lng": -95.023 },
      "price_per_gallon_usd": 3.007,
      "route_mile": 1340.2,
      "detour_miles": 0.4,
      "gallons_purchased": 32.5,
      "cost_at_stop_usd": 97.73
    }
    // … more stops
  ],

  "map": {
    "encoded_polyline": "...",
    "waypoints_sample": [
      { "lat": 40.71280, "lng": -74.00600 },
      // … up to 200 sampled points
    ],
    "total_waypoints": 4832
  }
}
```

---

### Error Responses

| Status | Meaning                                               |
|--------|-------------------------------------------------------|
| 400    | Bad request — missing fields, invalid location, no route found |
| 503    | No geocoded stations for this route yet               |

---

## Postman Demo Guide

1. Open Postman → **New Request**
2. Method: `POST`
3. URL: `http://127.0.0.1:8000/api/route/`
4. **Body** tab → select **raw** → set type to **JSON**
5. Paste:
   ```json
   { "start": "Chicago, IL", "end": "Los Angeles, CA" }
   ```
6. Hit **Send**
7. Show the response JSON (summary + fuel_stops + map)
8. Optionally, use the `encoded_polyline` value at https://valhalla.github.io/demos/polyline/
   to visualise the route on a map live in the demo.

---

## Algorithm Explained

### Station Proximity Detection

For each geocoded station, we find its **nearest point on the route polyline**:

1. Down-sample the polyline to ~500 representative points.
2. Find the closest sample point to the station (haversine distance).
3. Refine by searching ±step neighbours around that point.
4. If the perpendicular distance ≤ 10 miles → station is "on route".
5. Assign it a `route_mile` (cumulative mileage at the nearest route point).

### Greedy Look-Ahead Stop Selection

```
current_mile = 0
tank = 500 miles  (start full)

while tank < distance_to_destination:
    reachable   = stations within [current_mile, current_mile + tank]
    preferred   = reachable where station.route_mile >= current_mile + 300
    candidates  = preferred  if any, else all reachable
    best_stop   = cheapest in candidates
    
    record stop (gallons = miles_since_last_stop / 10, cost = gallons × price)
    
    tank        = 500   # fill to full
    current_mile= best_stop.route_mile
```

**Why this works well:**
- Prefers stations that are 300-500 miles ahead (reduces total stops).
- Falls back to any reachable station if none in the sweet spot.
- Always picks the cheapest option in the candidate window.
- Simple, fast, deterministic — responds in < 2 seconds after geocoding.

---

## Design Decisions

| Decision | Rationale |
|---|---|
| **OSRM** for routing | Completely free, no API key, accurate road routing |
| **Nominatim** for geocoding | Free OSM-based geocoder, no key required |
| **SQLite** for dev | Zero setup; swap to PostgreSQL for production in `settings.py` |
| **Lazy geocoding** | Geocode only stations in states on the requested route |
| **DB geocode cache** | Each city+state is geocoded once, never again |
| **Greedy algorithm** | O(n) per route, simple and fast enough for this dataset |
| **State bounding boxes** | Zero API calls to determine which states route passes through |
