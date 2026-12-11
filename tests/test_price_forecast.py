"""Offline tests for guarded mandi forecasting and the history adapter."""

import unittest
from datetime import datetime as RealDateTime
from unittest.mock import patch

import numpy as np
import pandas as pd

from backend.agmarknet_history import fetch_monthly_history
from backend.price_forecast import ForecastUnavailable, evaluate_and_forecast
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

    def test_quantity_is_required_and_valid_forecast_serializes(self):
        base = {"commodity": "Rice", "state": "Sample State", "district": "Sample District",
                "market": "Example APMC"}
        bad = self.client.post("/api/mandi-forecast", json=base)
        self.assertEqual(bad.status_code, 400)

        segment = sample_history()
        segment["month"] = segment["month"].dt.strftime("%Y-%m-%d")
        with patch("backend.server.resolve_market_ids", return_value=(3, 8, 7)), \
             patch("backend.server.fetch_monthly_segment", return_value=(segment, 1.0)), \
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
