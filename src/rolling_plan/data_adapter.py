from __future__ import annotations

from pathlib import Path

import pandas as pd

from .schemas import Scenario


REQUIRED_COLUMNS = {"week", "sku", "demand"}


def load_demand_csv(
    path: Path,
    skus: tuple[str, ...],
    weeks: int,
) -> pd.DataFrame:
    """Load a long-form demand file and return the model's wide format.

    The adapter intentionally validates only the demand path. Product master,
    BOM, inventory and cost data remain part of the scenario configuration and
    must be replaced separately for an enterprise study.
    """

    frame = pd.read_csv(path)
    missing = REQUIRED_COLUMNS - set(frame.columns)
    if missing:
        raise ValueError("Demand CSV is missing columns: " + ", ".join(sorted(missing)))
    if frame[list(REQUIRED_COLUMNS)].isna().any().any():
        raise ValueError("Demand CSV contains missing week, sku or demand values")
    if frame["sku"].astype(str).isin(set(skus)).eq(False).any():
        unknown = sorted(set(frame["sku"].astype(str)) - set(skus))
        raise ValueError("Demand CSV contains unknown SKUs: " + ", ".join(unknown))
    numeric_week = pd.to_numeric(frame["week"], errors="coerce")
    numeric_demand = pd.to_numeric(frame["demand"], errors="coerce")
    if numeric_week.isna().any() or numeric_demand.isna().any():
        raise ValueError("week and demand must be numeric")
    if (numeric_demand < 0).any():
        raise ValueError("demand must be non-negative")
    frame = frame.assign(
        week=numeric_week.astype(int),
        sku=frame["sku"].astype(str),
        demand=numeric_demand.astype(float),
    )
    if frame.duplicated(["week", "sku"]).any():
        raise ValueError("Demand CSV contains duplicate week/SKU rows")
    expected_weeks = set(range(weeks))
    if set(frame["week"]) != expected_weeks:
        raise ValueError("Demand CSV must contain every week from 0 to weeks - 1")
    expected_pairs = {(week, sku) for week in expected_weeks for sku in skus}
    actual_pairs = set(zip(frame["week"], frame["sku"]))
    missing_pairs = expected_pairs - actual_pairs
    if missing_pairs:
        preview = sorted(missing_pairs)[:5]
        raise ValueError(f"Demand CSV is missing week/SKU rows, for example {preview}")
    wide = (
        frame.pivot(index="week", columns="sku", values="demand")
        .reindex(index=range(weeks), columns=list(skus))
        .fillna(0.0)
    )
    return wide.round().astype(int)


def replace_scenario_demand(scenario: Scenario, path: Path) -> Scenario:
    """Return a validated scenario using demand loaded from a long-form CSV."""

    demand = load_demand_csv(
        path=path,
        skus=tuple(product.sku for product in scenario.products),
        weeks=scenario.weeks,
    )
    return Scenario(
        name=scenario.name + " (external demand adapter)",
        weeks=scenario.weeks,
        train_weeks=scenario.train_weeks,
        forecast_horizon=scenario.forecast_horizon,
        products=scenario.products,
        components=scenario.components,
        demand=demand,
        capacity_minutes_per_week=scenario.capacity_minutes_per_week,
        material_lead_time=scenario.material_lead_time,
        initial_finished_inventory=scenario.initial_finished_inventory,
        initial_component_inventory=scenario.initial_component_inventory,
        seed=scenario.seed,
        production_lead_time=scenario.production_lead_time,
        component_unit_costs=scenario.component_unit_costs,
        component_holding_cost_per_unit_week=scenario.component_holding_cost_per_unit_week,
        purchase_order_cost=scenario.purchase_order_cost,
    )
