from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class Product:
    sku: str
    family: str
    production_minutes: float
    bom: dict[str, int]
    unit_value: float
    unit_cost: float = 0.0
    holding_cost_per_unit_week: float = 0.0
    shortage_cost_per_unit: float = 0.0
    setup_cost: float = 0.0
    setup_time_min: float = 0.0


@dataclass(frozen=True)
class Scenario:
    name: str
    weeks: int
    train_weeks: int
    forecast_horizon: int
    products: tuple[Product, ...]
    components: tuple[str, ...]
    demand: pd.DataFrame
    capacity_minutes_per_week: float
    material_lead_time: int
    initial_finished_inventory: dict[str, float]
    initial_component_inventory: dict[str, float]
    seed: int
    production_lead_time: int = 1
    component_unit_costs: dict[str, float] = field(default_factory=dict)
    component_holding_cost_per_unit_week: dict[str, float] = field(default_factory=dict)
    purchase_order_cost: float = 0.0

    def __post_init__(self) -> None:
        if self.weeks <= 0:
            raise ValueError("weeks must be positive")
        if self.train_weeks <= 0 or self.train_weeks >= self.weeks:
            raise ValueError("train_weeks must be between 1 and weeks - 1")
        if self.forecast_horizon <= 0 or self.forecast_horizon > self.train_weeks:
            raise ValueError("forecast_horizon must be between 1 and train_weeks")
        if self.capacity_minutes_per_week <= 0:
            raise ValueError("capacity_minutes_per_week must be positive")
        if self.material_lead_time < 0 or self.production_lead_time < 0:
            raise ValueError("lead times must be non-negative")
        if not self.products:
            raise ValueError("At least one product is required")
        if not self.components:
            raise ValueError("At least one component is required")
        product_ids = [product.sku for product in self.products]
        if len(product_ids) != len(set(product_ids)):
            raise ValueError("Product SKUs must be unique")
        if len(self.components) != len(set(self.components)):
            raise ValueError("Component IDs must be unique")
        component_set = set(self.components)
        for product in self.products:
            if product.production_minutes <= 0:
                raise ValueError(f"{product.sku} must have positive production_minutes")
            if any(quantity <= 0 for quantity in product.bom.values()):
                raise ValueError(f"{product.sku} BOM quantities must be positive")
            unknown_components = set(product.bom) - component_set
            if unknown_components:
                raise ValueError(
                    f"{product.sku} references unknown components: "
                    + ", ".join(sorted(unknown_components))
                )
            for field_name in (
                "unit_value",
                "unit_cost",
                "holding_cost_per_unit_week",
                "shortage_cost_per_unit",
                "setup_cost",
                "setup_time_min",
            ):
                if getattr(product, field_name) < 0:
                    raise ValueError(f"{product.sku} {field_name} must be non-negative")
        expected_columns = set(product_ids)
        if len(self.demand) != self.weeks or set(self.demand.columns) != expected_columns:
            raise ValueError("demand must have one column per product and exactly weeks rows")
        if self.demand.isna().any().any():
            raise ValueError("demand must not contain missing values")
        if (self.demand.to_numpy() < 0).any():
            raise ValueError("demand must be non-negative")
        if set(self.initial_finished_inventory) != expected_columns:
            raise ValueError("initial_finished_inventory must cover every product")
        if set(self.initial_component_inventory) != component_set:
            raise ValueError("initial_component_inventory must cover every component")

    @property
    def product_map(self) -> dict[str, Product]:
        return {product.sku: product for product in self.products}


@dataclass
class ForecastBundle:
    selected_models: dict[str, str]
    backtest_metrics: pd.DataFrame
    model_selection: pd.DataFrame
    residuals: dict[str, list[float]]
    train_forecast: pd.DataFrame
    abc_xyz: pd.DataFrame
    safety_stock: dict[str, float]
    holdout_metrics: pd.DataFrame = field(default_factory=pd.DataFrame)
    safety_stock_by_model: dict[str, dict[str, float]] = field(default_factory=dict)
    holdout_global_metrics: dict[str, float] = field(default_factory=dict)


@dataclass
class PolicyResult:
    policy_name: str
    production_plan: pd.DataFrame
    material_plan: pd.DataFrame
    inventory_trace: pd.DataFrame
    metrics: dict[str, Any]
    events: pd.DataFrame = field(default_factory=pd.DataFrame)
    order_trace: pd.DataFrame = field(default_factory=pd.DataFrame)

