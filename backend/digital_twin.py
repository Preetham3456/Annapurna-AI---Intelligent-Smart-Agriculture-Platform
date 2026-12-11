"""
digital_twin.py — AI Farmer Digital Twin
=========================================
Builds a compact, token-efficient "twin context" string from a farmer's
stored history that gets injected into Rukmini's system prompt.

The twin knows:
  • soil averages across all scans
  • rainfall / climate patterns at their location
  • every crop they tried: profit, loss, risk, decision
  • their budget range and risk-taking personality
  • their preferred crops (most used + most profitable)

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

    profit_rows  = conn.execute(
        "SELECT * FROM profit_history WHERE user_id=? ORDER BY date DESC LIMIT 12",
        (user_id,)
    ).fetchall()

    soil_rows    = conn.execute(
        "SELECT * FROM soil_history WHERE user_id=? ORDER BY date DESC LIMIT 6",
        (user_id,)
    ).fetchall()

    weather_rows = conn.execute(
        "SELECT * FROM weather_history WHERE user_id=? ORDER BY date DESC LIMIT 6",
        (user_id,)
    ).fetchall()

    conn.close()

    name = user["name"]

    # ── Brand-new user ────────────────────────────────────────────────────────
    has_history = bool(profit_rows or soil_rows or weather_rows)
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

    # ── Profit / crop history analysis ────────────────────────────────────────
    if profit_rows:
        budgets  = [r["budget"]  for r in profit_rows if r["budget"]  is not None]
        profits  = [r["profit"]  for r in profit_rows if r["profit"]  is not None]
        risks    = [r["risk"]    for r in profit_rows if r["risk"]]
        crops    = [r["crop"]    for r in profit_rows if r["crop"]]

        # Successful vs failed
        winners  = [r["crop"] for r in profit_rows if (r["profit"] or 0) > 0]
        losers   = [r["crop"] for r in profit_rows if (r["profit"] or 0) <= 0]

        # Most tried crop
        from collections import Counter
        crop_counts   = Counter(crops)
        fav_crop      = crop_counts.most_common(1)[0][0] if crop_counts else None

        # Risk profile
        high_cnt = risks.count("High")
        risk_pct = high_cnt / len(risks) if risks else 0
        if risk_pct >= 0.5:
            risk_profile = "high-risk taker"
        elif risk_pct >= 0.25:
            risk_profile = "moderate risk taker"
        else:
            risk_profile = "risk-averse"

        avg_budget = int(sum(budgets) / len(budgets)) if budgets else 0
        avg_profit = int(sum(profits) / len(profits)) if profits else 0

        lines.append(f"Budget avg: ₹{avg_budget:,} | Avg profit: ₹{avg_profit:,} | Risk profile: {risk_profile}")

        if fav_crop:
            lines.append(f"Most used crop: {fav_crop}")
        if winners:
            lines.append(f"Profitable crops: {', '.join(sorted(set(winners)))}")
        if losers:
            lines.append(f"Loss-making crops (warn if they try again): {', '.join(sorted(set(losers)))}")

        # Last 4 sessions as compact log
        recent = profit_rows[:4]
        log = []
        for r in recent:
            icon = "✅" if (r["profit"] or 0) > 0 else "❌"
            log.append(f"{r['crop']}{icon}₹{int(r['profit'] or 0):,}({r['risk'] or '?'})")
        lines.append(f"Recent sessions: {' | '.join(log)}")

    # ── Soil history ──────────────────────────────────────────────────────────
    if soil_rows:
        def safe_avg(key):
            vals = [r[key] for r in soil_rows if r[key] is not None]
            return round(sum(vals) / len(vals), 1) if vals else None

        N, P, K, ph = safe_avg("N"), safe_avg("P"), safe_avg("K"), safe_avg("ph")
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

    # ── Weather / climate ─────────────────────────────────────────────────────
    if weather_rows:
        ann = [r["annual_rainfall"] for r in weather_rows if r["annual_rainfall"] is not None]
        if ann:
            avg_ann = round(sum(ann) / len(ann))
            lines.append(f"Typical annual rainfall: {avg_ann} mm")

        locs = [r["location_label"] for r in weather_rows if r["location_label"]]
        if locs:
            from collections import Counter
            primary_loc = Counter(locs).most_common(1)[0][0]
            lines.append(f"Primary farm location: {primary_loc}")

    lines.append("[END OF FARMER CONTEXT — use above data silently for relevant suggestions only]")

    return "\n".join(lines) + "\n"


# ══════════════════════════════════════════════════════════════════════════════
# DB SAVERS  (called from server.py after each API action)
# ══════════════════════════════════════════════════════════════════════════════

def save_profit_session(user_id: int, crop: str, land: float,
                         budget: float, rainfall: float, result: dict):
    if not user_id:
        return
    conn = get_db()
    conn.execute("""
        INSERT INTO profit_history
            (user_id, crop, land, budget, rainfall,
             cost, revenue, profit, adjusted_profit, risk, decision)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
    """, (
        user_id, crop, land, budget, rainfall,
        result.get("cost"),      result.get("revenue"),
        result.get("profit"),    result.get("adjusted_profit"),
        result.get("risk"),      result.get("decision"),
    ))
    # Keep profile land_size up to date
    conn.execute("""
        INSERT INTO farm_profile (user_id, land_size)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET land_size=excluded.land_size,
                                            updated_at=datetime('now')
    """, (user_id, land))
    conn.commit()
    conn.close()


def save_soil_session(user_id: int, N: float, P: float,
                       K: float, ph: float, recommended_crop: str,
                       crop_season_rainfall: float = None,
                       temperature: float = None, humidity: float = None):
    if not user_id:
        return
    conn = get_db()
    conn.execute("""
        INSERT INTO soil_history
            (user_id, N, P, K, ph, crop_season_rainfall, temperature, humidity, recommended_crop)
        VALUES (?,?,?,?,?,?,?,?,?)
    """, (user_id, N, P, K, ph, crop_season_rainfall, temperature, humidity, recommended_crop))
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
    profit_rows  = conn.execute(
        "SELECT * FROM profit_history WHERE user_id=? ORDER BY date DESC LIMIT 20", (user_id,)
    ).fetchall()
    soil_rows    = conn.execute(
        "SELECT * FROM soil_history WHERE user_id=? ORDER BY date DESC LIMIT 10", (user_id,)
    ).fetchall()
    weather_rows = conn.execute(
        "SELECT * FROM weather_history WHERE user_id=? ORDER BY date DESC LIMIT 10", (user_id,)
    ).fetchall()

    conn.close()

    return {
        "user":           dict(user)         if user         else {},
        "profile":        dict(profile)      if profile       else {},
        "profit_history": [dict(r) for r in profit_rows],
        "soil_history":   [dict(r) for r in soil_rows],
        "weather_history":[dict(r) for r in weather_rows],
    }
