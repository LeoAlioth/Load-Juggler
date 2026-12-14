# Corrected Solar Forecast Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Load Insights corrects the raw PV forecast for snow cover (predicted from Open-Meteo weather) and for current conditions (measured MPPT output), feeds the corrected sun to the SOC planning, and exposes it as sensors, a usable-solar figure and an Energy dashboard solar forecast.

**Architecture:** A new pure module `insights/snow.py` holds the cover model, the measured check and the combination (`correct`). The coordinator fetches the weather once an hour, reads array geometry from the raw forecast entries, builds the corrected forecast beside the raw one and hands the corrected sun to `build_grid` / `_plan`, the raw sun to the thermal model, `sun_window` and `base_consumption`. Sensors and a new `energy.py` platform read the result from `InsightsData.solar`.

**Tech Stack:** Python 3.13, Home Assistant custom integration, Open-Meteo forecast API over HA's shared aiohttp session, the repo's own test runner (`tests/_load.py`, `run_main`).

**Spec:** `docs/specs/2026-12-02-corrected-solar-forecast.md` (commit 9e19a25)

## Global Constraints

- New logic lives in `insights/` (pure, no HA imports); anything needing `hass` goes in the layer above (repo AGENTS.md).
- No new requirements in `manifest.json`; HTTP via `homeassistant.helpers.aiohttp_client.async_get_clientsession`.
- Weather: Open-Meteo forecast API, hourly `snowfall`, `snow_depth`, `temperature_2m`, `global_tilted_irradiance` (per array tilt/azimuth), `past_days=3`, `forecast_days` = plan days + 1; fetched at most once an hour; last good fetch kept up to 6 h, after that the raw forecast passes through with `reason`.
- Snow model: pvlib `snow.coverage_nrel` form and defaults - new cover when hourly snowfall >= 1 cm; slides `0.197 x sin(tilt)` per hour when `temp_air > poa / -80`; cover 0 when ground snow depth < 1 cm and nothing falls. v1 uses the default sliding coefficient (no learning).
- Measured check: throttled hours never count (MPPT operation mode not `mppt_active`, or the PV-limited binary sensor on, or - fallback - SOC within 10 points of the planner's `full_soc`). Ratio against the forecast after `production_scale`. Cover reset: model cover < 0.2 and ratio < 0.3 and snow about (ground depth >= 1 cm, or any snowfall in the last 72 h) -> cover now = 1 - ratio; model cover > 0.2 and ratio > 0.8 -> cover 0. Conditions factor clamped to [0.3, 1.3], fading linearly to 1 over 6 h.
- Corrected sun -> `build_grid`, `_plan`/`plan_all`, the new outputs. Raw sun -> `_thermal_rooms`, `sun_window`, `base_consumption`. `production_scale` / derate options unchanged.
- Usable solar = per hour `pv_kwh - max(0, -net_kwh)` of `build_grid` run on the corrected sun (what the battery and house cannot take is cut).
- Load Insights never reads its own entry as a raw forecast.
- Non-English strings go on *Translations: to review* in `dev/TODO.md`.
- Tests: `python3 tests/run_all.py`; HA-layer tests with `../Dynamic_OCPP_EVSE/.venv/bin/python tests/ha/<file>.py`. Ask the owner before running tests (workspace rule); commit locally on `dev`, never push without the owner's word.
- Acceptance (owner): 2 Dec replay at ~10:40 local, rest-of-day corrected forecast within ±30 % of actual; the midnight view is reported, not judged.

## Review Focus

1. Hours with no forecast or forecast ~0 (night, horizon edges) must not divide by zero or enter the ratio - pinned in Task 2.
2. Weather series shorter than the forecast (API horizon < plan days): hours beyond it keep the last known cover, never raise - pinned in Task 1.
3. Two arrays with different tilt: cover computed and applied per array, then summed - pinned in Task 2.
4. The owner selects Load Insights itself as the dashboard's forecast: raw entries must exclude it, and with no raw entry left the correction is off with a reason - pinned in Task 4.
5. A restart mid-snow (no cache): first pass fetches with `past_days=3` and reaches the same cover as a warm run - pinned in Task 1 (cover is a pure function of the weather window).

---

### Task 1: Snow cover model

**Files:**
- Create: `custom_components/load_insights/insights/snow.py`
- Test: `tests/test_snow.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Weather: snowfall_cm: Dict[float, float]; snow_depth_m: Dict[float, float]; temp_c: Dict[float, float]; poa_wm2: Dict[float, float]` (hour key = local hour start timestamp, as `coordinator.floor_hour`)
  - `def parse_open_meteo(payload: dict, tz) -> Weather`
  - `def cover_series(weather: Weather, tilt_deg: float, hours: Sequence[float], start_cover: float = 0.0) -> Dict[float, float]` - cover 0..1 per hour key, walked in order over `hours`
  - constants `SNOWFALL_THRESHOLD_CM = 1.0`, `DEPTH_THRESHOLD_M = 0.01`, `SLIDING_COEFFICIENT = 0.197`, `SLIDE_M = -80.0`

- [ ] **Step 1: Write the failing tests** in `tests/test_snow.py` (pattern of `tests/test_solar.py`: `S = load("insights.snow")`, `run_main(globals())`):
  - `test_snowfall_over_threshold_covers_fully`: 1.2 cm in hour 0, cold and dark -> cover 1.0 at hours 0..3.
  - `test_light_snowfall_does_not_cover`: 0.5 cm, no prior cover -> 0.0.
  - `test_slides_at_pvlib_rate_when_warm_enough`: cover 1, tilt 30°, temp 2 °C, poa 300 -> after 1 h `1 - 0.197*0.5` (±1e-9), after 11 h 0.0 (clamped).
  - `test_no_slide_when_cold_and_dark`: temp -5, poa 0 -> stays 1.0 (`-5 > 0/-80` is false).
  - `test_bare_ground_clears`: cover 1 at start, depth 0.0, no snowfall -> 0.0.
  - `test_hours_past_the_weather_keep_last_cover` (Review Focus 2): weather for 4 h, 8 hours asked -> hours 4..7 equal hour 3, no exception.
  - `test_cold_start_matches_warm_run` (Review Focus 5): the same 72 h window walked from `start_cover=0` gives the same last-hour cover as two walks split at hour 36 with the first walk's end as `start_cover`.
  - `test_parse_open_meteo_keys_hours_locally`: a 3-hour payload (`hourly.time` ISO without offset, `timezone` field) -> keys equal `datetime(..., tzinfo=tz).timestamp()`; `snow_depth` in m, `snowfall` in cm.

- [ ] **Step 2: Run, expect FAIL** - `python3 tests/test_snow.py` -> ModuleNotFoundError / attribute errors.

- [ ] **Step 3: Implement** `Weather`, `parse_open_meteo`, `cover_series` per the constants above. Order of rules per hour: snowfall >= threshold -> 1.0; elif depth < threshold -> 0.0; elif `temp > poa / SLIDE_M` -> `max(0, cover - SLIDING_COEFFICIENT * sin(radians(tilt)))`; missing weather hour -> carry cover.

- [ ] **Step 4: Run, expect PASS** - `python3 tests/test_snow.py` -> `OK - 0 failure(s)`.

- [ ] **Step 5: Commit**
```bash
git add custom_components/load_insights/insights/snow.py tests/test_snow.py
git commit -m "Snow cover model for the solar forecast (pvlib coverage_nrel form)"
```

### Task 2: Measured check and the combined correction

**Files:**
- Modify: `custom_components/load_insights/insights/snow.py`
- Test: `tests/test_snow.py`

**Interfaces:**
- Consumes: Task 1 `Weather`, `cover_series`.
- Produces:
  - `@dataclass(frozen=True) class Array: tilt_deg: float; azimuth_deg: float; raw_kwh: Dict[float, float]` (one raw forecast entry)
  - `@dataclass(frozen=True) class Correction: hourly_kwh: Dict[float, float]; raw_kwh: Dict[float, float]; cover: Dict[float, float]; factor: float; ratio: Optional[float]; window_hours: int; cover_reset: Optional[str]; reason: Optional[str]` (`cover` = energy-weighted mean over arrays; `cover_reset` in `None | "covered" | "cleared"`)
  - `def measured_ratio(measured_kwh: Dict[float, float], forecast_kwh: Dict[float, float], throttled: Set[float], now_key: float, window: int = 3, floor_kwh: float = 0.05) -> Tuple[Optional[float], int]` - over the last `window` past hours with forecast >= floor and not throttled; None with fewer than 2 such hours
  - `def correct(arrays: Sequence[Array], weather: Optional[Weather], measured_kwh: Dict[float, float], throttled: Set[float], now_key: float, scale: float = 1.0) -> Correction`
  - constants `FADE_HOURS = 6`, `FACTOR_MIN = 0.3`, `FACTOR_MAX = 1.3`, `RESET_LOW = 0.3`, `RESET_HIGH = 0.8`, `CLEAR_COVER = 0.2`

- [ ] **Step 1: Write the failing tests:**
  - `test_ratio_skips_throttled_and_dark_hours` (Review Focus 1): forecast 0 at two hours, one throttled hour with measured 0 -> ratio from the remaining hours only; all hours dark -> `(None, 0)`.
  - `test_collapsed_output_under_snow_sets_cover`: model cover 0, snow depth 0.05 m, measured 0.1 of forecast for 3 h -> `cover_reset == "covered"`, next hour's cover 0.9, corrected next hour = raw x 0.1 (±1e-6, factor 1 after the reset).
  - `test_full_output_clears_modelled_cover`: model cover 1, measured = forecast -> `cover_reset == "cleared"`, corrected = raw.
  - `test_conditions_factor_fades_and_clamps`: no snow, measured 0.6 x forecast -> factor 0.6; hour +3 corrected = raw x 0.8; hour +6 = raw; measured 3x -> factor 1.3.
  - `test_ratio_is_against_the_scaled_forecast`: measured = 0.8 x raw, `scale=0.8` -> factor 1.0.
  - `test_two_arrays_with_their_own_tilt` (Review Focus 3): arrays at 10° and 60°, cover 1, warm and sunny for 2 h -> the 60° array's corrected kWh > the 10° array's share; `hourly_kwh` = per-array sum.
  - `test_no_weather_passes_raw_through`: `weather=None` -> `hourly_kwh == summed raw`, `reason == "no weather"`.

- [ ] **Step 2: Run, expect FAIL** - `python3 tests/test_snow.py`.

- [ ] **Step 3: Implement** `measured_ratio` and `correct`. In `correct`: per array, `cover_series` from the first weather hour to the last raw hour; summed modelled forecast for the window; ratio vs `scale x modelled`; apply the reset rules at `now_key` (re-walk `cover_series` from `now_key` with the reset `start_cover`); factor = ratio of measured to the cover-corrected scaled window, clamped; hour h ahead (h >= 0) gets `raw x (1 - cover) x (1 + (factor - 1) x max(0, 1 - h / FADE_HOURS))`; past hours keep `raw x (1 - cover)`.

- [ ] **Step 4: Run, expect PASS** - `python3 tests/test_snow.py` -> `OK`.

- [ ] **Step 5: Commit**
```bash
git add custom_components/load_insights/insights/snow.py tests/test_snow.py
git commit -m "Measured check: cover reset and fading conditions factor for the solar forecast"
```

### Task 3: 2 Dec replay (acceptance)

**Files:**
- Create: `tests/snow_replay.py` (a bench, not a `test_*` file)
- Create: `data/snow/2026-12-02-kozolec.json` (fetched inputs, kept for re-runs)

**Interfaces:**
- Consumes: Task 2 `Array`, `correct`, Task 1 `parse_open_meteo`.
- Produces: CLI `python3 tests/snow_replay.py fetch` (needs the Kozolec token in `../Load_Insights/data/ha.kozolec.hlevcek.com`: HA history of the two MPPT yield / power sensors, both `sensor.mppt_*_mppt_operation_mode`, the two Open-Meteo entries' `wh_hours` as recorded in the forecast sensors' attributes, and Open-Meteo's historical-forecast API for 29 Nov - 3 Dec at the entries' coordinates) and `python3 tests/snow_replay.py run` printing, for the midnight and the 10:40 view: raw day kWh, corrected day kWh, actual day kWh, rest-of-day corrected vs actual in %, PASS/FAIL against ±30 % for the 10:40 view.

- [ ] **Step 1: Write `fetch`**; verify the JSON holds 24 hourly MPPT values for 2 Dec and weather for 29 Nov - 3 Dec. If the recorded `wh_hours` of 2 Dec is no longer in HA (recorder ~10 days), use the forecast sensors' attribute history; record which in the JSON.
- [ ] **Step 2: Write `run`**; run it. Expected: the 10:40 line within ±30 %. If it fails, report the numbers to the owner before touching any constant (constants describing the world are measured, never tuned to one day).
- [ ] **Step 3: Check Home's PV history** for a snow event worth a second replay (spec, Validation): list days with Open-Meteo snowfall >= 1 cm at Home's location since its statistics start, and production < 30 % of the recorded forecast. Report the list; replay one only if the owner says so.
- [ ] **Step 4: Commit** with the printed result in the message body.
```bash
git add tests/snow_replay.py data/snow/2026-12-02-kozolec.json
git commit -m "2 Dec snow replay: <raw> -> <corrected> vs <actual> kWh, 10:40 view <x> %"
```

### Task 4: Coordinator wiring and options

**Files:**
- Modify: `custom_components/load_insights/const.py` (new keys)
- Modify: `custom_components/load_insights/coordinator.py:412-445` (pv split), `:757-785` (`_solar_forecast`), new methods
- Modify: `custom_components/load_insights/config_flow.py` (menu `solar`, `async_step_solar`)
- Modify: `custom_components/load_insights/translations/en.json`, `sl.json`
- Test: `tests/ha/test_solar_correction.py`

**Interfaces:**
- Consumes: Task 2 `Array`, `Correction`, `correct`; Task 1 `parse_open_meteo`.
- Produces:
  - const: `CONF_SOLAR_CORRECTION = "solar_correction"` (default True), `CONF_SOLAR_RAW_ENTRIES = "solar_raw_entries"`, `CONF_SOLAR_LIMIT_ENTITIES = "solar_limit_entities"`, `CONF_SOLAR_DEFAULT_TILT = "solar_default_tilt"` (default 30), `WEATHER_TTL_S = 3600`, `WEATHER_STALE_S = 6 * 3600`
  - `InsightsData.solar: Optional[Correction] = None`
  - `async def _raw_arrays(self, site, now) -> List[Array]` - entries = option `solar_raw_entries` or the dashboard's `site.solar_forecast_entries`, minus `self.config_entry.entry_id`; geometry from each entry's options (`declination` -> tilt, `azimuth`), fallback `solar_default_tilt`, azimuth 0
  - `async def _weather(self, lat, lon, arrays, now) -> Optional[Weather]` - cached per `(lat, lon)` for `WEATHER_TTL_S`, stale after `WEATHER_STALE_S`; `lat, lon` from the first raw entry's data/options (`latitude`, `longitude`), else `hass.config.latitude/longitude`
  - `async def _throttled_hours(self, entities, soc_history, full_soc, now) -> Set[float]` - no limit entities and no battery -> empty set (every hour counts)
  - `_solar_forecast` keeps returning the raw summed dict (unchanged contract)

- [ ] **Step 1: Write the failing HA test** `tests/ha/test_solar_correction.py` (pattern of `tests/ha/test_dashboard_solar_house.py`):
  - `test_own_entry_is_never_a_raw_source` (Review Focus 4): dashboard lists only Load Insights' entry -> `_raw_arrays` empty, `data.solar.reason == "no raw forecast"`, planning gets the raw (empty) sun.
  - `test_planning_gets_corrected_thermal_gets_raw`: stub weather with cover 1 -> `build_grid` and `plan_all` receive corrected sun, `_thermal_rooms`, `sun_window`, `base_consumption` receive raw (patch and capture their `pv` argument).
  - `test_option_off_passes_raw`: `solar_correction=False` -> planning receives raw.
  - `test_weather_failure_keeps_last_then_falls_back`: fetch raises at t0+1 h -> cached weather used; at t0+7 h -> raw with `reason == "weather stale"`.
- [ ] **Step 2: Run, expect FAIL** - `../Dynamic_OCPP_EVSE/.venv/bin/python tests/ha/test_solar_correction.py`.
- [ ] **Step 3: Implement.** In `_refresh`: compute the measured `sun` (kW per hour from `site.solar`) and `soc_history` before the grid; `raw = await self._solar_forecast(...)`; `corr = correct(arrays, weather, sun, throttled, floor_hour(now).timestamp(), scale=production_scale)` when the option is on, else a pass-through `Correction` with `reason="off"`; `pv_corr = corr.hourly_kwh`; pass `pv_corr` to `build_grid` and `_plan`'s `plan_all` call, `raw` to `sun_window`, `base_consumption` (split `_plan`'s `pv` parameter into `pv` and `pv_raw`) and `_thermal_rooms`. Wrap the correction in try/except like `_plan` (log, raw passes through). Options page `solar`: correction switch, raw entries (config-entry selector limited to solar-forecast domains), limit entities (entity selector, `sensor` + `binary_sensor`, multiple), default tilt (0-90°). en + sl strings; sl strings listed under *Translations: to review*.
- [ ] **Step 4: Run, expect PASS** - the HA test file, then `python3 tests/run_all.py` (`test_translations.py` must pass).
- [ ] **Step 5: Commit**
```bash
git add -A custom_components/load_insights tests/ha/test_solar_correction.py dev/TODO.md
git commit -m "Corrected solar forecast feeds the SOC planning; raw sun kept for rooms and sun window"
```

### Task 5: Sensors, usable solar and the Energy dashboard platform

**Files:**
- Modify: `custom_components/load_insights/sensor.py`
- Create: `custom_components/load_insights/energy.py`
- Modify: `custom_components/load_insights/insights/grid.py` (helper only)
- Modify: translations (entity names)
- Test: `tests/test_grid.py`, `tests/ha/test_solar_correction.py`

**Interfaces:**
- Consumes: Task 4 `InsightsData.solar`, `InsightsData.grid`.
- Produces:
  - `grid.usable_pv(g: GridForecast) -> Dict[float, float]` - per hour `max(0, h.pv_kwh - max(0, -h.net_kwh))` (on the series topology `pv_kwh` is already at the socket)
  - `class SolarForecastSensor` keys `solar_forecast_today`, `solar_forecast_today_remaining`, `solar_forecast_tomorrow`, `solar_forecast_d2`, `solar_forecast_d3`, `solar_forecast_d4` (kWh, ENERGY, state from `Correction.hourly_kwh` by local day) and `solar_forecast_power_now` (W, this hour's kWh x 1000); attributes on `solar_forecast_today`: `wh_hours` (ISO -> Wh, corrected), `raw_wh_hours`, `cover` (ISO -> 0..1), `factor`, `ratio`, `window_hours`, `cover_reset`, `weather_fetched`, `reason`
  - `class UsableSolarSensor` keys `usable_solar_today`, `usable_solar_tomorrow`, `usable_solar_d2..d4` (kWh), attribute `wh_hours`
  - `energy.py`: `async def async_get_solar_forecast(hass, config_entry_id) -> dict | None` returning `{"wh_hours": {iso: wh}}` from the coordinator's `data.solar.hourly_kwh`, None before the first pass

- [ ] **Step 1: Write the failing tests:**
  - `tests/test_grid.py::test_usable_pv_cuts_what_a_full_pack_cannot_take`: capacity 1 kWh, soc 90 %, pv 3 kWh in an hour, use 0.5 -> usable = 0.5 + charge taken (as `build` charges), never > pv, never < 0.
  - `tests/ha/test_solar_correction.py::test_sensors_split_by_local_day` and `::test_energy_platform_returns_corrected_wh_hours`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the helper, the two sensor classes (registered in `async_setup_entry` only when the site has a raw forecast, like `PLAN_ENTITIES`), and `energy.py`.
- [ ] **Step 4: Run, expect PASS** - the two test files and `python3 tests/run_all.py`.
- [ ] **Step 5: Commit**
```bash
git add -A custom_components/load_insights tests/test_grid.py tests/ha/test_solar_correction.py
git commit -m "Corrected solar forecast and usable solar sensors; Energy dashboard forecast platform"
```

### Task 6: Docs, TODO and deployment

**Files:**
- Modify: `AGENTS.md` (Where things are: `insights/snow.py` row; Priorities line: forecasting reopened for this, 2026-12-02)
- Modify: `dev/TODO.md` (new INS entry in section 2 with the replay numbers; section 3: learning the sliding coefficient)
- Modify: `custom_components/load_insights/manifest.json` (version)

- [ ] **Step 1: Write the docs and TODO entries**; commit.
```bash
git add AGENTS.md dev/TODO.md custom_components/load_insights/manifest.json
git commit -m "Docs and TODO for the corrected solar forecast"
```
- [ ] **Step 2: Ask the owner to push `dev`** (deploys both sites; he allowed both on 2026-12-02 once local tests and the replay pass). After the install: check both cores' logs for Load Insights errors, read `sensor.*_solar_forecast_today` attributes on Kozolec (`reason` None, `weather_fetched` recent), note the result in `HA_Configs/kozolec/NOTES.md` and `HA_Configs/home/NOTES.md`.
- [ ] **Step 3: Tell the owner** how to pick Load Insights as the PV source's forecast in the Energy dashboard (optional; Load Insights keeps reading Open-Meteo through its own raw-entries option).
