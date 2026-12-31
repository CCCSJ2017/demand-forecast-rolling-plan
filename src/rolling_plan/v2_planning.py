"""PMC v2 extensions: MPS rules, supplier risk, delivery and APS handoff."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from .data import build_scenario
from .forecast import build_forecast_bundle
from .simulation import run_policy


DEFAULT_MOQ = {"A": 20, "B": 10, "C": 5}


def apply_mps_rules(
    production_plan: pd.DataFrame,
    frozen_weeks: int = 1,
    moq_by_family: dict[str, int] | None = None,
) -> pd.DataFrame:
    """Apply a frozen horizon and MOQ/lot rounding to requested MPS quantities.

    The function is an executable planning-policy layer. It does not rewrite
    the already simulated actual production; it shows the released MPS after
    common PMC lot and freeze rules.
    """

    if frozen_weeks < 0:
        raise ValueError("frozen_weeks must be non-negative")
    moq_by_family = DEFAULT_MOQ if moq_by_family is None else moq_by_family
    frame = production_plan.copy()
    first_week = int(frame["week"].min())
    frame["family"] = frame["sku"].astype(str).str.extract(r"SKU-([A-Z])")[0].fillna("A")
    frame["moq"] = frame["family"].map(moq_by_family).fillna(1).astype(int)
    frame["frozen"] = frame["week"] <= first_week + frozen_weeks - 1

    adjusted: list[int] = []
    actions: list[str] = []
    for row in frame.itertuples():
        requested = max(0, int(row.requested_production))
        if row.frozen:
            adjusted.append(requested)
            actions.append("frozen_commit")
            continue
        moq = max(1, int(row.moq))
        rounded = 0 if requested == 0 else int(math.ceil(requested / moq) * moq)
        adjusted.append(rounded)
        if rounded == requested:
            actions.append("as_requested")
        else:
            actions.append("moq_round_up")
    frame["released_mps_quantity"] = adjusted
    frame["mps_action"] = actions
    frame["lot_increment_units"] = frame["released_mps_quantity"] - frame["requested_production"]
    return frame


def supplier_delay_stress(
    material_plan: pd.DataFrame,
    delay_weeks_list: tuple[int, ...] = (0, 1, 2, 3),
) -> pd.DataFrame:
    """Shift purchase-order arrivals under supplier delay scenarios."""

    rows: list[dict[str, object]] = []
    if material_plan.empty:
        return pd.DataFrame(
            columns=[
                "delay_weeks", "order_week", "original_arrival_week",
                "delayed_arrival_week", "component", "order_quantity",
                "purchase_cost", "risk_level",
            ]
        )
    for delay in delay_weeks_list:
        scenario_frame = material_plan.copy()
        scenario_frame["delay_weeks"] = delay
        scenario_frame["original_arrival_week"] = scenario_frame["arrival_week"]
        scenario_frame["delayed_arrival_week"] = scenario_frame["arrival_week"] + delay
        scenario_frame["risk_level"] = np.select(
            [scenario_frame["delay_weeks"] >= 2, scenario_frame["delay_weeks"] >= 1],
            ["high", "watch"],
            default="on_time",
        )
        rows.extend(scenario_frame.to_dict(orient="records"))
    return pd.DataFrame(rows)


def delivery_metrics(inventory_trace: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, float]]:
    """Calculate weekly SKU delivery proxy and aggregate OTIF-like service.

    The source simulation has weekly demand rather than customer order IDs,
    so this is an on-time-in-full proxy at SKU-week granularity, not an
    order-level OTIF statistic.
    """

    finished = inventory_trace[inventory_trace["record_type"] == "finished"].copy()
    weekly = (
        finished.groupby(["week", "item"], as_index=False)
        .agg(
            demand=("demand", "sum"),
            sales=("sales", "sum"),
            lost_sales=("lost_sales", "sum"),
            ending_inventory=("ending_inventory", "last"),
        )
    )
    weekly["otif_proxy"] = np.where(weekly["demand"] > 0, weekly["sales"] / weekly["demand"], 1.0)
    total_demand = float(weekly["demand"].sum())
    total_sales = float(weekly["sales"].sum())
    metrics = {
        "weekly_otif_proxy": total_sales / max(total_demand, 1.0),
        "full_service_sku_week_rate": float((weekly["otif_proxy"] >= 0.999999).mean()),
        "late_or_short_sku_weeks": int((weekly["lost_sales"] > 0).sum()),
        "total_lost_sales": float(weekly["lost_sales"].sum()),
    }
    return weekly, metrics


def plan_stability(production_plan: pd.DataFrame) -> dict[str, float]:
    requested = (
        production_plan.groupby(["week", "sku"], as_index=False)["requested_production"].sum()
    )
    pivot = requested.pivot(index="week", columns="sku", values="requested_production").fillna(0)
    if len(pivot) <= 1:
        return {"schedule_nervousness_units": 0.0, "schedule_change_rate": 0.0}
    changes = pivot.diff().abs().iloc[1:].sum().sum()
    base = pivot.iloc[:-1].sum().sum()
    return {
        "schedule_nervousness_units": float(changes),
        "schedule_change_rate": float(changes / max(base, 1.0)),
    }


def export_aps_orders(
    production_plan: pd.DataFrame,
    production_lead_time: int = 1,
) -> pd.DataFrame:
    """Export released production orders in the cross-project APS schema."""

    actual = production_plan[production_plan["actual_production"] > 0].copy()
    rows: list[dict[str, object]] = []
    for row in actual.itertuples():
        family_match = str(row.sku).split("-")
        family = family_match[1] if len(family_match) > 1 else "A"
        rows.append(
            {
                "order_id": f"PO-W{int(row.week):02d}-{row.sku}",
                "sku": row.sku,
                "family": family,
                "quantity": int(row.actual_production),
                "release_week": int(row.week),
                "due_week": int(row.week + production_lead_time),
                "priority": "normal",
                "route_id": f"ROUTE-{family}",
            }
        )
    return pd.DataFrame(rows)


def run_seed_matrix(
    seeds: tuple[int, ...] = (2026, 2027, 2028),
    policies: tuple[str, ...] = ("Baseline-naive", "Rolling-best", "Rolling-optimized"),
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for seed in seeds:
        scenario = build_scenario(seed=seed)
        bundle = build_forecast_bundle(scenario)
        for policy in policies:
            result = run_policy(scenario, bundle, policy_name=policy)
            row = {"seed": seed, **result.metrics}
            rows.append(row)
    frame = pd.DataFrame(rows)
    return frame


def run_lead_time_stress(seed: int = 2026, lead_times: tuple[int, ...] = (2, 3, 4)) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    base = build_scenario(seed=seed)
    bundle = build_forecast_bundle(base)
    for lead_time in lead_times:
        scenario = replace(base, material_lead_time=lead_time)
        result = run_policy(scenario, bundle, policy_name="Rolling-optimized")
        rows.append(
            {
                "material_lead_time_weeks": lead_time,
                **{
                    key: result.metrics[key]
                    for key in (
                        "fill_rate",
                        "lost_sales",
                        "average_component_inventory",
                        "material_shortage_units",
                        "total_cost",
                        "inventory_turns",
                    )
                },
            }
        )
    return pd.DataFrame(rows)
