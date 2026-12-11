"""Offline tests for guarded mandi forecasting and the history adapter."""

import unittest
from datetime import datetime as RealDateTime
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

from backend.agmarknet_history import fetch_monthly_history
from backend.price_forecast import ForecastUnavailable, evaluate_and_forecast

# Keep route tests independent of a developer's private Turso database/network.
# The feature tests mock their persistence calls and do not need DB startup.
from backend import database
with patch("backend.database.init_db"):
    from backend.server import app


def sample_history(months=60):
    dates = pd.date_range("2022-01-01", periods=months, freq="MS")
    values = [4300 + 35 * i + 450 * np.sin(2 * np.pi * date.month / 12) for i, date in enumerate(dates)]
    return pd.DataFrame({"month": dates, "modal_price": values})


class ForecastModelTests(unittest.TestCase):
    def test_six_month_forecast_has_walk_forward_evidence_and_quantity(self):
        result = evaluate_and_forecast(
            sample_history(), market="Example APMC", commodity="Rice",
            quantity_quintals=2.5, as_of=pd.Timestamp("2026-12-01"),
        )
        self.assertEqual(len(result["forecast"]), 6)
        self.assertGreaterEqual(result["history"]["observed_months"], 42)
        self.assertGreater(result["backtest"]["baseline_improvement_percent"], 5)
        self.assertTrue(all(row["estimated_gross_value"] > 0 for row in result["forecast"]))

    def test_short_or_stale_history_is_withheld(self):
        with self.assertRaises(ForecastUnavailable):
            evaluate_and_forecast(sample_history(36), market="Example", commodity="Rice", as_of=pd.Timestamp("2026-12-01"))
        old = sample_history()
        old["month"] = pd.date_range("2020-01-01", periods=len(old), freq="MS")
        with self.assertRaises(ForecastUnavailable):
            evaluate_and_forecast(old, market="Example", commodity="Rice", as_of=pd.Timestamp("2026-12-01"))

    def test_insufficient_backtest_quality_is_withheld(self):
        flat = sample_history()
        flat["modal_price"] = 5000
        with self.assertRaises(ForecastUnavailable):
            evaluate_and_forecast(flat, market="Example", commodity="Rice", as_of=pd.Timestamp("2026-12-01"))


class MarketHistoryAdapterTests(unittest.TestCase):
    def test_four_calendar_years_are_parsed_from_24_reports(self):
        def fake_get_json(session, path, params=None):
            if path == "commodities":
                return {"status": "success", "data": [{"id": 3, "cmdt_name": "Rice"}]}
            if path == "market-district-state":
                return [{"market_id": 3, "market_name": "Example APMC", "district_id": 7,
                         "district_name": "Sample District", "state_id": 8, "state_name": "Sample State"}]
            year, month = int(params["year"]), int(params["month"])
            prior_month = pd.Timestamp(year=year, month=month, day=1) - pd.offsets.MonthBegin(1)
            same_month_prior_year = pd.Timestamp(year=year - 1, month=month, day=1)
            periods = [(pd.Timestamp(year=year, month=month, day=1), 5000 + (year - 2023) * 200 + month),
                       (prior_month, 5000 + (prior_month.year - 2023) * 200 + prior_month.month),
                       (same_month_prior_year, 5000 + (year - 1 - 2023) * 200 + month)]
            row = {"market": "Example APMC"}
            for date, price in periods:
                row[f"prices_{date.strftime('%B').lower()}_{date.year}"] = price
            return {"rows": [row]}

        with patch("backend.agmarknet_history._get_json", side_effect=fake_get_json), \
             patch("backend.agmarknet_history.time.sleep") as sleep, \
             patch("backend.agmarknet_history.datetime", wraps=RealDateTime) as mocked_datetime:
            mocked_datetime.now.return_value = pd.Timestamp("2026-12-09").to_pydatetime()
            history = fetch_monthly_history("Rice", "Sample State", "Sample District", "Example APMC")
        self.assertEqual(len(history), 48)
        self.assertEqual(history["month"].min(), "2023-01-01")
        self.assertEqual(history["month"].max(), "2026-12-01")
        self.assertEqual(sleep.call_count, 23)


class ForecastRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 4242

    def test_harvest_record_saves_farmer_reported_outcome(self):
        body = {
            "crop": "rice", "crop_year": 2025, "planting_month": 6, "harvest_month": 11,
            "water_source": "canal", "area_acres": 2, "quantity_quintals": 40,
            "sale_price_per_quintal": 2300, "total_cost": 50000,
        }
        captured = {}
        with patch("backend.server.get_twin_summary", return_value={"profile": {}, "soil_history": []}), \
             patch("backend.server.save_harvest_outcome", side_effect=lambda user_id, **values: captured.update(user_id=user_id, **values)):
            response = self.client.post("/api/twin/harvest", json=body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["crop"], "rice")
        self.assertEqual(response.get_json()["net_revenue"], 42000)
        self.assertEqual(captured["user_id"], 4242)
        self.assertEqual(captured["water_source"], "canal")
        self.assertEqual(captured["yield_quintals_per_acre"], 20)
        self.assertEqual(captured["gross_revenue"], 92000)
        self.assertEqual(captured["net_revenue"], 42000)

    def test_harvest_record_rejects_missing_water_source_and_invalid_area(self):
        body = {
            "crop": "rice", "crop_year": 2025, "planting_month": 6, "harvest_month": 11,
            "area_acres": 0, "quantity_quintals": 40, "sale_price_per_quintal": 2300,
        }
        response = self.client.post("/api/twin/harvest", json=body)
        self.assertEqual(response.status_code, 400)

    def test_forecast_requires_authenticated_session(self):
        guest = app.test_client()
        response = guest.post("/api/mandi-forecast", json={})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["login_url"], "/login")

    def test_guest_feature_endpoints_require_login(self):
        guest = app.test_client()
        endpoints = [
            ("get", "/api/weather"), ("get", "/api/twin"),
            ("post", "/api/soil-recommend"),
            ("post", "/api/chat"), ("get", "/api/mandi-prices?commodity=Rice"),
        ]
        for method, path in endpoints:
            with self.subTest(path=path):
                response = getattr(guest, method)(path, json={} if method == "post" else None)
                self.assertEqual(response.status_code, 401)

    def test_retired_profitability_endpoint_is_removed(self):
        response = self.client.post("/api/profit", json={})
        self.assertEqual(response.status_code, 404)

    def test_weather_advisory_uses_and_saves_selected_coordinates(self):
        from backend import server
        monthly = {name: {"avg_monthly_rainfall": 50, "avg_temp": 27,
                          "avg_humidity": 70, "temp_days": 30, "humidity_days": 30}
                   for name in ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")}
        provider_result = {
            "success": True, "current": {"temp": 29, "humidity": 66, "rainfall_mm": 0, "weather_code": 1},
            "normals": {"annual_rainfall_mm": 940, "monthly": monthly},
            "advisory": ["✅ Conditions are normal."],
        }
        with patch.object(server, "get_weather_advisory_by_coords", return_value=provider_result) as weather, \
             patch.object(server, "reverse_farm_location", return_value=None), \
             patch.object(server, "save_weather_session") as save_weather, \
             patch.object(server, "update_farm_profile") as save_location:
            response = self.client.get("/api/weather?lat=13.1&lon=77.6&city=Sample%20Farm")
        self.assertEqual(response.status_code, 200)
        weather.assert_called_once_with(13.1, 77.6, "Sample Farm")
        self.assertEqual(response.get_json()["advisory"], ["✅ Conditions are normal."])
        from itsdangerous import URLSafeTimedSerializer
        token_payload = URLSafeTimedSerializer(
            server.app.secret_key, salt="annapurna-seasonal-weather-v1"
        ).loads(response.get_json()["weather_token"])
        self.assertEqual(token_payload["lat"], 13.1)
        self.assertEqual(token_payload["lon"], 77.6)
        self.assertEqual(token_payload["monthly"], monthly)
        save_weather.assert_called_once()
        save_location.assert_called_once_with(4242, location_label="Sample Farm", lat=13.1, lon=77.6)

    def test_weather_rejects_invalid_coordinates_before_provider_call(self):
        from backend import server
        with patch.object(server, "get_weather_advisory_by_coords") as weather:
            response = self.client.get("/api/weather?lat=91&lon=77.6")
        self.assertEqual(response.status_code, 400)
        weather.assert_not_called()

    def test_weather_provider_incomplete_success_returns_specific_error(self):
        from backend import server
        incomplete = {
            "success": True,
            "current": {"temp": 29, "humidity": 66, "rainfall_mm": 0, "weather_code": 1},
            "normals": {"annual_rainfall_mm": 940},
            "advisory": [],
        }
        with patch.object(server, "get_weather_advisory_by_coords", return_value=incomplete):
            response = self.client.get("/api/weather?lat=13.1&lon=77.6")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["success"], False)
        self.assertIn("monthly climate normals", response.get_json()["error"])

    def test_crop_request_requires_selected_location_and_water_source(self):
        from backend import server
        body = {
            "N": 50, "P": 50, "K": 50, "ph": 6.5, "temperature": 27,
            "humidity": 70, "rainfall": 180, "planting_month": 6,
            "harvest_month": 11,
        }
        response = self.client.post("/api/soil-recommend", json=body)
        self.assertEqual(response.status_code, 400)
        self.assertIn("water source", response.get_json()["error"])

    def test_crop_weather_and_water_inputs_are_saved_together(self):
        from backend import server
        from itsdangerous import URLSafeTimedSerializer
        weather = URLSafeTimedSerializer(server.app.secret_key, salt="annapurna-seasonal-weather-v1").dumps({
            "lat": 13.1, "lon": 77.6,
            "monthly": {name: {"avg_monthly_rainfall": 50, "avg_temp": 27,
                               "avg_humidity": 70, "temp_days": 30, "humidity_days": 30}
                        for name in ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")},
        })
        body = {
            "N": 50, "P": 50, "K": 50, "ph": 6.5, "planting_month": 6,
            "harvest_month": 11, "water_source": "canal", "weather_token": weather,
            "npk_units": {key: "mg/kg" for key in ("N", "P", "K")},
            "npk_status": {key: "not_reported" for key in ("N", "P", "K")},
            "location": {"label": "Example District, Karnataka", "state": "Karnataka",
                         "district": "Example District", "lat": 13.1, "lon": 77.6},
        }
        saved = {}
        crop_result = {"model": {"version": "test"}, "recommendations": [],
                       "inputs_used": {}, "reference_period": ["2018", "2022"]}
        with patch.object(server, "reverse_farm_location", return_value={"state": "Karnataka", "district": "Example District", "label": "Example District, Karnataka"}), \
             patch.object(server, "recommend_crops", return_value=crop_result) as recommend, \
             patch.object(server, "get_twin_summary", return_value={"harvest_history": [], "soil_history": []}), \
             patch.object(server, "save_soil_session", side_effect=lambda uid, **values: saved.update(uid=uid, **values)), \
             patch.object(server, "update_farm_profile"):
            response = self.client.post("/api/soil-recommend", json=body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(saved["water_source"], "canal")
        self.assertEqual(saved["location_label"], "Example District, Karnataka")
        self.assertEqual(saved["planting_month"], 6)
        self.assertEqual(saved["npk_units_json"], '{"K": "mg/kg", "N": "mg/kg", "P": "mg/kg"}')
        self.assertEqual(recommend.call_args.kwargs["inputs"]["rainfall"], 300)

    def test_quantity_is_required_and_valid_forecast_serializes(self):
        base = {"commodity": "Rice", "state": "Sample State", "district": "Sample District",
                "market": "Example APMC"}
        bad = self.client.post("/api/mandi-forecast", json=base)
        self.assertEqual(bad.status_code, 400)

        segment = sample_history()
        segment["month"] = segment["month"].dt.strftime("%Y-%m-%d")
        saved = {}
        with patch("backend.server.resolve_market_ids", return_value=(3, 8, 7)), \
             patch("backend.server.fetch_monthly_segment", return_value=(segment, 1.0)), \
             patch("backend.server.save_price_forecast", side_effect=lambda uid, **values: saved.update(user_id=uid, **values)) as save_forecast, \
             patch("backend.price_forecast.pd.Timestamp.now", return_value=pd.Timestamp("2026-12-09")):
            first = self.client.post("/api/mandi-forecast", json={**base, "quantity_quintals": 5})
            self.assertEqual(first.status_code, 202)
            second = self.client.post("/api/mandi-forecast", json={
                **base, "quantity_quintals": 5,
                "history_token": first.get_json()["history_token"],
            })
        good = second
        self.assertEqual(good.status_code, 200)
        self.assertEqual(len(good.get_json()["forecast"]), 6)
        save_forecast.assert_called_once()
        self.assertEqual(saved["user_id"], 4242)
        self.assertEqual(saved["market"], "Example APMC")
        self.assertEqual(len(saved["forecast"]), 6)

    def test_forecast_error_messages_do_not_leak_or_call_ai(self):
        from backend import chatbot_english
        with patch.object(chatbot_english.req, "post") as ai_call:
            answer = self.client.post("/api/chat", json={
                "message": "Predict rice prices for the next 6 months",
                "lang": "English",
            })
        self.assertEqual(answer.status_code, 200)
        self.assertIn("Live Mandi Prices", answer.get_json()["reply"])
        ai_call.assert_not_called()

    def test_rukmini_auth_failure_is_clear_and_does_not_expose_provider_body(self):
        from backend import chatbot_english
        response = Mock(status_code=401)
        with patch.object(chatbot_english, "GROQ_API_KEY", "test-key"), \
             patch.object(chatbot_english, "get_farmer_twin_context", return_value=""), \
             patch("backend.database.get_db", side_effect=RuntimeError("database unavailable")), \
             patch.object(chatbot_english.req, "post", return_value=response):
            result = self.client.post("/api/chat", json={"message": "How does rainfall affect crops?", "lang": "Hindi"})
        self.assertEqual(result.status_code, 503)
        body = result.get_json()
        self.assertEqual(body["error_code"], "ai_authentication_failed")
        self.assertIn("GROQ_API_KEY", body["error"])
        self.assertNotIn("test-key", str(body))

    def test_rukmini_reports_multiple_variety_quotes_separately(self):
        from backend import chatbot_english
        market_data = {
            "records": [
                {"market": "Bengaluru APMC", "district": "Bengaluru", "state": "Karnataka",
                 "variety": "Dappa", "date": "2026-12-09", "min_price": 3300,
                 "modal_price": 3350, "max_price": 3400},
                {"market": "Bengaluru APMC", "district": "Bengaluru", "state": "Karnataka",
                 "variety": "Fine", "date": "2026-12-09", "min_price": 8500,
                 "modal_price": 8750, "max_price": 9000},
            ],
            "source_retrieved_at": "2026-12-09T14:49:23Z",
        }
        with patch("backend.market_data.fetch_mandi_prices", return_value=market_data), \
             patch.object(chatbot_english, "get_farmer_twin_context", return_value=""), \
             patch.object(chatbot_english.req, "post") as ai_call:
            answer = self.client.post("/api/chat", json={
                "message": "What is today's rice modal price at Bengaluru APMC?",
                "lang": "English",
            })
        self.assertEqual(answer.status_code, 200)
        reply = answer.get_json()["reply"]
        self.assertIn("Dappa: modal ₹3350/quintal", reply)
        self.assertIn("Fine: modal ₹8750/quintal", reply)
        self.assertIn("not one uniform price", reply)
        ai_call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
