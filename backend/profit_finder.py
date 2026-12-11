# ─────────────────────────────────────────────────────────────────────────────
# profit_finder.py  —  Illustrative profitability scenarios for 34 crops
# All monetary values in INR.  Yield in quintals/acre (except sugarcane: tons).
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────
# DATA — REALISTIC VALUES PER ACRE (India 2024)
# ─────────────────────────────────────────────

cost_data = {
    # ── Cereals / Grains ──────────────────────────────────────────────────────
    "rice":        25000,
    "maize":       18000,
    "wheat":       18000,
    "jowar":       10000,   # sorghum
    "bajra":        9000,   # pearl millet

    # ── Cash crops ────────────────────────────────────────────────────────────
    "cotton":      35000,
    "sugarcane":   32000,
    "jute":        16000,

    # ── Oilseeds ──────────────────────────────────────────────────────────────
    "groundnut":   20000,
    "soybean":     15000,
    "mustard":     12000,
    "sunflower":   13000,

    # ── Pulses ────────────────────────────────────────────────────────────────
    "chickpea":    14000,
    "lentil":      13000,
    "pigeonpeas":  14000,
    "mungbean":    12000,
    "blackgram":   12000,
    "kidneybeans": 15000,
    "mothbeans":   10000,

    # ── Plantation / Horticulture ─────────────────────────────────────────────
    "banana":      40000,
    "coffee":      45000,
    "coconut":     22000,
    "mango":       25000,
    "papaya":      35000,
    "orange":      28000,
    "grapes":      60000,
    "apple":       55000,
    "pomegranate": 45000,

    # ── Vegetables / Spices ───────────────────────────────────────────────────
    "tomato":      40000,
    "onion":       30000,
    "turmeric":    45000,
    "chili":       30000,
    "watermelon":  25000,
    "muskmelon":   24000,
}

# Yield per acre in quintals (1 quintal = 100 kg)
# Exception: sugarcane in tons/acre
yield_data = {
    "rice":        22,
    "maize":       25,
    "wheat":       20,
    "jowar":       15,
    "bajra":       15,
    "cotton":      12,
    # India 2023-24 national yield: 81,346 kg/ha (DES Agri Statistics at a Glance 2024),
    # converted to about 32.9 tonnes/acre. Keep one decimal place in the scenario model.
    "sugarcane":   32.9, # tons / acre → price_data uses ₹/ton not ₹/quintal
    "jute":        18,
    "groundnut":   10,
    "soybean":     10,
    "mustard":      8,
    "sunflower":    8,
    "chickpea":     7,
    "lentil":       6,
    "pigeonpeas":   7,
    "mungbean":     5,
    "blackgram":    5,
    "kidneybeans":  6,
    "mothbeans":    4,
    "banana":      120,
    "coffee":       10,
    "coconut":      45,
    "mango":        40,
    "papaya":      200,
    "orange":       60,
    "grapes":       80,
    "apple":        50,
    "pomegranate":  45,
    "tomato":      150,
    "onion":        80,
    "turmeric":     25,   # dry weight
    "chili":        15,
    "watermelon":  200,
    "muskmelon":   140,
}

# ₹ per quintal (₹ per ton for sugarcane)
price_data = {
    "rice":        1800,
    "maize":       1500,
    "wheat":       2275,   # MSP 2024-25
    "jowar":       2950,
    "bajra":       2625,
    "cotton":      5500,
    "sugarcane":   3500,   # ₹ per ton (Fair & Remunerative Price ~₹315/quintal → ₹3150/ton; premium market ~₹3500)
    "jute":        5050,
    "groundnut":   6783,
    "soybean":     4892,
    "mustard":     5650,
    "sunflower":   7280,
    "chickpea":    5440,
    "lentil":      6425,
    "pigeonpeas":  7000,
    "mungbean":    8682,
    "blackgram":   7400,
    "kidneybeans": 7500,
    "mothbeans":   6800,
    "banana":       600,
    "coffee":      9000,
    "coconut":     2000,
    "mango":       3000,
    "papaya":       500,
    "orange":      2500,
    "grapes":      5000,
    "apple":       6000,
    "pomegranate": 6500,
    "tomato":       500,
    "onion":        800,
    "turmeric":    9000,
    "chili":       8000,
    "watermelon":   400,
    "muskmelon":    600,
}

# ─────────────────────────────────────────────
# CLIMATE IMPACT
# rainfall argument = annual_mm / 10  (e.g. 970 mm → 97 units)
# ─────────────────────────────────────────────

def apply_climate_impact(crop, total_yield, rainfall):
    """Scale yield based on rainfall suitability for each crop."""

    # ── Cereals ──────────────────────────────────────────────────────────────
    if crop == "rice":
        if rainfall < 80:   total_yield *= 0.45
        elif rainfall > 150: total_yield *= 0.90
        else:                total_yield *= 1.15

    elif crop == "maize":
        if rainfall < 55:    total_yield *= 0.50
        elif rainfall > 120: total_yield *= 0.70
        else:                total_yield *= 1.10

    elif crop == "wheat":
        if rainfall < 40:    total_yield *= 0.50   # needs irrigation
        elif rainfall > 100: total_yield *= 0.80   # excess moisture bad
        else:                total_yield *= 1.10

    elif crop == "jowar":
        if rainfall < 35:    total_yield *= 0.60
        elif rainfall > 100: total_yield *= 0.75
        else:                total_yield *= 1.10   # drought-tolerant

    elif crop == "bajra":
        if rainfall < 30:    total_yield *= 0.65
        elif rainfall > 90:  total_yield *= 0.70
        else:                total_yield *= 1.15   # very drought-tolerant

    # ── Cash crops ────────────────────────────────────────────────────────────
    elif crop == "cotton":
        if rainfall > 110:   total_yield *= 0.35
        elif rainfall < 55:  total_yield *= 0.50
        else:                total_yield *= 1.10

    elif crop == "sugarcane":
        if rainfall < 90:    total_yield *= 0.50
        elif rainfall > 250: total_yield *= 0.85
        else:                total_yield *= 1.15   # loves water

    elif crop == "jute":
        if rainfall < 120:   total_yield *= 0.40
        elif rainfall > 250: total_yield *= 0.90
        else:                total_yield *= 1.10

    # ── Oilseeds ──────────────────────────────────────────────────────────────
    elif crop == "groundnut":
        if rainfall < 50:    total_yield *= 0.50
        elif rainfall > 120: total_yield *= 0.70
        else:                total_yield *= 1.10

    elif crop == "soybean":
        if rainfall < 60:    total_yield *= 0.45
        elif rainfall > 130: total_yield *= 0.75
        else:                total_yield *= 1.10

    elif crop == "mustard":
        if rainfall < 30:    total_yield *= 0.55
        elif rainfall > 80:  total_yield *= 0.70
        else:                total_yield *= 1.15

    elif crop == "sunflower":
        if rainfall < 40:    total_yield *= 0.55
        elif rainfall > 100: total_yield *= 0.75
        else:                total_yield *= 1.10

    # ── Pulses ────────────────────────────────────────────────────────────────
    elif crop in ("chickpea", "lentil"):
        if rainfall < 30:    total_yield *= 0.60
        elif rainfall > 80:  total_yield *= 0.65   # too much rain bad for pulses
        else:                total_yield *= 1.10

    elif crop in ("pigeonpeas", "mungbean", "blackgram", "kidneybeans", "mothbeans"):
        if rainfall < 40:    total_yield *= 0.60
        elif rainfall > 110: total_yield *= 0.70
        else:                total_yield *= 1.10

    # ── Plantation ────────────────────────────────────────────────────────────
    elif crop == "banana":
        if rainfall < 90:    total_yield *= 0.30
        elif rainfall > 200: total_yield *= 0.85
        else:                total_yield *= 1.20

    elif crop == "coffee":
        if rainfall < 130:   total_yield *= 0.40
        elif rainfall > 250: total_yield *= 0.90
        else:                total_yield *= 1.25

    elif crop == "coconut":
        if rainfall < 100:   total_yield *= 0.50
        elif rainfall > 300: total_yield *= 0.85
        else:                total_yield *= 1.10

    elif crop == "mango":
        if rainfall < 70:    total_yield *= 0.60
        elif rainfall > 200: total_yield *= 0.75   # excess rain causes disease
        else:                total_yield *= 1.10

    elif crop == "papaya":
        if rainfall < 80:    total_yield *= 0.50
        elif rainfall > 200: total_yield *= 0.70   # waterlogging kills papaya
        else:                total_yield *= 1.15

    elif crop == "orange":
        if rainfall < 75:    total_yield *= 0.55
        elif rainfall > 175: total_yield *= 0.75
        else:                total_yield *= 1.10

    elif crop == "grapes":
        if rainfall > 80:    total_yield *= 0.50   # grapes hate rain (fungal)
        elif rainfall < 35:  total_yield *= 0.70
        else:                total_yield *= 1.15

    # ── Vegetables / Spices ───────────────────────────────────────────────────
    elif crop == "tomato":
        if rainfall < 50:    total_yield *= 0.50
        elif rainfall > 150: total_yield *= 0.55   # disease pressure
        else:                total_yield *= 1.10

    elif crop == "onion":
        if rainfall < 40:    total_yield *= 0.55
        elif rainfall > 120: total_yield *= 0.50   # bulb rot
        else:                total_yield *= 1.10

    elif crop == "turmeric":
        if rainfall < 100:   total_yield *= 0.50
        elif rainfall > 225: total_yield *= 0.85
        else:                total_yield *= 1.15

    elif crop == "chili":
        if rainfall < 50:    total_yield *= 0.55
        elif rainfall > 130: total_yield *= 0.60
        else:                total_yield *= 1.10

    elif crop in ("watermelon", "muskmelon"):
        if rainfall < 35:    total_yield *= 0.60
        elif rainfall > 100: total_yield *= 0.60   # needs dry harvesting conditions
        else:                total_yield *= 1.15

    elif crop in ("apple", "pomegranate"):
        if rainfall < 50:    total_yield *= 0.65
        elif rainfall > 150: total_yield *= 0.70
        else:                total_yield *= 1.10

    return total_yield


# ─────────────────────────────────────────────
# MAIN ANALYSIS FUNCTION
# ─────────────────────────────────────────────

def analyze_farming(crop, land_size, budget, rainfall):
    """
    Returns a dict with cost, yield, revenue, profit, adjusted_profit,
    risk level, decision, and worst_case estimate.

    rainfall: raw_mm / 10  (e.g. annual 970 mm → pass 97)
    """
    total_cost  = cost_data.get(crop, 0) * land_size
    total_yield = yield_data.get(crop, 0) * land_size

    total_yield = apply_climate_impact(crop, total_yield, rainfall)

    price_per_unit = price_data.get(crop, 0)
    revenue = total_yield * price_per_unit
    profit  = revenue - total_cost

    # ── Risk classification ───────────────────────────────────────────────────
    affordable = budget >= total_cost
    risk = "Low"
    if not affordable or rainfall < 50 or profit <= 0:
        risk = "High"
    elif profit / total_cost < 0.15:
        risk = "Medium"

    # ── Adjusted profit (risk-discounted) ─────────────────────────────────────
    adjusted_profit = profit
    if risk == "Medium":
        adjusted_profit *= 0.70
    elif risk == "High":
        adjusted_profit *= 0.40

    # ── Decision ─────────────────────────────────────────────────────────────
    if not affordable:
        decision = "Budget is insufficient to cover the estimated cost ❌"
        # An unaffordable option must never rank as a viable recommendation.
        adjusted_profit = min(adjusted_profit, 0)
    elif adjusted_profit / total_cost >= 0.10:
        decision = "Scenario looks positive under these assumptions ✅"
    elif adjusted_profit > 0:
        decision = "Scenario margin is limited under these assumptions ⚠️"
    else:
        decision = "Scenario is not profitable under these assumptions ❌"

    return {
        "cost":            round(total_cost, 2),
        "yield":           round(total_yield, 2),
        "revenue":         round(revenue, 2),
        "profit":          round(profit, 2),
        "adjusted_profit": round(adjusted_profit, 2),
        "risk":            risk,
        "decision":        decision,
        "affordable":      affordable,
        # A simple sensitivity scenario, not a forecast: revenue is halved while
        # the full estimated cost remains. This behaves sensibly for losses too.
        "revenue_half_scenario": round(revenue * 0.5 - total_cost, 2),
    }


# ─────────────────────────────────────────────
# BEST CROP FINDER
# ─────────────────────────────────────────────

def best_crop(land_size, budget, rainfall):
    """Returns (crop_name, adjusted_profit) for the most profitable crop."""
    best_crop_name = None
    best_score     = float("-inf")
    for crop in cost_data.keys():
        result = analyze_farming(crop, land_size, budget, rainfall)
        if not result["affordable"]:
            continue
        if result["adjusted_profit"] > best_score:
            best_score     = result["adjusted_profit"]
            best_crop_name = crop
    return (best_crop_name, round(best_score, 2)) if best_crop_name else (None, None)


# ─────────────────────────────────────────────
# ALL CROPS LIST  (for dropdowns / UI)
# ─────────────────────────────────────────────

ALL_CROPS = list(cost_data.keys())
