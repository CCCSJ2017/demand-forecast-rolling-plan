-- PMC v2.2 planning KPI queries.
-- Load outputs_v2_2 CSVs into SQLite tables with the same names, for example:
--   .mode csv
--   .import --csv outputs_v2_2/mps_execution_actions_v22.csv mps_execution_actions

-- 1. Weekly released vs actual production and material/capacity shortfall.
SELECT
    week,
    SUM(released_mps_quantity) AS released_qty,
    SUM(actual_production) AS actual_qty,
    SUM(setup_minutes) AS setup_minutes,
    SUM(material_shortage_units) AS material_shortage,
    SUM(capacity_shortage_units) AS capacity_shortage
FROM mps_execution_actions
GROUP BY week
ORDER BY week;

-- 2. Order-level OTIF, late and open backlog counts.
SELECT
    status,
    COUNT(*) AS order_count,
    SUM(requested_qty) AS requested_units,
    SUM(shipped_qty) AS shipped_units
FROM customer_order_fulfillment
GROUP BY status
ORDER BY order_count DESC;

-- 3. Component supply delay exposure by component.
SELECT
    component,
    COUNT(*) AS delay_batches,
    SUM(delayed_quantity) AS delayed_units,
    AVG(delay_weeks) AS avg_delay_weeks
FROM supplier_delay_events
GROUP BY component;

-- 4. Future material coverage by arrival week.
SELECT
    arrival_week,
    component,
    SUM(order_quantity) AS incoming_qty,
    SUM(purchase_cost) AS purchase_cost
FROM material_orders
GROUP BY arrival_week, component
ORDER BY arrival_week, component;

-- 5. Kitting exceptions and future arrivals.
SELECT
    kitting_status,
    COUNT(*) AS order_count,
    MIN(kitting_ready_week) AS min_kit_week,
    MAX(kitting_ready_week) AS max_kit_week
FROM order_kitting
GROUP BY kitting_status;

-- 6. SKU service and ending inventory from the finished-goods trace.
SELECT
    item AS sku,
    SUM(demand) AS demand,
    SUM(sales) AS shipped,
    SUM(backlog_units) AS backlog_unit_weeks,
    AVG(ending_inventory) AS avg_inventory
FROM inventory_trace
WHERE record_type = 'finished'
GROUP BY item
ORDER BY demand DESC;
