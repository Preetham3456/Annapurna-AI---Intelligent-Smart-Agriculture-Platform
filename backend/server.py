"""
Smart Farming — Flask backend (with Digital Twin + Auth)
Run: python server.py
Then open: http://localhost:5000
"""

import os, json, secrets
from pathlib import Path
import numpy as np
import pandas as pd
import requests as req
from datetime import datetime
from flask import Flask, jsonify, request, send_from_directory, session
from dotenv import load_dotenv
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
PUBLIC_DIR = PROJECT_ROOT / "public"
DATA_DIR = PROJECT_ROOT / "data"
load_dotenv(PROJECT_ROOT / ".env")

from .profit_finder import analyze_farming, best_crop, cost_data
from .translations import translations, t
from .weather_advisor import get_weather_advisory_by_coords, weather_description
from .database import init_db, get_db
from .digital_twin import (
    save_profit_session, save_soil_session,
    save_weather_session, update_farm_profile, get_twin_summary
)
from .scheduler import start_scheduler
from .market_data import fetch_mandi_prices
from .agmarknet_history import fetch_monthly_segment, resolve_market_ids, MarketHistoryError
from .price_forecast import evaluate_and_forecast, ForecastUnavailable
from .model_training import train_crop_classifier

# ── Flask app ──────────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder=None)


# SECRET KEY — required for server-side sessions
configured_secret = os.environ.get("SECRET_KEY", "").strip()
if os.environ.get("VERCEL") and not configured_secret:
    raise RuntimeError("Set a stable SECRET_KEY in Vercel before deploying; sessions and forecast tokens require it.")
app.secret_key = configured_secret or secrets.token_hex(32)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = (
    os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
    or bool(os.environ.get("VERCEL"))
)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024

# ── Register blueprints ────────────────────────────────────────────────────────
from .chatbot_english import chat_bp
from .auth import auth_bp
app.register_blueprint(chat_bp)
app.register_blueprint(auth_bp)

# ── Init database ──────────────────────────────────────────────────────────────
init_db()

# ── Constants ──────────────────────────────────────────────────────────────────
msp_data = {
    # Keys are marketing-season start years. MSP/FRP are per quintal.
    "rice":      {2018:1750,2019:1815,2020:1868,2021:1940,2022:2040,2023:2183,2024:2300,2025:2369,2026:2441},
    "maize":     {2018:1700,2019:1760,2020:1850,2021:1870,2022:1962,2023:2090,2024:2225,2025:2400,2026:2410},
    "wheat":     {2018:1735,2019:1840,2020:1925,2021:1975,2022:2015,2023:2125,2024:2275,2025:2425,2026:2585,2027:2610},
    "jowar":     {2018:2430,2019:2550,2020:2620,2021:2738,2022:2970,2023:3180,2024:3371,2025:3699,2026:4023},
    "bajra":     {2018:1950,2019:2000,2020:2150,2021:2250,2022:2350,2023:2500,2024:2625,2025:2775,2026:2900},
    "cotton":    {2018:5150,2019:5255,2020:5515,2021:5726,2022:6080,2023:6620,2024:7121,2025:7710,2026:8267},
    # Sugarcane receives FRP rather than MSP; the UI labels this separately.
    "sugarcane": {2018:275,2019:275,2020:285,2021:290,2022:305,2023:315,2024:340,2025:355,2026:365},
    "groundnut": {2018:4890,2019:5090,2020:5275,2021:5550,2022:5850,2023:6377,2024:6783,2025:7263,2026:7517},
    "soybean":   {2018:3399,2019:3710,2020:3880,2021:3950,2022:4300,2023:4600,2024:4892,2025:5328,2026:5708},
    "mustard":   {2018:4200,2019:4425,2020:4650,2021:5050,2022:5450,2023:5650,2024:5950,2025:5950,2026:6200,2027:6613},
    "chickpea":  {2018:4400,2019:4620,2020:4875,2021:5100,2022:5230,2023:5335,2024:5440,2025:5650,2026:5875,2027:5958},
    "lentil":    {2018:4475,2019:4800,2020:5100,2021:5500,2022:6000,2023:6425,2024:6700,2025:6700,2026:7000,2027:7390},
    "jute":      {2018:3700,2019:3950,2020:4225,2021:4500,2022:4750,2023:5050,2024:5335,2025:5650,2026:5925},
}

crop_key_map = {
    "rice":"crop_rice","maize":"crop_maize","cotton":"crop_cotton",
    "banana":"crop_banana","coffee":"crop_coffee",
}

# ── Load dataset & train model ─────────────────────────────────────────────────
CSV_PATH = DATA_DIR / "Crop_recommendation.csv"
soil_clf = None    # full-feature classifier for /api/soil-recommend
try:
    soil_clf, soil_metrics = train_crop_classifier(CSV_PATH)
    print(f"Loaded dataset: {soil_metrics['data_rows']} clean rows")
    print(f"Soil recommender holdout accuracy: {soil_metrics['accuracy']:.2%}")
except FileNotFoundError:
    print(f"ERROR: Crop_recommendation.csv not found at {CSV_PATH}")
    soil_clf, soil_metrics = None, {}

accuracies = {
    "Holdout accuracy": round(soil_metrics.get("accuracy", 0) * 100, 2),
    "Balanced accuracy": round(soil_metrics.get("balanced_accuracy", 0) * 100, 2),
    "Macro F1": round(soil_metrics.get("macro_f1", 0) * 100, 2),
}

# ── Helper ─────────────────────────────────────────────────────────────────────
def crop_name_for_lang(crop, lang):
    return t(lang, crop_key_map.get(crop, crop))

def current_user_id():
    """Return logged-in user_id from session, or None."""
    return session.get("user_id")


def json_body():
    """Return a JSON object for API handlers; malformed/non-object JSON is empty."""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


# ══════════════════════════════════════════════════════════════════════════════
# ROUTES
# ══════════════════════════════════════════════════════════════════════════════

# ── Pages ──────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")

@app.route("/login")
def login_page():
    return send_from_directory(FRONTEND_DIR, "login.html")

@app.route("/static/<path:filename>")
def static_asset(filename):
    """Serve the same public assets locally; Vercel serves public/ from its CDN."""
    return send_from_directory(PUBLIC_DIR / "static", filename)

# ── Translations ───────────────────────────────────────────────────────────────
@app.route("/api/translations")
def api_translations():
    return jsonify({"languages": list(translations.keys()), "data": translations})

@app.route("/api/integrations")
def api_integrations():
    """Expose setup status only; never return credential values."""
    return jsonify({
        "groq_configured": bool(os.environ.get("GROQ_API_KEY", "").strip()),
        "sarvam_configured": bool(os.environ.get("SARVAM_API_KEY", "").strip()),
        "telegram_configured": bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()),
        "persistent_database_configured": bool(
            os.environ.get("TURSO_DATABASE_URL", "").strip()
            and os.environ.get("TURSO_AUTH_TOKEN", "").strip()
        ),
        "mandi_source": "AGMARKNET / data.gov.in via free independent mirror",
    })

# ── Address autocomplete ───────────────────────────────────────────────────────
@app.route("/api/geocode")
def api_geocode():
    query = request.args.get("q", "").strip()
    if len(query) < 2:
        return jsonify([])
    if len(query) > 120:
        return jsonify({"error": "Location search is too long."}), 400
    try:
        resp = req.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": query, "count": 8, "language": "en", "format": "json"},
            timeout=8,
        )
        resp.raise_for_status()
        suggestions = []
        for r in resp.json().get("results", []):
            lat, lon = r.get("latitude"), r.get("longitude")
            if lat is None or lon is None:
                continue
            name = str(r.get("name") or "").strip()
            admin = str(r.get("admin1") or "").strip()
            country = str(r.get("country") or "").strip()
            label = ", ".join(part for part in (name, admin, country) if part)
            suggestions.append({"label": label or name or "Unknown", "lat": lat, "lon": lon,
                                "city": name or label.split(",")[0], "country": country})
        return jsonify(suggestions)
    except req.RequestException:
        return jsonify({"error": "Location search is temporarily unavailable. Try again shortly."}), 503
    except (ValueError, TypeError):
        return jsonify({"error": "Location search returned an unreadable response."}), 502

# ── IP-based auto-detect location ─────────────────────────────────────────────
@app.route("/api/detect-location")
def api_detect():
    try:
        response = req.get("https://ipinfo.io/json", timeout=5)
        response.raise_for_status()
        d = response.json()
        if not isinstance(d, dict):
            raise ValueError("Location provider returned an unexpected response.")
        return jsonify({"city":d.get("city"),"country":d.get("country")})
    except req.RequestException:
        return jsonify({"error": "Automatic location lookup is temporarily unavailable."}), 503
    except (ValueError, TypeError):
        return jsonify({"error": "Automatic location lookup returned an unreadable response."}), 502

# ── Weather advisory ───────────────────────────────────────────────────────────
@app.route("/api/weather")
def api_weather():
    lat   = request.args.get("lat", type=float)
    lon   = request.args.get("lon", type=float)
    city  = request.args.get("city","Location")
    if lat is None or lon is None:
        return jsonify({"error":"lat/lon required"}),400
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return jsonify({"error":"lat/lon are outside valid geographic ranges"}),400

    result = get_weather_advisory_by_coords(lat, lon, city)
    if result.get("success"):
        result["current"]["weather_desc"] = weather_description(
            result["current"].get("weather_code", 0)
        )
        # ── Save to digital twin ───────────────────────────────────────────────
        uid = current_user_id()
        if uid and result.get("normals"):
            cur = result["current"]
            ann = result["normals"].get("annual_rainfall_mm", 0)
            save_weather_session(
                uid,
                temp            = cur.get("temp"),
                humidity        = cur.get("humidity"),
                rainfall_mm     = cur.get("rainfall_mm"),
                annual_rainfall = ann,
                location_label  = city,
            )
            update_farm_profile(uid, location_label=city, lat=lat, lon=lon)

    return jsonify(result), (200 if result.get("success") else 503)

# ── MSP trend data ─────────────────────────────────────────────────────────────
@app.route("/api/msp")
def api_msp():
    return jsonify(msp_data)


@app.route("/api/mandi-prices")
def api_mandi_prices():
    commodity = request.args.get("commodity", "").strip()
    state = request.args.get("state", "").strip()
    market = request.args.get("market", "").strip()
    allowed = {"Rice", "Wheat", "Maize", "Tomato", "Onion", "Potato", "Banana", "Cotton", "Coffee", "Soybean", "Groundnut", "Sugarcane", "Jowar", "Bajra", "Ragi", "Turmeric", "Dry Chillies", "Garlic", "Ginger", "Cabbage", "Cauliflower", "Brinjal", "Lady Finger"}
    if commodity not in allowed:
        return jsonify({"error": "Choose a supported commodity."}), 400
    if len(state) > 80:
        return jsonify({"error": "State name is too long."}), 400
    if len(market) > 100:
        return jsonify({"error": "Market name is too long."}), 400
    result = fetch_mandi_prices(commodity, state, market)
    return jsonify(result), (503 if result.get("error") else 200)


@app.route("/api/mandi-forecast", methods=["POST"])
def api_mandi_forecast():
    """Build history in two bounded batches, then return a guarded projection."""
    body = json_body()
    commodity = body.get("commodity", "")
    state = body.get("state", "")
    district = body.get("district", "")
    market = body.get("market", "")
    if not all(isinstance(value, str) for value in (commodity, state, district, market)):
        return jsonify({"error": "Choose a commodity and one market, district, and state from the live results."}), 400
    commodity, state, district, market = (value.strip() for value in (commodity, state, district, market))
    allowed = {"Rice", "Wheat", "Maize", "Tomato", "Onion", "Potato", "Banana", "Cotton", "Coffee", "Soybean", "Groundnut", "Sugarcane", "Jowar", "Bajra", "Ragi", "Turmeric", "Dry Chillies", "Garlic", "Ginger", "Cabbage", "Cauliflower", "Brinjal", "Lady Finger"}
    if commodity not in allowed or not state or not district or not market:
        return jsonify({"error": "Choose a supported commodity and a specific mandi from the live results."}), 400
    try:
        quantity = float(body.get("quantity_quintals"))
    except (TypeError, ValueError):
        return jsonify({"error": "Enter the quantity in quintals to calculate the gross value alongside each projected price."}), 400
    if not np.isfinite(quantity) or not 0 < quantity <= 10_000_000:
        return jsonify({"error": "Quantity must be a positive finite number of quintals."}), 400
    serializer = URLSafeTimedSerializer(app.secret_key, salt="annapurna-mandi-forecast-v1")
    token = body.get("history_token")
    request_identity = {
        "commodity": commodity, "state": state, "district": district,
        "market": market, "quantity_quintals": quantity,
    }
    try:
        if not token:
            if os.environ.get("VERCEL") and not os.environ.get("SECRET_KEY", "").strip():
                return jsonify({"error": "Set a stable SECRET_KEY in Vercel before requesting a forecast."}), 503
            commodity_id, state_id, district_id = resolve_market_ids(commodity, state, district, market)
            current_year = datetime.now().year
            first, _ = fetch_monthly_segment(
                commodity_id, state_id, district_id, market, current_year,
            )
            signed = serializer.dumps({
                **request_identity, "commodity_id": commodity_id,
                "state_id": state_id, "district_id": district_id,
                "report_year": current_year,
                "history": first.to_dict("records"),
            })
            return jsonify({
                "pending": True, "history_token": signed,
                "message": "The first half of this mandi's history is ready; loading the second half now.",
            }), 202

        try:
            saved = serializer.loads(token, max_age=900)
        except SignatureExpired:
            return jsonify({"error": "This forecast session expired. Start a new forecast."}), 400
        except BadSignature:
            return jsonify({"error": "The forecast session was invalid. Start a new forecast."}), 400
        if any(saved.get(key) != value for key, value in request_identity.items()):
            return jsonify({"error": "The selected market or quantity changed. Start a new forecast."}), 400
        second, _ = fetch_monthly_segment(
            saved["commodity_id"], saved["state_id"], saved["district_id"],
            market, saved["report_year"] - 2,
        )
        observations = pd.concat([
            pd.DataFrame(saved["history"]), second,
        ], ignore_index=True).drop_duplicates("month", keep="last")
        result = evaluate_and_forecast(
            observations, commodity=commodity, market=market, quantity_quintals=quantity,
        )
        return jsonify(result)
    except ForecastUnavailable as exc:
        return jsonify({"error": str(exc), "reason": "insufficient_forecast_evidence"}), 422
    except MarketHistoryError as exc:
        return jsonify({"error": str(exc), "reason": "market_history_unavailable"}), 503

# ── Profitability check ────────────────────────────────────────────────────────
@app.route("/api/profit", methods=["POST"])
def api_profit():
    body     = json_body()
    crop     = body.get("crop", "rice")
    try:
        land     = float(body.get("land",1))
        budget   = float(body.get("budget",50000))
        rainfall = float(body["rainfall"])
    except (KeyError, ValueError, TypeError):
        return jsonify({"error":"Land, budget and fetched local annual rainfall are required numeric values."}),400
    if not isinstance(crop, str) or crop not in cost_data or not all(np.isfinite(v) for v in (land, budget, rainfall)):
        return jsonify({"error":"Choose a supported crop and provide finite numeric inputs."}),400
    if not (0 < land <= 100 and budget > 0 and 0 <= rainfall <= 300):
        return jsonify({"error":"Land must be 0–100 acres, budget must be positive and scaled annual rainfall must be 0–300."}),400
    lang     = body.get("lang","English")

    result = analyze_farming(crop, land, budget, rainfall)
    best_c, best_score = best_crop(land, budget, rainfall)
    result["best_crop"]       = best_c
    result["best_crop_label"] = crop_name_for_lang(best_c, lang) if best_c else None
    result["best_score"]      = best_score
    result["msp_crop"]        = msp_data.get(crop, {})

    # ── Save to digital twin ───────────────────────────────────────────────────
    uid = current_user_id()
    if uid:
        save_profit_session(uid, crop, land, budget, rainfall, result)

    return jsonify(result)

# ── Model accuracies ───────────────────────────────────────────────────────────
@app.route("/api/accuracies")
def api_accuracies():
    return jsonify(accuracies)

# ── Crop prediction ────────────────────────────────────────────────────────────
@app.route("/api/predict", methods=["POST"])
def api_predict():
    if soil_clf is None:
        return jsonify({"error": "Soil model not ready (CSV missing)"}), 503
    body = json_body()
    try:
        values = {key: float(body[key]) for key in ("N", "P", "K", "ph", "temperature", "humidity", "rainfall")}
    except (KeyError, ValueError, TypeError):
        return jsonify({"error": "N, P, K, pH, temperature, humidity and planned-season rainfall are required numeric fields"}), 400
    candidates = _crop_predictions(values)
    if not isinstance(candidates, list):
        return candidates
    return jsonify({"top3": candidates[:3], "top_crop_raw": candidates[0]["crop"], "model_metrics": _public_model_metrics()})


def _public_model_metrics():
    return {k: v for k, v in soil_metrics.items() if k not in {"confusion_matrix", "classes", "class_support"}}


def _crop_predictions(values):
    ranges = {"N": (0, 140), "P": (5, 145), "K": (5, 205), "ph": (3.5, 9.94),
              "temperature": (8.8, 43.7), "humidity": (14.3, 100), "rainfall": (20.2, 298.6)}
    invalid = [name for name, value in values.items() if not np.isfinite(value) or not ranges[name][0] <= value <= ranges[name][1]]
    if invalid:
        return jsonify({"error": "Inputs outside training data range: " + ", ".join(invalid), "ranges": ranges}), 400
    columns = ["N", "P", "K", "ph", "temperature", "humidity", "rainfall"]
    sample = pd.DataFrame([[values[key] for key in columns]], columns=columns)
    support_point = soil_clf.annapurna_support_scaler.transform(sample)
    support_distance = float(soil_clf.annapurna_support_nn.kneighbors(support_point)[0][0, 0])
    if support_distance > soil_clf.annapurna_support_threshold:
        return jsonify({
            "error": "This combination of inputs is unlike the examples represented in the crop benchmark. No crop ranking was returned.",
            "reason": "outside_benchmark_support",
        }), 422
    probs = soil_clf.predict_proba(sample)[0]
    indices = probs.argsort()[-5:][::-1]
    return [{"crop": str(soil_clf.classes_[i]), "label": str(soil_clf.classes_[i]),
             # Random Forest vote shares are not calibrated field probabilities.
             "model_score": round(float(probs[i]) * 100, 1)} for i in indices]


@app.route("/api/model-evaluation")
def api_model_evaluation():
    return jsonify(soil_metrics)

# ── Soil recommendation — full NPK+ph model (Phase 0.2) ───────────────────────
@app.route("/api/soil-recommend", methods=["POST"])
def api_soil_recommend():
    """
    Accepts N, P, K, ph and optional temperature/humidity/rainfall.
    Returns top-5 crops from the full RandomForest classifier trained on
    Crop_recommendation.csv, plus profitability scores for each.
    """
    if soil_clf is None:
        return jsonify({"error": "Soil model not ready (CSV missing)"}), 503

    body = json_body()

    # All model features are explicit: do not fill unmeasured values with arbitrary defaults.
    try:
        values = {key: float(body[key]) for key in ("N", "P", "K", "ph", "temperature", "humidity", "rainfall")}
    except (KeyError, ValueError, TypeError):
        return jsonify({"error": "N, P, K, pH, temperature, humidity and planned-season rainfall are required numeric fields"}), 400
    lang = body.get("lang", "English")
    recommendations = _crop_predictions(values)
    if not isinstance(recommendations, list):
        return recommendations
    N, P, K, ph = (values[k] for k in ("N", "P", "K", "ph"))
    temp, humidity, rainfall = (values[k] for k in ("temperature", "humidity", "rainfall"))
    try:
        profit_rainfall = float(body["profit_rainfall"])
        land = float(body["land"])
        budget = float(body["budget"])
    except (KeyError, ValueError, TypeError):
        return jsonify({"error": "Fetched annual rainfall, land size and budget are required numeric values."}), 400
    if not all(np.isfinite(v) for v in (profit_rainfall, land, budget)) or not 0 <= profit_rainfall <= 300:
        return jsonify({"error": "Annual climate rainfall input must be between 0 and 3000 mm."}), 400
    if not (0 < land <= 100 and budget > 0):
        return jsonify({"error": "Land must be 0–100 acres and budget must be positive."}), 400
    rainfall_units = profit_rainfall
    land   = float(body.get("land", 1.0))
    budget = float(body.get("budget", 50000))

    from .profit_finder import analyze_farming
    ranked = []
    for candidate in recommendations:
        crop = candidate["crop"]
        profit_r  = analyze_farming(crop, land, budget, rainfall_units)
        ranked.append({
            "crop":            crop,
            "label":           crop_name_for_lang(crop, lang),
            "model_score":     candidate["model_score"],
            "cost":            profit_r["cost"],
            "revenue":         profit_r["revenue"],
            "profit":          profit_r["profit"],
            "adjusted_profit": profit_r["adjusted_profit"],
            "risk":            profit_r["risk"],
            "decision":        profit_r["decision"],
            "affordable":      profit_r["affordable"],
        })

    top_crop = ranked[0]["crop"] if ranked else "unknown"

    # Save soil scan to digital twin
    uid = current_user_id()
    if uid:
        save_soil_session(uid, N=N, P=P, K=K, ph=ph,
                          crop_season_rainfall=rainfall, temperature=temp, humidity=humidity,
                          recommended_crop=ranked[0]["crop"] if ranked else top_crop)

    return jsonify({
        "recommendations": ranked,
        "top_crop":         top_crop,
        "model_metrics":    _public_model_metrics(),
        "inputs":           {"N": N, "P": P, "K": K, "ph": ph,
                              "temperature": temp, "humidity": humidity,
                              "rainfall": rainfall},
    })

# ── Digital Twin dashboard data ────────────────────────────────────────────────
@app.route("/api/twin")
def api_twin():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401
    return jsonify(get_twin_summary(uid))

# ── Personalised crop recommendation (from twin history) ──────────────────────
@app.route("/api/twin/recommend")
def api_twin_recommend():
    """
    Returns the top recommended crop for the logged-in farmer based on their
    stored soil averages + typical rainfall, without needing them to fill any form.
    """
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401

    summary = get_twin_summary(uid)
    soil_h  = summary.get("soil_history", [])
    weather_h = summary.get("weather_history", [])

    if not soil_h and not weather_h:
        return jsonify({"message": "No history yet — use the soil and weather sections first!"})

    # A personalized prediction is only available when all measured model inputs
    # were saved together. Older rows intentionally do not get guessed defaults.
    complete_rows = [r for r in soil_h if all(
        r.get(key) is not None for key in
        ("N", "P", "K", "ph", "crop_season_rainfall", "temperature", "humidity")
    )]
    if not complete_rows:
        return jsonify({
            "message": "Your saved scans predate planned-season rainfall tracking. Run a new soil recommendation with local weather to enable a reliable farm twin recommendation."
        })

    latest = complete_rows[0]
    values = {key: float(latest[key]) for key in
              ("N", "P", "K", "ph", "temperature", "humidity")}
    values["rainfall"] = float(latest["crop_season_rainfall"])
    candidates = _crop_predictions(values)
    if not isinstance(candidates, list):
        return candidates
    best = candidates[0]

    profile = summary.get("profile", {})
    land = float(profile.get("land_size") or 1)
    budgets = [r["budget"] for r in summary.get("profit_history", []) if r.get("budget")]
    budget = float(sum(budgets) / len(budgets)) if budgets else 50000.0
    annual_values = [r["annual_rainfall"] for r in weather_h if r.get("annual_rainfall") is not None]
    annual_rainfall = float(sum(annual_values) / len(annual_values)) if annual_values else None
    analysis = analyze_farming(best["crop"], land, budget, annual_rainfall / 10) if annual_rainfall is not None else None

    return jsonify({
        "recommended_crop": best["crop"],
        "model_score":      best["model_score"],
        "analysis":          analysis,
        "based_on": {
            **values,
            "annual_rainfall_mm": annual_rainfall,
            "land": land, "budget": budget,
        },
    })

# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":

    start_scheduler()

    print("\nAnnapurna AI server starting")
    print("Open: http://localhost:5000\n")

    app.run(
        debug=os.environ.get("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"},
        port=5000,
        use_reloader=False
    )
