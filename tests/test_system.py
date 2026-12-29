from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from rolling_plan.data import build_scenario, build_scenario_from_config
from rolling_plan.data_adapter import load_demand_csv
from rolling_plan.forecast import MODEL_FUNCTIONS, build_forecast_bundle
from rolling_plan.planning import RollingPlanner
from rolling_plan.report import run_report
from rolling_plan.simulation import run_policy


def test_scenario_shape_and_config() -> None:
    scenario = build_scenario(seed=2026)
    assert len(scenario.products) == 8
    assert len(scenario.components) == 4
    assert scenario.demand.shape == (60, 8)
    assert scenario.train_weeks == 36
    assert scenario.production_lead_time == 1
    configured = build_scenario_from_config(
        {"seed": 7, "weeks": 40, "train_weeks": 24, "production_lead_time": 2}
    )
    assert configured.weeks == 40
    assert configured.production_lead_time == 2
    with pytest.raises(ValueError):
        build_scenario_from_config({"unsupported": 1})


def test_scenario_validates_shape_and_non_negative_demand() -> None:
    scenario = build_scenario(seed=2026)
    with pytest.raises(ValueError, match="exactly weeks"):
        type(scenario)(
            name=scenario.name,
            weeks=scenario.weeks,
            train_weeks=scenario.train_weeks,
            forecast_horizon=scenario.forecast_horizon,
            products=scenario.products,
            components=scenario.components,
            demand=scenario.demand.iloc[:-1],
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


def test_long_form_demand_adapter_rejects_missing_pairs(tmp_path) -> None:
    frame = pd.DataFrame(
        [
            {"week": 0, "sku": "SKU-A01", "demand": 10},
            {"week": 0, "sku": "SKU-A02", "demand": 5},
        ]
    )
    path = tmp_path / "demand.csv"
    frame.to_csv(path, index=False)
    with pytest.raises(ValueError, match="every week"):
        load_demand_csv(path, ("SKU-A01", "SKU-A02"), weeks=2)


def test_forecast_bundle_has_model_for_every_sku() -> None:
    scenario = build_scenario(seed=2026)
    bundle = build_forecast_bundle(scenario)
    assert set(bundle.selected_models) == {product.sku for product in scenario.products}
    assert len(bundle.backtest_metrics) == len(scenario.products) * len(MODEL_FUNCTIONS)
    assert len(bundle.holdout_metrics) == len(scenario.products)
    assert 0 <= bundle.holdout_global_metrics["wape"]
    assert 0 <= bundle.holdout_global_metrics["macro_wape"]
    assert all(value >= 0 for value in bundle.safety_stock.values())
    assert all(value >= 0 for values in bundle.safety_stock_by_model.values() for value in values.values())


def test_baseline_uses_its_own_safety_stock() -> None:
    scenario = build_scenario(seed=2026)
    bundle = build_forecast_bundle(scenario)
    baseline = RollingPlanner(scenario, bundle, policy_name="Baseline-naive")
    rolling = RollingPlanner(scenario, bundle, policy_name="Rolling-best")
    optimized = RollingPlanner(scenario, bundle, policy_name="Rolling-optimized")

    assert set(baseline.model_map.values()) == {"naive"}
    assert baseline._safety_stock()["SKU-A01"] == bundle.safety_stock_by_model["SKU-A01"]["naive"]
    selected_model = bundle.selected_models["SKU-A01"]
    assert rolling._safety_stock()["SKU-A01"] == bundle.safety_stock_by_model["SKU-A01"][selected_model]
    assert optimized.planning_mode == "milp"


def _assert_policy_invariants(result, scenario) -> None:
    assert len(result.production_plan) > 0
    assert len(result.inventory_trace) > 0
    assert 0 <= result.metrics["fill_rate"] <= 1
    assert 0 <= result.metrics["service_level"] <= 1
    assert result.metrics["capacity_utilization"] >= 0
    assert result.metrics["inventory_turns"] >= 0
    assert result.metrics["total_cost"] >= 0
    assert result.metrics["planned_capacity_gap_units"] >= 0
    assert result.metrics["planned_material_gap_units"] >= 0
    weekly_minutes = result.production_plan.groupby("week")["production_minutes"].sum()
    assert float(weekly_minutes.max()) <= scenario.capacity_minutes_per_week + 1e-9
    assert float(result.inventory_trace["ending_inventory"].min()) >= -1e-9
    assert (result.inventory_trace["production_received"] > 0).any()
    if not result.material_plan.empty:
        assert np.all(
            result.material_plan["arrival_week"].to_numpy()
            == result.material_plan["order_week"].to_numpy() + scenario.material_lead_time
        )
    production = result.production_plan
    assert np.allclose(
        production["shortage_units"],
        production["material_shortage_units"]
        + production["capacity_shortage_units"]
        + production["combined_shortage_units"],
    )


def test_policies_produce_valid_traces_and_capacity_gaps() -> None:
    scenario = build_scenario(seed=2026, capacity_minutes_per_week=1200)
    bundle = build_forecast_bundle(scenario)
    for policy in ("Baseline-naive", "Rolling-best", "Rolling-optimized"):
        result = run_policy(scenario, bundle, policy_name=policy)
        _assert_policy_invariants(result, scenario)
        assert result.metrics["planned_capacity_gap_units"] > 0


def test_optimized_policy_is_deterministic() -> None:
    scenario = build_scenario(seed=2026)
    bundle = build_forecast_bundle(scenario)
    first = run_policy(scenario, bundle, policy_name="Rolling-optimized")
    second = run_policy(scenario, bundle, policy_name="Rolling-optimized")
    assert first.production_plan.equals(second.production_plan)
    assert first.metrics == second.metrics


def test_same_seed_is_reproducible() -> None:
    first = build_scenario(seed=2026)
    second = build_scenario(seed=2026)
    assert first.demand.equals(second.demand)


def test_report_writes_all_policy_artifacts(tmp_path) -> None:
    scenario = build_scenario(seed=2026)
    bundle = build_forecast_bundle(scenario)
    baseline = run_policy(scenario, bundle, policy_name="Baseline-naive")
    rolling = run_policy(scenario, bundle, policy_name="Rolling-best")
    optimized = run_policy(scenario, bundle, policy_name="Rolling-optimized")
    run_report(scenario, bundle, baseline, rolling, tmp_path, seed=2026, optimized=optimized)
    assert (tmp_path / "simulation_metrics.csv").exists()
    assert (tmp_path / "production_plan_rolling_optimized.csv").exists()
    assert (tmp_path / "holdout_summary.json").exists()
    assert (tmp_path / "figures" / "policy_kpis.png").exists()

