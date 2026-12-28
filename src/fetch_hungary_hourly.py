"""Hourly update of the Hungarian system data (ENTSO-E). Run by .github/workflows/hungary-hourly.yml.

Writes one file per month in OUT (env, default out/):
  hu_YYYY-MM.csv        same columns and rules as data/hungary/hu_hourly.csv, which it continues
  hu_units_YYYY-MM.csv  output of each reported generation unit (net of its own consumption where reported)
  quarter/YYYY-MM-DD.csv        the same series as published, every 15 minutes (Serbia and Ukraine: hourly, on the hour)
  quarter_units/YYYY-MM-DD.csv  generation units, every 15 minutes
  weather/YYYY-MM-DD.csv        wind at 80 m (km/h, direction it comes from) and solar radiation (W/m2), hourly,
                                on a grid of points over Hungary, model values from Open-Meteo (CC BY 4.0)
  status.json           last hour available for each group of series, and series that failed in this run
Hours are UTC, labelled by their start; values are means of the quarter-hours published so far.
Each run downloads the last HOURS_BACK hours again, so late values and corrections replace earlier ones.
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).parent))
import fetch_hungary as fh  # noqa: E402

OUT = Path(os.environ.get("OUT") or "out")
FIRST = pd.Timestamp("2026-12-11", tz="UTC")  # overlaps the end of data/hungary/hu_hourly.csv
FLOWS = [(a, b) for n in fh.NEIGHBOURS for a, b in (("HU", n), (n, "HU"))]


def hourly(x, start, now):
    """Hourly means of complete hours only: the running hour is left out."""
    x = x.tz_convert("UTC").resample("1h").mean()
    return x[(x.index >= start) & (x.index < now)]


def quarters(x, start):
    x = x.tz_convert("UTC")
    x = x[~x.index.duplicated(keep="last")]
    return x[x.index >= start]


def merge(old: pd.DataFrame | None, new: pd.DataFrame, freq: str = "1h") -> pd.DataFrame:
    """New values win; a missing new value never deletes an old one. Every hour has a row."""
    df = new if old is None else new.combine_first(old)
    cols = list(new.columns) if old is None else list(old.columns) + [c for c in new.columns if c not in old.columns]
    return df.reindex(pd.date_range(df.index.min(), df.index.max(), freq=freq))[cols]


def store(df: pd.DataFrame, prefix: str, by: str = "%Y-%m", freq: str = "1h") -> None:
    for period, part in df.groupby(df.index.strftime(by)):
        path = OUT / f"{prefix}{period}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        old = None
        if path.exists():
            old = pd.read_csv(path, index_col=0)
            old.index = pd.to_datetime(old.index, utc=True)
        out = merge(old, part, freq).round(3)
        out.index = out.index.strftime("%Y-%m-%dT%H:%M:%SZ")
        out.to_csv(path, index_label="utc")
        print(f"WROTE {path.relative_to(OUT)} {out.shape} up to {out.index[-1]}", flush=True)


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


def weather(start) -> pd.DataFrame:
    pts = [(round(45.8 + 0.4 * i, 1), float(16 + j)) for i in range(8) for j in range(8)]
    names = {"wind_speed_80m": "w80", "wind_direction_80m": "d80", "shortwave_radiation": "rad"}
    answer = []
    for i in range(0, len(pts), 16):  # small groups: the free service limits requests per address, shared with other GitHub users
        part = pts[i:i + 16]
        for attempt in range(6):
            r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=120, params={
                "latitude": ",".join(str(a) for a, _ in part), "longitude": ",".join(str(b) for _, b in part),
                "hourly": ",".join(names), "start_date": f"{start:%Y-%m-%d}", "timezone": "GMT",
                "end_date": f"{pd.Timestamp.now(tz='UTC'):%Y-%m-%d}"})
            if r.status_code != 429:
                break
            print("weather 429", r.text[:120], flush=True)
            time.sleep(65)
        r.raise_for_status()
        answer += r.json()
    cols = {}
    for (a, b), d in zip(pts, answer):
        for k, short in names.items():
            cols[f"{short}_{a}_{b:.0f}"] = pd.Series(d["hourly"][k], index=pd.to_datetime(d["hourly"]["time"], utc=True))
    return pd.DataFrame(cols)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now = pd.Timestamp.now(tz="UTC").floor("h")
    back = int(os.environ.get("HOURS_BACK") or 48)
    start = max(FIRST, now.normalize() - pd.Timedelta(hours=back))
    if not list(OUT.glob("quarter/*.csv")):
        start = FIRST
    end = pd.Timestamp.now(tz="UTC").floor("15min")
    c = fh.client()
    tasks = {"load": lambda: fh.call(c, "query_load", "HU", start=start, end=end),
             "generation": lambda: fh.call(c, "query_generation", "HU", start=start, end=end),
             "price": lambda: fh.call(c, "query_day_ahead_prices", "HU", start=start, end=end),
             "units": lambda: fh.call(c, "query_generation_per_plant", "HU", start=start, end=end)}
    for a, b in FLOWS:
        tasks[f"flow_{a}_{b}"] = lambda a=a, b=b: fh.call(c, "query_crossborder_flows", a, b, start=start, end=end)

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
        store(pd.DataFrame(cols).dropna(how="all"), "hu_")
    if "units" in got:
        store(hourly(units(got["units"]), start, now).dropna(how="all"), "hu_units_")
        store(quarters(units(got["units"]), start).dropna(how="all"), "quarter_units/", "%Y-%m-%d", "15min")

    q = {}
    if "load" in got:
        q["load_mw"] = quarters(got["load"].iloc[:, 0], start)
    if "generation" in got:
        g = fh.gen_columns(got["generation"])
        g = quarters(g.T.groupby(level=0).sum(min_count=1).T, start)
        q.update({k: g[k] for k in g.columns})
    if "price" in got:
        q["price_da_eur_mwh"] = quarters(got["price"], start)
    for a, b in FLOWS:
        if f"flow_{a}_{b}" in got:
            q[f"flow_{a}_{b}_mw"] = quarters(got[f"flow_{a}_{b}"], start)
    if q:
        store(pd.DataFrame(q).dropna(how="all"), "quarter/", "%Y-%m-%d", "15min")
    try:
        store(weather(start if list(OUT.glob("weather/*.csv")) else now.normalize() - pd.Timedelta(days=14)), "weather/", "%Y-%m-%d")
    except Exception as exc:  # noqa: BLE001
        failed["weather"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        print("weather", failed["weather"], flush=True)

    last = {k: str(v.last_valid_index()) for k, v in cols.items() if k in ("load_mw", "gen_nuclear_mw", "price_da_eur_mwh") or k.startswith("flow_")}
    if "units" in got:
        last["units"] = str(hourly(units(got["units"]), start, now).dropna(how="all").index.max())
    (OUT / "status.json").write_text(json.dumps({"last_hour": last, "last_quarter": {k: str(v.last_valid_index()) for k, v in q.items() if k in ("load_mw", "gen_solar_mw", "flow_SK_HU_mw", "flow_HU_UA_mw")}, "failed": failed}, indent=1) + "\n")
    if "load" in failed or "generation" in failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
