"""v2.2 correctness and analytics extensions.

The functions in this module deliberately keep the weekly planning model
auditable. They add order-level backlog analysis, component-to-order kitting
reconstruction, paired seed statistics and import-template validation without
pretending that the synthetic scenario is an ERP extraction.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from typing import Any

import numpy as np
import pandas as pd

from .schemas import Scenario


APS_ORDER_COLUMNS_V22 = [
    "order_id",
    "sku",
    "family",
    "quantity",
    "release_week",
    "due_week",
    "priority",
    "route_id",
    "kitting_ready_week",
    "kitting_status",
]


def order_delivery_summary(order_trace: pd.DataFrame) -> dict[str, float | int]:
    """Summarize the order state machine produced by ``run_policy``."""

    if order_trace is None or order_trace.empty:
        return {
            "orders": 0,
            "otif_orders": 0,
            "late_orders": 0,
            "open_orders": 0,
            "otif_rate": 0.0,
            "late_rate": 0.0,
            "full_fill_rate": 0.0,
        }
    status_counts = order_trace["status"].value_counts().to_dict()
    fulfilled = order_trace["ship_week"].notna()
    full_qty = (
        pd.to_numeric(order_trace["shipped_qty"], errors="coerce").fillna(0.0)
        >= pd.to_numeric(order_trace["requested_qty"], errors="coerce").fillna(0.0) - 1e-9
    )
    return {
        "orders": int(len(order_trace)),
        "otif_orders": int(status_counts.get("otif", 0)),
        "late_orders": int(status_counts.get("late", 0)),
        "open_orders": int(status_counts.get("open_backlog", 0) + status_counts.get("lost", 0)),
        "otif_rate": float(order_trace["is_otif"].mean()),
        "late_rate": float((order_trace["status"] == "late").mean()),
        "full_fill_rate": float(full_qty.mean()),
        "fulfilled_units": float(order_trace["shipped_qty"].sum()),
        "requested_units": float(order_trace["requested_qty"].sum()),
    }


def compute_order_kitting(
    production_plan: pd.DataFrame,
    material_plan: pd.DataFrame,
    delay_events: pd.DataFrame,
    scenario: Scenario,
) -> pd.DataFrame:
    """Allocate component supply FIFO to released production orders.

    The weekly simulation does not retain lot-level PO-to-work-order links.
    This reconstruction therefore uses deterministic FIFO allocation by
    component and week. It is a transparent kitting proxy, not an ERP pegging
    report. Initial inventory is available at the first evaluated week.
    """

    first_week = scenario.train_weeks
    supplies: dict[str, deque[tuple[int, float]]] = defaultdict(deque)
    for component in scenario.components:
        initial_qty = float(scenario.initial_component_inventory.get(component, 0.0))
        if initial_qty > 0:
            supplies[component].append((first_week, initial_qty))

    delayed_keys: set[tuple[int, str, float]] = set()
    if material_plan is not None and not material_plan.empty:
        for row in material_plan.itertuples():
            arrival = int(row.arrival_week)
            component = str(row.component)
            quantity = float(row.order_quantity)
            delayed = False
            if delay_events is not None and not delay_events.empty:
                matches = delay_events[
                    (delay_events["original_arrival_week"] == arrival)
                    & (delay_events["component"] == component)
                    & ((delay_events["delayed_quantity"] - quantity).abs() < 1e-6)
                ]
                delayed = not matches.empty
            if not delayed:
                supplies[component].append((arrival, quantity))

    if delay_events is not None and not delay_events.empty:
        for row in delay_events.itertuples():
            supplies[str(row.component)].append(
                (int(row.delayed_arrival_week), float(row.delayed_quantity))
            )

    for component in supplies:
        ordered = sorted(supplies[component], key=lambda item: (item[0], item[1]))
        supplies[component] = deque(ordered)

    if production_plan is None or production_plan.empty:
        return pd.DataFrame(columns=APS_ORDER_COLUMNS_V22)

    # Kitting answers whether the released MPS lot has material. Capacity
    # shortfalls are a separate constraint and should not remove the order.
    quantity_column = (
        "released_mps_quantity"
        if "released_mps_quantity" in production_plan.columns
        else "actual_production"
    )
    planned = production_plan[production_plan[quantity_column] > 0].copy()
    planned = planned.sort_values(["week", "sku"])
    rows: list[dict[str, Any]] = []
    component_available_week: dict[str, int] = {}

    for row in planned.itertuples():
        sku = str(row.sku)
        product = scenario.product_map[sku]
        quantity = int(getattr(row, quantity_column))
        release_week = int(row.week)
        kit_week = release_week
        shortages: list[str] = []

        for component, units_per_product in product.bom.items():
            required_qty = quantity * units_per_product
            queue = supplies[component]
            latest_supply_week = first_week
            remaining = required_qty
            while remaining > 1e-9 and queue:
                arrival_week, available_qty = queue[0]
                latest_supply_week = max(latest_supply_week, arrival_week)
                consumed = min(remaining, available_qty)
                remaining -= consumed
                available_qty -= consumed
                if available_qty <= 1e-9:
                    queue.popleft()
                else:
                    queue[0] = (arrival_week, available_qty)
            if remaining > 1e-9:
                shortages.append(f"{component}:{remaining:.0f}")
                # Remaining demand cannot be kitted from current supply records.
                kit_week = max(kit_week, release_week + scenario.material_lead_time)
            else:
                kit_week = max(kit_week, latest_supply_week)
            component_available_week[component] = latest_supply_week

        family = product.family
        status = "kitted" if not shortages and kit_week <= release_week else (
            "future_arrival" if not shortages else "insufficient_recorded_supply"
        )
        rows.append(
            {
                "order_id": f"PO-W{release_week:02d}-{sku}",
                "sku": sku,
                "family": family,
                "quantity": quantity,
                "release_week": release_week,
                "due_week": release_week + max(1, scenario.production_lead_time),
                "priority": "normal",
                "route_id": f"ROUTE-{family}",
                "kitting_ready_week": max(release_week, kit_week),
                "kitting_status": status if not shortages else f"{status}:{';'.join(shortages)}",
            }
        )
    return pd.DataFrame(rows, columns=APS_ORDER_COLUMNS_V22)


def paired_seed_statistics(
    metrics: pd.DataFrame,
    value_column: str,
    baseline_scenario: str,
    group_column: str = "scenario",
    seed_column: str = "seed",
) -> pd.DataFrame:
    """Compute paired seed deltas against a baseline policy/scenario."""

    if metrics.empty or value_column not in metrics.columns:
        return pd.DataFrame()
    baseline = metrics[metrics[group_column] == baseline_scenario].set_index(seed_column)[value_column]
    rows: list[dict[str, Any]] = []
    for scenario_name, group in metrics.groupby(group_column, sort=False):
        current = group.set_index(seed_column)[value_column]
        paired = pd.concat([baseline.rename("baseline"), current.rename("current")], axis=1).dropna()
        if paired.empty:
            continue
        delta = paired["current"] - paired["baseline"]
        n = int(len(delta))
        mean = float(delta.mean())
        std = float(delta.std(ddof=1)) if n > 1 else 0.0
        ci_half_width = 0.0 if n <= 1 else 2.776 * std / math.sqrt(n)  # df=2 for 3 seeds
        rows.append(
            {
                group_column: scenario_name,
                "metric": value_column,
                "paired_seeds": n,
                "mean": float(current.mean()),
                "baseline_mean": float(baseline.mean()),
                "delta_mean": mean,
                "delta_percent": mean / abs(float(baseline.mean())) if abs(baseline.mean()) > 1e-12 else None,
                "delta_std": std,
                "ci95_low_small_n": mean - ci_half_width,
                "ci95_high_small_n": mean + ci_half_width,
                "ci_warning": "n<=3; interval is descriptive and not robust inferential evidence",
            }
        )
    return pd.DataFrame(rows)


def validate_plan_import(frame: pd.DataFrame, required_columns: list[str]) -> list[str]:
    """Validate an imported planning CSV/Excel table before simulation use."""

    errors: list[str] = []
    missing = [column for column in required_columns if column not in frame.columns]
    if missing:
        return [f"missing columns: {', '.join(missing)}"]
    if frame.empty:
        errors.append("table has no rows")
    for column in required_columns:
        if frame[column].isna().any():
            errors.append(f"{column} contains missing values")
    numeric_keywords = ("week", "quantity", "qty", "lead_time", "cost", "inventory", "demand")
    for column in frame.columns:
        if any(keyword in column for keyword in numeric_keywords):
            numeric = pd.to_numeric(frame[column], errors="coerce")
            if numeric.isna().any():
                errors.append(f"{column} must be numeric")
            elif (numeric < 0).any():
                errors.append(f"{column} contains negative values")
    if "order_id" in frame.columns and frame["order_id"].duplicated().any():
        errors.append("order_id must be unique")
    if {"due_week", "release_week"}.issubset(frame.columns):
        invalid = pd.to_numeric(frame["due_week"], errors="coerce") < pd.to_numeric(
            frame["release_week"], errors="coerce"
        )
        if invalid.any():
            errors.append("due_week cannot precede release_week")
    return errors
