"""
SmartTrip AI - Travel Impact Score Calculator
Computes the stress/discomfort score for each leg and full itinerary.

Impact Score per leg =
    w_traffic × Traffic Intensity
  + w_heat    × Heat Discomfort Index
  + w_crowd   × Crowd Factor
  + w_vol     × Traffic Volatility

Transport preference determines weights:
  fastest  → driving, minimise travel time → traffic-heavy weights
  cheapest → walking, comfort matters more  → crowd/heat-heavy weights
"""

from typing import List
from engine.data_loader import get_data_store


# ── Weight Profiles by Transport Preference ───────────────

WEIGHT_PROFILES = {
    "fastest": {           # driving — minimise travel time
        "traffic":    0.55,
        "heat":       0.10,
        "crowd":      0.15,
        "volatility": 0.20,
    },
    "cheapest": {          # walking — comfort and distance matter more
        "traffic":    0.20,
        "heat":       0.25,
        "crowd":      0.30,
        "volatility": 0.25,
    },
}


# ── Scoring Functions ─────────────────────────────────────

def compute_crowd_factor(attraction: dict, arrival_hour: int) -> float:
    """
    Compute crowd factor (0-1) for an attraction at a given hour.
    Uses peak_hours data and ideal time windows.
    """
    peak_hours = attraction.get("peak_hours", [])
    ideal_start = attraction.get("ideal_time_start", 9)
    ideal_end = attraction.get("ideal_time_end", 18)

    if arrival_hour in peak_hours:
        base_crowd = 0.85
    elif ideal_start <= arrival_hour <= ideal_end:
        base_crowd = 0.40
    else:
        base_crowd = 0.15

    priority = attraction.get("priority_score", 5.0)
    popularity_factor = min(priority / 10.0, 1.0)

    crowd = base_crowd * 0.7 + popularity_factor * 0.3
    return round(min(crowd, 1.0), 3)


def compute_traffic_volatility(traffic_index: float, hour: int) -> float:
    """
    Estimate traffic volatility (unpredictability).
    Rush hours have higher volatility; off-peak is more predictable.
    """
    morning_rush = 7 <= hour <= 9
    evening_rush = 17 <= hour <= 20

    if morning_rush or evening_rush:
        base_vol = 0.6
    elif 10 <= hour <= 16:
        base_vol = 0.3
    else:
        base_vol = 0.15

    congestion_vol = traffic_index * 0.4
    return round(min(base_vol + congestion_vol, 1.0), 3)


def compute_heat_impact(
    city: str, month: int, hour: int,
    attraction: dict,
    weather: dict = None,
) -> float:
    """
    Compute heat discomfort impact considering whether attraction is heat-sensitive.
    """
    if weather is None:
        store = get_data_store()
        weather = store.get_weather(city, month, hour)
    heat_discomfort = weather["heat_discomfort"]

    is_heat_sensitive = attraction.get("heat_sensitive", False)
    category = attraction.get("category", "")

    if is_heat_sensitive or category == "outdoor":
        return heat_discomfort
    elif category == "indoor":
        return heat_discomfort * 0.2
    else:
        return heat_discomfort * 0.5


def compute_leg_impact_score(
    travel_traffic_index: float,
    heat_impact: float,
    crowd_factor: float,
    traffic_volatility: float,
    transport_preference: str = "fastest",
) -> dict:
    """
    Compute the Travel Impact Score for a single leg.
    Returns dict with component scores and total.
    """
    weights = WEIGHT_PROFILES.get(transport_preference, WEIGHT_PROFILES["fastest"])

    total = (
        weights["traffic"] * travel_traffic_index +
        weights["heat"] * heat_impact +
        weights["crowd"] * crowd_factor +
        weights["volatility"] * traffic_volatility
    )

    return {
        "total_score": round(total, 4),
        "traffic_component": round(weights["traffic"] * travel_traffic_index, 4),
        "heat_component": round(weights["heat"] * heat_impact, 4),
        "crowd_component": round(weights["crowd"] * crowd_factor, 4),
        "volatility_component": round(weights["volatility"] * traffic_volatility, 4),
        "raw_traffic": round(travel_traffic_index, 3),
        "raw_heat": round(heat_impact, 3),
        "raw_crowd": round(crowd_factor, 3),
        "raw_volatility": round(traffic_volatility, 3),
    }


def compute_itinerary_score(leg_scores: List[dict]) -> dict:
    """Aggregate leg scores into a total itinerary score."""
    if not leg_scores:
        return {"total_score": 0, "avg_score": 0, "max_score": 0, "legs": 0}

    totals = [leg["total_score"] for leg in leg_scores]

    return {
        "total_score": round(sum(totals), 4),
        "avg_score": round(sum(totals) / len(totals), 4),
        "max_score": round(max(totals), 4),
        "min_score": round(min(totals), 4),
        "legs": len(leg_scores),
        "components": {
            "traffic": round(sum(l["traffic_component"] for l in leg_scores), 4),
            "heat": round(sum(l["heat_component"] for l in leg_scores), 4),
            "crowd": round(sum(l["crowd_component"] for l in leg_scores), 4),
            "volatility": round(sum(l["volatility_component"] for l in leg_scores), 4),
        }
    }


# ── Human-Readable Label Helpers ─────────────────────────

def stress_label_from_avg(avg_score: float) -> str:
    """Convert avg_score (0-1 per leg) to a stress label."""
    pct = avg_score * 100
    if pct < 25:
        return "Low"
    if pct < 50:
        return "Moderate"
    if pct < 75:
        return "High"
    return "Intense"


def stress_summary_from_components(components: dict, transport_preference: str) -> str:
    """Return a one-sentence human summary of the dominant stress factor."""
    traffic = components.get("traffic", 0)
    heat = components.get("heat", 0)
    crowd = components.get("crowd", 0)
    volatility = components.get("volatility", 0)

    dominant = max(
        ("traffic", traffic),
        ("heat", heat),
        ("crowd", crowd),
        ("volatility", volatility),
        key=lambda x: x[1],
    )[0]

    mode_label = "driving" if transport_preference == "fastest" else "on foot"

    summaries = {
        "traffic": f"Traffic conditions are the main challenge for this {mode_label} itinerary — route timing helps minimise delays.",
        "heat": f"Heat and sun exposure are the key consideration — outdoor visits are front-loaded in the cooler morning hours.",
        "crowd": f"Crowd levels are the primary factor — attractions are ordered to avoid peak visitor windows.",
        "volatility": f"Unpredictable traffic patterns are the main risk — the route avoids rush-hour travel segments.",
    }
    return summaries[dominant]


def crowd_level_label(raw_crowd: float) -> str:
    if raw_crowd < 0.35:
        return "Low"
    if raw_crowd < 0.65:
        return "Moderate"
    return "High"


def comfort_level_label(raw_heat: float) -> str:
    if raw_heat < 0.2:
        return "Comfortable"
    if raw_heat < 0.45:
        return "Warm"
    if raw_heat < 0.7:
        return "Hot"
    return "Very Hot"


def traffic_burden_label(raw_traffic: float) -> str:
    if raw_traffic < 0.35:
        return "Light"
    if raw_traffic < 0.65:
        return "Moderate"
    return "Heavy"


def per_stop_note(crowd_level: str, traffic_burden: str, comfort_level: str, visit_hour: int) -> str:
    """Generate a short, human-friendly note for a single stop."""
    time_label = "morning" if visit_hour < 12 else ("afternoon" if visit_hour < 17 else "evening")

    parts = []

    if crowd_level == "Low":
        parts.append(f"Good {time_label} slot — crowds are low")
    elif crowd_level == "High":
        parts.append(f"Peak crowds expected at this hour")
    else:
        parts.append(f"Moderate crowd levels expected")

    if traffic_burden == "Heavy":
        parts.append("heavy traffic en route")
    elif traffic_burden == "Light":
        parts.append("light traffic en route")

    if comfort_level in ("Hot", "Very Hot"):
        parts.append(f"{comfort_level.lower()} conditions — stay hydrated")

    return ". ".join(parts).capitalize() + "."
