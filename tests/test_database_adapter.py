import sqlite3
import unittest
from unittest.mock import patch

import libsql

from backend import database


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
        self.assertTrue({"users", "farm_profile", "profit_history", "soil_history", "weather_history"}.issubset(names))

    def test_vercel_refuses_temporary_local_database(self):
        with patch.dict("os.environ", {"VERCEL": "1", "TURSO_DATABASE_URL": "", "TURSO_AUTH_TOKEN": ""}):
            with self.assertRaisesRegex(RuntimeError, "temporary"):
                database.get_db()


if __name__ == "__main__":
    unittest.main()
