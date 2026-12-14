# INS-36: signatures joined from pairs on a shared rise or fall group; families only by name - plan

**Goal:** a signature is exactly the pairs joined on a shared rise or fall group (loosely alike, never overlapping, input-split siblings in), and no name ever joins signatures - a name makes a family and nothing more.

Planning only (2026-12-02). Nothing here is built. Folds in the two INS-29 leftovers (task 5).

## What the code already does

Most of the definition is built; the plan is the remainder, not a rewrite. `insights/detect.py`:

| piece of the definition | where | state |
|---|---|---|
| input-split siblings join | `Detector._join_signatures` (~7153), first loop: pairs of one device (`_home`, the start+stop pair key since mixture filing, `device_of` ~7519) and phase set join unconditionally | built |
| shared **fall** group joins, loose PF / length / watts, overlap never joins | `_join_shared_stops` (~7225), `_loosely_alike` (~7205), `_overlaps`, `JOIN_*` (~854-863); commit f265024 (Home 26 joins, Kozolec 5, every known owner right) | built |
| shared **rise** group joins | nothing: two pairs with one start group and different stop groups stay two signatures unless `_join_neighbours` catches them | **missing** |
| length split never joined | `_join` refuses `takes_len` failures (~7256) | built |
| families only by name | `_join_signatures`' second loop joins signatures that wear the same name and are `alike`; `_join_neighbours` (~7180) joins signatures whose start groups neighbour (the kiln drift, 2026-10-26) | **to change** |
| what a user names | `rename` writes the name to every pair of the signature; `Fleet.names()` and `insights/named.py` key the named load by NAME, so a family's energy already sums across signatures | built |
| the bench sees signatures | `tests/energy_bench.py` `sid_of` (~725) scores **pairs**; f265024: "the scorecard does not move, it cannot see joins" | **missing** |

Joins run where the daily rewrite runs (`Fleet._repair` -> `det._join_signatures()`, ~8676) and on load (`_assign_signatures`), so they are on the readings' clock and slicing-invariant by construction.

## Owner decisions

**Decided 2026-12-02 (the owner):**
1. Shared rise join: the recommended conditions (loose likeness, overlap rule, stop-side watts alike, partner evidence), with a rise tolerance of about **twice the switch-off (fall) group's range**; bench it, sweep around that.
2. Names stop joining from now on; stored signatures stay as they are (no split pass).
3. `_join_neighbours` is **dropped** - it has been dead since the pairs were re-keyed (its `cluster(home)` lookup always returns None, INS-41 analysis), so no bench result ever had it.
4. The length split never blocks a join (`_join`'s `takes_len` refusal goes); it may still separate a load's runs. Guards stay: overlap rule, the 4x length check, size likeness. This carries the INS-41 fix (prototype: Talno gretje's main signature 47 % -> 83 % of 12.94 kWh); INS-41 itself keeps only the stop sizes skewed by concurrent small loads and the sub-meter library eviction.

The options as first written:

1. **A shared rise group is weaker evidence than a shared fall group. Same loose test, or stricter?** Rise groups are wide on purpose (the hidrofor's is ~51 W to hold its inrush), and a start group can hold another load's starts (Hidrofor's 960-1056 W surge starts beside a 1 kW heater, the guard at ~5910). *Recommend:* the same `_loosely_alike` plus the overlap rule, but per-phase watts compared on the **stop** side (the pairs' learned stop/start ratio x start), and the pair must close on its partner fall group above chance (`partner_evidence`), not merely share the rise. One extra condition, no new dial beyond the bench sweep of `JOIN_POWER_FACTOR` (1.25 / 1.5).
2. **Name-joining goes: also split what names already joined?** *Recommend:* stop joining on a name from now on; leave stored signatures as they are (no split pass, no generation bump). The energy per name is unchanged either way, since named loads are keyed by name.
3. **`_join_neighbours` (start groups side by side): keep, or let the grouping do it?** It is a group-level join made at signature level. *Recommend:* keep it until INS-32 task 2 (a join test on the piles' full spread) lands, then bench it off; drop it if the kiln stays one family by name and its signatures stay at most two.

## Tasks

### 1. Score by signature (bench first, no detector change)
- `tests/energy_bench.py`: dial `BY=signature` - `sid_of` maps a pair id to its signature (`det._pair(id).signature`, a meter's `"Mansarda@<sig>"`); `per_pair` keyed by it. Print `sigs90` beside `pairs90` / `groups90` (`n90`, ~826).
- Test `tests/test_energy_bench.py::test_scoring_by_signature_pools_a_signatures_pairs`: two pairs of one signature, each 40 % of a load's energy -> by pair neither owns it (capture 0), by signature the load is owned (capture 80 %).
- Bench: the baseline card twice, `BY=pair` and `BY=signature`, Home and Kozolec, hidden / circuits / fed. This is the reference every later task is judged against.

### 2. Shared rise group joins
- `Detector._starts_of(self, sid: int) -> Dict[int, float]` (mirror of `_stops_of`), `Detector._join_shared_starts(self) -> None` (mirror of `_join_shared_stops`, plus decision 1's partner condition); called from `_join_signatures` after `_join_shared_stops`.
- Tests (`tests/test_detect.py`, beside `_stop_shared`): `test_pairs_opening_on_one_rise_group_are_one_signature` (one start, two stop groups of a load whose stop sits lower - Home's old upright freezer - one signature); `test_pairs_on_one_rise_group_that_ran_at_once_stay_apart`; `test_a_shared_rise_group_with_a_different_stop_size_does_not_join` (stop watts beyond `JOIN_POWER_FACTOR`).
- Bench: `card BY=signature`, base vs task 2. Truth checks: Hidrofor (3 rise groups, 1 fall) one signature holding >= 90 % of its credited kWh (`sigs90` 1); the Kozolec fridge compressor's runs (`bench._fridge_runs` heuristic truth, the "Fridges" row) in at most 2 signatures; every new join listed with its pairs' owners (`attrib`), wrong joins counted in kWh.

### 3. Families only by the name
- `_join_signatures`: delete the `named` loop. `_join` keeps refusing two differently named signatures.
- Tests: `test_two_signatures_named_alike_stay_two_signatures_one_family` (both wear the name, `names()` lists both pair ids, `signature` differs); the existing naming tests stay green.
- Bench: none on the card (names do not exist in a replay). Offline on the live libraries (`tools/dumplib.py` style dump): signatures before/after a load of the library; named energy per name identical.

### 4. Card and docs
- The card's headline stays by pair until the owner says otherwise (decision for after task 2's numbers); `BY=signature` reported beside it in the commit.
- `AGENTS.md` Terms: drop "*The behaviour change ... is still to come*" from the rename-status line.

### 5. INS-29 leftovers (small)
**(a) A name carried over a reset lands on another load's run.** `Fleet._file_as` (~9607): for a meter holding several devices, `self.main.awaited(m)` keeps the run in the grid library whenever ANY waiting name looks like it, and `Detector._reclaim` (~7885) then gives that name to the first unnamed alike pair - a pair of one stray run (Sušilna's heater run on grid #628 took Le Hottie). Fix: `name_descriptors` (~7845) also carries `"where": most_specific(pair.locations, pair.count, ...)`; `awaited` and `_reclaim` accept a name only where the run's meter is that place (or the place is `"main"` and no meter owns the run), and `_reclaim` only on a pair with `count >= YOUNG_COUNT`.
- Tests: `test_a_carried_name_does_not_take_a_run_its_meter_owns` (orphan "Le Hottie" where Mansarda; an alike run owned by Sušilna stays the meter's, no grid pair named); `test_a_carried_name_waits_for_a_pair_of_a_few_runs` (one run: unnamed; third: named).
- Bench: `card RESTART=1` invariance unchanged; no card move expected (the replay carries no names). Live check after deploy: no grid pair whose name's `most_specific` place differs from where it was given.

**(b) The grid's other Le Hottie-named signatures (#179, #4041, #3250, #10784, #931) look badly located.** A read-only check first: from the live diagnostics, each one's `locations` and its last `RUN_MEMORY` run windows against Le Hottie's program-state history (the truth set `truth_bench.py fetch` already reads). Report per signature: runs inside an oven program / outside, kWh. Clearing a name is the owner's click (`load_insights.name_load` with an empty name); no code unless (a) does not explain them.

## Bench measurement (tasks 1-3), per site

`python3.14 tests/energy_bench.py card BY=signature` then `diff` against task 1's baseline, each move beside its noise band. Report per site (Home, Kozolec, the third site), hidden / circuits / fed, capture / impurity % **with kWh caught and kWh wrong beside them**, split into **steady** (Home: Polnilnica, Susilna, Hidrofor, Workshop boiler; Kozolec: boiler, car charger, pond, pond EVSE, IR panel, well pump) and **variable** (Home: office plug, Server UPS, Blaževa Soba; Kozolec: water pump). Plus `sigs90` per load, and `invariance` (0 sessions must differ: the joins are daily). The truth card (`truth_bench.py card`) for the Hidrofor and the kettle / panini press: joins must not mix them.

## Risks

- A wide rise group shared by two loads joins them (the Hidrofor / 1 kW heater case). Guard: decision 1's stop-side watts and partner evidence; listed joins checked against owners.
- `Pair.runs` remembers only `RUN_MEMORY` (12) windows, so "never overlapped" is judged on few runs; a rare overlap is missed. Acceptable for now: INS-22 has the same limit and the run-lifecycle steps store (10 days) is the later fix.
- INS-40's wrongly closed runs shorten runs and hide overlaps; INS-41's fragments multiply pairs to join. Both make this rule look better or worse for reasons outside it - bench on the same commit and say which INS each loss traces to.
- The card by signature moves the ownership line: a load can jump by its whole share. Read it with the band; the share-credited pair is the smoother check.

## How it is judged

Tasks 2 and 3 are the definition the owner gave on 2026-11-02, so they are the cleaner, physically meant solution: they ship unless the signature card shows a large loss (a wrong join costing a steady load several kWh, or Kozolec's impurity beyond its sub-point band). A big gain at one site (Hidrofor in one signature) with a small loss elsewhere ships. Task 3 has no bench and ships on the rule. Task 5(a) is a bug fix: it ships on its tests and an unchanged invariance.

## Overlap with INS-40 / INS-41 (being analysed by other agents)

- **INS-41** (sub-meter fragmentation): joining pairs into signatures is one of its remedies. This plan touches only the signature level; the group width is INS-32's. If the INS-41 analysis proposes a signature-level join, it should be this task 2, not a second rule. Hiša's Talno gretje (49 signatures) is a good extra case for task 2's bench.
- **INS-40** (long runs closed by other loads' falls): no code overlap; its closes feed the run windows this plan's overlap rule reads. Bench both on one commit.
