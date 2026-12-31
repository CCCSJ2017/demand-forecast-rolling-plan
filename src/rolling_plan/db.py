from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

# Maps v2.2 exported CSV files to the table names used in sql/planning_kpi_queries.sql.
OUTPUT_TABLES = {
    "mps_execution_actions_v22.csv": "mps_execution_actions",
    "customer_order_fulfillment.csv": "customer_order_fulfillment",
    "supplier_delay_events_v22.csv": "supplier_delay_events",
    "material_orders_v22.csv": "material_orders",
    "order_kitting_v22.csv": "order_kitting",
    "inventory_trace_v22.csv": "inventory_trace",
}


def load_outputs_to_sqlite(output_dir: str | Path, db_path: str | Path) -> dict[str, int]:
    """Load v2.2 CSV exports into a local SQLite database.

    The loader is intentionally explicit rather than crawling every CSV:
    table names must match the KPI SQL contract. Existing tables are replaced
    so repeated local runs are idempotent.
    """
    output_dir = Path(output_dir)
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    loaded: dict[str, int] = {}
    with sqlite3.connect(db_path) as connection:
        for filename, table_name in OUTPUT_TABLES.items():
            csv_path = output_dir / filename
            if not csv_path.exists():
                raise FileNotFoundError(f"Missing required output file: {csv_path}")
            frame = pd.read_csv(csv_path)
            frame.to_sql(table_name, connection, if_exists="replace", index=False)
            loaded[table_name] = len(frame)

        connection.execute(
            """
            CREATE VIEW IF NOT EXISTS v_order_fulfillment_status AS
            SELECT status, COUNT(*) AS order_count,
                   SUM(requested_qty) AS requested_units,
                   SUM(shipped_qty) AS shipped_units
            FROM customer_order_fulfillment
            GROUP BY status
            """
        )
        connection.execute(
            """
            CREATE VIEW IF NOT EXISTS v_kitting_exceptions AS
            SELECT kitting_status, COUNT(*) AS order_count,
                   MIN(kitting_ready_week) AS min_kit_week,
                   MAX(kitting_ready_week) AS max_kit_week
            FROM order_kitting
            GROUP BY kitting_status
            """
        )
    return loaded
