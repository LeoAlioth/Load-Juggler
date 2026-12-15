# Load Juggler - backlog notes

**The backlog is tracked as Gitea issues** (the owner, 2026-12-14): https://gitea.alpacasbarn.com/LeoAlioth/Load-Juggler/issues - labels give the kind (bug / feature / chore) and the state (needs-code / awaiting-validation / parked, plus waits-for-event); a live check's date is the issue's due date; a check result is a comment on its issue. Reference work by its issue number (#n); a commit that finishes one says `fixes #n`. Closed items were not moved. GitHub issues (user reports) keep their own numbers: write "GitHub issue 22", never a bare #22.

Old ids still found in commits and notes: JUG-50 = #31, JUG-46 = #32, JUG-51 = #33, JUG-52 = #35, JUG-53 = #36, JUG-42 = #37, JUG-44 = #38, JUG-45 = #39, JUG-1 = #40, JUG-2 = #41, JUG-40 = #42, JUG-37 = #43, JUG-7 = #44, JUG-8 = #45, JUG-28 = #46, JUG-6 = #47, JUG-41 = #48, JUG-32 = #49, JUG-25 = #50 (the 2.1.8 Max SOC ceiling = #30, export limit 0 on Sean's site = #34).

This file keeps only the translations to review.

## Translations: to review

*Standing section, not a TODO item (the owner, 2026-11-24): every UI string written or changed in a language other than English is listed here until the owner has read it, in the UI where it shows; a line comes off once reviewed. English-only strings still to translate are listed too.*

### To review

- **Variable Load** (sl, 2026-10-21, JUG-30): the create and settings page titles and descriptions, the field labels and help texts under `variable_load_config` / `variable_load` (keys `vl_*`), the errors `vl_min_exceeds_max` and `vl_advice_band`.
- **Room labels** (sl, 2026-10-22, from JUG-26): the `operating_mode_room` state translation, to be seen rendered in the UI. Not a translation, noted with it: the Bathroom IR Panel's setpoints read -5 / -5 / 5 (away / normal / boost); the owner may want to look.

- **Start charging sessions** (sl, 2026-11-30, JUG-37): the label *Začni polnjenje*, its help text and the three options (Samodejno / Vedno / Nikoli) under `charger_timing` > *Charging profile* and `selector.remote_start`.

- **Charger's own current setting** (sl, 2026-12-02, JUG-46): the repair issue `issues.charger_limited` (title and description).

- **SG Ready house forecast** (sl, 2026-12-02, JUG-24 follow-up): the label *Napoved porabe hiše (neobvezno)* and its help text, `sg_house_forecast_entity_id` under `sg_ready_config` / `sg_ready` > *Room to absorb*.

- **Periodic full charge and grid present sensor** (sl, 2026-12-06, JUG-52 / JUG-53): the section *Občasno polno polnjenje* with the labels *Polno polnjenje vsakih* / *Polno polnjenje iz omrežja od* and their help texts (`full_charge_every_days`, `full_charge_start_hour`, and *Zadrži polno* `full_charge_hold_minutes`, *Konec pod močjo polnjenja* `full_charge_finish_power` under `hub_grid` / `hub_policy`), and *Senzor prisotnosti omrežja (neobvezno)* with its help text (`grid_present_entity_id` under `hub_grid` / `hub_connection` > *Grid current sensors*).

- **Grid charging permit** (sl, 2026-12-07): the section *Polnjenje iz omrežja* with *Dovoljenje za polnjenje iz omrežja (neobvezno)*, *Polnjenje iz omrežja pod SOC*, *Možnost izbire za vklop / izklop* and their help texts (`inverter_grid_charge_*` under `inverter_control` > `grid_charge`).
- **Full charge grid end** (sl, 2026-12-07): the label *Polno polnjenje iz omrežja do* and its help text (`full_charge_end_hour` under `hub_grid` / `hub_policy` > *Občasno polno polnjenje*).
- **Export limit empty / 0** (sl, 2026-12-10, changed again 2026-12-11): the help text of *Omejitev izvoza v omrežje* (`grid_export_limit` under `hub_grid` / `hub_export`): *... baterija na svojem cilju pa se polni le s tistim, kar bi mejo preseglo. Prazno = brez omejitve ... 0 = brez izvoza ...*.
- **SOC ceiling from Load Insights** (sl, 2026-12-11): the sensor name *Priporočena omejitev hitrosti polnjenja baterije* (`entity.sensor.forecast_charge_limit`); the repair `issues.soc_source_missing` (title and description); the rewritten help texts under `inverter_control` (the page description, and `inverter_charge_limit_entity_id`, `inverter_charge_limit_normal`, `inverter_charge_limit_minimum`, `inverter_soc_limit_entity_ids`, `inverter_soc_limit_normal_entity_id`, `inverter_soc_limit_semantics`) and `battery_capacity_kwh` under `inverter_battery` > *Capacity*.
- **Hub as the site** (sl, 2026-12-14, merge 3.0.0): the section *Lokacija* with *Vrsta lokacije* (*Na omrežju* / *Brez omrežja*), *Števec omrežja (neobvezno)*, *Senzor skupne moči omrežja (neobvezno)* and their help texts (`hub_grid` / `hub_connection` > `site`); the added sentence in the help text of the main breaker (*Neobvezno. Če je prazno, ...*); the repair `issues.breaker_rating_missing` (*Na {hub} ni nastavljene glavne varovalke* and its description).
- **Inverter readings** (sl, 2026-12-14, merge 3.0.0): the page *Meritve razsmernika* (its description and *Obdrži*), the choices *Meritve Load Jugglerja* / *Meritve Load Insightsa*, the menu entry *Meritve razsmernika (izberi ene)* and the repair `issues.inverter_readings_differ` (*Dva opisa razsmernika*).
- **name_load fields** (sl, 2026-12-14, merge 3.0.0): the signature field's label *Podpis* (was *Breme*).
- **Import repair** (sl, 2026-12-14, merge 3.0.0): `issues.import_failed` (*{title} ni bil uvožen*), `issues.migration_failed` (*Uvoz {title} se ni končal*), `issues.legacy_folders` (*Ostale so stare mape integracij*), `issues.deprecated_service` (*{old} je zastarel*).

### To translate (English-only so far)

- **SG Ready** (owner 2026-10-20: low priority): the state names and reasons ("Block (overload)", "Block (forecast peak)", "Recommended (predicted excess)" ...) and the state sensor's entity name. Proposed terms: "Blokada", "Običajno", "Priporočeno", "Vsiljeno".
- **Setup menu**: "Add SG Ready Device (Heat Pump)", "Add Variable Load (setpoint in A or W)" and the other device types' English-only entries.
- **Warnings**: the warning texts shown to the user.
- **Hub status notes** (2026-12-06, JUG-52 / JUG-53): *Full charge due (last full N days ago)*, *Full charge running*, *Grid lost - running on battery*, and the *Last Full Charge* sensor name.
- 3.0.0 direct-link toggles (`*_from_insights`, sl.json, every step with the field): labels "Sledi Max SOC iz Load Insights", "Energija za razporejanje iz Load Insights", "Konec razporejanja iz Load Insights", "Naslednja polna baterija iz Load Insights", "Napoved porabe hiše iz Load Insights", "Prostor za porabo iz Load Insights", "Hitrost porabe iz Load Insights"; description "Vklopljeno: če spodaj ni izbranega senzorja, se {…} bere iz dela Napovedi tega huba (Load Insights). Izbran senzor spodaj ima prednost. Izklopljeno in brez senzorja: funkcija je izklopljena."
- Inverter floor in the SOC forecast (sl, 2026-12-15, LI #7; Forecasts part, SOC planning page, keys `plan_shave_floor_entity`, `plan_shave_limit_entity`, `plan_grid_charge`, `plan_grid_charge_entity`, `plan_grid_charge_max`): section heading "Spodnja meja razsmernika (napoved SOC baterije)", labels "Spodnja meja SOC razsmernika", "Omejitev konične moči", "Omrežje polni do spodnje meje", "Stikalo polnjenja iz omrežja", "Največja moč polnjenja iz omrežja (W)" and their help texts.
