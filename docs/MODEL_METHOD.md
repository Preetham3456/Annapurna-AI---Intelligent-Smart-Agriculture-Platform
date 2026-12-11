# Annapurna AI model methods

## 1. Crop suitability and yield reference

### Problem type

The previous 22-class crop-label classification benchmark is retired. The current approach is **hybrid rules plus a regression reference**. Crop screening is rule-based; historical crop yield in kg/ha is the numeric regression target. The model does not predict a categorical “best crop” from a farm-labeled dataset because no reliable national plot-level suitability labels are available.

### Data and processing

The DES/UPAg APY table contains state, district, crop, season, year, area and production. The pipeline preserves source codes, removes totals and invalid or conflicting rows, checks production units, converts documented mass units to kg, derives kg/ha as production × 1,000 / hectares, and leaves unsupported units and missing values out. No mean imputation is used. The current panel covers five South Indian states and the cleaned training artifact summarizes 13 reviewed crop profiles. See [`CROP_MODEL_ROADMAP.md`](CROP_MODEL_ROADMAP.md) for sources, steps, licenses and limitations.

N/P/K are not APY model features. The interface records each soil value with its own lab-report unit and optional lab-printed Low/Medium/High rating. No national cutoffs are invented. Soil pH and local seasonal climate participate only in a transparent screening layer using broad EcoCrop ranges, crop duration and published planning water requirements.

### Train/test design and metrics

The target is observed APY crop yield at district × crop × season. From 41,616 rows for the 13 serving crops, evaluation uses a chronological holdout at a whole crop-year boundary closest to 70/30, with no random mixing. The training period is 1997–98 through 2017–18 (29,781 rows, 71.56%); the test period is 2018–19 through 2022–23 (11,835 rows, 28.44%). A group is used only after at least three distinct training years. This is a transparent historical-median regression baseline, not a black-box learner. MAE and RMSE are reported in kg/ha along with coverage because this is a numeric target. Confusion matrix, classification accuracy and F1 do not apply.

| Evaluation reference | Test rows covered | Coverage | MAE kg/ha | RMSE kg/ha |
|---|---:|---:|---:|---:|
| Earlier district/crop/season median | 7,954 / 11,835 | 67.21% | 1,280.5 | 5,843.7 |
| Earlier state/crop/season median | 11,215 / 11,835 | 94.76% | 1,238.0 | 4,922.2 |

The runtime ranks a crop by its recent district yield relative to the same crop's state/season reference, rather than comparing unlike crops by raw kg/ha. It shows the historical median, interquartile range, support level, years and cautions. When there is only state evidence, the interface labels it and does not fabricate a district advantage.

### Test and release limits

Automated tests cover data cleaning, supported-state abstention, rain-fed screening, comparable-crop ranking, six-month price forecast backtesting, feature authentication and Twin persistence. This is code-level verification, not external agronomist or field validation. APY reports crops farmers grew and cannot reveal how an unobserved alternative crop would have performed. Historical data ends in 2022–23; error is substantial; soil NPK is not paired with yield. There is no evidence of “95% real-world accuracy.” Do not represent an expected yield as a farmer-level guarantee, profit result or complete agronomic recommendation.

Rebuild the serving artifact after fetching the panel and reviewed EcoCrop source with `scripts/train_crop_recommender.py`. The generated version and chronological evaluation are included in `data/models/south_india_crop_model.json`.

## 2. Six-month mandi price estimate

### Problem type and target

This is **monthly time-series regression**. The target is the selected commodity's monthly AGMARKNET modal wholesale price in the selected mandi, in ₹/quintal. Entered quantity scales the displayed gross value only; it does not affect the predicted unit price. No sell/hold decision, profit or storage economics are calculated.

### Source and preprocessing

The app resolves one selected live-price result to the official commodity, state, district and market identifiers and requests up to four years of AGMARKNET monthly reports. Prices are converted to one modal-price row per month; invalid values are discarded and missing months remain missing. A short-lived signed token joins two bounded history batches for serverless execution.

### Regression model and test

The standardized Ridge regression uses a time index, monthly sine/cosine seasonality, lags 1/2/3/6/12, and trailing 3/6-month means. It recursively predicts six months, fitting each walk-forward origin only on earlier observations. Results require at least 42 observed months, sufficient recent coverage, no long gap, a fresh final observation, at least eight usable origins at every forecast horizon, at least 5% overall MAE improvement over a last-price baseline, and a win at four of six horizons. Otherwise the feature abstains.

The code's synthetic-series tests validate mechanics; the documented live benchmark covers only one rice market and 12 forecast origins. It is not evidence of broad accuracy across crops/mandis. Before making a general accuracy claim, preserve data snapshots and run held-out rolling backtests across independently selected crops, states and markets, including comparison to seasonal-naive baselines. Policy, arrivals, quality, weather, transport and disruptions can cause sharp price changes.

## Classroom report choice of task type

For the **crop model**, the original Kaggle task looked like classification because its label was a crop name, but its evaluation measured only imitation of that file. The replacement is rules + historical **yield regression references** because APY supplies numeric production/area outcomes and no defensible “best crop” label. For the **price feature**, future monthly modal price is naturally a **time-series regression** target. A confusion matrix is suitable only for classification tasks such as the retired benchmark; MAE/RMSE and time-ordered backtesting are appropriate for these numeric targets.
