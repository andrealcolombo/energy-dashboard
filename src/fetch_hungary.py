"""Hungary data set for a separate analysis (not shown in the dashboard).

Output: data/hungary/*.csv, all timestamps in UTC (column `utc`, start of the hour).
Source: ENTSO-E Transparency Platform (entsoe-py). See data/hungary/README.md.

Modes (env MODE):
  probe   test every query for a few recent days and for January 2023, print what works
  (empty) download PART (env) from START to now and write the CSV for that part
Parts: system, prices, capacity, balancing.
"""

from __future__ import annotations

import inspect
import os
import sys
import time
import traceback
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from fetch_entsoe import with_retry  # noqa: E402

START = pd.Timestamp("2023-01-01", tz="UTC")
CAPACITY_START = 2021
OUT = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parent.parent / "data" / "hungary")
NEIGHBOURS = ["AT", "SK", "RO", "HR", "RS", "UA", "SI"]
PRICE_ZONES = ["HU", "AT", "SK", "RO", "HR", "RS", "SI"]
# Ukraine: the border with Hungary connects to the former Burshtyn island (UA_BEI), part of UA_IPS since 2022.
UA_CODES = ["UA", "UA_IPS", "UA_BEI"]


def client():
    from entsoe import EntsoePandasClient

    key = os.environ.get("ENTSOE_API_KEY")
    if not key:
        sys.exit("ENTSOE_API_KEY is not set")
    return EntsoePandasClient(api_key=key, timeout=180, retry_count=3, retry_delay=20)


def call(c, name, *args, **kw):
    fn = getattr(c, name)
    params = inspect.signature(fn).parameters
    kw = {k: v for k, v in kw.items() if k in params}
    return with_retry(fn, *args, **kw)


def describe(obj) -> str:
    if obj is None:
        return "None"
    if isinstance(obj, pd.Series):
        s = obj.dropna()
        return f"Series {len(s)} pts {s.index.min()}..{s.index.max()} mean={s.mean():.2f}"
    if isinstance(obj, pd.DataFrame):
        cols = [str(c) for c in obj.columns][:20]
        return f"DataFrame {obj.shape} {obj.index.min()}..{obj.index.max()} cols={cols}"
    return repr(obj)[:200]


def probe() -> None:
    import entsoe

    c = client()
    print("entsoe-py", getattr(entsoe, "__version__", "?"))
    for n, f in inspect.getmembers(c, inspect.ismethod):
        if n.startswith("query_"):
            print("METHOD", n, inspect.signature(f))
    windows = {
        "recent": (pd.Timestamp.now(tz="UTC").normalize() - pd.Timedelta(days=4), pd.Timestamp.now(tz="UTC").normalize() - pd.Timedelta(days=1)),
        "2023-01": (pd.Timestamp("2023-01-02", tz="UTC"), pd.Timestamp("2023-01-05", tz="UTC")),
    }
    tests = [("load", lambda s, e: call(c, "query_load", "HU", start=s, end=e)),
             ("generation", lambda s, e: call(c, "query_generation", "HU", start=s, end=e))]
    for z in PRICE_ZONES:
        tests.append((f"price {z}", lambda s, e, z=z: call(c, "query_day_ahead_prices", z, start=s, end=e)))
    for n in NEIGHBOURS:
        for x in (UA_CODES if n == "UA" else [n]):
            tests.append((f"flow HU>{x}", lambda s, e, x=x: call(c, "query_crossborder_flows", "HU", x, start=s, end=e)))
            tests.append((f"flow {x}>HU", lambda s, e, x=x: call(c, "query_crossborder_flows", x, "HU", start=s, end=e)))
    # balancing, 17.1 and EB GL
    for pt in ["A51", "A52", "A47", "A46"]:
        for mt in ["A01", "A02", "A03", "A04", "A13"]:
            tests.append((f"contracted_reserve_prices {pt} {mt}", lambda s, e, pt=pt, mt=mt: call(c, "query_contracted_reserve_prices", "HU", start=s, end=e, type_marketagreement_type=mt, process_type=pt, psr_type=None)))
            tests.append((f"contracted_reserve_amount {pt} {mt}", lambda s, e, pt=pt, mt=mt: call(c, "query_contracted_reserve_amount", "HU", start=s, end=e, type_marketagreement_type=mt, process_type=pt, psr_type=None)))
    for pt in ["A51", "A52", "A47", "A46"]:
        tests.append((f"procured_balancing_capacity {pt}", lambda s, e, pt=pt: call(c, "query_procured_balancing_capacity", "HU", start=s, end=e, process_type=pt)))
    for pt in ["A16", "A60", "A61", "A68"]:
        tests.append((f"activated_balancing_energy_prices {pt}", lambda s, e, pt=pt: call(c, "query_activated_balancing_energy_prices", "HU", start=s, end=e, process_type=pt)))
    for bt in ["A95", "A96", "A97", "A98"]:
        tests.append((f"activated_balancing_energy {bt}", lambda s, e, bt=bt: call(c, "query_activated_balancing_energy", "HU", start=s, end=e, business_type=bt)))
    tests += [
        ("imbalance_prices", lambda s, e: call(c, "query_imbalance_prices", "HU", start=s, end=e)),
        ("imbalance_volumes", lambda s, e: call(c, "query_imbalance_volumes", "HU", start=s, end=e)),
        ("installed_capacity", lambda s, e: call(c, "query_installed_generation_capacity", "HU", start=pd.Timestamp(f"{s.year}-01-01", tz="UTC"), end=pd.Timestamp(f"{s.year}-12-31", tz="UTC"))),
    ]
    for wname, (s, e) in windows.items():
        print(f"===== window {wname}: {s} .. {e}", flush=True)
        for name, fn in tests:
            t0 = time.time()
            try:
                print(f"PROBE {wname} | {name} | ok | {describe(fn(s, e))} ({time.time() - t0:.0f}s)", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"PROBE {wname} | {name} | {type(exc).__name__}: {str(exc)[:150]}", flush=True)
    # intraday auction prices (IDA): raw A44 request with contract type A07 (intraday)
    s, e = windows["recent"]
    for ct in ["A07", "A01"]:
        try:
            from entsoe.mappings import lookup_area

            area = lookup_area("HU")
            text = c._base_request(params={"documentType": "A44", "in_Domain": area.code, "out_Domain": area.code,
                                            "contract_MarketAgreement.type": ct}, start=s, end=e).text
            print(f"PROBE raw A44 contract {ct}: {len(text)} chars; head: {text[:600]!r}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"PROBE raw A44 contract {ct}: {type(exc).__name__}: {str(exc)[:200]}", flush=True)


def main() -> None:
    if os.environ.get("MODE") == "probe":
        probe()
        return
    sys.exit("full download not written yet")


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
