"""Local development entry point for Annapurna AI."""

import os

from backend.server import app
from backend.scheduler import start_scheduler


if __name__ == "__main__":
    start_scheduler()
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"},
        use_reloader=False,
    )
