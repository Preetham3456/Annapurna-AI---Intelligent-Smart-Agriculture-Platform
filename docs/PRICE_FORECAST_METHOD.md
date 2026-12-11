# Six-month mandi price projection

## Problem type and target

This is a **regression/time-series forecasting** task. The target is the
monthly AGMARKNET modal wholesale price for one selected commodity at one
selected mandi, in rupees per quintal. A forecast is issued for the next six
calendar months. Quantity does not change the per-quintal forecast; the app
multiplies it by the farmer's entered quantity to show an indicative gross
value. Transport, storage, market fees, quality differences, and other costs
are excluded. The app does not recommend when to sell.

## Source and preparation

The app reads the public AGMARKNET 2.0 monthly wholesale-price report. It
matches the selected live-price row to the official commodity, state, district,
and mandi lists, then requests market-wise monthly reports for the selected
commodity and district. Each report provides the selected month, preceding
month, and same month in the preceding year. Two bounded requests collect four
calendar years without making one long serverless request. The history is
averaged to one modal price per month if duplicate rows occur. Invalid, zero,
and non-numeric prices are discarded; missing months remain missing for the
coverage checks.

The first batch is returned in a short-lived signed token and the second batch
completes the series. The token expires after 15 minutes and is tied to the
selected commodity, location, mandi, and quantity. Vercel therefore requires
a stable `SECRET_KEY` in its environment settings.

## Model and validation

The model is a standardised **Ridge regression** using monthly sine/cosine
seasonality, a time index, lags 1, 2, 3, 6, and 12, and trailing 3- and
6-month means. It predicts one month at a time and recursively feeds each
prediction into the next forecast month. All training uses observations before
the forecast origin.

Before showing a forecast, the app checks that the series has at least 42
observed months, at most 10% missing monthly cells, no gap longer than two
consecutive months, and a latest observation no more than two months old. It
then runs up to 12 rolling-origin evaluations, each predicting six months
ahead. It withholds the result if there are fewer than eight usable tests at
any horizon, if aggregate MAE does not improve on the last-observed-price
baseline by at least 5%, or if the model does not beat the baseline at four of
the six forecast horizons.

## Recorded benchmark evidence

The collected Rice / Malur APMC sample contains 55 observed monthly modal
prices over 59 calendar months from January 2022 through November 2026, with
four missing months. Across 12 time-ordered forecast origins per horizon (72
actual monthly comparisons total), Ridge regression achieved:

| Metric | Ridge forecast | Last-price baseline |
|---|---:|---:|
| Mean absolute error | ₹589.28/quintal | ₹765.77/quintal |
| Mean absolute percentage error | 12.09% | 15.7% |
| MAE improvement | 23.05% | — |

This is a useful **single-market demonstration**, not evidence that the model
will be accurate for every crop or mandi. The backtest is intentionally
market-specific and uses only 12 origins. Policy changes, arrivals, weather,
variety, grade, and local disruptions can all change prices. The six-month
values are uncertain projections from price history, not official forward
prices, guarantees, or financial advice. Continue collecting independent
market histories and backtesting before making any broad accuracy claim.

## Live integration smoke check

On 9 December 2026, the running app returned a Rice forecast for Bengaluru
APMC using 48 observed monthly prices from January 2023 through December 2026.
Its 12 rolling-origin tests per horizon reported ₹435.43/quintal model MAE,
₹562.62/quintal last-price-baseline MAE, 8.77% model MAPE, and 22.61% lower
MAE than the baseline. This confirms that the live commodity/market lookup,
history retrieval, and guarded response completed for this one market. The
temporary response series was not archived, so this is a smoke-test result,
not an independently reproducible benchmark or evidence of future accuracy.

## Reproduce the local benchmark

The raw sample used for the reported benchmark is intentionally not included in
the repository. The offline model tests use a deterministic synthetic series;
the real-market numbers above came from the temporary, locally collected
AGMARKNET sample documented in the development record. To regenerate a real
market sample, use the `fetch_monthly_history` adapter in
`backend/agmarknet_history.py` and save the returned monthly observations with
their commodity, state, district, mandi, retrieval time, and response checksum.
