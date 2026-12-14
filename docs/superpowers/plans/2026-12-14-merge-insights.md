# Merge Load Insights into Load Juggler - Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One integration `load_juggler` (3.0.0) in which the hub is the site entry and loads, inverters and the two Insights parts are its optional children, and which moves every existing `dynamic_ocpp_evse` and `load_insights` config entry, with its entities, devices and stored data, at the first start.

**Architecture:** Load Juggler's package is renamed to `custom_components/load_juggler/`; Load Insights arrives with its git history under `insights/` (pure code in `insights/core/`) and is split along its two runtimes into the child entry types `detection` (`DetectionRunner`) and `forecasts` (`InsightsCoordinator`), which find each other through the hub's runtime. The hub gains the site settings both used to keep (site type, one grid meter), inverter entries gain Load Insights' readings, and Load Juggler reads Insights' figures directly. A `migration.py` module imports the old entries one at a time through the config flow's import source; each new entry finishes its own move (registry, stores, Energy preferences) in `async_setup_entry` before its platforms start.

**Tech Stack:** Python 3.14, Home Assistant 2026.8+, pytest + pytest-homeassistant-custom-component (Load Juggler's suite), Load Insights' plain-Python test runner (`run_all.py`).

**Spec:** `docs/superpowers/specs/2026-12-14-merge-insights-design.md`

> **Superseded 2026-12-14 (the owner): the domain stays `dynamic_ocpp_evse`.** Home Assistant's Marketplace
> refuses an update whose release changes an installed repository's domain, and uninstalling is refused while
> config entries exist (core #197217); stage 0 also showed the new domain is never loaded on its own. So
> Load Juggler's 2.x entries migrate in place (`async_migrate_entry`), only the `load_insights` entry is
> imported (after Home Assistant has started), and only `load_insights.*` service names are aliased. Wherever
> this document says `load_juggler` as a domain, read `dynamic_ocpp_evse`. The rename is parked as Gitea #56.

## Global Constraints

- Domain `load_juggler`; the old domains are `dynamic_ocpp_evse` and `load_insights` (constants `LEGACY_JUGGLER_DOMAIN`, `LEGACY_INSIGHTS_DOMAIN`).
- Manifest version 3.0.0; config entries version 3, minor 1.
- `hacs.json` domains `["load_juggler"]`, filename `load-juggler.zip`, homeassistant `2026.8.0`. One integration folder per release, never two.
- Entity ids never change. Juggler unique ids never change; Insights unique ids change only by the old entry id becoming the new part's entry id, plus `soc_target` → `max_soc`, `soc_minimum` → `min_soc` for an entry that never had them.
- Device registry ids never change, except Load Insights' devices that held only forecasts (removed once empty).
- At most one `detection` and one `forecasts` entry per Home Assistant, each under a hub.
- A hub runs the control cycle and creates control entities only while it has a load, or an inverter whose battery it controls.
- Load Juggler's control reads the same values after the import as before: a control sensor changes only where the inverter merge's statistics show the same house figure (mean difference ≤ 2 % of the mean, ≥ 288 common 5-minute rows).
- Nothing old is removed before its copy exists; every import step can run again and skips what is done.
- Old service names (with their old fields) and the `charger_priority` attribute work until 3.2.0.
- Load Insights' pure code stays stdlib only (it runs without Home Assistant in its tests). No new dependencies.
- Work happens on the branch `merge-insights`. Never push it, and never push `dev`, until the rollout stage says so.
- Every UI string written or changed in Slovenian goes on the *Translations: to review* list at the end of `dev/TODO.md`.

## Review Focus

1. A legacy entry the user had disabled before the update: the new entry is created disabled too, and its entities and devices are not re-enabled (Tasks 12 and 13).
2. An entity id the user changed by hand (e.g. `sensor.my_battery_max`): kept exactly, also through the `soc_target` → `max_soc` rename (Task 13).
3. The old integration still installed and setting up its entries at the same start: no second entity, no `_2` ids, the old entry ends up removed (Task 13).
4. A site with two hubs: each child lands on its own hub's new entry, and the Insights parts on the hub whose grid meter is the dashboard's (Task 12).
5. A restart halfway through an import: the next start finishes it and loses nothing (Task 13).

---

### Task 1: Rename the domain

**Files:**
- Move: `custom_components/dynamic_ocpp_evse/` → `custom_components/load_juggler/` (`git mv`)
- Modify: `custom_components/load_juggler/const/common.py`, `manifest.json`, `services.yaml`, `frontend/load-juggler-priorities-card.js`, `__init__.py` (`CARD_URL`), `engine/auto_detect.py` (notification id), `hacs.json`, `.gitea/workflows/GiteaRelease.yml` (env block), `RELEASE_NOTES.md`, every file under `dev/tests/` that imports or patches `custom_components.dynamic_ocpp_evse`
- Test: the whole existing suite

**Interfaces:**
- Produces: `const.common.DOMAIN = "load_juggler"`, `LEGACY_JUGGLER_DOMAIN = "dynamic_ocpp_evse"`, `LEGACY_INSIGHTS_DOMAIN = "load_insights"`.

- [ ] **Step 1: Move the folder and replace the literals.** `git mv`, then replace `dynamic_ocpp_evse` with `load_juggler` in code, tests, `services.yaml`, the card's `const DOMAIN`, `CARD_URL` (`/load_juggler/load-juggler-priorities-card.js`) and the grid-inversion notification id. Leave the string alone in `docs/` history and in comments that describe the past. `hacs.json` and the workflow env per Global Constraints (`COMPONENT: load_juggler`, `ZIP: load-juggler.zip`). Manifest version 3.0.0, `integration_type` "hub"; open a `## 3.0.0` section in `RELEASE_NOTES.md`.
- [ ] **Step 2: Check nothing still names the old domain in code.** Run: `grep -rn "dynamic_ocpp_evse" custom_components dev/tests` - Expected: only the `LEGACY_JUGGLER_DOMAIN` definition.
- [ ] **Step 3: Run the suite.** Run: `.venv/bin/pytest dev/tests/ -q` - Expected: all pass (same count as on `dev`).
- [ ] **Step 4: Commit** - `git commit -m "Rename the domain to load_juggler (3.0.0)"`

### Task 2: Bring Load Insights in, with its history

**Files:**
- Create (by subtree): `insights_import/`, then moved:
  - `custom_components/load_juggler/insights/` ← `custom_components/load_insights/*` except `insights/`
  - `custom_components/load_juggler/insights/core/` ← `custom_components/load_insights/insights/*`
  - `dev/tests/insights/` ← `tests/*`; `dev/tests/insights/ha/` ← `tests/ha/*`
  - `docs/insights/` ← `docs/*`, `dashboard/`, `dev/TODO.md` (as `docs/insights/decisions.md`)
- Delete from the import: Load Insights' `.gitea/`, `hacs.json`, `manifest.json`, `README.md`, `CLAUDE.md`
- Modify: `insights/const.py` (`DOMAIN` and `JUGGLER_DOMAIN` from `..const.common.DOMAIN`), every relative import in `insights/` that named `.insights.` (now `.core.`), `dev/tests/insights/_load.py`, `dev/tests/conftest.py`, `.gitignore` (`data/`)
- Test: `dev/tests/insights/run_all.py`

**Interfaces:**
- Produces: packages `custom_components.load_juggler.insights` (not yet wired) and `custom_components.load_juggler.insights.core` (pure). `dev/tests/insights/_load.load("core.profile")` returns the pure module without running any `__init__.py`.

- [ ] **Step 1: Import with history.** Run: `git subtree add --prefix=insights_import /Users/anzek/Projects/Load_Insights dev` - Expected: one merge commit; Load Insights' commit hashes stay valid.
- [ ] **Step 2: Arrange the files** with `git mv` per the Files block and fix imports (`from .insights.x` → `from .core.x` inside `insights/`). `_load.py`: stub packages `custom_components`, `custom_components.load_juggler`, `custom_components.load_juggler.insights` (each with its `__path__`), import `custom_components.load_juggler.insights.{name}`; `ROOT` is the repo root. Every `load("insights.x")` → `load("core.x")`. Delete the two byte-compare tests (`test_load_juggler_carries_this_module_verbatim` in `test_phases.py` and `test_model.py`).
- [ ] **Step 3: Keep pytest away from the plain-Python tests.** `dev/tests/conftest.py`: `collect_ignore_glob = ["insights/*"]`.
- [ ] **Step 4: Bench data.** A gitignored symlink `data -> /Users/anzek/Projects/Load_Insights/data` at the repo root.
- [ ] **Step 5: Run both suites.** Run: `.venv/bin/python dev/tests/insights/run_all.py` - Expected: `OK - 0 failure(s)`. Run: `.venv/bin/pytest dev/tests/ -q` - Expected: same count as after Task 1.
- [ ] **Step 6: Commit** - `git commit -m "Move Load Insights into insights/ and its tests into dev/tests/insights/"`

### Task 3: One copy of the shared code, one CI run

**Files:**
- Delete: `insights/core/phases.py`, `insights/core/model.py`, `insights/sections.py`, both `_register_card`/`_ensure_lovelace_resource` pairs
- Create: `frontend.py`
- Modify: importers of the deleted modules, `dev/tests/insights/run_all.py` (also runs `ha/*.py` when `homeassistant` imports), `.gitea/workflows/GiteaRelease.yml` (`TEST_CMD`), `manifest.json` (dependencies energy, frontend, http, recorder; after_dependencies ocpp, lovelace, workday), AGENTS notes about the copies
- Test: both suites

**Interfaces:**
- Produces: `frontend.async_register_cards(hass, files: list[str]) -> None` - serves each file at `/load_juggler/<file>` and keeps it a Lovelace resource (`?v=<sha1[:10]>`).

- [ ] **Step 1: Remove the copies** and import the single ones (`phases.py`, `energy_prefs.py` at the package root, `config_flow/sections.py`).
- [ ] **Step 2: CI.** `TEST_CMD: pytest dev/tests/ -v && python dev/tests/insights/run_all.py`.
- [ ] **Step 3: Check no copy is left.** Run: `grep -rln "VERBATIM copy\|hand-kept copy\|A copy of Load Insights" custom_components` - Expected: nothing.
- [ ] **Step 4: Run both suites.** Expected: all pass.
- [ ] **Step 5: Commit** - `git commit -m "One copy of phases, energy prefs, form sections and the card registration; one CI run"`

### Task 4: The hub as the site

**Files:**
- Modify: `const/hub.py`, `config_flow/schemas.py` (`_build_hub_grid_schema`), `config_flow/helpers.py` (`_grid_meter_suggestion`), `engine/hub_calculation.py`, `engine/readers.py`, `calculations/target_calculator.py` (`_calculate_grid_limit`), `number.py` (breaker-derived slider), `sensor.py` (hub coordinator start), the other platform files (hub control entities), `registry.py`, `__init__.py` (load setup reloads a hub that had no control), `translations/*.json` (issue `breaker_rating_missing`, the new fields)
- Test: `dev/tests/test_hub_site.py`

**Interfaces:**
- Produces:
  - `CONF_SITE_TYPE = "site_type"`, `SITE_TYPE_GRID_TIED = "grid_tied"`, `SITE_TYPE_OFF_GRID = "off_grid"`; `CONF_GRID_METER_DEVICE = "grid_meter_device"` (device id); `CONF_GRID_TOTAL_POWER_ENTITY_ID = "grid_total_power_entity_id"`.
  - `CONF_MAIN_BREAKER_RATING` optional; `None` means unknown.
  - `registry.hub_has_control(entries, hub_entry_id) -> bool` - a `load` child, or an `inverter` child with feature `battery_control`.
  - `readers.phases_from_total(power_w: float, voltage: float, phase_count: int) -> PhaseValues` - import: `P/V` on every phase; export: `P/(n·V)` on each of n phases.

- [ ] **Step 1: Write the failing tests.**

```python
def test_empty_breaker_gives_the_loads_no_grid_share(): ...      # SiteContext(main_breaker_rating=None) -> grid limit 0 on A, B, C
async def test_empty_breaker_with_a_load_raises_breaker_rating_missing(hass, hub_without_breaker_with_plug): ...
async def test_new_hub_takes_site_type_and_grid_meter_from_the_dashboard(hass, energy_prefs_with_grid): ...
def test_grid_total_import_is_the_worst_case_on_every_phase():
    assert phases_from_total(6900, 230, 3) == PhaseValues(30.0, 30.0, 30.0)
def test_grid_total_export_is_spread_over_the_phases():
    assert phases_from_total(-6900, 230, 3) == PhaseValues(-10.0, -10.0, -10.0)
async def test_off_grid_comes_from_the_setting_not_from_missing_cts(hass, grid_tied_hub_without_cts_with_total): ...
async def test_hub_without_loads_runs_no_cycle_and_has_no_control_entities(hass, bare_hub): ...
async def test_adding_the_first_load_reloads_the_hub_and_starts_the_cycle(hass, bare_hub): ...
```

- [ ] **Step 2: Run them.** Run: `.venv/bin/pytest dev/tests/test_hub_site.py -v` - Expected: FAIL.
- [ ] **Step 3: Implement.** `is_off_grid` = `site_type == off_grid` or the generator flag or the grid lost (`hub_calculation.py:510` no longer infers it from missing CTs). A grid-tied hub with no per-phase readings and a total sensor uses `phases_from_total`, n = the site's phase count from its inverters, else 3. Breaker `None`: the grid half of `_calculate_grid_limit` is 0; the number slider falls back to its own range. The new-hub form starts with the breaker empty and site type, grid meter and grid total filled from the dashboard (`_fill_empty`). The hub coordinator and the hub's control entities exist only while `hub_has_control`.
- [ ] **Step 4: Run them, then the suite.** Expected: PASS; the existing suite unchanged (existing fixtures set a breaker and site type).
- [ ] **Step 5: Commit** - `git commit -m "Hub as the site: site type, one grid meter, grid total, optional breaker, no cycle without control"`

### Task 5: The Insights parts as children of the hub

**Files:**
- Create: `insights/runtime.py`, `binary_sensor.py` (top level)
- Modify: `const/common.py`, `config_flow/flow.py`, `insights/config_flow.py`, `insights/__init__.py`, `insights/coordinator.py`, `insights/detection.py`, `insights/const.py`, `__init__.py`, `sensor.py`, `number.py`, `button.py`
- Test: `dev/tests/test_insights_parts.py`

**Interfaces:**
- Produces:
  - `ENTRY_TYPE_DETECTION = "detection"`, `ENTRY_TYPE_FORECASTS = "forecasts"`; both carry `CONF_HUB_ENTRY_ID`.
  - `insights.runtime.InsightsSite` (attributes `detection: DetectionRunner | None`, `forecasts: InsightsCoordinator | None`), `insights.runtime.site_of(hass, hub_entry_id) -> InsightsSite` (kept in the hub's `hass.data` bucket).
  - `insights.config_flow.DetectionOptionsFlow` (pages detection, naming*, reset_detection) and `ForecastsOptionsFlow` (inputs, input_links, suggested_inputs, plan, solar, heat); `DETECTION_KEYS`, `FORECASTS_KEYS`, `SITE_KEYS` - the option keys of each (Load Insights' `grid_device` and `grid_*` keys are `SITE_KEYS`; `inverters` goes to the inverter entries, Task 6).
  - `insights.async_setup_part(hass, entry)`, `async_unload_part`, `async_remove_part`; `insights.async_setup_component_parts(hass)` (card registration, services, rename listener), called from `__init__.async_setup`.
  - Abort reasons `already_configured_detection`, `already_configured_forecasts`, `no_energy_dashboard`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_both_parts_are_offered_and_need_a_hub(hass, hub_entry): ...
async def test_a_second_part_of_a_kind_aborts(hass, hub_entry, detection_entry): ...
async def test_a_part_needs_an_energy_dashboard(hass, hub_entry): ...
async def test_forecasts_works_without_detection(hass, hub_entry, energy_prefs_with_grid): ...
async def test_detection_works_without_forecasts(hass, hub_entry, energy_prefs_with_grid): ...
async def test_with_both_the_forecast_uses_the_named_loads(hass, hub_entry, energy_prefs_with_grid): ...
def test_options_pages_are_split():
    assert set(menu_of(DetectionOptionsFlow)) >= {"detection", "naming", "reset_detection"}
    assert set(menu_of(ForecastsOptionsFlow)) >= {"inputs", "input_links", "suggested_inputs", "plan", "solar", "heat"}
    assert not {"grid", "inverters"} & (set(menu_of(DetectionOptionsFlow)) | set(menu_of(ForecastsOptionsFlow)))
def test_every_option_key_belongs_to_exactly_one_part():  # every CONF_* of insights/const.py
    ...
async def test_insights_reads_the_grid_meter_from_the_hub(hass, hub_entry_with_grid_meter, energy_prefs_with_grid): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** The parts are chosen on the first setup step like the other children (hub picked the usual way). The coordinator and the runner register themselves in `site_of(...)` and look each other up there (the coordinator's named-load reads, the runner's forecast reads). Load Insights' grid meter is the hub's `CONF_GRID_METER_DEVICE`, falling back to the dashboard's grid meter as today. Top-level platform files and `async_setup_entry` / unload / remove dispatch the two types to `insights.*`.
- [ ] **Step 4: Run them, then both suites.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Insights load detection and forecasts as children of the hub"`

### Task 6: Inverter entries carry Load Insights' readings

**Files:**
- Modify: `const/inverter.py`, `engine/fleet.py`, `engine/readers.py`, `config_flow/options.py` and `schemas.py` (inverter pages), `insights/coordinator.py`, `insights/detection.py`, `insights/runtime.py`, `translations/*.json` (issue `inverter_readings_differ`)
- Test: `dev/tests/test_inverter_readings.py`

**Interfaces:**
- Produces:
  - `CONF_INVERTER_READINGS_ONLY = "inverter_readings_only"` (bool), `CONF_INSIGHTS_READINGS = "insights_readings"` (Load Insights' inverter dict - `topology`, `power`/`power_a..c`, `current_a..c`, `voltage_a..c`, `grid_*` - stored only while it differs from the entry's own description).
  - `TOPOLOGY_SERIES ⇔ inverter_input_is_grid True`, `TOPOLOGY_PARALLEL ⇔ False`.
  - `insights.runtime.site_inverters(hass, hub_entry_id) -> list[dict]` - each inverter entry in Load Insights' old dict shape: `CONF_INSIGHTS_READINGS` when present, else built from the entry's output/input fields (unit from the sensor), its `inverter_input_is_grid`, and the device of its output sensor, completed with the power/current/voltage found beside them by `phases.match_meter_entities`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_readings_only_inverter_is_left_out_of_control(hass, hub_with_readings_only_inverter): ...
async def test_insights_reads_a_merged_inverter_in_its_old_shape(hass, home_shaped_inverter): ...
    # SolarEdge: output currents a/b/c + ac_power -> {"device": ..., "power": ..., "current_a": ..., "voltage_a": ..., "topology": "parallel"}
async def test_insights_keeps_its_own_readings_when_they_differ(hass, sean_shaped_inverter_with_insights_readings): ...
def test_series_is_input_is_grid(): ...
async def test_choosing_one_description_drops_the_other_and_the_repair(hass, sean_shaped_inverter_with_insights_readings): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** `fleet` skips readings-only members. Load Insights' coordinator and runner take their inverter list from `site_inverters` instead of `options["inverters"]`. The inverter's options flow shows Load Insights' readings and, while `CONF_INSIGHTS_READINGS` is set, a page to keep one description (the other is dropped and `inverter_readings_differ_<entry_id>` deleted).
- [ ] **Step 4: Run them, then both suites.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Inverter entries carry Load Insights' readings; readings-only inverters"`

### Task 7: Insights services, Energy platform, repairs, diagnostics, cards, translations

**Files:**
- Modify: `services.yaml`, `translations/en.json`, `translations/sl.json`, `insights/__init__.py` (services under `DOMAIN`), `insights/autonaming.py` (`component.{DOMAIN}.exceptions...`), `insights/sensor.py` (integration link), `insights/frontend/*.js` → `frontend/` (literals `load_juggler`)
- Create: `diagnostics.py`, `repairs.py`, `energy.py` at the top level, dispatching by entry type
- Test: `dev/tests/test_insights_parts.py` (extend), `dev/tests/test_translations_merged.py`

**Interfaces:**
- Produces: services `load_juggler.reset_detection`, `name_load`, `backfill_statistics`, `profile_passes` (they find the detection part); `energy.async_get_solar_forecast(hass, config_entry_id)` answering for the forecasts part.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_insights_services_are_under_load_juggler(hass, both_parts): ...
async def test_solar_forecast_platform_answers_for_the_forecasts_part(hass, both_parts): ...
def test_the_options_flows_share_no_step_id():  # Juggler, Detection, Forecasts flows pairwise disjoint
    ...
def test_every_insights_step_has_an_english_and_a_slovenian_title(): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** A colliding Load Insights step id (at least `overview`) becomes `insights_<id>` in its flow and translations. Entity translation keys keep their text. The cards are served from `/load_juggler/<file>`; their JS uses `load_juggler` (`callService`, the `integration:` selector filter, the integration page link); element names stay. Changed Slovenian strings go on the review list.
- [ ] **Step 4: Run them, then both suites.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Insights services, Energy platform, repairs, diagnostics, cards and translations under load_juggler"`

### Task 8: Devices

**Files:**
- Modify: `insights/sensor.py`, `insights/binary_sensor.py`, `insights/__init__.py` (part devices)
- Test: `dev/tests/test_insights_devices.py`

**Interfaces:**
- Produces:
  - Part devices: identifiers `(DOMAIN, part_entry_id)`, `via_device_id` the hub's device.
  - `insights.sensor.attach_to_source(hass, entity, source_entity_id, own_key, name, model) -> None` - sets `entity.device_entry = async_entity_id_to_device(hass, source_entity_id)`; without a device, `_attr_device_info` = the part's own child device as today.
  - The source of each forecast: a dashboard device's `stat_consumption` sensor; a heat device's source sensor; a base load's meter sensor. Named loads keep `_child_device` in the detection part.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_a_dashboard_device_forecast_is_on_the_plug_device(hass, shelly_plug_on_the_dashboard): ...
async def test_a_named_load_forecast_is_on_its_detection_device(hass, named_load_on_the_dashboard): ...
async def test_a_template_sensor_forecast_gets_a_device_of_its_own(hass, template_device_on_the_dashboard): ...
async def test_no_device_is_created_or_claimed_for_an_attached_forecast(hass, shelly_plug_on_the_dashboard): ...
    # the Shelly device's config_entries unchanged; device count unchanged
async def test_part_devices_hang_under_the_hub_device(hass, both_parts): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** per the Interfaces block; site-wide sensors (house forecast, Max/Min SOC, solar) on the forecasts part's device.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Forecasts on the device of the sensor they forecast"`

### Task 9: Load Juggler reads Insights' figures directly

**Files:**
- Create: `insights/figures.py`
- Modify: `engine/readers.py`, `engine/hub_calculation.py` (pacing, early start, SG Ready), `engine/load_builders.py` (room / rate), `control/inverter.py` (Normal SOC ceiling)
- Test: `dev/tests/test_direct_link.py`

**Interfaces:**
- Produces:
  - `insights.figures.Figures` (frozen dataclass): `max_soc: float | None`, `daily_excess_kwh: float | None`, `production_end: datetime | None`, `next_full_charge: datetime | None`, `house_forecast_w: list[tuple[datetime, float]]`, `room_kwh: dict[str, float]`, `rate_kw: dict[str, float]` (keyed by dashboard statistic id), `computed_at: datetime`.
  - `insights.figures.figures(hass, hub_entry_id) -> Figures | None` - None without a loaded forecasts part or when `computed_at` is older than 2 h.
  - `insights.figures.load_key(hass, load_entry) -> str | None` - the dashboard device whose sensor shares the load's device (or a named load's statistic).
  - `readers.read_figure(hass, entry, conf_key, pick: Callable[[Figures], Any])` - the entity field when set, else the figure, else `_UNAVAILABLE`.
  - Fields read this way: `CONF_SOC_LIMIT_NORMAL_ENTITY_ID` (max_soc), `CONF_PACING_ENERGY_ENTITY_ID` (daily_excess_kwh), `CONF_PACING_HORIZON_ENTITY_ID` (production_end), `CONF_FORECAST_EXCESS_FULL_ENTITY_ID` (next_full_charge), `CONF_EARLY_ROOM_ENTITY_ID` / `CONF_EARLY_RATE_ENTITY_ID` (room_kwh / rate_kw at `load_key`), `CONF_SG_HOUSE_FORECAST_ENTITY_ID` (house_forecast_w).

- [ ] **Step 1: Write the failing tests.**

```python
async def test_an_empty_field_reads_the_forecasts_part(hass, hub_with_forecasts_and_pacing_load): ...
async def test_a_set_field_wins(hass, hub_with_forecasts_and_pacing_load): ...
async def test_stale_figures_count_as_unreadable(hass, hub_with_forecasts_and_pacing_load, freezer): ...
async def test_no_forecasts_part_counts_as_unreadable(hass, hub_with_pacing_load): ...
async def test_a_loads_room_resolves_through_its_device(hass, plug_load_on_the_dashboard): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** `InsightsCoordinator` builds `Figures` from its data at each refresh; `figures()` reads it through `site_of`. Each listed read goes through `read_figure`.
- [ ] **Step 4: Run them, then the suite.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Load Juggler reads Insights' figures directly; entity fields override"`

### Task 10: The major-version renames

**Files:**
- Modify: `services.yaml`, `insights/__init__.py` (service schemas), the Effective Priority sensor (`entities/load_sensors.py`), `translations/*.json`, the priorities card if it reads `charger_priority`
- Test: `dev/tests/test_renames.py`

**Interfaces:**
- Produces: `load_juggler.name_load` (and any Load Insights service taking them) with fields `pair_id` (was `signature_id`) and `signature_id` (was `load_id`); attribute `load_priority` beside `charger_priority` (`# remove in 3.2.0`).

- [ ] **Step 1: Write the failing tests.**

```python
async def test_name_load_takes_pair_id_and_signature_id(hass, detection_part_with_a_pair): ...
async def test_effective_priority_publishes_load_priority_and_charger_priority(hass, hub_with_plug): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Service fields pair_id/signature_id; load_priority attribute"`

### Task 11: The old settings shapes (`legacy/`)

**Files:**
- Create: `legacy/__init__.py`, `legacy/juggler.py`, `legacy/insights.py`
- Modify: `__init__.py` (`async_migrate_entry` keeps only version 3 steps), `config_flow/flow.py` (`VERSION = 3`, `MINOR_VERSION = 1`), `insights/__init__.py` (`_migrate_plan`, `migrate_inputs` no longer run at setup), `dev/tests/test_charger_legs.py`
- Test: `dev/tests/test_legacy_shapes.py`

**Interfaces:**
- Produces:
  - `legacy.juggler.upgrade(data, options, version, minor) -> tuple[dict, dict]` - today's chain to the 2.12 shape, on copies (takes `hass` first only if a step turns out to read state).
  - `legacy.juggler.to_v3(data, options) -> tuple[dict, dict]` - a hub gets `site_type`: off_grid when it has no grid current sensor or `grid_input_is_generator`, else grid_tied; `grid_meter_device` and `grid_total_power_entity_id` stay unset (the import fills the grid meter).
  - `legacy.insights.upgrade(options) -> dict` - `migrate_inputs` and the `forecast_exclude` → `plan_exclude_max` move.
  - `legacy.insights.split(options) -> InsightsSplit` (`site`, `inverters`, `detection`, `forecasts`, by `SITE_KEYS` / `DETECTION_KEYS` / `FORECASTS_KEYS`).
  - `legacy.insights.async_seed_chargers(hass, options) -> dict`; `legacy.insights.PLAN_RENAMES = {"soc_target": "max_soc", "soc_minimum": "min_soc"}`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_a_minor_3_hub_reaches_the_12_shape(): ...
def test_a_charger_entry_becomes_a_load(): ...
def test_upgrade_is_idempotent_at_12(): ...
def test_a_hub_with_cts_is_grid_tied(): ...
def test_a_hub_without_cts_is_off_grid(): ...
def test_a_generator_hub_is_off_grid():   # Kozolec: phase A = generator current, grid_input_is_generator
    _, opts = juggler.to_v3({"entry_type": "hub", "phase_a_current_entity_id": "sensor.generator_current_l1"}, {"grid_input_is_generator": True})
    assert opts["site_type"] == "off_grid"
def test_forecast_exclude_moves_to_plan_exclude_max(): ...
def test_legacy_device_state_sensors_become_inputs(): ...
def test_split_puts_every_option_in_exactly_one_part(): ...   # a dev-shape options dict copied from a site diagnostics dump
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** by moving the code, not rewriting its rules.
- [ ] **Step 4: Run them and the suite.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Keep the 2.x and Load Insights settings upgrades in legacy/ for the import"`

### Task 12: Import the old entries

**Files:**
- Create: `migration.py`, `migration_inverters.py` (pure)
- Modify: `__init__.py` (`async_setup` starts the import), `config_flow/flow.py` (`async_step_import` handles a `legacy` payload), `translations/*.json`
- Test: `dev/tests/test_migration_import.py`, `dev/tests/test_migration_inverters.py`

**Interfaces:**
- Consumes: Task 11's functions; Task 6's constants.
- Produces:
  - `migration.legacy_entries(hass) -> list[ConfigEntry]` - `dynamic_ocpp_evse` entries ordered hub, load, group, inverter (no type counts as hub, `charger` as load), then the `load_insights` entry; ignored entries listed apart.
  - `migration.async_import_all(hass) -> dict[str, str]` - old entry id → new entry id (the Load Insights id maps to its forecasts part); started once from `async_setup` with `hass.async_create_task`.
  - New entry data carries `migrated_from = {"domain", "entry_id", "was_disabled"}`.
  - `migration.insights_hub(hass, hubs, prefs) -> str | None` - the hub whose grid meter is the dashboard's grid meter, else the only hub, else the first.
  - `migration_inverters.house_rows(description, stats, grid_rows, voltage) -> dict[str, float]` - per 5-minute row: the output alone when input is grid / series, else grid + output (amps × voltage).
  - `migration_inverters.agree(a: dict[str, float], b: dict[str, float]) -> bool` - ≥ 288 common rows and mean |a − b| ≤ 2 % of mean |a|.
  - `migration_inverters.pair(insights_inverters, inverter_entries, device_of) -> list[tuple[dict, str | None]]` - only with only, else by device.
  - `migration.async_merge_inverter(hass, entry_data, insights_inv, hub_voltage) -> dict` - same point: one set; differing and `agree`: the description whose output is on the inverter's own device with the fuller readings; otherwise `CONF_INSIGHTS_READINGS` kept and issue `inverter_readings_differ_<entry_id>`. Statistics: `statistics_during_period`, period 5minute, type mean, the last 3 days.

- [ ] **Step 1: Write the failing tests** (patch `custom_components.load_juggler.async_setup_entry` to return True, so only entries are checked):

```python
async def test_one_new_entry_per_old_entry_in_order(hass, two_hub_legacy_site): ...
async def test_each_child_points_at_its_own_hubs_new_entry(hass, two_hub_legacy_site): ...
async def test_the_insights_parts_go_to_the_hub_of_the_dashboards_grid_meter(hass, two_hub_legacy_site): ...
async def test_old_entries_are_disabled_not_removed(hass, two_hub_legacy_site): ...
async def test_an_old_entry_the_user_had_disabled_gives_a_disabled_new_entry(hass, legacy_site): ...
async def test_running_the_import_twice_creates_nothing_new(hass, legacy_site): ...
async def test_a_discovered_charger_keeps_its_unique_id_in_the_new_domain(hass, legacy_site): ...
async def test_an_insights_only_site_gets_a_hub_with_no_breaker_and_no_control(hass, insights_only_legacy_site): ...
async def test_the_insights_entry_splits_into_detection_and_forecasts(hass, legacy_site): ...
async def test_settings_arrive_in_the_v3_shape(hass, minor_4_legacy_site): ...
async def test_same_point_inverters_merge(hass, home_shaped_legacy_site): ...
async def test_agreeing_inverters_merge_to_the_inverters_own_output(hass, sean_shaped_legacy_site_with_statistics): ...
async def test_disagreeing_inverters_keep_both_and_raise_inverter_readings_differ(hass, sean_shaped_legacy_site_with_bad_statistics): ...
async def test_too_few_statistics_keep_both(hass, sean_shaped_legacy_site_one_hour): ...
async def test_an_unpaired_insights_inverter_becomes_readings_only(hass, legacy_site_with_extra_insights_inverter): ...
```

```python
def test_agree_needs_a_day_of_rows():
    a = {str(i): 1000.0 for i in range(287)}
    assert agree(a, dict(a)) is False
def test_agree_at_two_percent():
    a = {str(i): 1000.0 for i in range(300)}
    assert agree(a, {k: 1019.0 for k in a}) and not agree(a, {k: 1021.0 for k in a})
def test_load_port_and_grid_plus_output_give_the_same_house(): ...   # input-is-grid vs parallel description on Dom-shaped rows
```

  The legacy fixtures build `MockConfigEntry(domain="dynamic_ocpp_evse", version=2, minor_version=...)` and `MockConfigEntry(domain="load_insights", version=1)` entries, shaped after the sites' diagnostics of 14.12.; statistics through `recorder` `async_import_statistics` in the test recorder.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** spec 6.2 steps 1-3: per old entry, skip if a new entry's `migrated_from.entry_id` names it; else note `was_disabled`, disable it, upgrade (`legacy.*`), map `hub_entry_id`, carry `unique_id` (old domain prefix and hub ids replaced), create through `flow.async_init(DOMAIN, context={"source": SOURCE_IMPORT}, data={"legacy": ...})`. The Load Insights entry: `insights_hub` (or a new hub from the dashboard and its site keys, breaker empty), `async_merge_inverter` per pair, then a detection and a forecasts entry from `split`.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Import the dynamic_ocpp_evse and load_insights entries; split Insights; merge inverters"`

### Task 13: Finish each import in the new entry's setup

**Files:**
- Modify: `migration.py`, `__init__.py` (`async_setup_entry` calls it first)
- Create: `insights/parts.py` (the unique-id table)
- Test: `dev/tests/test_migration_complete.py`

**Interfaces:**
- Produces:
  - `migration.async_complete_import(hass, entry) -> None` - runs while `"migrated_from" in entry.data`; on error raises issue `migration_failed_<entry_id>` (old title, step, error) and `ConfigEntryNotReady`; on success deletes that issue.
  - `insights.parts.part_of(unique_id_suffix: str) -> Literal["detection", "forecasts"]` - named-load power/energy, the running binary sensors, detected loads, pair library, unknown load power, base loads → detection; the rest → forecasts.
  - Stores moved: detection `autoname`, `detection.history` and the raw `.storage/load_insights.<id>.detection` (renamed); forecasts `scoring`, `roomrows`, `heatnudge`, `solarfrozen`; Juggler `ocpp_refused`, `soc_written`; `detection.steps` removed.

- [ ] **Step 1: Write the failing tests.** A fixture `legacy_site` builds old entries with registry rows (Juggler `lj_site_load_management_hub_status`; insights `{li_id}_max_soc`, a stable `{li_id}_soc_target` with the default entity id and one with a user-chosen id, a named load's power sensor, a dashboard device's forecast, one user-disabled entity), devices with old identifiers (the site device, a named load's device, a forecast-only load device), a Shelly plug device behind a dashboard entry, `hass_storage` stores, the raw detection file, and Energy preferences whose solar source names the Load Insights entry.

```python
async def test_entities_keep_their_ids_and_move_to_load_juggler(hass, legacy_site): ...
async def test_insights_entities_go_to_their_part_with_its_entry_id(hass, legacy_site): ...
def test_every_insights_entity_class_maps_to_the_part_of_its_runtime(): ...
    # each entity class built on DetectionRunner -> part_of == "detection"; on InsightsCoordinator -> "forecasts"
async def test_a_stable_sites_soc_target_becomes_max_soc(hass, legacy_site): ...
async def test_a_user_disabled_entity_stays_disabled(hass, legacy_site): ...
async def test_entities_disabled_only_by_the_import_are_enabled_again(hass, legacy_site): ...
async def test_devices_keep_their_ids_with_new_identifiers(hass, legacy_site): ...
async def test_the_site_device_becomes_the_forecasts_device(hass, legacy_site): ...
async def test_forecasts_move_onto_their_sensors_devices_and_empty_devices_go(hass, legacy_site): ...
async def test_stores_move_to_their_parts(hass, legacy_site, hass_storage): ...
async def test_the_raw_detection_file_is_renamed(hass, legacy_site): ...
async def test_the_energy_solar_forecast_points_at_the_forecasts_part(hass, legacy_site): ...
async def test_old_entries_are_gone_and_nothing_exists_twice(hass, legacy_site): ...
async def test_a_second_start_changes_nothing(hass, legacy_site): ...
async def test_a_stop_after_the_entity_move_finishes_at_the_next_start(hass, legacy_site): ...
async def test_old_code_still_installed_gives_no_duplicates(hass, legacy_site): ...
async def test_a_was_disabled_import_enables_nothing(hass, legacy_site_user_disabled): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** spec 6.2 steps 4-8 in order, each skipping what is done: entities via `async_update_entity_platform(entity_id, DOMAIN, new_config_entry_id=..., new_unique_id=...)` to the part from `part_of`, `disabled_by` cleared where it is `CONFIG_ENTRY` unless `was_disabled`; devices: new entry added with rewritten identifiers, old entry removed, forecast entities set to their source device (Task 8's rule), Load Insights devices left with no entity removed; stores loaded and saved under `load_juggler.<new_id>.<name>`, then removed; the raw file with `os.replace` in the executor; the Energy solar source's `config_entry_solar_forecast` replaced; old issues and notifications of the old entry removed; `migrated_from` dropped, then `async_remove(old_id)`.
- [ ] **Step 4: Run them, then the suite.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Move registry rows, devices, stores and Energy references of each imported entry"`

### Task 14: After every entry is in

**Files:**
- Modify: `migration.py` (end of `async_import_all`), `translations/*.json` (issues `legacy_folders`, `migration_failed`)
- Test: `dev/tests/test_migration_finish.py`

**Interfaces:**
- Produces: `migration.async_finish_import(hass, id_map: dict[str, str]) -> None`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_old_entry_ids_in_settings_are_replaced(hass, legacy_site_with_group): ...
async def test_a_field_pointing_at_the_imported_insights_entity_is_cleared(hass, legacy_site_with_pacing_wired): ...
async def test_a_field_pointing_elsewhere_is_kept(hass, legacy_site_with_pacing_on_a_template): ...
async def test_a_field_whose_direct_read_would_differ_is_kept(hass, legacy_site_with_room_on_another_load): ...
async def test_ignored_entries_carry_over_as_ignored(hass, legacy_site_with_ignored_charger): ...
async def test_old_card_resources_go_and_the_new_ones_stay(hass, legacy_site, lovelace_resources): ...
async def test_a_leftover_old_folder_raises_legacy_folders(hass, legacy_site, tmp_custom_components): ...
async def test_issues_of_the_old_domains_are_gone_when_no_old_entry_is_left(hass, legacy_site): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** spec 6.3: a recursive replace of old ids in every `load_juggler` entry's data and options; each Task 9 field cleared only when it names an entity of the imported Load Insights entry and `read_figure` without it resolves to that same entity's figure; ignored entries recreated as ignored; Lovelace resources starting `/dynamic_ocpp_evse/` or `/load_insights/` removed; `legacy_folders` raised or deleted; remaining issues of both old domains deleted once no old entry exists.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Finish the import: ids, direct-link fields, card resources, leftover folders"`

### Task 15: The old service names

**Files:**
- Modify: `__init__.py`, `translations/*.json` (issue `deprecated_service`)
- Test: `dev/tests/test_legacy_services.py`

**Interfaces:**
- Produces: `LEGACY_SERVICES = {"dynamic_ocpp_evse": ("reset_ocpp_evse", "move_priority", "set_operating_mode", "set_distribution_mode", "set_max_current", "set_min_current"), "load_insights": ("reset_detection", "name_load", "backfill_statistics", "profile_passes")}` (check against both `services.yaml` files before writing it), registered in `async_setup` unless the old domain already has that service; old field names (`signature_id`, `load_id`) mapped to the new ones. `# remove in 3.2.0`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_an_old_service_name_forwards_and_raises_a_repair(hass, hub_entry): ...
async def test_old_name_load_takes_its_old_fields(hass, detection_part_with_a_pair): ...
async def test_an_old_name_is_not_taken_from_old_code_that_still_owns_it(hass): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Each alias calls `load_juggler.<name>` with the mapped data and the same context, logs one warning per name, raises `deprecated_service_<domain>_<name>` (warning).
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** - `git commit -m "Old service names and fields forward until 3.2.0"`

### Task 16: Documentation

**Files:**
- Modify: `AGENTS.md`, `README.md`, `docs/reference.md`, `RELEASE_NOTES.md` 3.0.0, `dev/TODO.md` (Load Insights' translations-to-review list appended), `docs/live-sites.md`
- Test: none (read-through)

- [ ] **Step 1: Write the 3.0.0 notes** per spec section 9: what moved; take a backup, and restoring it is the way back; one restart; the hub as the site and the optional parts; the empty breaker and site type on new hubs; service names and fields until 3.2.0; `load_priority`; the removed forecast-only devices; what in a user's own templates may need a change; the inverter repair if it appears; how to remove the old folders; for Load Insights users: install Load Juggler.
- [ ] **Step 2: Merge the AGENTS files.** Paths become `custom_components/load_juggler/insights/...`, `dev/tests/insights/...`; Load Insights' folder-level `AGENTS.md` files move with their folders; the notes about hand-kept copies and the entity wiring between the two go.
- [ ] **Step 3: Commit** - `git commit -m "Docs for the merged integration and the 3.0.0 notes"`

### Task 17: Stage 0 - rehearsals on this Mac, then the Kozolec package

**Files:**
- Create (scratchpad only, not in the repo): a Home Assistant 2026.12.2 venv, the restored Kozolec copy, a fresh config directory, the Kozolec copy of `custom_components/load_juggler/`

- [ ] **Step 1: Kozolec rehearsal.** The owner downloads a Kozolec backup with the recorder database. Extract it into its own new folder; before the first start: disable every config entry except `dynamic_ocpp_evse` and `load_insights` in `.storage/core.config_entries`, empty `automations.yaml` and `scripts.yaml`, delete the Nabu Casa login (`.storage/cloud`), set another HTTP port. Note entity, device and store counts, the dashboard's solar source and the detector's library size. Copy the branch's `custom_components/load_juggler/` in, leave the old folders, start with the 2026.12.2 venv. Check spec 7.4 against the notes, plus: the Kozolec inverter merged to the MultiPlus output L1; history continues; no backfill. Repeat from the extracted folder after any fix. Delete the copy afterwards.
- [ ] **Step 2: Fresh install.** The released Load Juggler 2.1.7 and the current Load Insights dev build, template sensors for a grid meter, PV and a battery, an Energy dashboard, a hub, a plug and an Insights entry; 15 minutes; then the merged folder and a restart; check 7.4. Then a second directory with Load Insights only: the hub is created, no control cycle, no control entities.
- [ ] **Step 3: Prepare Kozolec.** `git archive merge-insights custom_components/load_juggler` into the scratchpad as the stage 1 copy. Stage 1 itself (snapshot, full backup, copy, restart, check) waits for the owner's go.

### Task 18: Stage 1 - Kozolec

**Waits for the owner's go.** Spec 7.2 stage 1 and 7.4.

- [ ] **Step 1: Before.** HA_Configs snapshot (`node /Users/anzek/Projects/HA_Configs/tools/snapshot.mjs kozolec before-load-juggler-3`) and a full backup (the owner, or `backup.create` on his word). Note the counts of Task 17 step 1 from the live site.
- [ ] **Step 2: Install.** Copy Task 17 step 3's `custom_components/load_juggler/` in by the route the owner picks (File editor or a one-time SSH add-on); the old folders stay. Restart.
- [ ] **Step 3: Check.** Spec 7.4 against the notes, plus the inverter merge (MultiPlus output L1, input is grid) and the core log free of `load_juggler` errors. Expected: every line passes. A failure: report it, leave the site as it is, and ask whether to restore the backup.
- [ ] **Step 4: Record** the result as a comment on Gitea Load-Juggler #55 and in `docs/live-sites.md` (commit).

### Task 19: Stage 2 - Home, the installer test

**Waits for the owner's go** (a push of `merge-insights` to a `dev-*` branch publishes a GitHub pre-release; decision 3).

- [ ] **Step 1: Publish.** On his word, push the branch as `dev-merge-insights` (the workflow builds the pre-release). Expected: a GitHub pre-release `3.0.0-dev.<timestamp>` with one folder, `load_juggler`.
- [ ] **Step 2: Before.** Snapshot and full backup of Home; note the counts.
- [ ] **Step 3: Install through the Marketplace's update entity, before the restart** look at what is on disk (`custom_components/` folders, the old update entity) and record it in spec 7.3's place in `docs/live-sites.md`. Then restart.
- [ ] **Step 4: Check** spec 7.4. Expected: passes; the leftover-folder repair appears if the old folders stayed.
- [ ] **Step 5: Record** on #55 and in `docs/live-sites.md` (commit).

### Task 20: Stage 3 - Janko (Dom), Sean, Andrej

**Waits for the owner's go, per site.** One site at a time, in that order.

- [ ] **Step 1: Per site, before:** snapshot and full backup; on Andrej's site, check every charger first (memory: check every charger before an HA restart).
- [ ] **Step 2: Per site, install** the pre-release with `update.install`, restart.
- [ ] **Step 3: Per site, check** spec 7.4, plus on Dom and Sean the Deye merged to its own output L1-L3. Expected: passes. A failure stops the stage for that site and the next.
- [ ] **Step 4: Record** each site on #55 and in `docs/live-sites.md` (commit).

### Task 21: Stage 4 - public release 3.0.0

**Waits for the owner's go.**

- [ ] **Step 1: Release notes** final (Task 16), version 3.0.0 without a suffix.
- [ ] **Step 2: Release** the way the repo releases (merge to `main` on the owner's word; the workflow publishes). Expected: GitHub release 3.0.0 with `load-juggler.zip`, one folder.
- [ ] **Step 3: Close** #55's release item; reply on the open GitHub user reports (GitHub issues 22 and 23) only on the owner's word.

### Task 22: Stage 5 - sunset Load Insights

**Waits for the owner's go.** In the Load Insights repo (`/Users/anzek/Projects/Load_Insights`), on a branch he names.

- [ ] **Step 1: Write the failing test** (`tests/test_sunset.py`): setting up an entry raises the issue `moved_to_load_juggler` and returns False; no store is read or written.
- [ ] **Step 2: Run it.** Expected: FAIL.
- [ ] **Step 3: Implement** 0.6.0: `async_setup_entry` raises the repair (spec 7.2 stage 5 text, English and Slovenian, the Slovenian on the review list) and sets up nothing; README points to Load Juggler.
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Release** 0.6.0 on his word; move Load Insights' open Gitea issues to Load-Juggler; archive the Gitea and GitHub repositories a few weeks later, on his word.
