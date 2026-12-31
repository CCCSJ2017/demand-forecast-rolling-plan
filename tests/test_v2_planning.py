import pandas as pd

from rolling_plan.v2_planning import (
    apply_mps_rules,
    delivery_metrics,
    export_aps_orders,
    plan_stability,
    supplier_delay_stress,
)


def _production_frame():
    return pd.DataFrame(
        [
            {"week": 36, "sku": "SKU-A01", "requested_production": 13, "actual_production": 12},
            {"week": 37, "sku": "SKU-A01", "requested_production": 21, "actual_production": 20},
            {"week": 37, "sku": "SKU-B01", "requested_production": 7, "actual_production": 7},
        ]
    )


def test_frozen_horizon_and_moq():
    frame = apply_mps_rules(_production_frame(), frozen_weeks=1)
    first = frame.iloc[0]
    second_a = frame.iloc[1]
    second_b = frame.iloc[2]
    assert first["frozen"]
    assert first["released_mps_quantity"] == 13
    assert second_a["released_mps_quantity"] == 40
    assert second_b["released_mps_quantity"] == 10
    assert (frame["mps_action"] != "moq_round_up").sum() >= 1


def test_supplier_delay():
    material = pd.DataFrame(
        [{"arrival_week": 38, "component": "C01", "order_quantity": 100, "purchase_cost": 825}]
    )
    delayed = supplier_delay_stress(material, delay_weeks_list=(0, 2))
    assert len(delayed) == 2
    assert delayed["delayed_arrival_week"].max() == 40
    assert "high" in set(delayed["risk_level"])


def test_delivery_and_stability():
    trace = pd.DataFrame(
        [
            {"record_type": "finished", "week": 36, "item": "A", "demand": 10, "sales": 9, "lost_sales": 1, "ending_inventory": 0},
            {"record_type": "finished", "week": 37, "item": "A", "demand": 8, "sales": 8, "lost_sales": 0, "ending_inventory": 2},
        ]
    )
    weekly, metrics = delivery_metrics(trace)
    assert len(weekly) == 2
    assert 0.94 < metrics["weekly_otif_proxy"] < 0.95
    stability = plan_stability(_production_frame())
    assert stability["schedule_nervousness_units"] >= 0


def test_aps_order_schema():
    orders = export_aps_orders(_production_frame())
    assert {"order_id", "sku", "family", "quantity", "release_week", "due_week", "route_id"}.issubset(
        orders.columns
    )
    assert (orders["due_week"] > orders["release_week"]).all()
