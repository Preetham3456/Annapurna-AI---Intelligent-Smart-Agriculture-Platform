"""Transparent agronomy screen plus South India APY yield reference ranking."""

from __future__ import annotations

import json
import math
import re
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "data" / "models" / "south_india_crop_model.json"
STATE_NAMES = {"andhra pradesh", "karnataka", "kerala", "tamil nadu", "telangana"}
KG_PER_ACRE_QUINTAL = 247.105381


class CropEvidenceUnavailable(ValueError):
    pass


def _norm(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


@lru_cache(maxsize=1)
def load_crop_model() -> dict:
    if not MODEL_PATH.exists():
        raise CropEvidenceUnavailable("The reviewed South India crop reference model is not installed.")
    try:
        model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise CropEvidenceUnavailable("The South India crop reference model could not be read.") from None
    if model.get("model_version") != "apy-ecocrop-median-v1":
        raise CropEvidenceUnavailable("The South India crop reference model has an unsupported version.")
    return model


def _region(model: dict, state: str, district: str) -> tuple[dict, str | None]:
    state_norm = _norm(state)
    state_rows = [row for row in model["locations"] if _norm(row["state"]) == state_norm]
    if not state_rows:
        candidates = sorted({row["state"] for row in model["locations"]})
        match = get_close_matches(str(state), candidates, n=1, cutoff=.88)
        state_rows = [row for row in model["locations"] if match and row["state"] == match[0]]
    if not state_rows:
        raise CropEvidenceUnavailable("Crop yield evidence is currently available only for Andhra Pradesh, Karnataka, Kerala, Tamil Nadu and Telangana.")

    state_key = state_rows[0]["state_code"]
    district_match = None
    if district:
        exact = [row for row in state_rows if _norm(row["district"]) == _norm(district)]
        if exact:
            district_match = exact[0]
        else:
            names = sorted({row["district"] for row in state_rows})
            near = get_close_matches(str(district), names, n=1, cutoff=.88)
            if near:
                district_match = next(row for row in state_rows if row["district"] == near[0])
    return {"state_code": state_key, "state": state_rows[0]["state"],
            "district_code": district_match["district_code"] if district_match else None,
            "district": district_match["district"] if district_match else None}, None


def season_for_month(month: int) -> str:
    if month in {5, 6, 7, 8, 9}:
        return "Kharif"
    if month in {10, 11, 12, 1}:
        return "Rabi"
    return "Summer"


def _yield_reference(model: dict, region: dict, crop_code: str, season: str) -> tuple[dict | None, str]:
    if region.get("district_code"):
        key = "|".join((str(region["state_code"]), str(region["district_code"]), crop_code, season))
        record = model["district_yield"].get(key)
        if record and len(record["years"]) >= 3:
            return record, "district"
    key = "|".join((str(region["state_code"]), crop_code, season))
    record = model["state_yield"].get(key)
    if record and len(record["years"]) >= 3:
        return record, "state"
    return None, ""


def _matched_user_harvest(model: dict, candidate: dict, current: dict, outcomes: list[dict], scans: list[dict]) -> list[float]:
    scan_by_id = {str(scan.get("id")): scan for scan in scans if scan.get("id") is not None}
    aliases = {_norm(x) for x in candidate["aliases"] + [candidate["name"], candidate["apy_label"]]}
    yields = []
    for row in outcomes:
        if not row.get("soil_scan_id") or _norm(row.get("crop")) not in aliases:
            continue
        scan = scan_by_id.get(str(row.get("soil_scan_id")))
        if not scan or row.get("water_source") != current.get("water_source"):
            continue
        # Do not personalize a new farm or a materially different climate with
        # an old harvest just because its crop name and soil scan happen to fit.
        try:
            old_lat, old_lon = float(scan["lat"]), float(scan["lon"])
            current_lat, current_lon = float(current["lat"]), float(current["lon"])
            harvest_lat, harvest_lon = float(row["lat"]), float(row["lon"])
            lat_mid = math.radians((old_lat + current_lat) / 2)
            distance_km = math.hypot((old_lat-current_lat)*111, (old_lon-current_lon)*111*math.cos(lat_mid))
            harvest_distance_km = math.hypot((old_lat-harvest_lat)*111, (old_lon-harvest_lon)*111*math.cos(lat_mid))
            if distance_km > 30 or harvest_distance_km > 30:
                continue
            for field, current_field, tolerance in (("temperature", "temperature", 2.0),
                                                     ("crop_season_rainfall", "rainfall", .25)):
                old_value, current_value = float(scan[field]), float(current[current_field])
                allowed = tolerance if field == "temperature" else max(abs(current_value) * tolerance, 50)
                if abs(old_value-current_value) > allowed:
                    raise ValueError
        except (KeyError, TypeError, ValueError):
            continue
        if int(row.get("planting_month") or 0) != int(current["planting_month"]):
            continue
        if int(row.get("harvest_month") or 0) != int(current["harvest_month"]):
            continue
        try:
            old = {key: float(scan[key]) for key in ("N", "P", "K", "ph")}
            new = {key: float(current[key]) for key in ("N", "P", "K", "ph")}
        except (KeyError, TypeError, ValueError):
            continue
        if scan.get("npk_units_json") != current.get("npk_units_json"):
            continue
        if abs(old["ph"] - new["ph"]) > .4:
            continue
        if any(abs(old[k] - new[k]) > max(abs(new[k]) * .2, 1.0) for k in ("N", "P", "K")):
            continue
        try:
            yields.append(float(row["yield_quintals_per_acre"]) * KG_PER_ACRE_QUINTAL)
        except (KeyError, TypeError, ValueError):
            continue
    return yields


def recommend_crops(*, state: str, district: str, inputs: dict, planting_month: int,
                    harvest_month: int, water_source: str, harvest_history=None,
                    soil_history=None) -> dict:
    model = load_crop_model()
    region, _ = _region(model, state, district)
    try:
        temperature = float(inputs["temperature"])
        rainfall = float(inputs["rainfall"])
        ph = float(inputs["ph"])
        nutrients = {key: float(inputs[key]) for key in ("N", "P", "K")}
    except (KeyError, TypeError, ValueError):
        raise CropEvidenceUnavailable("Enter measured N, P, K, pH and fetched planned-season climate values.") from None
    if (not all(math.isfinite(x) for x in [temperature, rainfall, ph, *nutrients.values()])
            or not 0 <= ph <= 14 or rainfall < 0 or not -10 <= temperature <= 55
            or any(x < 0 for x in nutrients.values())):
        raise CropEvidenceUnavailable("Soil and seasonal climate readings must be finite and within physical ranges.")
    if not 1 <= int(planting_month) <= 12 or not 1 <= int(harvest_month) <= 12:
        raise CropEvidenceUnavailable("Choose valid planting and expected harvest months.")
    if water_source not in {"rain-fed", "canal", "borewell", "tank", "other"}:
        raise CropEvidenceUnavailable("Choose the farm’s main water source.")

    input_season = season_for_month(int(planting_month))
    current = {**inputs, "planting_month": int(planting_month),
               "harvest_month": int(harvest_month), "water_source": water_source}
    crops = []
    excluded = {"temperature": 0, "soil_ph": 0, "water": 0,
                "season_or_yield_history": 0, "crop_cycle": 0}
    for code in model["supported_crop_codes"]:
        profile = model["crop_profiles"][code]
        seasons = profile.get("observed_seasons", [])
        if input_season in seasons:
            apy_season = input_season
        elif "Whole Year" in seasons and int(profile.get("crop_cycle_min_days") or 0) >= 210:
            apy_season = "Whole Year"
        else:
            excluded["season_or_yield_history"] += 1
            continue

        # FAO EcoCrop's absolute ranges are used as a cautious boundary. The
        # tighter optimal ranges qualify confidence; they do not assign scores.
        tmin, tmax = profile.get("absolute_temp_min_c"), profile.get("absolute_temp_max_c")
        if tmin is not None and temperature < float(tmin) or tmax is not None and temperature > float(tmax):
            excluded["temperature"] += 1
            continue
        phmin, phmax = profile.get("absolute_ph_min"), profile.get("absolute_ph_max")
        if phmin is not None and ph < float(phmin) or phmax is not None and ph > float(phmax):
            excluded["soil_ph"] += 1
            continue
        water_req = float(profile["water_mm"])
        water_gap = max(0.0, water_req - rainfall)
        if water_source == "rain-fed" and water_gap > 0:
            excluded["water"] += 1
            continue

        duration_months = ((int(harvest_month) - int(planting_month)) % 12) + 1
        duration_days = duration_months * 30.4375
        gmin, gmax = profile.get("crop_cycle_min_days"), profile.get("crop_cycle_max_days")
        if gmin and gmax and (duration_days + 31 < float(gmin) or duration_days - 31 > float(gmax)):
            excluded["crop_cycle"] += 1
            continue

        yield_ref, support_level = _yield_reference(model, region, code, apy_season)
        if not yield_ref:
            excluded["season_or_yield_history"] += 1
            continue
        optimal_temp = profile.get("optimal_temp_min_c") is None or profile.get("optimal_temp_max_c") is None or (
            float(profile["optimal_temp_min_c"]) <= temperature <= float(profile["optimal_temp_max_c"]))
        optimal_ph = profile.get("optimal_ph_min") is None or profile.get("optimal_ph_max") is None or (
            float(profile["optimal_ph_min"]) <= ph <= float(profile["optimal_ph_max"]))
        cautions = []
        if not optimal_temp:
            cautions.append("seasonal temperature is outside EcoCrop’s optimal range, but within its absolute range")
        if not optimal_ph:
            cautions.append("soil pH is outside EcoCrop’s optimal range, but within its absolute range")
        if water_gap > 0:
            cautions.append(f"rainfall is about {water_gap:.0f} mm below the TNAU reference water requirement; source water must cover the deficit")

        personal_yields = _matched_user_harvest(
            model, profile, current, harvest_history or [], soil_history or [])
        historical_median = float(yield_ref["median"])
        expected = historical_median
        personalization = None
        # Require two comparable, soil-linked harvests before they can change
        # the rank. Shrink the farmer signal toward public regional evidence.
        if len(personal_yields) >= 2:
            weight = min(.67, len(personal_yields) / (len(personal_yields) + 3))
            expected = (1 - weight) * historical_median + weight * float(np.median(personal_yields))
            personalization = {
                "seasons_used": len(personal_yields),
                "farmer_median_yield_kg_per_ha": round(float(np.median(personal_yields)), 1),
                "shrinkage_weight": round(weight, 2),
                "note": "Blended with your repeated, soil-linked harvest outcomes under similar saved conditions.",
            }
        elif personal_yields:
            personalization = {
                "seasons_used": len(personal_yields),
                "farmer_median_yield_kg_per_ha": round(float(np.median(personal_yields)), 1),
                "note": "Your harvest is shown as context; one season is not enough to change the ranking.",
            }

        state_key = "|".join((str(region["state_code"]), code, apy_season))
        state_ref = model["state_yield"].get(state_key)
        local_yield_index = (expected / float(state_ref["median"])) if (
            support_level == "district" and state_ref and float(state_ref["median"]) > 0
        ) else None
        crops.append({
            "crop_code": code,
            "crop": profile["apy_label"],
            "label": profile["name"],
            "expected_historical_yield_kg_per_ha": round(expected, 1),
            "historical_yield_range_kg_per_ha": [yield_ref["q25"], yield_ref["q75"]],
            "history": {"support_level": support_level, "observations": yield_ref["observations"],
                        "years": yield_ref["years"]},
            "local_yield_vs_state_index": round(local_yield_index, 3) if local_yield_index is not None else None,
            "season": apy_season,
            "environmental_fit": "within optimal ranges" if optimal_temp and optimal_ph else "within absolute ranges; review the cautions",
            "water_balance_gap_mm": round(water_gap, 1),
            "cautions": cautions,
            "farmer_history": personalization,
        })

    # Raw yield cannot rank unlike crops (e.g. sugarcane tonnes vs grain).
    # Rank district-supported crops by their own crop/season yield relative to
    # the state baseline; state-only candidates have no local advantage signal.
    crops.sort(key=lambda row: (
        row["local_yield_vs_state_index"] is not None,
        row["local_yield_vs_state_index"] if row["local_yield_vs_state_index"] is not None else 0,
        row["environmental_fit"] == "within optimal ranges",
        -row["water_balance_gap_mm"],
    ), reverse=True)
    return {
        "model": {"name": model["model_name"], "version": model["model_version"],
                  "target": model["target"]},
        "region": region,
        "season": input_season,
        "reference_period": model["reference_period"],
        "recommendations": crops[:5],
        "screened_candidate_count": len(model["crop_profiles"]),
        "eligible_count": len(crops),
        "excluded_counts": excluded,
        "inputs_used": {"seasonal_temperature_c": temperature,
                        "planned_season_rainfall_mm": rainfall,
                        "soil_ph": ph, "water_source": water_source,
                        "NPK_recorded_with_units": True},
        "nutrient_note": "NPK readings are saved with their test units and optional lab ratings. APY has no plot-level NPK/yield pairs, so NPK is not used as a learned yield effect or crop exclusion rule.",
        "method_note": "This screens crop pH, seasonal temperature, approximate crop duration, seasonal rainfall/water access, then ranks candidates by recent district or state historical yields. It is decision support, not a field-validated guarantee or profit ranking.",
        "sources": model["source_attribution"],
    }
