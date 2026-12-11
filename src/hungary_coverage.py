"""Coverage and gaps of the Hungary files (data/hungary/*.csv) -> data/hungary/coverage.csv.

For every time-series column: first and last timestamp with a value, number of expected steps
between them, number missing, and the missing periods (longest first, at most 15 listed).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

DIR = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data" / "hungary")
FREQ = {"_hourly.csv": "1h", "_15min.csv": "15min"}


def gaps(mask: pd.Series, step: pd.Timedelta) -> list[tuple[pd.Timestamp, pd.Timestamp, int]]:
    """Runs of True in mask (missing), as (first missing, last missing, steps)."""
    out = []
    run = (mask != mask.shift()).cumsum()
    for _, g in mask[mask].groupby(run[mask]):
        out.append((g.index[0], g.index[-1], len(g)))
    return sorted(out, key=lambda x: -x[2])


def main() -> None:
    rows = []
    for p in sorted(DIR.glob("*.csv")):
        if p.name.startswith("_") or p.name == "coverage.csv":
            continue
        freq = next((f for k, f in FREQ.items() if p.name.endswith(k)), None)
        df = pd.read_csv(p)
        if freq is None or "utc" not in df.columns or "product" in df.columns:
            continue  # long-format files (one row per product and direction) are described in README.md
        df["utc"] = pd.to_datetime(df["utc"], utc=True)
        df = df.groupby("utc").first()  # one row per step
        full = pd.date_range(df.index.min(), df.index.max(), freq=freq)
        df = df.reindex(full)
        step = pd.Timedelta(freq)
        for col in df.columns:
            s = df[col]
            valid = s.dropna().index
            if valid.empty:
                rows.append({"file": p.name, "column": col, "first": "", "last": "", "expected": 0, "missing": 0, "missing_periods": "no data"})
                continue
            span = s.loc[valid.min(): valid.max()]
            miss = span.isna()
            g = gaps(miss, step)
            fmt = lambda t: t.strftime("%Y-%m-%d %H:%M")  # noqa: E731
            listed = "; ".join(f"{fmt(a)}..{fmt(b)} ({n})" for a, b, n in g[:15])
            if len(g) > 15:
                listed += f"; +{len(g) - 15} shorter"
            rows.append({"file": p.name, "column": col, "first": fmt(valid.min()), "last": fmt(valid.max()),
                         "expected": len(span), "missing": int(miss.sum()), "missing_periods": listed})
    out = pd.DataFrame(rows, columns=["file", "column", "first", "last", "expected", "missing", "missing_periods"])
    out.to_csv(DIR / "coverage.csv", index=False)
    print(out.drop(columns="missing_periods").to_string())


if __name__ == "__main__":
    main()
