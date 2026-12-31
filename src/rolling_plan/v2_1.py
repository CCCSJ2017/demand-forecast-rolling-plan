"""v2.1 closed-loop planning, order delivery and APS handoff extensions."""

from __future__ import annotations

import math

import pandas as pd

from .data import build_scenario
from .forecast import build_forecast_bundle
from .simulation import run_policy


APS_ORDER_COLUMNS = [
    "order_id",
    "sku",
    "family",
    "quantity",
    "release_week",
    "due_week",
    "priority",
    "route_id",
    "kitting_ready_week",
]


def customer_order_table(inventory_trace: pd.DataFrame) -> pd.DataFrame:
    """Create synthetic customer-order rows at SKU-week granularity.

    The source model has weekly demand rather than real customer order IDs.
    Each positive SKU-week demand bucket is therefore represented as one
    auditable synthetic order. OTIF means full quantity is available in the
    demand week; partial shipments are not treated as on-time-in-full.
    """

    finished = inventory_trace[inventory_trace["record_type"] == "finished"].copy()
    weekly = (
        finished.groupby(["week", "item"], as_index=False)
        .agg(
            requested_qty=("demand", "sum"),
            fulfilled_qty=("sales", "sum"),
            short_qty=("lost_sales", "sum"),
        )
    )
    weekly = weekly[weekly["requested_qty"] > 0].copy()
    weekly["order_id"] = [
        f"CO-W{int(row.week):02d}-{row.item}" for row in weekly.itertuples()
    ]
    weekly["promised_week"] = weekly["week"].astype(int)
    weekly["ship_week"] = weekly.apply(
        lambda row: int(row.week) if row.short_qty <= 1e-9 else pd.NA,
        axis=1,
    )
    weekly["is_otif"] = weekly["short_qty"] <= 1e-9
    weekly["fill_rate"] = (weekly["fulfilled_qty"] / weekly["requested_qty"]).clip(0, 1)
    return weekly[
        [
            "order_id",
            "item",
            "promised_week",
            "ship_week",
            "requested_qty",
            "fulfilled_qty",
            "short_qty",
            "fill_rate",
            "is_otif",
        ]
    ].rename(columns={"item": "sku"})


def export_aps_orders_v21(
    production_plan: pd.DataFrame,
    production_lead_time: int = 1,
) -> pd.DataFrame:
    """Export released weekly production orders with a kitting-ready field."""

    quantity_column = (
        "released_mps_quantity"
        if "released_mps_quantity" in production_plan.columns
        else "requested_production"
    )
    planned = production_plan[production_plan[quantity_column] > 0].copy()
    rows: list[dict[str, object]] = []
    for row in planned.itertuples():
        quantity = int(getattr(row, quantity_column))
        sku_code = str(row.sku).split("-")[1] if "-" in str(row.sku) else "A"
        family = sku_code[0] if sku_code else "A"
        release_week = int(row.week)
        rows.append(
            {
                "order_id": f"PO-W{release_week:02d}-{row.sku}",
                "sku": row.sku,
                "family": family,
                "quantity": quantity,
                "release_week": release_week,
                "due_week": release_week + max(1, production_lead_time),
                "priority": "normal",
                "route_id": f"ROUTE-{family}",
                # Weekly simulation consumes receipts at the start of the
                # production week, so released execution orders are kitted.
                "kitting_ready_week": release_week,
            }
        )
    return pd.DataFrame(rows, columns=APS_ORDER_COLUMNS)


def kitting_arrival_table(material_plan: pd.DataFrame) -> pd.DataFrame:
    """Return purchased-component arrival records used by APS kitting."""

    if material_plan.empty:
        return pd.DataFrame(
            columns=[
                "component",
                "order_week",
                "arrival_week",
                "order_quantity",
                "unit_cost",
                "purchase_cost",
            ]
        )
    columns = [
        "component",
        "order_week",
        "arrival_week",
        "order_quantity",
        "unit_cost",
        "purchase_cost",
    ]
    return material_plan[[c for c in columns if c in material_plan.columns]].copy()


def validate_aps_orders(orders: pd.DataFrame) -> list[str]:
    """Validate the cross-project production-order contract."""

    errors: list[str] = []
    missing = [column for column in APS_ORDER_COLUMNS if column not in orders.columns]
    if missing:
        return [f"missing columns: {', '.join(missing)}"]
    if orders.empty:
        errors.append("order table is empty")
    if (orders["quantity"] <= 0).any():
        errors.append("quantity must be positive")
    if (orders["due_week"] < orders["release_week"]).any():
        errors.append("due_week precedes release_week")
    if orders["order_id"].duplicated().any():
        errors.append("order_id must be unique")
    return errors


def run_closed_loop_matrix(
    seeds: tuple[int, ...] = (2026, 2027, 2028),
    supplier_delay_weeks: int = 1,
) -> tuple[pd.DataFrame, dict[int, object]]:
    """Run MPS/MOQ and supplier-delay scenarios that affect execution."""

    rows: list[dict[str, object]] = []
    details: dict[int, object] = {}
    unit_moq = {"A": 1, "B": 1, "C": 1}
    scenarios: dict[str, dict[str, object]] = {
        "optimized_no_mps_rules": {},
        "freeze_only": {
            "mps_enabled": True,
            "frozen_weeks": 1,
            "moq_by_family": unit_moq,
        },
        "moq_only": {
            "mps_enabled": True,
            "frozen_weeks": 0,
        },
        "mps_freeze_moq": {
            "mps_enabled": True,
            "frozen_weeks": 1,
        },
        "supplier_delay_only": {"supplier_delay_weeks": "DELAY"},
        "mps_plus_supplier_delay": {
            "mps_enabled": True,
            "frozen_weeks": 1,
            "supplier_delay_weeks": "DELAY",
        },
    }
    for seed in seeds:
        scenario = build_scenario(seed=seed)
        bundle = build_forecast_bundle(scenario)
        delay_map = {
            component: supplier_delay_weeks for component in scenario.components[:1]
        }
        for scenario_name, scenario_kwargs in scenarios.items():
            kwargs = dict(scenario_kwargs)
            if kwargs.get("supplier_delay_weeks") == "DELAY":
                kwargs["supplier_delay_weeks"] = delay_map
            result = run_policy(
                scenario,
                bundle,
                policy_name="Rolling-optimized",
                **kwargs,
            )
            rows.append(
                {
                    "seed": seed,
                    "scenario": scenario_name,
                    **result.metrics,
                }
            )
            if seed == 2026:
                details[scenario_name] = result
    return pd.DataFrame(rows), details
