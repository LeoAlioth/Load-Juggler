# Corrected solar forecast (snow cover, current conditions)

Status: design, agreed with the owner in conversation 2026-12-02. Not built.

## Why

Kozolec's PV forecast comes from the Open-Meteo Solar Forecast integration (two
arrays, MPPT 150/85 and 150/70). It knows nothing about snow on the panels. On
2026-12-02 it promised 31.3 kWh for the day while the MPPTs had made 3.9 kWh
by ~10:40 local (-3 °C, snow and ice still on the panels). Load Insights'
SOC planning (`insights/planning.py`: target, minimum, daily excess, next full
charge) takes that forecast at face value, so in snowy weather it gives
**optimistic, too-low target and minimum SOCs** (the owner's main complaint).
Load Juggler acts on those figures.

## Goals

1. A solar forecast that accounts for snow cover: snow forecast to fall in the
   coming days (so the plan sees it coming) and snow still on the panels now.
2. A correction for current conditions: when the panels are making clearly
   less (or more) than forecast right now, for whatever reason (snow, ice,
   frost, haze), the next hours follow the measurement, fading back to the
   forecast.
3. Load Insights exposes the corrected forecast as its own entities, and
   offers it to the Energy dashboard as a solar forecast, so the dashboard's
   dashed line, the overview tiles and Load Juggler can use it.
4. **Usable solar** shown beside it: the corrected forecast clipped where the
   planner expects a full battery.

## Non-goals

- No change to the Open-Meteo Solar Forecast integration itself.
- No Load Juggler code change: it can be pointed at Load Insights' forecast
  through its existing solar-forecast option / the Energy dashboard.
- Battery-full clipping is **not** applied to the forecast the planner uses
  (it would count a full battery twice); it is only the separate usable-solar
  output (the owner, 2026-12-02).
- No price or market logic (INS-34).

## Anti-goals

- A correction that drags the forecast down on throttled hours (battery full,
  MPPTs limiting) and keeps it there. Throttling hides excess, not shortage,
  so it must never be read as snow.
- Load Insights reading its own corrected forecast as its raw input (a loop).
- Silent failure: when the weather fetch fails the raw forecast passes through
  unchanged, and the entities say so.

## Approaches considered

| | how | trade-off |
|---|---|---|
| A. Snow model | hourly snowfall, temperature, irradiance from Open-Meteo's free weather API drive a panel snow-cover model (NREL / Marion sliding model, as in pvlib `snow.coverage_nrel`); forecast x (1 - cover) | predicts snow days ahead (the target-SOC case); needs tilt, its sliding rate is not exact for these panels, cannot see ice / rime |
| B. Measured correction | MPPT output vs forecast over the last daylight hours, throttled hours skipped; carry the ratio forward, fading | catches anything now; blind to snow still to fall; confuses a cloud miss with cover |
| **C. A + B (chosen)** | A predicts; B corrects A's idea of the cover now (model says clear but output collapsed -> covered; model says covered but output full -> cleared) and adds the fading conditions factor | the owner, 2026-12-02 |

Also dropped: a manual "panels covered" switch (does not see snow coming).

## Design

### Where

- `insights/snow.py` (new, pure, no HA imports): the cover model and the
  measured check. Replayable like the rest of `insights/`.
- `coordinator.py`: fetch the weather and build the corrected forecast beside
  the raw one (assistant's call). The corrected sun goes to `build_grid`,
  `_plan` / `plan_all` and the new outputs; the **raw** sun stays for the
  thermal room model's solar gain, `sun_window` and `base_consumption`, since
  snow on the panels does not change the sun through the windows.
- `sensor.py`: the forecast and usable-solar entities.
- `energy.py` (new): the Energy dashboard solar-forecast platform
  (`async_get_solar_forecast` returning `wh_hours`).
- Options page *Solar forecast* (new).

### Inputs

- **Raw forecast entries.** Today Load Insights takes the solar-forecast
  entries the Energy dashboard links to the PV source
  (`site.solar_forecast_entries`). Once the owner picks Load Insights' own
  forecast there, that list would be Load Insights itself. So the raw entries
  become an option on the *Solar forecast* page, defaulting to the dashboard's
  linked entries **minus Load Insights' own**; when the dashboard lists only
  Load Insights, the stored option is used.
- **Array geometry:** tilt and azimuth per raw entry, read from the Open-Meteo
  Solar Forecast entry's options (its declination / azimuth fields); the
  model runs per array and the results sum, as the arrays' `wh_hours` do. A
  raw entry from another integration without geometry gets a tilt option on
  the page (default 30°).
- **Location:** the raw entry's latitude / longitude if it has them, else
  HA's configured location.
- **Weather:** Open-Meteo forecast API (free, no key), hourly `snowfall`,
  `snow_depth`, `temperature_2m`, irradiance (`shortwave_radiation` or
  `global_tilted_irradiance` for the array's tilt), with `past_days=3` so the
  cover now is known from the snow that already fell, out to the planning
  horizon. Fetched once an hour, cached in memory; a failed fetch keeps the
  last good one up to 6 h, then the correction is off (raw passes through).
- **Measured PV:** the site's solar series Load Insights already reads
  (`site.solar`, kW per hour, used for `sun` in the coordinator).
- **Throttle flag per hour** (assistant's call): an hour counts for the
  measured check only when the PV was not limited. Preferred signal, chosen on
  the options page: per-array MPPT operation-mode entities - the hour counts
  only if every array read `mppt_active` throughout (Kozolec has
  `sensor.mppt_150_70_mppt_operation_mode` / `sensor.mppt_150_85_...`, which
  read `voltage_or_current_limited` when throttled, including absorption and
  float well below 100 % SOC), or a "PV limited" binary sensor (Kozolec's
  `binary_sensor.pv_limited_by_battery`). Fallback when neither is set: SOC
  more than 10 points below the planner's `full_soc`. A site without a battery
  and without these entities: every hour counts.

### Snow model (A)

Hour by hour from 3 days back to the end of the horizon, per array:

- cover in 0..1. Snowfall at or above a threshold in an hour sets cover to 1
  (pvlib default 1 cm/h; summed over a few hours per Marion).
- cover slides off by `sliding_coefficient x sin(tilt)` per hour when the
  sliding condition holds (`temp_air > poa_irradiance / m`, Marion's form).
- no new cover when the ground has no snow and nothing falls.
- forecast hour x (1 - cover) = covered-corrected forecast.

The builder follows pvlib's `coverage_nrel` (and its constants as defaults)
rather than inventing a form. Per the repo's one rule, the sliding
coefficient describes the world; **v1 uses pvlib's default** and relies on the
measured check resetting the cover each pass (assistant's call). Learning the
coefficient per site from past snow events (stored state, its own store and
generation) is a follow-up, logged in `dev/TODO.md` section 3 when v1 ships.

### Measured check (B)

Over the last daylight hours (forecast above a small floor, not throttled):

- ratio = measured / forecast, energy-weighted over the window. The forecast
  here is the one AFTER the planner's existing `production_scale` / derate
  (assistant's call): those options keep compensating Open-Meteo's general
  bias (Kozolec measured 0.86-0.88 in October), and the ratio only catches
  what goes beyond it, so nothing is counted twice. The options stay as they
  are and apply to the corrected forecast as today.
- **Cover state:** if the model says clear (cover < 0.2) but the ratio is very
  low (< ~0.3) and snow fell in the last days, set the model's cover now to
  1 - ratio and let it slide from there; if the model says covered but the
  ratio is near normal (> ~0.8), set cover to 0. This is the morning-of-2-Dec
  case.
- **Conditions factor:** what is left of the ratio after the cover is
  accounted for, applied to the next hours and fading to 1 over a few hours.
  Clamped (e.g. 0.3 .. 1.3) so one odd hour cannot run away.
- Every threshold and window here is a dial while benching, then fixed or
  replaced by a measured quantity (the repo's one rule).

### Outputs

Per site:

- **Corrected forecast:** sensors in Open-Meteo's shape - energy today,
  remaining today, tomorrow, day 2..4, power now - with attributes: hourly
  `wh_hours` (corrected), the raw hourly values, cover per hour, the
  conditions factor and its window, weather fetch time, and a `source` /
  `reason` saying when the correction is off.
- **Usable solar** (assistant's call): `build_grid`'s hour-by-hour walk with
  the corrected sun and the house consumption forecast; per hour
  min(PV, consumption + remaining charge room), so the PV the battery cannot
  take once it reaches full is cut. Not `plan_all`'s weighted multi-day
  balance. Day sums as states, the hourly values as attributes.
- **Energy dashboard platform:** the corrected `wh_hours`, so the owner can
  select Load Insights as the PV source's forecast.

The planner reads the corrected forecast in place of the raw one. With the
options page's correction switched off it reads the raw forecast as today.

### Failure behaviour

Weather unavailable past 6 h, no geometry, or no raw entries: the raw
forecast passes through, entities carry `reason`. No exception reaches the
coordinator's pass (it already guards `_plan`).

## Validation

- Unit tests for `insights/snow.py`: snowfall -> cover 1; sliding clears at a
  pvlib-consistent rate; the measured check sets / clears cover; throttled
  hours never count; fade and clamp.
- Replay of 2026-12-02 at Kozolec (weather from Open-Meteo's historical
  forecast / archive API, MPPT output from HA): the corrected forecast for
  the day should sit near the 2 Dec actual, the raw one at 31 kWh.
- Live: Kozolec this winter. Kozolec's long-term statistics only start
  2026-04, so there is no past winter to bench there; the builder checks
  whether Home's PV history covers a snow event worth replaying. Results go
  in `dev/TODO.md` section 2 as an INS entry until judged.

## Rollout and acceptance (the owner, 2026-12-02)

- Tested locally first: unit tests and the 2 Dec replay. Then it may be
  deployed to both sites (Home and Kozolec), the correction on at both; Home
  uses the tilt option if its forecast source carries no geometry.
- 2 Dec replay, reported at two moments: at midnight (snow model only - a
  reading, not pass / fail, since it cannot see the ice) and at ~10:40 local
  with the measured check: the rest of the day's corrected forecast within
  **±30 % of what was actually produced** (the raw forecast missed ~4x).

## Decided by the owner (2026-12-02)

- Approach C, built into Load Insights.
- Load Insights exposes the corrected forecast as entities and as an Energy
  dashboard solar forecast.
- The split: the forecast is what the panels could make; usable solar (what
  the battery can take) is shown beside it, never folded into it.
- Forecasting work is reopened for this.

## Left to the builder

- Exact Open-Meteo API fields and the per-array tilted irradiance.
- How the energy platform module is registered and named.
- The options page layout and translations (non-English strings go on the
  *Translations: to review* list).
- Bench windows and the start values of the dials.
