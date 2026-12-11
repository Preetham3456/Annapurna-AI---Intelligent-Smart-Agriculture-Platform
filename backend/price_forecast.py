"""Conservative six-month mandi price forecasts from one market's own history.

Prices are monthly modal prices in INR per quintal. The model is accepted only
when walk-forward backtests beat a last-observation baseline and the history is
long, recent, and complete enough to support that test.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

HORIZON = 6
MIN_OBSERVATIONS = 42
MIN_BACKTEST_ORIGINS = 8
MAX_MISSING_FRACTION = 0.10
MAX_CONSECUTIVE_GAP = 2


class ForecastUnavailable(ValueError):
    """Raised when the market history cannot justify a six-month forecast."""


def _features(history: Iterable[float], month: pd.Timestamp) -> list[float]:
    values = list(history)
    row = [np.sin(2 * np.pi * month.month / 12), np.cos(2 * np.pi * month.month / 12), len(values)]
    for lag in (1, 2, 3, 6, 12):
        row.append(values[-lag] if len(values) >= lag else np.nan)
    for window in (3, 6):
        row.append(float(np.mean(values[-window:])) if len(values) >= window else np.nan)
    return row


def _model() -> Ridge:
    return make_pipeline(StandardScaler(), Ridge(alpha=10))


def _max_gap(series: pd.Series) -> int:
    longest = current = 0
    for value in series.isna():
        current = current + 1 if value else 0
        longest = max(longest, current)
    return longest


def _fit_one_step(history: pd.Series):
    X, target = [], []
    for index in range(12, len(history)):
        actual = history.iloc[index]
        if pd.isna(actual):
            continue
        past = history.iloc[:index].interpolate(limit_direction="both").tolist()
        X.append(_features(past, history.index[index]))
        target.append(float(actual))
    if len(target) < 18:
        raise ForecastUnavailable("There are not enough observed monthly prices to fit the model.")
    fitted = _model()
    fitted.fit(pd.DataFrame(X).fillna(0), target)
    return fitted


def evaluate_and_forecast(
    observations: pd.DataFrame,
    *,
    market: str,
    commodity: str,
    quantity_quintals: float | None = None,
    as_of: pd.Timestamp | None = None,
) -> dict:
    """Validate, walk-forward test, then project the next six monthly modal prices.

    ``observations`` must have ``month`` and ``modal_price`` columns. Duplicate
    month values are averaged; missing months are kept missing for coverage and
    then interpolated only inside the historical training windows.
    """
    required = {"month", "modal_price"}
    if not required.issubset(observations.columns):
        raise ForecastUnavailable("The market provider returned an incomplete price history.")
    frame = observations.loc[:, ["month", "modal_price"]].copy()
    frame["month"] = pd.to_datetime(frame["month"], errors="coerce").dt.to_period("M").dt.to_timestamp()
    frame["modal_price"] = pd.to_numeric(frame["modal_price"], errors="coerce")
    frame = frame.dropna(subset=["month"])
    frame = frame[frame["modal_price"].gt(0)]
    if frame.empty:
        raise ForecastUnavailable("This market has no usable historical modal prices for this commodity.")

    monthly = frame.groupby("month")["modal_price"].mean().sort_index().asfreq("MS")
    latest = monthly.last_valid_index()
    now = pd.Timestamp(as_of or pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)).to_period("M").to_timestamp()
    if latest is None or (now.year - latest.year) * 12 + now.month - latest.month > 2:
        raise ForecastUnavailable("This mandi's latest available monthly price is too old for a six-month forecast.")
    observed_count = int(monthly.notna().sum())
    if observed_count < MIN_OBSERVATIONS:
        raise ForecastUnavailable(
            f"This mandi has {observed_count} observed monthly prices; at least {MIN_OBSERVATIONS} are required."
        )
    if float(monthly.isna().mean()) > MAX_MISSING_FRACTION or _max_gap(monthly) > MAX_CONSECUTIVE_GAP:
        raise ForecastUnavailable("This mandi's price history has too many missing months for a reliable six-month forecast.")

    # The final 12 rolling forecast origins assess all six horizons without
    # using any future observation to fit or recursively extend a prediction.
    first_origin = len(monthly) - 18
    origin_indexes = range(max(30, first_origin), len(monthly) - HORIZON)
    model_errors: dict[int, list[tuple[float, float]]] = {h: [] for h in range(1, HORIZON + 1)}
    naive_errors: dict[int, list[tuple[float, float]]] = {h: [] for h in range(1, HORIZON + 1)}

    for origin in origin_indexes:
        train = monthly.iloc[:origin]
        observed_train = train.dropna()
        if len(observed_train) < 30:
            continue
        try:
            model = _fit_one_step(train)
        except ForecastUnavailable:
            continue
        values = train.interpolate(limit_direction="both").tolist()
        for step in range(1, HORIZON + 1):
            target_index = origin + step - 1
            actual = monthly.iloc[target_index]
            if pd.notna(actual):
                prediction = float(model.predict(pd.DataFrame([_features(values, monthly.index[target_index])]).fillna(0))[0])
                model_errors[step].append((float(actual), max(0.0, prediction)))
                naive_errors[step].append((float(actual), float(observed_train.iloc[-1])))
            # Recursive forecasts use only the model's own earlier predictions.
            prediction = float(model.predict(pd.DataFrame([_features(values, monthly.index[target_index])]).fillna(0))[0])
            values.append(max(0.0, prediction))

    horizon_origins = [len(model_errors[h]) for h in model_errors]
    if min(horizon_origins, default=0) < MIN_BACKTEST_ORIGINS:
        raise ForecastUnavailable(
            "The available history does not provide enough six-month walk-forward tests for this mandi."
        )

    model_all = [pair for items in model_errors.values() for pair in items]
    naive_all = [pair for items in naive_errors.values() for pair in items]
    model_mae = float(np.mean([abs(actual - predicted) for actual, predicted in model_all]))
    naive_mae = float(np.mean([abs(actual - predicted) for actual, predicted in naive_all]))
    improvement = (naive_mae - model_mae) / naive_mae if naive_mae else 0.0
    better_horizons = sum(
        np.mean([abs(a - p) for a, p in model_errors[h]]) < np.mean([abs(a - p) for a, p in naive_errors[h]])
        for h in model_errors
    )
    if improvement < 0.05 or better_horizons < 4:
        raise ForecastUnavailable(
            "The walk-forward test did not beat the simple last-price baseline consistently enough; no forecast is shown."
        )

    # Final model is trained on all available history and projected recursively.
    final_model = _fit_one_step(monthly)
    values = monthly.interpolate(limit_direction="both").tolist()
    forecast = []
    for step in range(1, HORIZON + 1):
        month = monthly.index[-1] + pd.offsets.MonthBegin(step)
        estimate = max(0.0, float(final_model.predict(pd.DataFrame([_features(values, month)]).fillna(0))[0]))
        row = {"month": month.strftime("%Y-%m"), "price_per_quintal": round(estimate, 2)}
        if quantity_quintals is not None:
            row["estimated_gross_value"] = round(estimate * quantity_quintals, 2)
        forecast.append(row)
        values.append(estimate)

    mape = float(np.mean([abs(a - p) / a * 100 for a, p in model_all if a > 0]))
    return {
        "commodity": commodity,
        "market": market,
        "unit": "INR per quintal",
        "history": {
            "observed_months": observed_count,
            "from": monthly.first_valid_index().strftime("%Y-%m"),
            "through": latest.strftime("%Y-%m"),
            "missing_months": int(monthly.isna().sum()),
        },
        "backtest": {
            "method": "12 rolling-origin six-month forecasts (where available); baseline: last observed price",
            "origin_count_per_horizon": horizon_origins,
            "model_mae": round(model_mae, 2),
            "baseline_mae": round(naive_mae, 2),
            "model_mape_percent": round(mape, 2),
            "baseline_improvement_percent": round(improvement * 100, 2),
        },
        "forecast": forecast,
        "disclaimer": (
            "Statistical projection from this mandi's historical monthly modal prices. "
            "Backtest error is not a guarantee; prices can change with arrivals, weather, policy, and demand."
        ),
    }
