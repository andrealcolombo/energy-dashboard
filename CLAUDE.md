# Energy dashboard — rules for anyone (human or Claude) changing this repository

Owner: Andrea Colombo. The app is a private Claude dashboard built from `app/index.html`
and the CSV files in `data/dashboard/`.

## Every change must be traceable
1. Record it in `CHANGELOG.md` in two places, newest first:
   - one row at the top of the Summary table: date, requested by, made by, the change in under 15 words;
   - an entry under today's date in Details: who asked, what changed, why. Plain language, two to four lines.
   - the same row in the *Change log* table at the bottom of `app/index.html` (and republish the app).
2. Commit with a message that summarises the request in one line, then what changed.
3. Changes by colleagues go through a pull request that Andrea reviews. Do not push to `main`
   on someone else's behalf without their request.

## Data rules
- Never commit the DG ENER weekly newsletter or figures taken from it: it is an internal
  Commission document. It lives only in the private app (files uploaded to the artifact).
  Single exception, decided by Andrea on 13 Nov 2026: the weekly TTF day-ahead and EU gas storage rows go to
  `data/gas_weekly.csv` and the public site, cited as "internal elaborations of the European Commission".
  Nothing else from the newsletter (other indicators, commentary) may be committed.
- Never print or commit the ENTSO-E API key. It is the GitHub secret `ENTSOE_API_KEY`.
- Public sources only in this repository: ENTSO-E Transparency Platform, EC Weekly Oil Bulletin, Eurostat,
  IMF commodity prices via FRED (TTF). Exception decided by Andrea on 11 Dec 2026: EEX EU ETS primary auction
  results in `data/hungary/eua_auctions_eex.csv` (EEX terms restrict republication; cite EEX).
- The public website (`site/`, GitHub Pages) must never show the DG ENER tab, other newsletter figures, the news
  feed or the change log. `site/build_site.py` removes them and stops if any is left.

## Layout
- `src/config.py` — countries, bidding zones, start date.
- `src/fetch_entsoe.py` — downloads prices (daily), generation and load (weekly, Sundays).
- `src/fetch_oil_bulletin.py` — EC Weekly Oil Bulletin (weekly).
- `src/build_dashboard_files.py` — compact files read by the app, in `data/dashboard/` (incl. `day_mix.csv`: hourly balance for the Power system chart; `swing_periods.csv`: typical lowest and highest price of the day by month and season).
- `.github/workflows/fetch-entsoe.yml` — daily schedule; `backfill.yml` — one-off parallel history.
- `src/fetch_intraday.py` — day profiles (average price, load, generation by hour, per month); `intraday-backfill.yml` for history.
- `src/fetch_flows.py` — cross-border physical flows (daily GWh, hour-of-day profiles, last 35 days hourly); `KIND=commercial` for scheduled exchanges; `flows-backfill.yml` for probe, history and gap filling. Borders in `config.FLOW_BORDERS`.
- `src/build_geo.py` — country borders for the flows map (Natural Earth), run by hand.
- `src/fetch_ttf.py` — TTF monthly average (IMF via FRED), daily run.
- `src/build_excel.py` — one Excel file with all public datasets.
- `data/hungary/` — separate data set for an analysis of Hungary (not used by the app or the site): `src/fetch_hungary.py`,
  `src/hu_balancing_raw.py` (balancing data from ENTSO-E's raw XML, currency kept), workflow `hungary.yml` (manual).
  Notes on sources and gaps in `data/hungary/README.md`.
- `src/fetch_hungary_hourly.py`, workflow `hungary-hourly.yml` (about every 30 minutes): continues `hu_hourly.csv` on the branch
  `hungary-hourly-data` (hourly by month; 15-minute, units and weather by day). Notes in `data/hungary_hourly_README.md`.
- `site/` — public website built from `app/` (`build_site.py`, `runtime.js`, `extra.js`);
  `.github/workflows/pages.yml` deploys it to GitHub Pages after each data update.
- `app/index.html` — the dashboard page (Claude "Data" dashboard type: d3 + `dash` runtime). One country selector (`EDS.c`) drives every tab;
  new sections go before the DG ENER comment; secondary charts go in `<details class="more">`.
  After changing it, republish the app, check that `python site/build_site.py` still builds the public site,
  and record the change in `CHANGELOG.md`.

## Method choices to keep consistent
- Daily averages are time-weighted (hourly until Sept 2025, then 15-minute products).
- Country price for multi-zone countries (DK, IT, SE): simple mean of zones (not the PUN).
- EU27 price: country prices weighted by monthly load.
- Days and months follow Europe/Brussels time. The running month is excluded from mix and load.
