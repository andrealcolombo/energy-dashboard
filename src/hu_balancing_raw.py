"""Hungarian balancing data read straight from ENTSO-E's XML, keeping currency and every series.

Why not entsoe-py: for Hungary it drops the currency (MAVIR publishes HUF until autumn 2026, EUR after),
merges the generation and load series of contracted reserves, and misses periods published in the
compressed curve type A03 (a value holds until the next position). Checked on 11 Dec 2026.

Documents (ENTSO-E API document types, Regulation 543/2013 article):
  A85 imbalance prices [17.1.G], A86 imbalance volumes [17.1.H],
  A84 prices of activated balancing energy [17.1.F],
  A81 contracted reserves: volumes [17.1.B] and procurement prices [17.1.C] in the same document.
"""

from __future__ import annotations

import io
import time
import zipfile
import xml.etree.ElementTree as ET

import pandas as pd

AREA = "10YHU-MAVIR----U"
# MAVIR's balancing prices are in HUF until 30 Sep 2026 and in EUR from 1 Oct 2026 00:00 Budapest time
# (the day Hungary joined PICASSO and MARI). ENTSO-E's currency label is not reliable: an extract that spans
# the change is labelled HUF throughout (checked 11 Dec 2026: values from 1 Oct are ~200, i.e. EUR/MWh,
# while a one-day request for 16 Nov 2026 says EUR). So the currency is set from the date and the
# published label is kept in `currency_label_entsoe`.
EUR_FROM = pd.Timestamp("2026-09-30T22:00:00Z")


def set_currency(df: pd.DataFrame, tcol: str, label_col: str = "currency") -> pd.DataFrame:
    t = pd.to_datetime(df[tcol], utc=True)
    df = df.copy()
    df["currency_label_entsoe"] = df[label_col] if label_col in df.columns else None
    df["currency"] = (t >= EUR_FROM).map({True: "EUR", False: "HUF"})
    bad = (df["currency_label_entsoe"].notna() & (df["currency_label_entsoe"] != df["currency"])).sum()
    print(f"  currency set from date; ENTSO-E label differs on {bad} of {len(df)} rows", flush=True)
    return df
PRODUCT = {"A52": "FCR", "A51": "aFRR", "A47": "mFRR", "A46": "RR"}
BUSINESS = {"A95": "FCR", "A96": "aFRR", "A97": "mFRR", "A98": "RR"}
DIRECTION = {"A01": "up", "A02": "down", "A03": "symmetric"}
AGREEMENT = {"A01": "daily", "A02": "weekly", "A03": "monthly", "A04": "yearly", "A06": "long term", "A13": "hourly"}
PSR = {"A03": "generation", "A04": "load", "A05": "generation and load"}
CATEGORY = {"A04": "long", "A05": "short", "A06": "-"}
STEP = {"PT15M": "15min", "PT30M": "30min", "PT60M": "1h", "P1D": "1D", "P7D": "7D", "P1M": "MS", "P1Y": "YS"}


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _child(el, name):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _text(el, name):
    c = _child(el, name)
    return None if c is None else (c.text or "").strip()


def documents(content: bytes) -> list[bytes]:
    if content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            return [z.read(n) for n in z.namelist() if n.lower().endswith(".xml")]
    return [content]


def intervals(xml: bytes) -> list[dict]:
    """One row per point, with its validity interval [start, end) in UTC and the series attributes."""
    root = ET.fromstring(xml)
    rows = []
    for ts in root:
        if _local(ts.tag) != "TimeSeries":
            continue
        attrs = {_local(c.tag): (c.text or "").strip() for c in ts if _local(c.tag) not in ("Period",) and len(c) == 0}
        curve = attrs.get("curveType", "A01")
        for per in ts:
            if _local(per.tag) != "Period":
                continue
            ti = _child(per, "timeInterval")
            p_start = pd.Timestamp(_text(ti, "start"))
            p_end = pd.Timestamp(_text(ti, "end"))
            res = _text(per, "resolution")
            step = pd.tseries.frequencies.to_offset(STEP[res])
            pts = []
            for pt in per:
                if _local(pt.tag) != "Point":
                    continue
                vals = {}
                for c in pt:
                    n = _local(c.tag)
                    if n == "Financial_Price":
                        vals[f"financial_price_{_text(c, 'priceDescriptor.type')}"] = _text(c, "amount")
                    elif len(c) == 0:
                        vals[n] = (c.text or "").strip()
                pts.append((int(vals.pop("position")), vals))
            pts.sort(key=lambda x: x[0])
            for i, (pos, vals) in enumerate(pts):
                start = p_start + (pos - 1) * step
                if curve == "A03":
                    end = p_start + (pts[i + 1][0] - 1) * step if i + 1 < len(pts) else p_end
                else:
                    end = start + step
                rows.append({**attrs, **vals, "start": start, "end": min(end, p_end), "resolution": res})
    return rows


def request_all(c, params: dict, start: pd.Timestamp, end: pd.Timestamp, paged: bool, log: list, label: str,
                monthly: bool = False) -> list[dict]:
    """All points for [start, end): yearly requests (monthly when asked), with offset paging when asked;
    a failed year is retried month by month. Contracted reserves use monthly requests: a yearly request
    lost aFRR and mFRR daily contracts from mid-Sep to Dec 2025 (found 12 Dec 2026)."""
    out = []

    def one(a, b):
        """Points for [a, b). With paging, ask again with offset +100 while the answer is a full page
        (100 or more documents or time series) and brings points not seen before."""
        rows, seen = [], set()
        for off in (range(0, 2000, 100) if paged else [None]):
            p = dict(params)
            if off is not None:
                p["offset"] = off
            try:
                r = c._base_request(params=p, start=a, end=b)
            except Exception as exc:  # noqa: BLE001
                if type(exc).__name__ == "NoMatchingDataError":
                    break
                raise
            docs = documents(r.content)
            n_series = sum(d.count(b"<TimeSeries>") for d in docs)
            new = []
            for d in docs:
                for x in intervals(d):
                    key = tuple(sorted((k, str(v)) for k, v in x.items()))
                    if key not in seen:
                        seen.add(key)
                        new.append(x)
            rows += new
            if off is None or max(len(docs), n_series) < 100 or not new:
                break
        return rows

    cur = start
    while cur < end:
        nxt = min(end, (cur + pd.offsets.MonthBegin(1)).normalize() if monthly else pd.Timestamp(year=cur.year + 1, month=1, day=1, tz="UTC"))
        t0 = time.time()
        try:
            rows = one(cur, nxt)
            out += rows
            log.append({"series": label, "from": cur, "to": nxt, "status": "ok" if rows else "NoMatchingDataError", "points": len(rows)})
            print(f"  {label} {cur:%Y-%m-%d}..{nxt:%Y-%m-%d}: {len(rows)} points ({time.time() - t0:.0f}s)", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  {label} {cur:%Y}: {type(exc).__name__} {str(exc)[:150]}; retrying month by month", flush=True)
            m = cur
            while m < nxt:
                m2 = min(nxt, m + pd.offsets.MonthBegin(1))
                try:
                    rows = one(m, m2)
                    out += rows
                    log.append({"series": label, "from": m, "to": m2, "status": "ok" if rows else "NoMatchingDataError", "points": len(rows)})
                except Exception as exc2:  # noqa: BLE001
                    log.append({"series": label, "from": m, "to": m2, "status": type(exc2).__name__, "points": 0})
                    print(f"  {label} {m:%Y-%m}: {type(exc2).__name__} {str(exc2)[:150]}", flush=True)
                m = m2
        cur = nxt
    return out


def to_grid(rows: list[dict], freq: str = "15min") -> pd.DataFrame:
    """Expand intervals to a regular grid (one row per step and series)."""
    recs = []
    for r in rows:
        for t in pd.date_range(r["start"], r["end"], freq=freq, inclusive="left"):
            recs.append({**r, "utc": t})
    df = pd.DataFrame(recs)
    return df.drop(columns=["start", "end"]) if len(df) else df


def utc_str(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def num(s):
    return pd.to_numeric(s, errors="coerce")


# ---------------------------------------------------------------- outputs

def imbalance(c, start, log) -> pd.DataFrame:
    prices = request_all(c, {"documentType": "A85", "controlArea_Domain": AREA}, start, pd.Timestamp.now(tz="UTC").floor("h"), False, log, "imbalance prices A85")
    vols = request_all(c, {"documentType": "A86", "controlArea_Domain": AREA}, start, pd.Timestamp.now(tz="UTC").floor("h"), False, log, "imbalance volumes A86")
    p = to_grid(prices)
    p["side"] = p.get("imbalance_Price.category", pd.Series(dtype=str)).map(CATEGORY).fillna("-")
    p["price"] = num(p["imbalance_Price.amount"])
    wide = p.pivot_table(index="utc", columns="side", values="price", aggfunc="last")
    wide.columns = [f"imbalance_price_{x}" for x in wide.columns]
    cur = p.groupby("utc")["currency_Unit.name"].agg(lambda x: "/".join(sorted(set(x.dropna()))))
    fin = [k for k in p.columns if k.startswith("financial_price_")]
    out = wide.join(cur.rename("currency"))
    for k in fin:
        out[k] = num(p.groupby("utc")[k].last())
    if vols:
        v = to_grid(vols)
        v["q"] = num(v["quantity"])
        out["imbalance_volume"] = v.groupby("utc")["q"].sum(min_count=1)
        if "flowDirection.direction" in v.columns:  # as published: A01 up, A02 down
            out["imbalance_volume_direction"] = v.groupby("utc")["flowDirection.direction"].last().map(DIRECTION)
        out["imbalance_volume_unit"] = v.groupby("utc")["quantity_Measure_Unit.name"].last()
    out = out.sort_index()
    out = set_currency(out.reset_index(), "utc").set_index("utc")
    out.index = utc_str(out.index.to_series())
    return out


def activated(c, start, log) -> pd.DataFrame:
    # A16 realised; A60 mFRR scheduled activation and A61 mFRR direct activation (MARI, from 1 Oct 2026 in HU);
    # A67 central selection aFRR, A68 local selection aFRR [codes from the ENTSO-E code list; A67 to be confirmed]
    rows = []
    for pt in ("A16", "A60", "A61", "A67", "A68"):
        rows += [dict(r, process=pt) for r in request_all(
            c, {"documentType": "A84", "controlArea_Domain": AREA, "processType": pt}, start,
            pd.Timestamp.now(tz="UTC").floor("h"), False, log, f"activated balancing energy prices A84 {pt}")]
    g = to_grid(rows)
    out = pd.DataFrame({
        "utc": utc_str(g["utc"]),
        "process_type": g["process"],
        "product": g["businessType"].map(BUSINESS).fillna(g["businessType"]),
        "direction": g["flowDirection.direction"].map(DIRECTION).fillna(g.get("flowDirection.direction")),
        "standard_product": g.get("standard_MarketProduct.marketProductType", pd.Series(index=g.index, dtype=object)),
        "price": num(g["activation_Price.amount"]),
        "currency": g["currency_Unit.name"],
        "price_unit": "currency/" + g["price_Measure_Unit.name"].str.replace("MWH", "MWh"),
    })
    out = set_currency(out, "utc")
    return out.drop_duplicates().sort_values(["utc", "product", "direction", "process_type"])


def reserves(c, process: str, start, log, agreements=("A01", "A03", "A13")) -> pd.DataFrame:
    """Contracted reserves [17.1.B and C]: one A81 document holds volumes and, where published,
    the procurement price (as entsoe-py also reads it). Weekly (A02) and yearly (A04) contracts:
    no HU data in the probe of 11 Dec 2026."""
    rows = []
    end = pd.Timestamp.now(tz="UTC").floor("h")
    for agr in agreements:
        params = {"documentType": "A81", "businessType": "B95", "controlArea_Domain": AREA,
                  "processType": process, "type_MarketAgreement.Type": agr}
        rows += [dict(r, doc="A81") for r in request_all(c, params, start, end, True, log,
                                                        f"contracted {PRODUCT[process]} {AGREEMENT[agr]} A81", monthly=True)]
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    get = lambda k: df[k] if k in df.columns else pd.Series(index=df.index, dtype=object)  # noqa: E731
    out = pd.DataFrame({
        "utc_start": utc_str(df["start"]), "utc_end": utc_str(df["end"]),
        "product": PRODUCT[process],
        "market": get("type_MarketAgreement.type").map(AGREEMENT).fillna(get("type_MarketAgreement.type")),
        "direction": get("flowDirection.direction").map(DIRECTION).fillna(get("flowDirection.direction")),
        "source_type": get("mktPSRType.psrType").map(PSR).fillna(get("mktPSRType.psrType")),
        "standard_product": get("standard_MarketProduct.marketProductType"),
        "volume_mw": num(get("quantity")),
        "price": num(get("procurement_Price.amount")),
        "currency": get("currency_Unit.name"),
        "price_unit_published": get("price_Measure_Unit.name"),
    })
    out = set_currency(out, "utc_start")
    return out.drop_duplicates().sort_values(["utc_start", "market", "direction", "source_type"])


def sanity(df: pd.DataFrame, cols) -> None:
    for k in cols:
        if k in df.columns:
            print(f"  {k}: {df[k].describe().round(2).to_dict()}", flush=True)
    if "currency" in df.columns:
        print("  currency by year:", df.groupby(pd.to_datetime(df.iloc[:, 0], utc=True).dt.year)["currency"].value_counts().to_dict(), flush=True)


def first_switch(df: pd.DataFrame, tcol: str) -> None:
    if "currency" not in df.columns:
        return
    d = df[[tcol, "currency"]].dropna().sort_values(tcol)
    ch = d[d["currency"] != d["currency"].shift()]
    print("  currency changes:", ch.head(10).to_dict("records"), flush=True)

