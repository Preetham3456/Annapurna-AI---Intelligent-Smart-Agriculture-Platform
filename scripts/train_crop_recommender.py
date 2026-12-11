"""Build a small, reproducible South India agronomy + yield reference model.

The APY panel contains district/crop/season outcomes, not farm-level NPK or
weather. This model therefore stores recent historical yield distributions;
it never treats crop prevalence as a suitability label. FAO EcoCrop thresholds
and documented TNAU crop-water references act as a separate screening layer.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = ROOT / "data" / "processed"
PANEL = ROOT / "data" / "processed" / "south_india_crop_yield.csv"
ECOCROP = ROOT / "data" / "raw" / "ecocrop" / "EcoCrop_DB.csv"
OUTPUT = ROOT / "data" / "models" / "south_india_crop_model.json"

# APY crop codes are preserved as source identifiers. A crop is included only
# where a reviewed scientific-name match and a water reference are available.
CROP_RULES = {
    "101": {"name": "Rice", "scientific": "oryza sativa", "water_mm": 1250, "aliases": ["rice", "paddy", "dhan"]},
    "104": {"name": "Maize", "scientific": "zea mays", "water_mm": 500, "aliases": ["maize", "corn"]},
    "1001": {"name": "Groundnut", "scientific": "arachis hypogaea", "water_mm": 510, "aliases": ["groundnut", "peanut"]},
    "105": {"name": "Ragi (finger millet)", "scientific": "eleusine coracana", "water_mm": 310, "aliases": ["ragi", "finger millet"]},
    "102": {"name": "Jowar (sorghum)", "scientific": "sorghum bicolor", "water_mm": 500, "aliases": ["jowar", "sorghum"]},
    "401": {"name": "Sugarcane", "scientific": "saccharum officinarum", "water_mm": 2200, "aliases": ["sugarcane"]},
    "1101": {"name": "Cotton", "scientific": "gossypium hirsutum", "water_mm": 600, "aliases": ["cotton", "cotton lint"]},
    "203": {"name": "Black gram (urad)", "scientific": "vigna mungo", "water_mm": 280, "aliases": ["urad", "black gram", "blackgram"]},
    "204": {"name": "Green gram (moong)", "scientific": "vigna radiata", "water_mm": 250, "aliases": ["moong", "green gram", "mung bean"]},
    "1003": {"name": "Sesame", "scientific": "sesamum indicum", "water_mm": 150, "aliases": ["sesame", "gingelly"]},
    "1007": {"name": "Sunflower", "scientific": "helianthus annuus", "water_mm": 450, "aliases": ["sunflower"]},
    "103": {"name": "Pearl millet (bajra)", "scientific": "pennisetum glaucum", "water_mm": 400, "aliases": ["bajra", "pearl millet"]},
    "1009": {"name": "Soybean", "scientific": "glycine max", "water_mm": 320, "aliases": ["soybean", "soyabean", "soya"]},
}

SOUTH_STATES = {
    "andhra pradesh", "karnataka", "kerala", "tamil nadu", "telangana"
}
ECO_FIELDS = {
    "optimal_temp_min_c": "TOPMN", "optimal_temp_max_c": "TOPMX",
    "absolute_temp_min_c": "TMIN", "absolute_temp_max_c": "TMAX",
    "optimal_rain_min_mm_year": "ROPMN", "optimal_rain_max_mm_year": "ROPMX",
    "absolute_rain_min_mm_year": "RMIN", "absolute_rain_max_mm_year": "RMAX",
    "optimal_ph_min": "PHOPMN", "optimal_ph_max": "PHOPMX",
    "absolute_ph_min": "PHMIN", "absolute_ph_max": "PHMAX",
    "fertility_optimal": "FER", "fertility_absolute": "FERR",
    "crop_cycle_min_days": "GMIN", "crop_cycle_max_days": "GMAX",
}


def _json_value(value):
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return float(value)
    return str(value)


def _distribution(frame: pd.DataFrame, keys: list[str]) -> dict:
    result = {}
    for key, group in frame.groupby(keys, dropna=False):
        if not isinstance(key, tuple):
            key = (key,)
        group_key = "|".join(str(value) for value in key)
        yields = group["yield_kg_per_ha"].astype(float)
        result[group_key] = {
            "median": round(float(yields.median()), 1),
            "q25": round(float(yields.quantile(.25)), 1),
            "q75": round(float(yields.quantile(.75)), 1),
            "observations": int(len(group)),
            "years": sorted(group["crop_year"].astype(str).unique().tolist()),
        }
    return result


def _time_split_metrics(frame: pd.DataFrame) -> dict:
    """Test on the newest 30% of years after fitting medians on the oldest 70%."""
    district_supported = state_supported = 0
    years = sorted(frame["crop_year"].unique())
    if len(years) < 4:
        raise ValueError("At least four distinct crop years are required for a chronological 70/30 evaluation.")
    year_counts = frame.groupby("crop_year").size().reindex(years).astype(int).tolist()
    target_train_rows = len(frame) * .70
    split_index = min(
        range(3, len(years)),
        key=lambda index: abs(sum(year_counts[:index]) - target_train_rows),
    )
    train_years, test_years = years[:split_index], years[split_index:]
    train = frame[frame["crop_year"].isin(train_years)]
    test = frame[frame["crop_year"].isin(test_years)]
    d_stats = train.groupby(["state_code", "district_code", "crop_code", "season"])["yield_kg_per_ha"].agg(["median", "count"])
    d_years = train.groupby(["state_code", "district_code", "crop_code", "season"])["crop_year"].nunique()
    s_stats = train.groupby(["state_code", "crop_code", "season"])["yield_kg_per_ha"].agg(["median", "count"])
    s_years = train.groupby(["state_code", "crop_code", "season"])["crop_year"].nunique()
    actual = test["yield_kg_per_ha"].to_numpy(dtype=float)
    district_preds, state_preds = [], []
    for row in test.itertuples(index=False):
        dkey = (row.state_code, row.district_code, row.crop_code, row.season)
        skey = (row.state_code, row.crop_code, row.season)
        district_preds.append(float(d_stats.loc[dkey, "median"])
                              if dkey in d_stats.index and int(d_years.loc[dkey]) >= 3 else np.nan)
        state_preds.append(float(s_stats.loc[skey, "median"])
                           if skey in s_stats.index and int(s_years.loc[skey]) >= 3 else np.nan)
    district_supported = int(np.isfinite(district_preds).sum())
    state_supported = int(np.isfinite(state_preds).sum())
    metrics = {
        "method": "chronological 70/30 row holdout at a whole crop-year boundary; district/crop/season historical median; minimum 3 training years",
        "split_basis": "latest whole agricultural-year boundary closest to a 70/30 row count; no random mixing",
        "train_years": train_years,
        "test_years": test_years,
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
    }
    for name, values, supported in (("district", district_preds, district_supported),
                                    ("state_fallback", state_preds, state_supported)):
        predicted = np.asarray(values, dtype=float)
        mask = np.isfinite(predicted)
        errors = actual[mask] - predicted[mask]
        metrics[name] = {
            "coverage_rows": int(mask.sum()),
            "coverage_percent": round(float(mask.mean() * 100), 2) if len(mask) else 0,
            "mae_kg_per_ha": round(float(np.mean(np.abs(errors))), 1) if len(errors) else None,
            "rmse_kg_per_ha": round(float(np.sqrt(np.mean(np.square(errors)))), 1) if len(errors) else None,
            "supported_test_rows": int(supported),
        }
    return metrics


def build_model() -> dict:
    if not PANEL.exists() or not ECOCROP.exists():
        raise FileNotFoundError("Fetch the DES/UPAg panel and pinned EcoCrop CSV before training.")
    panel = pd.read_csv(PANEL, low_memory=False)
    panel["crop_code"] = panel["crop_code"].astype(str).str.replace(r"\.0$", "", regex=True)
    panel["state"] = panel["state"].str.casefold().str.strip()
    panel = panel[
        panel["state"].isin(SOUTH_STATES)
        & panel["crop_code"].isin(CROP_RULES)
        & panel["yield_kg_per_ha"].gt(0)
    ].copy()
    panel["year_start"] = panel["crop_year"].str[:4].astype(int)

    eco = pd.read_csv(ECOCROP, encoding="cp1252", engine="python")
    eco["ScientificName"] = eco["ScientificName"].fillna("").str.casefold()
    profiles = {}
    for code, rule in CROP_RULES.items():
        matches = eco[eco["ScientificName"].str.contains(rule["scientific"], regex=False)]
        exact = matches[matches["ScientificName"].eq(rule["scientific"])]
        if not exact.empty:
            matches = exact
        if matches.empty:
            raise ValueError(f"No EcoCrop scientific-name row verified for {rule['name']}.")
        source = matches.iloc[0]
        profile = {**rule}
        apy_rows = panel[panel["crop_code"] == code]
        profile["apy_label"] = (str(apy_rows["crop"].mode().iloc[0]) if not apy_rows.empty else rule["name"])
        profile["observed_seasons"] = sorted(apy_rows["season"].astype(str).unique().tolist())
        for field, source_field in ECO_FIELDS.items():
            profile[field] = _json_value(source[source_field])
        profile["ecocrop_code"] = int(source["EcoPortCode"])
        profile["scientific_name"] = str(source["ScientificName"])
        profile["ecocrop_provenance"] = "FAO EcoCrop expert estimate; broad-screen only"
        profiles[code] = profile

    reference_years = sorted(panel["crop_year"].astype(str).unique())[-5:]
    reference = panel[panel["crop_year"].isin(reference_years)].copy()
    manifest_path = PROCESSED_DIR / "crop_yield_manifest.json"
    manifest = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
    apy_attribution = manifest.get(
        "source",
        "Ministry of Agriculture & Farmers Welfare, Directorate of Economics and Statistics, via India Data Portal",
    )
    if manifest.get("source_pages"):
        apy_attribution += "; dataset pages: " + ", ".join(manifest["source_pages"])
    elif manifest.get("source_page"):
        apy_attribution += f"; dataset page: {manifest['source_page']}"
    district_groups = reference.groupby(["state_code", "district_code", "crop_code", "season"])
    district = _distribution(reference, ["state_code", "district_code", "crop_code", "season"])
    state = _distribution(reference, ["state_code", "crop_code", "season"])
    national = _distribution(reference, ["crop_code", "season"])
    location_map = (reference[["state_code", "state", "district_code", "district"]]
                    .drop_duplicates().to_dict("records"))
    model = {
        "model_name": "South India Hybrid Crop Suitability and Historical Yield Ranker",
        "model_version": "apy-ecocrop-median-v1",
        "target": "historical observed district crop yield in kg/ha",
        "source_attribution": [
            apy_attribution,
            "Source data from the FAO EcoCrop database, Food and Agriculture Organization of the United Nations; CC-BY-4.0",
            "Tamil Nadu Agricultural University Agritech Portal crop water requirements; planning reference, not a state-specific guarantee",
        ],
        "training_period": [min(panel["crop_year"]), max(panel["crop_year"])],
        "reference_period": [min(reference["crop_year"]), max(reference["crop_year"])],
        "reference_years": reference_years,
        "supported_states": sorted(SOUTH_STATES),
        "supported_crop_codes": sorted(profiles.keys()),
        "crop_profiles": profiles,
        "district_yield": district,
        "state_yield": state,
        "national_yield": national,
        "locations": location_map,
        "evaluation": _time_split_metrics(panel),
        "limitations": [
            "APY outcomes are district aggregates of crops that farmers actually grew; they are not plot-level counterfactuals.",
            "The APY panel has no plot-level NPK, pH, water-source, or weather features. NPK values are stored but cannot be represented as learned yield effects.",
            "EcoCrop ranges are expert estimates with uneven provenance and known data issues; they are screening thresholds, not field validation.",
            "TNAU water requirements are planning references from Tamil Nadu and can vary by soil, variety, management, and state.",
            f"The latest APY outcome year is {max(panel['crop_year'])}; returned yield ranges summarize dated historical evidence, not a guaranteed future yield.",
        ],
    }
    return model


def main() -> int:
    try:
        model = build_model()
    except (OSError, ValueError, KeyError) as exc:
        print(f"Crop model build failed: {exc}", file=sys.stderr)
        return 1
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(model, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved {OUTPUT.relative_to(ROOT)}")
    print(json.dumps(model["evaluation"], indent=2))
    print(f"Supported crop profiles: {len(model['crop_profiles'])}; yield groups: {len(model['district_yield'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
