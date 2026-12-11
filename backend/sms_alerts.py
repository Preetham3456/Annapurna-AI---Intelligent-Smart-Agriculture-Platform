"""
sms_alerts.py — Annapurna AI Farm Weather Alert System
Sends Telegram alerts to farmers who connected their account via the website.
Farm location is taken from farm_profile (already saved by the farmer on web).
"""

import os
import requests
from datetime import datetime
from .database import get_db

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")


# ── Send to one farmer by their chat_id ───────────────────────────────────────
def send_telegram(chat_id: str, message: str) -> bool:
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": chat_id, "text": message, "parse_mode": "Markdown"},
            timeout=10,
        )
        print(f"[TELEGRAM → {chat_id}] {r.status_code}")
        return r.status_code == 200
    except Exception as e:
        print(f"[TELEGRAM ERROR → {chat_id}] {e}")
        return False


# ── Get all farmers who connected Telegram + have a farm location ──────────────
def _get_active_users():
    conn = get_db()
    rows = conn.execute("""
        SELECT u.id, u.name, u.telegram_chat_id,
               fp.lat, fp.lon, fp.location_label
        FROM   users u
        JOIN   farm_profile fp ON fp.user_id = u.id
        WHERE  u.telegram_chat_id IS NOT NULL
        AND    u.telegram_alerts  = 1
        AND    fp.lat  IS NOT NULL
        AND    fp.lon  IS NOT NULL
    """).fetchall()
    conn.close()
    return rows


# ══════════════════════════════════════════════════════════════════════════════
# WEATHER FETCHER
# ══════════════════════════════════════════════════════════════════════════════

def fetch_weather(lat: float, lon: float) -> dict:
    try:
        resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat, "longitude": lon,
                "timezone": "Asia/Kolkata", "forecast_days": 2,
                "current": "temperature_2m,relative_humidity_2m,rain,weather_code,wind_speed_10m,uv_index",
                "daily":   "precipitation_sum,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max,wind_speed_10m_max",
            },
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[Weather fetch failed lat={lat} lon={lon}] {e}")
        return {}


def _get(data, *keys, default=None):
    for k in keys:
        if data is None: return default
        if isinstance(k, int):
            data = data[k] if isinstance(data, list) and len(data) > k else None
        else:
            data = data.get(k) if isinstance(data, dict) else None
    return data if data is not None else default


# ══════════════════════════════════════════════════════════════════════════════
# ALERT ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def check_alerts(weather: dict) -> list:
    alerts = []
    if not weather: return alerts

    cur        = weather.get("current", {})
    daily      = weather.get("daily",   {})
    temp_now   = cur.get("temperature_2m")
    humidity   = cur.get("relative_humidity_2m")
    max_wind   = _get(daily, "wind_speed_10m_max",  0, default=0) or 0
    rain_today = _get(daily, "precipitation_sum",   0, default=0) or 0
    rain_tmrw  = _get(daily, "precipitation_sum",   1, default=0) or 0
    max_t      = _get(daily, "temperature_2m_max",  0, default=0) or 0
    min_t      = _get(daily, "temperature_2m_min",  0, default=0) or 0
    uv_max     = _get(daily, "uv_index_max",        0, default=0) or 0
    peak_rain  = max(rain_today, rain_tmrw)

    if peak_rain >= 30:
        alerts.append({"type": "heavy_rain", "message": (
            f"🌧️ *Heavy Rainfall Warning* {'🔴 CRITICAL' if peak_rain >= 65 else '🟠 HIGH'}\n\n"
            f"Expected: *{peak_rain:.0f} mm*\n\n⚠️ Action needed:\n"
            f"• Avoid spraying and field operations\n• Clear drainage channels\n"
            f"• Protect harvested produce & stored grain\n• Support tall/fruiting crops\n\n"
            f"_— Annapurna AI Farm Alerts_"
        )})

    if max_t >= 38 and rain_today < 2:
        alerts.append({"type": "heatwave", "message": (
            f"🔥 *Heatwave Alert* 🔴 HIGH\n\nMax temp: *{max_t}°C* | Rain: *{rain_today:.0f} mm*\n\n"
            f"⚠️ Action needed:\n• Irrigate before 9 AM\n• Mulch soil to retain moisture\n"
            f"• Shade sensitive/nursery crops\n• Avoid transplanting today\n\n"
            f"_— Annapurna AI Farm Alerts_"
        )})

    if min_t <= 5:
        alerts.append({"type": "frost", "message": (
            f"🥶 *Frost Warning* 🔴 HIGH\n\nTonight's minimum: *{min_t}°C*\n\n"
            f"⚠️ Action needed:\n• Cover sensitive crops with cloth/plastic\n"
            f"• Irrigate before sunset\n• Move seedlings indoors\n\n"
            f"_— Annapurna AI Farm Alerts_"
        )})

    if humidity and humidity >= 85 and temp_now and temp_now >= 22:
        alerts.append({"type": "humidity", "message": (
            f"🦠 *Disease Risk Alert* 🟡 MEDIUM\n\nHumidity: *{humidity}%* | Temp: *{temp_now}°C*\n\n"
            f"⚠️ High blight/mildew/rust risk:\n• Inspect leaves for spots or mould\n"
            f"• Consider preventive fungicide spray\n\n_— Annapurna AI Farm Alerts_"
        )})

    if max_wind >= 45:
        alerts.append({"type": "strong_wind", "message": (
            f"💨 *Strong Wind Alert* 🟡 MEDIUM\n\nExpected: *{max_wind:.0f} km/h*\n\n"
            f"⚠️ Action needed:\n• Secure shade nets, trellises\n"
            f"• Delay pesticide/fertiliser spraying\n\n_— Annapurna AI Farm Alerts_"
        )})

    if uv_max >= 10:
        alerts.append({"type": "uv", "message": (
            f"☀️ *Extreme UV Alert* 🟡 MEDIUM\n\nUV Index: *{uv_max:.0f}*\n\n"
            f"⚠️ Avoid fieldwork between 11 AM – 3 PM\n\n_— Annapurna AI Farm Alerts_"
        )})

    return alerts


# ══════════════════════════════════════════════════════════════════════════════
# MORNING SUMMARY
# ══════════════════════════════════════════════════════════════════════════════

WEATHER_CODE_MAP = {
    range(0,1):"☀️ Clear sky", range(1,4):"🌤️ Partly cloudy",
    range(45,49):"🌫️ Foggy",   range(51,57):"🌦️ Drizzle",
    range(61,67):"🌧️ Rainy",   range(71,78):"❄️ Snowfall",
    range(80,83):"🌦️ Rain showers", range(95,96):"⛈️ Thunderstorm",
}

def _weather_desc(code):
    for r, desc in WEATHER_CODE_MAP.items():
        if code in r: return desc
    return "🌡️ Mixed conditions"


def build_morning_summary(weather: dict, first_name: str, location: str) -> str:
    daily    = weather.get("daily",   {})
    cur      = weather.get("current", {})
    max_t    = _get(daily, "temperature_2m_max",            0, default="?")
    min_t    = _get(daily, "temperature_2m_min",            0, default="?")
    rain     = _get(daily, "precipitation_sum",             0, default=0) or 0
    rain_pct = _get(daily, "precipitation_probability_max", 0, default=0) or 0
    humidity = cur.get("relative_humidity_2m", "?")
    wind     = cur.get("wind_speed_10m", "?")
    w_desc   = _weather_desc(cur.get("weather_code", 0))

    if rain > 25:                                               tip = "🚫 Avoid spraying and field operations today."
    elif rain_pct < 20 and isinstance(max_t,(int,float)) and max_t > 30: tip = "✅ Good day for fieldwork. Irrigate early."
    elif isinstance(humidity,(int,float)) and humidity > 82:  tip = "⚠️ High humidity — watch for fungal disease."
    elif isinstance(min_t,(int,float)) and min_t < 10:        tip = "🧥 Cold morning — protect cold-sensitive crops."
    elif isinstance(max_t,(int,float)) and max_t >= 38:       tip = "🔥 Hot day — irrigate early and mulch soil."
    else:                                                       tip = "✅ Good farming conditions today."

    return (
        f"🌾 Good morning, {first_name}!\n"
        f"📅 {datetime.now().strftime('%d %b %Y')} | 📍 {location}\n\n"
        f"Today's Weather:\n{w_desc}\n"
        f"🌡️  {min_t}°C – {max_t}°C\n"
        f"🌧️  Rain: {rain:.0f} mm ({rain_pct}% chance)\n"
        f"💧  Humidity: {humidity}%\n"
        f"💨  Wind: {wind} km/h\n\n"
        f"💡 Farm Tip: {tip}\n\n"
        f"_— Annapurna AI: Intelligence in every Harvest!_ 🌾"
    )


# ══════════════════════════════════════════════════════════════════════════════
# SCHEDULER JOBS
# ══════════════════════════════════════════════════════════════════════════════

def run_alert_checks():
    print(f"[Alerts] {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    users = _get_active_users()
    print(f"[Alerts] {len(users)} farmers")
    for user in users:
        try:
            alerts = check_alerts(fetch_weather(user["lat"], user["lon"]))
            for alert in alerts:
                send_telegram(user["telegram_chat_id"], alert["message"])
                print(f"  📲 {alert['type']} → {user['name']}")
        except Exception as e:
            print(f"  ❌ {user['name']}: {e}")


def run_morning_summary():
    print(f"[Summary] {datetime.now().strftime('%H:%M')}")
    users = _get_active_users()
    for user in users:
        try:
            weather  = fetch_weather(user["lat"], user["lon"])
            location = user["location_label"] or "your farm"
            msg      = build_morning_summary(weather, user["name"].split()[0], location)
            send_telegram(user["telegram_chat_id"], msg)
            print(f"  🌅 → {user['name']}")
        except Exception as e:
            print(f"  ❌ {user['name']}: {e}")
