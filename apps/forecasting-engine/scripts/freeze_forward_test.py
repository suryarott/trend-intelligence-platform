"""Freezes the search-growth model's predictions for the LATEST month, before its answers exist. No spending.

    python scripts/freeze_forward_test.py

The backtest in train_search_growth.py is as honest as a backtest on a list chosen today can be. A real test needs
months that had not happened when the model was trained. This script stands in the latest month of history (origin),
asks the saved model A and each simple rule for their scores, and writes them with the keyword list to
--data-dir/forward-predictions.csv.gz. Three months later the answers exist: pull history for just the keywords that
matter (the top picks of each method plus a random 700 for the base rate, about $0.20) and compute the same
Precision@50 on them. Upload the file to S3 the day it is made so nobody can edit it afterwards.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import lightgbm as lgb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import train_search_growth as T  # noqa: E402
from app.search_growth import FEATURES  # noqa: E402

SCORES = ["b_pct", "b_ly", "b_g3", "b_ly_mean", "b_ly_min"]


def main(data_dir: Path, audit_dir: Path) -> None:
    model = lgb.Booster(model_file=str(data_dir / "model_A_full.txt"))
    out = []
    for name, directory in (("main", data_dir), ("audit", audit_dir)):
        frame = T.frame_for(directory)
        keywords = frame.attrs["keywords"]
        latest = frame[frame["t"] == frame["t"].max()].copy()  # the newest month: nothing after it is known
        assert latest["y"].isna().all(), "the newest origin must have no answer yet"
        latest["model_A"] = model.predict(latest[FEATURES])
        latest["keyword"] = [keywords[i] for i in latest["kw"]]
        latest["pool"] = name
        out.append(latest[["pool", "keyword", "t", "model_A", *SCORES, "lvl"]])
        print(f"{name}: {len(latest)} keywords ranked at origin month number {int(latest['t'].iloc[0])}")
    result = pd.concat(out, ignore_index=True)
    path = data_dir / "forward-predictions.csv.gz"
    result.to_csv(path, index=False)
    print(f"wrote {path} ({len(result)} rows)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "trend-intel-data" / "keyword-universe")
    parser.add_argument("--audit-dir", type=Path, default=Path.home() / "trend-intel-data" / "audit-pool")
    args = parser.parse_args()
    main(args.data_dir, args.audit_dir)
