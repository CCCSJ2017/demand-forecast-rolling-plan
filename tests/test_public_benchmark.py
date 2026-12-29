from pathlib import Path

from rolling_plan.public_benchmark import evaluate_m4_weekly


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_m4_public_benchmark() -> None:
    frame, summary = evaluate_m4_weekly(
        PROJECT_ROOT / "data/public/m4_weekly/Weekly-train.csv",
        PROJECT_ROOT / "data/public/m4_weekly/Weekly-test.csv",
        limit=3,
    )
    assert len(frame) == 3
    assert summary["series_evaluated"] == 3
    assert (frame["selected_wape"] >= 0).all()
