from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .forecast import MODEL_FUNCTIONS, _metrics, backtest_series, forecast_series


def load_m4_weekly(
    train_path: Path,
    test_path: Path,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Load a deterministic subset of the public M4 Weekly benchmark."""

    if limit <= 0:
        raise ValueError("limit must be positive")
    train = pd.read_csv(train_path)
    test = pd.read_csv(test_path)
    if len(train) != len(test):
        raise ValueError("M4 train and test files must have the same number of series")
    series: list[dict[str, Any]] = []
    for index in range(min(limit, len(train))):
        history = pd.to_numeric(train.iloc[index], errors="coerce").dropna().to_numpy(dtype=float)
        actual = pd.to_numeric(test.iloc[index, 1:], errors="coerce").dropna().to_numpy(dtype=float)
        if len(history) < 52 or len(actual) == 0:
            continue
        # Keep the public benchmark lightweight while preserving a recent
        # rolling-origin window. The official holdout remains untouched.
        series.append(
            {
                "series_id": f"W{index + 1:03d}",
                "history": history[-520:],
                "actual": actual,
            }
        )
    if not series:
        raise ValueError("No usable M4 Weekly series were found")
    return series


def evaluate_m4_weekly(
    train_path: Path,
    test_path: Path,
    limit: int = 30,
) -> tuple[pd.DataFrame, dict[str, float | int | str]]:
    """Run rolling model selection against the official M4 Weekly holdout."""

    rows: list[dict[str, float | str | int]] = []
    for item in load_m4_weekly(train_path, test_path, limit=limit):
        history = item["history"]
        actual = item["actual"]
        horizon = len(actual)
        metrics, _ = backtest_series(history, horizon=min(13, horizon), min_history=52)
        selected = str(metrics.sort_values(["selection_score", "wape"]).iloc[0]["model"])
        selected_forecast = forecast_series(history, selected, horizon)
        seasonal = forecast_series(history, "seasonal_naive", horizon)
        selected_metrics = _metrics(actual, selected_forecast)
        seasonal_metrics = _metrics(actual, seasonal)
        rows.append(
            {
                "series_id": item["series_id"],
                "history_points": len(history),
                "holdout_points": horizon,
                "selected_model": selected,
                "selected_wape": selected_metrics["wape"],
                "selected_smape": selected_metrics["smape"],
                "selected_bias": selected_metrics["bias"],
                "seasonal_naive_wape": seasonal_metrics["wape"],
                "seasonal_naive_smape": seasonal_metrics["smape"],
                "selected_beats_seasonal_naive": int(
                    selected_metrics["wape"] <= seasonal_metrics["wape"]
                ),
            }
        )
    frame = pd.DataFrame(rows)
    summary: dict[str, float | int | str] = {
        "dataset": "M4 Weekly",
        "series_evaluated": int(len(frame)),
        "selected_mean_wape": float(frame["selected_wape"].mean()),
        "selected_median_wape": float(frame["selected_wape"].median()),
        "seasonal_naive_mean_wape": float(frame["seasonal_naive_wape"].mean()),
        "selected_mean_smape": float(frame["selected_smape"].mean()),
        "seasonal_naive_mean_smape": float(frame["seasonal_naive_smape"].mean()),
        "selected_win_rate": float(frame["selected_beats_seasonal_naive"].mean()),
    }
    return frame, summary


def write_m4_report(
    train_path: Path,
    test_path: Path,
    output_dir: Path,
    limit: int = 30,
) -> dict[str, float | int | str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    frame, summary = evaluate_m4_weekly(train_path, test_path, limit=limit)
    frame.to_csv(output_dir / "public_m4_weekly_series.csv", index=False)
    (output_dir / "public_m4_weekly_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary
