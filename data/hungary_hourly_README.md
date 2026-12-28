# Hungary, hourly data (updated about every 30 minutes)

Source: ENTSO-E Transparency Platform, except weather. Written by `.github/workflows/hungary-hourly.yml` on the branch
`hungary-hourly-data`; the code is `src/fetch_hungary_hourly.py` on `main`.

- `hu_YYYY-MM.csv`: load, generation by type, day-ahead price, physical flows by border and direction. Same columns
  and rules as `data/hungary/hu_hourly.csv` on `main` (January 2023 to 11 December 2026), which these files continue.
  A series with no value at all in the period downloaded has no column (e.g. consumption of gas plants).
- `hu_units_YYYY-MM.csv`: output of each generation unit that ENTSO-E reports (MW), net of its own consumption where reported.
- `quarter/YYYY-MM-DD.csv` and `quarter_units/YYYY-MM-DD.csv`: the same series every 15 minutes, as published.
  Flows with Serbia and Ukraine are published by the hour: their value is on the first quarter and holds for the hour.
- `weather/YYYY-MM-DD.csv`: model values from Open-Meteo (CC BY 4.0) on 64 points: `w80` wind speed at 80 m (km/h),
  `d80` direction the wind comes from (degrees), `rad` solar radiation (W/m2); then latitude and longitude. Hourly.
- `status.json`: last hour available for each group of series; series that failed in the last run.

Hours are **UTC**, labelled by their start. Values are means of the quarter-hours published at the time.
The latest hours are provisional: each run downloads the last 48 hours again, and once a day the last ten days.
An empty cell is a value not published, not a zero. Household solar is not in the generation figures.
