# Load Insights - backlog notes

**The backlog is tracked as Gitea issues** (the owner, 2026-12-14): https://gitea.alpacasbarn.com/LeoAlioth/Load-Insights/issues - labels give the kind (bug / feature / quality / chore) and the state (needs-code / awaiting-validation / parked, plus waits-for-event); a live check's date is the issue's due date; a check result is a comment on its issue. Reference work by its issue number (#n); a commit that finishes one says `fixes #n`. Closed items were not moved.

Old ids still found in commits and notes: INS-46 = #7, INS-41 = #8, INS-22 = #9, INS-42 = #10, INS-19 = #12, INS-24 = #13, INS-32 = #14, INS-44 = #16, INS-45 = #17, INS-43 = #18, INS-34 = #19, INS-28 = #20 (INS-42 follow-up = #11, Hidrofor's spread = #15).

This file keeps only the standing decisions and the translations to review.

## Standing decisions

**Priorities.** Detection is the focus; forecasting is parked (the owner, 2026-10-03: "put that on the back burner ... Detection is our focus"). Don't start forecast work or propose forecast fixes unless he brings it up; route new forecast findings to the "To explore or discuss" list in `AGENTS.md`. Re-opened 2026-10-12, these two only: the temperature term engages on statistical evidence, and the whole-house forecast is built from its parts (built 2026-10-17, `PART_MIN_WEEKS` 6; signed own part clamped only in the sum). The three planning sensors are built (`planning.py`, options page *SOC planning*).

**Parked.** Ramping loads (an inverter heat pump, a slow EV ramp, where no single start step exists): don't start until he asks (2026-10-04).

**Current stage: cross-meter edges** (`docs/specs/2026-10-14-cross-meter-edges.md`). While in stage 1, keep to edge detection and grouping. Problems in how runs and steps are assigned to devices or meters (a meter step claimed twice, Kozolec 10-05) are a later stage: note them in one line, don't offer them as next steps. Judge stage-1 changes on the edge card only (conservation, coverage, invariance, tightness, mixed, duplicates, count, mirror); don't run or cite the energy card as pass/fail until the edges become the detector's. The owner, 2026-10-14: "that is not an edge detection problem, but a device assignment problem."

**Decided.** Pond = no special rule (angle score ~0 already); Shelly 5 % rule dropped; chosen loads can be left out of the consumption forecast in Load Insights itself (built 2026-10-16, Inputs page *Not in the house forecast*).

## Translations: to review

*Standing section, not a TODO item (the owner, 2026-11-24): every UI string written or changed in a language other than English is listed here until the owner has read it, in the UI where it shows; a line comes off once reviewed. English-only strings still to translate are listed too.*

### To review

- **Max / Min SOC** (sl, 2026-12-11): the sensor names *Največji SOC* / *Najmanjši SOC*, and on the SOC planning page *Zgornja rezerva (%)* (`plan_target_margin`, Top buffer), *Omejitev oddaje (kW)* (`plan_export_limit`), *Največji SOC nad spodnjo mejo ali najmanjšim (%)* (`plan_target_offset`), *Drži največji SOC nad najmanjšim* (`plan_hold_above_minimum`), *Izpuščene iz največjega SOC* / *Izpuščene iz najmanjšega SOC* (`plan_exclude_max` / `_min`), the weights headings and the page description - each with its help text.
- **Auto-naming** (sl, 2026-10-20, INS-21): the names `Hladilnik N` / `Grelnik N`, the words under `exceptions.autoname_*`, and the two detection options (*Auto-name confident loads*, *Add auto-named loads to the Energy dashboard*).
- **Solar forecast page** (sl, 2026-12-02, corrected solar forecast): the menu entry *Napoved sonca* and the whole `options.step.solar` page (title, description, four fields and their descriptions), and the 12 sensor names `entity.sensor.solar_forecast_*` / `usable_solar_*` (*Napoved sonca danes*, *Uporabno sonce jutri*, ...).
- **Pair / signature rename** (sl, 2026-11-04): the assistant renamed the Slovenian terms to "par" (pair) and "podpis" (signature) wherever the strings use them.
- **Adopt keeps both names** (sl, 2026-12-02, INS-22): the naming menu's `naming_adopt` *Daj mu tudi ime {was}* and its description *Oba vnosa nosita ime, dve vedenji ene naprave: ...*.
- **Room model sensor** (sl, 2026-12-02, INS-24): `entity.sensor.device_room_model` *Pričakovana energija danes* (en *Expected energy today*).
- **SOC planning sliders** (sl, 2026-12-11): `entity.number.plan_full_soc` *Polna baterija*, `plan_top_buffer` *Zgornja rezerva*, `plan_minimum_floor` *Spodnja meja minimuma* (the options page's own labels without "(%)").
