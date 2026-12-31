from rolling_plan.data import build_scenario
from rolling_plan.forecast import build_forecast_bundle
from rolling_plan.simulation import run_policy
from rolling_plan.v2_1 import (
    customer_order_table,
    export_aps_orders_v21,
    validate_aps_orders,
)


def test_mps_and_supplier_delay_change_execution():
    scenario = build_scenario(seed=2026)
    bundle = build_forecast_bundle(scenario)

    mps = run_policy(
        scenario,
        bundle,
        "Rolling-optimized",
        mps_enabled=True,
        frozen_weeks=1,
    )
    assert "released_mps_quantity" in mps.production_plan.columns
    assert mps.metrics["mps_round_up_units"] >= 0
    assert mps.metrics["frozen_schedule_change_units"] >= 0

    delayed = run_policy(
        scenario,
        bundle,
        "Rolling-optimized",
        supplier_delay_weeks={scenario.components[0]: 1},
    )
    assert delayed.metrics["delayed_receipt_units"] > 0
    assert not delayed.events.empty
    assert {"original_arrival_week", "delayed_arrival_week"} <= set(delayed.events.columns)


def test_customer_orders_and_aps_contract():
    scenario = build_scenario(seed=2026)
    bundle = build_forecast_bundle(scenario)
    result = run_policy(scenario, bundle, "Rolling-optimized")

    orders = customer_order_table(result.inventory_trace)
    assert len(orders) > 0
    assert orders["is_otif"].dtype == bool

    aps = export_aps_orders_v21(result.production_plan)
    assert not validate_aps_orders(aps)
    assert "kitting_ready_week" in aps.columns
