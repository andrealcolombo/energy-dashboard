"""Join the column slices written by parallel jobs (_cols_<target>__<slice>.csv) into <target>.csv."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

DIR = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data" / "hungary")
ORDER = {"hu_hourly": ["core", "AT", "SK", "RO", "HR", "RS", "UA", "SI"],
         "hu_reserves_contracted_hourly": ["fcr", "afrr", "mfrr"]}

groups: dict[str, list[Path]] = {}
for p in DIR.glob("_cols_*.csv"):
    target, part = p.stem[len("_cols_"):].split("__")
    groups.setdefault(target, []).append(p)
rows: dict[str, list[Path]] = {}
for p in DIR.glob("_rows_*.csv"):
    rows.setdefault(p.stem[len("_rows_"):].split("__")[0], []).append(p)
for target, paths in rows.items():  # long-format slices: stacked, not joined
    frames = [pd.read_csv(p) for p in sorted(paths) if p.stat().st_size > 2]  # a slice with no data is an empty file
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    df.to_csv(DIR / f"{target}.csv", index=False)
    print(f"stacked {target}.csv from {[p.name for p in paths]}: {df.shape}")
    for p in paths:
        p.unlink()
for target, paths in groups.items():
    order = ORDER.get(target, [])
    paths.sort(key=lambda p: order.index(p.stem.split("__")[1]) if p.stem.split("__")[1] in order else 99)
    frames = [pd.read_csv(p, index_col="utc") for p in paths]
    df = pd.concat(frames, axis=1)
    if target.startswith("hu_reserves"):
        df = df.dropna(axis=1, how="all")
    df.to_csv(DIR / f"{target}.csv", index_label="utc")
    print(f"joined {target}.csv from {[p.name for p in paths]}: {df.shape}")
    for p in paths:
        p.unlink()
