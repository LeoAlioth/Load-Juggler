# Merge Load Insights into Load Juggler - design

Status: approved by the owner (2026-12-14); revised the same day with the hub as the site entry, the
Insights parts, the inverter merge and the direct link (sections 4 to 6), its open points decided by
him, for his review. Tracked as
Gitea Load-Juggler #55.

> **Superseded 2026-12-14 (the owner): the domain stays `dynamic_ocpp_evse`.** Home Assistant's Marketplace
> refuses an update whose release changes an installed repository's domain, and uninstalling is refused while
> config entries exist (core #197217); stage 0 also showed the new domain is never loaded on its own. So
> Load Juggler's 2.x entries migrate in place (`async_migrate_entry`), only the `load_insights` entry is
> imported (after Home Assistant has started), and only `load_insights.*` service names are aliased. Wherever
> this document says `load_juggler` as a domain, read `dynamic_ocpp_evse`. The rename is parked as Gitea #56.

## 1. Goal and agreed decisions

Load Insights becomes part of Load Juggler: one integration, one repository, one release.

Agreed with the owner on 2026-12-14:

- The product name stays **Load Juggler**.
- The domain changes from `dynamic_ocpp_evse` to **`load_juggler`** in the same release, **3.0.0**, so
  every user migrates once (Load Juggler users and Load Insights users through the same import).
- **The hub is the site entry**: the grid, its phases and voltage, the grid meter and the inverters.
  Everything else is an optional child of it: loads and groups (as today), and two Insights parts,
  **Load detection** and **Forecasts** (section 4). A site that only charges has no Insights parts; a
  site that only wants Insights has a hub with no loads, which runs no control.
- Load Juggler reads Insights' figures **directly** from the hub's Forecasts part (section 4.5); the
  entity fields wired today stay as overrides.
- Forecasts sit **on the device of the sensor they forecast** (section 4.4).
- The renames only a major version allows ride along (section 5).
- **Going back** to 2.x means restoring the Home Assistant backup taken before the update; there is no
  downgrade path.
- Rollout order: merge, test the migration locally (first on a restored backup of Kozolec), Kozolec, then
  Home, Janko (Dom), Sean and Andrej, then a public release, then the Load-Insights repository is sunset.
- Load Insights #7 (peak-shaving floor in the SOC forecast) waits until after the merge.

Success means: on every site, after one restart, every entity keeps its entity id, history, long-term
statistics and its place on dashboards and in the Energy dashboard; every device keeps its id except
Load Insights' forecast-only devices (section 4.4); the detector's library, auto-naming, heat nudge and
the other stored data carry over without relearning; Load Juggler keeps controlling the loads, from the
same readings, without a gap longer than the restart.

## 2. Scope

In scope:

- One package `custom_components/load_juggler/` holding both codebases.
- The hub as the site entry, the two Insights parts as its children, and the hub changes of section 4.2.
- The migration of every `dynamic_ocpp_evse` and `load_insights` config entry, with its entities,
  devices, stored data, Energy-dashboard references, repairs and dashboard card resources, including the
  split of the Load Insights entry and the merge of its site readings into the hub and inverter entries.
- Load Juggler reading Insights' figures directly.
- Removing the hand-kept copies between the two codebases.
- Release, rollout and the Load Insights sunset.

Out of scope (follow-ups):

- Renaming entity ids that still carry old wording (e.g. `sensor.garage_dynamic_ocpp_evse_...`).
  Cosmetic; a user can rename them and Home Assistant keeps their history.
- Splitting the Insights parts further (the heat nudge and SOC planning stay sections of Forecasts).
- Load Insights #7 and any other feature work.

## 3. Package layout

```text
custom_components/load_juggler/
├── __init__.py, config_flow/, engine/, calculations/, control/, entities/, const/ ...   Load Juggler as today
├── sensor.py, number.py, button.py, select.py, switch.py, binary_sensor.py               platform files: dispatch by entry type
├── diagnostics.py, repairs.py, energy.py                                                  one per integration, dispatch by entry type
├── phases.py, energy_prefs.py, config_flow/sections.py                                    the single copy of each former duplicate
├── insights/                 Load Insights' Home Assistant layer (coordinator, detection, sensor, number,
│   │                         button, binary_sensor, config_flow, autonaming, overview, repairs, flowgroups ...)
│   └── core/                 Load Insights' pure code (today's load_insights/insights/), stdlib only
├── legacy/                   the old migration code, used only by the import (section 6)
├── migration.py              the import (section 6)
├── frontend/                 the three cards (priorities, load-insights, load-insights-forecast)
├── translations/             one en.json, one sl.json
└── manifest.json, services.yaml, icons.json
```

- `manifest.json`: domain `load_juggler`, name "Load Juggler", `single_config_entry` false,
  `dependencies` energy, frontend, http, recorder (Load Insights' list), `after_dependencies` ocpp,
  lovelace, workday, `integration_type` "hub", version **3.0.0** (a domain change is a major version).
- `hacs.json`: domains `["load_juggler"]`, filename `load-juggler.zip`, `homeassistant` the higher of
  the two current floors (2026.8.0).
- One release workflow (`COMPONENT: load_juggler`, `ZIP: load-juggler.zip`), running both test suites
  (section 8).
- Load Insights' pure tests and benches move to `dev/tests/insights/`; its `data/` stays out of git
  as today.

## 4. The site and its parts

### 4.1 Entry types

| `entry_type` | What | How many |
|---|---|---|
| `hub` | the site | one per grid connection, as today |
| `load`, `group` | load control, as today | any, under a hub |
| `inverter` | an inverter, its PV and battery, as today, plus Load Insights' readings of it (4.3) | any, under a hub |
| `detection` | Insights load detection: meters, named loads, the naming pages, auto-naming, the cards | at most one per Home Assistant, under a hub |
| `forecasts` | Insights consumption and solar forecasts, the snow correction, SOC planning, the heat nudge | at most one per Home Assistant, under a hub |

- The two Insights parts follow Load Insights' two runtimes (`DetectionRunner`, `InsightsCoordinator`).
  They find each other through the hub's runtime, not through a config entry of their own.
- At most one of each per Home Assistant, because the Energy dashboard they read is per instance. On a
  site with several hubs they hang under one.
- Both are offered on the hub's "add" step and need an Energy dashboard (aborted without one, as now).
  Their options flows are Load Insights' pages, split between them: Load detection gets the detection,
  naming and reset pages; Forecasts the inputs, input links, suggested inputs, plan, solar and heat
  pages. Load Insights' Grid and Inverters pages move to the hub and the inverter entries (4.3).
- Runtime: each part keeps `entry.runtime_data`; Juggler entries keep `hass.data[DOMAIN]`. Platforms
  for a part: sensor, binary_sensor, button, number. The top-level platform files call
  `insights.<platform>.async_setup_entry` for it.
- Translations: merged into one file per language. Config, options and issue keys of the two codebases
  are checked for collisions by a test; a colliding Load Insights key gets an `insights_` prefix.
  Entity translation keys keep their text, so entity names do not change.

### 4.2 Hub changes

- **Breaker rating** is optional; a new hub starts with it empty (existing hubs keep their value).
  While it is empty the grid gives the loads nothing (they run on solar and battery only, as off grid);
  adding the first load asks for it, and a repair says why loads cannot use the grid until it is set.
- **Grid-tied or off-grid** is a hub setting, no longer inferred from missing current sensors. A new hub
  takes it from the Energy dashboard (a grid source: grid-tied). An existing hub is migrated to what it is
  treated as today: off-grid when it has no grid current sensors or its grid input is a generator
  (Kozolec), grid-tied otherwise. The grid present sensor still covers outages.
- **One grid meter**: a device, filled from the Energy dashboard's grid meter. Load Insights reads its
  power, power factor, voltage and current from it (its `grid_device` option, empty on every site today,
  becomes this field); Load Juggler's per-phase fields are filled from it on a new hub and stay explicit,
  so control reads what it reads today.
- **Grid total power**: an optional sensor, filled from the Energy dashboard on a new hub. A grid-tied hub
  with no per-phase readings takes an import P as P / V on every phase (the worst case for a breaker: all
  of it on one phase), exact on one phase, safe on three; an export is spread evenly over the site's
  phases (three when unknown), so the surplus adds up to the true total instead of three times it.
  Existing hubs leave it empty.
- **No control without something to control**: the control cycle runs only while the hub has a load, or
  an inverter whose battery it controls. Without one the hub creates no control entities; adding the
  first such child reloads it.

### 4.3 Inverters: one entry per inverter, one set of readings

Both integrations describe an inverter the same way: what it puts out on each phase, optionally what it
takes in on the grid side, and whether everything reaches the loads through it. Load Juggler calls the
last one `inverter_input_is_grid`; Load Insights calls it topology `series` (and `parallel` otherwise).
The merged inverter entry carries one such description, with Load Insights' fuller readings (power,
current and voltage of the same point, found beside each other on the device by `phases.py`).

The import pairs each Load Insights inverter with an inverter entry of its hub: the only one with the
only one, otherwise by device (a sensor of the entry on the Load Insights inverter's device; Kozolec shows
device matching alone is not enough, its entry reads the GX system device and a helper). Then:

- **Same point** (the same sensors, or sensors beside each other on one device): merged into one set.
  Home, Andrej and Dom's SolarEdge.
- **Different points**: merged without the user where the two describe the same house. The import
  reads the recorder's 5-minute statistics of the last 3 days and works out, row by row, the house each
  description gives (input is grid / series: the output alone; otherwise grid + output; amps x the hub
  voltage). They agree when there are at least 288 common rows and the mean difference is at most 2 % of
  the mean house figure (a judgement, set from the sites below, where it is under 0.1 %). Agreeing, the
  entry takes the description whose output is on the inverter's own device with the fuller readings
  (power, current, voltage), so both integrations read the same sensors; that changes the sensor Load
  Juggler reads, not the value. Not agreeing, too few rows, or a statistic missing: Load Juggler's
  description stays (control unchanged), Load Insights' is stored beside it and Load Insights keeps using
  it, and a repair names both; the inverter's settings page offers choosing one. On our sites:

  | Site | Load Juggler | Load Insights | 3 days of 5-minute means (14.12.) |
  |---|---|---|---|
  | Kozolec | GX system consumption L1, input is grid | MultiPlus output L1, series | 605 / 605 W, mean difference 1 W |
  | Sean | Deye load port L1-L3, input is grid | Deye output L1-L3, parallel | load port 2013 W = grid + output 2014 W |
  | Dom (Deye) | Deye load port L1-L3, input is grid | Deye output L1-L3, parallel | load port 1811 W = grid + output 1811 W |

  All three agree, so the import merges them: Kozolec to the MultiPlus output L1 (input is grid), Sean
  and Dom to the Deye output L1-L3 (no input).
- **A Load Insights inverter with no partner** (none of our sites): it becomes an inverter entry marked
  *readings only*, which load control skips; a repair asks the user to review it. An Insights-only site's
  inverters all become such entries.

### 4.4 Devices

- Each part has a device of its own under the hub's device. Load Insights' site device becomes the
  Forecasts part's device (keeping its id); Load detection gets a new one.
- Detected loads keep their own devices, in Load detection (they are unmetered; no other integration
  knows them).
- Every forecast sits on the device of the sensor it forecasts, the way Home Assistant's own helpers do it
  (`async_entity_id_to_device`, the entity's `device_entry`), which adds no device and claims none:
  an Energy dashboard device's forecast on that device (a Shelly plug), a named load's on its detection
  device (Load Insights puts named loads on the Energy dashboard with its own sensor, so the same rule
  lands there), a heat device's figures on the heat device's device, a base load on its meter's device.
  Without a device behind the sensor (a template sensor), the Forecasts part makes one, as today.
  Site-wide figures (house forecast, Max and Min SOC, solar) are on the Forecasts part's device.
- Load Insights' devices that held only forecasts are removed once their entities have moved; their ids
  are gone. The release notes say so (a device trigger or a card picked by device on one of them breaks).

### 4.5 The direct link

The hub reads from its Forecasts part, without an entity in between: Max SOC (the Normal SOC ceiling
source), the daily excess and production end (pacing), the next full charge (early start), each load's
room to absorb and absorption rate, and the house forecast (SG Ready). An entity field that is set wins,
so a site wired to something else keeps working. The import clears a field that points at an entity of the
Load Insights entry being imported. Kozolec's SOC automation then has nothing left to do; removing it is
the owner's call.

## 5. What changes name and what stays

| Thing | After the merge |
|---|---|
| Entity ids | **unchanged** (moved in the registry, never recreated) |
| Juggler unique ids (`{prefix}_{suffix}`, no entry id) | unchanged |
| Insights unique ids (`{entry_id}_...`) | old entry id replaced by its part's new entry id |
| Device registry ids | unchanged, except Load Insights' forecast-only devices (4.4) |
| Device identifiers `(domain, entry_id[_key])` | `("load_juggler", new_entry_id[_key])` |
| Recorder history and long-term statistics | unchanged (keyed by entity id; Load Insights' backfill imports under entity ids) |
| Energy dashboard device entries | unchanged (keyed by entity id) |
| Energy dashboard solar forecast (`config_entry_solar_forecast`) | the Forecasts part's entry id |
| Stores `<old domain>.<entry_id>.<name>` | `load_juggler.<new entry_id>.<name>`, on the part that owns them (6.2) |
| Load Insights' raw detection file `.storage/load_insights.<id>.detection` | renamed to the Load detection part's key |
| Services `dynamic_ocpp_evse.*`, `load_insights.*` | `load_juggler.*`; old names kept as aliases until 3.2.0 (6.6) |
| Service fields `signature_id` (takes a pair id), `load_id` (takes a signature id) | `pair_id`, `signature_id` on the new services; the old names keep the old fields |
| Load Juggler's `charger_priority` attribute | `load_priority`; both published until 3.2.0 |
| Card files `/dynamic_ocpp_evse/...js`, `/load_insights/...js` | `/load_juggler/...js`; old Lovelace resources removed |
| Card element names (`custom:load-insights-card` ...) | unchanged, so dashboards keep working |
| Ignored discoveries (OCPP chargers the user ignored) | carried over as ignored |
| Repair issues and persistent notifications | old ones removed; the new code raises them again if still true |
| Update entity (`update.dynamic_ocpp_evse_update`, `update.load_insights_update`) | decided by the installer (section 7.3) |

## 6. The migration

### 6.1 Where it runs

The new integration's `async_setup` looks for config entries of the domains `dynamic_ocpp_evse` and
`load_insights` (Home Assistant keeps them in storage whether or not their code is installed) and, if
there are any, starts one background task that imports them **one at a time: hubs first, then loads,
groups and inverters, then the Load Insights entry**. Each import is a config flow with source `import`
and a `legacy` payload (the existing inverter import keeps its own payload), so the new entry is created
and set up the normal way, after the integration's own setup has finished.

The registry moves happen in the new entry's `async_setup_entry`, before any platform is forwarded, while
its data still carries a `migrated_from` marker. That ordering is what stops a platform from creating a
second entity next to the old one.

### 6.2 Per old entry, in order

1. **Disable the old entry** (`disabled_by` user). This unloads it if the old code is running, and keeps
   that code from loading it again at a restart halfway through. Entities and devices disabled by this
   step (marked `config_entry`) are enabled again after the move; ones the user had disabled stay
   disabled, and an old entry the user had disabled gives a disabled new entry.
2. **Bring its settings to the old code's latest shape**, with the old code's own migrations kept in
   `legacy/`: Load Juggler's `async_migrate_entry` chain (any 2.x minor up to 2.12) and Load Insights'
   `migrate_inputs` and the option part of `_migrate_plan` (the `forecast_exclude` move, the charger
   seeding). This runs on a copy; the old entry is not rewritten.
3. **Create the new entries** (config entry version 3, minor 1), each with `migrated_from: {domain,
   entry_id}`:
   - a Juggler entry: one new entry, the same title, a child's `hub_entry_id` mapped to its hub's new
     entry id; a hub also gets its site type and grid meter (4.2);
   - the Load Insights entry: its hub is the one whose grid meter is the Energy dashboard's grid meter,
     otherwise the only hub, otherwise the first; without a hub, one is created from the Energy dashboard
     and Load Insights' grid settings (breaker rating empty, no loads, so no control). Its inverter list
     goes onto that hub's inverter entries (4.3). Its remaining options are split by page into a Load
     detection entry and a Forecasts entry (4.1).

Steps 4 to 8 run in the new entry's setup, before its platforms.

4. **Move the registry rows**:
   - every entity of the old entry: `async_update_entity_platform` to `load_juggler` and the new entry;
     a Load Insights entity goes to the part that publishes it (a fixed table by unique-id key: named
     loads, detector, naming and auto-naming to Load detection, the rest to Forecasts), with its unique id
     rewritten; Load Insights' 2026-12-11 renames (`soc_target` → `max_soc`, `soc_minimum` → `min_soc`)
     are applied here for an entry that never had them (stable 0.5.2), keeping an entity id the user chose;
   - every device of the old entry: the new entry added, the old one removed, the identifiers rewritten;
     forecast entities are then set on their sensor's device (4.4) and Load Insights' devices left empty
     are removed.
5. **Move the stored data**: each old `Store` is loaded and saved under its new key, then the old one
   removed: `autoname` and `detection.history` (and the raw detection file, renamed on disk) to Load
   detection, `scoring`, `roomrows`, `heatnudge`, `solarfrozen` to Forecasts, `ocpp_refused` and
   `soc_written` to their Juggler entry; `detection.steps` is only removed. Old stores that do not exist
   (a stable user has no `solarfrozen`) are skipped.
6. **Point the Energy dashboard's solar forecast** at the Forecasts part, if it named the old entry.
7. **Remove the old entry's repair issues and persistent notifications.**
8. **Remove `migrated_from` and remove the old entry**, which by now owns no entity and no device, so
   removing it deletes nothing else.

### 6.3 After all entries

- Any old entry id still found in a new entry's data or options (group members, inverter links, Load
  Insights' references to Juggler entries) is replaced by the new id.
- Entity fields of Juggler entries that point at an entity of the imported Load Insights entry are
  cleared (4.5).
- Old ignored entries are recreated as ignored in `load_juggler`.
- The old Lovelace resources `/dynamic_ocpp_evse/...` and `/load_insights/...` are removed; the new ones
  are registered by the normal card code.
- If a folder `custom_components/dynamic_ocpp_evse` or `custom_components/load_insights` still exists,
  a repair says so and how to remove it (through the Marketplace, or by deleting the folder). With its
  entries gone, the old code no longer loads anything.

### 6.4 Failure, repetition and going back

- Every step checks whether it is already done (an entity already on `load_juggler`, a store already at
  its new key, a device already carrying the new identifiers) and skips it, so the import can run again
  from any point.
- Nothing old is removed before its copy exists. A failed step leaves the old entry disabled and the
  new entry marked `migrated_from`, raises a repair `migration_failed` naming the entry, the step and the
  error, and the next start continues from there.
- Going back is restoring the backup taken before the update (the owner). The release notes ask for one;
  on our sites a full backup is taken as well as a snapshot, because the migration rewrites the
  registries.

### 6.5 Versions it has to handle

| Old | Shapes covered |
|---|---|
| Load Juggler | every 2.x minor (1-12) the chain covers; tested from 2.1.7 stable, the 2.1.8 dev builds and an older minor (2.1.8 was never released; 3.0.0 carries its changes) |
| Load Insights | 0.5.2 stable (no `_migrate_plan` yet, no `solarfrozen`, no energy platform) and the 0.5.3 dev builds |

Older Load Insights versions are imported as far as its lenient reads allow; 0.5.2 is the tested floor.

### 6.6 Old service names

`load_juggler` registers every service of both codebases. Until 3.2.0 the old names
(`dynamic_ocpp_evse.reset_ocpp_evse`, `load_insights.name_load` ...) are registered too and forward to
the new ones with their old fields; each call logs a warning and raises a repair naming the replacement.

### 6.7 What cannot be migrated

A user's own templates and dashboards that name an old domain (`integration_entities('dynamic_ocpp_evse')`,
an entities card filtered by integration) cannot be found reliably; the release notes say what to look
for. None of the recent snapshots of our sites has one (only Kozolec's October automations did).

## 7. Delivery and rollout

### 7.1 Where the work lives

A push to `dev` or any `dev-*` branch builds a pre-release, publishes it on GitHub (where beta users
see it), and the webhook makes Home and Kozolec download it. The merge therefore lives on a branch whose
name matches neither: `merge-insights`, created 2026-12-14 from `dev` at 315cc47 (the owner). Nothing
from it is pushed until its stage below; Kozolec gets it by hand.

### 7.2 Stages

0. **Local.** The migration tests (section 8) pass. Then two runs on this Mac:
   - **A restored backup of Kozolec, with its recorder database** (the owner makes and downloads it), in
     a scratch Home Assistant of
     Kozolec's version (2026.12.2), kept from touching the real site before its first start: every config
     entry except Load Juggler and Load Insights disabled, `automations.yaml` and `scripts.yaml` emptied,
     the Nabu Casa login removed from `.storage`, another port. The merged folder goes in, it starts, and
     section 7.4 is checked against the backup's own registries and database: history continues, no
     backfill starts, and the inverter merge of 4.3 runs on Kozolec's real statistics. Repeatable from the
     extracted backup; deleted afterwards (it holds Kozolec's secrets).
   - **A fresh install**: the released Load Juggler 2.1.7 and a Load Insights dev build on template
     sensors, a hub, a plug and both Insights halves, then the merged folder. Also an Insights-only setup,
     which none of our sites has (the hub-creation path).
1. **Kozolec.** Snapshot and full backup. The merged files copied in by hand from the branch (the
   owner, 2026-12-14; decision 2), the old folders left in place to test that case, restart, check
   (section 7.4), including that the inverter was merged (4.3).
2. **Home.** The first build on GitHub, as a pre-release, installed through the Marketplace's update
   entity. Before restarting, look at what the update put on disk (does the old folder stay, does the
   update entity carry over). This is the installer test (decision 3). Then restart and check.
3. **Janko (Dom), Sean, Andrej,** one at a time, snapshot first, the same pre-release through
   `update.install`; on Andrej's site the chargers are checked before the restart. On Dom and Sean the
   Deye's merge (4.3) is checked.
4. **Public release 3.0.0** with release notes that walk a GitHub user through it, for both former
   integrations.
5. **Sunset Load Insights.** A last Load Insights release (0.6.0) that sets up nothing and raises one
   repair: "Load Insights is now part of Load Juggler; install Load Juggler and your settings move by
   themselves." It touches no data. The README points to Load Juggler; the repositories on Gitea and
   GitHub are archived a few weeks later. Load Insights' open Gitea issues move to Load-Juggler.

### 7.3 The installer

Another integration's domain rename in 2026 shipped a release with both the old and the new folder and
broke every HACS install. Each release therefore carries exactly one integration folder. Whether the
Marketplace removes the old folder on an update that changes the domain, and what happens to the
existing update entity, is not documented; stage 2 finds out on Home before anyone else's site.

### 7.4 What "passes" means on a site

- The number of `load_juggler` entities equals the number of old entities; no entity id ends in `_2`.
- No orphaned entities or devices of the old domains are left in the registries.
- History and statistics of a sample of moved sensors continue across the restart (no gap beyond it).
- The Energy dashboard shows the same devices and the same solar forecast.
- The detector's library, the auto-naming list and the heat nudge state are there (same counts as
  before); no backfill starts.
- Load Juggler controls its loads within the first site cycles, from the same readings, with the same
  Max SOC and pacing figures it read through the entities before; no new repair other than the
  old-folder one.
- The cards on the site's dashboards still render.

## 8. Testing

- **Migration tests** with `pytest-homeassistant-custom-component` (as Load Juggler's tests now): mock
  entries of both old domains (a Juggler site of hub, EVSE, plug, group and inverter at minor 12 and at
  an older minor; a Load Insights entry in the 0.5.2 shape and in the dev shape; an Insights-only site;
  a site with two hubs), with registry entities and devices, user-disabled ones among them, store files,
  the raw detection file, Energy preferences, ignored entries and old Lovelace resources. Checked: entity
  ids, unique ids, device ids and identifiers, the split between the two parts, forecasts on their
  sensors' devices, stores, the preferences, the resources, the inverter pairing (same point, different
  points agreeing, not agreeing and with too few statistics, no partner), the hub's site type, the cleared direct-link fields, that no entity is created
  twice, that a second run changes nothing, that a run stopped after each step finishes on the next one,
  and the case of the old code still installed.
- **Hub tests**: an empty breaker rating gives the loads no grid share; the P / V worst case per phase on
  import and the even spread on export;
  a hub without loads runs no cycle and creates no control entities; Load Juggler's figures from the
  Forecasts part, and an entity field overriding them.
- Load Insights' pure tests and its Home Assistant layer test scripts run as part of the one CI run, next
  to Load Juggler's pytest suite, in the same environment (pytest itself does not collect them).
- The byte-for-byte copy tests go away with the copies.
- A translation test fails on a duplicate key between the two former codebases.

## 9. Documentation

- One `AGENTS.md` (Load Insights' rules become its own section), one README with an "Insights" part,
  Load Insights' docs under `docs/insights/`.
- `RELEASE_NOTES.md` 3.0.0: what moved, what to expect at the first restart, the backup advice (and that
  restoring it is the way back), the service-name and field changes and how long the old ones last, the
  `load_priority` attribute, the removed forecast-only devices, what in a user's own templates may need a
  change, how to remove the old folders.
- Memory and the Gitea issues are updated as each stage completes.

## 10. Decisions (the owner, 2026-12-14)

1. **Old service names** keep working until 3.2.0.
2. **Kozolec** gets the merged files by hand from the `merge-insights` branch; no build is published for
   that stage. The copy route (File editor add-on or a one-time SSH add-on) is picked at stage 1.
3. **The first public build** is a GitHub pre-release once Kozolec has passed, visible to beta users;
   accepted, as it is also the installer test on Home.
4. **Version** 3.0.0.
5. **Branch** `merge-insights`, created 2026-12-14.
6. **The hub is the site**, with loads, inverters and the two Insights parts as optional children; the hub
   changes of 4.2 are part of 3.0.0.
7. **Forecasts sit on existing devices** (4.4).
8. **Going back** is restoring a backup; the first rehearsal is a restored backup of Kozolec.
9. **The direct link** is rolled in (4.5).
10. **The renames** of section 5 are rolled in.
11. **The shared grid readings** are one grid meter on the hub; the inverter readings are merged as in
    4.3, without the user wherever the statistics show the two descriptions agree.
12. **The Kozolec backup** for the rehearsal includes the recorder database.
