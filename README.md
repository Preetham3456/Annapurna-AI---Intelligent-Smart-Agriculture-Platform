# Annapurna AI

Annapurna AI is a Flask decision-support website for South Indian farms. Its tools connect farm location, local weather context, soil-test inputs, regional crop-yield evidence, live mandi observations and a guarded six-month mandi-price estimate. Accounts are required for the protected tools, Farm Twin history and personal Rukmini assistance.

Live Link : [annapurna-ai-app.vercel.app](https://annapurna-ai-app.vercel.app/)



The project is an academic prototype. Crop results are regional evidence screens, not guaranteed farm recommendations. Price estimates can be withheld when a selected mandi has too little history or its backtest is weak; they are not official forward prices or sell/hold advice.

## What the app includes

- **Farm workflow:** set a location, fetch its weather advisory, enter soil-lab N/P/K and pH with units, then review supported crop candidates for the planned season and water source.
- **Crop suitability:** agronomy screening plus historical Area, Production and Yield (APY) evidence for 13 reviewed crop profiles across Andhra Pradesh, Karnataka, Kerala, Tamil Nadu and Telangana. APY has no plot-level NPK/yield pairing, so NPK readings are saved with their units but are not treated as learned yield effects.
- **Mandi tools:** current market observations, key-crop MSP trends, and a separate six-month price projection for one selected crop and mandi. The projection uses monthly AGMARKNET history and Ridge regression with rolling-origin checks against a last-price baseline. Quantity changes the displayed gross amount only; costs and sell/hold recommendations are not included.
- **Farm Twin and Rukmini:** account-specific farm context, saved recommendations and farmer-reported harvest outcomes; Rukmini can use the signed-in user’s Twin context. Generative chat uses Groq when configured. Translation and enhanced speech use Sarvam when configured; browser speech is used where supported.
- **Other pages:** model-evaluation evidence, project information and a Contact Us form. Contact email delivery uses SMTP when configured.

## Repository layout

```text
backend/          Flask routes, authentication, crop/price logic and integrations
data/models/      Compact South India crop-reference artifact used by the app
data/             Dataset notes; raw/processed source files are excluded from Git
docs/             Model methods, crop-data roadmap, price evaluation and diagrams
frontend/         Main website and login page
frontend/static/  Frontend brand assets
migrations/       Database migration guidance
presentations/    VTU Module 5 presentation and its notes
public/           Vercel static assets
scripts/          APY data preparation and crop-reference rebuild scripts
tests/            Offline unit and route tests
app.py            Vercel Flask entry point
run.py            Local development entry point
pyproject.toml    Python package/runtime metadata
requirements.txt  Required application dependencies
requirements-optional.txt  Optional Firebase/Telegram/alert dependencies
vercel.json       Vercel project configuration
```

Local-only files are intentionally not part of the repository: `.venv/`, `.env`, `.env.local`, `instance/`, `data/raw/` and `data/processed/`. Never commit API keys, database credentials, private farm data or Firebase service-account files.

## Run locally on Windows

Use Python 3.12, as declared in `.python-version` and `pyproject.toml`. From Command Prompt or PowerShell in the project root:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Add your own values to .env in a local editor; never paste them into GitHub or chat.
.venv\Scripts\python.exe run.py
```

Open <http://127.0.0.1:5000>. If `.venv` already exists, activate it or call `.venv\Scripts\python.exe` directly. On macOS/Linux, create the environment with `python3.12 -m venv .venv`, install with `.venv/bin/python -m pip install -r requirements.txt`, and start with `.venv/bin/python run.py`.

### Environment settings

Copy `.env.example` to `.env` and set only the integrations you use:

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Required for stable Flask sessions; use a unique random value |
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | Persistent account and Farm Twin storage on Vercel; optional for local SQLite development |
| `GROQ_API_KEY` | Rukmini’s generative chat |
| `SARVAM_API_KEY` | Optional Sarvam translation and server-side speech |
| `CONTACT_RECIPIENT_EMAIL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `CONTACT_FROM_EMAIL` | Optional Contact Us email delivery |
| `TELEGRAM_BOT_TOKEN`, `FIREBASE_CREDENTIALS` | Optional integrations listed in `requirements-optional.txt` |

For Gmail SMTP, `SMTP_PASSWORD` must be a Google App Password, not the regular account password. Weather, public mandi lookups and the APY data-preparation scripts do not use a private API key in this configuration. Do not add real values to `.env.example`.

## Data and model approach

### Crop suitability and yield evidence

The former Kaggle crop-label classifier is not the app’s crop model. The current screen first applies transparent agronomy checks, then compares supported APY yield history for the same crop, season and region. Its numeric target is historical yield in kg/ha. The held-out evaluation uses whole crop-years: 29,781 training rows (1997–98 to 2017–18) and 11,835 test rows (2018–19 to 2022–23). The district reference covered 67.21% of test rows (MAE 1,280.5 kg/ha; RMSE 5,843.7 kg/ha); the state fallback covered 94.76% (MAE 1,238.0 kg/ha; RMSE 4,922.2 kg/ha). These are yield-reference errors, not crop-choice accuracy. See [`docs/CROP_MODEL_ROADMAP.md`](docs/CROP_MODEL_ROADMAP.md) and [`docs/MODEL_METHOD.md`](docs/MODEL_METHOD.md).

To rebuild the data and compact serving artifact, run:

```powershell
.venv\Scripts\python.exe scripts\fetch_crop_yield_data.py
.venv\Scripts\python.exe scripts\train_crop_recommender.py
```

The fetch script stores raw/processed files and manifests in ignored folders. Rebuilding also requires the reviewed EcoCrop CSV at `data/raw/ecocrop/EcoCrop_DB.csv`. The app uses the checked-in artifact at `data/models/south_india_crop_model.json`.

### Six-month mandi-price estimate

The live-price list uses a free independent mirror of public data.gov.in/AGMARKNET observations. The six-month regression target is monthly modal wholesale price in ₹/quintal for one selected mandi and crop, using AGMARKNET monthly reports. The Ridge model uses trend, month seasonality, lags and trailing means, then forecasts recursively for six months. It requires at least 42 observed months and passes multiple history-quality and rolling-backtest gates before showing a result. The documented real-market benchmark is a single Rice/Malur sample; its raw temporary data was not archived, so it does not establish accuracy for other crops or markets. See [`docs/PRICE_FORECAST_METHOD.md`](docs/PRICE_FORECAST_METHOD.md).

## Verification

Run the offline suite with:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Offline tests do not verify live provider credentials, every browser interaction, field-level crop suitability or price accuracy across markets. The current evaluation and limitations are documented in the model-method files and the VTU presentation.

## Vercel deployment

The repository includes `app.py`, `public/`, `.python-version` and `vercel.json` for the Flask deployment. Configure these environment variables in Vercel before deploying:

- Required: `SECRET_KEY`, `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`
- Optional: `GROQ_API_KEY`, `SARVAM_API_KEY`, and the SMTP Contact Us settings above

Vercel’s local filesystem is temporary, so a deployed account-enabled app must use Turso rather than local SQLite. Telegram polling and scheduled alerts need a separate always-running worker and are not handled by the Vercel web function alone. After a push to the connected `main` branch, Vercel may build a deployment automatically; confirm the deployment and its environment settings in the Vercel project dashboard.

## Project presentation

The editable VTU Module 5 deck is [`presentations/Annapurna_AI_VTU_Module_5_Final.pptx`](presentations/Annapurna_AI_VTU_Module_5_Final.pptx). Replace the cover’s student, USN and college placeholders before presenting. It follows the instructor’s seven-step model workflow and keeps the separate classification example clearly distinct from the website’s regression models.
