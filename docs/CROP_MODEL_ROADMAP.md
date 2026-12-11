# Crop suitability: method, source data and limits

## User workflow

1. Sign in; choose the farm location by searching for a named place or using device GPS. IP-based city detection is not used as an exact farm coordinate.
2. Fetch Weather Advisory for those coordinates. The app retrieves current conditions and historical monthly climate normals; it reverse-geocodes the coordinates to a state and district.
3. Enter the soil lab's N, P, K readings with the units shown on the report, soil pH, planting and expected harvest months, and the farm's main water source. Planned-season rainfall, temperature and humidity flow from the same location's weather snapshot; rainfall is not manually guessed from an annual total.
4. The crop service checks the five-state evidence boundary, broad crop pH and temperature ranges, approximate crop duration, seasonal water references and available crop/season yield history. It withholds unsupported results. A public APY regional yield reference is not a guaranteed farm yield or an estimate of profit.
5. After harvest, the farmer can save actual crop, year, area, quantity, sale price and optional costs, optionally linking the harvest to a saved soil screen. Only two or more linked outcomes with similar location, climate, soil, crop season and water source adjust later yield references; one outcome is shown as context.

## Problem formulation

The old Kaggle file labelled crop names but had no state, farm, season, water source, or observed yield. Its high random-split classification score was unrelated to real-world crop-choice accuracy; it is no longer the serving model.

The current problem has two separate parts:

- **Eligibility rules:** whether the selected scenario falls within broad reference bounds for pH/temperature/crop duration and water availability.
- **Yield regression reference:** for eligible crop × district × season combinations, calculate a recent observed APY median and interquartile range in kg/ha. The ranking signal is that crop's district median relative to the same crop's state/season median. Raw yield is never ranked across different crops because tonnes/ha for sugarcane cannot be compared directly with grain yield. State-only candidates are explicitly labelled and do not get a fabricated local advantage.

This estimates regional observed performance, not an individual farm's counterfactual yield. APY only records crops actually cultivated and has no matching plot-level soil NPK/pH, irrigation amount, weather, input costs or market outcome. NPK readings and per-element units are recorded in the user's Twin, but they are not learned model effects or unsupported nutrient cutoffs. The optional lab category is selected only if the report prints it.

## Data sources and licensing

- **Yield data:** Ministry of Agriculture & Farmers Welfare, Directorate of Economics and Statistics, district-wise Area, Production and Yield (APY), via [India Data Portal dataset and data dictionary](https://ckandev.indiadataportal.com/dataset/area-production-yield-apy/resource/f980409d-49a2-42ae-9eb0-182365005c04), listed under ODC-By. The official [DES crop statistics portal](https://data.desagri.gov.in/website/crops-apy-report-web) provides the original reporting context.
- **Environmental screen:** [FAO EcoCrop data hub](https://cgiar-climate-data-hub.github.io/catalog/ecocrop/) and EcoCrop data, CC-BY-4.0. Its crop ranges are expert estimates with uneven provenance and data quality; they are broad screens, not Indian state-specific recommendations.
- **Water reference:** [Tamil Nadu Agricultural University crop water requirements](https://www.agritech.tnau.ac.in/agriculture/agri_irrigationmgt_waterrequirements.html). The references are planning values and can vary by soil, crop variety, rainfall pattern, state and management. They are not a field irrigation schedule.
- **Weather:** Open-Meteo historical climate normals for the selected coordinates. These describe historical climate, not the coming season's forecast.

## Cleaning and shipped model

Rebuild data with `.venv\\Scripts\\python.exe scripts\\fetch_crop_yield_data.py`, followed by `.venv\\Scripts\\python.exe scripts\\train_crop_recommender.py`. No data.gov.in key is needed for the APY mirror fetch. The fetch script stores the source checksum and cleaning manifest under ignored `data/raw/` and `data/processed/`; do not commit those raw datasets. `data/models/south_india_crop_model.json` is the compact serving artifact.

The cleaned panel has 85,202 positive-yield South India district/crop/season/year rows, five states, 142 district codes, 68 crop codes, and years 1997–98 through 2022–23. The serving artifact includes 13 reviewed crop-code profiles where APY mapping, EcoCrop identity and a water reference were supplied. Those profiles are rice, maize, groundnut, ragi, jowar, sugarcane, cotton, black gram, green gram, sesame, sunflower, pearl millet and soybean. This is deliberately narrower than all Indian agriculture.

Cleaning preserves raw identifiers; converts only documented mass units; derives kg/ha from production and area; excludes aggregate seasons, invalid/zero-yield rows, unknown units and conflicting duplicate keys; and retains missingness rather than inventing values. Source production and display-yield differences remain a QA limitation because source rounding and crop-unit interpretation vary.

## Evaluation

The evaluation uses a chronological holdout closest to 70/30. Of the 41,616 APY rows for the 13 serving crops, rows stay grouped by crop year; the whole-year boundary closest to a 70% training-row / 30% test-row split is selected, and no years are randomly mixed. This yields 29,781 training rows (71.56%) from 1997–98 through 2017–18 and 11,835 test rows (28.44%) from 2018–19 through 2022–23. For each supported district/crop/season (or state/crop/season) reference, at least three distinct training years are required.

| Reference | Supported test rows | Coverage | MAE (kg/ha) | RMSE (kg/ha) |
|---|---:|---:|---:|---:|
| District × crop × season median | 7,954 / 11,835 | 67.21% | 1,280.5 | 5,843.7 |
| State × crop × season fallback | 11,215 / 11,835 | 94.76% | 1,238.0 | 4,922.2 |

These errors show substantial spread and long-tail outliers, and do **not** measure whether the app picks the best crop for one farm. They are historical yield-reference errors, not crop-choice accuracy. A confusion matrix is not an appropriate metric for this target. Do not claim 95% real-world accuracy. Independent farm-season validation against agronomist-reviewed recommendations and actual harvests is still needed for any field-accuracy claim.

## Current limitations and safety behavior

- Coverage is limited to Andhra Pradesh, Karnataka, Kerala, Tamil Nadu and Telangana and to crop/season combinations with historical support.
- The latest outcome data is 2022–23, so regional references may miss recent shifts in varieties, irrigation, input costs, pests and markets.
- EcoCrop and TNAU values are broad references; they do not represent district-specific agronomy or a complete water balance. Irrigation source type does not reveal available volume.
- District boundaries and names change over time. Reverse geocoding and APY district codes can fail to align, so exact district support may be unavailable; the app then identifies state fallback.
- NPK is retained with units, but APY has no plot-level soil pairing. The app must not invent nutrient sufficiency cutoffs or claim NPK changes the learned estimate.
- No output means the supported evidence checks did not pass. It is better to abstain than guess.
- The price forecast is a separate six-month mandi-price regression feature; it is not an input to crop suitability, yield, or Farm Twin recommendations.
