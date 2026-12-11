"""
digital_twin.py — AI Farmer Digital Twin
=========================================
Builds a compact, token-efficient "twin context" string from a farmer's
stored history that gets injected into Rukmini's system prompt.

The twin knows:
  • soil averages across all scans
  • rainfall / climate patterns at their location
  • soil, weather, crop-screen and farmer-reported harvest history

This lets Rukmini skip introductory questions and give hyper-personal advice.
"""

from .database import get_db


# ══════════════════════════════════════════════════════════════════════════════
# TWIN CONTEXT BUILDER  (injected into chatbot system prompt)
# ══════════════════════════════════════════════════════════════════════════════

def get_farmer_twin_context(user_id: int) -> str:
    """
    Returns a compact string (≈150-250 tokens) describing everything Rukmini
    already knows about this farmer. Returns "" for anonymous users.
    """
    if not user_id:
        return ""

    conn = get_db()

    user = conn.execute(
        "SELECT name, lang FROM users WHERE id=?", (user_id,)
    ).fetchone()
    if not user:
        conn.close()
        return ""

    profile      = conn.execute(
        "SELECT * FROM farm_profile WHERE user_id=?", (user_id,)
    ).fetchone()

    soil_rows    = conn.execute(
        "SELECT * FROM soil_history WHERE user_id=? ORDER BY date DESC LIMIT 6",
        (user_id,)
    ).fetchall()
    soil_totals = conn.execute(
        "SELECT COUNT(*) AS scans, AVG(N) AS N, AVG(P) AS P, AVG(K) AS K, AVG(ph) AS ph "
        "FROM soil_history WHERE user_id=?", (user_id,)
    ).fetchone()

    weather_rows = conn.execute(
        "SELECT * FROM weather_history WHERE user_id=? ORDER BY date DESC LIMIT 6",
        (user_id,)
    ).fetchall()
    harvest_rows = conn.execute(
        "SELECT * FROM harvest_history WHERE user_id=? ORDER BY recorded_at DESC, id DESC LIMIT 12",
        (user_id,)
    ).fetchall()
    price_rows = conn.execute(
        "SELECT * FROM price_forecast_history WHERE user_id=? ORDER BY created_at DESC, id DESC LIMIT 12",
        (user_id,)
    ).fetchall()
    harvest_totals = conn.execute(
        "SELECT COUNT(*) AS seasons, AVG(yield_quintals_per_acre) AS avg_yield, "
        "AVG(sale_price_per_quintal) AS avg_sale_price FROM harvest_history WHERE user_id=?",
        (user_id,)
    ).fetchone()
    recent_price_forecasts = conn.execute(
        "SELECT commodity, market, district, state, observed_through, created_at, forecast_json "
        "FROM price_forecast_history WHERE user_id=? ORDER BY created_at DESC, id DESC LIMIT 4",
        (user_id,)
    ).fetchall()
    harvest_crop_totals = conn.execute(
        "SELECT crop, COUNT(*) AS seasons, AVG(yield_quintals_per_acre) AS avg_yield, "
        "AVG(sale_price_per_quintal) AS avg_sale_price FROM harvest_history "
        "WHERE user_id=? GROUP BY crop ORDER BY seasons DESC", (user_id,)
    ).fetchall()
    weather_totals = conn.execute(
        "SELECT AVG(annual_rainfall) AS annual_rainfall FROM weather_history WHERE user_id=?",
        (user_id,)
    ).fetchone()

    conn.close()

    name = user["name"]

    # ── Brand-new user ────────────────────────────────────────────────────────
    has_history = bool(soil_rows or weather_rows or harvest_rows or price_rows)
    if not has_history:
        loc = (profile["location_label"] if profile and profile["location_label"] else None)
        loc_str = f" | Location: {loc}" if loc else ""
        return (
            f"[FARMER: {name}{loc_str} | First session — no history yet. "
            f"Address them by first name when relevant.]\n"
        )

    lines = [f"[🌾 FARMER DIGITAL TWIN — {name}]"]

    # ── Farm profile ──────────────────────────────────────────────────────────
    if profile:
        land = profile["land_size"] or 1.0
        loc  = profile["location_label"] or "unknown location"
        lines.append(f"Farm: {land} acres | {loc}")

    # ── Soil history ──────────────────────────────────────────────────────────
    if soil_rows:
        lines.append(f"Soil tests recorded: {int(soil_totals['scans'] or 0)}")
        N, P, K, ph = (round(float(soil_totals[key]), 1) if soil_totals[key] is not None else None
                       for key in ("N", "P", "K", "ph"))
        soil_str = " | ".join(
            f"{k}={v}" for k, v in [("N",N),("P",P),("K",K),("pH",ph)] if v is not None
        )
        if soil_str:
            lines.append(f"Soil avg: {soil_str}")

        # Consistently recommended crop from soil scans
        soil_crops = [r["recommended_crop"] for r in soil_rows if r["recommended_crop"]]
        if soil_crops:
            from collections import Counter
            top_soil_crop = Counter(soil_crops).most_common(1)[0][0]
            lines.append(f"Soil-recommended crop: {top_soil_crop}")

        latest = soil_rows[0]
        if latest["location_label"]:
            lines.append(f"Latest soil scan location: {latest['location_label']}")
        if latest["npk_units_json"]:
            try:
                import json
                unit_values = json.loads(latest["npk_units_json"])
                ratings = json.loads(latest["npk_status_json"] or "{}")
                lines.append("Latest soil lab units: " + ", ".join(
                    f"{key} {unit_values.get(key, 'unit not saved')}" for key in ("N", "P", "K")
                ))
                reported = [f"{key} {ratings[key]}" for key in ("N", "P", "K")
                            if ratings.get(key) in {"low", "medium", "high"}]
                if reported:
                    lines.append("Lab-printed nutrient ratings: " + ", ".join(reported))
            except (TypeError, ValueError):
                pass
        if latest["model_version"]:
            lines.append(f"Latest crop-screen version: {latest['model_version']}")
        if latest["planting_month"] and latest["harvest_month"]:
            lines.append(f"Latest crop season: planting month {latest['planting_month']}, harvest month {latest['harvest_month']}")
        if latest["water_source"]:
            lines.append(f"Latest water access: {latest['water_source']}")

    # ── Weather / climate ─────────────────────────────────────────────────────
    if weather_rows:
        if weather_totals["annual_rainfall"] is not None:
            avg_ann = round(float(weather_totals["annual_rainfall"]))
            lines.append(f"Typical annual rainfall: {avg_ann} mm")

        locs = [r["location_label"] for r in weather_rows if r["location_label"]]
        if locs:
            from collections import Counter
            primary_loc = Counter(locs).most_common(1)[0][0]
            lines.append(f"Primary farm location: {primary_loc}")

    # Farmer-reported harvest outcomes provide lived-season evidence.
    if harvest_rows:
        lines.append(
            f"Farmer-reported harvest outcomes: {int(harvest_totals['seasons'] or 0)} seasons; "
            f"average yield {float(harvest_totals['avg_yield'] or 0):.1f} quintals/acre; "
            f"average realized sale price ₹{float(harvest_totals['avg_sale_price'] or 0):.0f}/quintal."
        )
        crop_lines = [
            f"{r['crop']}: {int(r['seasons'])} season(s), average {float(r['avg_yield'] or 0):.1f} q/ac, "
            f"₹{float(r['avg_sale_price'] or 0):.0f}/q actual sale price"
            for r in harvest_crop_totals[:5]
        ]
        if crop_lines:
            lines.append("Outcomes by crop (farmer-reported): " + "; ".join(crop_lines))
        recent_harvests = [
            f"{r['crop']} {r['crop_year']}: {float(r['yield_quintals_per_acre'] or 0):.1f} q/ac, "
            f"sold at ₹{float(r['sale_price_per_quintal'] or 0):.0f}/q"
            for r in harvest_rows[:4]
        ]
        lines.append("Recent actual harvest records: " + " | ".join(recent_harvests))

    if recent_price_forecasts:
        import json
        forecasts = []
        for row in recent_price_forecasts:
            try:
                values = json.loads(row["forecast_json"])
                first = values[0] if values else None
                last = values[-1] if values else None
                trend = (f"₹{float(first['price_per_quintal']):.0f} to "
                         f"₹{float(last['price_per_quintal']):.0f}/q over the six forecast months") if first and last else ""
                forecasts.append(
                    f"{row['commodity']} at {row['market']}, {row['district']}, {row['state']} "
                    f"(history through {row['observed_through'] or 'unknown'}): {trend}"
                )
            except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                continue
        if forecasts:
            lines.append("Previously saved, time-stamped six-month price projections (not current quotes): " + "; ".join(forecasts))

    lines.append("[END OF FARMER CONTEXT — use above data silently for relevant suggestions only]")

    return "\n".join(lines) + "\n"


# ══════════════════════════════════════════════════════════════════════════════
# DB SAVERS  (called from server.py after each API action)
# ══════════════════════════════════════════════════════════════════════════════

def save_soil_session(user_id: int, N: float, P: float,
                       K: float, ph: float, recommended_crop: str,
                       crop_season_rainfall: float = None,
                       temperature: float = None, humidity: float = None,
                       location_label: str = "", lat: float = None, lon: float = None,
                       planting_month: int = None, harvest_month: int = None,
                       water_source: str = None, land: float = None, budget: float = None,
                       recommendations_json: str = None, model_version: str = None,
                       npk_units_json: str = None, npk_status_json: str = None):
    if not user_id:
        return
    conn = get_db()
    conn.execute("""
        INSERT INTO soil_history
            (user_id, N, P, K, ph, crop_season_rainfall, temperature, humidity,
             location_label, lat, lon, planting_month, harvest_month, water_source,
             land, budget, recommendations_json, model_version, recommended_crop,
             npk_units_json, npk_status_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (user_id, N, P, K, ph, crop_season_rainfall, temperature, humidity,
          location_label, lat, lon, planting_month, harvest_month, water_source,
          land, budget, recommendations_json, model_version, recommended_crop,
          npk_units_json, npk_status_json))
    conn.commit()
    conn.close()


def save_weather_session(user_id: int, temp: float, humidity: float,
                          rainfall_mm: float, annual_rainfall: float,
                          location_label: str):
    if not user_id:
        return
    conn = get_db()
    conn.execute("""
        INSERT INTO weather_history
            (user_id, temp, humidity, rainfall_mm, annual_rainfall, location_label)
        VALUES (?,?,?,?,?,?)
    """, (user_id, temp, humidity, rainfall_mm, annual_rainfall, location_label))
    conn.commit()
    conn.close()


def save_harvest_outcome(user_id: int, **values):
    if not user_id:
        return
    columns = (
        "crop_year", "crop", "planting_month", "harvest_month", "location_label",
        "lat", "lon", "water_source", "area_acres", "quantity_quintals",
        "yield_quintals_per_acre", "sale_price_per_quintal", "gross_revenue",
        "total_cost", "net_revenue", "soil_scan_id",
    )
    conn = get_db()
    conn.execute(
        f"INSERT INTO harvest_history (user_id, {','.join(columns)}) "
        f"VALUES ({','.join(['?'] * (len(columns) + 1))})",
        [user_id] + [values.get(column) for column in columns],
    )
    conn.commit()
    conn.close()


def save_price_forecast(user_id: int, *, commodity: str, state: str, district: str,
                        market: str, quantity_quintals: float, history: dict,
                        forecast: list, backtest: dict):
    """Persist a completed, user's selected-market projection for their Twin."""
    if not user_id:
        return
    import json
    conn = get_db()
    conn.execute(
        "INSERT INTO price_forecast_history "
        "(user_id, commodity, state, district, market, quantity_quintals, observed_from, "
        "observed_through, observed_months, forecast_json, backtest_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (user_id, commodity, state, district, market, quantity_quintals,
         history.get("from"), history.get("through"), history.get("observed_months"),
         json.dumps(forecast, separators=(",", ":")),
         json.dumps(backtest, separators=(",", ":"))),
    )
    conn.commit()
    conn.close()


def update_farm_profile(user_id: int, land_size: float = None,
                         location_label: str = None,
                         lat: float = None, lon: float = None):
    if not user_id:
        return
    conn = get_db()
    conn.execute(
        "INSERT OR IGNORE INTO farm_profile (user_id) VALUES (?)", (user_id,)
    )
    sets, vals = [], []
    if land_size      is not None: sets.append("land_size=?");      vals.append(land_size)
    if location_label is not None: sets.append("location_label=?"); vals.append(location_label)
    if lat            is not None: sets.append("lat=?");            vals.append(lat)
    if lon            is not None: sets.append("lon=?");            vals.append(lon)
    if sets:
        sets.append("updated_at=datetime('now')")
        conn.execute(
            f"UPDATE farm_profile SET {','.join(sets)} WHERE user_id=?",
            vals + [user_id]
        )
    conn.commit()
    conn.close()


# ── Fetch full twin summary (for /api/twin endpoint in server.py) ─────────────
def get_twin_summary(user_id: int) -> dict:
    """Returns structured dict of the farmer's history for the frontend dashboard."""
    if not user_id:
        return {}

    conn = get_db()

    user         = conn.execute("SELECT name, email, lang FROM users WHERE id=?", (user_id,)).fetchone()
    profile      = conn.execute("SELECT * FROM farm_profile WHERE user_id=?", (user_id,)).fetchone()
    soil_rows    = conn.execute(
        "SELECT * FROM soil_history WHERE user_id=? ORDER BY date DESC, id DESC", (user_id,)
    ).fetchall()
    weather_rows = conn.execute(
        "SELECT * FROM weather_history WHERE user_id=? ORDER BY date DESC, id DESC", (user_id,)
    ).fetchall()
    harvest_rows = conn.execute(
        "SELECT * FROM harvest_history WHERE user_id=? ORDER BY recorded_at DESC, id DESC", (user_id,)
    ).fetchall()
    price_forecasts = conn.execute(
        "SELECT * FROM price_forecast_history WHERE user_id=? ORDER BY created_at DESC, id DESC", (user_id,)
    ).fetchall()

    conn.close()

    return {
        "user":           dict(user)         if user         else {},
        "profile":        dict(profile)      if profile       else {},
        "soil_history":   [dict(r) for r in soil_rows],
        "weather_history":[dict(r) for r in weather_rows],
        "harvest_history": [dict(r) for r in harvest_rows],
        "price_forecasts": [dict(r) for r in price_forecasts],
    }
