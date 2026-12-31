from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd

from .forecast import rolling_forecast
from .schemas import ForecastBundle, Scenario

try:
    from scipy.optimize import Bounds, LinearConstraint, milp
except ImportError:  # pragma: no cover - exercised only in minimal installs
    Bounds = LinearConstraint = milp = None


POLICY_NAMES = {"Baseline-naive", "Rolling-best", "Rolling-optimized"}


class RollingPlanner:
    def __init__(self, scenario: Scenario, bundle: ForecastBundle, policy_name: str) -> None:
        if policy_name not in POLICY_NAMES:
            raise ValueError(f"Unknown policy: {policy_name}")
        self.scenario = scenario
        self.bundle = bundle
        self.policy_name = policy_name
        self.planning_mode = "milp" if policy_name == "Rolling-optimized" else "greedy"
        self.model_map = (
            bundle.selected_models
            if policy_name in {"Rolling-best", "Rolling-optimized"}
            else {product.sku: "naive" for product in scenario.products}
        )
        self.component_safety = self._component_safety()

    def _component_safety(self) -> dict[str, float]:
        train = self.scenario.demand.iloc[: self.scenario.train_weeks]
        protection_period = max(1, self.scenario.material_lead_time + self.scenario.production_lead_time)
        result: dict[str, float] = {}
        for component in self.scenario.components:
            gross_history = []
            for _, row in train.iterrows():
                gross_history.append(
                    sum(row[product.sku] * product.bom.get(component, 0) for product in self.scenario.products)
                )
            volatility = float(pd.Series(gross_history).std(ddof=1)) if len(gross_history) > 1 else 0.0
            result[component] = round(max(10.0, 1.28 * volatility * np.sqrt(protection_period)), 1)
        return result

    def _priority(self, sku: str, need: float) -> float:
        row = self.bundle.abc_xyz.loc[self.bundle.abc_xyz["sku"] == sku].iloc[0]
        abc_weight = {"A": 1.6, "B": 1.2, "C": 1.0}[row["abc"]]
        product = self.scenario.product_map[sku]
        value_weight = product.unit_value + product.shortage_cost_per_unit
        return abc_weight * value_weight * max(need, 0.0) / max(product.production_minutes, 0.1)

    def _safety_stock(self) -> dict[str, float]:
        result: dict[str, float] = {}
        for sku, model in self.model_map.items():
            by_model = self.bundle.safety_stock_by_model.get(sku, {})
            result[sku] = float(by_model.get(model, self.bundle.safety_stock.get(sku, 0.0)))
        return result

    def _allocate_capacity_greedy(
        self,
        required_units: dict[str, int],
        component_inventory: dict[str, float] | None = None,
    ) -> dict[str, int]:
        remaining_minutes = self.scenario.capacity_minutes_per_week
        available_components = dict(component_inventory or {})
        production: dict[str, int] = {product.sku: 0 for product in self.scenario.products}
        order = sorted(
            required_units,
            key=lambda sku: (-self._priority(sku, required_units[sku]), sku),
        )
        for sku in order:
            product = self.scenario.product_map[sku]
            max_units = int((max(0.0, remaining_minutes) + 1e-9) // product.production_minutes)
            max_by_material = min(
                (
                    int(available_components.get(component, 0.0) // units)
                    for component, units in product.bom.items()
                ),
                default=10**9,
            ) if component_inventory is not None else 10**9
            quantity = min(required_units[sku], max_units, max_by_material)
            production[sku] = quantity
            remaining_minutes -= quantity * product.production_minutes
            if component_inventory is not None:
                for component, units in product.bom.items():
                    available_components[component] = available_components.get(component, 0.0) - quantity * units
        return production

    def _allocate_capacity_milp(
        self,
        required_units: dict[str, int],
        component_inventory: dict[str, float] | None = None,
    ) -> dict[str, int]:
        if milp is None or LinearConstraint is None or Bounds is None:
            return self._allocate_capacity_greedy(required_units, component_inventory)
        skus = [product.sku for product in self.scenario.products]
        if not any(required_units.values()):
            return {sku: 0 for sku in skus}
        objective = []
        for sku in skus:
            product = self.scenario.product_map[sku]
            objective.append(
                product.unit_cost
                + product.holding_cost_per_unit_week * self.scenario.forecast_horizon
                - product.shortage_cost_per_unit
            )
        objective.extend(product.setup_cost for product in self.scenario.products)
        variable_count = len(skus) * 2
        active_components = list(self.scenario.components) if component_inventory is not None else []
        constraints_matrix = np.zeros((len(skus) + 1 + len(active_components), variable_count), dtype=float)
        constraints_matrix[0, : len(skus)] = [
            self.scenario.product_map[sku].production_minutes for sku in skus
        ]
        for index, sku in enumerate(skus):
            constraints_matrix[index + 1, index] = 1.0
            constraints_matrix[index + 1, len(skus) + index] = -required_units[sku]
        upper_bounds = np.zeros(len(skus) + 1 + len(active_components), dtype=float)
        upper_bounds[0] = self.scenario.capacity_minutes_per_week
        for row_index, component in enumerate(active_components, start=len(skus) + 1):
            for column_index, sku in enumerate(skus):
                constraints_matrix[row_index, column_index] = self.scenario.product_map[sku].bom.get(component, 0)
            upper_bounds[row_index] = max(0.0, component_inventory.get(component, 0.0))
        bounds = Bounds(
            np.zeros(variable_count, dtype=float),
            np.asarray(
                [required_units[sku] for sku in skus] + [1.0] * len(skus),
                dtype=float,
            ),
        )
        result = milp(
            c=np.asarray(objective, dtype=float),
            integrality=np.ones(variable_count, dtype=int),
            bounds=bounds,
            constraints=LinearConstraint(
                constraints_matrix,
                -np.inf,
                upper_bounds,
            ),
            options={"time_limit": 2.0},
        )
        if not result.success or result.x is None:
            return self._allocate_capacity_greedy(required_units, component_inventory)
        return {
            sku: min(required_units[sku], max(0, int(math.floor(result.x[index] + 1e-7))))
            for index, sku in enumerate(skus)
        }

    def _allocate_multi_period_milp(
        self,
        forecast: pd.DataFrame,
        finished_inventory: dict[str, float],
    ) -> list[dict[str, int]] | None:
        """Solve a short multi-period production and inventory allocation.

        The model minimizes production, holding and shortage cost over the
        rolling horizon. The first committed week is still checked against
        component availability by ``plan``. This keeps the tentative horizon
        aligned with the cost reported by the execution simulation.
        """

        if milp is None or LinearConstraint is None or Bounds is None:
            return None
        skus = [product.sku for product in self.scenario.products]
        horizon = len(forecast)
        if horizon == 0:
            return []
        size = len(skus) * horizon
        production_offset = 0
        inventory_offset = size
        shortage_offset = 2 * size
        variable_count = 3 * size
        objective = np.zeros(variable_count, dtype=float)
        upper = np.zeros(variable_count, dtype=float)
        for sku_index, sku in enumerate(skus):
            product = self.scenario.product_map[sku]
            for offset in range(horizon):
                index = sku_index * horizon + offset
                demand = max(0.0, float(forecast.iloc[offset][sku]) + self._safety_stock()[sku])
                objective[production_offset + index] = product.unit_cost
                objective[inventory_offset + index] = product.holding_cost_per_unit_week
                objective[shortage_offset + index] = product.shortage_cost_per_unit
                upper[production_offset + index] = max(1.0, math.ceil(demand))
                upper[inventory_offset + index] = max(
                    1.0,
                    math.ceil(demand + finished_inventory.get(sku, 0.0)),
                )
                upper[shortage_offset + index] = max(1.0, math.ceil(demand))

        balance_rows: list[np.ndarray] = []
        balance_rhs: list[float] = []
        capacity_rows: list[np.ndarray] = []
        capacity_rhs: list[float] = []
        for sku_index, sku in enumerate(skus):
            for offset in range(horizon):
                row = np.zeros(variable_count, dtype=float)
                index = sku_index * horizon + offset
                row[inventory_offset + index] = 1.0
                row[production_offset + index] = -1.0
                row[shortage_offset + index] = 1.0
                demand = max(0.0, float(forecast.iloc[offset][sku]) + self._safety_stock()[sku])
                rhs = -demand
                if offset > 0:
                    row[inventory_offset + index - 1] = -1.0
                else:
                    rhs += float(finished_inventory.get(sku, 0.0))
                balance_rows.append(row)
                balance_rhs.append(rhs)
        for offset in range(horizon):
            row = np.zeros(variable_count, dtype=float)
            for sku_index, sku in enumerate(skus):
                row[production_offset + sku_index * horizon + offset] = (
                    self.scenario.product_map[sku].production_minutes
                )
            capacity_rows.append(row)
            capacity_rhs.append(self.scenario.capacity_minutes_per_week)
        matrix = np.vstack(balance_rows + capacity_rows)
        lower = np.asarray(balance_rhs + [-np.inf] * horizon, dtype=float)
        upper_constraints = np.asarray(balance_rhs + capacity_rhs, dtype=float)
        result = milp(
            c=objective,
            integrality=np.ones(variable_count, dtype=int),
            bounds=Bounds(np.zeros(variable_count, dtype=float), upper),
            constraints=LinearConstraint(matrix, lower, upper_constraints),
            options={"time_limit": 3.0},
        )
        if not result.success or result.x is None:
            return None
        return [
            {
                sku: max(
                    0,
                    int(math.floor(result.x[production_offset + sku_index * horizon + offset] + 1e-7)),
                )
                for sku_index, sku in enumerate(skus)
            }
            for offset in range(horizon)
        ]

    def _allocate_capacity(
        self,
        required: dict[str, float],
        component_inventory: dict[str, float] | None = None,
    ) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
        required_units = {
            sku: int(math.ceil(max(0.0, quantity)))
            for sku, quantity in required.items()
        }
        if self.planning_mode == "milp":
            capacity_only = self._allocate_capacity_milp(required_units)
            production = self._allocate_capacity_milp(required_units, component_inventory)
        else:
            capacity_only = self._allocate_capacity_greedy(required_units)
            production = self._allocate_capacity_greedy(required_units, component_inventory)
        capacity_gap = {
            sku: max(0, required_units[sku] - capacity_only.get(sku, 0))
            for sku in required_units
        }
        total_gap = {
            sku: max(0, required_units[sku] - production.get(sku, 0))
            for sku in required_units
        }
        material_gap = {
            sku: max(0, total_gap[sku] - capacity_gap[sku])
            for sku in required_units
        }
        return production, capacity_gap, material_gap

    def _gross_components(self, production: dict[str, int]) -> dict[str, float]:
        gross = defaultdict(float)
        for sku, quantity in production.items():
            product = self.scenario.product_map[sku]
            for component, units_per_product in product.bom.items():
                gross[component] += quantity * units_per_product
        return {component: gross[component] for component in self.scenario.components}

    def _apply_lot_sizing(
        self,
        production: dict[str, int],
        moq_by_family: dict[str, int] | None,
    ) -> dict[str, int]:
        if not moq_by_family:
            return dict(production)
        rounded: dict[str, int] = {}
        for sku, quantity in production.items():
            quantity = max(0, int(quantity))
            if quantity <= 0:
                rounded[sku] = 0
                continue
            family = self.scenario.product_map[sku].family
            moq = max(1, int(moq_by_family.get(family, 1)))
            rounded[sku] = int(math.ceil(quantity / moq) * moq)
        return rounded

    def _time_phased_material_order(
        self,
        week: int,
        future_plan: dict[int, dict[str, int]],
        component_inventory: dict[str, float],
        pending_material: dict[int, dict[str, float]],
        future_supply: dict[int, dict[str, float]] | None = None,
    ) -> dict[str, float]:
        """Release one order this week for the exact material position at its arrival week."""

        supply_by_week = future_supply if future_supply is not None else pending_material
        projected = {
            component: float(component_inventory.get(component, 0.0))
            for component in self.scenario.components
        }
        arrival_week = week + self.scenario.material_lead_time
        for target_week in sorted(future_plan):
            for component, quantity in supply_by_week.get(target_week, {}).items():
                projected[component] += quantity
            gross = self._gross_components(future_plan[target_week])
            for component in self.scenario.components:
                projected[component] -= gross[component]
            if target_week == arrival_week:
                break
        return {
            component: round(max(0.0, self.component_safety[component] - projected[component]), 1)
            for component in self.scenario.components
        }

    def plan(
        self,
        week: int,
        history: pd.DataFrame,
        finished_inventory: dict[str, float],
        component_inventory: dict[str, float],
        pending_production: dict[int, dict[str, int]],
        pending_material: dict[int, dict[str, float]],
        future_supply: dict[int, dict[str, float]] | None = None,
        moq_by_family: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        forecast = rolling_forecast(history, self.model_map, self.scenario.forecast_horizon)
        safety = self._safety_stock()
        multi_period_plan = (
            self._allocate_multi_period_milp(forecast, finished_inventory)
            if self.planning_mode == "milp"
            else None
        )
        projected_inventory = {sku: float(finished_inventory.get(sku, 0.0)) for sku in self.model_map}
        future_plan: dict[int, dict[str, int]] = {}
        capacity_gaps: dict[int, dict[str, int]] = {}
        material_gaps: dict[int, dict[str, int]] = {}
        supply_by_week = future_supply if future_supply is not None else pending_material
        projected_components = {
            component: float(component_inventory.get(component, 0.0))
            for component in self.scenario.components
        }
        for offset in range(1, self.scenario.forecast_horizon + 1):
            target_week = week + offset
            for component, quantity in supply_by_week.get(target_week, {}).items():
                projected_components[component] = projected_components.get(component, 0.0) + quantity
            for sku, quantity in pending_production.get(target_week, {}).items():
                projected_inventory[sku] = projected_inventory.get(sku, 0.0) + quantity
            required = {
                sku: max(
                    0.0,
                    float(forecast.iloc[offset - 1][sku]) + safety[sku] - projected_inventory.get(sku, 0.0),
                )
                for sku in self.model_map
            }
            if moq_by_family:
                for sku, net_requirement in list(required.items()):
                    if net_requirement <= 0:
                        continue
                    family = self.scenario.product_map[sku].family
                    moq = max(1, int(moq_by_family.get(family, 1)))
                    required[sku] = float(math.ceil(net_requirement / moq) * moq)
            # Only the committed first week is constrained by currently known
            # component availability. Later weeks are tentative demand plans.
            # Their material is released by the time-phased MRP calculation
            # below and becomes available after the configured lead time.
            allocation_components = projected_components if offset == 1 else None
            if multi_period_plan is not None:
                production = multi_period_plan[offset - 1]
                capacity_gap = {
                    sku: max(0, int(math.ceil(required[sku])) - production.get(sku, 0))
                    for sku in self.model_map
                }
                material_gap = {sku: 0 for sku in self.model_map}
                if allocation_components is not None:
                    production, _, material_gap = self._allocate_capacity(
                        required,
                        allocation_components,
                    )
                    capacity_gap = {
                        sku: max(0, int(math.ceil(required[sku])) - production.get(sku, 0))
                        for sku in self.model_map
                    }
            else:
                production, capacity_gap, material_gap = self._allocate_capacity(required, allocation_components)
            if moq_by_family and offset > 1 and multi_period_plan is not None:
                # Later buckets are tentative; express their planned lot size
                # for MRP while the committed first bucket is capacity/material checked.
                production = self._apply_lot_sizing(production, moq_by_family)
            future_plan[target_week] = production
            capacity_gaps[target_week] = capacity_gap
            material_gaps[target_week] = material_gap
            gross_components = self._gross_components(production)
            for component in self.scenario.components:
                projected_components[component] -= gross_components[component]
            for sku in self.model_map:
                projected_inventory[sku] = (
                    projected_inventory.get(sku, 0.0)
                    + production[sku]
                    - float(forecast.iloc[offset - 1][sku])
                )
        material_order = self._time_phased_material_order(
            week,
            future_plan,
            component_inventory,
            pending_material,
            future_supply=supply_by_week,
        )
        first_week = future_plan.get(week + 1, {product.sku: 0 for product in self.scenario.products})
        first_week_gap = capacity_gaps.get(week + 1, {product.sku: 0 for product in self.scenario.products})
        first_week_material_gap = material_gaps.get(week + 1, {product.sku: 0 for product in self.scenario.products})
        return {
            "week": week,
            "forecast": forecast,
            "future_plan": future_plan,
            "first_week_production": first_week,
            "first_week_capacity_gap": first_week_gap,
            "first_week_material_gap": first_week_material_gap,
            "material_order": material_order,
            "safety_stock": safety,
        }

