from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .data import build_scenario_from_config
from .data_adapter import replace_scenario_demand
from .forecast import build_forecast_bundle
from .report import run_report, run_replications
from .simulation import run_policy
from .public_benchmark import write_m4_report


def _load_config(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Scenario configuration must be a JSON object")
    return payload


def main() -> None:
    project_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="需求预测与滚动生产计划仿真")
    parser.add_argument("--output", default="outputs", help="输出目录")
    parser.add_argument("--seed", type=int, default=2026, help="随机种子")
    parser.add_argument("--config", type=Path, default=None, help="场景 JSON 配置文件")
    parser.add_argument(
        "--demand-csv",
        type=Path,
        default=None,
        help="可选的长表需求 CSV，列为 week、sku、demand",
    )
    parser.add_argument(
        "--replications",
        type=int,
        default=12,
        help="多随机种子复跑次数，设置为 0 可关闭",
    )
    parser.add_argument(
        "--public-series",
        type=int,
        default=10,
        help="M4 Weekly public benchmark series count",
    )
    parser.add_argument(
        "--no-public-benchmark",
        action="store_true",
        help="Skip the bundled M4 Weekly public benchmark",
    )
    args = parser.parse_args()

    if args.replications < 0:
        parser.error("--replications must be non-negative")

    scenario_config = _load_config(args.config)
    scenario_config["seed"] = args.seed
    scenario = build_scenario_from_config(scenario_config)
    if args.demand_csv is not None:
        scenario = replace_scenario_demand(scenario, args.demand_csv)
    forecast_bundle = build_forecast_bundle(scenario)
    baseline = run_policy(scenario, forecast_bundle, policy_name="Baseline-naive")
    rolling = run_policy(scenario, forecast_bundle, policy_name="Rolling-best")
    optimized = run_policy(scenario, forecast_bundle, policy_name="Rolling-optimized")
    replication_metrics = (
        run_replications(args.seed, args.replications, scenario_config) if args.replications else None
    )
    output_dir = Path(args.output)
    if not output_dir.is_absolute():
        output_dir = Path.cwd() / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "data_source.json").write_text(
        json.dumps(
            {
                "demand_source": (
                    str(args.demand_csv.resolve())
                    if args.demand_csv is not None
                    else "self-built synthetic scenario"
                ),
                "product_master_source": "scenario configuration",
                "bom_source": "scenario configuration",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    result = run_report(
        scenario=scenario,
        forecast_bundle=forecast_bundle,
        baseline=baseline,
        rolling=rolling,
        optimized=optimized,
        output_dir=output_dir,
        seed=args.seed,
        replication_metrics=replication_metrics,
    )
    if not args.no_public_benchmark:
        public_summary = write_m4_report(
            project_root / "data/public/m4_weekly/Weekly-train.csv",
            project_root / "data/public/m4_weekly/Weekly-test.csv",
            output_dir,
            limit=args.public_series,
        )
        result["headline"]["public_m4_selected_mean_wape"] = (
            f"{public_summary['selected_mean_wape']:.4f}"
        )
    print("Demand forecasting and rolling production planning project complete")
    print(f"Output directory: {output_dir.resolve()}")
    for key, value in result["headline"].items():
        print(f"{key}: {value}")
    if replication_metrics is not None:
        print(f"replications: {len(replication_metrics)}")
        print(f"mean_greedy_fill_rate_delta_pp: {replication_metrics['fill_rate_delta_pp'].mean():.2f}")
        print(
            "mean_optimized_fill_rate_delta_pp: "
            f"{replication_metrics['optimized_fill_rate_delta_pp'].mean():.2f}"
        )


if __name__ == "__main__":
    main()

