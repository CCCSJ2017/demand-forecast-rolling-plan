from __future__ import annotations

import argparse
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from rolling_plan.public_benchmark import write_m4_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate forecasting models on M4 Weekly")
    parser.add_argument("--train", type=Path, default=PROJECT_ROOT / "data/public/m4_weekly/Weekly-train.csv")
    parser.add_argument("--test", type=Path, default=PROJECT_ROOT / "data/public/m4_weekly/Weekly-test.csv")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "outputs")
    args = parser.parse_args()
    summary = write_m4_report(args.train, args.test, args.output, limit=args.limit)
    for key, value in summary.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
