# Annapurna AI

A Flask application for crop suitability recommendations, farm profitability estimates, weather advisories, live mandi prices, and a farmer history dashboard.

## Project structure

```text
backend/       Flask API, model training, farm history, weather and integrations
frontend/      Dashboard, login page and static brand assets
data/          Crop recommendation training dataset
docs/          Architecture and project workflow references
migrations/    Database migration notes
scripts/       Reproducible model comparison and evaluation
presentations/ VTU project presentation deliverables
instance/      Local SQLite database and private credentials (never commit)
run.py         Local development entry point
requirements.txt
requirements-optional.txt  Optional Firebase, Telegram and scheduled-alert dependencies
.env.example   Names of optional local environment variables
```

The local `.venv` environment, secrets, database and Firebase service account are ignored by Git. Never commit `.env`, `instance/`, or the virtual environment. Create your own `.venv` from `requirements.txt` after cloning.

## Run locally

1. In Command Prompt at the project root, create the environment if needed: `py -3.11 -m venv .venv`.
2. Install dependencies into that environment: `.venv\Scripts\python.exe -m pip install -r requirements.txt`. Install `requirements-optional.txt` only if you need Firebase, Telegram, or scheduled alerts.
3. Copy `.env.example` to `.env`; add your `GROQ_API_KEY` for Rukmini. Set a unique `SECRET_KEY` for any shared or deployed instance.
4. Start the app with `.venv\Scripts\python.exe run.py` and open `http://127.0.0.1:5000`.

On macOS/Linux, use `python3.11 -m venv .venv`, then `.venv/bin/python -m pip install -r requirements.txt` and `.venv/bin/python run.py`.

Live mandi price reference: [India API mandi endpoint](https://api.dharun.dev/docs/mandi). It attributes its observations to [AGMARKNET on data.gov.in](https://www.data.gov.in/resource/current-daily-price-various-commodities-various-markets-mandi). The mirror is independently operated and can be unavailable or delayed.

The basic crop, profit and weather features do not require an AI provider key. Rukmini requires `GROQ_API_KEY`; Live Mandi Prices use a free, keyless mirror of public AGMARKNET observations. The interface uses free public translation fallbacks. Spoken replies use browser speech when Sarvam is not configured; `SARVAM_API_KEY` enables provider translation and higher-quality server-side speech. Voice recognition depends on browser support. Optional Firebase, Telegram and scheduled-alert packages are listed separately in `requirements-optional.txt` and need their own credentials and setup.

Telegram OTP delivery and farm alerts require the optional packages, `TELEGRAM_BOT_TOKEN`, and a running bot worker in a second terminal: `python -m backend.bot`. The configured token must belong to the app's linked Telegram bot. A serverless deployment cannot keep this polling process or the local SQLite database alive; deploy a separate worker with shared managed storage if you need these features in production.

## Vercel deployment prerequisites

The root `app.py`, `public/`, `.python-version`, and `vercel.json` configure the Flask app and static assets for Vercel's Python runtime. Before deploying, create a persistent Turso/libSQL database and set `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `SECRET_KEY`, and `GROQ_API_KEY` as Vercel environment variables. `SARVAM_API_KEY` is optional. Generate a unique random `SECRET_KEY`; never reuse the example value or commit real credentials. The app deliberately refuses to start on Vercel without persistent-database settings and a stable session secret, so farm accounts are not silently written to disposable storage. Vercel's Python runtime and function time limits are configured in the checked-in deployment files.

Telegram polling/OTP and background alerts need a separate always-running worker and are not available from the Vercel web function alone. Verify those requirements independently before enabling them for production.

## Crop recommendation model

The model is a 22-class classification task. It uses soil N, P, K and pH, location-based 10-year temperature/humidity averages for selected planting months, and planned crop-season rainfall. Method and data limitations are recorded in `docs/MODEL_METHOD.md` and `data/DATASET_NOTES.md`. Run `python scripts/evaluate_crop_model.py` to reproduce the same-split model comparison. This benchmark dataset does not establish field accuracy; treat recommendations as decision support and validate them with local agronomy data.

The price page displays daily AGMARKNET observations from data.gov.in through a free third-party mirror. After fetching records, select one returned mandi, enter quantity in quintals, and request a six-month projection. The forecast adapter collects up to four years of official AGMARKNET monthly reports in two bounded requests, then tests a Ridge time-series model against a last-price baseline before displaying results. Markets with stale, sparse, or weakly predictive data receive no forecast. Results are monthly modal prices in ₹/quintal; the quantity total is gross value before costs, not profit or sell/store advice. Read `docs/PRICE_FORECAST_METHOD.md` for the evaluation and its one-market validation limit. The separate profitability screen continues to use fixed reference costs, yields and prices for illustrative scenarios, not live market prices.

## Data and privacy

The local SQLite file is private user data. Keep it out of source control. A deployed version uses the configured managed database instead of the local SQLite file; set up and verify that database before moving any real farmer accounts or history.
