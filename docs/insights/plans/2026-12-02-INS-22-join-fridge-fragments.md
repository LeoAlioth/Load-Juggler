# INS-22: the nightly run joins fridge / freezer fragments to a named fridge - plan

**Goal:** once a day, after the day's repair, an unnamed signature that can only be a piece of a named fridge or freezer takes that fridge's name, so its energy counts toward the fridge.

Planning only (2026-12-02). Nothing here is built.

## What the TODO entry and the code establish

- The fragments: one fridge over several signatures - Kozolec's two over ~30, Andrej's over #72, #8, #37, #89 (the owner joined #72, #8, #37 by hand on 2026-10-20; #89, 69 W, 8 min, 11 runs, stayed under the naming bar).
- Joining today is the owner's only: `naming_name` with an existing name, and `naming_adopt` (`config_flow.async_step_naming_adopt` ~850 -> `Detector.adopt` ~7935, offered when `predecessor_of` finds a stale named pair). `adopt` **moves** the name: the old signature goes unnamed (#8 went unnamed when #37 adopted it).
- A named load is keyed by its **name**, not its signature (`Fleet.names()`, `insights/named.py`), so giving a fragment the fridge's name already adds its energy to the fridge's sensor and statistics. Under INS-36 that is exactly a family: no signature merge is needed.
- Auto-naming (INS-21): pure `insights/autoname.py` (recogniser `fridge_failures` ~110, `SAME_WATTS` 0.25 ~65 - decides only whether a NEW name is needed, never joins; tombstones `buried` ~257; `decide` ~283), HA half `autonaming.AutoNamer.async_check` (~105), run **hourly** from `DetectionRunner._check_named` (`detection.py` ~1248).
- The daily repair (`Fleet._repair` ~8639) has every detector's runs of the finished day (`det._day_log`, cut at the day's end ~8651) - the only place that sees whole days of run windows. `Pair.runs` keeps only `RUN_MEMORY` (12) windows, about half a day of a fridge.
- **Owner's decisions 2026-10-20 (already made):** the check (this and INS-21's) runs over the daily repair, not hourly, one day counting once toward the 3-day hysteresis (`DAYS_TO_NAME`); a join takes effect at once and the energies add up; `naming_adopt` keeps BOTH signatures on the load. **Order (2026-10-21):** bench it after INS-9 has landed.

## Owner decisions still open

**Decided 2026-12-02 (the owner):** 1 yes - build after INS-36 tasks 1 and 3, not after INS-9. 2 yes, the band is `max(3 x the named fridge's power_mad, the phase's noise)` - **but the owner is unsure about a hard 10 % ceiling**: the bench sweeps the ceiling (10 / 15 / 20 % and none) and reports right / wrong joins and kWh per setting; the winner ships as the default, per the dial rule. 3 yes (non-overlap over the 3 hysteresis days with >= 10 runs; a piece fitting two named fridges joins neither; Kozolec's fridges are the main false-join test).

The options as first written:

1. **Order: INS-9 is now deferred (parked). Still wait for it?** *Recommend:* no - build after INS-36 tasks 1 and 3 instead (score by signature; families only by name), since a join here is a name, and INS-36 is what makes a name a family and nothing more.
2. **How close in watts?** The entry says "about 10 %"; the repo rule says measure it. *Recommend:* within `max(3 x the named fridge's power_mad, the phase's noise)` and never beyond 10 % of its watts - the named fridge's own spread decides, 10 % is the ceiling (a judgement of what to show, not of the instrument).
3. **Overlap evidence over how many days, and Kozolec's two fridges?** Two fridges of similar size that rarely run at once would pass every test. *Recommend:* the non-overlap must hold over the same 3 days the hysteresis counts, with at least `FRIDGE_MIN_RUNS / 4` (10) runs of the fragment in them; and a fragment that is a candidate for two named fridges joins neither (ambiguous = no join). Kozolec's fridges become the bench's main false-join test.

## Tasks

### 1. The day's run windows per signature (detector, pure)
- `Detector.day_windows: Dict[int, List[Tuple[float, float]]]` - signature id -> the finished day's run windows, written in `Fleet._repair` from the day's runs (`signature_of` their pair), the last 3 days only (`DAYS_TO_NAME`); stored, old libraries load with `{}` (no generation bump).
- Test `tests/test_detect.py::test_the_days_repair_keeps_each_signatures_run_windows_for_three_days`: two repaired days, windows per signature equal the day log's; a fourth day drops the first.
- Bench: `invariance` 0 (written on the readings' clock).

### 2. The join rule (pure, `insights/autoname.py`)
- `def join_target(f: Facts, named: Sequence[Tuple[str, Facts]], windows: Dict[str, List[Tuple[float, float]]]) -> Optional[str]` - the named fridge / freezer `f` belongs to, or None. Conditions, all of them: `f` unnamed, not metered, not buried; same phases; watts within decision 2's band; `overlaps(windows[f], windows[named]) == 0` over >= 10 of `f`'s runs; `f`'s daily energy no more than the named fridge's (a fragment, not the fridge); `recognise(f)` is a fridge or undecided, never another kind (`heater_failures` passing = another kind); exactly one named candidate passes.
- `def overlaps(a, b) -> int` (the same test as `Detector._overlaps`).
- Tests (`tests/test_autoname.py`): `test_a_fragment_of_a_named_fridge_joins_it` (Andrej #89-like: 69 W, 8 min, 11 runs, never overlapping a 72 W named fridge -> its name); `test_a_fragment_that_ran_with_the_fridge_does_not_join`; `test_a_63_watt_load_beside_a_72_watt_fridge_does_not_join` (Andrej #929 / #109); `test_a_fragment_matching_two_named_fridges_joins_neither` (Kozolec); `test_a_buried_fragment_is_not_joined` (the owner's removal wins).

### 3. Run it over the daily repair (HA layer)
- `AutoNamer.async_check` runs when `fleet._repaired_to` has advanced since its last run (stored), not on the hour; `async_dashboard` stays after every pass. The join goes through the same hysteresis as a new name (`tick` / `ready` on a candidate keyed `join:<name>`) and the same rename path; a joined fragment is a mark like an auto-name, so `reconcile` and tombstones cover the owner undoing it.
- `Detector.adopt`: keep the old signature's name (drop the `m.name = None` loop) and do not carry its energy over (`carried_wh`, the hourly copy), since both now count under the name. Test `test_adopting_keeps_the_name_on_both_signatures_and_counts_each_once`. The adopt page's description (`config_flow` strings `naming_adopt`, en + sl: "stops carrying the name") changes with it; the sl line goes on *Translations: to review*.
- Test `tests/ha/test_autoname_daily.py`: no check between repairs; one check after `_repaired_to` moves; a restart does not repeat a day.

### 4. Bench
- `python3 tests/autoname_bench.py` extended with a `join` section: for each site's live export (`data/autoname/{home,kozolec,andrejg}.json`) and replay library (`lib_home`, `lib_kozolec`), every join the rule makes, with watts, runs, kWh joined.
- **Truth and false joins:** Andrej - the owner's 2026-10-20 joins (#37 into #72 / #8) must be made, #929 (63 W) and #109 (53 W) must not; Home - the unnamed phase-C ~65 W pieces (40-150 s, evidence <= 0.75; INS-28's #340 / #76) must not; Kozolec - fragments of fridge A must not join fridge B. Andrej's export has no run windows, so its overlap test is skipped there and stated as such; Home and Kozolec run from the replay with windows.
- **Energy:** per site, kWh joined right vs wrong (wrong = a joined signature whose credited energy is another load's, from `energy_bench.py` attribution on the same replay), and the fridges' capture / impurity on the card with the rule's joins pooled like a signature (INS-36's `BY=signature`, fed the join list; Kozolec's "Fridges" row, heuristic truth `bench._fridge_runs`). Fridges are steady loads; report the variable loads (office plug, Server UPS, Blaževa Soba; Kozolec water pump) only to show no join touched them.

## Risks

- A wrong join merges two loads under one name. Strictness (all conditions, ambiguity = no join, 3-day hysteresis) and the owner's rename / forget with its tombstone limit the harm; the energy is already detected, only its label moves.
- Three days of windows still miss a rare overlap of two near-identical fridges.
- INS-40's wrong closes produce short runs that look like fragments (and may hide overlaps); INS-41's fragmentation multiplies candidates on sub-meters. A fragment on a sub-meter joins only a fridge named on that meter or the grid twin it files into (`identity`).
- Moving INS-21's check from hourly to daily delays a first auto-name by up to a day (accepted by the owner 2026-10-20).

## How it is judged

A naming change, not a detector change: the card does not move by pair. It ships when the bench makes the known right joins, makes none of the listed false ones, and the kWh joined wrong is a small share of the kWh joined right (a big win at one site - Andrej's or Kozolec's fridges whole - with a small loss elsewhere ships). The adopt change is the owner's decision of 2026-10-20 and ships on its test.

## Overlap with INS-40 / INS-41

No shared code. INS-41 attacks the same symptom (one load in many signatures) at its cause on sub-meters; this joins what is left, by name. If INS-41 or INS-32 cut the fragment count, this rule simply finds fewer candidates - build order INS-36 -> INS-32 / INS-41 -> INS-22 keeps the bench honest.
