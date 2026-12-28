"""Inputs for a DC power-flow map of Hungary (branch jao-hungary-grid).

PART=grid     lines, substations, plants (OpenStreetMap), towns (GeoNames)
PART=recent   last 16 days of ENTSO-E load, generation (by type and by unit) and border flows
No JAO data here: JAO's terms of use (section A, clause 4) forbid automated collection and making the
content available to third parties without written authorisation, and this repository is public.
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

OUT = Path("out")
OUT.mkdir(exist_ok=True)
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


def step(name, fn):
    try:
        print("==", name, flush=True)
        fn()
    except Exception as exc:  # noqa: BLE001
        print("FAILED", name, type(exc).__name__, str(exc)[:300], flush=True)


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


if __name__ == "__main__":
    if os.environ["PART"] == "grid":
        step("osm", osm)
        step("towns", towns)
    else:
        step("recent", recent)
    print(json.dumps({str(p): p.stat().st_size for p in OUT.rglob("*") if p.is_file()}, indent=1))
