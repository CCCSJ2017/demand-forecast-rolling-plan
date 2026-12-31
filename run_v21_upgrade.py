from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from rolling_plan.v2_1 import (
    customer_order_table,
    export_aps_orders_v21,
    kitting_arrival_table,
    run_closed_loop_matrix,
    validate_aps_orders,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="run one seed for CI smoke test")
    args = parser.parse_args()

    output = ROOT / "outputs_v2_1"
    output.mkdir(exist_ok=True)
    seeds = (2026,) if args.quick else (2026, 2027, 2028)

    summary, details = run_closed_loop_matrix(seeds=seeds)
    summary.to_csv(output / "closed_loop_policy_summary.csv", index=False, encoding="utf-8-sig")

    mps_result = details["mps_freeze_moq"]
    mps_result.production_plan.to_csv(
        output / "mps_execution_actions.csv", index=False, encoding="utf-8-sig"
    )

    delay_frames = []
    for name in ("supplier_delay_only", "mps_plus_supplier_delay"):
        events = details[name].events.copy()
        if not events.empty:
            events["scenario"] = name
            delay_frames.append(events)
    delay_events = pd.concat(delay_frames, ignore_index=True) if delay_frames else pd.DataFrame()
    delay_events.to_csv(output / "supplier_delay_events.csv", index=False, encoding="utf-8-sig")

    orders = export_aps_orders_v21(mps_result.production_plan)
    errors = validate_aps_orders(orders)
    if errors:
        raise ValueError("; ".join(errors))
    orders.to_csv(output / "aps_production_orders_v21.csv", index=False, encoding="utf-8-sig")
    # Stable cross-project filename for the FJSP sync script.
    orders.to_csv(output / "aps_production_orders.csv", index=False, encoding="utf-8-sig")

    arrivals = kitting_arrival_table(mps_result.material_plan)
    arrivals.to_csv(output / "component_arrivals.csv", index=False, encoding="utf-8-sig")

    customer_orders = customer_order_table(mps_result.inventory_trace)
    customer_orders.to_csv(output / "customer_order_otif.csv", index=False, encoding="utf-8-sig")

    otif_summary = {
        "order_count": int(len(customer_orders)),
        "otif_order_rate": float(customer_orders["is_otif"].mean()),
        "full_fill_rate": float(
            customer_orders["fulfilled_qty"].sum() / customer_orders["requested_qty"].sum()
        ),
        "short_orders": int((~customer_orders["is_otif"]).sum()),
        "granularity": "one synthetic customer order per positive SKU-week demand bucket",
    }
    payload = {
        "version": "2.1.0",
        "quick_mode": args.quick,
        "seed_count": len(seeds),
        "closed_loop_note": "MOQ/freeze and supplier delays now change executable production/material receipts.",
        "customer_order_otif": otif_summary,
        "aps_orders": int(len(orders)),
        "supplier_delay_events": int(len(delay_events)),
        "mps_round_up_units": int(mps_result.metrics["mps_round_up_units"]),
    }
    (output / "v21_summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("PMC v2.1 outputs written to", output)
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
