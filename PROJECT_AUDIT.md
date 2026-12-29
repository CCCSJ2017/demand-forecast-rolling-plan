# Project audit and evidence boundary

## What this project demonstrates

This repository is a reproducible planning prototype that links time-series forecast selection, safety stock, ABC-XYZ classification, MRP, multi-period capacity allocation, weekly execution simulation and a public M4 Weekly benchmark.

## Evidence classification

| Result | Classification | How to describe it |
| --- | --- | --- |
| Forecast metrics | Offline holdout result | Evaluated on the self-built demand path |
| Fill Rate, shortage and cost | Simulation result | Depends on the supplied BOM, lead times, costs and demand |
| Rolling-optimized policy | Rolling-window multi-period MILP allocation | It is not a full-horizon global optimum |
| M4 Weekly metrics | Public holdout result | Only the bundled M4 Weekly subset is evaluated by default |
| Capacity sensitivity | Scenario experiment | It does not estimate a real plant expansion effect |

The default demand, BOM, lead times, costs and inventory are synthetic. The project includes a long-form demand CSV adapter so the demand path can be replaced without changing the forecasting and planning code. Product master, BOM and cost data still require a separate, validated source.

## Reproducible workflow

    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    python run_project.py --config scenario_config.example.json
    python -m pytest -q

To validate a replacement demand file:

    python run_project.py --config scenario_config.example.json --demand-csv path/to/demand.csv

The CSV must contain week, sku and demand columns with one row per SKU and week. The adapter rejects duplicate rows, missing SKU-week combinations, negative demand and non-numeric values.

## Before using enterprise data

Add real BOM, inventory, supplier lead-time, frozen-window, minimum-batch, changeover, quality and order-priority data. Compare the model against historical plans and actual fulfillment before presenting a business improvement claim.
