"""Trains and judges the search-demand growth model (docs/DATAFORSEO_TRAINING_DATA_PLAN.md steps 4-5). No spending.

    python scripts/train_search_growth.py [--data-dir ...] [--audit-dir ...]

Research only: needs lightgbm and scikit-learn, which are NOT in requirements.txt (they join it if a model is ever published).

Rows are (keyword, origin month); the answer is how much the next three months average above the last three
(app/search_growth.py). The split is by origin month, never random, with a three-month gap so no answer in an
earlier part overlaps the next part:

    train  origins up to 2024-03   |   tune  2024-07 .. 2025-03   |   test  2025-07 onward

Two keyword lists are used because the first one cannot be trusted on its own: it is each seed's biggest keywords by
CURRENT volume, so keywords that exploded recently are always in it (build_audit_pool.py explains). The audit list
was chosen without looking at volume or growth, so it decides.
  model A  learns the answer `y` from the main list; tried on the main and the audit test months
  model R  learns `y_res`, the growth BEYOND what the same window did in the last two years (the seasonal expectation),
           i.e. whether anything can tell a real breakout from a seasonal ramp
Baselines: today's calculation (corrected, and as it ran until 2026-10-08), last year's window, momentum, and two simple
seasonal rules (mean of the last two years' window; the smaller of the two). The plan's gate is set against the first
four; the strongest simple rule is the fair benchmark for whether a model earns its place.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.search_growth import FEATURES, GREW, build, dense, precision_at_k  # noqa: E402
from app.search_history import month_number  # noqa: E402

GATE_MARGIN = 0.10
K = 50
TRAIN_END, TUNE_START, TUNE_END, TEST_START = month_number(2024, 3), month_number(2024, 7), month_number(2025, 3), month_number(2025, 7)
PLAN_BASELINES = ["b_pct", "b_ly"]  # the plan's gate: today's calculation (corrected) and last year's window
SIMPLE = ["b_pct", "b_inv", "b_ly", "b_g3", "b_ly_mean", "b_ly_min"]
STATIC = ["cat", "cat_g3", "cpc", "comp", "words"]  # known today, not as of the origin month
SPECS = [("full", "reg"), ("full", "cls"), ("history_only", "reg")]
CATEGORIES: list[str] = []


def frame_for(data_dir: Path) -> pd.DataFrame:
    """History in data_dir -> the (keyword, origin) table. Keywords whose last 36 months are identical are variants Google
    reports as one series: only the first is kept, so a cluster of clones cannot fill the top picks."""
    universe = {r["keyword"] for r in json.loads((data_dir / "universe.json").read_text())}
    records, seen = [], set()
    for line in (data_dir / "history.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line) if line else None
        if r and r["months"] and r["keyword"] in universe and (key := tuple(map(tuple, r["months"][-36:]))) not in seen:
            seen.add(key)
            records.append(r)
    CATEGORIES[:] = sorted(set(CATEGORIES) | {r["category"] for r in records})
    category = np.array([CATEGORIES.index(r["category"]) for r in records])
    nan = lambda v: np.nan if v is None else float(v)  # noqa: E731
    first, volumes = dense(records)
    frame = build(first, volumes, category, np.array([nan(r["cpc"]) for r in records]), np.array([nan(r["competition"]) for r in records]),
                  np.array([len(r["keyword"].split()) for r in records], dtype=float))
    frame["cat"] = frame["cat"].astype("int32")
    frame.attrs["keywords"] = [r["keyword"] for r in records]  # `kw` in the frame indexes this list
    print(f"{data_dir.name}: {len(records)} distinct series, {len(frame):,} rows, months {first}..{first + volumes.shape[1] - 1}")
    return frame


def parts(frame: pd.DataFrame):
    known = frame[frame["y"].notna()]
    return known[known["t"] <= TRAIN_END].copy(), known[(known["t"] >= TUNE_START) & (known["t"] <= TUNE_END)].copy(), known[known["t"] >= TEST_START].copy()


def spearman(frame: pd.DataFrame, score: str, answer: str = "y") -> float:
    return float(frame[[score, answer]].rank().corr().iloc[0, 1])


def fit(train: pd.DataFrame, tune: pd.DataFrame, features: list[str], kind: str, target: str):
    import lightgbm as lgb

    common = dict(n_estimators=3000, learning_rate=0.05, num_leaves=63, min_child_samples=200, subsample=0.8, subsample_freq=1,
                  colsample_bytree=0.8, reg_lambda=5.0, random_state=0, n_jobs=-1, verbose=-1)
    stop = [lgb.early_stopping(50, verbose=False)]
    cat = ["cat"] if "cat" in features else "auto"
    if kind == "reg":
        model = lgb.LGBMRegressor(objective="regression", **common)
        model.fit(train[features], train[target].clip(-2, 2), eval_set=[(tune[features], tune[target].clip(-2, 2))], categorical_feature=cat, callbacks=stop)
    else:
        model = lgb.LGBMClassifier(objective="binary", **common)
        model.fit(train[features], train[target] >= GREW, eval_set=[(tune[features], tune[target] >= GREW)], categorical_feature=cat, callbacks=stop)
    return model


def predict(model, kind: str, features: list[str], part: pd.DataFrame) -> np.ndarray:
    return model.predict(part[features]) if kind == "reg" else model.predict_proba(part[features])[:, 1]


def train_and_choose(train, tune, label: str, target: str, specs=SPECS):
    """Fits one model per spec; returns {column: (model, kind, features)} and, per feature set, the column with the best
    Precision@K on `tune` (never on test)."""
    trained = {}
    for name, kind in specs:
        features = FEATURES if name == "full" else [f for f in FEATURES if f not in STATIC]
        model = fit(train, tune, features, kind, target)
        col = f"{label}_{name}_{kind}"
        tune[col] = predict(model, kind, features, tune)
        trained[col] = (model, kind, features)
        print(f"  {col}: {model.best_iteration_} trees; tune P@{K} = {precision_at_k(tune, col, K, target)['precision']:.3f}")
    best = {}
    for name in {n for n, _ in specs}:
        best[name] = max((c for c in trained if f"_{name}_" in c), key=lambda c: precision_at_k(tune, c, K, target)["precision"])
    return trained, best


def summarize(part: pd.DataFrame, columns: dict[str, str], answer: str) -> dict:
    out = {label: {**precision_at_k(part, col, K, answer), "p20": precision_at_k(part, col, 20, answer)["precision"],
                   "spearman_with_answer": spearman(part, col, answer)} for label, col in columns.items()}
    out["random"] = precision_at_k(part.assign(rand=np.random.default_rng(0).random(len(part))), "rand", K, answer)
    out["rows"] = len(part)
    return out


def show(title: str, r: dict, labels: list[str], answer_name: str) -> None:
    print(f"\n{title}: top {K} per month; 'grew' = {answer_name} >= 20%; {r['rows']:,} rows; picking at random {r['random']['precision']:.3f}")
    for label in labels:
        x = r[label]
        print(f"  {label:18} P@{K} {x['precision']:.3f}  P@20 {x['p20']:.3f}  mean answer of picks {x['mean_y_of_picks']:+.2f}  rank-correlation {x['spearman_with_answer']:+.3f}")


def main(data_dir: Path, audit_dir: Path | None) -> None:
    main_frame = frame_for(data_dir)
    audit_frame = frame_for(audit_dir) if audit_dir else None
    m_train, m_tune, m_test = parts(main_frame)
    print(f"main rows: train {len(m_train):,} | tune {len(m_tune):,} | test {len(m_test):,}")
    print("model A (learns the answer y):")
    a_models, a_best = train_and_choose(m_train, m_tune, "A", "y")
    print("model R (learns growth beyond the seasonal expectation):")
    r_models, r_best = train_and_choose(m_train, m_tune, "R", "y_res", [("full", "reg"), ("full", "cls")])
    a_full, a_hist, r_full = a_best["full"], a_best["history_only"], r_best["full"]
    report = {"k": K, "gate_margin": GATE_MARGIN, "chosen": {"A_full": a_full, "A_history_only": a_hist, "R_full": r_full}}

    def score_into(part):
        for col, (model, kind, features) in {**a_models, **r_models}.items():
            part[col] = predict(model, kind, features, part)

    sets = {"main_test": m_test}
    if audit_frame is not None:
        u_train, u_tune, u_test = parts(audit_frame)
        print(f"audit rows: train {len(u_train):,} | tune {len(u_tune):,} | test {len(u_test):,}")
        sets["audit_test"] = u_test
    columns = {**{b: b for b in SIMPLE}, "A_full": a_full, "A_history_only": a_hist}
    for name, part in sets.items():
        score_into(part)
        report[name] = summarize(part, columns, "y")
        report[name + "_beyond_season"] = summarize(part, {"b_g3": "b_g3", "b_ly_min": "b_ly_min", "b_ly_mean": "b_ly_mean", "A_full": a_full, "R_full": r_full}, "y_res")
        report[name + "_beyond_season"]["share_exploding"] = float((part["y"] > np.log(20)).mean())

    json.dump(report, open(data_dir / "report.json", "w"), indent=1, default=float)
    a_models[a_full][0].booster_.save_model(str(data_dir / "model_A_full.txt"))
    r_models[r_full][0].booster_.save_model(str(data_dir / "model_R_full.txt"))

    for name in sets:
        tag = "AUDIT LIST (chosen without looking at growth)" if name == "audit_test" else "MAIN LIST"
        show(f"{tag}, test months: will the next 3 months be >= 20% above the last 3?", report[name], [*SIMPLE, "A_history_only", "A_full"], "next 3 months vs last 3")
        show(f"{tag}, test months: will growth BEAT the seasonal expectation by >= 20%?", report[name + "_beyond_season"], ["b_g3", "b_ly_mean", "b_ly_min", "A_full", "R_full"], "growth beyond the seasonal expectation")
    if "audit_test" in report:
        r = report["audit_test"]
        for label, baselines in (("the plan's two baselines", PLAN_BASELINES), ("the strongest simple rule", SIMPLE[:1] + SIMPLE[2:])):
            best = max(baselines, key=lambda b: r[b]["precision"])
            margin = r["A_full"]["precision"] - r[best]["precision"]
            won = sum(r["A_full"]["by_month"][m] > r[best]["by_month"][m] for m in r["A_full"]["by_month"])
            print(f"\nGATE vs {label} (audit list): model A {r['A_full']['precision']:.3f} vs {best} {r[best]['precision']:.3f}: margin {margin:+.3f}, needs {GATE_MARGIN:+.2f}; "
                  f"wins {won}/{len(r['A_full']['by_month'])} months -> {'PASS' if margin >= GATE_MARGIN else 'FAIL'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "trend-intel-data" / "keyword-universe")
    parser.add_argument("--audit-dir", type=Path, default=Path.home() / "trend-intel-data" / "audit-pool")
    args = parser.parse_args()
    main(args.data_dir, args.audit_dir if args.audit_dir.exists() else None)
