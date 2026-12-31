from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from rolling_plan.data import build_scenario
from rolling_plan.forecast import build_forecast_bundle
from rolling_plan.simulation import run_policy
from rolling_plan.v2_planning import (
    apply_mps_rules,
    delivery_metrics,
    export_aps_orders,
    plan_stability,
    run_lead_time_stress,
    run_seed_matrix,
    supplier_delay_stress,
)


def main() -> None:
    output = ROOT / "outputs_v2"
    output.mkdir(exist_ok=True)

    scenario = build_scenario(seed=2026)
    bundle = build_forecast_bundle(scenario)
    result = run_policy(scenario, bundle, policy_name="Rolling-optimized")

    mps = apply_mps_rules(result.production_plan, frozen_weeks=1)
    mps.to_csv(output / "executable_mps_rules.csv", index=False, encoding="utf-8-sig")

    supplier = supplier_delay_stress(result.material_plan)
    supplier.to_csv(output / "supplier_delay_stress.csv", index=False, encoding="utf-8-sig")

    delivery_weekly, delivery = delivery_metrics(result.inventory_trace)
    delivery_weekly.to_csv(output / "weekly_delivery_metrics.csv", index=False, encoding="utf-8-sig")

    stability = plan_stability(result.production_plan)
    orders = export_aps_orders(result.production_plan, scenario.production_lead_time)
    orders.to_csv(output / "aps_production_orders.csv", index=False, encoding="utf-8-sig")

    seed_matrix = run_seed_matrix()
    seed_matrix.to_csv(output / "multi_seed_summary.csv", index=False, encoding="utf-8-sig")

    lead_stress = run_lead_time_stress()
    lead_stress.to_csv(output / "supplier_lead_time_scenarios.csv", index=False, encoding="utf-8-sig")

    summary = {
        "version": "2.0.0",
        "data_nature": "self-built synthetic demand, BOM, cost and lead-time scenario",
        "mps_rows": int(len(mps)),
        "aps_orders": int(len(orders)),
        "supplier_delay_rows": int(len(supplier)),
        "delivery_metrics": delivery,
        "plan_stability": stability,
        "seed_count": 3,
        "lead_time_scenarios": list((2, 3, 4)),
        "note": "OTIF is a weekly SKU full-service proxy because source data has no customer order IDs.",
    }
    (output / "v2_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("Demand/PMC v2 outputs written to", output)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
