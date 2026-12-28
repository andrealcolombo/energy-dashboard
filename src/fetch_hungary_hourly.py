"""Hourly update of the Hungarian system data (ENTSO-E). Run by .github/workflows/hungary-hourly.yml.

Writes one file per month in OUT (env, default out/):
  hu_YYYY-MM.csv        same columns and rules as data/hungary/hu_hourly.csv, which it continues
  hu_units_YYYY-MM.csv  output of each reported generation unit (net of its own consumption where reported)
  status.json           last hour available for each group of series, and series that failed in this run
Hours are UTC, labelled by their start; values are means of the quarter-hours published so far.
Each run downloads the last HOURS_BACK hours again, so late values and corrections replace earlier ones.
"""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import fetch_hungary as fh  # noqa: E402

OUT = Path(os.environ.get("OUT") or "out")
FIRST = pd.Timestamp("2026-12-11", tz="UTC")  # overlaps the end of data/hungary/hu_hourly.csv
FLOWS = [(a, b) for n in fh.NEIGHBOURS for a, b in (("HU", n), (n, "HU"))]


def hourly(x, start, now):
    """Hourly means of complete hours only: the running hour is left out."""
    x = x.tz_convert("UTC").resample("1h").mean()
    return x[(x.index >= start) & (x.index < now)]


def merge(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """New values win; a missing new value never deletes an old one. Every hour has a row."""
    df = new if old is None else new.combine_first(old)
    cols = list(new.columns) if old is None else list(old.columns) + [c for c in new.columns if c not in old.columns]
    return df.reindex(pd.date_range(df.index.min(), df.index.max(), freq="1h"))[cols]


def store(df: pd.DataFrame, prefix: str) -> None:
    for month, part in df.groupby(df.index.strftime("%Y-%m")):
        path = OUT / f"{prefix}_{month}.csv"
        old = None
        if path.exists():
            old = pd.read_csv(path, index_col=0)
            old.index = pd.to_datetime(old.index, utc=True)
        out = merge(old, part).round(3)
        out.index = out.index.strftime("%Y-%m-%dT%H:%M:%SZ")
        out.to_csv(path, index_label="utc")
        print(f"WROTE {path.name} {out.shape} up to {out.index[-1]}", flush=True)


def units(df: pd.DataFrame) -> pd.DataFrame:
    made, used = {}, {}
    for col in df.columns:
        name, kind, what = (list(col) + ["", ""])[:3]
        (used if what == "Actual Consumption" else made)[f"{name}|{kind}"] = df[col]
    out = {}
    for key in dict.fromkeys([*made, *used]):
        g, u = made.get(key), used.get(key)
        # empty only if neither value is published; otherwise a missing one counts as zero
        out[key] = g if u is None else -u if g is None else g.sub(u, fill_value=0)
    return pd.DataFrame(out)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now = pd.Timestamp.now(tz="UTC").floor("h")
    back = int(os.environ.get("HOURS_BACK") or 48)
    start = max(FIRST, now.normalize() - pd.Timedelta(hours=back))
    if not list(OUT.glob("hu_2*.csv")):
        start = FIRST
    c = fh.client()
    tasks = {"load": lambda: fh.call(c, "query_load", "HU", start=start, end=now),
             "generation": lambda: fh.call(c, "query_generation", "HU", start=start, end=now),
             "price": lambda: fh.call(c, "query_day_ahead_prices", "HU", start=start, end=now),
             "units": lambda: fh.call(c, "query_generation_per_plant", "HU", start=start, end=now)}
    for a, b in FLOWS:
        tasks[f"flow_{a}_{b}"] = lambda a=a, b=b: fh.call(c, "query_crossborder_flows", a, b, start=start, end=now)

    def run(name):
        try:
            return name, tasks[name](), None
        except Exception as exc:  # noqa: BLE001
            return name, None, f"{type(exc).__name__}: {str(exc)[:120]}"

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(run, tasks))
    got = {n: r for n, r, e in results if r is not None and len(r)}
    failed = {n: e or "empty" for n, r, e in results if n not in got}
    print("period", start, now, "failed:", failed, flush=True)

    cols = {}
    if "load" in got:
        cols["load_mw"] = hourly(got["load"].iloc[:, 0], start, now)
    if "generation" in got:
        g = fh.gen_columns(got["generation"])
        g = hourly(g.T.groupby(level=0).sum(min_count=1).T, start, now)
        cols.update({k: g[k] for k in g.columns})
    if "price" in got:
        cols["price_da_eur_mwh"] = hourly(got["price"], start, now)
    for a, b in FLOWS:
        if f"flow_{a}_{b}" in got:
            cols[f"flow_{a}_{b}_mw"] = hourly(got[f"flow_{a}_{b}"], start, now)
    if cols:
        store(pd.DataFrame(cols).dropna(how="all"), "hu")
    if "units" in got:
        store(hourly(units(got["units"]), start, now).dropna(how="all"), "hu_units")

    last = {k: str(v.last_valid_index()) for k, v in cols.items() if k in ("load_mw", "gen_nuclear_mw", "price_da_eur_mwh") or k.startswith("flow_")}
    if "units" in got:
        last["units"] = str(hourly(units(got["units"]), start, now).dropna(how="all").index.max())
    (OUT / "status.json").write_text(json.dumps({"last_hour": last, "failed": failed}, indent=1) + "\n")
    if "load" in failed or "generation" in failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
