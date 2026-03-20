"""
SmartTrip AI - Travel Time Estimator
Estimates travel time between coordinates.

Priority order:
    1. OpenRouteService (real road routing, if ORS_API_KEY set)
       + TomTom live traffic multiplier (if TOMTOM_API_KEY set)
    2. Haversine + city-specific speed model (static fallback, always available)

Both driving and walking modes are supported.
"""

import math
from typing import Tuple, Optional
from engine.data_loader import get_data_store, haversine_km


# ── Speed / Detour Constants ──────────────────────────────────────────────────

# Average driving speeds in km/h by city and congestion level
BASE_SPEEDS = {
    # Original 3 cities
    "madrid":        {"free_flow": 38, "congested": 12, "avg": 25},
    "barcelona":     {"free_flow": 35, "congested": 10, "avg": 22},
    "seville":       {"free_flow": 40, "congested": 15, "avg": 28},
    # New cities
    "valencia":      {"free_flow": 37, "congested": 13, "avg": 24},
    "bilbao":        {"free_flow": 36, "congested": 13, "avg": 24},
    "granada":       {"free_flow": 32, "congested": 10, "avg": 21},
    "malaga":        {"free_flow": 38, "congested": 13, "avg": 25},
    "toledo":        {"free_flow": 28, "congested": 8,  "avg": 18},  # compact medieval
    "salamanca":     {"free_flow": 32, "congested": 10, "avg": 21},
    "san sebastian": {"free_flow": 33, "congested": 11, "avg": 22},
    "cordoba":       {"free_flow": 30, "congested": 9,  "avg": 19},  # old town streets
    "palma":         {"free_flow": 36, "congested": 12, "avg": 23},
    "zaragoza":      {"free_flow": 38, "congested": 13, "avg": 25},
}

# Road distance multiplier over straight-line (detour factor)
DETOUR_FACTORS = {
    "madrid":        1.35,
    "barcelona":     1.40,   # grid + one-ways
    "seville":       1.45,   # narrow old-town streets
    "valencia":      1.38,
    "bilbao":        1.42,
    "granada":       1.48,   # steep hillside streets
    "malaga":        1.38,
    "toledo":        1.55,   # very compact medieval layout
    "salamanca":     1.40,
    "san sebastian": 1.38,
    "cordoba":       1.52,   # medina-style old town
    "palma":         1.38,
    "zaragoza":      1.35,
}

# Walking speed (km/h) — uniform across cities
WALKING_SPEED_KMH = 4.5

# ── Multi-Modal Cost Data ─────────────────────────────────────────────────────

# Taxi rates per city (Spain official fare tables, 2024)
TAXI_RATES = {
    "madrid":        {"base": 2.40, "per_km": 1.10, "per_min": 0.21, "min_fare": 6.70},
    "barcelona":     {"base": 2.15, "per_km": 1.18, "per_min": 0.23, "min_fare": 7.50},
    "seville":       {"base": 1.66, "per_km": 1.00, "per_min": 0.18, "min_fare": 4.90},
    "valencia":      {"base": 1.92, "per_km": 1.05, "per_min": 0.20, "min_fare": 5.50},
    "bilbao":        {"base": 2.20, "per_km": 1.08, "per_min": 0.19, "min_fare": 5.80},
    "granada":       {"base": 1.50, "per_km": 0.98, "per_min": 0.17, "min_fare": 4.50},
    "malaga":        {"base": 1.75, "per_km": 1.02, "per_min": 0.18, "min_fare": 5.00},
    "toledo":        {"base": 1.55, "per_km": 0.95, "per_min": 0.17, "min_fare": 4.30},
    "salamanca":     {"base": 1.60, "per_km": 0.97, "per_min": 0.17, "min_fare": 4.40},
    "san sebastian": {"base": 2.10, "per_km": 1.10, "per_min": 0.20, "min_fare": 5.60},
    "cordoba":       {"base": 1.52, "per_km": 0.96, "per_min": 0.17, "min_fare": 4.20},
    "palma":         {"base": 1.80, "per_km": 1.05, "per_min": 0.18, "min_fare": 5.20},
    "zaragoza":      {"base": 1.85, "per_km": 1.03, "per_min": 0.19, "min_fare": 5.30},
}

# Public transit fares + speed info per city (2024)
TRANSIT_FARES = {
    "madrid":        {"single": 1.50, "day_pass": 8.40,  "transit_types": ["metro", "bus"], "avg_speed_kmh": 28},
    "barcelona":     {"single": 2.40, "day_pass": 11.35, "transit_types": ["metro", "bus", "tram"], "avg_speed_kmh": 25},
    "seville":       {"single": 1.40, "day_pass": 5.00,  "transit_types": ["bus", "metro"], "avg_speed_kmh": 22},
    "valencia":      {"single": 1.50, "day_pass": 4.00,  "transit_types": ["metro", "bus", "tram"], "avg_speed_kmh": 24},
    "bilbao":        {"single": 1.60, "day_pass": 6.00,  "transit_types": ["metro", "bus"], "avg_speed_kmh": 26},
    "granada":       {"single": 1.40, "day_pass": 4.50,  "transit_types": ["bus"], "avg_speed_kmh": 18},
    "malaga":        {"single": 1.35, "day_pass": 4.50,  "transit_types": ["bus"], "avg_speed_kmh": 20},
    "toledo":        {"single": 1.30, "day_pass": 4.00,  "transit_types": ["bus"], "avg_speed_kmh": 16},
    "salamanca":     {"single": 1.30, "day_pass": 4.00,  "transit_types": ["bus"], "avg_speed_kmh": 17},
    "san sebastian": {"single": 1.65, "day_pass": 5.50,  "transit_types": ["bus"], "avg_speed_kmh": 20},
    "cordoba":       {"single": 1.30, "day_pass": 4.00,  "transit_types": ["bus"], "avg_speed_kmh": 17},
    "palma":         {"single": 1.50, "day_pass": 5.00,  "transit_types": ["bus"], "avg_speed_kmh": 20},
    "zaragoza":      {"single": 1.35, "day_pass": 4.60,  "transit_types": ["bus", "tram"], "avg_speed_kmh": 22},
}

# Fuel cost estimate (€/km, average petrol car in Spain 2024)
FUEL_COST_PER_KM = 0.14

# Cities with good metro network for transit recommendation
_METRO_CITIES = {"madrid", "barcelona", "bilbao", "valencia", "seville"}


def estimate_travel_time(
    origin_lat: float, origin_lon: float,
    dest_lat: float, dest_lon: float,
    city: str,
    hour: int,
    day_type: str = "weekday",
    month: int = 6,
    travel_mode: str = "driving",
    precomputed: Optional[dict] = None,
) -> dict:
    """
    Estimate travel time between two points.

    Args:
        precomputed: If provided, use these pre-fetched values directly
                     (from ORS matrix call in optimizer).

    Returns dict with:
        distance_km, duration_minutes, traffic_index,
        speed_kmh, free_flow_minutes, origin_zone, dest_zone, source
    """
    # Use pre-fetched matrix values if available (optimizer passes these in)
    if precomputed is not None:
        return precomputed

    store = get_data_store()
    city_lower = city.lower()

    # ── Walking mode: simple Haversine, no traffic ────────────────────────────
    if travel_mode == "walking":
        return _walking_estimate(origin_lat, origin_lon, dest_lat, dest_lon, city_lower, store)

    # ── Driving: try live ORS + TomTom first, fallback to Haversine ──────────
    clients = getattr(store, "_api_clients", {})
    ors = clients.get("ors")

    if ors:
        live = ors.get_driving_time(
            (origin_lat, origin_lon), (dest_lat, dest_lon)
        )
        if live:
            # Apply real-time TomTom traffic multiplier if available
            tomtom = clients.get("tomtom")
            traffic_index = _static_traffic_index(store, city_lower, origin_lat, origin_lon,
                                                   dest_lat, dest_lon, day_type, hour, month)
            if tomtom:
                mid_lat = (origin_lat + dest_lat) / 2
                mid_lon = (origin_lon + dest_lon) / 2
                flow = tomtom.get_flow_segment(mid_lat, mid_lon)
                if flow:
                    traffic_index = flow["traffic_index"]

            # Apply traffic multiplier: at index=0 → 1.0x, at index=1 → 2.5x
            traffic_mult = 1.0 + traffic_index * 1.5
            duration = round(live["duration_minutes"] * traffic_mult, 1)

            origin_zone = store.get_zone_for_coords(city, origin_lat, origin_lon)
            dest_zone = store.get_zone_for_coords(city, dest_lat, dest_lon)

            return {
                "distance_km": live["distance_km"],
                "duration_minutes": duration,
                "traffic_index": round(traffic_index, 3),
                "speed_kmh": round(live["distance_km"] / max(duration / 60, 0.01), 1),
                "free_flow_minutes": live["duration_minutes"],
                "origin_zone": origin_zone,
                "dest_zone": dest_zone,
                "source": "ors_live",
            }

    # ── Static Haversine fallback ─────────────────────────────────────────────
    return _haversine_driving_estimate(
        origin_lat, origin_lon, dest_lat, dest_lon,
        city_lower, hour, day_type, month, store
    )


def _static_traffic_index(
    store, city_lower, origin_lat, origin_lon,
    dest_lat, dest_lon, day_type, hour, month
) -> float:
    """Compute traffic index from static Excel baseline."""
    origin_zone = store.get_zone_for_coords(city_lower, origin_lat, origin_lon)
    dest_zone = store.get_zone_for_coords(city_lower, dest_lat, dest_lon)
    t_origin = store.get_traffic_index(city_lower, origin_zone, day_type, hour)
    t_dest = store.get_traffic_index(city_lower, dest_zone, day_type, hour)
    traffic_index = (t_origin + t_dest) / 2
    seasonal_mult = store.get_seasonal_multiplier(month)
    return round(min(traffic_index * seasonal_mult, 1.0), 3)


def _haversine_driving_estimate(
    origin_lat, origin_lon, dest_lat, dest_lon,
    city_lower, hour, day_type, month, store
) -> dict:
    """Haversine + static traffic model (always available, no API key needed)."""
    straight_km = haversine_km(origin_lat, origin_lon, dest_lat, dest_lon)
    detour = DETOUR_FACTORS.get(city_lower, 1.38)
    road_km = max(straight_km * detour, 0.3)

    origin_zone = store.get_zone_for_coords(city_lower, origin_lat, origin_lon)
    dest_zone = store.get_zone_for_coords(city_lower, dest_lat, dest_lon)

    t_origin = store.get_traffic_index(city_lower, origin_zone, day_type, hour)
    t_dest = store.get_traffic_index(city_lower, dest_zone, day_type, hour)
    traffic_index = (t_origin + t_dest) / 2

    seasonal_mult = store.get_seasonal_multiplier(month)
    traffic_index = min(traffic_index * seasonal_mult, 1.0)

    speeds = BASE_SPEEDS.get(city_lower, BASE_SPEEDS["madrid"])
    free_flow = speeds["free_flow"]
    congested = speeds["congested"]

    effective_speed = free_flow - (free_flow - congested) * traffic_index
    effective_speed = max(effective_speed, congested * 0.7)

    duration_hours = road_km / effective_speed
    duration_minutes = round(duration_hours * 60, 1)
    free_flow_minutes = round((road_km / free_flow) * 60, 1)

    return {
        "distance_km": round(road_km, 2),
        "duration_minutes": duration_minutes,
        "traffic_index": round(traffic_index, 3),
        "speed_kmh": round(effective_speed, 1),
        "free_flow_minutes": free_flow_minutes,
        "origin_zone": origin_zone,
        "dest_zone": dest_zone,
        "source": "static",
    }


def _walking_estimate(
    origin_lat, origin_lon, dest_lat, dest_lon, city_lower, store
) -> dict:
    """Walking time estimate (no traffic)."""
    straight_km = haversine_km(origin_lat, origin_lon, dest_lat, dest_lon)
    # Walking has a smaller detour factor (pedestrian shortcuts)
    road_km = max(straight_km * 1.20, 0.1)

    duration_minutes = round((road_km / WALKING_SPEED_KMH) * 60, 1)

    origin_zone = store.get_zone_for_coords(city_lower, origin_lat, origin_lon)
    dest_zone = store.get_zone_for_coords(city_lower, dest_lat, dest_lon)

    return {
        "distance_km": round(road_km, 2),
        "duration_minutes": duration_minutes,
        "traffic_index": 0.0,   # walking ignores traffic
        "speed_kmh": WALKING_SPEED_KMH,
        "free_flow_minutes": duration_minutes,
        "origin_zone": origin_zone,
        "dest_zone": dest_zone,
        "source": "walking_static",
    }


def estimate_travel_matrix(
    locations: list,
    city: str,
    hour: int,
    day_type: str = "weekday",
    month: int = 6,
    travel_mode: str = "driving",
) -> dict:
    """
    Compute travel time + distance matrix for a list of locations.
    Tries ORS /matrix (one API call for full NxN matrix) first,
    falls back to individual Haversine estimates.

    Args:
        locations: list of dicts with 'latitude' and 'longitude'

    Returns:
        {"time": [[minutes]], "distance": [[km]], "source": str}
    """
    store = get_data_store()
    n = len(locations)
    clients = getattr(store, "_api_clients", {})
    ors = clients.get("ors")

    # Try ORS matrix endpoint (1 API call for whole matrix)
    if ors and travel_mode == "driving":
        ors_profile = "driving-car"
        matrix = ors.get_matrix(locations, profile=ors_profile)
        if matrix:
            return {**matrix, "source": "ors_matrix"}

    if ors and travel_mode == "walking":
        matrix = ors.get_matrix(locations, profile="foot-walking")
        if matrix:
            return {**matrix, "source": "ors_matrix_walking"}

    # Fallback: compute individually
    time_matrix = [[0.0] * n for _ in range(n)]
    dist_matrix = [[0.0] * n for _ in range(n)]

    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            result = estimate_travel_time(
                locations[i]["latitude"], locations[i]["longitude"],
                locations[j]["latitude"], locations[j]["longitude"],
                city, hour, day_type, month, travel_mode,
            )
            time_matrix[i][j] = result["duration_minutes"]
            dist_matrix[i][j] = result["distance_km"]

    return {"time": time_matrix, "distance": dist_matrix, "source": "static_matrix"}


# ── Multi-Modal Transport Comparison ─────────────────────────────────────────

def estimate_all_transport_modes(
    origin_lat: float, origin_lon: float,
    dest_lat: float, dest_lon: float,
    city: str,
    hour: int,
    day_type: str = "weekday",
    month: int = 6,
    navitia_client=None,
) -> dict:
    """
    Compute time and cost for all available transport modes for a single leg.

    Returns:
        {
            "options": [...],            # list of 4 mode dicts
            "recommended_mode": str,
            "recommended_label": str,
            "recommendation_reason": str,
        }
    """
    city_l = city.lower()
    straight_km = haversine_km(origin_lat, origin_lon, dest_lat, dest_lon)
    detour = DETOUR_FACTORS.get(city_l, 1.40)
    road_km = max(straight_km * detour, 0.15)

    options = []

    # ── 1. Walking ────────────────────────────────────────────────────────────
    walk_road_km = max(straight_km * 1.20, 0.10)
    walk_min = round((walk_road_km / WALKING_SPEED_KMH) * 60, 1)
    options.append({
        "mode": "walking",
        "label": "Walk",
        "icon": "\U0001f6b6",
        "duration_minutes": walk_min,
        "cost_eur": 0.0,
        "cost_label": "Free",
        "distance_km": round(walk_road_km, 2),
        "available": True,
        "notes": "Best for short distances under 1.5 km",
    })

    # ── 2. Own Car (ORS driving or Haversine) ─────────────────────────────────
    driving = estimate_travel_time(
        origin_lat, origin_lon, dest_lat, dest_lon,
        city, hour, day_type, month, "driving",
    )
    drive_min = driving["duration_minutes"]
    drive_dist = driving["distance_km"]
    fuel_cost = round(drive_dist * FUEL_COST_PER_KM, 2)
    options.append({
        "mode": "driving",
        "label": "Own Car",
        "icon": "\U0001f697",
        "duration_minutes": round(drive_min, 1),
        "cost_eur": fuel_cost,
        "cost_label": f"~\u20ac{fuel_cost:.2f} fuel",
        "distance_km": round(drive_dist, 2),
        "traffic_index": driving.get("traffic_index", 0),
        "available": True,
        "notes": "Parking ~\u20ac2-3/hr in city centre",
    })

    # ── 3. Taxi / Cab ─────────────────────────────────────────────────────────
    rates = TAXI_RATES.get(city_l, TAXI_RATES["madrid"])
    taxi_cost_raw = rates["base"] + drive_dist * rates["per_km"] + drive_min * rates["per_min"]
    taxi_cost = max(rates["min_fare"], taxi_cost_raw)
    taxi_min = round(drive_min * 1.05, 1)  # slight overhead for pickup wait
    options.append({
        "mode": "taxi",
        "label": "Taxi / Cab",
        "icon": "\U0001f695",
        "duration_minutes": taxi_min,
        "cost_eur": round(taxi_cost, 2),
        "cost_label": f"~\u20ac{taxi_cost:.0f}\u2013{taxi_cost * 1.15:.0f}",
        "distance_km": round(drive_dist, 2),
        "available": True,
        "notes": "Uber/Bolt available in most Spain cities",
    })

    # ── 4. Public Transit ─────────────────────────────────────────────────────
    transit_info = TRANSIT_FARES.get(city_l, TRANSIT_FARES["madrid"])
    transit_types_list = transit_info["transit_types"]
    transit_label = "/".join(t.capitalize() for t in transit_types_list)
    transit_icon = "\U0001f687" if "metro" in transit_types_list else "\U0001f68c"

    transit_note = ""
    transit_min = _transit_heuristic_time(drive_min, city_l)

    if navitia_client:
        try:
            result = navitia_client.get_journey(origin_lat, origin_lon, dest_lat, dest_lon, hour)
            if result:
                transit_min = result["duration_minutes"]
                transit_note = result.get("summary", transit_label)
            else:
                transit_note = f"{transit_label} (schedule estimate)"
        except Exception:
            transit_note = f"{transit_label} (estimated)"
    else:
        transit_note = f"{transit_label} (estimated)"

    options.append({
        "mode": "transit",
        "label": transit_label,
        "icon": transit_icon,
        "duration_minutes": round(transit_min, 1),
        "cost_eur": transit_info["single"],
        "cost_label": f"\u20ac{transit_info['single']:.2f}/trip",
        "distance_km": round(road_km, 2),
        "available": True,
        "notes": transit_note,
    })

    # ── Recommendation ────────────────────────────────────────────────────────
    recommended = _recommend_transport(options, road_km, city_l)
    return {
        "options": options,
        "recommended_mode": recommended["mode"],
        "recommended_label": recommended["label"],
        "recommendation_reason": _recommendation_reason(recommended, road_km),
    }


def _transit_heuristic_time(drive_min: float, city: str) -> float:
    """Estimate transit time from driving time (waiting + transfers overhead)."""
    multiplier = 1.5 if city in _METRO_CITIES else 1.85
    return round(drive_min * multiplier + 5, 1)  # +5 min average wait


def _recommend_transport(options: list, road_km: float, city: str) -> dict:
    """Pick the recommended transport mode based on distance and city transit quality."""
    by_mode = {o["mode"]: o for o in options}

    # Very short: walking wins
    if road_km <= 1.2:
        return by_mode["walking"]

    # Good transit cities with medium distances: transit is usually best value
    if road_km <= 6.0 and city in _METRO_CITIES:
        return by_mode["transit"]

    # Longer distances or bus-only cities: compare taxi vs transit (time+cost score)
    candidates = [by_mode["transit"], by_mode["taxi"]]
    # Score: lower is better (time matters 60%, cost matters 40% — normalised)
    def score(o):
        return o["duration_minutes"] * 0.6 + o["cost_eur"] * 3.5
    return min(candidates, key=score)


def _recommendation_reason(option: dict, road_km: float) -> str:
    m = option["mode"]
    if m == "walking":
        return f"Short {road_km:.1f} km — fastest and free on foot"
    if m == "transit":
        return "Best value — public transit saves money vs taxi at this distance"
    if m == "taxi":
        return "Taxi is fastest given transit wait times for this route"
    if m == "driving":
        return "Own car is cheapest if you already have one available"
    return "Balanced option for time and cost"
