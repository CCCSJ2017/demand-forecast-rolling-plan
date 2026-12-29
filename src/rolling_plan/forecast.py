from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd

from .schemas import ForecastBundle, Scenario


ForecastFunction = Callable[[np.ndarray, int], np.ndarray]


def naive_last(history: np.ndarray, horizon: int) -> np.ndarray:
    value = float(history[-1]) if len(history) else 0.0
    return np.repeat(max(0.0, value), horizon)


def moving_average(history: np.ndarray, horizon: int, window: int = 4) -> np.ndarray:
    if len(history) == 0:
        return np.zeros(horizon)
    value = float(np.mean(history[-min(window, len(history)) :]))
    return np.repeat(max(0.0, value), horizon)


def seasonal_naive(history: np.ndarray, horizon: int, period: int = 13) -> np.ndarray:
    if len(history) < period:
        return moving_average(history, horizon, window=4)
    values = [float(history[-period + (index % period)]) for index in range(horizon)]
    return np.maximum(0.0, np.asarray(values))


def holt_linear(history: np.ndarray, horizon: int, alpha: float = 0.45, beta: float = 0.20) -> np.ndarray:
    values = np.asarray(history, dtype=float)
    if len(values) == 0:
        return np.zeros(horizon)
    if len(values) == 1:
        return np.repeat(max(0.0, values[0]), horizon)
    level = values[0]
    trend = values[1] - values[0]
    for value in values[1:]:
        previous_level = level
        level = alpha * value + (1 - alpha) * (level + trend)
        trend = beta * (level - previous_level) + (1 - beta) * trend
    forecast = np.asarray([level + (step + 1) * trend for step in range(horizon)])
    return np.maximum(0.0, forecast)


def croston(history: np.ndarray, horizon: int, alpha: float = 0.20) -> np.ndarray:
    """Syntetos-Boylan adjusted Croston forecast for intermittent demand."""

    values = np.asarray(history, dtype=float)
    nonzero = np.flatnonzero(values > 0)
    if len(nonzero) == 0:
        return np.zeros(horizon)
    demand_estimate = float(values[nonzero[0]])
    interval_estimate = float(max(1, nonzero[0] + 1))
    last_nonzero = int(nonzero[0])
    for index in nonzero[1:]:
        interval = max(1, int(index) - last_nonzero)
        demand_estimate = alpha * float(values[index]) + (1 - alpha) * demand_estimate
        interval_estimate = alpha * interval + (1 - alpha) * interval_estimate
        last_nonzero = int(index)
    rate = demand_estimate / max(interval_estimate, 1e-6) * (1 - alpha / 2)
    return np.repeat(max(0.0, rate), horizon)


def tsb(
    history: np.ndarray,
    horizon: int,
    demand_alpha: float = 0.20,
    occurrence_alpha: float = 0.20,
) -> np.ndarray:
    """Teunter-Syntetos-Babai forecast for intermittent demand."""

    values = np.asarray(history, dtype=float)
    nonzero = values[values > 0]
    if len(nonzero) == 0:
        return np.zeros(horizon)
    demand_estimate = float(nonzero[0])
    occurrence_probability = float(values[0] > 0)
    for value in values:
        occurrence = float(value > 0)
        occurrence_probability = (
            occurrence_alpha * occurrence + (1 - occurrence_alpha) * occurrence_probability
        )
        if occurrence:
            demand_estimate = demand_alpha * float(value) + (1 - demand_alpha) * demand_estimate
    rate = max(0.0, demand_estimate * occurrence_probability)
    return np.repeat(rate, horizon)


def ridge_lag(history: np.ndarray, horizon: int, lags: int = 4, alpha: float = 5.0) -> np.ndarray:
    values = np.asarray(history, dtype=float)
    if len(values) < max(8, lags + 2):
        return moving_average(values, horizon, window=4)
    start = lags
    features = []
    targets = []
    for index in range(start, len(values)):
        features.append(_ridge_features(values, index, lags))
        targets.append(values[index])
    x = np.asarray(features)
    y = np.asarray(targets)
    penalty = np.eye(x.shape[1]) * alpha
    penalty[0, 0] = 0.0
    coefficients = np.linalg.solve(x.T @ x + penalty, x.T @ y)
    rolling = list(values)
    output: list[float] = []
    for _ in range(horizon):
        feature = _ridge_features(np.asarray(rolling, dtype=float), len(rolling), lags)
        prediction = max(0.0, float(np.asarray(feature) @ coefficients))
        output.append(prediction)
        rolling.append(prediction)
    return np.asarray(output)


def _ridge_features(values: np.ndarray, index: int, lags: int) -> list[float]:
    recent = [float(values[index - lag]) for lag in range(1, lags + 1)]
    rolling_mean = float(np.mean(values[max(0, index - 4) : index]))
    seasonal_sin = float(np.sin(2 * np.pi * index / 13))
    seasonal_cos = float(np.cos(2 * np.pi * index / 13))
    return [1.0, *recent, rolling_mean, seasonal_sin, seasonal_cos]


MODEL_FUNCTIONS: dict[str, ForecastFunction] = {
    "naive": naive_last,
    "moving_average": moving_average,
    "seasonal_naive": seasonal_naive,
    "holt": holt_linear,
    "croston": croston,
    "tsb": tsb,
    "ridge_lag": ridge_lag,
}


def forecast_series(history: np.ndarray, method: str, horizon: int) -> np.ndarray:
    if method not in MODEL_FUNCTIONS:
        raise KeyError(f"Unknown forecast method: {method}")
    return MODEL_FUNCTIONS[method](np.asarray(history, dtype=float), horizon)


def _metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    error = predicted - actual
    denominator = max(float(np.sum(np.abs(actual))), 1.0)
    nonzero = np.abs(actual) > 1e-8
    mape = float(np.mean(np.abs(error[nonzero] / actual[nonzero]))) if np.any(nonzero) else 0.0
    mae = float(np.mean(np.abs(error)))
    rmse = float(np.sqrt(np.mean(error**2)))
    wape = float(np.sum(np.abs(error)) / denominator)
    bias = float(np.mean(error))
    smape_denominator = np.abs(actual) + np.abs(predicted)
    smape_terms = np.divide(
        2.0 * np.abs(error),
        smape_denominator,
        out=np.zeros_like(error),
        where=smape_denominator > 1e-8,
    )
    smape = float(np.mean(smape_terms))
    return {"mae": mae, "rmse": rmse, "wape": wape, "mape": mape, "smape": smape, "bias": bias}


def backtest_series(
    series: np.ndarray,
    horizon: int,
    min_history: int = 13,
) -> tuple[pd.DataFrame, dict[str, list[float]]]:
    rows: list[dict[str, float | str]] = []
    residuals: dict[str, list[float]] = {method: [] for method in MODEL_FUNCTIONS}
    values = np.asarray(series, dtype=float)
    origins = range(min_history, len(values) - horizon + 1)
    for method in MODEL_FUNCTIONS:
        all_actual: list[float] = []
        all_predicted: list[float] = []
        for origin in origins:
            actual = values[origin : origin + horizon]
            predicted = forecast_series(values[:origin], method, horizon)
            all_actual.extend(actual.tolist())
            all_predicted.extend(predicted.tolist())
            # Use one-step errors for safety-stock estimation. Multi-step errors
            # are retained in the aggregate backtest metrics but overlap across
            # origins and would overstate the effective residual sample size.
            residuals[method].append(float(actual[0] - predicted[0]))
        metric = _metrics(np.asarray(all_actual), np.asarray(all_predicted))
        scale = max(float(np.mean(np.abs(all_actual))), 1.0)
        score = metric["wape"] + 0.12 * abs(metric["bias"]) / scale
        rows.append({"model": method, **metric, "selection_score": score})
    return pd.DataFrame(rows), residuals


def classify_abc_xyz(scenario: Scenario) -> pd.DataFrame:
    train = scenario.demand.iloc[: scenario.train_weeks]
    rows = []
    values = []
    for product in scenario.products:
        series = train[product.sku].to_numpy(dtype=float)
        period_value = float(series.sum() * product.unit_value)
        annualized_value = period_value * 52.0 / max(scenario.train_weeks, 1)
        mean = float(series.mean())
        cv = float(series.std(ddof=1) / mean) if mean > 0 and len(series) > 1 else 0.0
        values.append((product.sku, period_value, annualized_value, cv))
    values.sort(key=lambda item: item[1], reverse=True)
    total = max(sum(value[1] for value in values), 1.0)
    cumulative = 0.0
    for sku, period_value, annualized_value, cv in values:
        cumulative += period_value
        abc = "A" if cumulative / total <= 0.80 else "B" if cumulative / total <= 0.95 else "C"
        xyz = "X" if cv < 0.50 else "Y" if cv < 1.00 else "Z"
        rows.append(
            {
                "sku": sku,
                "period_value": period_value,
                "annual_value": annualized_value,
                "cv": cv,
                "abc": abc,
                "xyz": xyz,
                "abc_xyz": abc + xyz,
            }
        )
    return pd.DataFrame(rows).sort_values("sku").reset_index(drop=True)


def build_forecast_bundle(scenario: Scenario) -> ForecastBundle:
    train = scenario.demand.iloc[: scenario.train_weeks]
    backtest_rows: list[dict[str, float | str]] = []
    selected_models: dict[str, str] = {}
    residuals: dict[str, list[float]] = {}
    residuals_by_model: dict[str, dict[str, list[float]]] = {}
    forecasts: dict[str, np.ndarray] = {}
    for product in scenario.products:
        metrics, residual_by_model = backtest_series(
            train[product.sku].to_numpy(dtype=float),
            horizon=scenario.forecast_horizon,
        )
        metrics.insert(0, "sku", product.sku)
        backtest_rows.extend(metrics.to_dict("records"))
        intermittent = float(np.mean(train[product.sku].to_numpy(dtype=float) == 0.0)) >= 0.20
        if intermittent:
            candidate_metrics = metrics[metrics["model"].isin({"naive", "moving_average", "croston", "tsb"})]
        else:
            candidate_metrics = metrics
        selected = str(candidate_metrics.sort_values(["selection_score", "wape"]).iloc[0]["model"])
        selected_models[product.sku] = selected
        residuals[product.sku] = residual_by_model[selected]
        residuals_by_model[product.sku] = residual_by_model
        forecasts[product.sku] = forecast_series(
            train[product.sku].to_numpy(dtype=float), selected, scenario.weeks - scenario.train_weeks
        )
    backtest_frame = pd.DataFrame(backtest_rows)
    selection_frame = pd.DataFrame(
        [{"sku": sku, "selected_model": model} for sku, model in selected_models.items()]
    ).merge(
        backtest_frame[backtest_frame["model"].isin(selected_models.values())],
        left_on=["sku", "selected_model"],
        right_on=["sku", "model"],
        how="left",
    )
    forecast_frame = pd.DataFrame(forecasts, index=range(scenario.train_weeks, scenario.weeks))
    abc_xyz = classify_abc_xyz(scenario)
    service_z = {"A": 1.65, "B": 1.28, "C": 1.04}
    safety_stock_by_model: dict[str, dict[str, float]] = {}
    safety_stock: dict[str, float] = {}
    protection_period = max(1, scenario.material_lead_time + 1)
    for row in abc_xyz.to_dict("records"):
        sku = row["sku"]
        model_safety: dict[str, float] = {}
        for model, model_residuals in residuals_by_model[sku].items():
            error_std = float(np.std(model_residuals, ddof=1)) if len(model_residuals) > 1 else 0.0
            model_safety[model] = round(service_z[row["abc"]] * error_std * np.sqrt(protection_period), 1)
        safety_stock_by_model[sku] = model_safety
        safety_stock[sku] = model_safety[selected_models[sku]]

    holdout = scenario.demand.iloc[scenario.train_weeks :]
    holdout_rows: list[dict[str, float | str]] = []
    for product in scenario.products:
        actual = holdout[product.sku].to_numpy(dtype=float)
        predicted = forecast_frame[product.sku].to_numpy(dtype=float)
        holdout_rows.append(
            {
                "sku": product.sku,
                "model": selected_models[product.sku],
                **_metrics(actual, predicted),
            }
        )
    holdout_metrics = pd.DataFrame(holdout_rows)
    holdout_actual = holdout.to_numpy(dtype=float).reshape(-1)
    holdout_predicted = forecast_frame.to_numpy(dtype=float).reshape(-1)
    holdout_global = _metrics(holdout_actual, holdout_predicted)
    holdout_global["macro_wape"] = float(holdout_metrics["wape"].mean())
    return ForecastBundle(
        selected_models=selected_models,
        backtest_metrics=backtest_frame,
        model_selection=selection_frame,
        residuals=residuals,
        train_forecast=forecast_frame,
        abc_xyz=abc_xyz,
        safety_stock=safety_stock,
        holdout_metrics=holdout_metrics,
        safety_stock_by_model=safety_stock_by_model,
        holdout_global_metrics=holdout_global,
    )


def rolling_forecast(history: pd.DataFrame, model_map: dict[str, str], horizon: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            sku: forecast_series(history[sku].to_numpy(dtype=float), method, horizon)
            for sku, method in model_map.items()
        },
        index=range(horizon),
    )

