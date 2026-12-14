# INS-32: the mixture grouping's two weaknesses - plan

**Goal:** one load whose step size wanders evenly ends in one step group, and dropping one step no longer re-founds groups for hundreds of later steps.

Planning only (2026-12-02). Nothing here is built.

## What the TODO entry and the code establish

- Grouping is the mixture since 2026-10-29 (`dev/run-lifecycle-results.md`, "Mixture the only grouping"). Live: `Detector._by_mixture` (`insights/detect.py` ~6967) puts a step in the most likely group of its key within `MIX_JOIN_WIDTHS` (2, ~411) of its centre, else founds one. A group's width is `_mix_widths` (~6940): `max(floor, c.mix_sd)`, the floor sqrt(2) x the phase's quietest noise (with its relative noise at that size); `mix_sd` is set only by the daily pass.
- Daily: `Detector.mix_daily` (~6360). Split: one curve against two by BIC (`_mix_two` ~5075, constrained EM, cannot-link pairs from overlaps); piles closer than `MIX_SPLIT_FAR` (4) floors split only on overlaps. Join: neighbouring groups of one key whose centres are within `MIX_JOIN_WIDTHS x max(fa, fb)` (their fitted widths) are tested one curve against two on their steps together; rise groups sharing a partner fall group join whatever their spread (the hidrofor rule). A group's steps for both tests are `StepGroup.recent`: the last `STEP_MIN_S` (2 days), beyond that the newest `STEP_MAX` (100) (`_kept_steps` ~1622) - the TODO's "last `MIX_KEEP`".
- **Weakness 1:** a load wandering uniformly over +-3 % (a 120 W pile at 2 kW) stays two groups 62 W apart: each half's fitted width is about a quarter of the pile, so 62 W is beyond 2 x either width and the join test is never reached. Its runs still file as one device only where both rise groups pair with its stop group (`device_of` ~7519). Even when reached, a Gaussian BIC can prefer two curves on a flat pile - flatness is not evidence of two devices.
- **Weakness 2:** `test_a_step_dropped_moves_few_later_steps_to_another_cluster` (`tests/test_detect.py` ~6525): with one step dropped, 0-22 of 1,459 later steps move in 18 of 20 draws, 54 and 212 in two (density groups: at most 17). The test runs `_classify_step` alone; **the daily joins are not run**, so how much the daily pass already repairs is not measured.
- Ruled out already (detector `AGENTS.md`, "Things already ruled out"): a 2 / 3 / 5x size ceiling on a group, `GROUP_CEIL` (Kozolec devices 84.7 -> 70.6-79.2); re-keying the devices filed under joined groups, `PAIR_FOLD` (Kozolec 84.7 / 3.3 -> 83.3 / 4.7); `VALLEY_SIGMAS` for **cutting** the density (worse at 0.5 / 1 / 2). A valley test for **joining** two mixture groups has not been tried.

## Owner decisions

**Decided 2026-12-02 (the owner):** 1 yes (join unless co-ran above chance or a valley deeper than count noise; reach on both piles' robust spread; BIC stays for the split). 2 yes (measure with the daily pass first, task 4 only if it fails). 3 yes, the join stays within one key (phase pattern, direction, owner meter) - **but the input state is not a hard cut-off**: two neighbours that differ only in input state may join when nothing else separates them (no co-running, no valley). Test to add in task 2: `test_neighbours_differing_only_in_input_state_can_join`. Note: the INS-41 replay found Talno gretje's starts in one group (423 of 446); the four groups of 2026-10-30 were the live library's, so task 2's case is the evenly wandering loads and the Talno gain is mostly INS-36's.

The options as first written:

1. **What joins two neighbouring groups: a Gaussian BIC, or "no evidence of two devices"?** The run-lifecycle draft says keep steps together until there is evidence of two devices - a valley deeper than count noise explains, or overlap. *Recommend:* the draft's rule for the join: two neighbours of one key join unless (a) they co-ran above chance (`_co_evidence`, cannot-link) or (b) the steps of both, binned at the floor width, show a valley between the centres deeper than Poisson count noise at `ABOVE_CHANCE_ODDS` (the existing count rule, no new constant). The reach test becomes `gap <= MIX_JOIN_WIDTHS x robust_sd(both groups' steps)` instead of each group's own width. The BIC stays for the split.
2. **Weakness 2: fix, or accept once measured with the daily pass?** *Recommend:* measure first (task 1). If the daily joins bring every draw under the density's 17, close it as handled. If not, bench the TODO's other idea (a group's width from all its steps, a running Welford sum, instead of `recent`) and keep it only on a card win.
3. **Group key unchanged?** The join stays within one key (phase pattern, direction, owner meter, input state). *Recommend:* yes; widening the key belongs to INS-41's analysis, not here.

## Tasks

### 1. Measure weakness 2 with the daily pass (no detector change)
- `tests/test_detect.py`: a twin of the test that calls `det.mix_daily()` every 864 steps (one simulated day at the 97 s spacing) and compares the groups each step ends in through `_final`. Assertion to settle: `max(moved) <= 17` (the density's figure); if it fails, the numbers go into INS-32 and task 4 runs.

### 2. The join on the piles' full spread
- `Detector._valley_between(self, a: StepGroup, b: StepGroup, floor: float) -> bool` - True when the binned count at the gap's deepest bin is below both piles' shoulders by more than chance allows (`above_chance` on the shoulder count against the valley's expectation).
- `mix_daily`'s join loop: reach `b.watts - a.watts <= MIX_JOIN_WIDTHS * max(floor, _robust_sd(steps of a and b))`; join unless `_co_evidence(a, b)` or `_valley_between(a, b, floor)`. The hidrofor shared-partner rule stays as it is.
- Tests: `test_a_load_wandering_evenly_over_six_percent_is_one_group` (2 kW, uniform +-60 W, 400 steps, live then `mix_daily`: one group after the pass); `test_two_tight_piles_ten_floors_apart_stay_two` (the owner's -12 -10 -8 / +8 +10 +12 example at 1 kW, floor 4 W: two); `test_one_wide_pile_is_one_group` (-12 -7 -2 +2 +7 +12: one); `test_neighbours_that_ran_at_once_never_join`; `test_mixture_daily_splits_two_piles_and_joins_one_device` stays green.

### 3. Bench task 2
- `python3.14 tests/grouping_bench.py home` and `kozolec`: per metered device its groups, its share in its main group (fragmentation) and the share of those groups' steps that are other devices' (merging), base vs task 2. Plus the circuit site `home-hisa`: Talno gretje's 560-659 W sightings (four groups on 2026-10-30) - target one or two.
- `python3.14 tests/energy_bench.py card` (by pair, and `BY=signature` if INS-36 task 1 has landed), `diff` against base with the noise band; `invariance` 0. Per site (Home, Kozolec, the third site), hidden / circuits / fed, capture / impurity with kWh caught / wrong, **steady** (Home: Polnilnica, Susilna, Hidrofor, Workshop boiler; Kozolec: boiler, car charger, pond, pond EVSE, IR panel, well pump) apart from **variable** (office plug, Server UPS, Blaževa Soba; Kozolec water pump). `groups90` per load must fall or hold.
- Truth card (`truth_bench.py card`): kettle vs panini press on Mansarda B and the oven's elements vs microwave on Mansarda C stay apart; Hidrofor rises found.

### 4. Only if task 1 fails: the width from all steps
- `StepGroup` keeps `n, mean, m2` over every step it took (stored; `from_dict` defaults for old libraries, so no generation bump); `_mix_widths` reads `max(floor, sqrt(m2/n))` capped by the robust width of `recent` (a tail must not widen it - Kozolec's boiler, `_robust_sd`'s note).
- Test: task 1's twin with this on. Bench as task 3.

## Risks

- Joins chain: A joins B, the wider AB reaches C (a 446 W chain once, the comment at ~6420). Guard: the reach uses the robust spread of the two piles only, the loop's `break` on the first far neighbour stays, and the valley test runs on the joined steps each time.
- Joining groups does not re-key the devices already filed under them (`PAIR_FOLD` ruled out), so old pairs stay separate until INS-36's signature joins pull them together; new runs follow `_final`. Judge task 2 by signature where possible.
- Two real devices of near-equal size that never co-run (Kozolec's two fridges, 40-75 W) can merge. That is the draft's accepted trade (no evidence, one group); the fridges' heuristic truth row shows the cost.
- At small sizes the floor dominates and the valley test has little to say; `SIGNATURE_REACH_NOISES`-style floors elsewhere suggest a similar floor may be needed - only if the bench shows small-load merging.

## How it is judged

The draft's rule (no split without evidence of two devices) is the physically meant one, so task 2 ships unless the card shows a large loss; a clear fragmentation win at Home (Talno gretje, the wandering 2 kW piles) with a small loss at Kozolec ships. Task 4 is a tuning change and needs a card win.

## Overlap with INS-40 / INS-41 (being analysed by other agents)

- **INS-41 is the same mechanism as weakness 1.** Its first cause, "the grouping cuts at every density minimum", is this join test on Hiša's Talno gretje (560-659 W in four groups). Keep one implementation: this plan's task 2 owns the mixture join; INS-41's second cause (a step size contaminated by a concurrent small load) stays INS-41's. Whichever is built first, the other benches on top of it, not beside it.
- **INS-36** joins at signature level what this plan cannot re-key at group level; build INS-36 task 1 (score by signature) first so both are judged on the same card.
- **INS-40**: no overlap in code; its wrong closes change which fall groups become partners, which the hidrofor join rule reads.
