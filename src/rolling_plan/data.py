from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Mapping

import numpy as np
import pandas as pd

from .schemas import Product, Scenario


def build_scenario(
    seed: int = 2026,
    weeks: int = 60,
    train_weeks: int = 36,
    capacity_minutes_per_week: float = 3000.0,
    material_lead_time: int = 2,
    production_lead_time: int = 1,
    component_unit_costs: Mapping[str, float] | None = None,
    component_holding_cost_per_unit_week: Mapping[str, float] | None = None,
    purchase_order_cost: float = 25.0,
) -> Scenario:
    rng = np.random.default_rng(seed)
    products = (
        Product("SKU-A01", "A", 3.2, {"C01": 1, "C02": 1}, 120.0, 62.0, 0.18, 180.0, 50.0),
        Product("SKU-A02", "A", 2.8, {"C01": 1, "C03": 1}, 105.0, 55.0, 0.16, 160.0, 50.0),
        Product("SKU-B01", "B", 4.1, {"C01": 2, "C02": 1, "C04": 1}, 165.0, 88.0, 0.24, 220.0, 65.0),
        Product("SKU-B02", "B", 3.6, {"C02": 1, "C03": 1, "C04": 1}, 145.0, 78.0, 0.21, 200.0, 65.0),
        Product("SKU-B03", "B", 4.6, {"C01": 1, "C03": 2, "C04": 1}, 180.0, 96.0, 0.27, 240.0, 65.0),
        Product("SKU-C01", "C", 2.3, {"C02": 1, "C04": 1}, 88.0, 46.0, 0.14, 130.0, 35.0),
        Product("SKU-C02", "C", 2.0, {"C01": 1, "C04": 1}, 76.0, 40.0, 0.12, 115.0, 35.0),
        Product("SKU-C03", "C", 1.6, {"C03": 1}, 58.0, 31.0, 0.10, 90.0, 25.0),
    )
    family_setup_minutes = {"A": 20.0, "B": 30.0, "C": 15.0}
    products = tuple(
        replace(product, setup_time_min=family_setup_minutes.get(product.family, 20.0))
        for product in products
    )
    week_index = np.arange(weeks)
    demand = pd.DataFrame(index=week_index)
    base_levels = {
        "SKU-A01": 185,
        "SKU-A02": 138,
        "SKU-B01": 112,
        "SKU-B02": 95,
        "SKU-B03": 58,
        "SKU-C01": 48,
        "SKU-C02": 34,
        "SKU-C03": 18,
    }
    trend = {
        "SKU-A01": 0.004,
        "SKU-A02": 0.002,
        "SKU-B01": -0.001,
        "SKU-B02": 0.003,
        "SKU-B03": 0.005,
        "SKU-C01": -0.001,
        "SKU-C02": 0.004,
        "SKU-C03": 0.0,
    }
    phase = {sku: rng.uniform(0, np.pi) for sku in base_levels}
    for sku, base in base_levels.items():
        seasonal = 0.13 * np.sin(2 * np.pi * week_index / 13 + phase[sku])
        second_cycle = 0.05 * np.cos(2 * np.pi * week_index / 4 + phase[sku] / 2)
        growth = 1 + trend[sku] * week_index
        noise_scale = 0.08 if sku != "SKU-C03" else 0.35
        noise = rng.normal(0, base * noise_scale, size=weeks)
        promotion = np.zeros(weeks)
        for promo_week in (17, 38, 51):
            if promo_week < weeks:
                promotion[promo_week : min(weeks, promo_week + 2)] += base * (0.18 if sku.startswith("SKU-A") else 0.10)
        values = base * growth * (1 + seasonal + second_cycle) + noise + promotion
        if sku == "SKU-C03":
            occurrence = rng.random(weeks) < 0.62
            values = np.where(occurrence, np.maximum(values, 5), 0)
        demand[sku] = np.maximum(0, np.rint(values)).astype(int)
    initial_finished = {
        product.sku: float(max(10, round(demand.loc[: train_weeks - 1, product.sku].tail(4).mean() * 0.55)))
        for product in products
    }
    initial_components = {}
    for component in ("C01", "C02", "C03", "C04"):
        gross = 0.0
        for product in products:
            gross += demand.loc[: train_weeks - 1, product.sku].tail(4).mean() * product.bom.get(component, 0)
        initial_components[component] = float(max(40, round(gross * 0.45)))
    component_costs = {
        "C01": 8.0,
        "C02": 6.0,
        "C03": 4.0,
        "C04": 9.0,
    }
    if component_unit_costs is not None:
        component_costs.update({str(key): float(value) for key, value in component_unit_costs.items()})
    component_holding = {
        component: cost * 0.02 for component, cost in component_costs.items()
    }
    if component_holding_cost_per_unit_week is not None:
        component_holding.update(
            {str(key): float(value) for key, value in component_holding_cost_per_unit_week.items()}
        )
    return Scenario(
        name="Multi-SKU actuator production planning cell",
        weeks=weeks,
        train_weeks=train_weeks,
        forecast_horizon=4,
        products=products,
        components=("C01", "C02", "C03", "C04"),
        demand=demand,
        capacity_minutes_per_week=capacity_minutes_per_week,
        material_lead_time=material_lead_time,
        initial_finished_inventory=initial_finished,
        initial_component_inventory=initial_components,
        seed=seed,
        production_lead_time=production_lead_time,
        component_unit_costs=component_costs,
        component_holding_cost_per_unit_week=component_holding,
        purchase_order_cost=purchase_order_cost,
    )


SCENARIO_CONFIG_KEYS = {
    "seed",
    "weeks",
    "train_weeks",
    "capacity_minutes_per_week",
    "material_lead_time",
    "production_lead_time",
    "component_unit_costs",
    "component_holding_cost_per_unit_week",
    "purchase_order_cost",
}


def build_scenario_from_config(config: Mapping[str, object]) -> Scenario:
    unknown = set(config) - SCENARIO_CONFIG_KEYS
    if unknown:
        raise ValueError(f"Unknown scenario configuration keys: {sorted(unknown)}")
    return build_scenario(**dict(config))


def write_data_snapshot(path: Path, scenario: Scenario) -> None:
    payload = {
        "name": scenario.name,
        "weeks": scenario.weeks,
        "train_weeks": scenario.train_weeks,
        "forecast_horizon": scenario.forecast_horizon,
        "capacity_minutes_per_week": scenario.capacity_minutes_per_week,
        "material_lead_time": scenario.material_lead_time,
        "production_lead_time": scenario.production_lead_time,
        "component_unit_costs": scenario.component_unit_costs,
        "component_holding_cost_per_unit_week": scenario.component_holding_cost_per_unit_week,
        "purchase_order_cost": scenario.purchase_order_cost,
        "products": [asdict(product) for product in scenario.products],
        "components": list(scenario.components),
        "initial_finished_inventory": scenario.initial_finished_inventory,
        "initial_component_inventory": scenario.initial_component_inventory,
        "seed": scenario.seed,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

