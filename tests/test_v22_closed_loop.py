from __future__ import annotations

import pandas as pd

from rolling_plan.data import build_scenario
from rolling_plan.forecast import build_forecast_bundle
from rolling_plan.simulation import run_policy
from rolling_plan.db import OUTPUT_TABLES, load_outputs_to_sqlite
from rolling_plan.v2_2 import (
    compute_order_kitting,
    order_delivery_summary,
    validate_plan_import,
)


def test_setup_time_and_cost_are_recorded() -> None:
    scenario = build_scenario(seed=2026, weeks=40, train_weeks=36)
    bundle = build_forecast_bundle(scenario)
    result = run_policy(
        scenario,
        bundle,
        "Rolling-optimized",
        mps_enabled=True,
        frozen_weeks=1,
        moq_by_family={"A": 100, "B": 50, "C": 25},
    )
    assert (result.production_plan["mps_lot_increment_units"] >= 0).all()
    assert result.production_plan["mps_lot_increment_units"].sum() > 0
    assert result.metrics["setup_minutes"] > 0
    assert result.metrics["setup_cost"] > 0
    assert {"setup_minutes", "setup_cost"}.issubset(result.production_plan.columns)
    assert result.metrics["total_cost"] >= result.metrics["setup_cost"]


def test_backlog_orders_keep_late_shipment_state() -> None:
    scenario = build_scenario(seed=2026, weeks=40, train_weeks=36)
    bundle = build_forecast_bundle(scenario)
    result = run_policy(
        scenario,
        bundle,
        "Rolling-optimized",
        mps_enabled=True,
        frozen_weeks=1,
        moq_by_family={"A": 1, "B": 1, "C": 1},
        supplier_delay_weeks={"C01": 2},
        backlog_enabled=True,
    )
    orders = result.order_trace
    assert not orders.empty
    assert {"requested_week", "ship_week", "status", "is_otif"}.issubset(orders.columns)
    assert set(orders["status"]).issubset({"otif", "late", "open_backlog"})
    summary = order_delivery_summary(orders)
    assert summary["orders"] == len(orders)
    assert 0 <= summary["otif_rate"] <= 1
    assert result.metrics["backlog_unit_weeks"] >= 0


def test_kitting_table_and_import_validation() -> None:
    scenario = build_scenario(seed=2026, weeks=40, train_weeks=36)
    bundle = build_forecast_bundle(scenario)
    result = run_policy(
        scenario,
        bundle,
        "Rolling-optimized",
        mps_enabled=True,
        supplier_delay_weeks={"C01": 1},
        backlog_enabled=True,
    )
    kitting = compute_order_kitting(
        result.production_plan,
        result.material_plan,
        result.events,
        scenario,
    )
    assert not kitting.empty
    assert kitting["order_id"].is_unique
    assert (kitting["kitting_ready_week"] >= kitting["release_week"]).all()

    errors = validate_plan_import(
        pd.DataFrame({"week": [1], "quantity": [10], "order_id": ["A"]}),
        ["week", "quantity"],
    )
    assert errors == []
    bad = validate_plan_import(
        pd.DataFrame({"week": [1], "quantity": [-1]}),
        ["week", "quantity"],
    )
    assert any("negative" in item for item in bad)


def test_sqlite_loader_maps_all_output_tables(tmp_path) -> None:
    output_dir = tmp_path / "outputs"
    output_dir.mkdir()
    for filename in OUTPUT_TABLES:
        pd.DataFrame({"week": [1], "order_id": ["O1"], "quantity": [1]}).to_csv(
            output_dir / filename, index=False
        )

    db_path = tmp_path / "kpi.sqlite"
    counts = load_outputs_to_sqlite(output_dir, db_path)

    assert counts == {table: 1 for table in OUTPUT_TABLES.values()}
    assert db_path.exists()
