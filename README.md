# Hungary, hourly data (updated every hour)

Source: ENTSO-E Transparency Platform. Written by `.github/workflows/hungary-hourly.yml` on the branch
`hungary-hourly-data`; the code is `src/fetch_hungary_hourly.py` on `main`.

- `hu_YYYY-MM.csv`: load, generation by type, day-ahead price, physical flows by border and direction. Same columns
  and rules as `data/hungary/hu_hourly.csv` on `main` (January 2023 to 11 December 2026), which these files continue.
  A series with no value at all in the period downloaded has no column (e.g. consumption of gas plants).
- `hu_units_YYYY-MM.csv`: output of each generation unit that ENTSO-E reports (MW), net of its own consumption where reported.
- `status.json`: last hour available for each group of series; series that failed in the last run.

Hours are **UTC**, labelled by their start. Values are means of the quarter-hours published at the time.
The latest hours are provisional: each run downloads the last 48 hours again, and once a day the last ten days.
An empty cell is a value not published, not a zero. Household solar is not in the generation figures.
