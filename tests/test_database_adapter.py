import sqlite3
import unittest
from unittest.mock import patch

import libsql

from backend import database
from backend import digital_twin


class LibSQLAdapterTests(unittest.TestCase):
    def setUp(self):
        self.connection = database._LibSQLConnection(libsql.connect(":memory:"))

    def tearDown(self):
        self.connection.close()

    def test_named_rows_and_positional_access(self):
        self.connection.execute("CREATE TABLE sample (id INTEGER, label TEXT)")
        self.connection.execute("INSERT INTO sample VALUES (?, ?)", (7, "farm"))
        row = self.connection.execute("SELECT id, label FROM sample").fetchone()
        self.assertEqual(row["label"], "farm")
        self.assertEqual(row[0], 7)
        self.assertEqual(dict(row), {"id": 7, "label": "farm"})

    def test_constraint_errors_match_existing_sqlite_handling(self):
        self.connection.execute("CREATE TABLE sample (email TEXT UNIQUE)")
        self.connection.execute("INSERT INTO sample VALUES (?)", ("a@example.test",))
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("INSERT INTO sample VALUES (?)", ("a@example.test",))

    def test_full_application_schema_initializes_on_libsql(self):
        with patch.object(database, "get_db", return_value=self.connection), patch.object(
            database._LibSQLConnection, "close", lambda _self: None
        ):
            database.init_db()
        names = {row["name"] for row in self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
        self.assertTrue({"users", "farm_profile", "profit_history", "soil_history", "weather_history", "harvest_history", "price_forecast_history"}.issubset(names))
        soil_columns = {row["name"] for row in self.connection.execute(
            "PRAGMA table_info(soil_history)"
        ).fetchall()}
        self.assertTrue({"location_label", "lat", "lon", "planting_month", "harvest_month",
                         "water_source", "land", "budget", "recommendations_json", "model_version"}.issubset(soil_columns))
        harvest_columns = {row["name"] for row in self.connection.execute(
            "PRAGMA table_info(harvest_history)"
        ).fetchall()}
        self.assertTrue({"crop_year", "crop", "area_acres", "quantity_quintals",
                         "yield_quintals_per_acre", "sale_price_per_quintal", "total_cost",
                         "net_revenue", "soil_scan_id"}.issubset(harvest_columns))

    def test_price_forecast_is_saved_to_the_correct_farmer_twin(self):
        with patch.object(database, "get_db", return_value=self.connection), patch.object(
            database._LibSQLConnection, "close", lambda _self: None
        ):
            database.init_db()
        self.connection.execute(
            "INSERT INTO users (name,email,password_hash) VALUES (?,?,?)",
            ("Test Farmer", "price@example.test", "test-hash"),
        )
        with patch("backend.digital_twin.get_db", return_value=self.connection), patch.object(
            database._LibSQLConnection, "close", lambda _self: None
        ):
            digital_twin.save_price_forecast(
                1, commodity="Rice", state="Karnataka", district="Bengaluru",
                market="Bengaluru APMC", quantity_quintals=4,
                history={"from": "2023-01", "through": "2026-12", "observed_months": 48},
                forecast=[{"month": "2027-01", "price_per_quintal": 4500}],
                backtest={"model_mape_percent": 9.5},
            )
            twin = digital_twin.get_twin_summary(1)
            context = digital_twin.get_farmer_twin_context(1)
        self.assertEqual(len(twin["price_forecasts"]), 1)
        self.assertIn("Bengaluru APMC", context)
        self.assertIn("not current quotes", context)

    def test_vercel_refuses_temporary_local_database(self):
        with patch.dict("os.environ", {"VERCEL": "1", "TURSO_DATABASE_URL": "", "TURSO_AUTH_TOKEN": ""}):
            with self.assertRaisesRegex(RuntimeError, "temporary"):
                database.get_db()

    def test_rukmini_context_uses_farmer_reported_harvest(self):
        with patch.object(database, "get_db", return_value=self.connection), patch.object(
            database._LibSQLConnection, "close", lambda _self: None
        ):
            database.init_db()
        self.connection.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
            ("Test Farmer", "farmer@example.test", "test-hash"),
        )
        self.connection.execute(
            "INSERT INTO harvest_history (user_id,crop_year,crop,planting_month,harvest_month,"
            "water_source,area_acres,quantity_quintals,yield_quintals_per_acre,"
            "sale_price_per_quintal,gross_revenue) VALUES (1,2025,'rice',6,11,'canal',2,40,20,2300,92000)"
        )
        with patch("backend.digital_twin.get_db", return_value=self.connection), patch.object(
            database._LibSQLConnection, "close", lambda _self: None
        ):
            context = digital_twin.get_farmer_twin_context(1)
        self.assertIn("Farmer-reported harvest outcomes", context)
        self.assertIn("rice: 1 season(s), average 20.0 q/ac", context)
        self.assertIn("actual sale price", context)


if __name__ == "__main__":
    unittest.main()
