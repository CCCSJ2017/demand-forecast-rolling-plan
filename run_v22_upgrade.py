from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from rolling_plan.data import build_scenario
from rolling_plan.forecast import build_forecast_bundle
from rolling_plan.simulation import run_policy
from rolling_plan.v2_1 import (
    APS_ORDER_COLUMNS,
    export_aps_orders_v21,
    kitting_arrival_table,
    validate_aps_orders,
)
from rolling_plan.v2_2 import (
    compute_order_kitting,
    order_delivery_summary,
    paired_seed_statistics,
    validate_plan_import,
)


FAMILY_MOQ = {"A": 20, "B": 10, "C": 5}

SCENARIOS = {
    "baseline_lost_sales": {
        "mps_enabled": False,
        "backlog_enabled": False,
    },
    "freeze_moq_setup": {
        "mps_enabled": True,
        "frozen_weeks": 1,
        "moq_by_family": FAMILY_MOQ,
        "backlog_enabled": False,
    },
    "delay_with_backlog": {
        "mps_enabled": False,
        "supplier_delay": True,
        "backlog_enabled": True,
    },
    "full_freeze_moq_delay_backlog": {
        "mps_enabled": True,
        "frozen_weeks": 1,
        "moq_by_family": FAMILY_MOQ,
        "supplier_delay": True,
        "backlog_enabled": True,
    },
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    seeds = (2026,) if args.quick else (2026, 2027, 2028)
    out = ROOT / "outputs_v2_2"
    out.mkdir(exist_ok=True)

    rows = []
    details = {}
    for seed in seeds:
        scenario = build_scenario(seed=seed)
        bundle = build_forecast_bundle(scenario)
        delay_map = {"C01": 1}
        for name, config in SCENARIOS.items():
            kwargs = {
                key: value
                for key, value in config.items()
                if key not in {"supplier_delay"}
            }
            if config.get("supplier_delay"):
                kwargs["supplier_delay_weeks"] = delay_map
            result = run_policy(
                scenario,
                bundle,
                policy_name="Rolling-optimized",
                **kwargs,
            )
            delivery = order_delivery_summary(result.order_trace)
            rows.append(
                {
                    "seed": seed,
                    "scenario": name,
                    **result.metrics,
                    "order_count": delivery["orders"],
                    "late_order_count": delivery["late_orders"],
                    "open_order_count": delivery["open_orders"],
                    "order_full_fill_rate": delivery["full_fill_rate"],
                }
            )
            if seed == 2026:
                details[name] = (scenario, result)

    metrics = pd.DataFrame(rows)
    metrics.to_csv(out / "closed_loop_v22_summary.csv", index=False, encoding="utf-8-sig")

    stats = []
    for metric in ("fill_rate", "total_cost", "schedule_nervousness_units", "otif_rate"):
        if metric in metrics.columns:
            stats.append(
                paired_seed_statistics(
                    metrics,
                    metric,
                    baseline_scenario="baseline_lost_sales",
                )
            )
    if stats:
        pd.concat(stats, ignore_index=True).to_csv(
            out / "paired_seed_statistics.csv", index=False, encoding="utf-8-sig"
        )

    scenario, full = details["full_freeze_moq_delay_backlog"]
    full.order_trace.to_csv(out / "customer_order_fulfillment.csv", index=False, encoding="utf-8-sig")
    full.production_plan.to_csv(out / "mps_execution_actions_v22.csv", index=False, encoding="utf-8-sig")
    full.inventory_trace.to_csv(out / "inventory_trace_v22.csv", index=False, encoding="utf-8-sig")
    full.material_plan.to_csv(out / "material_orders_v22.csv", index=False, encoding="utf-8-sig")
    full.events.to_csv(out / "supplier_delay_events_v22.csv", index=False, encoding="utf-8-sig")

    arrivals = kitting_arrival_table(full.material_plan)
    arrivals.to_csv(out / "component_arrivals_v22.csv", index=False, encoding="utf-8-sig")
    kitting = compute_order_kitting(
        full.production_plan,
        full.material_plan,
        full.events,
        scenario,
    )
    kitting.to_csv(out / "order_kitting_v22.csv", index=False, encoding="utf-8-sig")

    aps_orders = export_aps_orders_v21(full.production_plan, scenario.production_lead_time)
    # Replace simplified release-week kitting with FIFO component allocation.
    if not kitting.empty:
        aps_orders = aps_orders.drop(columns=["kitting_ready_week"]).merge(
            kitting[["order_id", "kitting_ready_week"]],
            on="order_id",
            how="left",
        )
        aps_orders["kitting_ready_week"] = aps_orders["kitting_ready_week"].fillna(
            aps_orders["release_week"]
        )
    errors = validate_aps_orders(aps_orders[APS_ORDER_COLUMNS])
    if errors:
        raise ValueError("; ".join(errors))
    aps_orders.to_csv(out / "aps_production_orders_v22.csv", index=False, encoding="utf-8-sig")

    template_dir = ROOT / "templates"
    template_dir.mkdir(exist_ok=True)
    templates = {
        "demand_import_template.csv": [
            "week", "SKU-A01", "SKU-A02", "SKU-B01", "SKU-B02", "SKU-B03",
            "SKU-C01", "SKU-C02", "SKU-C03",
        ],
        "bom_import_template.csv": ["sku", "component", "quantity_per_unit"],
        "inventory_import_template.csv": ["item_type", "item_id", "on_hand_qty", "unit_cost"],
        "purchase_order_template.csv": [
            "po_id", "component", "order_week", "original_arrival_week",
            "current_arrival_week", "quantity", "status",
        ],
        "mps_import_template.csv": [
            "order_id", "sku", "family", "quantity", "release_week",
            "due_week", "frozen_flag", "moq", "priority",
        ],
    }
    for filename, columns in templates.items():
        path = template_dir / filename
        if not path.exists():
            pd.DataFrame(columns=columns).to_csv(path, index=False, encoding="utf-8-sig")

    validation_demo = validate_plan_import(
        pd.DataFrame({"week": [1], "quantity": [10], "order_id": ["PO1"]}),
        ["week", "quantity"],
    )
    summary = {
        "version": "2.2.0",
        "quick_mode": args.quick,
        "seeds": list(seeds),
        "backlog": "Enabled only in delay/backlog scenarios; baseline preserves lost-sales semantics.",
        "kitting": "FIFO weekly component allocation; not lot-level ERP pegging.",
        "setup": "Family setup minutes/cost are included in capacity use and total cost.",
        "import_validation_demo_errors": validation_demo,
        "outputs": [
            "closed_loop_v22_summary.csv",
            "paired_seed_statistics.csv",
            "customer_order_fulfillment.csv",
            "order_kitting_v22.csv",
            "aps_production_orders_v22.csv",
        ],
    }
    (out / "v22_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("PMC v2.2 outputs written to", out)
    print(metrics[["seed", "scenario", "fill_rate", "otif_rate", "total_cost", "schedule_nervousness_units"]].to_string(index=False))


if __name__ == "__main__":
    main()
