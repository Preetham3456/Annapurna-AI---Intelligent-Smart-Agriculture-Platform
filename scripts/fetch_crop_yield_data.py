"""Fetch and clean government APY records for South India crop research.

Source: DES/UPAg district-wise crop area, production and yield records, mirrored
as a public CSV by India Data Portal (ODC-By). No API key is required. The
original CSV is archived locally, and every exclusion/unit conversion is
summarized in a manifest beside the cleaned panel.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw" / "crop_production"
PROCESSED_DIR = ROOT / "data" / "processed"
PACKAGE_ID = "f2bbc28c-6c7c-462b-9064-ea4c4213d466"
RESOURCE_ID = "f980409d-49a2-42ae-9eb0-182365005c04"
PACKAGE_URL = f"https://ckandev.indiadataportal.com/api/3/action/package_show?id={PACKAGE_ID}"
DATASET_PAGE = "https://indiadataportal.com/p/area-production-yield-apy/r/moafw-area_production_yield-dt-sn-qzf"
DATA_SOURCE_PAGE = "https://data.desagri.gov.in/website/crops-apy-report-web"
LICENSE = "Open Data Commons Attribution License (ODC-By)"
SOUTH_INDIAN_STATES = {
    "andhra pradesh", "karnataka", "kerala", "tamil nadu", "telangana",
}
TOTAL_SEASONS = {"total", "all seasons", "all season", "annual total"}


def _name(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, (int, float)) and float(value).is_integer():
        return str(int(value))
    return re.sub(r"\s+", " ", str(value)).strip()


def _key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _name(value).casefold()).strip("_")


def _pick(frame: pd.DataFrame, *aliases: str, required: bool = False) -> pd.Series:
    columns = {_key(column): column for column in frame.columns}
    for alias in aliases:
        original = columns.get(_key(alias))
        if original is not None:
            return frame[original]
    if required:
        raise ValueError(f"Source CSV is missing a required column ({' / '.join(aliases)}).")
    return pd.Series([None] * len(frame), index=frame.index)


def clean_frame(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Clean APY observations and derive comparable yield only from known units."""
    n = len(raw)
    rows = pd.DataFrame(index=raw.index)
    rows["state"] = _pick(raw, "state_name", "state").map(_name)
    rows["state_code"] = _pick(raw, "state_code").map(_name)
    rows["district"] = _pick(raw, "district_name", "district").map(_name)
    rows["district_code"] = _pick(raw, "district_code").map(_name)
    rows["crop_year"] = _pick(raw, "year", "crop_year").map(_name)
    rows["crop"] = _pick(raw, "crop_name", "crop").map(_name)
    rows["crop_code"] = _pick(raw, "crop_code").map(_name)
    rows["crop_type"] = _pick(raw, "crop_type").map(_name)
    rows["season"] = _pick(raw, "season").map(_name)
    rows["area_unit"] = _pick(raw, "area_unit").map(_name)
    rows["production_unit"] = _pick(raw, "production_unit").map(_name)
    rows["source_yield_unit"] = _pick(raw, "yield_unit").map(_name)
    rows["area_ha"] = pd.to_numeric(_pick(raw, "area"), errors="coerce")
    rows["source_production"] = pd.to_numeric(_pick(raw, "production"), errors="coerce")
    rows["source_yield"] = pd.to_numeric(_pick(raw, "yield"), errors="coerce")

    stats = {
        "source_rows": n,
        "excluded_outside_south_india": 0,
        "excluded_aggregate_season": 0,
        "excluded_invalid_or_missing": 0,
        "excluded_unsupported_units": 0,
        "excluded_conflicting_duplicate_keys": 0,
    }

    in_scope = rows["state"].str.casefold().isin(SOUTH_INDIAN_STATES)
    stats["excluded_outside_south_india"] = int((~in_scope).sum())
    rows = rows.loc[in_scope].copy()

    is_total_season = rows["season"].str.casefold().isin(TOTAL_SEASONS)
    stats["excluded_aggregate_season"] = int(is_total_season.sum())
    rows = rows.loc[~is_total_season].copy()

    # APY yield is derived in kg/ha from the source's explicit measurement
    # units. Tonnes and documented bale units are converted; nut counts and any
    # other unknown production units are not mixed into a mass-yield ranking.
    area_unit = rows["area_unit"].str.casefold().str.replace(r"[^a-z]", "", regex=True)
    production_unit = rows["production_unit"].str.casefold().str.replace(r"[^a-z]", "", regex=True)
    crop_key = rows["crop"].str.casefold().str.replace(r"[^a-z0-9]", "", regex=True)
    area_is_ha = area_unit.isin({"hectare", "hectares", "ha"})
    prod_factor = pd.Series(float("nan"), index=rows.index)
    prod_factor.loc[production_unit.isin({"tonne", "tonnes", "metrictonne", "metrictonnes"})] = 1000.0
    bale_rows = production_unit.isin({"bale", "bales"})
    prod_factor.loc[bale_rows & crop_key.isin({"cottonlint"})] = 170.0
    prod_factor.loc[bale_rows & crop_key.isin({"jute", "mesta"})] = 180.0
    supported_unit = area_is_ha & prod_factor.notna()

    required_text = rows[["state", "district", "crop_year", "crop", "crop_code", "season"]].ne("").all(axis=1)
    # A positive declared area paired with zero production is usually a missing
    # or incomplete APY report, not a measured zero-yield harvest.
    numeric_valid = rows["area_ha"].gt(0) & rows["source_production"].gt(0)
    invalid = ~(required_text & numeric_valid)
    stats["excluded_invalid_or_missing"] = int(invalid.sum())
    stats["excluded_unsupported_units"] = int((~supported_unit & ~invalid).sum())
    keep = ~invalid & supported_unit
    rows = rows.loc[keep].copy()
    prod_factor = prod_factor.loc[keep]
    rows["production_unit"] = rows["production_unit"].astype(str)
    rows["production_kg"] = rows["source_production"] * prod_factor
    rows["yield_kg_per_ha"] = rows["production_kg"] / rows["area_ha"]
    rows["source_yield_kg_per_ha"] = rows["source_yield"] * 1000.0

    plausible = rows["yield_kg_per_ha"].between(0, 250_000, inclusive="both")
    stats["excluded_invalid_or_missing"] += int((~plausible).sum())
    rows = rows.loc[plausible].copy()

    key_cols = ["state_code", "district_code", "crop_year", "crop_code", "season"]
    duplicate_mask = rows.duplicated(key_cols, keep=False)
    if duplicate_mask.any():
        stats["excluded_conflicting_duplicate_keys"] = int(duplicate_mask.sum())
        # Remove every duplicate-key member instead of silently averaging
        # ambiguous source rows.
        rows = rows.loc[~duplicate_mask].copy()

    output_cols = [
        "state", "state_code", "district", "district_code", "crop_year",
        "crop", "crop_code", "crop_type", "season", "area_ha",
        "source_production", "production_unit", "yield_kg_per_ha",
        "source_yield_kg_per_ha",
    ]
    panel = rows[output_cols].sort_values(key_cols).reset_index(drop=True)
    stats["clean_rows"] = len(panel)
    return panel, stats


def fetch_source_url(session: requests.Session | None = None) -> str:
    client = session or requests.Session()
    try:
        response = client.get(PACKAGE_URL, timeout=30)
        if response.status_code >= 400:
            raise RuntimeError(f"Public APY metadata returned HTTP {response.status_code}.")
        payload = response.json()
    except requests.RequestException:
        raise RuntimeError("Could not reach the public APY dataset catalogue; check network access and retry.") from None
    except ValueError:
        raise RuntimeError("The public APY dataset catalogue returned invalid JSON.") from None
    if not payload.get("success") or not isinstance(payload.get("result", {}).get("resources"), list):
        raise RuntimeError("The public APY catalogue response did not contain dataset resources.")
    match = next((r for r in payload["result"]["resources"] if r.get("id") == RESOURCE_ID), None)
    if not match or not str(match.get("url", "")).startswith("https://"):
        raise RuntimeError("The district APY CSV resource is unavailable in the public catalogue.")
    return match["url"]


def download_raw_csv(url: str, target: Path, session: requests.Session | None = None) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    client = session or requests.Session()
    try:
        response = client.get(url, stream=True, timeout=(20, 180))
        if response.status_code >= 400:
            raise RuntimeError(f"The public APY CSV returned HTTP {response.status_code}.")
        with target.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    handle.write(chunk)
                    digest.update(chunk)
    except requests.RequestException:
        target.unlink(missing_ok=True)
        raise RuntimeError("The APY CSV download failed; check network access and retry.") from None
    except Exception:
        target.unlink(missing_ok=True)
        raise
    if target.stat().st_size < 100_000:
        target.unlink(missing_ok=True)
        raise RuntimeError("The APY CSV download was unexpectedly small; refusing to clean it as a dataset.")
    return digest.hexdigest()


def prepare_dataset(raw_path: Path, download_url: str, sha256: str) -> tuple[Path, Path]:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    panel, cleaning = clean_frame(pd.read_csv(raw_path, low_memory=False))
    if panel.empty:
        raise RuntimeError("No valid South India district/season yield records remained after cleaning.")
    panel_path = PROCESSED_DIR / "south_india_crop_yield.csv"
    panel.to_csv(panel_path, index=False)
    years = panel["crop_year"].astype(str).tolist()
    manifest = {
        "source": "Directorate of Economics & Statistics / UPAg; public CSV mirrored by India Data Portal",
        "source_page": DATA_SOURCE_PAGE,
        "catalog_page": DATASET_PAGE,
        "package_id": PACKAGE_ID,
        "resource_id": RESOURCE_ID,
        "download_url": download_url,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "raw_file": str(raw_path.relative_to(ROOT)).replace("\\", "/"),
        "raw_sha256": sha256,
        "license": LICENSE,
        "cleaning_counts": cleaning,
        "south_indian_states": sorted(SOUTH_INDIAN_STATES),
        "year_range": [min(years), max(years)],
        "district_count": int(panel[["state_code", "district_code"]].drop_duplicates().shape[0]),
        "crop_count": int(panel[["crop_code", "crop"]].drop_duplicates().shape[0]),
        "season_count": int(panel["season"].nunique()),
        "yield_target": "kg/ha derived from source production and area using explicit units",
        "note": "Regional observed-yield history; this dataset has no plot soil NPK/pH or weather features.",
    }
    manifest_path = PROCESSED_DIR / "crop_yield_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return panel_path, manifest_path


def main() -> int:
    raw_path = RAW_DIR / "des_upag_district_apy.csv"
    try:
        url = fetch_source_url()
        print("Fetching public DES/UPAg APY CSV (no API key required)...")
        sha256 = download_raw_csv(url, raw_path)
        panel_path, manifest_path = prepare_dataset(raw_path, url, sha256)
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        print(f"APY data preparation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Saved cleaned yield panel: {panel_path.relative_to(ROOT)}")
    print(f"Saved source manifest: {manifest_path.relative_to(ROOT)}")
    print(f"Archived raw CSV: {raw_path.relative_to(ROOT)} ({raw_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
