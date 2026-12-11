# -----------------------------
# WEATHER ADVISOR
# Uses Open-Meteo — no API key needed
# Now accepts lat/lon directly (no hardcoded city list)
# -----------------------------

import requests
import calendar
from datetime import datetime, timedelta
from math import isfinite


# -----------------------------
# FETCH CURRENT LIVE WEATHER
# -----------------------------

def get_current_weather(lat, lon):
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude":  lat,
        "longitude": lon,
        "current":   "temperature_2m,relative_humidity_2m,precipitation,weather_code",
        "timezone":  "auto",
    }
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("current") if isinstance(payload, dict) else None
        required = ("temperature_2m", "relative_humidity_2m", "precipitation", "weather_code")
        if not isinstance(data, dict) or any(data.get(key) is None for key in required):
            return {"success": False, "error": "The weather provider returned incomplete current conditions."}
        try:
            numeric = {key: float(data[key]) for key in required}
        except (TypeError, ValueError):
            return {"success": False, "error": "The weather provider returned invalid current conditions."}
        if (not all(isfinite(value) for value in numeric.values())
                or not -90 <= numeric["temperature_2m"] <= 60
                or not 0 <= numeric["relative_humidity_2m"] <= 100
                or numeric["precipitation"] < 0):
            return {"success": False, "error": "The weather provider returned out-of-range current conditions."}
        return {
            "temp":         round(numeric["temperature_2m"], 1),
            "humidity":     round(numeric["relative_humidity_2m"], 1),
            "rainfall_mm":  round(numeric["precipitation"], 2),
            "weather_code": int(numeric["weather_code"]),
            "success":      True,
        }
    except requests.Timeout:
        return {"success": False, "error": "The live weather provider timed out. Please try again shortly."}
    except requests.RequestException:
        return {"success": False, "error": "The live weather provider is unavailable. Please try again shortly."}
    except (ValueError, TypeError, KeyError):
        return {"success": False, "error": "The live weather provider returned unreadable data."}


# -----------------------------
# FETCH CLIMATE NORMALS
# -----------------------------

def get_climate_normals(lat, lon):
    url = "https://archive-api.open-meteo.com/v1/archive"

    end_date   = datetime.now() - timedelta(days=5)
    start_date = end_date.replace(year=end_date.year - 10)

    params = {
        "latitude":   lat,
        "longitude":  lon,
        "start_date": start_date.strftime("%Y-%m-%d"),
        "end_date":   end_date.strftime("%Y-%m-%d"),
        "daily":      "temperature_2m_mean,relative_humidity_2m_mean,precipitation_sum",
        "timezone":   "auto",
    }

    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        daily = resp.json().get("daily", {})

        times      = daily.get("time", [])
        temps      = daily.get("temperature_2m_mean", [])
        humidities = daily.get("relative_humidity_2m_mean", [])
        rainfalls  = daily.get("precipitation_sum", [])

        month_data = {m: {"temp": [], "humidity": [], "rainfall": [], "rainfall_by_year": {}, "rainfall_days_by_year": {}} for m in range(1, 13)}

        for i, date_str in enumerate(times):
            month = int(date_str[5:7])
            if temps[i]      is not None: month_data[month]["temp"].append(temps[i])
            if humidities[i] is not None: month_data[month]["humidity"].append(humidities[i])
            if rainfalls[i] is not None:
                month_data[month]["rainfall"].append(rainfalls[i])
                year = int(date_str[:4])
                month_data[month]["rainfall_by_year"][year] = (
                    month_data[month]["rainfall_by_year"].get(year, 0.0) + float(rainfalls[i])
                )
                month_data[month]["rainfall_days_by_year"][year] = (
                    month_data[month]["rainfall_days_by_year"].get(year, 0) + 1
                )

        normals = {}
        month_names = ["Jan","Feb","Mar","Apr","May","Jun",
                       "Jul","Aug","Sep","Oct","Nov","Dec"]

        for m in range(1, 13):
            d = month_data[m]
            monthly_rain_totals = [
                total for year, total in d["rainfall_by_year"].items()
                if d["rainfall_days_by_year"].get(year) == calendar.monthrange(year, m)[1]
            ]
            normals[month_names[m - 1]] = {
                "avg_temp":     round(sum(d["temp"])     / len(d["temp"]),     1) if d["temp"]     else None,
                "avg_humidity": round(sum(d["humidity"]) / len(d["humidity"]), 1) if d["humidity"] else None,
                "avg_rainfall": round(sum(d["rainfall"]) / len(d["rainfall"]), 1) if d["rainfall"] else None,
                "avg_monthly_rainfall": round(sum(monthly_rain_totals) / len(monthly_rain_totals), 1) if monthly_rain_totals else None,
                "temp_days": len(d["temp"]),
                "humidity_days": len(d["humidity"]),
            }

        all_temps      = [v for m in month_data.values() for v in m["temp"]]
        all_humidities = [v for m in month_data.values() for v in m["humidity"]]
        all_rainfalls  = [v for m in month_data.values() for v in m["rainfall"]]

        # The archive covers roughly ten years. Convert its full-period total
        # to a per-year mean in millimetres. The old code divided by 10 twice,
        # so displayed rainfall was ten times too low.
        period_years = max((end_date - start_date).days / 365.2425, 1.0)
        annual_rainfall_mm = round(sum(all_rainfalls) / period_years, 0)

        return {
            "success":             True,
            "monthly":             normals,
            "annual_avg_temp":     round(sum(all_temps)      / len(all_temps),      1),
            "annual_avg_humidity": round(sum(all_humidities) / len(all_humidities), 1),
            "annual_rainfall_mm":  round(annual_rainfall_mm, 0),
        }

    except requests.Timeout:
        return {"success": False, "error": "The climate normals provider timed out. Please try again shortly."}
    except requests.RequestException:
        return {"success": False, "error": "The climate normals provider is unavailable. Please try again shortly."}
    except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError):
        return {"success": False, "error": "The climate normals provider returned incomplete or unreadable data."}


# -----------------------------
# WEATHER CODE → DESCRIPTION
# -----------------------------

def weather_description(code):
    if code == 0:               return "☀️ Clear sky"
    elif code in [1, 2, 3]:    return "🌤️ Partly cloudy"
    elif code in [45, 48]:     return "🌫️ Foggy"
    elif code in [51, 53, 55]: return "🌦️ Drizzle"
    elif code in [61, 63, 65]: return "🌧️ Rain"
    elif code in [71, 73, 75]: return "❄️ Snow"
    elif code in [80, 81, 82]: return "🌧️ Rain showers"
    elif code in [95, 96, 99]: return "⛈️ Thunderstorm"
    else:                      return "🌡️ Mixed conditions"


# -----------------------------
# GENERATE FARMING ADVISORY
# -----------------------------

def generate_advisory(current, normals, city):
    alerts    = []
    positives = []

    month_name = datetime.now().strftime("%b")
    norm       = normals.get("monthly", {}).get(month_name, {})

    if not norm:
        return ["⚠️ Climate data unavailable for this month."]

    norm_temp     = norm.get("avg_temp")
    norm_humidity = norm.get("avg_humidity")
    norm_rain     = norm.get("avg_rainfall")

    if norm_temp:
        diff = current["temp"] - norm_temp
        if diff > 3:
            alerts.append(f"🌡️ Temperature is {diff:.1f}°C above the {month_name} average ({norm_temp}°C). Heat stress risk for most crops.")
        elif diff < -3:
            alerts.append(f"🌡️ Temperature is {abs(diff):.1f}°C below the {month_name} average ({norm_temp}°C). Cold stress possible.")
        else:
            positives.append(f"✅ Temperature ({current['temp']}°C) is normal for {month_name}.")

    if norm_humidity:
        diff = current["humidity"] - norm_humidity
        if diff > 15:
            alerts.append(f"💧 Humidity ({current['humidity']}%) is much higher than usual ({norm_humidity}%). Fungal disease risk is elevated.")
        elif diff < -15:
            alerts.append(f"💧 Humidity ({current['humidity']}%) is much lower than usual ({norm_humidity}%). Irrigation may be needed.")
        else:
            positives.append(f"✅ Humidity ({current['humidity']}%) is normal for {month_name}.")

    if norm_rain is not None:
        rain_today = current["rainfall_mm"]
        if rain_today > norm_rain * 3 and rain_today > 10:
            alerts.append(f"🌧️ Heavy rainfall today ({rain_today} mm) vs normal daily avg ({norm_rain} mm). Waterlogging risk — avoid sowing.")
        elif rain_today == 0 and norm_rain > 3:
            alerts.append(f"☀️ No rainfall today. Normal for {month_name} is {norm_rain} mm/day. Ensure irrigation is active.")
        else:
            positives.append(f"✅ Rainfall is within normal range for {month_name}.")

    messages = alerts + positives
    if not messages:
        messages = ["✅ Weather conditions are normal. Good time for regular farming activities."]

    return messages


# -----------------------------
# MAIN ENTRY POINT — accepts lat/lon directly
# -----------------------------

def get_weather_advisory_by_coords(lat, lon, city_label="Location"):
    current = get_current_weather(lat, lon)
    if not current["success"]:
        return {"success": False, "error": f"Live weather fetch failed: {current['error']}"}

    normals = get_climate_normals(lat, lon)
    if not normals["success"]:
        return {"success": False, "error": f"Climate data fetch failed: {normals['error']}"}

    advisory = generate_advisory(current, normals, city_label)

    return {
        "success":  True,
        "city":     city_label,
        "current":  current,
        "normals":  normals,
        "advisory": advisory,
    }
