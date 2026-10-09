"""Features, the answer to learn, and the baselines for the search-demand growth model
(docs/DATAFORSEO_TRAINING_DATA_PLAN.md steps 4-5). Pure numpy/pandas, so training and any later use in the
weekly jobs share one definition.

Words used throughout:
- origin: the month t we pretend to stand in. A row is (keyword, origin).
- M3[t]: average monthly searches over the three months ending at t.
- the answer ("y"): ln(M3[t+3] / M3[t]), i.e. how much the next three months average above the last three,
  on a log scale (0 = flat, 0.69 = doubled, -0.69 = halved).
- a month Google has no figure for counts as FLOOR searches: it means "below what Google reports".
Nothing at origin t may use a month after t; tests/test_search_growth.py checks that by changing the future.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

FLOOR = 10.0
HORIZON = 3
MIN_ORIGIN = 14  # M3[t-12] must exist, which needs months t-14..t-12
MIN_LEVEL = 100.0  # a keyword is only ranked at origins where it averaged at least this many searches
MIN_HISTORY = 12  # ...and had at least this many months with a real figure
GREW = float(np.log(1.2))  # "really grew": the next three months average at least 20% above the last three
SHAPE_MONTHS = 12


def dense(records: list[dict]) -> tuple[int, np.ndarray]:
    """History records (app/search_history.py) -> (month number of column 0, matrix keywords x months, NaN where Google has no figure)."""
    first = min(m for r in records for m, _ in r["months"])
    last = max(m for r in records for m, _ in r["months"])
    volumes = np.full((len(records), last - first + 1), np.nan)
    for i, r in enumerate(records):
        if r["months"]:
            months = np.asarray(r["months"], dtype=float)
            volumes[i, months[:, 0].astype(int) - first] = months[:, 1]
    return first, volumes


def _rolling3(filled: np.ndarray) -> np.ndarray:
    """M3 for every month; NaN for the first two."""
    padded = np.concatenate([np.zeros((filled.shape[0], 1)), np.cumsum(filled, axis=1)], axis=1)
    m3 = np.full(filled.shape, np.nan)
    m3[:, 2:] = (padded[:, 3:] - padded[:, :-3]) / 3
    return m3


def build(first: int, volumes: np.ndarray, category: np.ndarray, cpc: np.ndarray, competition: np.ndarray, words: np.ndarray,
          origins: range | None = None) -> pd.DataFrame:
    """One row per (keyword, origin) where the keyword was big enough and had enough history to be ranked.
    Columns: the model's features, `y` (NaN when the next three months are not known yet), and the
    baselines' scores `b_pct`, `b_inv`, `b_ly`, `b_g3`, `b_ly_mean`, `b_ly_min`, and `y_res` (the answer minus the seasonal expectation). `kw` indexes the input rows; `t` is the origin's month number."""
    n, total = volumes.shape
    present = ~np.isnan(volumes)
    filled = np.where(present, np.maximum(volumes, FLOOR), FLOOR)
    log_filled = np.log(filled)
    m3 = _rolling3(filled)
    log_m3 = np.log(m3)
    seen = np.cumsum(present, axis=1)
    steps = np.diff(log_filled, axis=1)
    origins = origins if origins is not None else range(MIN_ORIGIN, total)
    frames = []
    for t in origins:
        if t < MIN_ORIGIN or t >= total:
            continue
        history = seen[:, t]
        ranked = (m3[:, t] >= MIN_LEVEL) & (history >= MIN_HISTORY)
        if not ranked.any():
            continue
        level = log_m3[:, t]
        g3 = level - log_m3[:, t - 3]
        # the category's own growth among keywords ranked this month (past data only)
        weights = ranked.astype(float)
        sums = np.bincount(category, weights=np.where(ranked, g3, 0.0), minlength=category.max() + 1)
        counts = np.bincount(category, weights=weights, minlength=category.max() + 1)
        cat_g3 = (sums / np.maximum(counts, 1))[category]
        older = filled[:, t - 11 : t - 2].mean(axis=1)  # the nine months before the last three
        newest9 = filled[:, t - 8 : t + 1].mean(axis=1)
        cols = {
            "kw": np.arange(n), "t": np.full(n, first + t), "cat": category, "moy": np.full(n, (first + t) % 12 + 1),
            "lvl": level, "g3": g3, "g6": level - log_m3[:, t - 6], "g12": level - log_m3[:, t - 12],
            "ly1": log_m3[:, t - 9] - log_m3[:, t - 12],  # what this same window did a year ago
            "ly2": (log_m3[:, t - 21] - log_m3[:, t - 24]) if t >= 26 else np.full(n, np.nan),  # and two years ago
            "vol12": steps[:, t - 12 : t].std(axis=1), "hist": history, "p12": present[:, t - 11 : t + 1].mean(axis=1),
            "cat_g3": cat_g3, "cpc": cpc, "comp": competition, "words": words,
            **{f"sh{k}": log_filled[:, t - k] - level for k in range(SHAPE_MONTHS)},
            "y": (log_m3[:, t + HORIZON] - level) if t + HORIZON < total else np.full(n, np.nan),
            # baselines: today's calculation as it was meant (newest three months vs the nine before), last year's
            # same window, and plain momentum
            "b_pct": (m3[:, t] - older) / older,
            # what production computed until 2026-10-08: the same formula read on a newest-first list, i.e. the
            # OLDEST three months against the newest nine. Kept so the report can show the cost of that bug.
            "b_inv": (filled[:, t - 11 : t - 8].mean(axis=1) - newest9) / newest9,
        }
        ly1, ly2 = cols["ly1"], cols["ly2"]
        # what the same window did in the last two years: their average (`seas`, the seasonal expectation) and the
        # smaller of the two ("both years rose by at least this much"). Last year alone stands in until two years exist.
        seas = np.where(np.isnan(ly2), ly1, (ly1 + ly2) / 2)
        cols["b_ly"] = ly1
        cols["b_g3"] = cols["g3"]
        cols["b_ly_mean"] = seas
        cols["b_ly_min"] = np.fmin(ly1, np.where(np.isnan(ly2), ly1, ly2))
        cols["y_res"] = cols["y"] - seas  # growth BEYOND the seasonal expectation: the part a seasonal rule cannot see
        frames.append(pd.DataFrame({k: v[ranked] for k, v in cols.items()}))
    if not frames:
        return pd.DataFrame()
    frame = pd.concat(frames, ignore_index=True)
    return frame.astype({c: "float32" for c in frame.columns if c not in ("kw", "t", "cat", "moy", "hist")})


FEATURES = ["cat", "moy", "lvl", "g3", "g6", "g12", "ly1", "ly2", "vol12", "hist", "p12", "cat_g3", "cpc", "comp", "words",
            *[f"sh{k}" for k in range(SHAPE_MONTHS)]]


def precision_at_k(frame: pd.DataFrame, score: str, k: int = 50, answer: str = "y") -> dict:
    """Each origin month: rank by `score`, take the top k, and see what share really grew (`answer` >= GREW; `y` unless
    asked for `y_res`, growth beyond the seasonal expectation). Rows whose answer is
    not known yet are left out. Ties are broken by a fixed shuffle: Google's volumes come in buckets, so
    scores tie often and "first row wins" would favour whichever category sorts first. Returns the mean over
    months, the per-month shares, the share of ALL ranked keywords that grew (what picking at random would
    give) and the mean answer among the picks."""
    known = frame[frame[answer].notna()]
    shares, base, picked_y = {}, {}, []
    for t, month in known.groupby("t"):
        top = month.sample(frac=1, random_state=int(t)).nlargest(k, score, keep="first")
        shares[int(t)] = float((top[answer] >= GREW).mean())
        base[int(t)] = float((month[answer] >= GREW).mean())
        picked_y.append(float(top[answer].mean()))
    return {
        "precision": float(np.mean(list(shares.values()))) if shares else float("nan"), "by_month": shares,
        "base_rate": float(np.mean(list(base.values()))) if base else float("nan"),
        "mean_y_of_picks": float(np.mean(picked_y)) if picked_y else float("nan"),
    }


# --- the seasonal flag shown to clients (docs/SEARCH_DEMAND_MODEL_REPORT.md, "The seasonal flag") ---------------------------------
# Thresholds from the backtest on unseen months (Jul 2025 - May 2026, 2,700 phrases chosen without looking at growth):
#   both of the last two years rose 50%+ in this stretch  -> the next three months rose 20%+ in about 83% of cases (worst month 60%)
#   both fell by a third or more (the mirror of +50%)      -> the next three months fell 20%+ in about 94% of cases (worst month 80%)
RAMP_AT = float(np.log(1.5))
DIP_AT = -float(np.log(1.5))
MIN_SEARCHES = 100
MIN_MONTHS = 27  # months t-26..t: the windows two years back must be fully observed, not filled with the floor


def month_label(month_number: int) -> str:
    return ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")[month_number % 12]


def seasonal_outlook(months: list[tuple[int, float]], as_of: int | None = None) -> dict:
    """One keyword's seasonal read from its monthly searches [(month number, searches), ...] in any order.

    Looks at the stretch of the year that comes next: how the three months after `as_of` compared with the three months ending at
    `as_of` last year and the year before (the same definitions as build(): ly1, ly2). `as_of` defaults to the keyword's newest month;
    pass the newest month of the whole batch so a keyword that stopped reporting is not read as current.

    signal: "ramp" (both years rose 50%+), "dip" (both fell by a third or more), "none" (no strong pattern) or "insufficient"
    (then `note` says why: too little history or too few searches). Percent changes are of the three-month average."""
    have = {int(m): float(v) for m, v in months}
    t = as_of if as_of is not None else (max(have) if have else None)
    blank = {"signal": "insufficient", "as_of": t, "searches_3m": None, "last_year_pct": None, "two_years_ago_pct": None, "months_of_history": len(have), "note": None}
    if not have or t is None or t not in have:
        return {**blank, "note": "no recent figures"}
    if any(m not in have for m in range(t - MIN_MONTHS + 1, t + 1)):
        return {**blank, "note": f"needs {MIN_MONTHS} months of history without gaps"}

    def m3(m: int) -> float:
        return sum(max(have[m - k], FLOOR) for k in range(3)) / 3

    level = m3(t)
    if level < MIN_SEARCHES:
        return {**blank, "searches_3m": round(level), "note": f"under {MIN_SEARCHES} searches a month"}
    ly1 = float(np.log(m3(t - 9) / m3(t - 12)))
    ly2 = float(np.log(m3(t - 21) / m3(t - 24)))
    signal = "ramp" if min(ly1, ly2) >= RAMP_AT else "dip" if max(ly1, ly2) <= DIP_AT else "none"
    pct = lambda x: round((float(np.exp(x)) - 1) * 100, 1)  # noqa: E731
    return {**blank, "signal": signal, "searches_3m": round(level), "last_year_pct": pct(ly1), "two_years_ago_pct": pct(ly2), "note": None}
