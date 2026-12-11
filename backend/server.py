"""
Smart Farming — Flask backend (with Digital Twin + Auth)
Run: python server.py
Then open: http://localhost:5000
"""

import os, json, secrets, re, smtplib
from email.message import EmailMessage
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

from .translations import translations, t
from .weather_advisor import get_weather_advisory_by_coords, weather_description
from .database import init_db, get_db
from .digital_twin import (
    save_soil_session,
    save_weather_session, save_harvest_outcome, save_price_forecast,
    update_farm_profile, get_twin_summary
)
from .scheduler import start_scheduler
from .market_data import fetch_mandi_prices
from .agmarknet_history import fetch_monthly_segment, resolve_market_ids, MarketHistoryError
from .price_forecast import evaluate_and_forecast, ForecastUnavailable
from .crop_suitability import CropEvidenceUnavailable, load_crop_model, recommend_crops
from .location_service import reverse_farm_location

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


@app.before_request
def require_login_for_app_features():
    """Keep the home/auth/bootstrap routes public; require a farmer session for features."""
    path = request.path
    if (not path.startswith("/api/")
            or path in {"/api/translations", "/api/integrations", "/api/contact", "/api/translate"}
            or path.startswith("/api/auth/")
            or path.startswith("/api/otp/")):
        return None
    if not session.get("user_id"):
        return jsonify({"error": "Sign in to use Annapurna AI features.", "login_url": "/login"}), 401
    return None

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
        "contact_email_configured": bool(
            os.environ.get("CONTACT_RECIPIENT_EMAIL", "").strip()
            and os.environ.get("SMTP_HOST", "").strip()
            and os.environ.get("SMTP_USER", "").strip()
            and os.environ.get("SMTP_PASSWORD", "").strip()
        ),
        "mandi_source": "AGMARKNET / data.gov.in via free independent mirror",
    })


@app.route("/api/contact", methods=["POST"])
def api_contact():
    """Deliver the public contact form through configured SMTP without exposing settings."""
    body = json_body()
    if str(body.get("website", "")).strip():
        return jsonify({"message": "Thank you. Your message has been received."}), 200
    name = str(body.get("name", "")).strip()
    sender_email = str(body.get("email", "")).strip()
    mobile = str(body.get("mobile", "")).strip()
    topic = str(body.get("topic", "")).strip()
    message = str(body.get("message", "")).strip()
    topics = {
        "Crop suitability", "Weather advisory", "Mandi prices", "Farm Twin or account",
        "Website issue", "Project or academic question", "Other",
    }
    if not name or len(name) > 100:
        return jsonify({"error": "Enter your name (up to 100 characters)."}), 400
    email_pattern = r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*\.[A-Za-z]{2,}"
    if len(sender_email) > 254 or not re.fullmatch(email_pattern, sender_email):
        return jsonify({"error": "Enter a valid email address with a domain such as gmail.com or yahoo.com."}), 400
    if not re.fullmatch(r"[0-9]{10}", mobile):
        return jsonify({"error": "Enter a valid 10-digit mobile number without a country code."}), 400
    if topic not in topics:
        return jsonify({"error": "Choose a topic from the list."}), 400
    if not 20 <= len(message) <= 5000:
        return jsonify({"error": "Message must be between 20 and 5,000 characters."}), 400

    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_password = os.environ.get("SMTP_PASSWORD", "").strip()
    recipient = os.environ.get("CONTACT_RECIPIENT_EMAIL", "").strip()
    if not all((smtp_host, smtp_user, smtp_password, recipient)):
        return jsonify({"error": "Contact email delivery is not configured yet. Please try again later."}), 503

    email = EmailMessage()
    email["Subject"] = f"Annapurna AI contact form: {topic}"
    email["From"] = os.environ.get("CONTACT_FROM_EMAIL", "").strip() or smtp_user
    email["To"] = recipient
    email["Reply-To"] = sender_email
    email.set_content(f"Name: {name}\nReply email: {sender_email}\nMobile number: {mobile}\nTopic: {topic}\n\n{message}")
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
        with smtplib.SMTP(smtp_host, port, timeout=12) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(smtp_user, smtp_password)
            smtp.send_message(email)
    except Exception:
        app.logger.exception("Contact email delivery failed")
        return jsonify({"error": "We could not send your message right now. Please try again later."}), 503
    return jsonify({"message": "Thanks for your message. We’ll get in touch within 2 days."}), 200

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
                                "city": name or label.split(",")[0], "country": country,
                                "state": str(r.get("admin1") or "").strip(),
                                "district": str(r.get("admin2") or r.get("admin3") or "").strip()})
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
        current = result.get("current")
        normals = result.get("normals")
        monthly = normals.get("monthly") if isinstance(normals, dict) else None
        missing = []
        if not isinstance(current, dict):
            missing.append("current conditions")
        if not isinstance(monthly, dict) or not monthly:
            missing.append("monthly climate normals")
        if not isinstance(result.get("advisory"), list):
            missing.append("advisory")
        if missing:
            return jsonify({
                "success": False,
                "error": "Weather provider response is incomplete: missing " + ", ".join(missing) + ".",
            }), 502
        result["current"]["weather_desc"] = weather_description(
            result["current"].get("weather_code", 0)
        )
        region = reverse_farm_location(lat, lon)
        if region:
            result["farm_location"] = region
        result["weather_token"] = URLSafeTimedSerializer(
            app.secret_key, salt="annapurna-seasonal-weather-v1"
        ).dumps({"lat": lat, "lon": lon, "monthly": monthly})
        farm_label = (region or {}).get("label") or city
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
                location_label  = farm_label,
            )
            update_farm_profile(uid, location_label=farm_label, lat=lat, lon=lon)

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
        save_price_forecast(
            current_user_id(), commodity=commodity, state=state, district=district,
            market=market, quantity_quintals=quantity, history=result["history"],
            forecast=result["forecast"], backtest=result["backtest"],
        )
        return jsonify(result)
    except ForecastUnavailable as exc:
        return jsonify({"error": str(exc), "reason": "insufficient_forecast_evidence"}), 422
    except MarketHistoryError as exc:
        return jsonify({"error": str(exc), "reason": "market_history_unavailable"}), 503

# ── Model accuracies ───────────────────────────────────────────────────────────
@app.route("/api/accuracies")
def api_accuracies():
    try:
        model = load_crop_model()
        return jsonify({"model_name": model["model_name"], "model_version": model["model_version"],
                        "evaluation": model["evaluation"], "training_period": model["training_period"],
                        "reference_period": model["reference_period"],
                        "supported_states": model["supported_states"],
                        "supported_crops": [model["crop_profiles"][c]["name"] for c in model["supported_crop_codes"]],
                        "limitations": model["limitations"]})
    except CropEvidenceUnavailable as exc:
        return jsonify({"error": str(exc)}), 503


@app.route("/api/model-evaluation")
def api_model_evaluation():
    return api_accuracies()

# ── Soil recommendation — full NPK+ph model (Phase 0.2) ───────────────────────
@app.route("/api/soil-recommend", methods=["POST"])
def api_soil_recommend():
    body = json_body()
    try:
        values = {key: float(body[key]) for key in ("N", "P", "K", "ph")}
    except (KeyError, ValueError, TypeError):
        return jsonify({"error": "Enter measured N, P, K and soil pH values."}), 400
    location = body.get("location")
    water_source = body.get("water_source")
    if water_source not in {"rain-fed", "canal", "borewell", "tank", "other"}:
        return jsonify({"error": "Choose a valid water source for this farm record."}), 400
    if not isinstance(location, dict):
        return jsonify({"error": "Choose a farm location and fetch its weather before requesting crops."}), 400
    try:
        lat, lon = float(location["lat"]), float(location["lon"])
        planting_month, harvest_month = int(body["planting_month"]), int(body["harvest_month"])
    except (KeyError, ValueError, TypeError):
        return jsonify({"error": "Farm coordinates and planting/harvest months are required."}), 400
    if (not np.isfinite(lat) or not np.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180
            or not 1 <= planting_month <= 12 or not 1 <= harvest_month <= 12):
        return jsonify({"error": "Farm coordinates or planting/harvest months are invalid."}), 400
    try:
        units = body["npk_units"]
        statuses = body.get("npk_status", {})
        if (not isinstance(units, dict) or any(units.get(k) not in {"kg/ha", "mg/kg", "ppm"} for k in ("N", "P", "K"))
                or not isinstance(statuses, dict)
                or any(statuses.get(k, "not_reported") not in {"not_reported", "low", "medium", "high"} for k in ("N", "P", "K"))):
            raise ValueError
    except (KeyError, ValueError, TypeError):
        return jsonify({"error": "Choose the reported unit for each N, P and K result. Lab ratings are optional; select them only if printed on your report."}), 400

    serializer = URLSafeTimedSerializer(app.secret_key, salt="annapurna-seasonal-weather-v1")
    try:
        weather = serializer.loads(body.get("weather_token", ""), max_age=86400)
    except (BadSignature, SignatureExpired, TypeError):
        return jsonify({"error": "Fetch Weather Advisory for this location again before recommending crops."}), 400
    if abs(float(weather.get("lat", 999)) - lat) > .01 or abs(float(weather.get("lon", 999)) - lon) > .01:
        return jsonify({"error": "The saved weather belongs to a different location. Fetch weather for the selected farm."}), 400
    monthly = weather.get("monthly")
    if not isinstance(monthly, dict):
        return jsonify({"error": "The weather snapshot is incomplete. Fetch local weather again."}), 400

    months = []
    cursor = planting_month
    for _ in range(12):
        months.append(cursor)
        if cursor == harvest_month:
            break
        cursor = cursor % 12 + 1
    if months[-1] != harvest_month:
        return jsonify({"error": "Choose valid planting and harvest months."}), 400
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    climate_rows = [monthly.get(month_names[m - 1]) for m in months]
    if any(not isinstance(row, dict) for row in climate_rows):
        return jsonify({"error": "The selected season does not have complete local climate normals."}), 422
    try:
        rainfall_values = [float(row["avg_monthly_rainfall"]) for row in climate_rows]
        temperature_values = [(float(row["avg_temp"]), float(row["temp_days"])) for row in climate_rows]
        humidity_values = [(float(row["avg_humidity"]), float(row["humidity_days"])) for row in climate_rows]
        rainfall = sum(rainfall_values)
        temp = sum(x * w for x, w in temperature_values) / sum(w for _, w in temperature_values)
        humidity = sum(x * w for x, w in humidity_values) / sum(w for _, w in humidity_values)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return jsonify({"error": "The selected season does not have complete local climate normals."}), 422

    region = reverse_farm_location(lat, lon)
    if not region:
        region = {"state": location.get("state", ""), "district": location.get("district", ""),
                  "country": location.get("country", "India"), "label": str(location.get("label", ""))}
    state_name, district_name = str(region.get("state", "")).strip(), str(region.get("district", "")).strip()
    if not state_name:
        return jsonify({"error": "Could not verify the farm state from its coordinates. Search and select the farm location again."}), 422
    location_label = str(region.get("label") or location.get("label", "")).strip()[:180]
    values.update({"temperature": temp, "humidity": humidity, "rainfall": rainfall,
                   "lat": lat, "lon": lon})
    units_json = json.dumps(units, sort_keys=True)
    statuses_json = json.dumps({key: statuses.get(key, "not_reported") for key in ("N", "P", "K")}, sort_keys=True)
    values["npk_units_json"] = units_json
    summary = get_twin_summary(current_user_id())
    try:
        result = recommend_crops(
            state=state_name, district=district_name, inputs=values,
            planting_month=planting_month, harvest_month=harvest_month,
            water_source=water_source,
            harvest_history=summary.get("harvest_history", []),
            soil_history=summary.get("soil_history", []),
        )
    except CropEvidenceUnavailable as exc:
        return jsonify({"error": str(exc), "reason": "insufficient_crop_evidence"}), 422

    uid = current_user_id()
    if uid:
        top = result["recommendations"][0]["crop"] if result["recommendations"] else None
        save_soil_session(
            uid, N=values["N"], P=values["P"], K=values["K"], ph=values["ph"],
            crop_season_rainfall=rainfall, temperature=temp, humidity=humidity,
            location_label=location_label, lat=lat, lon=lon,
            planting_month=planting_month, harvest_month=harvest_month,
            water_source=water_source, recommendations_json=json.dumps(result["recommendations"], ensure_ascii=False),
            model_version=result["model"]["version"], recommended_crop=top,
            npk_units_json=units_json, npk_status_json=statuses_json,
        )
        update_farm_profile(uid, location_label=location_label, lat=lat, lon=lon)
    result["inputs_used"].update({"N": values["N"], "P": values["P"], "K": values["K"],
                                  "npk_units": units, "npk_lab_status": statuses,
                                  "pH": values["ph"], "seasonal_temperature_c": temp,
                                  "seasonal_humidity_percent": humidity,
                                  "planned_season_rainfall_mm": rainfall,
                                  "planting_month": planting_month, "harvest_month": harvest_month})
    return jsonify(result)

# ── Digital Twin dashboard data ────────────────────────────────────────────────
@app.route("/api/twin")
def api_twin():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401
    return jsonify(get_twin_summary(uid))


@app.route("/api/twin/harvest", methods=["POST"])
def api_twin_harvest():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Sign in to save a harvest record."}), 401
    body = json_body()
    crop = body.get("crop")
    try:
        crop_year = int(body["crop_year"])
        planting_month = int(body["planting_month"])
        harvest_month = int(body["harvest_month"])
        water_source = body["water_source"]
        area = float(body["area_acres"])
        quantity = float(body["quantity_quintals"])
        sale_price = float(body["sale_price_per_quintal"])
        total_cost = None if body.get("total_cost") in (None, "") else float(body["total_cost"])
        soil_scan_id = None if body.get("soil_scan_id") in (None, "") else int(body["soil_scan_id"])
    except (KeyError, ValueError, TypeError):
        return jsonify({"error": "Enter crop year, planting and harvest months, area, harvested quantity, and actual sale price."}), 400
    if (not isinstance(crop, str) or not re.fullmatch(r"[\w\s()./'-]{1,80}", crop.strip(), re.UNICODE)
            or not 2000 <= crop_year <= datetime.now().year
            or not 1 <= planting_month <= 12 or not 1 <= harvest_month <= 12
            or water_source not in {"rain-fed", "canal", "borewell", "tank", "other"}
            or not all(np.isfinite(v) for v in (area, quantity, sale_price))
            or not 0 < area <= 10000 or quantity < 0 or sale_price < 0
            or (total_cost is not None and (not np.isfinite(total_cost) or total_cost < 0))):
        return jsonify({"error": "Harvest details are outside the supported ranges."}), 400

    summary = get_twin_summary(uid)
    profile = summary.get("profile", {})
    latest_soil = next(iter(summary.get("soil_history", [])), {})
    if soil_scan_id is not None:
        conn = get_db()
        owned_scan = conn.execute(
            "SELECT id, location_label, lat, lon FROM soil_history WHERE id=? AND user_id=?", (soil_scan_id, uid)
        ).fetchone()
        conn.close()
        if not owned_scan:
            return jsonify({"error": "Choose one of your own saved soil recommendations."}), 400
        linked_scan_id = soil_scan_id
        linked_scan = dict(owned_scan)
    else:
        linked_scan_id = None
        linked_scan = {}

    gross_revenue = quantity * sale_price
    save_harvest_outcome(uid,
        crop_year=crop_year, crop=crop.strip(), planting_month=planting_month,
        harvest_month=harvest_month,
        location_label=linked_scan.get("location_label") or profile.get("location_label") or latest_soil.get("location_label") or "",
        lat=linked_scan.get("lat") if linked_scan.get("lat") is not None else (profile.get("lat") if profile.get("lat") is not None else latest_soil.get("lat")),
        lon=linked_scan.get("lon") if linked_scan.get("lon") is not None else (profile.get("lon") if profile.get("lon") is not None else latest_soil.get("lon")),
        water_source=water_source, area_acres=area,
        quantity_quintals=quantity,
        yield_quintals_per_acre=quantity / area,
        sale_price_per_quintal=sale_price, gross_revenue=gross_revenue,
        total_cost=total_cost, net_revenue=gross_revenue - total_cost if total_cost is not None else None,
        soil_scan_id=linked_scan_id,
    )
    return jsonify({
        "success": True, "crop": crop.strip(),
        "yield_quintals_per_acre": round(quantity / area, 2),
        "gross_revenue": round(gross_revenue, 2),
        "net_revenue": round(gross_revenue - total_cost, 2) if total_cost is not None else None,
    })

# ── Personalised crop recommendation (from twin history) ──────────────────────
@app.route("/api/twin/recommend")
def api_twin_recommend():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401
    summary = get_twin_summary(uid)
    complete_rows = [row for row in summary.get("soil_history", []) if all(
        row.get(key) is not None for key in
        ("N", "P", "K", "ph", "crop_season_rainfall", "temperature", "humidity",
         "planting_month", "harvest_month", "water_source")
    )]
    if not complete_rows:
        return jsonify({"message": "Save a crop recommendation with measured soil, weather, season, water source and NPK units to start your Farm Twin."}), 422
    latest = complete_rows[0]
    try:
        units = json.loads(latest.get("npk_units_json") or "{}")
        statuses = json.loads(latest.get("npk_status_json") or "{}")
        values_npk_units = json.dumps(units, sort_keys=True)
        location = reverse_farm_location(float(latest["lat"]), float(latest["lon"]))
        if not location:
            raise CropEvidenceUnavailable("Could not verify the saved farm location. Refresh its weather and save a new crop screen.")
        result = recommend_crops(
            state=location.get("state", ""), district=location.get("district", ""),
            inputs={"N": float(latest["N"]), "P": float(latest["P"]), "K": float(latest["K"]),
                    "ph": float(latest["ph"]), "temperature": float(latest["temperature"]),
                    "humidity": float(latest["humidity"]), "rainfall": float(latest["crop_season_rainfall"]),
                    "npk_units_json": values_npk_units,
                    "lat": float(latest["lat"]), "lon": float(latest["lon"])},
            planting_month=int(latest["planting_month"]), harvest_month=int(latest["harvest_month"]),
            water_source=latest["water_source"], harvest_history=summary.get("harvest_history", []),
            soil_history=summary.get("soil_history", []),
        )
    except (CropEvidenceUnavailable, ValueError, TypeError, json.JSONDecodeError) as exc:
        return jsonify({"error": str(exc), "reason": "farm_twin_recommendation_unavailable"}), 422
    result["farm_twin"] = {"using_saved_soil_scan_id": latest.get("id"),
                           "saved_location": location,
                           "npk_units": units, "npk_lab_status": statuses,
                           "harvest_records_available": len(summary.get("harvest_history", []))}
    return jsonify(result)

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
