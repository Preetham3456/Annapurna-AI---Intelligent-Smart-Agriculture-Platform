"""
database.py — SQLite schema & helpers for Smart Farming Digital Twin
"""

import sqlite3
import os
import hashlib
import secrets

INSTANCE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "instance")
DB_PATH = os.path.join(INSTANCE_DIR, "smartfarm.db")


class _NamedRow(dict):
    """Small sqlite3.Row-compatible mapping for the libSQL driver's tuple rows."""

    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        return self._values[key] if isinstance(key, int) else super().__getitem__(key)


class _LibSQLCursor:
    def __init__(self, cursor):
        self._cursor = cursor
        self.description = getattr(cursor, "description", None) or ()
        self._names = [item[0] if isinstance(item, (tuple, list)) else str(item)
                       for item in self.description]

    def execute(self, sql, parameters=()):
        self._cursor.execute(sql, tuple(parameters or ()))
        self.description = getattr(self._cursor, "description", None) or ()
        self._names = [item[0] if isinstance(item, (tuple, list)) else str(item)
                       for item in self.description]
        return self

    def executemany(self, sql, parameters):
        self._cursor.executemany(sql, parameters)
        return self

    def _wrap(self, row):
        if row is None:
            return None
        return _NamedRow(self._names, row)

    def fetchone(self):
        return self._wrap(self._cursor.fetchone())

    def fetchall(self):
        return [self._wrap(row) for row in self._cursor.fetchall()]

    def fetchmany(self, size=None):
        rows = self._cursor.fetchmany(size) if size is not None else self._cursor.fetchmany()
        return [self._wrap(row) for row in rows]

    def __iter__(self):
        row = self._cursor.fetchone()
        while row is not None:
            yield self._wrap(row)
            row = self._cursor.fetchone()


class _LibSQLConnection:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, parameters=()):
        # journal_mode is a local-file setting; a remote Turso database manages
        # its own storage mode. Foreign-key enforcement remains enabled.
        if sql.lstrip().upper().startswith("PRAGMA JOURNAL_MODE"):
            return _LibSQLCursor(_NoopCursor())
        try:
            cursor = self._connection.execute(sql, tuple(parameters or ()))
            return _LibSQLCursor(cursor)
        except Exception as exc:
            message = str(exc).casefold()
            if "unique constraint" in message or "primary key" in message or "foreign key constraint" in message:
                raise sqlite3.IntegrityError(str(exc)) from exc
            raise

    def cursor(self):
        return _LibSQLCursor(self._connection.cursor())

    def commit(self):
        return self._connection.commit()

    def rollback(self):
        return self._connection.rollback()

    def close(self):
        return self._connection.close()


class _NoopCursor:
    description = ()

    def execute(self, *_args, **_kwargs):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def get_db() -> sqlite3.Connection | _LibSQLConnection:
    """Use local SQLite for development and remote Turso/libSQL when configured."""
    database_url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    auth_token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if database_url:
        if not auth_token:
            raise RuntimeError("TURSO_AUTH_TOKEN is required when TURSO_DATABASE_URL is set.")
        try:
            import libsql
        except ImportError as exc:
            raise RuntimeError("Install the libsql package to use remote Turso storage.") from exc
        return _LibSQLConnection(libsql.connect(database=database_url, auth_token=auth_token))

    if os.environ.get("VERCEL"):
        raise RuntimeError("Configure TURSO_DATABASE_URL and TURSO_AUTH_TOKEN before deploying; Vercel's local disk is temporary.")
    os.makedirs(INSTANCE_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        name             TEXT    NOT NULL,
        email            TEXT    UNIQUE NOT NULL,
        password_hash    TEXT    NOT NULL,
        lang             TEXT    DEFAULT 'English',
        sms_mode         INTEGER DEFAULT 0,
        phone            TEXT    DEFAULT NULL,
        wa_apikey        TEXT    DEFAULT NULL,
        sms_alerts       INTEGER DEFAULT 1,
        telegram_chat_id TEXT    DEFAULT NULL,
        telegram_alerts  INTEGER DEFAULT 0,
        created_at       TEXT    DEFAULT (datetime('now'))
    )""")

    # Safe migrations — adds columns if they don't exist yet
    for col, definition in [
        ("phone",            "TEXT DEFAULT NULL"),
        ("wa_apikey",        "TEXT DEFAULT NULL"),
        ("sms_alerts",       "INTEGER DEFAULT 1"),
        ("telegram_chat_id", "TEXT DEFAULT NULL"),
        ("telegram_alerts",  "INTEGER DEFAULT 0"),
    ]:
        try:
            c.execute(f"ALTER TABLE users ADD COLUMN {col} {definition}")
        except Exception:
            pass

    c.execute("""
    CREATE TABLE IF NOT EXISTS farm_profile (
        user_id        INTEGER PRIMARY KEY,
        land_size      REAL    DEFAULT 1.0,
        location_label TEXT    DEFAULT '',
        lat            REAL,
        lon            REAL,
        updated_at     TEXT    DEFAULT (datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS profit_history (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id         INTEGER NOT NULL,
        date            TEXT    DEFAULT (date('now')),
        crop            TEXT, land REAL, budget REAL, rainfall REAL,
        cost            REAL, revenue REAL, profit REAL,
        adjusted_profit REAL, risk TEXT, decision TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS soil_history (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id          INTEGER NOT NULL,
        date             TEXT    DEFAULT (date('now')),
        N REAL, P REAL, K REAL, ph REAL,
        crop_season_rainfall REAL, temperature REAL, humidity REAL,
        recommended_crop TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    soil_columns = {row["name"] for row in c.execute("PRAGMA table_info(soil_history)")}
    for col, definition in (
        ("crop_season_rainfall", "REAL"), ("temperature", "REAL"), ("humidity", "REAL"),
        ("location_label", "TEXT DEFAULT ''"), ("lat", "REAL"), ("lon", "REAL"),
        ("planting_month", "INTEGER"), ("harvest_month", "INTEGER"),
        ("water_source", "TEXT"), ("land", "REAL"), ("budget", "REAL"),
        ("recommendations_json", "TEXT"), ("model_version", "TEXT"),
        ("npk_units_json", "TEXT"), ("npk_status_json", "TEXT"),
    ):
        if col not in soil_columns:
            c.execute(f"ALTER TABLE soil_history ADD COLUMN {col} {definition}")
            soil_columns.add(col)

    c.execute("""
    CREATE TABLE IF NOT EXISTS weather_history (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id          INTEGER NOT NULL,
        date             TEXT    DEFAULT (date('now')),
        temp REAL, humidity REAL, rainfall_mm REAL,
        annual_rainfall  REAL, location_label TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS harvest_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        recorded_at TEXT DEFAULT (datetime('now')),
        crop_year INTEGER NOT NULL,
        crop TEXT NOT NULL,
        planting_month INTEGER NOT NULL,
        harvest_month INTEGER NOT NULL,
        location_label TEXT DEFAULT '',
        lat REAL,
        lon REAL,
        water_source TEXT,
        area_acres REAL NOT NULL,
        quantity_quintals REAL NOT NULL,
        yield_quintals_per_acre REAL NOT NULL,
        sale_price_per_quintal REAL NOT NULL,
        gross_revenue REAL NOT NULL,
        total_cost REAL,
        net_revenue REAL,
        soil_scan_id INTEGER,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(soil_scan_id) REFERENCES soil_history(id) ON DELETE SET NULL
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS price_forecast_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        created_at TEXT DEFAULT (datetime('now')),
        commodity TEXT NOT NULL,
        state TEXT NOT NULL,
        district TEXT NOT NULL,
        market TEXT NOT NULL,
        quantity_quintals REAL NOT NULL,
        observed_from TEXT,
        observed_through TEXT,
        observed_months INTEGER,
        forecast_json TEXT NOT NULL,
        backtest_json TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    # ── Telegram link tokens ───────────────────────────────────────────────────
    # Website generates a token → user opens t.me/Annapurna_AI_Alerts_Bot?start=TOKEN
    # Bot receives token → saves chat_id to users.telegram_chat_id
    c.execute("""
    CREATE TABLE IF NOT EXISTS telegram_link_tokens (
        token      TEXT    PRIMARY KEY,
        user_id    INTEGER NOT NULL,
        expires    INTEGER NOT NULL,
        used       INTEGER DEFAULT 0,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    # ── OTP tokens (Telegram-based OTP for signup & forgot-password) ───────────
    # Flow: /api/otp/send → stores token+otp → bot receives /start otp_TOKEN
    #       → sends OTP to user → /api/otp/verify confirms it
    c.execute("""
    CREATE TABLE IF NOT EXISTS otp_tokens (
        token      TEXT    PRIMARY KEY,
        phone      TEXT    NOT NULL,
        otp        TEXT    NOT NULL,
        purpose    TEXT    NOT NULL,   -- 'signup' or 'login'
        expires    INTEGER NOT NULL,
        used       INTEGER DEFAULT 0,
        chat_id    TEXT    DEFAULT NULL,
        created_at TEXT    DEFAULT (datetime('now'))
    )""")

    conn.commit()
    conn.close()
    print("Database initialised")


def normalize_phone(phone: str) -> str:
    """Strips formatting and ensures 91XXXXXXXXXX format for Indian numbers."""
    p = phone.strip().replace("+", "").replace(" ", "").replace("-", "")
    if p.isdigit() and len(p) == 10:
        return "91" + p
    if p.startswith("0") and len(p) == 11:
        return "91" + p[1:]
    return p


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk   = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260_000)
    return f"{salt}:{dk.hex()}"


def verify_password(stored: str, provided: str) -> bool:
    try:
        salt, dk_stored = stored.split(":", 1)
        dk = hashlib.pbkdf2_hmac("sha256", provided.encode(), salt.encode(), 260_000)
        return dk.hex() == dk_stored
    except Exception:
        return False
