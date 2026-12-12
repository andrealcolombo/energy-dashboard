# Hungary data set

Files for a separate analysis of the Hungarian power system. They are **not used by the dashboard**
or the public site. Requested by Andrea on 11 Dec 2026.

- Timestamps are in **UTC**. A row's `utc` is the start of the hour (or of the 15 minutes) it covers.
- Period: 1 Jan 2023 to the last value published when the download ran (installed capacity from 2021).
- Hourly values are the **mean** of the 15-minute values in that hour (MW and €/MWh). An hour with no
  value at all is left empty; an hour with only some quarter-hours present is the mean of those present.
- Download: `src/fetch_hungary.py`, run by the manual workflow `.github/workflows/hungary.yml`
  (`mode=download`; `parts` picks which files). `src/hungary_coverage.py` writes `coverage.csv`.
- `coverage.csv`: for every column, first and last timestamp with a value, how many steps are missing
  between them and which periods (the longest 15 are listed). A series that stops before the end
  of the file shows it in `last`. `download_log.csv`: every query and period, with its result.

## ENTSO-E article numbers (checked)

All numbers in the request match Regulation (EU) No 543/2013 and the Transparency Platform labels:

| Data | Article | Text of the Regulation (short) |
|---|---|---|
| Total load | 6.1.A | "the total load per market time unit" |
| Day-ahead prices | 12.1.D | "the day-ahead prices in each bidding zone" |
| Physical flows | 12.1.G | "physical flows between bidding zones per market time unit" |
| Installed capacity per type | 14.1.A | "the sum of generation capacity (MW) installed … per production type" |
| Generation per type | 16.1.B&C | (b) "aggregated generation output … per production type"; (c) actual wind and solar |
| Contracted reserves: volumes | 17.1.B | "the amount of balancing reserves under contract (MW)" |
| Contracted reserves: prices | 17.1.C | "prices paid by the TSO per type of procured balancing reserve and per procurement period" |
| Prices of activated balancing energy | 17.1.F | "prices paid by the TSO for activated balancing energy … separately for up and down regulation" |
| Imbalance prices | 17.1.G | "imbalance prices per balancing time unit" |
| Imbalance volumes | 17.1.H | "total imbalance volume per balancing time unit" |

Source: Regulation 543/2013, consolidated text (legislation.gov.uk/eur/2013/543). Note: since the
Electricity Balancing Guideline (Regulation 2017/2195) some balancing data are also published under
its Article 12 (e.g. balancing energy bids); ENTSO-E proposed in 2018 to phase out 17.1.D, E and J
in its favour (ENTSO-E, "Overlaps TR and EBGL", 22 Nov 2018). The 17.1 items used here are unaffected.

## Files

Status as downloaded on 11 Dec 2026. "Gaps" are periods with no value between a series' first and last
timestamp; `coverage.csv` lists them in full.

### `hu_hourly.csv`: Hungary, hourly, from 1 Jan 2023
- **Source:** ENTSO-E Transparency Platform. Total load [6.1.A] (`load_mw`); generation per production type
  [16.1.B&C] (`gen_<type>_mw`; `cons_<type>_mw` = consumption reported for that type); day-ahead price [12.1.D]
  (`price_da_eur_mwh`, EUR/MWh); physical flows [12.1.G] for each border and direction (`flow_<from>_<to>_mw`,
  borders AT, SK, RO, HR, RS, UA, SI). Ukraine is queried as ENTSO-E area `UA` (same data as `UA_IPS`;
  `UA_BEI`, the former Burshtyn island, has none).
- **Resolution:** load, generation and flows are 15-minute data at the source, averaged here to the hour (MW).
  The price is hourly until 30 Sep 2025 and 15-minute from 1 Oct 2025 (SDAC 15-minute market time unit),
  averaged to the hour.
- **Gaps:** price, 24 hours on 21 Nov 2026 (2026-11-20 23:00 to 2026-11-21 22:00 UTC), also missing for SK, RO and HR
  in the neighbours file (not for AT, SI, RS). Flows HU–UA: 17–18 hours (longest 21 Jul 2025, 14 hours).
  `gen_fossil_oil_mw`: 4,205 hours. `gen_hydro_water_reservoir_mw`: 51 hours. Load, other generation types and
  the other borders: none.
- **Sparse by nature:** `cons_fossil_oil_mw`, `cons_hydro_water_reservoir_mw` (last value Jul 2025) and
  `cons_fossil_gas_mw` (a single value) are reported only occasionally. Their empty hours are not data losses.
- **Check:** load minus (generation + net imports) averages within ±21 MW in every year; the mean absolute
  difference is 28–30 MW in 2023–2025 and 64 MW in 2026 (monthly means +34 to +49 MW in Apr–Oct 2026, −44 and
  −61 MW in Nov–Dec 2026). Small next to a load of 4–6 GW, but the 2026 data are less consistent.
- **End:** this file runs to 2026-12-11 19:00 UTC, the price file to 17:00 UTC (the last two hours here have no price).

### `da_prices_hu_neighbours_hourly.csv`: day-ahead prices, hourly, from 1 Jan 2023
- **Source:** ENTSO-E [12.1.D], EUR/MWh, zones HU, AT, SK, RO, HR, RS, SI. Hourly mean of 15-minute prices from 1 Oct 2025.
- **Gaps:** HU, SK, RO, HR miss 21 Nov 2026 (24 hours); AT, SI and RS are complete.
- Serbia is not part of the single day-ahead coupling: its price is formed separately and equals the HU price in
  only 0.1–0.2% of hours.

### `hu_installed_capacity_annual.csv`: installed capacity per production type, 2021–2027
- **Source:** ENTSO-E [14.1.A], MW at the start of each year, as published by MAVIR. 2027 is the value already
  published for next year and equals 2026.
- **Watch:** solar rises from 4,029 MW (2024) to 8,281 MW (2025). Check the national statistics before using the
  jump: it may include a change in what is counted (small installations) and not only new plants.

### `hu_imbalance_15min.csv`: imbalance prices and volumes, 15 minutes, from 1 Jan 2023
- **Source:** ENTSO-E imbalance prices [17.1.G] (document A85) and total imbalance volumes [17.1.H] (A86), read
  from the raw XML (`src/hu_balancing_raw.py`).
- **Currency: HUF/MWh until 30 Sep 2026, EUR/MWh from 1 Oct 2026** (00:00 Budapest = 2026-09-30 22:00 UTC), the
  day MAVIR joined PICASSO and MARI. ENTSO-E labels a multi-day extract HUF throughout, also after the switch, so
  `currency` is set from the date and ENTSO-E's label is kept in `currency_label_entsoe`. Never average across the switch.
- `imbalance_price_long` / `_short`: price for a surplus / deficit (categories A04 / A05). They are equal in all but
  6 quarter-hours: Hungary applies a single imbalance price. `financial_price_A01` / `_A02` (from 2025) are price
  components published by MAVIR; their meaning is to be checked in the ENTSO-E guide before use.
- `imbalance_volume` in MWh, with `imbalance_volume_direction` (up / down) as published.
- Extremes: the highest EUR imbalance price is 14,954 €/MWh (Oct–Dec 2026); check it against MAVIR before use.
- **Gaps:** none.

### `hu_activated_balancing_energy_prices_15min.csv`: prices of activated balancing energy, 15 minutes, from 1 Jan 2023
- **Source:** ENTSO-E [17.1.F] (document A84), raw XML. Long format: one row per quarter-hour, product (aFRR, mFRR),
  direction (up, down) and process type (A16 realised; A60/A61 mFRR scheduled/direct activation; A67/A68 aFRR).
- **Currency:** as for imbalance prices (HUF to 30 Sep 2026, EUR after), same correction.
- **Read with care:** a price of 0 marks a quarter-hour without activation, not free energy. Six values of
  ±2,999,999 or −9,999,999 HUF/MWh look like placeholders and should be dropped; seven more exceed 3,000,000 HUF/MWh
  in absolute value (up to 8,312,046) and should be checked before use. `standard_product` = A01 marks the European
  standard product (from 1 Oct 2026).
- **mFRR after 1 Oct 2026** is published under process types A60 (scheduled activation, MARI) and A61 (direct
  activation), from 2026-10-01 08:15 UTC; before that under A16 with aFRR.
- **Gaps (quarter-hours with no row):** aFRR 1,169 in all, the longest 6 Mar 2023 (whole day) and 30 Sep 2026
  12:15–21:45 UTC (39, the evening before the switch), then short gaps in Oct 2026. mFRR 7,327, the longest
  24 Nov–22 Dec 2023 (2,784), 12–21 Jan 2024 (960) and other weeks in Nov 2023–Jan 2024, and 1–5 Oct 2026 (381, MARI start).

### `hu_reserves_contracted.csv`: contracted balancing capacity (FCR, aFRR, mFRR), from 1 Jan 2023
- **Source:** ENTSO-E contracted reserves (document A81, business type B95 "procured capacity"): volumes [17.1.B]
  and procurement prices [17.1.C] in the same document. Read from the raw XML.
- **Layout:** one row per period in which a value holds (`utc_start`, `utc_end`), by `product` (FCR, aFRR, mFRR),
  `market` (daily, monthly, hourly = type of contract), `direction` (up, down, symmetric for FCR) and `source_type`
  (generation, load, generation and load: the kind of unit offering). `volume_mw` in MW; `price` per MW in `currency`.
- **Currency:** HUF until 30 Sep 2026, EUR after; here ENTSO-E's labels agree with the date. `currency` is filled
  from the date on every row; `currency_label_entsoe` is empty where the source gives a volume without a price.
- **Volume and price on separate rows:** for aFRR and mFRR ENTSO-E often publishes the volume and the price of the
  same period as separate series, so one row has the volume and another the price (29,213 such pairs). Combine them
  on `utc_start`, `utc_end`, `product`, `market`, `direction`, `source_type` before summing or joining. Some prices are
  exactly 0. EUR rows run to 31 Dec 2026: monthly contracts already concluded for December.
- **Price unit:** the documents carry no price unit. Regulation 543/2013 says "per MW and per procurement period";
  the levels (FCR about 7 EUR/MW in Oct–Dec 2026, aFRR under 1 EUR/MW) suggest per MW per hour. To be checked on the
  ENTSO-E platform before use.
- **What exists:** aFRR daily and monthly, up and down, from 1 Jan 2023 (generation units from Apr 2023; prices for
  them from Oct 2023); aFRR hourly from Nov 2023 to Mar 2026. mFRR daily from 1 Jan 2023, hourly from Nov 2023,
  monthly only in 2023. FCR monthly from 1 Jan 2023 and daily from 1 Jul 2024; FCR from generation units only from
  1 Oct 2026. Weekly and yearly contracts: none.
- **Not cross-checked:** whether the sum over source types equals MAVIR's total procured volume.
- **Fixed on 12 Dec 2026:** the first download had lost the aFRR and mFRR daily contracts from mid-Sep to Dec 2025
  (a yearly request cut short). They are now downloaded month by month and complete for every month.
- **Prices missing for part of the volumes:** aFRR monthly contracts in Jul–Aug 2025 have a price for only about
  45–65% of the contracted quarter-hours (volume published without price). Averages and costs for those months use
  the priced part only.

### `eua_auctions_eex.csv`: EU ETS allowance primary auctions, from 9 Jan 2023
- **Source:** EEX, primary auction reports (2012–2025 archive zip and the 2026 file), all auctions held on EEX:
  the common EU platform (`EU`), Germany (`DE`), Poland (`PL`) and Northern Ireland (`XI`). 871 auctions to 11 Dec 2026.
- `price_eur_t` is the auction clearing price (EUR/tCO₂), not a secondary-market price. Auctions are held on
  most working days, not every day; several can fall on one day (one row each).
- `result_published_utc`: time EEX published the result, converted from Frankfurt time to UTC. `date` is the auction date.
- **Terms:** EEX's website terms reserve its data and forbid republication without EEX's written consent. Andrea
  decided on 11 Dec 2026 to include the file anyway, citing EEX as the source.

### Balancing in Hungary: when data start, PICASSO and MARI
- Imbalance prices, activated energy prices and contracted reserves are available on ENTSO-E for the whole period
  requested (from 1 Jan 2023); the gaps are listed above.
- **MAVIR joined PICASSO (aFRR) and MARI (mFRR) on 1 Oct 2026 at 00:00 Budapest time.** Sources: Telex, 2 Oct 2026,
  reporting MAVIR (https://telex.hu/gazdasag/2026/10/02/aram-villany-megujulo-vezetek-tarolo-mavir), with
  cross-border aFRR exchange first with Slovakia, Austria and Slovenia; announced by Argus on 18 Sep 2026. Not
  found on an official MAVIR or ENTSO-E page in this session. The data agree: from that moment prices are in EUR,
  aFRR appears as the European standard product and mFRR moves to the MARI process types. The 2024 ENTSO-E PICASSO
  accession roadmap listed MAVIR as a member TSO with a derogation and expected connection in Q1 2026.
- MAVIR is an operational member of IGCC (imbalance netting) since March 2020 and is not a member of the FCR Cooperation.

### Not included
- **Intraday prices (HUPX, IDA or continuous):** ENTSO-E publishes no intraday auction prices for Hungary (checked
  for 11 zones on 11 Dec 2026: only Spain has them). HUPX shows continuous intraday results on its website but its
  terms allow free use only "for internal calculations (not to be passed on or published)"; IDA reports are
  distributed to participants by SFTP or API.
- **Daily TTF gas prices:** no free source with a licence to republish was found. The monthly TTF average (IMF via
  FRED) is in `data/gas_ttf_monthly.csv`.
