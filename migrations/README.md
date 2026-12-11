# Database upgrades

The application applies its SQLite schema and repeatable column upgrades in `backend/database.py` when `init_db()` runs. There is no manual SQL migration to execute for the current application. Keep future schema changes versioned and documented here before release.
