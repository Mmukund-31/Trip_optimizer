"""
SmartTrip AI - Optimization Engine
The core computational component that simulates all route permutations
and selects the itinerary with the lowest Travel Impact Score.

Architecture:
    Step 1: Pre-fetch ORS travel matrix (1 API call for full NxN)
    Step 2: Generate all permutations of N attractions (N! for 3-5 = 6-120)
    Step 3: For each permutation, simulate the full timeline using pre-fetched matrix
    Step 4: Compute Travel Impact Score for each
    Step 5: Select the route with the lowest total score
"""

import itertools
import time as time_module
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from engine.data_loader import get_data_store
from engine.travel_estimator import estimate_travel_time, estimate_travel_matrix, estimate_all_transport_modes
from engine.impact_score import (
    compute_crowd_factor,
    compute_traffic_volatility,
    compute_heat_impact,
    compute_leg_impact_score,
    compute_itinerary_score,
    stress_label_from_avg,
    stress_summary_from_components,
    crowd_level_label,
    comfort_level_label,
    traffic_burden_label,
    per_stop_note,
)

# City center coordinates used for a single weather fetch per optimisation run.
CITY_WEATHER_COORDS = {
    "madrid":        (40.4168, -3.7038),
    "barcelona":     (41.3851,  2.1734),
    "seville":       (37.3891, -5.9845),
    "valencia":      (39.4699, -0.3763),
    "bilbao":        (43.2630, -2.9350),
    "granada":       (37.1773, -3.5986),
    "malaga":        (36.7213, -4.4213),
    "toledo":        (39.8567, -4.0244),
    "salamanca":     (40.9701, -5.6635),
    "san sebastian": (43.3183, -1.9812),
    "cordoba":       (37.8882, -4.7794),
    "palma":         (39.5696,  2.6502),
    "zaragoza":      (41.6488, -0.8891),
}


# ── Data Classes ─────────────────────────────────────────

class TimeSlot:
    """Represents a time window in the itinerary."""

    def __init__(self, start: datetime, end: datetime):
        self.start = start
        self.end = end

    @property
    def duration_minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60

    def __repr__(self):
        return f"{self.start.strftime('%H:%M')}-{self.end.strftime('%H:%M')}"


class ItineraryLeg:
    """Represents one segment: travel + visit at destination."""

    def __init__(self):
        self.attraction_id: str = ""
        self.attraction_name: str = ""
        self.travel_from: str = ""
        self.travel_start: datetime = None
        self.travel_end: datetime = None
        self.travel_duration_min: float = 0
        self.travel_distance_km: float = 0
        self.visit_start: datetime = None
        self.visit_end: datetime = None
        self.visit_duration_min: float = 0
        self.impact_score: dict = {}
        self.travel_details: dict = {}
        self.transport_options: dict = {}  # multi-modal comparison for this leg
        # Store origin coords for transport options computation
        self.origin_lat: float = 0
        self.origin_lon: float = 0
        self.dest_lat: float = 0
        self.dest_lon: float = 0

    def to_dict(self) -> dict:
        raw_crowd = self.impact_score.get("raw_crowd", 0)
        raw_heat = self.impact_score.get("raw_heat", 0)
        raw_traffic = self.impact_score.get("raw_traffic", 0)
        visit_hour = self.visit_start.hour if self.visit_start else 9

        cl = crowd_level_label(raw_crowd)
        comfort = comfort_level_label(raw_heat)
        tb = traffic_burden_label(raw_traffic)

        return {
            "attraction_id": self.attraction_id,
            "attraction_name": self.attraction_name,
            "travel_from": self.travel_from,
            "departure_time": self.travel_start.strftime("%H:%M") if self.travel_start else None,
            "arrival_time": self.travel_end.strftime("%H:%M") if self.travel_end else None,
            "travel_duration_min": round(self.travel_duration_min, 1),
            "travel_distance_km": round(self.travel_distance_km, 2),
            "visit_start": self.visit_start.strftime("%H:%M") if self.visit_start else None,
            "visit_end": self.visit_end.strftime("%H:%M") if self.visit_end else None,
            "visit_duration_min": round(self.visit_duration_min),
            "impact_score": self.impact_score,
            # Per-stop human guidance
            "crowd_level": cl,
            "comfort_level": comfort,
            "traffic_burden": tb,
            "note": per_stop_note(cl, tb, comfort, visit_hour),
            # Multi-modal transport comparison
            "transport_options": self.transport_options,
        }


class OptimizationResult:
    """Complete result from the optimizer."""

    def __init__(self):
        self.ordered_route: List[dict] = []
        self.timeline: List[dict] = []
        self.total_travel_time: float = 0
        self.total_visit_time: float = 0
        self.total_impact_score: float = 0
        self.impact_breakdown: dict = {}
        self.itinerary_start: str = ""
        self.itinerary_end: str = ""
        self.permutations_evaluated: int = 0
        self.computation_time_ms: float = 0
        self.explanation: str = ""
        self.data_sources: dict = {}
        self.all_scores: List[dict] = []
        # Enriched output
        self.stress_score: float = 0
        self.stress_label: str = ""
        self.stress_summary: str = ""
        self.why_this_route: List[str] = []
        self.trip_summary: dict = {}
        self.overall_transport_recommendation: dict = {}

    def to_dict(self) -> dict:
        return {
            "ordered_route": self.ordered_route,
            "timeline": self.timeline,
            "total_travel_time_min": round(self.total_travel_time, 1),
            "total_visit_time_min": round(self.total_visit_time, 1),
            "total_duration_min": round(self.total_travel_time + self.total_visit_time, 1),
            "total_impact_score": round(self.total_impact_score, 4),
            "impact_breakdown": self.impact_breakdown,
            "itinerary_start": self.itinerary_start,
            "itinerary_end": self.itinerary_end,
            "permutations_evaluated": self.permutations_evaluated,
            "computation_time_ms": round(self.computation_time_ms, 1),
            "explanation": self.explanation,
            "data_sources": self.data_sources,
            # Enriched output
            "stress_score": self.stress_score,
            "stress_label": self.stress_label,
            "stress_summary": self.stress_summary,
            "why_this_route": self.why_this_route,
            "trip_summary": self.trip_summary,
            "overall_transport_recommendation": self.overall_transport_recommendation,
        }


# ── Timeline Simulator ───────────────────────────────────

def simulate_timeline(
    start_lat: float,
    start_lon: float,
    attraction_ids: List[str],
    city: str,
    date: datetime,
    start_hour: int = 9,
    precomputed_matrix: Optional[dict] = None,
    location_index_map: Optional[dict] = None,
) -> Tuple[List[ItineraryLeg], dict]:
    """
    Simulate a complete itinerary timeline for a given attraction ordering.

    Always uses driving mode for path quality; per-leg multi-modal options computed post-optimization.

    Args:
        precomputed_matrix: NxN travel time/distance matrix (from estimate_travel_matrix).
        location_index_map: Dict mapping attraction_id → index in precomputed_matrix.
    """
    travel_mode = "driving"

    store = get_data_store()
    month = date.month
    day_name = date.strftime("%A")
    day_type = "weekend" if date.weekday() >= 5 else "weekday"
    date_str = date.strftime("%Y-%m-%d")

    current_time = date.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    current_lat = start_lat
    current_lon = start_lon
    current_name = "Start Location"
    current_id = "__start__"

    legs: List[ItineraryLeg] = []
    leg_scores: List[dict] = []

    for attr_id in attraction_ids:
        attr = store.get_attraction(attr_id)
        if not attr:
            continue

        leg = ItineraryLeg()
        leg.attraction_id = attr_id
        leg.attraction_name = attr["name"]
        leg.travel_from = current_name

        # ── Travel Phase ──
        current_hour = current_time.hour

        if (precomputed_matrix is not None and
                location_index_map is not None and
                current_id in location_index_map and
                attr_id in location_index_map):
            i = location_index_map[current_id]
            j = location_index_map[attr_id]
            travel_minutes = precomputed_matrix["time"][i][j]
            travel_distance = precomputed_matrix["distance"][i][j]
            traffic_index = 0.3
            origin_zone = store.get_zone_for_coords(city, current_lat, current_lon)
            dest_zone = store.get_zone_for_coords(city, attr["latitude"], attr["longitude"])
            travel = {
                "duration_minutes": travel_minutes,
                "distance_km": travel_distance,
                "traffic_index": traffic_index,
                "origin_zone": origin_zone,
                "dest_zone": dest_zone,
                "source": precomputed_matrix.get("source", "matrix"),
            }
        else:
            travel = estimate_travel_time(
                current_lat, current_lon,
                attr["latitude"], attr["longitude"],
                city, current_hour, day_type, month, travel_mode,
            )

        leg.travel_start = current_time
        travel_minutes = travel["duration_minutes"]
        leg.travel_duration_min = travel_minutes
        leg.travel_distance_km = travel["distance_km"]
        leg.travel_end = current_time + timedelta(minutes=travel_minutes)
        leg.travel_details = travel
        # Store coords for transport options computation (post-optimization)
        leg.origin_lat = current_lat
        leg.origin_lon = current_lon
        leg.dest_lat = attr["latitude"]
        leg.dest_lon = attr["longitude"]

        # ── Visit Phase ──
        leg.visit_start = leg.travel_end
        visit_duration = attr.get("average_visit_duration", 60)
        leg.visit_duration_min = visit_duration
        leg.visit_end = leg.visit_start + timedelta(minutes=visit_duration)

        # ── Impact Score ──
        arrival_hour = leg.visit_start.hour
        traffic_index = travel["traffic_index"]

        city_center = CITY_WEATHER_COORDS.get(city.lower())
        w_lat = city_center[0] if city_center else current_lat
        w_lon = city_center[1] if city_center else current_lon
        weather = store.get_weather(city, month, arrival_hour, date_str, w_lat, w_lon)

        heat_impact = compute_heat_impact(city, month, arrival_hour, attr, weather)
        crowd_factor = compute_crowd_factor(attr, arrival_hour)
        traffic_vol = compute_traffic_volatility(traffic_index, current_hour)

        event_mult = store.get_event_congestion_multiplier(
            city, travel.get("dest_zone", "Central"), day_name
        )
        if event_mult > 1.0:
            traffic_index = min(traffic_index * event_mult, 1.0)
            traffic_vol = min(traffic_vol * 1.2, 1.0)

        score = compute_leg_impact_score(
            traffic_index, heat_impact, crowd_factor, traffic_vol,
            "fastest"
        )
        leg.impact_score = score
        leg_scores.append(score)

        # ── Advance state ──
        current_time = leg.visit_end
        current_lat = attr["latitude"]
        current_lon = attr["longitude"]
        current_name = attr["name"]
        current_id = attr_id
        legs.append(leg)

    itinerary_score = compute_itinerary_score(leg_scores)
    return legs, itinerary_score


# ── Permutation Optimizer ─────────────────────────────────

def optimize_itinerary(
    start_lat: float,
    start_lon: float,
    attraction_ids: List[str],
    city: str,
    date: datetime,
    start_hour: int = 9,
    start_location_label: str = "",
) -> "OptimizationResult":
    """
    Main optimization function.
    Pre-fetches ORS travel matrix, then evaluates all permutations.
    After finding the best route, enriches each leg with multi-modal transport options.

    Args:
        start_lat, start_lon: Starting location (user's hotel/address)
        attraction_ids: List of attraction IDs to visit (3-7)
        city: City name
        date: Date of visit
        start_hour: Start time (hour, default 9)
        start_location_label: Human-readable label for the starting point
    """
    travel_mode = "driving"  # Always optimise with driving for best path quality

    t_start = time_module.perf_counter()
    store = get_data_store()

    # Validate attractions
    valid_ids = []
    for aid in attraction_ids:
        attr = store.get_attraction(aid)
        if attr:
            valid_ids.append(aid)
        else:
            print(f"  ⚠ Attraction ID not found: {aid}")

    n = len(valid_ids)
    if n == 0:
        result = OptimizationResult()
        result.explanation = "No valid attractions provided."
        return result

    if n > 7:
        print(f"  ⚠ {n} attractions = {_factorial(n)} permutations. Limiting to 7.")
        valid_ids = valid_ids[:7]
        n = 7

    # ── Pre-fetch travel matrix ───────────────────────────
    day_type = "weekend" if date.weekday() >= 5 else "weekday"
    month = date.month

    all_locations = [{"latitude": start_lat, "longitude": start_lon, "_id": "__start__"}]
    for aid in valid_ids:
        attr = store.get_attraction(aid)
        all_locations.append({
            "latitude": attr["latitude"],
            "longitude": attr["longitude"],
            "_id": aid,
        })

    matrix_result = estimate_travel_matrix(
        all_locations, city, start_hour, day_type, month, travel_mode
    )
    location_index_map = {loc["_id"]: i for i, loc in enumerate(all_locations)}
    data_sources = {"routing": matrix_result.get("source", "static")}

    # Pre-warm weather cache
    date_str = date.strftime("%Y-%m-%d")
    _city_center = CITY_WEATHER_COORDS.get(city.lower(), (start_lat, start_lon))
    store.get_weather(city, month, start_hour, date_str, _city_center[0], _city_center[1])

    # ── Evaluate all permutations ─────────────────────────
    all_perms = list(itertools.permutations(valid_ids))
    num_perms = len(all_perms)

    best_score = float("inf")
    best_legs = None
    best_itinerary_score = None
    all_scores = []

    for perm in all_perms:
        legs, itin_score = simulate_timeline(
            start_lat, start_lon,
            list(perm), city, date, start_hour,
            precomputed_matrix=matrix_result,
            location_index_map=location_index_map,
        )
        total = itin_score["total_score"]
        all_scores.append({
            "permutation": [store.get_attraction(a)["name"] for a in perm],
            "total_score": total,
            "avg_score": itin_score["avg_score"],
        })

        if total < best_score:
            best_score = total
            best_legs = legs
            best_itinerary_score = itin_score

    t_end = time_module.perf_counter()

    # Determine weather source
    city_center = CITY_WEATHER_COORDS.get(city.lower(), (start_lat, start_lon))
    sample_weather = store.get_weather(city, month, start_hour, date_str,
                                       city_center[0], city_center[1])
    data_sources["weather"] = sample_weather.get("source", "static")

    # Build result
    result = OptimizationResult()
    result.permutations_evaluated = num_perms
    result.computation_time_ms = (t_end - t_start) * 1000
    result.data_sources = data_sources

    if best_legs:
        result.ordered_route = [
            {
                "order": i + 1,
                "attraction_id": leg.attraction_id,
                "name": leg.attraction_name,
            }
            for i, leg in enumerate(best_legs)
        ]
        result.timeline = [leg.to_dict() for leg in best_legs]
        result.total_travel_time = sum(leg.travel_duration_min for leg in best_legs)
        result.total_visit_time = sum(leg.visit_duration_min for leg in best_legs)
        result.total_impact_score = best_itinerary_score["total_score"]
        result.impact_breakdown = best_itinerary_score

        all_scores.sort(key=lambda x: x["total_score"])
        result.all_scores = all_scores

        result.itinerary_start = best_legs[0].travel_start.strftime("%H:%M")
        result.itinerary_end = best_legs[-1].visit_end.strftime("%H:%M")

        # ── Enriched output ────────────────────────────────
        avg = best_itinerary_score["avg_score"]
        result.stress_score = round(avg * 100, 1)
        result.stress_label = stress_label_from_avg(avg)
        result.stress_summary = stress_summary_from_components(
            best_itinerary_score["components"], "fastest"
        )
        result.why_this_route = _generate_why_bullets(
            best_legs, best_itinerary_score, all_scores, city, date
        )

        # ── Compute multi-modal transport options for each leg ──
        from engine.travel_estimator import estimate_all_transport_modes
        navitia = store._api_clients.get("navitia")
        for leg in best_legs:
            if leg.origin_lat and leg.dest_lat:
                leg.transport_options = estimate_all_transport_modes(
                    leg.origin_lat, leg.origin_lon,
                    leg.dest_lat, leg.dest_lon,
                    city, leg.travel_start.hour, day_type, month,
                    navitia_client=navitia,
                )

        result.overall_transport_recommendation = _overall_transport_recommendation(best_legs)

        # Rebuild timeline after transport options are set
        result.timeline = [leg.to_dict() for leg in best_legs]

        total_trip = result.total_travel_time + result.total_visit_time
        result.trip_summary = {
            "city": city.capitalize(),
            "start_point": start_location_label or f"{start_lat:.4f}, {start_lon:.4f}",
            "num_stops": len(best_legs),
            "total_trip_time_min": round(total_trip, 1),
            "total_travel_time_min": round(result.total_travel_time, 1),
            "total_visit_time_min": round(result.total_visit_time, 1),
            "route_stress_label": result.stress_label,
            "transport": result.overall_transport_recommendation.get("recommended_mode", "mixed"),
        }

        # Backward-compat explanation string
        result.explanation = "\n".join(f"• {b}" for b in result.why_this_route)

    return result


def _generate_why_bullets(
    legs: List[ItineraryLeg],
    score: dict,
    all_scores: list,
    city: str,
    date: datetime,
) -> List[str]:
    """Generate a list of human-readable bullets explaining the optimised route."""
    store = get_data_store()
    n = len(legs)
    total_perms = len(all_scores)
    bullets = []

    # 1. Improvement vs worst permutation
    if total_perms > 1:
        best_total = all_scores[0]["total_score"]
        worst_total = all_scores[-1]["total_score"]
        improvement = ((worst_total - best_total) / worst_total * 100) if worst_total > 0 else 0
        if improvement >= 5:
            bullets.append(
                f"Evaluated {total_perms} possible orderings — "
                f"this route reduces trip stress by {improvement:.0f}% vs the worst option"
            )
        else:
            bullets.append(f"Evaluated {total_perms} possible orderings — all routes are similar in stress")

    # 2. Heat / outdoor timing
    weather = store.get_weather(city, date.month, 14)
    if weather["heat_discomfort"] >= 0.4:
        outdoor_legs = [l for l in legs if store.get_attraction(
            l.attraction_id).get("category") in ("outdoor", "landmark")]
        if outdoor_legs:
            earliest_outdoor = min(l.visit_start.hour for l in outdoor_legs)
            if earliest_outdoor < 12:
                bullets.append(
                    f"Outdoor visits scheduled in the morning to avoid afternoon heat "
                    f"({weather['temperature']:.0f}°C expected at 2 PM)"
                )
            else:
                bullets.append("Indoor venues prioritised during the hottest part of the day")

    # 3. Crowd avoidance
    avoided = []
    for leg in legs:
        attr = store.get_attraction(leg.attraction_id)
        peak_hours = attr.get("peak_hours", [])
        if peak_hours and leg.visit_start.hour not in peak_hours:
            avoided.append(leg.attraction_name)
    if avoided:
        names = ", ".join(avoided[:2])
        bullets.append(f"Avoids peak crowd windows at {names}")

    # 4. Rush-hour travel avoidance
    rush_legs = [l for l in legs if 7 <= l.travel_start.hour <= 9 or 17 <= l.travel_start.hour <= 20]
    non_rush = n - len(rush_legs)
    if non_rush > 0:
        bullets.append(f"{non_rush} of {n} travel segments avoid rush-hour traffic")

    # 5. Geographic compactness / backtracking
    total_dist = sum(l.travel_distance_km for l in legs)
    if total_dist > 0:
        bullets.append(
            f"Total travel distance: {total_dist:.1f} km — "
            f"route minimises backtracking between stops"
        )

    # 6. Transport mode note
    bullets.append("Route optimised for fastest path quality — per-stop transport options shown below")

    return bullets


def _overall_transport_recommendation(legs: List["ItineraryLeg"]) -> dict:
    """Determine the single best transport mode for the whole trip based on per-leg recommendations."""
    mode_counts: dict = {}
    for leg in legs:
        opts = leg.transport_options
        if not opts:
            continue
        mode = opts.get("recommended_mode", "driving")
        mode_counts[mode] = mode_counts.get(mode, 0) + 1

    if not mode_counts:
        return {"recommended_mode": "driving", "recommended_label": "Own Car",
                "recommendation_reason": "Default — no leg data available"}

    top_mode = max(mode_counts, key=lambda m: mode_counts[m])
    # Pull label/reason from the first leg that matches
    for leg in legs:
        if leg.transport_options.get("recommended_mode") == top_mode:
            return {
                "recommended_mode": top_mode,
                "recommended_label": leg.transport_options.get("recommended_label", top_mode),
                "recommendation_reason": leg.transport_options.get("recommendation_reason", ""),
                "mode_counts": mode_counts,
            }
    return {"recommended_mode": top_mode, "mode_counts": mode_counts}


def _factorial(n: int) -> int:
    if n <= 1:
        return 1
    return n * _factorial(n - 1)
