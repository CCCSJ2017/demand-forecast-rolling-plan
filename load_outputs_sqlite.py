from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from rolling_plan.db import load_outputs_to_sqlite


def main() -> None:
    parser = argparse.ArgumentParser(description="Load PMC v2.2 CSV outputs into SQLite")
    parser.add_argument("--outputs", default=str(ROOT / "outputs_v2_2"))
    parser.add_argument("--db", default=str(ROOT / "outputs_v2_2" / "planning_kpi.sqlite"))
    args = parser.parse_args()

    counts = load_outputs_to_sqlite(args.outputs, args.db)
    print(f"SQLite database written: {args.db}")
    for table, count in counts.items():
        print(f"  {table}: {count} rows")


if __name__ == "__main__":
    main()
