from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import replace
from typing import Any

import pandas as pd

from .planning import RollingPlanner
from .schemas import ForecastBundle, PolicyResult, Scenario


def _empty_product_dict(scenario: Scenario) -> dict[str, float]:
    return {product.sku: 0.0 for product in scenario.products}


def _execute_production(
    scenario: Scenario,
    planner: RollingPlanner,
    requested: dict[str, int],
    component_inventory: dict[str, float],
) -> tuple[
    dict[str, int],
    dict[str, float],
    float,
    dict[str, int],
    dict[str, int],
    float,
    float,
]:
    """Execute production and attribute shortfalls to material or capacity."""

    actual: dict[str, int] = {product.sku: 0 for product in scenario.products}
    material_shortage: dict[str, int] = {product.sku: 0 for product in scenario.products}
    capacity_shortage: dict[str, int] = {product.sku: 0 for product in scenario.products}
    combined_shortage: dict[str, int] = {product.sku: 0 for product in scenario.products}
    remaining_minutes = scenario.capacity_minutes_per_week
    setup_minutes = 0.0
    setup_cost = 0.0

    order = sorted(requested, key=lambda item: (-planner._priority(item, requested[item]), item))
    for sku in order:
        product = scenario.product_map[sku]
        requested_quantity = max(0, int(requested.get(sku, 0)))
        required_setup_minutes = product.setup_time_min if requested_quantity > 0 else 0.0
        available_run_minutes = max(0.0, remaining_minutes - required_setup_minutes)
        max_by_capacity = int((available_run_minutes + 1e-9) // product.production_minutes)
        max_by_material = min(
            (
                int(component_inventory.get(component, 0.0) // units)
                for component, units in product.bom.items()
            ),
            default=10**9,
        )
        quantity = min(requested_quantity, max_by_capacity, max_by_material)
        actual[sku] = quantity
        if quantity > 0:
            remaining_minutes -= required_setup_minutes + quantity * product.production_minutes
            setup_minutes += required_setup_minutes
            setup_cost += product.setup_cost
        else:
            max_by_capacity = 0
        for component, units in product.bom.items():
            component_inventory[component] = component_inventory.get(component, 0.0) - quantity * units

        shortfall = requested_quantity - quantity
        if shortfall <= 0:
            continue
        if max_by_material < max_by_capacity:
            material_shortage[sku] = shortfall
        elif max_by_capacity < max_by_material:
            capacity_shortage[sku] = shortfall
        else:
            combined_shortage[sku] = shortfall

    capacity_used = scenario.capacity_minutes_per_week - remaining_minutes
    return (
        actual,
        component_inventory,
        capacity_used,
        material_shortage,
        capacity_shortage,
        combined_shortage,
        setup_minutes,
        setup_cost,
    )


def run_policy(
    scenario: Scenario,
    forecast_bundle: ForecastBundle,
    policy_name: str,
    capacity_multiplier: float = 1.0,
    mps_enabled: bool = False,
    frozen_weeks: int = 1,
    moq_by_family: dict[str, int] | None = None,
    supplier_delay_weeks: dict[str, int] | None = None,
    backlog_enabled: bool = False,
) -> PolicyResult:
    if capacity_multiplier <= 0:
        raise ValueError("capacity_multiplier must be positive")
    if scenario.production_lead_time < 1:
        raise ValueError("production_lead_time must be at least 1")
    if frozen_weeks < 0:
        raise ValueError("frozen_weeks must be non-negative")
    moq_by_family = moq_by_family or {"A": 20, "B": 10, "C": 5}
    supplier_delay_weeks = supplier_delay_weeks or {}
    active_scenario = replace(
        scenario,
        capacity_minutes_per_week=scenario.capacity_minutes_per_week * capacity_multiplier,
    )
    planner = RollingPlanner(active_scenario, forecast_bundle, policy_name)
    finished_inventory = dict(active_scenario.initial_finished_inventory)
    component_inventory = dict(active_scenario.initial_component_inventory)
    pending_production: dict[int, dict[str, int]] = defaultdict(dict)
    pending_capacity_gap: dict[int, dict[str, int]] = defaultdict(dict)
    pending_material_gap: dict[int, dict[str, int]] = defaultdict(dict)
    pending_material: dict[int, dict[str, float]] = defaultdict(dict)
    delayed_material_queue: dict[int, dict[str, float]] = defaultdict(dict)
    finished_receipts: dict[int, dict[str, int]] = defaultdict(dict)
    customer_order_queues: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
    customer_order_rows: list[dict[str, Any]] = []
    ending_backlog_by_sku: dict[str, float] = defaultdict(float)
    production_rows: list[dict[str, Any]] = []
    material_rows: list[dict[str, Any]] = []
    inventory_rows: list[dict[str, Any]] = []
    previous_plan = {product.sku: 0 for product in active_scenario.products}
    previous_future_plan: dict[int, dict[str, int]] = {}
    accepted_mps_versions: dict[int, dict[str, int]] = {}
    total_plan_change = 0.0
    schedule_nervousness = 0.0
    frozen_schedule_changes = 0.0
    mps_round_up_units = 0
    mps_round_up_orders = 0
    delayed_receipt_units = 0.0
    delay_events: list[dict[str, Any]] = []
    eval_weeks = range(active_scenario.train_weeks, active_scenario.weeks)
    total_capacity_used = 0.0
    total_material_shortage = 0
    total_capacity_shortage = 0
    total_combined_shortage = 0
    total_planned_capacity_gap = 0
    total_planned_material_gap = 0
    total_demand = 0.0
    total_sales = 0.0
    total_sales_value = 0.0
    total_cogs = 0.0
    total_lost = 0.0
    total_production_cost = 0.0
    total_setup_cost = 0.0
    total_setup_minutes = 0.0
    total_purchase_cost = 0.0
    total_finished_holding_cost = 0.0
    total_component_holding_cost = 0.0
    total_lost_sales_cost = 0.0
    total_late_penalty_cost = 0.0
    total_backlog_unit_weeks = 0.0
    total_backlog_shipped = 0.0
    stockout_sku_weeks = 0

    for week in eval_weeks:
        component_receipts: dict[str, float] = {}
        # Batches already delayed once enter inventory on their revised date.
        for component, quantity in delayed_material_queue.pop(week, {}).items():
            component_receipts[component] = component_receipts.get(component, 0.0) + quantity

        original_receipts = pending_material.pop(week, {})
        for component, quantity in original_receipts.items():
            delay = int(supplier_delay_weeks.get(component, 0))
            if delay > 0 and quantity > 0:
                delayed_week = week + delay
                delayed_material_queue[delayed_week][component] = (
                    delayed_material_queue[delayed_week].get(component, 0.0) + quantity
                )
                delayed_receipt_units += quantity
                delay_events.append(
                    {
                        "original_arrival_week": week,
                        "delayed_arrival_week": delayed_week,
                        "component": component,
                        "delayed_quantity": quantity,
                        "delay_weeks": delay,
                    }
                )
            else:
                component_receipts[component] = component_receipts.get(component, 0.0) + quantity
        for component, quantity in component_receipts.items():
            component_inventory[component] = component_inventory.get(component, 0.0) + quantity

        requested = pending_production.pop(week, _empty_product_dict(active_scenario))
        requested = {sku: int(quantity) for sku, quantity in requested.items()}
        original_requested = dict(requested)
        mps_actions: dict[str, str] = {}
        mps_lot_increments: dict[str, int] = {}
        if mps_enabled:
            for sku, quantity in requested.items():
                if quantity <= 0:
                    mps_actions[sku] = "no_order"
                    mps_lot_increments[sku] = 0
                    continue
                # Lot sizing is applied at order release; the frozen flag
                # records that the released/current bucket should not be
                # changed by a later rolling replan.
                family = active_scenario.product_map[sku].family
                moq = max(1, int(moq_by_family.get(family, 1)))
                released = int(math.ceil(quantity / moq) * moq)
                increment = released - quantity
                if frozen_weeks >= 1:
                    action = "frozen_moq_release" if increment > 0 else "frozen_commit"
                else:
                    action = "moq_round_up" if increment > 0 else "as_requested"
                requested[sku] = released
                mps_actions[sku] = action
                mps_lot_increments[sku] = increment
                if increment > 0:
                    mps_round_up_units += increment
                    mps_round_up_orders += 1
        planned_capacity_gap = pending_capacity_gap.pop(week, _empty_product_dict(active_scenario))
        planned_material_gap = pending_material_gap.pop(week, _empty_product_dict(active_scenario))
        total_planned_capacity_gap += sum(planned_capacity_gap.values())
        total_planned_material_gap += sum(planned_material_gap.values())
        (
            actual_production,
            component_inventory,
            capacity_used,
            material_shortage_by_sku,
            capacity_shortage_by_sku,
            combined_shortage_by_sku,
            setup_minutes_by_run,
            setup_cost_by_run,
        ) = _execute_production(
            active_scenario,
            planner,
            requested,
            component_inventory,
        )
        total_capacity_used += capacity_used
        total_setup_minutes += setup_minutes_by_run
        total_setup_cost += setup_cost_by_run
        total_material_shortage += sum(material_shortage_by_sku.values())
        total_capacity_shortage += sum(capacity_shortage_by_sku.values())
        total_combined_shortage += sum(combined_shortage_by_sku.values())
        for sku, quantity in actual_production.items():
            product = active_scenario.product_map[sku]
            if quantity:
                finished_receipts[week + active_scenario.production_lead_time][sku] = (
                    finished_receipts[week + active_scenario.production_lead_time].get(sku, 0) + quantity
                )
            requested_quantity = requested.get(sku, 0)
            production_rows.append(
                {
                    "policy": policy_name,
                    "week": week,
                    "sku": sku,
                    "requested_production": original_requested.get(sku, requested_quantity),
                    "released_mps_quantity": requested_quantity,
                    "mps_action": mps_actions.get(sku, "planning_policy_disabled"),
                    "mps_lot_increment_units": mps_lot_increments.get(sku, 0),
                    "actual_production": quantity,
                    "production_minutes": quantity * product.production_minutes,
                    "setup_minutes": product.setup_time_min if quantity > 0 else 0.0,
                    "setup_cost": product.setup_cost if quantity > 0 else 0.0,
                    "shortage_units": max(0, requested_quantity - quantity),
                    "planned_capacity_gap_units": planned_capacity_gap.get(sku, 0),
                    "planned_material_gap_units": planned_material_gap.get(sku, 0),
                    "material_shortage_units": material_shortage_by_sku.get(sku, 0),
                    "capacity_shortage_units": capacity_shortage_by_sku.get(sku, 0),
                    "combined_shortage_units": combined_shortage_by_sku.get(sku, 0),
                }
            )
            total_production_cost += quantity * product.unit_cost

        finished_receipts_this_week = finished_receipts.pop(week, {})
        for sku, quantity in finished_receipts_this_week.items():
            finished_inventory[sku] = finished_inventory.get(sku, 0.0) + quantity

        demand_row = active_scenario.demand.loc[week]
        week_demand = 0.0
        week_sales = 0.0
        for product in active_scenario.products:
            sku = product.sku
            demand = float(demand_row[sku])
            available_inventory = max(0.0, finished_inventory.get(sku, 0.0))
            starting_backlog = float(ending_backlog_by_sku.get(sku, 0.0))
            shipped = 0.0
            lost = 0.0
            ending_backlog = 0.0

            if backlog_enabled:
                if demand > 0:
                    customer_order_queues[sku].append(
                        {
                            "order_id": f"CO-W{week:02d}-{sku}",
                            "sku": sku,
                            "requested_week": week,
                            "due_week": week,
                            "requested_qty": demand,
                            "shipped_qty": 0.0,
                        }
                    )
                remaining_inventory = available_inventory
                queue = customer_order_queues[sku]
                while queue and remaining_inventory > 1e-9:
                    order = queue[0]
                    order_remaining = order["requested_qty"] - order["shipped_qty"]
                    ship_qty = min(remaining_inventory, order_remaining)
                    order["shipped_qty"] += ship_qty
                    shipped += ship_qty
                    remaining_inventory -= ship_qty
                    if order["shipped_qty"] + 1e-9 >= order["requested_qty"]:
                        ship_week = week
                        customer_order_rows.append(
                            {
                                **order,
                                "ship_week": ship_week,
                                "short_qty": 0.0,
                                "status": "otif" if ship_week <= order["due_week"] else "late",
                                "is_otif": ship_week <= order["due_week"],
                            }
                        )
                        queue.popleft()
                ending_backlog = sum(
                    order["requested_qty"] - order["shipped_qty"] for order in queue
                )
                ending_backlog_by_sku[sku] = ending_backlog
                total_backlog_shipped += min(starting_backlog, shipped)
                total_backlog_unit_weeks += ending_backlog
                total_late_penalty_cost += (
                    ending_backlog * product.shortage_cost_per_unit * 0.10
                )
                if ending_backlog > 1e-9:
                    stockout_sku_weeks += 1
            else:
                sales = min(available_inventory, demand)
                lost = max(0.0, demand - sales)
                shipped = sales
                if demand > 0:
                    customer_order_rows.append(
                        {
                            "order_id": f"CO-W{week:02d}-{sku}",
                            "sku": sku,
                            "requested_week": week,
                            "due_week": week,
                            "requested_qty": demand,
                            "shipped_qty": sales,
                            "ship_week": week if lost <= 1e-9 else None,
                            "short_qty": lost,
                            "status": "otif" if lost <= 1e-9 else "lost",
                            "is_otif": lost <= 1e-9,
                        }
                    )
                if lost > 0:
                    stockout_sku_weeks += 1

            finished_inventory[sku] = max(0.0, available_inventory - shipped)
            week_demand += demand
            week_sales += shipped
            if not backlog_enabled:
                total_lost_sales_cost += lost * product.shortage_cost_per_unit
            total_sales_value += shipped * product.unit_value
            total_cogs += shipped * product.unit_cost
            holding_cost = finished_inventory[sku] * product.holding_cost_per_unit_week
            total_finished_holding_cost += holding_cost
            inventory_rows.append(
                {
                    "policy": policy_name,
                    "week": week,
                    "record_type": "finished",
                    "item": sku,
                    "demand": demand,
                    "sales": shipped,
                    "lost_sales": lost,
                    "backlog_units": ending_backlog if backlog_enabled else 0.0,
                    "receipt_quantity": float(finished_receipts_this_week.get(sku, 0)),
                    "production_received": float(finished_receipts_this_week.get(sku, 0)),
                    "ending_inventory": finished_inventory[sku],
                    "ending_inventory_value": finished_inventory[sku] * product.unit_cost,
                    "holding_cost": holding_cost,
                }
            )
        total_demand += week_demand
        total_sales += week_sales
        if backlog_enabled:
            total_lost += 0.0
        else:
            total_lost += week_demand - week_sales

        history = active_scenario.demand.iloc[: week + 1].copy()
        future_supply: dict[int, dict[str, float]] = defaultdict(dict)
        for supply_source in (pending_material, delayed_material_queue):
            for arrival_week, components in supply_source.items():
                for component, quantity in components.items():
                    future_supply[arrival_week][component] = (
                        future_supply[arrival_week].get(component, 0.0) + quantity
                    )
        plan = planner.plan(
            week=week,
            history=history,
            finished_inventory=finished_inventory,
            component_inventory=component_inventory,
            pending_production=pending_production,
            pending_material=pending_material,
            future_supply=future_supply,
            moq_by_family=moq_by_family if mps_enabled else None,
        )
        next_week = week + 1
        future_plan = plan["future_plan"]
        proposed_nervousness = 0.0
        blocked_frozen_changes = 0.0
        accepted_plan_revision = 0.0
        new_accepted_mps: dict[int, dict[str, int]] = {}

        for target_week, proposed_plan in future_plan.items():
            old_forecast_plan = previous_future_plan.get(target_week)
            if old_forecast_plan is not None:
                proposed_nervousness += sum(
                    abs(int(proposed_plan.get(sku, 0)) - int(old_forecast_plan.get(sku, 0)))
                    for sku in active_scenario.product_map
                )

            old_accepted_plan = accepted_mps_versions.get(target_week)
            chosen_plan = dict(proposed_plan)
            is_frozen_bucket = (
                mps_enabled
                and frozen_weeks > 0
                and target_week <= week + frozen_weeks
                and old_accepted_plan is not None
            )
            if is_frozen_bucket:
                blocked_frozen_changes += sum(
                    abs(int(proposed_plan.get(sku, 0)) - int(old_accepted_plan.get(sku, 0)))
                    for sku in active_scenario.product_map
                )
                chosen_plan = dict(old_accepted_plan)

            if old_accepted_plan is not None:
                accepted_plan_revision += sum(
                    abs(int(chosen_plan.get(sku, 0)) - int(old_accepted_plan.get(sku, 0)))
                    for sku in active_scenario.product_map
                )
            new_accepted_mps[target_week] = chosen_plan

        accepted_mps_versions = new_accepted_mps
        schedule_nervousness += accepted_plan_revision
        frozen_schedule_changes += blocked_frozen_changes
        previous_future_plan = {
            target: dict(values) for target, values in future_plan.items()
        }

        next_production = accepted_mps_versions.get(
            next_week, plan["first_week_production"]
        )
        pending_production[next_week] = dict(next_production)
        pending_capacity_gap[next_week] = plan["first_week_capacity_gap"]
        pending_material_gap[next_week] = plan["first_week_material_gap"]
        arrival_week = week + active_scenario.material_lead_time
        for component, quantity in plan["material_order"].items():
            if quantity <= 0:
                continue
            pending_material[arrival_week][component] = pending_material[arrival_week].get(component, 0.0) + quantity
            unit_cost = active_scenario.component_unit_costs.get(component, 0.0)
            order_cost = quantity * unit_cost + active_scenario.purchase_order_cost
            total_purchase_cost += order_cost
            material_rows.append(
                {
                    "policy": policy_name,
                    "order_week": week,
                    "arrival_week": arrival_week,
                    "component": component,
                    "order_quantity": quantity,
                    "unit_cost": unit_cost,
                    "purchase_cost": order_cost,
                }
            )
        current_plan = pending_production.get(next_week, plan["first_week_production"])
        total_plan_change += sum(abs(current_plan[sku] - previous_plan.get(sku, 0)) for sku in current_plan)
        previous_plan = current_plan.copy()
        for component, quantity in component_inventory.items():
            holding_cost = quantity * active_scenario.component_holding_cost_per_unit_week.get(component, 0.0)
            total_component_holding_cost += holding_cost
            inventory_rows.append(
                {
                    "policy": policy_name,
                    "week": week,
                    "record_type": "component",
                    "item": component,
                    "demand": 0.0,
                    "sales": 0.0,
                    "lost_sales": 0.0,
                    "receipt_quantity": float(component_receipts.get(component, 0.0)),
                    "production_received": 0.0,
                    "ending_inventory": quantity,
                    "ending_inventory_value": quantity * active_scenario.component_unit_costs.get(component, 0.0),
                    "holding_cost": holding_cost,
                }
            )

    for sku, queue in customer_order_queues.items():
        for order in queue:
            short_qty = order["requested_qty"] - order["shipped_qty"]
            customer_order_rows.append(
                {
                    **order,
                    "ship_week": None,
                    "short_qty": short_qty,
                    "status": "open_backlog" if backlog_enabled else "lost",
                    "is_otif": False,
                }
            )
    order_trace = pd.DataFrame(customer_order_rows)
    weeks_evaluated = max(1, active_scenario.weeks - active_scenario.train_weeks)
    inventory_trace = pd.DataFrame(inventory_rows)
    finished_trace = inventory_trace[inventory_trace["record_type"] == "finished"]
    component_trace = inventory_trace[inventory_trace["record_type"] == "component"]
    finished_weekly = finished_trace.groupby("week")["ending_inventory"].sum()
    component_weekly = component_trace.groupby("week")["ending_inventory"].sum()
    finished_value_weekly = finished_trace.groupby("week")["ending_inventory_value"].sum()
    average_finished_inventory = float(finished_weekly.mean()) if not finished_weekly.empty else 0.0
    average_component_inventory = float(component_weekly.mean()) if not component_weekly.empty else 0.0
    average_finished_inventory_value = float(finished_value_weekly.mean()) if not finished_value_weekly.empty else 0.0
    period_inventory_turns = total_cogs / max(average_finished_inventory_value, 1.0)
    annualized_inventory_turns = period_inventory_turns * 52.0 / weeks_evaluated
    service_level = 1.0 - stockout_sku_weeks / max(1, weeks_evaluated * len(active_scenario.products))
    fill_rate = total_sales / max(total_demand, 1.0)
    total_cost = (
        total_production_cost
        + total_setup_cost
        + total_purchase_cost
        + total_finished_holding_cost
        + total_component_holding_cost
        + total_lost_sales_cost
        + total_late_penalty_cost
    )
    metrics = {
        "policy": policy_name,
        "weeks_evaluated": weeks_evaluated,
        "total_demand": total_demand,
        "total_sales": total_sales,
        "total_sales_value": total_sales_value,
        "total_cogs": total_cogs,
        "lost_sales": total_lost,
        "fill_rate": fill_rate,
        "backlog_enabled": backlog_enabled,
        "backlog_shipped_units": total_backlog_shipped,
        "ending_backlog_units": sum(ending_backlog_by_sku.values()),
        "backlog_unit_weeks": total_backlog_unit_weeks,
        "late_penalty_cost": total_late_penalty_cost,
        "otif_rate": float(order_trace["is_otif"].mean()) if not order_trace.empty else 0.0,
        "late_order_rate": float((order_trace["status"] == "late").mean()) if not order_trace.empty else 0.0,
        "service_level": service_level,
        "stockout_sku_weeks": stockout_sku_weeks,
        "average_finished_inventory": average_finished_inventory,
        "average_finished_inventory_value": average_finished_inventory_value,
        "average_component_inventory": average_component_inventory,
        "period_inventory_turns": period_inventory_turns,
        "inventory_turns": annualized_inventory_turns,
        "capacity_utilization": total_capacity_used / max(active_scenario.capacity_minutes_per_week * weeks_evaluated, 1.0),
        "setup_minutes": total_setup_minutes,
        "setup_cost": total_setup_cost,
        "material_shortage_units": total_material_shortage,
        "capacity_shortage_units": total_capacity_shortage,
        "combined_shortage_units": total_combined_shortage,
        "planned_capacity_gap_units": total_planned_capacity_gap,
        "planned_material_gap_units": total_planned_material_gap,
        "plan_change_units": total_plan_change,
        "schedule_nervousness_units": schedule_nervousness,
        "frozen_schedule_change_units": frozen_schedule_changes,
        "frozen_changes_blocked_units": frozen_schedule_changes,
        "mps_round_up_units": mps_round_up_units,
        "mps_round_up_orders": mps_round_up_orders,
        "delayed_receipt_units": delayed_receipt_units,
        "supplier_delay_weeks_config": sum(supplier_delay_weeks.values()),
        "production_cost": total_production_cost,
        "purchase_cost": total_purchase_cost,
        "finished_holding_cost": total_finished_holding_cost,
        "component_holding_cost": total_component_holding_cost,
        "lost_sales_cost": total_lost_sales_cost,
        "total_cost": total_cost,
    }
    return PolicyResult(
        policy_name=policy_name,
        production_plan=pd.DataFrame(production_rows),
        material_plan=pd.DataFrame(material_rows),
        inventory_trace=inventory_trace,
        metrics=metrics,
        events=pd.DataFrame(delay_events),
        order_trace=order_trace,
    )

