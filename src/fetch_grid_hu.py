"""Inputs for a DC power-flow map of Hungary and the JAO Core constraint history (branch jao-hungary-grid).

PART=grid     static grid model (JAO), lines/substations/plants (OpenStreetMap), towns (GeoNames)
PART=recent   last days of ENTSO-E load, generation (type and unit), flows; JAO domain for a few MTUs
PART=history  JAO active flow-based constraints and price spreads, YEAR=2023...
Output goes to out/ and is kept as a workflow artifact: nothing is committed.
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

OUT = Path("out")
OUT.mkdir(exist_ok=True)
JAO = "https://publicationtool.jao.eu/core/api/data/"
UA = {"User-Agent": "energy-dashboard (github.com/andrealcolombo/energy-dashboard)"}
NEIGHBOURS = ["AT", "SK", "RO", "HR", "RS", "UA", "SI"]


def get(url, params=None, tries=5, **kw):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=240, **kw)
            if r.status_code == 200:
                return r
            print("HTTP", r.status_code, r.url[:160], r.text[:150].replace("\n", " "), flush=True)
        except requests.RequestException as exc:
            print(type(exc).__name__, str(exc)[:150], flush=True)
        time.sleep(8 * (i + 1))
    raise RuntimeError(f"failed: {url}")


def jao(name, start, end, **extra):
    p = {"FromUtc": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "ToUtc": end.strftime("%Y-%m-%dT%H:%M:%S.000Z"), **extra}
    return get(JAO + name, p).json()


def step(name, fn):
    try:
        print("==", name, flush=True)
        fn()
    except Exception as exc:  # noqa: BLE001
        print("FAILED", name, type(exc).__name__, str(exc)[:300], flush=True)


def sgm():
    page = get("https://www.jao.eu/static-grid-model").text
    links = re.findall(r'href="([^"]+static-grid-model[^"]*\.zip)"', page)
    print(links[:3])
    url = links[0] if links[0].startswith("http") else "https://www.jao.eu" + links[0]
    zipfile.ZipFile(io.BytesIO(get(url).content)).extractall(OUT / "sgm")


def osm():
    q = """[out:json][timeout:600];area["ISO3166-1"="HU"][admin_level=2]->.a;
(way(area.a)[power~"^(line|cable)$"][voltage~"(220000|400000|750000)"];
 way(area.a)[power=substation][voltage~"(220000|400000|750000)"];
 relation(area.a)[power=substation][voltage~"(220000|400000|750000)"];
 way(area.a)[power=plant]["plant:output:electricity"];
 relation(area.a)[power=plant]["plant:output:electricity"];);out tags geom;"""
    for host in ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"]:
        try:
            r = requests.post(host, data={"data": q}, headers=UA, timeout=700)
            print(host, r.status_code, len(r.content))
            if r.ok and r.json().get("elements"):
                (OUT / "osm_hu.json").write_bytes(r.content)
                return
        except Exception as exc:  # noqa: BLE001
            print(host, type(exc).__name__, str(exc)[:150])


def towns():
    z = zipfile.ZipFile(io.BytesIO(get("https://download.geonames.org/export/dump/HU.zip").content))
    d = pd.read_csv(z.open("HU.txt"), sep="\t", header=None, usecols=[1, 4, 5, 6, 7, 14], low_memory=False)
    d.columns = ["name", "lat", "lon", "cls", "code", "pop"]
    d[(d.cls == "P") & (d["pop"] > 0)].to_csv(OUT / "towns_hu.csv", index=False)


def recent():
    from entsoe import EntsoePandasClient

    c = EntsoePandasClient(api_key=os.environ["ENTSOE_API_KEY"], timeout=180, retry_count=3, retry_delay=20)
    e = pd.Timestamp.now(tz="UTC").floor("h")
    s = e.normalize() - pd.Timedelta(days=16)

    def save(name, fn):
        def run():
            x = fn()
            x = x.to_frame(name) if isinstance(x, pd.Series) else x
            x.columns = ["|".join(map(str, k)) if isinstance(k, tuple) else str(k) for k in x.columns]
            x.tz_convert("UTC").to_csv(OUT / f"{name}.csv")
            print(name, x.shape, x.index.min(), x.index.max())
        step(name, run)

    save("load", lambda: c.query_load("HU", start=s, end=e))
    save("gen_type", lambda: c.query_generation("HU", start=s, end=e))
    save("gen_unit", lambda: c.query_generation_per_plant("HU", start=s, end=e))
    for n in NEIGHBOURS:
        save(f"flow_HU_{n}", lambda: c.query_crossborder_flows("HU", n, start=s, end=e))
        save(f"flow_{n}_HU", lambda: c.query_crossborder_flows(n, "HU", start=s, end=e))


def domain():
    """All constraints monitored by MAVIR (Fref, Fmax, PTDFs) at some MTUs, to check the model."""
    out = []
    today = pd.Timestamp.now(tz="UTC").normalize()
    for back in (1, 3, 6, 9):
        for h in (2, 11, 17):
            t = today - pd.Timedelta(days=back) + pd.Timedelta(hours=h)
            for skip in range(0, 60000, 5000):
                d = jao("initialComputation", t, t + pd.Timedelta(minutes=15), Skip=skip, Take=5000)
                x = pd.DataFrame(d["data"])
                if x.empty:
                    break
                if back == 1 and h == 2 and skip == 0:
                    print(x.columns.tolist(), x.tso.unique())
                out.append(x[x.tso.astype(str).str.lower().str.contains("mavir")])
                if skip + 5000 >= d["totalRowsWithFilter"]:
                    break
            print(t, sum(map(len, out)), flush=True)
    pd.concat(out).to_csv(OUT / "domain_mavir.csv.gz", index=False)


def d2cf():
    today = pd.Timestamp.now(tz="UTC").normalize()
    d = jao("d2CF", today - pd.Timedelta(days=9), today)
    pd.DataFrame(d["data"]).to_csv(OUT / "d2cf.csv", index=False)


def history():
    y = int(os.environ["YEAR"])
    a = pd.Timestamp(f"{y}-01-01", tz="UTC") - pd.Timedelta(hours=1)
    end = min(pd.Timestamp(f"{y + 1}-01-01", tz="UTC") - pd.Timedelta(hours=1), pd.Timestamp.now(tz="UTC").normalize() + pd.Timedelta(hours=23))
    for name in ("activeFbConstraints", "priceSpread"):
        parts, t, missing = [], a, []
        while t < end:
            u = min(end, t + pd.Timedelta(days=1))
            try:
                d = jao(name, t, u)
                x = pd.DataFrame(d["data"])
                if x.empty:
                    missing.append(str(t))
                parts.append(x)
            except RuntimeError as exc:
                missing.append(f"{t} {exc}")
            t = u
            time.sleep(0.25)
        x = pd.concat(parts).drop_duplicates()
        x.to_csv(OUT / f"{name}_{y}.csv.gz", index=False)
        print(name, y, x.shape, "days without data:", missing, flush=True)


if __name__ == "__main__":
    part = os.environ["PART"]
    if part == "grid":
        for n, f in (("sgm", sgm), ("osm", osm), ("towns", towns)):
            step(n, f)
    elif part == "recent":
        for n, f in (("recent", recent), ("d2cf", d2cf), ("domain", domain)):
            step(n, f)
    else:
        history()
    print(json.dumps({str(p): p.stat().st_size for p in OUT.rglob("*") if p.is_file()}, indent=1))
