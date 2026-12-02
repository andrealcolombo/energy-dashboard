"""Turn the raw CSVs in data/ into the compact files the dashboard app reads.

Writes to data/dashboard/:
  prices_daily.csv     last ~18 months, by area (bidding zone, country, EU27)
  prices_monthly.csv   since 2021, by area
  swing_periods.csv    price range within the day, typical day by month and season, since 2021
  mix_monthly.csv      generation by country (and EU27), month, source group: GWh and share
  load_monthly.csv     load by country (and EU27), month
  fuels_weekly.csv     consumer fuel prices with taxes, selected countries + EU (if available)

Aggregates computed here (documented in the app's sources):
  country price  = simple average of the country's bidding zones (DK, IT, SE)
  EU27 price     = average of country prices weighted by each country's monthly load
  daily low/high = the day's cheapest and dearest interval; for countries with several zones the mean of
                   the zones' lows and highs (so zone differences don't inflate the range); for the EU27 the
                   load-weighted mean of the countries' lows and highs
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
OUT = DATA / "dashboard"

GROUPS = {
    "Nuclear": "Nuclear",
    "Fossil Gas": "Gas", "Fossil Coal-derived gas": "Gas",
    "Fossil Hard coal": "Coal & lignite", "Fossil Brown coal/Lignite": "Coal & lignite",
    "Fossil Peat": "Coal & lignite", "Fossil Oil shale": "Coal & lignite",
    "Fossil Oil": "Oil",
    "Hydro Run-of-river and poundage": "Hydro", "Hydro Run-of-river and pondage": "Hydro",
    "Hydro Water Reservoir": "Hydro",
    "Hydro Pumped Storage": "Pumped storage",
    "Wind Onshore": "Wind", "Wind Offshore": "Wind",
    "Solar": "Solar",
    "Biomass": "Bio & other renewables", "Geothermal": "Bio & other renewables",
    "Other renewable": "Bio & other renewables", "Marine": "Bio & other renewables",
    "Waste": "Other", "Other": "Other",
    "Energy storage": "Battery storage",  # ENTSO-E B25, mostly batteries; reported by few countries
}
RENEWABLE = {"Hydro", "Wind", "Solar", "Bio & other renewables"}
FUEL_COUNTRIES = None  # all EU27 countries plus the EU average (EA, the euro area, is left out)


def clean_sources(g: pd.DataFrame) -> pd.DataFrame:
    """Normalise ENTSO-E production-type labels.

    For some countries and years entsoe-py returns (type, "Actual Aggregated" |
    "Actual Consumption") pairs, which end up as text like "('Solar', 'Actual Aggregated')".
    Keep generation only: consumption (pumping, storage charging) is not generation.
    """
    pat = g["source"].str.extract(r"^\('(?P<name>.+)', '(?P<kind>[^']+)'\)$")
    is_pair = pat["name"].notna()
    g = g[~(is_pair & (pat["kind"] != "Actual Aggregated"))].copy()
    g.loc[is_pair, "source"] = pat.loc[g.index[is_pair[g.index]], "name"]
    keys = [c for c in g.columns if c != "gwh"]
    return g.groupby(keys, as_index=False)["gwh"].sum()


def prices(load: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    p = pd.read_csv(DATA / "prices_daily.csv")
    p = p[p["hours_covered"] >= 20]  # drop incomplete days (e.g. tomorrow before publication)
    zones = p.rename(columns={"zone": "area"})
    zones["level"] = "zone"

    split = p.groupby("country")["zone"].transform("nunique") > 1
    ctry = (p.groupby(["country", "date"], as_index=False)
              .agg(avg_eur_mwh=("avg_eur_mwh", "mean"), min_eur_mwh=("min_eur_mwh", "mean"),
                   max_eur_mwh=("max_eur_mwh", "mean"), negative_hours=("negative_hours", "mean")))
    ctry_all = ctry.rename(columns={"country": "area"})
    ctry_all["level"] = "country"
    ctry_all["country"] = ctry_all["area"]

    # EU27: load-weighted average of country prices
    ctry["month"] = ctry["date"].str[:7]
    w = load[["country", "month", "gwh"]]
    eu = ctry.merge(w, on=["country", "month"], how="inner")
    eu = (eu.assign(wp=eu["avg_eur_mwh"] * eu["gwh"], wl=eu["min_eur_mwh"] * eu["gwh"], wh=eu["max_eur_mwh"] * eu["gwh"])
            .groupby("date").agg(wp=("wp", "sum"), wl=("wl", "sum"), wh=("wh", "sum"), w=("gwh", "sum"), n=("country", "nunique"))
            .reset_index())
    eu = eu[eu["n"] >= 20]
    eu = pd.DataFrame({"area": "EU27", "country": "EU27", "level": "EU", "date": eu["date"],
                       "avg_eur_mwh": (eu["wp"] / eu["w"]).round(2),
                       "min_eur_mwh": (eu["wl"] / eu["w"]).round(2), "max_eur_mwh": (eu["wh"] / eu["w"]).round(2)})

    # countries with one zone appear once, as "paese"
    zones = zones[zones["country"].isin(set(p.loc[split, "country"]))]
    daily = pd.concat([eu, ctry_all, zones], ignore_index=True)
    daily = daily[["date", "area", "country", "level", "avg_eur_mwh", "min_eur_mwh", "max_eur_mwh", "negative_hours"]]
    daily["avg_eur_mwh"] = daily["avg_eur_mwh"].round(2)
    daily["negative_hours"] = daily["negative_hours"].round(2)
    daily["min_eur_mwh"] = daily["min_eur_mwh"].round(2)
    daily["max_eur_mwh"] = daily["max_eur_mwh"].round(2)

    daily["month"] = daily["date"].str[:7]
    monthly = (daily.groupby(["month", "area", "country", "level"], as_index=False)
                    .agg(avg_eur_mwh=("avg_eur_mwh", "mean"), negative_hours=("negative_hours", "sum"),
                         days=("date", "nunique")))
    monthly["avg_eur_mwh"] = monthly["avg_eur_mwh"].round(2)
    monthly["negative_hours"] = monthly["negative_hours"].round(1)

    last = pd.Timestamp(daily["date"].max())
    recent = daily[daily["date"] >= (last - pd.DateOffset(months=18)).strftime("%Y-%m-%d")]
    return recent.drop(columns="month"), monthly, swing_periods(daily[daily["level"] != "zone"])


SEASON = {12: "Winter", 1: "Winter", 2: "Winter", 3: "Spring", 4: "Spring", 5: "Spring",
          6: "Summer", 7: "Summer", 8: "Summer", 9: "Autumn", 10: "Autumn", 11: "Autumn"}


def swing_periods(daily: pd.DataFrame) -> pd.DataFrame:
    """Typical day by month and by season: median of the days' low and high, mean of their average.

    Also low and high as % of each day's average (days with an average under 20 EUR/MWh are left out
    of the % columns, where the ratio says little). Winter = December to February; December counts
    with the following winter. The running month and season are included up to the last day.
    """
    d = daily.copy()
    d["m"] = d["date"].str[5:7].astype(int)
    d["y"] = d["date"].str[:4].astype(int)
    ok = d["avg_eur_mwh"] > 20
    d["low_pct"] = (100 * d["min_eur_mwh"] / d["avg_eur_mwh"]).where(ok)
    d["high_pct"] = (100 * d["max_eur_mwh"] / d["avg_eur_mwh"]).where(ok)
    d["season"] = d["m"].map(SEASON)
    d["season_year"] = d["y"] + (d["m"] == 12).astype(int)
    agg = dict(low=("min_eur_mwh", "median"), high=("max_eur_mwh", "median"), avg=("avg_eur_mwh", "mean"),
               low_pct=("low_pct", "median"), high_pct=("high_pct", "median"), days=("date", "nunique"))
    mo = d.groupby(["area", "y", "m"], as_index=False).agg(**agg)
    mo["grain"] = "month"
    mo["period"] = mo["y"].astype(str) + "-" + mo["m"].astype(str).str.zfill(2)
    mo["season"] = mo["m"].map(SEASON)
    se = d.groupby(["area", "season_year", "season"], as_index=False).agg(**agg).rename(columns={"season_year": "y"})
    se = se[se["y"] <= d["y"].max()]  # December of the last year starts next winter: keep it until it has days
    se["grain"] = "season"
    order = {"Winter": 1, "Spring": 2, "Summer": 3, "Autumn": 4}
    se["period"] = se["y"].astype(str) + "-" + se["season"].map(order).astype(str) + "-" + se["season"]
    out = pd.concat([mo, se], ignore_index=True)
    out = out.rename(columns={"y": "year"})
    for c in ["low", "high", "avg", "low_pct", "high_pct"]:
        out[c] = out[c].round(1)
    return out[["area", "grain", "period", "year", "season", "low", "high", "avg", "low_pct", "high_pct", "days"]].sort_values(["area", "grain", "period"])


CURRENT_MONTH = pd.Timestamp.now(tz="Europe/Brussels").strftime("%Y-%m")


def mix() -> pd.DataFrame:
    g = clean_sources(pd.read_csv(DATA / "generation_monthly.csv"))
    g = g[g["month"] < CURRENT_MONTH]  # the running month is incomplete
    g["group"] = g["source"].map(GROUPS).fillna("Other")
    g = g.groupby(["country", "month", "group"], as_index=False)["gwh"].sum()
    # EU27 only for months where (almost) all countries reported
    n = g.groupby("month")["country"].nunique()
    full = n[n >= 25].index
    eu = g[g["month"].isin(full)].groupby(["month", "group"], as_index=False)["gwh"].sum()
    eu["country"] = "EU27"
    g = pd.concat([eu, g], ignore_index=True)
    g["share_pct"] = (100 * g["gwh"] / g.groupby(["country", "month"])["gwh"].transform("sum")).round(2)
    g["renewable"] = g["group"].isin(RENEWABLE)
    g["gwh"] = g["gwh"].round(1)
    return g[["country", "month", "group", "renewable", "gwh", "share_pct"]]


def mix_weekly() -> pd.DataFrame:
    """Mix of the last 7 complete days and of the 28 days before, by country and EU27."""
    f = DATA / "generation_daily.csv"
    if not f.exists():
        return pd.DataFrame()
    g = clean_sources(pd.read_csv(f))
    g["group"] = g["source"].map(GROUPS).fillna("Other")
    today = pd.Timestamp.now(tz="Europe/Brussels").strftime("%Y-%m-%d")
    g = g[g["date"] < today]  # today is incomplete
    # Generation is published with a lag: use days that most countries have already reported.
    per_day = g.groupby("date")["country"].nunique()
    days = sorted(per_day[per_day >= max(1, int(0.8 * per_day.max()))].index)
    if len(days) < 35:
        return pd.DataFrame()
    last7, prev28 = days[-7:], days[-35:-7]
    out = []
    for label, sel in (("last_7", last7), ("prev_28", prev28)):
        w = g[g["date"].isin(sel)].groupby(["country", "group"], as_index=False)["gwh"].sum()
        n = g[g["date"].isin(sel)].groupby("country")["date"].nunique()
        w = w[w["country"].isin(n[n == len(sel)].index)]  # only countries with every day
        eu = w.groupby("group", as_index=False)["gwh"].sum()
        eu["country"] = "EU27"
        w = pd.concat([eu, w], ignore_index=True) if w["country"].nunique() >= 22 else w
        w["share_pct"] = (100 * w["gwh"] / w.groupby("country")["gwh"].transform("sum")).round(2)
        w["period"] = label
        w["from"], w["to"] = sel[0], sel[-1]
        out.append(w)
    o = pd.concat(out, ignore_index=True)
    o["renewable"] = o["group"].isin(RENEWABLE)
    o["gwh"] = o["gwh"].round(1)
    return o[["country", "period", "from", "to", "group", "renewable", "gwh", "share_pct"]]


def loadm() -> pd.DataFrame:
    l = pd.read_csv(DATA / "load_monthly.csv")
    l = l[l["month"] < CURRENT_MONTH]
    n = l.groupby("month")["country"].nunique()
    eu = l[l["month"].isin(n[n >= 25].index)].groupby("month", as_index=False).agg(gwh=("gwh", "sum"))
    eu["country"] = "EU27"
    eu["peak_mw"] = None
    return pd.concat([eu, l], ignore_index=True)[["country", "month", "gwh", "peak_mw"]]


DAY_MW = ["load", "solar", "wind", "gas", "coal", "nuclear", "hydro", "other",
          "pumped_out", "pumped_in", "battery_out", "battery_in"]


def day_profile() -> pd.DataFrame:
    """Average day per year and season, per country and EU27 (see day_monthly)."""
    out = day_monthly()
    return out if out.empty else periods(out, ["price"] + DAY_MW)


def day_mix() -> pd.DataFrame:
    """Hourly balance for the daily-mix chart: generation by source, storage, gross imports
    and exports (MW), average day per year, summer, winter and month of the year.
    EU27 imports and exports are with non-EU countries only."""
    out, f = day_monthly(), DATA / "flows_profile.csv"
    if out.empty or not f.exists():
        return pd.DataFrame()
    fl = by_area(pd.read_csv(f), ["month", "hour"], "mw")
    out = out.drop(columns="price").merge(fl, on=["area", "month", "hour"], how="left")
    seasons = {"year": None, "summer": [6, 7, 8], "winter": [12, 1, 2], **MONTH_SEASONS}
    d = periods(out, DAY_MW + ["imp", "exp"], seasons)
    return d[d["season"] != "last12"]


def day_monthly() -> pd.DataFrame:
    """Average day by month and hour, per country and EU27 (from fetch_intraday.py).

    EU27: price weighted by each country's load in that hour; MW summed over countries.
    Storage is split into pumped hydro and batteries ("Energy storage").
    """
    f = DATA / "intraday_profile.csv"
    if not f.exists():
        return pd.DataFrame()
    d = pd.read_csv(f)
    for c in ["battery_out", "battery_in", "storage_out", "storage_in"]:
        if c not in d:
            d[c] = float("nan")
    d["pumped_out"] = (d["storage_out"] - d["battery_out"].fillna(0)).clip(lower=0)
    d["pumped_in"] = (d["storage_in"] - d["battery_in"].fillna(0)).clip(lower=0)
    mw = ["load", "solar", "wind", "gas", "coal", "nuclear", "hydro", "other",
          "pumped_out", "pumped_in", "battery_out", "battery_in"]
    for c in mw:
        if c not in d:
            d[c] = float("nan")
    k = ["month", "hour"]
    w = d.dropna(subset=["price", "load"]).assign(pl=lambda x: x["price"] * x["load"])
    g = w.groupby(k)
    eu = (g["pl"].sum() / g["load"].sum()).rename("price").to_frame()
    eu = eu.join(d.groupby(k)[mw].sum(min_count=1)).reset_index()
    eu["country"] = "EU27"
    out = pd.concat([eu, d], ignore_index=True)
    return out.rename(columns={"country": "area"})[["area", "month", "hour", "price"] + mw]


SEASONS = {"year": None, "spring": [3, 4, 5], "summer": [6, 7, 8], "autumn": [9, 10, 11], "winter": [12, 1, 2]}
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def periods(d: pd.DataFrame, cols: list[str], seasons: dict | None = None) -> pd.DataFrame:
    """Average day per year and per season (mean of the monthly profiles).

    Seasons with fewer than three months are dropped; the running year is kept
    and labelled with its months (e.g. 2026, span Jan–Oct). Winter = Dec to Feb,
    labelled 2025/26.
    """
    d = d.copy()
    y = d["month"].str[:4].astype(int)
    m = d["month"].str[5:].astype(int)
    frames = []
    for season, months in (seasons or SEASONS).items():
        sel = d if months is None else d[m.isin(months)]
        py = y[sel.index] + ((m[sel.index] == 12) & (season == "winter")).astype(int)
        lab = py.astype(str) if season != "winter" else (py - 1).astype(str) + "/" + py.astype(str).str[2:]
        sel = sel.assign(season=season, period=lab.values, _py=py.values)
        n = sel.groupby(["area", "period"])["month"].transform("nunique")
        need = 12 if months is None else len(months)
        if months is not None:
            sel = sel[n >= need]
        g = sel.groupby(["area", "season", "period", "hour"])
        a = g[cols].mean()
        info = sel.groupby(["area", "season", "period"])["month"].agg(["min", "max", "nunique"])
        a = a.reset_index().merge(info.reset_index(), on=["area", "season", "period"])
        a["span"] = ""
        part = a["nunique"] < need
        if part.any():
            a.loc[part, "span"] = (a.loc[part, "min"].str[5:].astype(int).map(lambda i: MON[i - 1]) + "–" +
                                   a.loc[part, "max"].str[5:].astype(int).map(lambda i: MON[i - 1]))
        frames.append(a.drop(columns=["min", "max", "nunique"]))
    # Last 12 complete months (for the country-profile indicators)
    months = sorted(d["month"].unique())[-12:]
    sel = d[d["month"].isin(months)]
    if len(months) == 12:
        a = sel.groupby(["area", "hour"])[cols].mean().reset_index()
        a["season"], a["period"] = "last12", "last 12 months"
        a["span"] = MON[int(months[0][5:]) - 1] + " " + months[0][:4] + "–" + MON[int(months[-1][5:]) - 1] + " " + months[-1][:4]
        frames.append(a)
    out = pd.concat(frames, ignore_index=True)
    if "price" in out:
        out["price"] = out["price"].round(1)
    mw = [c for c in cols if c != "price"]
    out[mw] = out[mw].round(0).astype("Int64")  # whole MW, no ".0" in the file
    out = out.dropna(how="all", axis=1)
    return out[["area", "season", "period", "span", "hour"] + [c for c in cols if c in out]].sort_values(
        ["area", "season", "period", "hour"])


def flows() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Cross-border physical flows (from fetch_flows.py): daily GWh for the last 400 days
    and monthly GWh since 2021, by direction (from -> to). Days count the days with data."""
    f = DATA / "flows_daily.csv"
    if not f.exists():
        return pd.DataFrame(), pd.DataFrame()
    d = pd.read_csv(f)
    last = pd.Timestamp(d["date"].max())
    daily = d[pd.to_datetime(d["date"]) > last - pd.Timedelta(days=400)].copy()
    daily["gwh"] = daily["gwh"].round(2)
    d["month"] = d["date"].str[:7]
    monthly = d.groupby(["month", "from", "to"]).agg(gwh=("gwh", "sum"), days=("gwh", "size")).reset_index()
    monthly["gwh"] = monthly["gwh"].round(1)
    return daily.sort_values(["date", "from", "to"]), monthly.sort_values(["month", "from", "to"])


def geo() -> pd.DataFrame:
    """Country borders for the flows map, one row per country, geometry as a JSON string."""
    import json
    f = DATA / "geo" / "europe.geojson"
    if not f.exists():
        return pd.DataFrame()
    gj = json.load(open(f))
    pts = [{"id": k, "name": "border", "lon": v[0], "lat": v[1], "geometry": ""} for k, v in gj.get("border_points", {}).items()]
    rows = pts + [{"id": ft["id"], "name": ft["properties"]["name"], "lon": ft["properties"]["lon"], "lat": ft["properties"]["lat"],
             "geometry": json.dumps(ft["geometry"], separators=(",", ":")) if ft["geometry"] else ""}
            for ft in gj["features"]]
    return pd.DataFrame(rows)


EU27 = ["AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU",
        "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE"]
MONTH_SEASONS = {f"m{m:02d}": [m] for m in range(1, 13)}


def by_area(d: pd.DataFrame, keys: list[str], val: str) -> pd.DataFrame:
    """Imports (imp) and exports (exp) of each EU country and of the EU27 (flows with non-EU only)."""
    out = []
    for c in EU27:
        i = d[d["to"] == c].groupby(keys)[val].sum().rename("imp")
        e = d[d["from"] == c].groupby(keys)[val].sum().rename("exp")
        if len(i) or len(e):
            out.append(pd.concat([i, e], axis=1).reset_index().assign(area=c))
    ext_in = d[d["to"].isin(EU27) & ~d["from"].isin(EU27)].groupby(keys)[val].sum().rename("imp")
    ext_out = d[d["from"].isin(EU27) & ~d["to"].isin(EU27)].groupby(keys)[val].sum().rename("exp")
    out.append(pd.concat([ext_in, ext_out], axis=1).reset_index().assign(area="EU27"))
    return pd.concat(out, ignore_index=True).fillna(0)


def flows_hours() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hour-of-day imports and exports (MW) by area: years, seasons and months of the year;
    and the last 35 days hour by hour."""
    prof, recent = pd.DataFrame(), pd.DataFrame()
    f = DATA / "flows_profile.csv"
    if f.exists():
        a = by_area(pd.read_csv(f), ["month", "hour"], "mw")
        prof = periods(a, ["imp", "exp"], {**SEASONS, **MONTH_SEASONS})
        prof = prof[prof["season"] != "last12"]
    f = DATA / "flows_hourly.csv"
    if f.exists():
        recent = by_area(pd.read_csv(f), ["date", "hour"], "mw")
        recent[["imp", "exp"]] = recent[["imp", "exp"]].round(0).astype(int)
        recent = recent[["area", "date", "hour", "imp", "exp"]].sort_values(["area", "date", "hour"])
    return prof, recent


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    load = pd.read_csv(DATA / "load_monthly.csv")
    d, m, sw = prices(load)
    d.to_csv(OUT / "prices_daily.csv", index=False)
    m.to_csv(OUT / "prices_monthly.csv", index=False)
    sw.to_csv(OUT / "swing_periods.csv", index=False)
    mix().to_csv(OUT / "mix_monthly.csv", index=False)
    loadm().to_csv(OUT / "load_monthly.csv", index=False)
    mw = mix_weekly()
    if not mw.empty:
        mw.to_csv(OUT / "mix_weekly.csv", index=False)
    fd, fm = flows()
    if not fd.empty:
        fd.to_csv(OUT / "flows_daily.csv", index=False)
        fm.to_csv(OUT / "flows_monthly.csv", index=False)
    hp, hr = flows_hours()
    if not hp.empty:
        hp.to_csv(OUT / "flows_hours_profile.csv", index=False)
    if not hr.empty:
        hr.to_csv(OUT / "flows_hours_recent.csv", index=False)
    g = geo()
    if not g.empty:
        g.to_csv(OUT / "geo_europe.csv", index=False)
    dp = day_profile()
    if not dp.empty:
        dp.to_csv(OUT / "day_profile.csv", index=False)
    dm = day_mix()
    if not dm.empty:
        dm.to_csv(OUT / "day_mix.csv", index=False)
    f = DATA / "oil_bulletin_weekly.csv"
    if f.exists():
        fu = pd.read_csv(f)
        fu[fu["country"] != "EA"].to_csv(OUT / "fuels_weekly.csv", index=False)
    r = DATA / "retail_semiannual.csv"
    if r.exists():
        rt = pd.read_csv(r)
        rt[rt["geo"].isin(set(config.COUNTRIES) | {"EU27"})].to_csv(OUT / "retail_semiannual.csv", index=False)
    for p in sorted(OUT.glob("*.csv")):
        print(p.name, len(pd.read_csv(p)), "rows", round(p.stat().st_size / 1024), "KB")


if __name__ == "__main__":
    main()
