from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

import matplotlib.pyplot as plt
import pandas as pd

from .data import build_scenario_from_config, write_data_snapshot
from .forecast import build_forecast_bundle
from .schemas import ForecastBundle, PolicyResult, Scenario
from .simulation import run_policy


def _ensure_figures(output_dir: Path) -> Path:
    figures = output_dir / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    return figures


def _plot_forecast_models(output_dir: Path, bundle: ForecastBundle) -> None:
    frame = bundle.backtest_metrics.groupby("model", as_index=False)["wape"].mean().sort_values("wape")
    fig, ax = plt.subplots(figsize=(9, 5))
    bars = ax.bar(frame["model"], frame["wape"], color="#2c7fb8")
    ax.set_ylabel("Mean WAPE")
    ax.set_title("Backtest forecast model comparison")
    ax.grid(axis="y", alpha=0.25)
    for bar, value in zip(bars, frame["wape"]):
        ax.text(bar.get_x() + bar.get_width() / 2, value, f"{value:.3f}", ha="center", va="bottom")
    fig.tight_layout()
    fig.savefig(output_dir / "figures" / "forecast_model_comparison.png", dpi=180)
    plt.close(fig)


def _plot_forecast_holdout(output_dir: Path, scenario: Scenario, bundle: ForecastBundle) -> None:
    actual = scenario.demand.iloc[scenario.train_weeks :]
    top_skus = scenario.demand.iloc[: scenario.train_weeks].sum().sort_values(ascending=False).head(4).index
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    for axis, sku in zip(axes.flat, top_skus):
        history = scenario.demand.loc[: scenario.train_weeks - 1, sku]
        axis.plot(history.index, history.values, label="History", color="#555555")
        axis.plot(actual.index, actual[sku], label="Actual holdout", color="#e08e3c")
        axis.plot(
            bundle.train_forecast.index,
            bundle.train_forecast[sku],
            label=f"Forecast ({bundle.selected_models[sku]})",
            color="#2c7fb8",
        )
        axis.axvline(scenario.train_weeks - 0.5, color="#777777", linestyle="--", linewidth=1)
        axis.set_title(sku)
        axis.grid(alpha=0.25)
    axes[0, 0].legend(fontsize=8)
    fig.suptitle("Demand forecast on the holdout horizon")
    fig.tight_layout()
    fig.savefig(output_dir / "figures" / "forecast_holdout.png", dpi=180)
    plt.close(fig)


def _plot_policy_kpis(output_dir: Path, metrics_frame: pd.DataFrame) -> None:
    charts = [
        ("fill_rate", "Fill Rate"),
        ("service_level", "Service level"),
        ("capacity_utilization", "Capacity utilization"),
        ("inventory_turns", "Annualized inventory turns"),
    ]
    colors = ["#e08e3c", "#2c7fb8", "#4daf4a", "#984ea3"]
    fig, axes = plt.subplots(2, 2, figsize=(11, 8))
    for axis, (column, title) in zip(axes.flat, charts):
        values = metrics_frame[column].to_numpy()
        bars = axis.bar(metrics_frame["policy"], values, color=colors[: len(values)])
        axis.set_title(title)
        axis.grid(axis="y", alpha=0.25)
        axis.tick_params(axis="x", rotation=18)
        for bar, value in zip(bars, values):
            axis.text(bar.get_x() + bar.get_width() / 2, value, f"{value:.2f}", ha="center", va="bottom")
    fig.suptitle("Rolling production policy comparison")
    fig.tight_layout()
    fig.savefig(output_dir / "figures" / "policy_kpis.png", dpi=180)
    plt.close(fig)


def _plot_inventory(output_dir: Path, scenario: Scenario, policy: PolicyResult) -> None:
    frame = policy.inventory_trace
    selected = scenario.demand.iloc[: scenario.train_weeks].sum().sort_values(ascending=False).index[0]
    sku_frame = frame[(frame["record_type"] == "finished") & (frame["item"] == selected)]
    fig, ax = plt.subplots(figsize=(11, 5.5))
    ax.plot(
        sku_frame["week"],
        sku_frame["ending_inventory"],
        marker="o",
        label=f"{selected} ending inventory",
        color="#2c7fb8",
    )
    ax.set_xlabel("Week")
    ax.set_ylabel("Units")
    ax.set_title(f"{policy.policy_name} finished-goods inventory trajectory")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(output_dir / "figures" / "inventory_trajectory.png", dpi=180)
    plt.close(fig)


def _plot_capacity(output_dir: Path, scenario: Scenario, policy: PolicyResult) -> None:
    frame = policy.production_plan.groupby("week", as_index=False)["production_minutes"].sum()
    fig, ax = plt.subplots(figsize=(11, 5.5))
    ax.plot(
        frame["week"],
        frame["production_minutes"],
        marker="o",
        color="#2c7fb8",
        label="Actual production minutes",
    )
    ax.axhline(scenario.capacity_minutes_per_week, color="#e08e3c", linestyle="--", label="Weekly capacity")
    ax.set_xlabel("Week")
    ax.set_ylabel("Minutes")
    ax.set_title(f"{policy.policy_name} production load versus weekly capacity")
    ax.legend()
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(output_dir / "figures" / "capacity_utilization.png", dpi=180)
    plt.close(fig)


def _plot_sensitivity(output_dir: Path, sensitivity: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.8))
    axes[0].plot(sensitivity["capacity_multiplier"], sensitivity["fill_rate"], marker="o", color="#2c7fb8")
    axes[0].set_title("Fill Rate versus capacity")
    axes[0].set_xlabel("Capacity multiplier")
    axes[0].set_ylabel("Fill Rate")
    axes[0].set_ylim(0, 1.05)
    axes[0].grid(alpha=0.25)
    axes[1].plot(sensitivity["capacity_multiplier"], sensitivity["lost_sales"], marker="s", color="#e08e3c")
    axes[1].set_title("Lost sales versus capacity")
    axes[1].set_xlabel("Capacity multiplier")
    axes[1].set_ylabel("Lost units")
    axes[1].grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(output_dir / "figures" / "capacity_sensitivity.png", dpi=180)
    plt.close(fig)


def _write_report(
    output_dir: Path,
    scenario: Scenario,
    bundle: ForecastBundle,
    metrics_frame: pd.DataFrame,
    sensitivity: pd.DataFrame,
    replication_metrics: pd.DataFrame | None,
) -> None:
    baseline = metrics_frame.loc[metrics_frame["policy"] == "Baseline-naive"].iloc[0]
    rolling = metrics_frame.loc[metrics_frame["policy"] == "Rolling-best"].iloc[0]
    optimized_rows = metrics_frame.loc[metrics_frame["policy"] == "Rolling-optimized"]
    optimized = optimized_rows.iloc[0] if not optimized_rows.empty else None
    rolling_delta = (rolling["fill_rate"] - baseline["fill_rate"]) * 100
    optimized_delta = (
        (optimized["fill_rate"] - baseline["fill_rate"]) * 100 if optimized is not None else None
    )
    lost_change = (baseline["lost_sales"] - rolling["lost_sales"]) / max(baseline["lost_sales"], 1.0) * 100
    holdout_global_wape = bundle.holdout_global_metrics.get("wape", float("nan"))
    holdout_macro_wape = bundle.holdout_global_metrics.get("macro_wape", float("nan"))
    lines = [
        "# 需求预测与滚动生产计划仿真报告",
        "",
        f"场景：**{scenario.name}**  ",
        f"SKU 数：**{len(scenario.products)}**  ",
        f"物料数：**{len(scenario.components)}**  ",
        f"历史周数：**{scenario.train_weeks}**  ",
        f"评估周数：**{scenario.weeks - scenario.train_weeks}**  ",
        "",
        "## 项目结论",
        "",
        f"Rolling-best 相比 Baseline-naive 的 Fill Rate 变化为 **{rolling_delta:.2f} 个百分点**，缺货量变化为 **{lost_change:.1f}%**。独立留出期的需求加权 Global WAPE 为 **{holdout_global_wape:.3f}**，SKU 宏平均 WAPE 为 **{holdout_macro_wape:.3f}**。结果来自自建仿真场景。",
    ]
    if optimized is not None:
        lines.append(
            f"Rolling-optimized 相比 Baseline-naive 的 Fill Rate 变化为 **{optimized_delta:.2f} 个百分点**，总成本为 **{optimized['total_cost']:.0f}**。"
        )
    lines.extend(
        [
            "",
            "预测模型先通过滚动起点回测选择，再进入库存、时间分段物料计划和生产计划仿真。计划策略每周更新预测、成品目标库存、组件订单和下一周生产订单。",
            "",
            "## 预测模型回测",
            "",
            "| SKU | 选择模型 | 回测 WAPE | 留出 WAPE | 留出 sMAPE | MAE | RMSE | Bias | ABC-XYZ | 安全库存 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---|---:|",
        ]
    )
    selection = bundle.model_selection.copy()
    abc = bundle.abc_xyz.set_index("sku")
    holdout = bundle.holdout_metrics.set_index("sku")
    for _, row in selection.iterrows():
        sku = row["sku"]
        lines.append(
            f"| {sku} | {row['selected_model']} | {row['wape']:.3f} | {holdout.loc[sku, 'wape']:.3f} | {holdout.loc[sku, 'smape']:.3f} | {row['mae']:.2f} | {row['rmse']:.2f} | {row['bias']:.2f} | {abc.loc[sku, 'abc_xyz']} | {bundle.safety_stock[sku]:.1f} |"
        )
    lines.extend(
        [
            "",
            "## 生产计划仿真结果",
            "",
            "| 策略 | Fill Rate | 服务水平 | 缺货量 | 平均成品库存 | 年化库存周转 | 产能利用率 | 计划容量缺口 | 计划物料缺口 | 实际物料短缺 | 计划变更单位 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for _, row in metrics_frame.iterrows():
        lines.append(
            f"| {row['policy']} | {row['fill_rate'] * 100:.2f}% | {row['service_level'] * 100:.2f}% | {row['lost_sales']:.0f} | {row['average_finished_inventory']:.2f} | {row['inventory_turns']:.2f} | {row['capacity_utilization'] * 100:.2f}% | {row['planned_capacity_gap_units']:.0f} | {row['planned_material_gap_units']:.0f} | {row['material_shortage_units']:.0f} | {row['plan_change_units']:.0f} |"
        )
    lines.extend(
        [
            "",
            "## 成本评价",
            "",
            "| 策略 | 总成本 | 生产成本 | 采购成本 | 成品持有成本 | 组件持有成本 | 缺货成本 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for _, row in metrics_frame.iterrows():
        lines.append(
            f"| {row['policy']} | {row['total_cost']:.0f} | {row['production_cost']:.0f} | {row['purchase_cost']:.0f} | {row['finished_holding_cost']:.0f} | {row['component_holding_cost']:.0f} | {row['lost_sales_cost']:.0f} |"
        )
    lines.extend(
        [
            "",
            "## 产能敏感性",
            "",
            "| 产能倍数 | Fill Rate | 缺货量 | 产能利用率 |",
            "|---:|---:|---:|---:|",
        ]
    )
    for _, row in sensitivity.iterrows():
        lines.append(
            f"| {row['capacity_multiplier']:.1f} | {row['fill_rate'] * 100:.2f}% | {row['lost_sales']:.0f} | {row['capacity_utilization'] * 100:.2f}% |"
        )
    lines.extend(
        [
            "",
            "## 方法与限制",
            "",
            "- 需求预测使用时间顺序滚动回测，并在训练数据之外保留独立留出期。",
            "- 报告同时提供 SKU 宏平均 WAPE 和按需求量加权的 Global WAPE。",
            "- 间歇需求 SKU 的模型选择限制在 Naive、移动平均、Croston 和 TSB。",
            "- Baseline-naive 使用 Naive 模型自己的滚动一步残差计算安全库存，Rolling-best 和 Rolling-optimized 使用所选模型的一步残差。",
            "- 安全库存保护期按采购提前期加生产提前期计算。",
            "- 组件订单按到货周进行时间分段净需求计算，生产提前期和采购提前期都由场景参数控制。",
            "- Rolling-best 使用可解释的贪心产能分配，Rolling-optimized 使用整数线性规划进行产能分配。",
            "- 服务水平定义为无缺货 SKU-week 占比，Fill Rate 定义为销售量除以需求量。",
            "- 年化库存周转按销售成本除以平均成品库存成本，再按 52 周年化。",
            "- 总成本包含生产、采购、成品持有、组件持有和缺货成本。",
            "- 当前需求、BOM 和成本数据为自建仿真数据，没有接入真实订单、MES、采购或生产执行记录。",
            "- 真实部署还需要订单欠交、冻结期、最小批量、换型、供应商交期分布、质量返工和计划员确认流程。",
            "",
            "## 输出文件",
            "",
            "- demand_history.csv 需求历史",
            "- backtest_metrics.csv 所有预测模型回测指标",
            "- model_selection.csv 每个 SKU 的模型选择和指标",
            "- holdout_metrics.csv 独立留出期 SKU 指标",
            "- holdout_summary.json 独立留出期宏平均和 Global 指标",
            "- safety_stock_by_model.csv 各候选模型的安全库存",
            "- simulation_metrics.csv 多种策略仿真对比",
            "- production_plan_rolling_best.csv 贪心策略生产明细",
            "- production_plan_rolling_optimized.csv 优化策略生产明细",
            "- material_plan_rolling_best.csv 贪心策略物料计划",
            "- material_plan_rolling_optimized.csv 优化策略物料计划",
            "- inventory_trace_rolling_best.csv 贪心策略库存轨迹",
            "- inventory_trace_rolling_optimized.csv 优化策略库存轨迹",
            "- capacity_sensitivity.csv 产能敏感性结果",
            "- replication_metrics.csv 多随机种子复跑结果",
            "- figures/ 预测、库存、产能和策略对比图",
        ]
    )
    if replication_metrics is not None and not replication_metrics.empty:
        rolling_std = replication_metrics["fill_rate_delta_pp"].std(ddof=1) if len(replication_metrics) > 1 else 0.0
        optimized_std = (
            replication_metrics["optimized_fill_rate_delta_pp"].std(ddof=1)
            if len(replication_metrics) > 1
            else 0.0
        )
        lines.extend(
            [
                "",
                "## 多随机种子复跑",
                "",
                f"Rolling-best 的 Fill Rate 改善平均为 **{replication_metrics['fill_rate_delta_pp'].mean():.2f} 个百分点**，标准差为 **{rolling_std:.2f}**，范围为 **{replication_metrics['fill_rate_delta_pp'].min():.2f}–{replication_metrics['fill_rate_delta_pp'].max():.2f} 个百分点**。",
                f"Rolling-optimized 的 Fill Rate 改善平均为 **{replication_metrics['optimized_fill_rate_delta_pp'].mean():.2f} 个百分点**，标准差为 **{optimized_std:.2f}**，范围为 **{replication_metrics['optimized_fill_rate_delta_pp'].min():.2f}–{replication_metrics['optimized_fill_rate_delta_pp'].max():.2f} 个百分点**。",
            ]
        )
    (output_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_report(
    scenario: Scenario,
    forecast_bundle: ForecastBundle,
    baseline: PolicyResult,
    rolling: PolicyResult,
    output_dir: Path,
    seed: int,
    optimized: PolicyResult | None = None,
    replication_metrics: pd.DataFrame | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    _ensure_figures(output_dir)
    write_data_snapshot(output_dir / "scenario.json", scenario)
    scenario.demand.to_csv(output_dir / "demand_history.csv", index_label="week")
    forecast_bundle.backtest_metrics.to_csv(output_dir / "backtest_metrics.csv", index=False)
    forecast_bundle.model_selection.to_csv(output_dir / "model_selection.csv", index=False)
    forecast_bundle.holdout_metrics.to_csv(output_dir / "holdout_metrics.csv", index=False)
    (output_dir / "holdout_summary.json").write_text(
        json.dumps(forecast_bundle.holdout_global_metrics, indent=2),
        encoding="utf-8",
    )
    safety_rows = [
        {"sku": sku, "model": model, "safety_stock": value}
        for sku, by_model in forecast_bundle.safety_stock_by_model.items()
        for model, value in by_model.items()
    ]
    pd.DataFrame(safety_rows).to_csv(output_dir / "safety_stock_by_model.csv", index=False)
    forecast_bundle.abc_xyz.to_csv(output_dir / "abc_xyz.csv", index=False)
    holdout = scenario.demand.iloc[scenario.train_weeks :].copy()
    holdout_forecast = forecast_bundle.train_forecast.copy()
    holdout_compare = holdout.add_suffix("_actual").join(holdout_forecast.add_suffix("_forecast"))
    holdout_compare.to_csv(output_dir / "holdout_forecast_comparison.csv", index_label="week")

    policy_results = [baseline, rolling]
    if optimized is not None:
        policy_results.append(optimized)
    metrics_frame = pd.DataFrame([result.metrics for result in policy_results])
    metrics_frame.to_csv(output_dir / "simulation_metrics.csv", index=False)
    for result in policy_results:
        suffix = result.policy_name.lower().replace("-", "_")
        result.production_plan.to_csv(output_dir / f"production_plan_{suffix}.csv", index=False)
        result.material_plan.to_csv(output_dir / f"material_plan_{suffix}.csv", index=False)
        result.inventory_trace.to_csv(output_dir / f"inventory_trace_{suffix}.csv", index=False)
    if replication_metrics is not None:
        replication_metrics.to_csv(output_dir / "replication_metrics.csv", index=False)
        summary_rows = []
        for column in (
            "fill_rate_delta_pp",
            "optimized_fill_rate_delta_pp",
            "lost_sales_reduction",
        ):
            values = replication_metrics[column].astype(float)
            mean = float(values.mean())
            margin = (
                1.96 * float(values.std(ddof=1)) / (len(values) ** 0.5)
                if len(values) > 1
                else 0.0
            )
            summary_rows.append(
                {
                    "metric": column,
                    "replications": int(len(values)),
                    "mean": mean,
                    "std": float(values.std(ddof=1)) if len(values) > 1 else 0.0,
                    "ci95_low": mean - margin,
                    "ci95_high": mean + margin,
                }
            )
        pd.DataFrame(summary_rows).to_csv(output_dir / "replication_summary.csv", index=False)

    sensitivity_policy = optimized if optimized is not None else rolling
    sensitivity_rows = []
    for multiplier in (0.8, 1.0, 1.2, 1.4):
        result = run_policy(
            scenario,
            forecast_bundle,
            policy_name=sensitivity_policy.policy_name,
            capacity_multiplier=multiplier,
        )
        sensitivity_rows.append(
            {
                "capacity_multiplier": multiplier,
                "fill_rate": result.metrics["fill_rate"],
                "lost_sales": result.metrics["lost_sales"],
                "capacity_utilization": result.metrics["capacity_utilization"],
                "planned_capacity_gap_units": result.metrics["planned_capacity_gap_units"],
                "total_cost": result.metrics["total_cost"],
            }
        )
    sensitivity = pd.DataFrame(sensitivity_rows)
    sensitivity.to_csv(output_dir / "capacity_sensitivity.csv", index=False)

    _plot_forecast_models(output_dir, forecast_bundle)
    _plot_forecast_holdout(output_dir, scenario, forecast_bundle)
    _plot_policy_kpis(output_dir, metrics_frame)
    _plot_inventory(output_dir, scenario, sensitivity_policy)
    _plot_capacity(output_dir, scenario, sensitivity_policy)
    _plot_sensitivity(output_dir, sensitivity)
    _write_report(output_dir, scenario, forecast_bundle, metrics_frame, sensitivity, replication_metrics)
    (output_dir / "run_metadata.json").write_text(
        json.dumps(
            {
                "seed": seed,
                "train_weeks": scenario.train_weeks,
                "weeks": scenario.weeks,
                "production_lead_time": scenario.production_lead_time,
                "material_lead_time": scenario.material_lead_time,
                "policies": [result.policy_name for result in policy_results],
                "replications": len(replication_metrics) if replication_metrics is not None else 0,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    headline = {
        "selected_models": ", ".join(f"{sku}={model}" for sku, model in forecast_bundle.selected_models.items()),
        "rolling_fill_rate": f"{rolling.metrics['fill_rate'] * 100:.2f}%",
        "baseline_fill_rate": f"{baseline.metrics['fill_rate'] * 100:.2f}%",
        "rolling_lost_sales": f"{rolling.metrics['lost_sales']:.0f}",
        "rolling_capacity_utilization": f"{rolling.metrics['capacity_utilization'] * 100:.2f}%",
    }
    if optimized is not None:
        headline["optimized_fill_rate"] = f"{optimized.metrics['fill_rate'] * 100:.2f}%"
        headline["optimized_total_cost"] = f"{optimized.metrics['total_cost']:.0f}"
    return {
        "headline": headline,
        "metrics": metrics_frame,
        "sensitivity": sensitivity,
        "replication_metrics": replication_metrics,
    }


def run_replications(
    base_seed: int,
    replications: int,
    scenario_config: Mapping[str, object] | None = None,
) -> pd.DataFrame:
    """Run all policies over several deterministic scenarios without writing artifacts."""

    if replications < 1:
        raise ValueError("replications must be at least 1")
    rows: list[dict[str, float | int]] = []
    for seed in range(base_seed, base_seed + replications):
        config = dict(scenario_config or {})
        config["seed"] = seed
        scenario = build_scenario_from_config(config)
        bundle = build_forecast_bundle(scenario)
        baseline = run_policy(scenario, bundle, policy_name="Baseline-naive")
        rolling = run_policy(scenario, bundle, policy_name="Rolling-best")
        optimized = run_policy(scenario, bundle, policy_name="Rolling-optimized")
        rows.append(
            {
                "seed": seed,
                "baseline_fill_rate": baseline.metrics["fill_rate"],
                "rolling_fill_rate": rolling.metrics["fill_rate"],
                "optimized_fill_rate": optimized.metrics["fill_rate"],
                "fill_rate_delta_pp": (rolling.metrics["fill_rate"] - baseline.metrics["fill_rate"]) * 100,
                "optimized_fill_rate_delta_pp": (optimized.metrics["fill_rate"] - baseline.metrics["fill_rate"]) * 100,
                "baseline_lost_sales": baseline.metrics["lost_sales"],
                "rolling_lost_sales": rolling.metrics["lost_sales"],
                "optimized_lost_sales": optimized.metrics["lost_sales"],
                "lost_sales_reduction": baseline.metrics["lost_sales"] - rolling.metrics["lost_sales"],
                "baseline_total_cost": baseline.metrics["total_cost"],
                "rolling_total_cost": rolling.metrics["total_cost"],
                "optimized_total_cost": optimized.metrics["total_cost"],
            }
        )
    return pd.DataFrame(rows)

