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


# ---------------------------------------------------------------- download

def years(start: pd.Timestamp):
    """(start, end) pairs, one calendar year at a time up to now: a failure loses one year only."""
    now = pd.Timestamp.now(tz="UTC").floor("h")
    cur = start
    while cur < now:
        nxt = min(now, pd.Timestamp(year=cur.year + 1, month=1, day=1, tz="UTC"))
        yield cur, nxt
        cur = nxt


def quarters(s: pd.Timestamp, e: pd.Timestamp):
    cur = s
    while cur < e:
        nxt = min(e, (cur + pd.offsets.QuarterBegin(startingMonth=1)).normalize())
        if nxt <= cur:
            nxt = e
        yield cur, nxt
        cur = nxt


LOG: list[dict] = []  # one row per query and period: what worked, for the notes


def fetch(label: str, fn, start: pd.Timestamp, dedup: bool = True):
    """Run fn(s, e) year by year (falling back to quarters if a year fails). Concatenate, UTC index."""
    parts = []
    for s, e in years(start):
        chunks = [(s, e)]
        for attempt in range(2):
            ok, err = [], None
            for a, b in chunks:
                t0 = time.time()
                try:
                    r = fn(a, b)
                    if r is not None and len(r):
                        r = r.copy()
                        r.index = r.index.tz_convert("UTC")
                        r = r[(r.index >= a) & (r.index < b)]
                        ok.append(r)
                    LOG.append({"series": label, "from": a, "to": b, "status": "ok", "points": 0 if r is None else len(r)})
                    print(f"  {label} {a:%Y-%m-%d}..{b:%Y-%m-%d}: ok {0 if r is None else len(r)} ({time.time() - t0:.0f}s)", flush=True)
                except Exception as exc:  # noqa: BLE001
                    name = type(exc).__name__
                    print(f"  {label} {a:%Y-%m-%d}..{b:%Y-%m-%d}: {name} {str(exc)[:120]} ({time.time() - t0:.0f}s)", flush=True)
                    if name != "NoMatchingDataError":
                        err = exc
                    LOG.append({"series": label, "from": a, "to": b, "status": name, "points": 0})
            if err is None or attempt == 1:
                parts += ok
                break
            chunks = list(quarters(s, e))  # retry the year quarter by quarter
            LOG[:] = [x for x in LOG if not (x["series"] == label and x["from"] >= s and x["to"] <= e)]
    if not parts:
        return None
    out = pd.concat(parts)
    if dedup:
        out = out[~out.index.duplicated(keep="last")]
    return out.sort_index()


def hourly(obj):
    """Hourly mean in UTC (15-minute values averaged; an hour with no value stays empty)."""
    if obj is None:
        return None
    return obj.resample("1h").mean()


def frame_index(start: pd.Timestamp) -> pd.DatetimeIndex:
    end = pd.Timestamp.now(tz="UTC").floor("h")
    return pd.date_range(start, end, freq="1h", inclusive="left", name="utc")


def gen_columns(df: pd.DataFrame) -> pd.DataFrame:
    names = []
    for col in df.columns:
        if isinstance(col, tuple):
            kind, what = col[0], col[1]
            name = f"gen_{kind}" if what == "Actual Aggregated" else f"cons_{kind}"
        else:
            name = f"gen_{col}"
        names.append(slug(name) + "_mw")
    out = df.copy()
    out.columns = names
    return out


def slug(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


def write(df: pd.DataFrame, name: str, index_label="utc") -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if isinstance(df.index, pd.DatetimeIndex):
        df = df.copy()
        df.index = df.index.strftime("%Y-%m-%dT%H:%M:%SZ")
    df.round(3).to_csv(OUT / name, index_label=index_label)
    print(f"WROTE {name} {df.shape}", flush=True)


def part_system(c, core: bool = True, neighbours=None, target: str = "hu_hourly.csv") -> None:
    idx = frame_index(START)
    cols = {}
    load = None if not core else fetch("load", lambda s, e: call(c, "query_load", "HU", start=s, end=e), START)
    if load is not None:
        cols["load_mw"] = hourly(load.iloc[:, 0])
    gen = None if not core else fetch("generation", lambda s, e: call(c, "query_generation", "HU", start=s, end=e), START)
    if gen is not None:
        g = gen_columns(gen)
        g = g.T.groupby(level=0).sum(min_count=1).T  # a type split over two columns after renaming
        for k in g.columns:
            cols[k] = hourly(g[k])
    price = None if not core else fetch("price HU", lambda s, e: call(c, "query_day_ahead_prices", "HU", start=s, end=e), START)
    if price is not None:
        cols["price_da_eur_mwh"] = hourly(price)
    for n in (NEIGHBOURS if neighbours is None else neighbours):
        for a, b in (("HU", n), (n, "HU")):
            s_ = fetch(f"flow {a}>{b}", lambda s, e, a=a, b=b: call(c, "query_crossborder_flows", a, b, start=s, end=e), START)
            if s_ is not None:
                cols[f"flow_{a}_{b}_mw"] = hourly(s_)
    df = pd.DataFrame(cols).reindex(idx)
    df.index.name = "utc"
    write(df, target)


def part_prices(c) -> None:
    idx = frame_index(START)
    cols = {}
    for z in PRICE_ZONES:
        p = fetch(f"price {z}", lambda s, e, z=z: call(c, "query_day_ahead_prices", z, start=s, end=e), START)
        if p is not None:
            cols[f"{z}_eur_mwh"] = hourly(p)
    df = pd.DataFrame(cols).reindex(idx)
    write(df, "da_prices_hu_neighbours_hourly.csv")


def part_capacity(c) -> None:
    rows = []
    now = pd.Timestamp.now(tz="UTC")
    for y in range(CAPACITY_START, now.year + 2):  # next year too: published in December
        s, e = pd.Timestamp(f"{y}-01-01", tz="UTC"), pd.Timestamp(f"{y}-12-31", tz="UTC")
        try:
            df = call(c, "query_installed_generation_capacity", "HU", start=s, end=e)
            for t, v in df.iloc[0].items():
                rows.append({"year": y, "production_type": t, "mw": v})
            LOG.append({"series": "installed capacity", "from": s, "to": e, "status": "ok", "points": len(df.columns)})
            print(f"  capacity {y}: ok {len(df.columns)} types", flush=True)
        except Exception as exc:  # noqa: BLE001
            LOG.append({"series": "installed capacity", "from": s, "to": e, "status": type(exc).__name__, "points": 0})
            print(f"  capacity {y}: {type(exc).__name__}", flush=True)
    if rows:
        df = pd.DataFrame(rows).pivot(index="year", columns="production_type", values="mw")
        df.columns = [slug(x) + "_mw" for x in df.columns]
        df["total_mw"] = df.sum(axis=1, min_count=1)
        write(df, "hu_installed_capacity_annual.csv", index_label="year")


def part_bal(kind: str):
    """Balancing data from ENTSO-E's raw XML (src/hu_balancing_raw.py): currency kept on every row."""
    import hu_balancing_raw as raw

    def run(c) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        if kind == "imbalance":
            df = raw.imbalance(c, START, LOG)
            raw.sanity(df.reset_index(), ["imbalance_price_long", "imbalance_price_short", "imbalance_volume"])
            raw.first_switch(df.reset_index(), "utc")
            df.to_csv(OUT / "hu_imbalance_15min.csv", index_label="utc")
            print(f"WROTE hu_imbalance_15min.csv {df.shape}", flush=True)
        elif kind == "activated":
            df = raw.activated(c, START, LOG)
            raw.sanity(df, ["price"])
            raw.first_switch(df, "utc")
            df.to_csv(OUT / "hu_activated_balancing_energy_prices_15min.csv", index=False)
            print(f"WROTE hu_activated_balancing_energy_prices_15min.csv {df.shape}", flush=True)
        else:
            process, agr = kind.split(":")
            df = raw.reserves(c, process, START, LOG, agreements=(agr,))
            raw.sanity(df, ["volume_mw", "price"])
            raw.first_switch(df, "utc_start")
            name = f"_rows_hu_reserves_contracted__{raw.PRODUCT[process]}_{raw.AGREEMENT[agr]}.csv"
            failed = [x for x in LOG if x["status"] not in ("ok", "NoMatchingDataError")]
            if failed:  # e.g. ENTSO-E answered 403 (too many requests): keep the rows already in the repository
                sys.exit(f"{len(failed)} requests failed for {name}; not written")
            df.to_csv(OUT / name, index=False)
            print(f"WROTE {name} {df.shape}", flush=True)
    return run


def part_intraday(c) -> None:
    cols = {}
    start = pd.Timestamp("2024-01-01", tz="UTC")
    for seq in (1, 2, 3):
        s_ = fetch(f"intraday auction IDA{seq}", lambda s, e, seq=seq: call(c, "query_intraday_prices", "HU", start=s, end=e, sequence=seq), start)
        if s_ is not None:
            cols[f"ida{seq}_eur_mwh"] = s_ if isinstance(s_, pd.Series) else s_.iloc[:, 0]
    if cols:
        df = pd.DataFrame(cols).sort_index()
        write(df, "hu_intraday_auction_prices_15min.csv")
        write(hourly(df), "hu_intraday_auction_prices_hourly.csv")


EEX_ZIP = ("https://www.eex.com/fileadmin/EEX/Downloads/Markets/Environmentals/EUA_Emission_Spot_Primary_Market_Auction_Report/"
           "Archive_Reports/emission-spot-primary-market-auction-report-2012-2025-data.zip")
EEX_YEAR = "https://public.eex-group.com/eex/eua-auction-report/emission-spot-primary-market-auction-report-{y}-data.xlsx"


def eex_sheets(content: bytes, label: str) -> list[pd.DataFrame]:
    """Auction tables from one EEX xlsx: the header is the first row that has a 'Date' cell."""
    import io

    out = []
    for name, raw in pd.read_excel(io.BytesIO(content), sheet_name=None, header=None).items():
        hdr = next((i for i in range(min(len(raw), 30)) if raw.iloc[i].astype(str).str.strip().str.lower().eq("date").any()), None)
        print(f"  EEX {label} sheet {name!r}: {raw.shape}, header row {hdr}", flush=True)
        if hdr is None:
            continue
        df = raw.iloc[hdr + 1:].copy()
        df.columns = [str(x).strip() for x in raw.iloc[hdr]]
        print(f"    columns: {list(df.columns)}", flush=True)
        df = df.loc[:, [c for c in df.columns if c and c != "nan"]]
        df["date"] = pd.to_datetime(df["Date"], errors="coerce", dayfirst=True)
        df = df.dropna(subset=["date"])
        df["sheet"] = name
        out.append(df)
    return out


def part_eua(_c=None) -> None:
    """EUA primary auction results (EEX), every auction from 2023."""
    import io
    import zipfile

    import requests

    frames = []
    r = requests.get(EEX_ZIP, timeout=120)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        for n in z.namelist():
            print("  EEX zip member:", n, flush=True)
            base = n.rsplit("/", 1)[-1]
            if base.lower().endswith((".xlsx", ".xls")) and any(f"-{y}-" in base for y in range(2023, 2026)):
                frames += eex_sheets(z.read(n), n)
    for y in range(2026, pd.Timestamp.now().year + 1):
        r = requests.get(EEX_YEAR.format(y=y), timeout=120)
        print(f"  EEX {y}: HTTP {r.status_code}", flush=True)
        if r.ok:
            frames += eex_sheets(r.content, str(y))
    if not frames:
        sys.exit("no EEX auction table found")
    df = pd.concat(frames, ignore_index=True)
    df = df[df["date"] >= "2023-01-01"].sort_values("date")
    # "Time" is when EEX published the result, Frankfurt local time: converted to UTC
    df["Time"] = pd.to_datetime(df["Time"], errors="coerce").dt.tz_localize("Europe/Berlin", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC").dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    keep = {"Time": "result_published_utc", "Auction Name": "auction", "Contract": "contract", "Status": "status",
            "Auction Price €/tCO2": "price_eur_t", "Minimum Bid €/tCO2": "min_bid_eur_t", "Maximum Bid €/tCO2": "max_bid_eur_t",
            "Mean €/tCO2": "mean_bid_eur_t", "Median €/tCO2": "median_bid_eur_t", "Auction Volume tCO2": "volume_t",
            "Total Amount of Bids": "bids_t", "Cover Ratio": "cover_ratio", "Total Number of Bidders": "bidders",
            "Number of Successful Bidders": "successful_bidders", "Total Revenue €": "revenue_eur"}
    out = df[["date"] + [k for k in keep if k in df.columns]].rename(columns=keep)
    # the column naming the auctioning state or platform is "Country" until 2025, "Zone" from 2026
    out.insert(3, "country_or_zone", df.get("Country", pd.Series(index=df.index, dtype=object)).fillna(df.get("Zone", pd.Series(index=df.index, dtype=object))))
    out.insert(0, "date", out.pop("date").dt.strftime("%Y-%m-%d"))
    df = out.drop_duplicates()
    LOG.append({"series": "EUA auctions (EEX)", "from": pd.Timestamp(df["date"].min()), "to": pd.Timestamp(df["date"].max()), "status": "ok", "points": len(df)})
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "eua_auctions_eex.csv", index=False)
    print(f"WROTE eua_auctions_eex.csv {df.shape}", flush=True)


# Slices that run in parallel jobs; files named _cols_<target>__<slice>.csv are joined by
# column in the workflow's merge step (src/hungary_join.py).
SLICES = {"sys_core": lambda c: part_system(c, core=True, neighbours=[], target="_cols_hu_hourly__core.csv")}
for _n in NEIGHBOURS:
    SLICES[f"flows_{_n}"] = lambda c, n=_n: part_system(c, core=False, neighbours=[n], target=f"_cols_hu_hourly__{n}.csv")

SLICES.update({"bal_imbalance": part_bal("imbalance"), "bal_activated": part_bal("activated"),
               **{f"bal_res_{p}_{a}": part_bal(f"{pc}:{ac}") for pc, p in (("A52", "fcr"), ("A51", "afrr"), ("A47", "mfrr"))
                  for ac, a in (("A01", "daily"), ("A03", "monthly"), ("A13", "hourly"))}})

PARTS = {**SLICES, "eua": part_eua, "system": part_system, "prices": part_prices, "capacity": part_capacity,
         "intraday": part_intraday}


def probe_ida() -> None:
    """Which zones publish intraday auction (IDA) prices on ENTSO-E: HU against other zones."""
    from entsoe.mappings import lookup_area

    c = client()
    for s, e in [(pd.Timestamp("2024-07-01", tz="UTC"), pd.Timestamp("2024-07-03", tz="UTC")),
                 (pd.Timestamp.now(tz="UTC").normalize() - pd.Timedelta(days=3), pd.Timestamp.now(tz="UTC").normalize() - pd.Timedelta(days=1))]:
        for z in ["HU", "DE_LU", "AT", "NL", "SI", "HR", "RO", "SK", "PL", "IT_NORD", "ES"]:
            for seq in (1, 2, 3, None):
                try:
                    area = lookup_area(z)
                    params = {"documentType": "A44", "in_Domain": area.code, "out_Domain": area.code, "contract_MarketAgreement.type": "A07"}
                    if seq:
                        params["classificationSequence_AttributeInstanceComponent.position"] = seq
                    r = c._base_request(params=params, start=s, end=e)
                    t = r.text
                    print(f"IDA {s:%Y-%m-%d} {z} seq={seq}: {len(t)} chars, Points={t.count('<Point>')} "
                          f"resolution={t[t.find('<resolution>') + 12:t.find('</resolution>')] if '<resolution>' in t else '-'}", flush=True)
                except Exception as exc:  # noqa: BLE001
                    print(f"IDA {s:%Y-%m-%d} {z} seq={seq}: {type(exc).__name__} {str(exc)[:160]}", flush=True)


def probe_units() -> None:
    """Currency and units in ENTSO-E's raw answers for the HU balancing data, and what the
    activated-energy price documents hold in periods where the parsed series is empty."""
    import io
    import re
    import zipfile

    from entsoe import EntsoeRawClient

    raw = EntsoeRawClient(api_key=os.environ["ENTSOE_API_KEY"], timeout=180)

    def show(label, content):
        if isinstance(content, bytes) and content[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                content = "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
        t = content if isinstance(content, str) else content.decode("utf-8", "replace")
        tags = {k: sorted(set(re.findall(rf"<{k}>([^<]*)</{k}>", t)))[:8] for k in
                ["currency_Unit.name", "price_Measure_Unit.name", "quantity_Measure_Unit.name", "businessType",
                 "flowDirection.direction", "standard_MarketProduct.marketProductType", "original_MarketProduct.marketProductType",
                 "resolution", "type_MarketAgreement.type", "mktPSRType.psrType"]}
        print(f"UNITS {label}: {len(t)} chars, TimeSeries={t.count('<TimeSeries>')}, Points={t.count('<Point>')}, {tags}", flush=True)
        if "<TimeSeries>" not in t:
            print(f"UNITS {label} text: {t[:400]!r}", flush=True)

    days = {"2023-06": ("2023-06-05", "2023-06-06"), "2025-06": ("2025-06-02", "2025-06-03"),
            "2026-11": ("2026-11-16", "2026-11-17")}
    for lab, (a, b) in days.items():
        s, e = pd.Timestamp(a, tz="UTC"), pd.Timestamp(b, tz="UTC")
        tests = {
            "imbalance prices": lambda: raw.query_imbalance_prices("HU", start=s, end=e),
            "activated prices A16": lambda: raw.query_activated_balancing_energy_prices("HU", start=s, end=e, process_type="A16"),
            "activated prices (no process)": lambda: raw._base_request(params={"documentType": "A84", "controlArea_Domain": "10YHU-MAVIR----U"}, start=s, end=e).text,
            "contracted prices aFRR daily": lambda: raw.query_contracted_reserve_prices("HU", start=s, end=e, process_type="A51", type_marketagreement_type="A01"),
            "contracted amount aFRR daily": lambda: raw.query_contracted_reserve_amount("HU", start=s, end=e, process_type="A51", type_marketagreement_type="A01"),
            "day-ahead price": lambda: raw.query_day_ahead_prices("HU", start=s, end=e),
        }
        for name, fn in tests.items():
            try:
                show(f"{lab} {name}", fn())
            except Exception as exc:  # noqa: BLE001
                print(f"UNITS {lab} {name}: {type(exc).__name__} {str(exc)[:200]}", flush=True)


def probe_xml() -> None:
    """Print the start of the raw XML (header and first TimeSeries) for the HU balancing documents."""
    import io
    import re
    import zipfile

    c = client()
    area = "10YHU-MAVIR----U"
    docs = {
        "A85 imbalance prices": {"documentType": "A85", "controlArea_Domain": area},
        "A84 activated prices": {"documentType": "A84", "controlArea_Domain": area},
        "A81 contracted aFRR daily": {"documentType": "A81", "businessType": "B95", "processType": "A51",
                                      "Type_MarketAgreement.Type": "A01", "controlArea_Domain": area},
        "A81 contracted FCR daily": {"documentType": "A81", "businessType": "B95", "processType": "A52",
                                     "Type_MarketAgreement.Type": "A01", "controlArea_Domain": area},
    }
    for lab, (a, b) in {"2023-06": ("2023-06-05", "2023-06-06"), "2026-11": ("2026-11-16", "2026-11-17")}.items():
        s, e = pd.Timestamp(a, tz="UTC"), pd.Timestamp(b, tz="UTC")
        for name, params in docs.items():
            try:
                r = c._base_request(params=params, start=s, end=e)
                content = r.content
                if content[:2] == b"PK":
                    with zipfile.ZipFile(io.BytesIO(content)) as z:
                        content = z.read(z.namelist()[0])
                t = content.decode("utf-8", "replace")
                t = re.sub(r"\s+", " ", t)
                i = t.find("<TimeSeries>")
                print(f"XML {lab} {name}: header {t[:700]}", flush=True)
                print(f"XML {lab} {name}: series {t[i:i + 2500]}", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"XML {lab} {name}: {type(exc).__name__} {str(exc)[:200]}", flush=True)


def probe_currency() -> None:
    """Currency label of HU imbalance prices (A85) by month, for a long and for short requests."""
    import hu_balancing_raw as raw

    c = client()
    windows = [("2026-01-01", "2026-12-11"), ("2026-09-01", "2026-12-11"), ("2026-09-25", "2026-10-05"), ("2026-11-16", "2026-11-17")]
    for a, b in windows:
        r = c._base_request(params={"documentType": "A85", "controlArea_Domain": raw.AREA},
                            start=pd.Timestamp(a, tz="UTC"), end=pd.Timestamp(b, tz="UTC"))
        docs = raw.documents(r.content)
        rows = [x for d in docs for x in raw.intervals(d)]
        df = pd.DataFrame(rows)
        df["m"] = df["start"].dt.strftime("%Y-%m-%d") if b < "2026-10-06" else df["start"].dt.strftime("%Y-%m")
        df["v"] = pd.to_numeric(df["imbalance_Price.amount"], errors="coerce")
        print(f"CUR {a}..{b}: {len(docs)} docs, zip={r.content[:2] == b'PK'}", flush=True)
        print(df.groupby(["m", "currency_Unit.name"])["v"].median().to_string(), flush=True)


def probe_fx() -> None:
    """Print ECB EUR/HUF daily reference rates (HUF per EUR) from Jul 2025, for analysis outside the repository."""
    import requests

    r = requests.get("https://data-api.ecb.europa.eu/service/data/EXR/D.HUF.EUR.SP00.A",
                     params={"format": "csvdata", "startPeriod": "2025-07-01"}, timeout=120)
    r.raise_for_status()
    df = pd.read_csv(__import__("io").StringIO(r.text))
    for _, x in df[["TIME_PERIOD", "OBS_VALUE"]].iterrows():
        print(f"FX {x.TIME_PERIOD},{x.OBS_VALUE}", flush=True)


def main() -> None:
    if os.environ.get("MODE") == "probe_fx":
        probe_fx()
        return
    if os.environ.get("MODE") == "probe_currency":
        probe_currency()
        return
    if os.environ.get("MODE") == "probe_xml":
        probe_xml()
        return
    if os.environ.get("MODE") == "probe_units":
        probe_units()
        return
    if os.environ.get("MODE") == "probe":
        probe()
        return
    if os.environ.get("MODE") == "probe_ida":
        probe_ida()
        return
    part = os.environ.get("PART", "")
    if part not in PARTS:
        sys.exit(f"PART must be one of {list(PARTS)}")
    c = None if part == "eua" else client()
    PARTS[part](c)
    OUT.mkdir(parents=True, exist_ok=True)
    log = pd.DataFrame(LOG)
    if len(log):
        for k in ("from", "to"):
            log[k] = pd.to_datetime(log[k]).dt.strftime("%Y-%m-%dT%H:%MZ")
    log.to_csv(OUT / f"_log_{part}.csv", index=False)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
