# Demand CSV import guide

The optional demand adapter accepts a long-form CSV with exactly these columns:

| Column | Type | Meaning |
| --- | --- | --- |
| week | integer | Zero-based week index from 0 to weeks - 1 |
| sku | string | One of the SKUs in the scenario product master |
| demand | non-negative number | Observed demand for the SKU in that week |

Example:

    week,sku,demand
    0,SKU-A01,185
    0,SKU-A02,138
    1,SKU-A01,191
    1,SKU-A02,140

The adapter rejects duplicate week/SKU rows, missing combinations, unknown SKUs, negative demand and non-numeric values. It only replaces the demand path. Product master, BOM, inventory, capacity, lead times and costs remain scenario inputs and need their own validated source.
