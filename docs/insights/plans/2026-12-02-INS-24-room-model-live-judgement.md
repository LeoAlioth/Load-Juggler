# INS-24: the room heat-loss model - judge it live and finish what is missing - plan

**Goal:** decide from live Kozolec data whether the room model (C, UA, G, sun) beats or acceptably trails the methods it replaces, and finish the pieces of the 2026-10-21 spec that are still unbuilt.

Planning only (2026-12-02). The model is built and live; nothing is rebuilt here.

## What the TODO entry and the code establish

- Built 2026-10-21 (7d1a062), live with `dev` since: `insights/roommodel.py` (`fit`, `room_to_absorb`, `daily_energy`, `daily_by_mode`, `boost_share`, `merge_hours`, `KEEP_DAYS` 45), `tests/test_roommodel.py`, `tests/roommodel_bench.py` (`fetch`, `fit`, `A`, `B`, `C`; Bee Room only, its cache `data/history/kozolec-room/bee_room.json` dates from 22 Oct).
- HA side: `coordinator._thermal_rooms` (~1095) fits from the stored hourly rows (`load_insights.<entry>.roomrows`), gives *Room to absorb today* with `source: room_model` and the fit's figures; `_room_modes` (~1136) puts `modes` (setpoints away / normal / boost from Load Juggler, `boost_share`, `today_kwh` / `tomorrow_kwh` per mode and `expected`) on the room sensor's attributes. INS-35 (affe0b4, 2661690) made the "why not" visible (`thermal_reason`) and used the last recorded hour after a restart.
- Live since 2026-11-30 on the Bee Room (UA 35 W/K, C 0.54 kWh/K, 1,075 hours on 2026-12-01). The Bathroom IR Panel cannot be fitted from its air temperature (heater t 0.9 of 3.0; the panel heats surfaces, not air) - a data limit, already reported by `thermal_reason`.
- Bench of 2026-10-21 (thin): daily-energy MAE 0.69 kWh with the day's real room temperature vs 1.4-1.6 for the mean / regression baselines; room to absorb 0.64 vs 1.08 for INS-2 (5 vs 7 runs); the half-window check on C refused one fold (`HALF_LIMIT_C` has since been 1.0, wider than UA's 0.5).
- **Not built** (spec sections 4, 7, 9, 10): (a) the plan still spreads a room's history (`coordinator._plan` -> `planning.spread_evenly`, ~755); the model's daily energy is an attribute only. (b) Bench A on forecasts made the evening before (only the day's own outdoor series, an upper bound), bench D (second sensor). (c) The tank (draw term) - spec section 10. (d) A SOC range from the per-mode series - spec 9 calls it a possible follow-up.
- The owner's rules (2026-10-21): rooms only; ships unless the loss is really big, judged by him from MAE and bias; a cleaner, physically more accurate solution needs no bench win.

## Owner decisions

**Decided 2026-12-02 (the owner):** 1 yes - the plan takes the model's expected daily energy after two weeks of live days, if its MAE is not really worse than the spread's. 2 **no second sensor will be added**: bench D is dropped, not left open. 3 yes - the tank (spec section 10) and the SOC range (spec 9) become their own deferred entries; INS-24 closes on rooms.

The options as first written:

1. **Does the model's expected daily energy replace the history spread in the SOC plan now?** Forecasting is parked except INS-42; this is the one piece of INS-24 that changes the plan's numbers. *Recommend:* yes, but only after task 1 has two weeks of live days and its MAE is not really worse than the spread's - it is what the spec agreed and the plan already reads per-load series.
2. **The second sensor at table height (bench D): still planned, and when?** *Recommend:* keep D open but do not block closing INS-24 on it; G's height bias does not touch UA, which the daily energy leans on most.
3. **The tank and the SOC range: split off?** *Recommend:* move both to their own deferred entries (tank: INS-24's section 10, benched on Kozolec's boiler; range: spec 9's follow-up) and close INS-24 on rooms.

## Tasks

### 1. Live judgement (bench only, read-only on the site)
- `tests/roommodel_bench.py live [DAYS]`: from Kozolec's recorder (token `data/ha.kozolec.hlevcek.com`, history API with `end_time`), per day: the room sensor's `modes.tomorrow_kwh` as it stood at 18:00 the evening before and `modes.today_kwh` at 00:30 (the model's forecast, real weather forecast), the history spread's figure for that load from the device forecast sensor at the same times, and the heater's actual kWh (`sensor.bee_room_heater_energy`). And per heater start: the published room to absorb against the energy the heater took until the room reached boost or it stopped. Also the fit's figures per day (UA, C, G, hours, `half_diff`) for stability (bench C on live fits).
- Printed: per day and in total, MAE and bias in kWh for model-expected, model-normal, model-boost and the spread; the room MAE against INS-2's `k x rise` where the sensor recorded it; UA / C / G day to day (spread as % of mean).
- Test: `tests/test_roommodel.py::test_live_rows_pick_the_attribute_as_it_stood_at_the_hour` (a state list with three attribute updates -> the 18:00 value), on the bench's pure helper.
- Kozolec's recorder keeps ~10 days, so the bench appends each run's days to `data/history/kozolec-room/live.json`; run it about every 10 days until 14 heater days are in.

### 2. Close the loose ends found by task 1
- Days the model refused (no `source: room_model`): list each with its `thermal_reason`; a refusal from the half-window C check while UA agrees is a bug in the check (the daily energy does not use C) - then the C check only gates `room_to_absorb`, not the daily figures. Test `test_a_c_disagreement_alone_keeps_the_daily_energy`.
- A boost share stuck at 0.5 (`boost_share`'s `min_hours` 24 never met): report from the attribute; no change unless it stays 0.5 for the whole fortnight.

### 3. The plan reads the room's expected energy (only on decision 1's yes)
- `planning.room_series(expected_kwh: Dict[str, float], spread: Dict[float, float]) -> Dict[float, float]` - the spread's hourly shape scaled to the model's expected daily kWh for today and tomorrow (the hours keep the history's timing; the total is the model's); `coordinator._plan` uses it for a room thermostat whose `modes.expected` is known, the spread otherwise.
- Tests (`tests/test_planning.py`): `test_a_rooms_series_keeps_its_hourly_shape_and_takes_the_models_total`; `test_a_room_without_a_model_keeps_the_spread`.
- Bench: `forecast_bench.py cov kozolec` W1 / W2 under its own rule (the site series must not rise in hour-, day-ahead or noon-tomorrow MAE) - it cannot replay the model's past attributes, so state that and judge on task 1's live numbers instead; the planning sensors' target / minimum before and after on the same day, side by side.

### 4. Close
- TODO: INS-24 to *Built - waiting for live validation* after task 1's first report, closed after the owner's judgement; tank and range as their own entries (decision 3). `AGENTS.md` row for `roommodel.py` gets the live numbers.

## Bench measurement, per site

Only Kozolec has a room thermostat with a model (Bee Room); the Bathroom IR Panel is reported as "no model, data limit", Home has none. Report kWh first, % beside it: daily MAE and bias in kWh, MAE as % of the mean daily heater kWh, per day and in total, model against spread, and the room MAE in kWh against INS-2's. A room heater is a steady load by the repo's classes (one element, on / off); there is no variable-load row for this item. Days with a reset, a restart before 00:30, or the heater manually off are listed and left out of the totals, with their count.

## Risks

- Two weeks of December is one regime (cold, little sun): the sun term and G are barely tested. Say so in the report; the next shoulder season is the real check of the sun term.
- The attribute history is only as good as the recorder's attribute rows; a missing 18:00 snapshot drops that day, never interpolates it.
- Task 3 changes the SOC target and minimum on Kozolec, which Load Juggler acts on. Behind decision 1; compare the two plans side by side for a few days before relying on it.

## How it is judged

Under the owner's 2026-10-21 rule: the model is the cleaner, physical solution and stays unless task 1 shows a really big loss (clearly worse MAE on both daily energy and room, or a wild fit) - then it is an implementation fault, recorded under "Things already ruled out" with what was tried. Anything smaller is written into the commit and `AGENTS.md` and the model stays; the owner reads the MAE and bias and decides.

## Overlap with INS-40 / INS-41

None: the room model reads the heater's own meter and the room temperature, not the detector's runs.
