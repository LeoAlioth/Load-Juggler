# Detector and integration (custom_components/dynamic_ocpp_evse/insights)

## The dials

Every tunable in the detector, what it does, whether it should exist as a
fixed number at all, and what has actually been measured. **Kind** is the
thing to check first:

- **count** — a multiple of something measured per reading. The good kind:
  one value serves every site.
- **ratio** — a relative tolerance. Usually fine, occasionally hides a count.
- **physical** — an absolute number about the world (watts, seconds). A
  candidate for replacing with a measurement; see the one rule above.
- **policy** — what to put in front of a person. Legitimately a judgement.
- **budget** — memory or time bounds. Change for resources, not accuracy.

"Tested" means swept against sub-meter ground truth unless it says otherwise.
*Not tested* is the honest default and most rows have it. Values are those in
the code; the sweeps are over the ten tuning days (8–17 Sep) unless marked as
held out (18–22 Sep).

**Kiln figures dated before 2026-09-23 are the OLD kiln metric**: signature
counts in a power band. That band also caught two other 3 kW single-phase
loads at Home, 2.5 and 5 minutes long, that run on days the kiln never fired.
And a signature averaging 5395 W against one at 5436 W moved 39 sessions in or
out of "full-size". Compare old figures with each other, not with new ones.
`bench.py kiln` now counts what was filed INSIDE the firings, against the 437
pulses the grid meter itself shows in them.

### Reading the meter

**Periodic or change-driven?** Read off each sensor's own history (the gaps
between recorded rows, the recorder skipping unchanged values; script in the
2026-09-30 session, `sensor_kinds.py`): Home's Shellys report on a fixed beat
(Susilna and the server UPS 60 s, the hidrofor 10 s, the EVBox 10 s), the 3EMs
every 5-16 s on change, the SolarEdge house reading is a template that moves
whenever either input does (median 1.9 s), the workshop boiler every 146 s;
Kozolec's Multiplus 5.2 s (62 % at the beat), the bug lamp and pastir 10 s,
the pond EVSE 10 s, the Shellys 60 s. What it buys: on a periodic sensor a
step's true moment is anywhere in the beat before the reading; on a
change-driven one it is at the reading. The detector's per-phase `interval`
(median gap) already carries the useful part of this for pairing tolerances;
a periodic flag would add the timing-uncertainty shape only, so nothing was
built (the owner asked whether knowing helps, 2026-09-30).
The Shellys' 60 s beat was not the devices' limit: their outbound WebSocket
to Home Assistant was off, so the integration only polled them once a minute.
Enabled on all of Home's Wi-Fi Shellys 2026-09-30 (as at Kozolec before); from
then on they push on change like the 3EMs, and history before that date keeps
the 60 s cadence. Site notes: HA_Configs/home/NOTES.md.

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `QUANTUM_MIN_SAMPLES` | 40 | changes to see before a resolution is believed | budget | 20–200 | estimator checked on real sensors (1 W, 0.01 A, 0.1 A found correctly); not swept |
| `QUANTUM_PERCENTILE` | 0.05 | which low percentile of changes is the quantum candidate | ratio | 0.01–0.2 | as above |
| `QUANTUM_LATTICE_TOL` | 0.25 | how close to a whole multiple a change must be | ratio | 0.1–0.4 | as above; without the lattice check Home got 37/38/58 W phantom floors |
| `QUANTUM_LATTICE_SHARE` | 0.9 | share of changes that must sit on the lattice | ratio | 0.7–0.98 | as above |
| `MIN_NOISE_W` | 7 | floor under measured noise; also the user's min-step setting | physical/policy | 5–80 (UI offers 5–80) | **swept 10 / 7 / 5 / 3 (2026-10-27)**, Home 15-25 Oct + Kozolec + Andrej, fed devices capture / impurity: Home 40.1 / 7.1, **40.6 / 6.8**, 42.0 / 7.3, 40.7 / 6.9; Kozolec 86.0 / 2.9, 85.2 / 3.9, 85.2 / 3.5, 86.0 / 2.2; Andrej 92.6 / 4.8, 92.2 / 4.6, 91.3 / 6.3, 92.1 / 4.6 (hidden impurity 6.6 → 13.1 % at 3 W). 7 chosen by the owner |
| `NOISE_MAD_FACTOR` | 3.0 | measured noise = this × median idle deviation | count | 2–6 | 3 / 4 / 5 on ten days (2026-10-01, see the constant's note) |
| `NOISE_WINDOW` / `REL_REFRESH_S` | 240 / 300 s | the noise is the median of the last 240 idle moves at every reading (`_slide`); the relative noise the median of its last 240, worked out every 300 s of the readings' clock | count / budget | — | **a fix (2026-10-04, exp4)**: in blocks of 120 counted from the first reading, one reading dropped moved every later block - see *The detector reacts to readings that should not matter*. 300 s against 3600 s and slid at every move, Home circuits only |
| `NOISE_REL_CAP` | 0.05 | ceiling on relative noise, so a bad signal cannot call itself all noise | ratio | 0.02–0.1 | not tested |
| `NOISE_REL_FLOOR_FACTOR` | **1.5** | level above which relative noise is measured, in units of `max(quantum, noise) / NOISE_REL_CAP` | count | 1–4 | **swept**: Kozolec's best absolute floor (300 W at 10 W noise) and Home's best factor both back-solve to 1.5. Replaced a flat 300 W |
| `GLITCH_FLOOR_W` | 200 | a house reading this far below zero is skipped as a glitch | physical | 50–500 | not tested |
| `IMPLAUSIBLE_BASELINE_W` | −400 | raises a repair when the idle floor goes this negative | physical | −1000 – −100 | not tested |
| `AMP_STEP_MEMORY` | 600 | current changes remembered for measuring the amps' resolution | budget | 200–2000 | not tested; measuring per pass instead silently disabled the PF gate |

### Finding steps and levels

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `SUSTAIN_SAMPLES` | 2 | readings a new level must hold before it counts | count | 2–4 | Kozolec: 3 ≈ `SUSTAIN_INTERVALS` 1.5 (86.3 vs 87.3 % wconc); 4 is worse (80.6 %) |
| `SUSTAIN_SECONDS` | 5.0 | ...and at least this long | **physical** | — | only until a reading's first moving gap (`CADENCE_GAPS`); was **defective** as the guard itself - below the 6 s sampling interval at both sites, so it never fired |
| ~~`SUSTAIN_INTERVALS`~~ | replaced by `SUSTAIN_CADENCES` (3, 2026-10-01; see *A meter's cadence*) | ...and at least this many measured sample intervals. 1.5 ≈ three readings at 6 s | count | 0–3 | **swept at both sites and the kiln; shipped.** Kozolec wconc 72.2 → 87.3 %, confirmed held out 73.8 → 84.2 %. Home held-out purity 64.6 → 68.3 %. Kiln (no sub-meter) best at 1.5: full-size sessions 272 → 317, spurious ladder 236 → 145; from 2.0 it loses pulses. Costs loads that wander rather than switch (NASA station); `ALIKE_MAD_SHARE` gives most of it back. Made the old surge detector blind — see `_declare_surge` |
| `SUSTAIN_AGREE` | always on (the switch removed 2026-09-30) | a new level is only the pending readings that AGREE with the newest; the ones before are the transition | switch | — | **shipped (gen 13).** The old rule took the median of everything away from the old level, so [1251, 1082, 436] - a sag, a half-caught switch, the stop - read as a 198 W step: it closed a 4-hour-old 179 W start and left the hidrofor's session open 7.8 h. Home purity 76.6 → 78.7 %, held out 75.0 → 78.6 %; hidrofor held out 208 → 213; Kozolec's boiler 499 / 337 → 500 / 339. The TIME away is still counted from the first reading that left - timing it from the agreeing readings alone cost the kiln a third of its pulses (399 → 264), whose off-gaps are two readings after a half-caught one |
| `SUSTAIN_AGREE_TOL` | 1.414 | readings agree within this many `noise_at`s... | count | 1–2 | swept 1.0 / 1.414 / 2.0: Home best at √2 (held out 76.8 / 78.6 / 77.1 %); Kozolec's boiler flat, its Scala2 prefers 1.0. √2 because two readings each carry the noise |
| `SUSTAIN_AGREE_REL` | 0.15 | ...or within this share of the step they are making | ratio | 0–0.25 | swept 0 / 0.1 / 0.15 / 0.25 on the kiln: 0 lost pulses (345 full-size) because phase A's off readings wander 19 W under load; 0.1-0.25 all ~395. 0.15 is the pairing tolerance, and the best for Kozolec |
| `SUSTAIN_AGREE_MAX_INTERVALS` | 12 | after this many intervals of readings that never agree, the old median decides - a wandering load | count | 3–∞ | swept 3 / 6 / 12 / 24 / ∞: flat from 12 up (Kozolec identical 12-∞), so it barely binds; kept as a safety net |
| `STEP_AT_HALFWAY` | always on (the switch removed 2026-09-30) | a step is dated at the first reading more than half-way to the new level, not the first that left the old one | switch | — | **shipped (gen 13).** Kiln single-leg 141 → 118, main signature x335 → x384; hidrofor held out 213 → 220; workshop boiler held out 29 → 38; Kozolec's Scala2 held out 67 → 53 (it ramps). The kiln's LENGTHS were already right (42.0 s against 42.0 s off the grid meter) |
| ~~`INTERVAL_PERCENTILE`~~ / ~~`INTERVAL_GAPS`~~ | 0.5 / 60, replaced by the moving gaps' cadence (2026-10-02; see *A meter's cadence*) | a reading's interval was this percentile of its last 60 gaps - its cadence, not the mean gap between recorded changes | ratio | 0.1–0.5 | **swept; shipped (2026-09-23)**: Home's three phases were 7.1/6.0/6.0 s from the running mean, all 6.0 with the median. Kiln full-size 305 → 337, ladder 130 → 92; held out, Home purity 76.7 → 77.6 %, Kozolec hidrofor 65 → 75. The median still read how often a value CHANGES once a leg held between polls (12-18 s for a 6 s meter changing on a quarter of its polls) |
| `CADENCE_GAPS` / `MOVING_PERCENTILE` | 600 / 0.10 | a reading's interval - its cadence - is this percentile of its last 600 gaps after a reading that moved past the noise; from the first such gap, stored with the phase | budget / ratio | — / 0.05–0.25 | p5 / p10 / p25 read off ten days of every meter (the table in `detect.py`): the 10th is the lowest that skips the Victron's once-a-minute refresh. The ONE gap measure since 2026-10-02 - sustain, silence, span, the event, corroboration and crowding windows, sample counts and the Fleet's tolerances (see *A meter's cadence*) |
| `CORROBORATED_STOP` | 1 reading / 0 s (inline since 2026-10-01) | a stop another leg of the same load vouches for passes on one reading | count | 1–2 | **swept; shipped.** 1 reading beats 2 (old metric: single-leg 80 vs 136 with the loose partner test). Off → on, inside the firings: full-size 353 → 399 of 437 pulses, single-leg 212 → 158, ladder 23 → 22. See the single-leg entry for the trade |
| `CORROBORATE_INTERVALS` | **1.0** | how close in time a partner leg must start and stop, in sample intervals (cadences since 2026-10-02: ~1.1 s at Home's grid by day, the median gap's 2.0 before) | count | 1–2.5 | **swept**: the merge test's 15 s let unrelated loads vouch for each other; 1.0 kept the most of the hidrofor (208 vs 196 loose). In cadences, one trial each on 66f190a (before the shortfall fix): 1.0 / 1.5 / 1.8 / 2.0 / 2.5 / 3.0 - kiln full-size 470 / 468 / 476 / 472 / 478 / 472, pump clean 482 / 486 / 482 / 489 / 492 / 484, inside the slicing noise; left at 1 |
| `CORROBORATE_BALANCE` | 0.7 | how near in power a partner leg must be | ratio | 0.7–0.85 | swept 0.7 and 0.85; 0.85 lost more single-leg than it saved |
| `CORROBORATED_CLOSES_ITS_EDGE` | always on (the switch removed 2026-09-30) | close the edge the partners vouched for, not the newest of that size | switch | — | kiln ladder 114 → 98, pulse length back toward the true 42 s; did not recover the hidrofor |
| `CORROBORATED_SPLIT` | always on (the switch removed 2026-09-30) | a leg whose start was bigger than the drop its closed partner vouches for is split: that part closes, the rest stays open as the coincident load | switch | — | **shipped (gen 13).** With the reading-level partner test it fired 164 times in ten days, 11 on the kiln, and cost Home 1.9 points held out; with only CLOSED partners: Home 77.6 → 78.6 %, held out 79.7 → 80.6 %, kiln main signature x385 → x397, single-leg 116 → 112, ladder 18 → 23. Kozolec identical || `BASELINE_EMA` | 0.02 | how fast the idle floor follows drift while nothing runs | ratio | 0.005–0.1 | not tested |
| `BASELINE_SEED_SAMPLES` | 24 | readings the first baseline is seeded from | budget | 12–120 | not tested |
| `BASELINE_SEED_PERCENTILE` | 0.25 | low percentile for the seed, so a load running at start is not the floor | ratio | 0.05–0.5 | not tested |
| `SLOW_FOLLOW` | 0.02 | how fast the tracked level follows drift, so a ramp is never a step | ratio | 0.005–0.1 | not tested |
| `Q_RECENT_SAMPLES` | 8 | idle readings the pre-step reactive median is taken over | count | 4–20 | not tested |
| `INRUSH_RATIO` | 2.5 | a start's first reading or level this many times the settled one is a motor's surge | ratio | 1.5–5 | on/off only; not swept. Checked physically: resistive loads (kiln, boilers) carry none, Kozolec's fridge carries +150 W. Home's Kompresor has never shown one, under old or new code |
| `INRUSH_SAMPLES` | 2.0 | ...if it lasts no more than this many sample intervals | count | 1–3 | not tested |

### Pairing steps into sessions

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `MATCH_EDGE_REL` | 0.15 | a step down pairs with a step up this close in size (or the noise) | ratio | 0.05–0.3 | **swept at both**, on top of sustain 1.5. Kozolec 0.10 → 84.1, **0.15 → 87.3**, 0.20 → 86.3 % wconc; Home 0.10 drops purity to 63.9 %, 0.20 costs the workshop boiler 57 → 40. Stays |
| `PAIR_TIE_BAND` | **1.0** | how much better a size match must be to override recency. 0 = best-fit, 1 = newest that passes. Above 1 is identical to 1 | ratio | 0–1 | **swept** at both: Home prefers 1.0 clearly (purity 67.6 vs 64.8 % at 0.5); Kozolec flat 0.5–1.0. Stays |
| ~~`PAIR_AGE_WEIGHT`~~ | removed | weighted ABSOLUTE age rather than rank when choosing | — | — | **swept 0–3 at Kozolec, then removed**: every positive value cost ~6 points. Recency rank carries the information, magnitude does not |
| `MAX_OPEN_S` | 86400 | a start whose stop never came is dropped after this | physical | 3600–172800 | not tested |
| `SETTLED_FOLLOW` (INS-8 a, **shipped 2026-10-20 with the fold, no dial**) | 0.25 | while a run is the only one on its phase and younger than `SHAPE_SETTLED_S`, the phase's level follows its readings at `SETTLED_FOLLOW` per reading (not `SLOW_FOLLOW`), so the run's followed size and the size it is booked at on closing (`_close`) are what it settled at, not its first ~3 s | ratio | 0.1–0.5 | benched with the fold: Hidrofor hidden size error +10.9 % -> -1.1 %, Home fed 65.0/10.6 -> 66.1/10.7 - see *INS-9 bench* below; not swept |
| `SETTLED_SHARE` (INS-9 2, **shipped 2026-10-20 with the follow, no dial**) | 0.35 | `_close` folds a multi-level run's leading falls (its start decay, declared by the grid as small falls that join the run as levels), each inside `SETTLED_SHARE` of the start and within `SHAPE_SETTLED_S`, into its start: booked at the level it settled at. Not shippable alone: Home fed impurity +2.4 and Hidrofor impurity 13.7 -> 29.8 | ratio | 0.2-0.5 | **shipped with the follow** (owner, 2026-10-20; every slicing 0 sessions differ, 66 replays); share not swept |
| the cross-meter gain (INS-9 1; `GAIN_RING` 200) | **plain behaviour since 2026-10-23** (the three dials `GAIN_FALLS` / `GAIN_MEDIAN` / `GAIN_UNGATED` removed) | the Fleet's cross-meter gain learns from falls as from rises, from every meter whose one clean step faced the grid's within `METER_GAIN_BOUND` (not only the meter the step was placed on), and reads as the median of the last `GAIN_RING` log ratios (a library from before the ring reads its mean) | budget | — | benched 2026-10-20 as dials: no site moved by a point on the card, Hidrofor 42.7 -> 47-48 % and Kozolec's boiler 69 -> 73 % on the edge truth card; the owner's rule (outcomes alike on every value: take the most unified code, drop the option) |
| `FOLD_SHARE` / `FOLD_S` (INS-9 2, edges.py `_ends`) | 0.35 / 60 s | an edge's window after a rise skips the opposite small steps that follow it, the window before a fall the same-way small steps that lead up to it (start decay, pre-stop drift) | counts of the step and seconds | — | **shipped 2026-10-22 as the default, no dial** (owner's yes): grid>Hidrofor conservation 44.2 -> 48.0 %, truth 42.8 -> 49.1 %; small losses (Kozolec Pond EVSE -1.8, mixed % +1.0 Kozolec / +1.3 third site, kettle grouping); 0 edges differ across slicings at all three sites - see below |
| `SAME_SPAN` (INS-9 3) | **removed 2026-10-22** | was: a step's windows end at the steps of every meter of its comparison | — | — | lost on the bench, removed with `Step.lat` and the peers plumbing; see *Things already ruled out* |

**INS-8 bench (2026-10-19, HEAD 9ed4b9f + the three dials, Home and Kozolec ten days + third site, `card SLICINGS=all`, capture / impurity % at SLICE=6, `data/scorecard/*ins8-*.json`).**
Base -> a / b1 / b2 / a+b1 / a+b2. Home devices hidden 32.7/14.2 -> 32.6/14.2, 32.7/14.2, 32.7/14.2, 32.6/14.2, 32.6/14.2; circuits 44.9/13.1 -> 43.7/13.0, 44.1/11.7, 43.8/13.7, 45.5/12.4, 43.8/13.3; fed 65.0/10.6 -> 66.1/10.7, 65.0/11.2, 65.5/10.8, 65.9/11.2, 66.5/10.4. Home partition fed 62.5/9.2 -> 62.6/9.4, 62.1/8.6, 62.6/9.2, 62.2/8.6, 62.8/9.2. Kozolec devices fed 86.9/2.1 and hidden 84.3/5.3: every variant within 0.1 point. Third site charger hidden 90.5/5.9 -> 90.7/6.2 with (a), fed 95.4/5.0 -> 95.2/5.0; b1, b2 nothing. Steady loads (Home: Polnilnica, Susilna, Hidrofor, Workshop boiler; Kozolec: boiler, car charger, pond, pond EVSE, IR panel, well pump) fed: Home 72.4/9.9 -> 73.3/10.1, 73.2/9.8, 72.5/9.8, 72.9/10.0, 74.0/10.1; Kozolec 87.1/2.1 -> 87.1/2.0 for (a) and (a+b), the b's identical. Variable loads (office plug, Server UPS, Blaževa Soba; Kozolec water pump) fed: Home 44.8/13.6 -> 46.1/13.0, 42.5/17.4, 46.2/14.7, 46.9/16.1, 45.7/11.9. Pump bench (Home fed): clean 667 of 798 -> 672 (a), 661 (b1), 667 (b2). Invariance: 6~1, 6~LIVE=1 and 0~6 differ in 0 sessions for every variant at every site and mode; 6~6R and L1~L1R in Home fed differ in 2 sessions in the base and in a, b1, b2, a+b2, 3 in a+b1 (the base's 2 are the standing restart difference). Pairing, Home fed: observed-stop share 73.7 % -> 73.1 (a), 74.2 (b1); within 20 % of start 74.2 -> 73.5 (a), 74.0 (b1); stops that closed nothing 7,778 -> 7,458 (a), 7,475 (b1). The 27 Sep 13:00-13:01 Hidrofor case does not reproduce at HEAD in any variant or the base (the pump's 865 W is a meter-taken share, its runs close at 6.6 and 0.8 min), so b1 and b2 were measured by the card alone; b2 changes nothing in Home fed's pump bench and moves Home circuits by a point, b1 changes Home circuits / fed by up to 2 points of impurity beside moves of the same size in the other direction at single loads (Server UPS, Polnilnica, office plug): inside the noise band of the 2026-10-04 card (Home circuits devices 2.6 / 1.9), which was measured on older code and is not a current band. Not decided; flipping any on is a detector change (generation bump) after the owner's call.

**INS-9 bench (2026-10-19/20, HEAD 9dc0cb9 + dials, Home / Kozolec ten days + third site + the two circuit sites, `data/scorecard/*i9-*.json`; capture / impurity % at SLICE=6, hidden / circuits / fed).**
Base -> `GAIN_FALLS+MEDIAN+UNGATED` (the energy card is the same with the edge dials on: they never reach it) / `SETTLED_FOLD` / `SETTLED_FOLD+SETTLED_START`. Home devices hidden 32.7/14.2 same, same, 32.6/14.1; circuits 44.9/13.1 -> 45.2/13.9, 45.2/13.2, 43.9/13.1; fed 65.0/10.6 -> 64.2/11.0, 66.4/13.0, 66.1/10.7. Home partition fed 62.5/9.2 -> 62.7/9.8, 63.9/10.9, 62.5/9.3. Kozolec devices hidden 84.3/5.3 and fed 86.9/2.1: every variant within 0.1. Third site charger fed 95.4/5.0 same in all. home-hisa hidden 30.1/20.7 -> same, 33.2/17.0, 26.7/12.3; home-mansarda fed 60.1/5.7 -> 60.6/5.8, 60.5/5.9, 62.1/6.3. The gain dials move no site by a point of capture; per load (Home circuits, fed) the moves of 2-7 points go both ways. Steady loads fed Home 72.4/9.9 -> 71.3/10.2, 75.0/13.1, 73.5/10.1; Kozolec unchanged. Invariance 0 sessions at 6~1, 6~L1, 0~6 in every variant; 6~6R / L1~L1R Home fed 2 base, 3 for the gain dials (SETTLED_FOLD 0). Pairing Home fed, observed stops within 20 % of start: 74.2 -> 74.3 (gain), 74.2 (fold): unchanged (the fold books the size, the start edge `o.watts` the pairing reads is not changed).
**Booked size of the Hidrofor's runs (pump_size.py, booked first level over the plug's level while the run holds, 698 clean runs of 798):** hidden: median +10.9 % (89 within 5 %, 289 within 10 %) -> SETTLED_FOLD -1.1 % (417 / 559) -> with SETTLED_START -1.1 % (423 / 559); SETTLED_START alone +10.9 % (88 / 288). Fed (the plug owns the run): +1.3 % (348 / 520) -> +1.1 % (362 / 550) -> +1.0 % (368 / 550). Why SETTLED_START alone never engaged (traced on 2,346 closes of 700-1300 W runs on phase A): the booked level of the pump's multi-level runs is their FIRST level, the surge-high start (960-1056 W against ~845 W), the decay being declared by the grid as small falls that join the run as later levels; (a) only reads `o.now`, set on a steady reading with exactly one open edge on the phase, which was None on ~1,800 closes (other loads open, or multi-level) and engaged on 116. Cost: Home fed Hidrofor impurity 13.7 -> 29.8 with the fold alone (the pump's signature takes more of other loads at its new size), with the pair (fold + SETTLED_START) it stays within 2 points of the base; Home fed Workshop boiler capture 73.5 -> 86.8-89.4.
**Edges (edge card, truth card; Home / Kozolec / third).** `FOLD_SLOW`: Home grid>Hidrofor conservation 43.7 -> 47.4 % (50.2 with SAME_SPAN), truth plugs found Hidrofor 42.7 -> 49.3 %, pooled Home 47.4 -> 49.7; slicing-invariant (0 edges differ); mixed % up a little (Kozolec 20.1 -> 23.7, third 8.4 -> 9.7). `SAME_SPAN` alone: conservation down (Hidrofor 43.7 -> 38.8, Hiša>Blaževa Soba 17.8 -> 14.1) and 6~0 differ in 7,908 Home edges (75 Kozolec, 1 third): the decision for a moment can fall before the peers' next step is fed, so it is not slicing-invariant as built - a fault, and with it the truth card (whose hidden edges cannot take a plug's span) reads it as -6 points for the Hidrofor. `GAIN_*` on the truth card: Hidrofor 42.7 -> 47.2-48.3, Kozolec Boiler 69.0 -> 73.0, Server UPS +3-8, Workshop boiler -3 to +0.4. Edge card with the gain dials: slicing-invariant, Home grid>Hidrofor conservation 43.7 -> 50.3 %, Kozolec grid>Boiler 82.5 -> 88.7 %, Server UPS 51.0 -> 48.3, Blaževa Soba 24.0 -> 21.3, mixed % Kozolec 20.1 -> 23.9. Not decided; nothing is on.
**SAME_SPAN fixed and re-benched with FOLD_SLOW (2026-10-21, ce44e63 + the fix, edge card `data/scorecard/edges-ce44e63-dirty-i9b-base-*`, `-i9c-S-*`, `-i9c-SF-*`, `-i9b-F-*`; truth `truth-i9b-base/F-*`, `truth-i9c-S/SF-*`).** The fault: `_ends` shifted a peer's step by `self.latency`, the meters' latencies AS LAST FED; the lags behind them are learned hour by hour (5.1 s for Kozolec's grid in an early pass, 15.2 s at the end of the call), so a moment decided in an early 6-hour pass read another shift than at SLICE=0, where every moment is decided at the end. Traced on Kozolec: 1,070 steps' window ends differed 6~0, every one where a latency did; LIVE=1 agreed with SLICE=6 because by its last day the lags had settled. Fix: each step carries its meter's latency as of when it was classified (`Step.lat`, set by `edge_bench` from `Fleet._latency`), no shift within a meter. Invariance after: 6~0 and 6~L1 differ in 0 edges at Home, Kozolec and the third site for SAME_SPAN and SAME_SPAN + FOLD_SLOW. Edge card conservation % at SLICE=6, base / SAME_SPAN / FOLD_SLOW / both - steady: grid>Hidrofor 44.2 / 39.2 / 48.0 / 50.8, grid>Workshop boiler 57.3 / 56.4 / 57.3 / 55.6, grid>Susilna 58.2 / 59.6 / 58.1 / 59.7, grid>Polnilnica 42.6 / 43.8 / 42.6 / 43.4, Kozolec grid>Boiler 82.5 / 82.3 / 82.6 / 82.5, grid>IR panel 73.1 / 69.2 / 73.1 / 69.2, grid>Pond EVSE 53.6 / 53.3 / 51.8 / 51.5, third grid>charger 73.8 / 72.0 / 73.3 / 70.9; variable: Hiša>Blaževa Soba 17.4 / 13.3 / 18.0 / 14.1, Mansarda>office 41.2 / 38.9 / 41.2 / 38.7, grid>office 51.3 / 49.5 / 51.6 / 49.8, grid>Server UPS 49.3 / 49.1 / 48.8 / 48.6, Kozolec grid>Water pump 72.4 / 75.4 / 73.2 / 75.0; the circuits (grid>Hiša 62.6, grid>Mansarda 48.0-48.2) unmoved. Mixed % Home 8.2 / 8.8 / 7.9 / 8.2, Kozolec 22.1 / 22.2 / 23.1 / 23.0, third 8.3 / 9.4 / 9.6 / 9.8. Truth, plugs found %: Hidrofor 42.8 / 36.7 / 49.1 / 46.2, Home pooled 47.0 / 44.4 / 49.1 / 47.5, Kozolec pooled 62.6 / 62.8 / 62.7 / 62.8; kettle edges in a group another class dominates 14.5 / 4.8 / 22.6 / 4.8 %, the oven's MW 9.8 / 12.2 / 7.3 / 14.6 %. The truth card cannot judge SAME_SPAN: replayed with the plugs hidden, the grid's edges have no plug peer and do not move (Hidrofor rises found 536 of 786 with the hidden replay of either), while the plug's own truth step, from the fed replay, does - its window now ends at the grid's next step, the grid's start decay a few seconds on, so its rises read the surge (median 907 -> 999 W) - so the whole -6 points is the label moving, not the edge. Measuring the plug over the hidden edge's own span would not help either: neither side would then move with the dial. Left as is (tests/ unchanged). Shifted by the median report lag instead of the latency (the plug's clock is within a second of the grid's, latency is a confirmation wait), the plug's window ended within one of its 10 s readings of the grid's and read its surge: grid>Hidrofor 23.0 % (Home SLICE=6) - ruled out. FOLD_SLOW alone (`edges-ce44e63-dirty-i9b-F-*`): 6~0 and 6~L1 differ in 0 edges at every site.

### Combining phases

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `MERGE_TOLERANCE_S` | 15 | per-phase sessions this close in start AND end are one load | physical | 5–30 | **swept 8–40 s and interval-based (2×, 4×)**: no effect; single-leg sessions stay at 144–161 throughout. So the single-leg problem is NOT a merge-window problem |
| `HELD_TAIL_S` | 60 | closed sessions wait this long for a partner on another phase | physical | 15–180 | not tested |
| `PHASE_BALANCE_MIN` | 0.4 | smallest leg / largest leg for a multi-phase session to stand | ratio | 0.2–0.7 | not tested. Note imbalance alone is weak evidence of two loads |

| `COMBINE_SETTLE_S` | **0.3** | readings of a summed house value closer than this are one update in pieces; only the last is kept | physical | 0.1–0.5 (bursts are < 50 ms, cadence ≥ 2.4 s) | **swept; shipping.** Home, production path: purity 68.4 → 75.7 %, wconc 31.7 → 50.9 %, hidrofor dominant cluster 356 → 471. Flat from 0.1 to 0.3. Kiln 347 → 305: the lost sessions are one-reading pulses that passed sustain only because a phantom reading supplied their second sample |

### Signatures: matching and merging

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `MATCH_POWER_REL` | 0.10 | power tolerance for a session to match a name's description after a reset (`_reclaim`); filing no longer matches by power | ratio | 0.05–0.25 | not tested |
| `ALIKE_MAD_SHARE` | **0.10** | share of two signatures' spread that may widen a name's return after a reset (`alike` now serves only that) | ratio | 0–0.20 | swept for merging, which is gone; kept for name recovery |
| `MATCH_DURATION_FACTOR` | 3.0 | duration tolerance for a load that keeps time | ratio | 1.5–6 | not tested |
| `MATCH_PF_TOL` | 0.15 | power-factor tolerance, now widened by both sides' `pf_mad` | ratio | 0.05–0.3 | not swept; the `pf_mad` widening replaced a hard gate and took Kozolec 86 → 30 signatures |
| `ABSORB_WINDOW` | 100 | caps the weight of history in a signature's running means | budget | 20–500 | not tested (the owner chose 100 over 50) |

### Power factor

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `PF_TRUST_MAD` | 0.05 | widest error bar a factor may carry and still reach the classifier | ratio | 0.02–0.15 | judgement from the classifier's band width (heater starts at 0.93); not swept |
| `PF_MIN_QUANTA` | 10 | load size, in quanta of apparent power, below which factors stop meaning much. Now only published as `pf_floor_w` | count | 5–20 | the swing measurement it rests on (0.20 below 100 W at Kozolec) was measured; not swept |

### Attribution to device meters

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `ENERGY_MATCH_LO` / `_HI` | 0.65 / 1.35 | a device's energy rise must be within this band of the session's | ratio | 0.5–0.9 / 1.1–1.5 | not tested; flat band that could be widened by the measured quantum instead |
| `ENERGY_MIN_QUANTA` | 2.0 | an energy rise must span this many power quanta × duration | count | 1–4 | not tested |
| `IDLE_WINDOW_S` | 900 | the preceding window the rise is measured against | physical | 300–1800 | not tested |
| `MATCH_PATIENCE_S` | 1200 | how long a main session waits for a slow device meter, and a meter's session for the grid's that started with it to vote on | physical | 300–3600 | set from observed Shelly reporting lag; not swept |
| `METER_WAIT_CAP_S` | 300 | the most the grid is read behind its meters; the horizon itself is the slowest meter's declaring lag (`Fleet._horizon`), at least `EDGE_LAG_REACH_S` with inputs fed; *Wait for slower meters, at most* on the settings page | physical / policy | 0–300 | the owner's bound (2026-10-02: "up to 5 minutes"); the horizons the ten days come to are under *A pass is only a pause* |
| `LAG_REACH_S` / `LAG_SAMPLES` / `LAG_MIN_SAMPLES` / `LAG_PERCENTILE` | 300 s / 200 / 20 / 0.95 | each meter's lag against the grid, from the clear steps the two share: looked for this far either side, the last 200, believed from 20, at the 95th percentile - its report lag sets its latency (`PhaseState.latency`), its declaring lag the horizon | s / budget / count / ratio | — | not swept (2026-10-02, the owner: latency replaces the cadence) |
| `MODEL_REFRESH_S` | 3600 | how often, on the readings' clock, the horizon is worked out again from the lags learned | budget | — | not swept; a fixed grid of the clock so the slicing cannot move it |
| `CROSS_METER_DURATION_FACTOR` | 12.0 | duration tolerance between a main and a device session | ratio | 3–30 | not tested |
| `SUB_SAMPLE_TAIL_S` | 7200 | device readings kept for the energy answer: at least this before a pass's first, and back to the oldest run or session still to be placed (2026-10-02) | budget | 3600–43200 | not tested |
| `PHASE_MAP_MIN_VOTES` | 30 | shared single-phase sessions before a three-phase meter's channels are mapped onto the grid connection's phases (`phase_mapping`) | count | 10–100 | not swept; Home's attic 3EM reaches 147 in five days and maps a→B, b→C, c→A; the Hiša 3EM 1327, identity |
| `SUB_OVERRIDE` | always on (the switch removed 2026-09-30) | house sessions wait to be filed until every sub-meter fast enough to have seen them (two readings inside the run) has reported past their end; a partner then decides the signature | switch | — | **shipped (gen 14)** with the two below: Kozolec's Scala2 128 → 195 in its main signature, held out 53 → 61, purity unchanged; Home 78.6 / 80.6 → 79.1 / 80.7 %; kiln main signature x397 → x392 |
| `SUB_METER_IDENTITY` / `SUB_DEVICE_SHARE` | always on (the switch removed 2026-09-30) / 0.5 | a session whose ENERGY a one-device meter accounts for joins the house signature most of that meter's sessions went to, when it fits; one device = its own library has ≥ this share in one signature | switch / ratio | 0.4–0.8 | almost all of the gain above; share not swept (hidrofor plug 99 %, Hiša 55 %) |
| `SAG_CLOSE` | always on (the switch removed 2026-10-01) | a load running alone is followed as it sags, and a stop may close it at that size as well as at its start's | switch | — | **benched, shipped (2026-09-28).** Kozolec's fridges (the new `fridge` bench, 252 runs off the house reading): caught 125 → 216, right length (±25 %) 71 → 153; Kozolec purity 98.2 → 98.3 %, wconc 92.4 → 92.6 %; Home purity 77.4 → 77.6 %, wconc 55.5 → 54.9 % (Hidrofor 717 → 712 of ~1200); kiln full-size 410 → 412, single-leg 112 → 104, top signature x397 → x387; pump clean 831 → 830 |
| `METER_PHASES_MIN` | 20 | a one-device meter takes only house sessions on the phases it has been credited this many sightings of; fewer, and it takes anything | count | 10–50 | **benched, no change**: on the history to 22 Sep, on or off gave identical placements and scores at both sites (Home purity 77.4 %, wconc 55.5 %; one Blaževa Soba credit 56 → 55). The misplacements it stops - Hidrofor credited an A+B and a B load - came on 25 Sep, after that history; not swept |
| `SWITCH_END_SHARE` | 0.25 | a switch's stop may miss the session's by this share of the run | share | — | set from the mat's edges, not swept: start 3-9 s after the heating (5-95 %), stop within 25 % for 1243 of 1335 |
| `SWITCH_MEMORY_S` | 4 h | how long a switch's on-periods and a number's readings are kept, counted from the oldest run or session still to be asked about (from the oldest reading a pass brought until 2026-10-02) | s | — | **a fix, benched**: counted from the pass's END, a six-hour backfill slice had lost its first two hours' switch-ons before filing them - 462 of 1232 fitting mat runs uncredited, and the mat's signature short of the half that places it (762 of 1738). Counted from its start: every one credited |
| `INPUT_MIN_RUNS` / `INPUT_MIN_SHARE` / `INPUT_MIN_LIFT` | 8 / 0.6 / 3 | a load runs IN one value of a setting (a washer's cycle phase, a fan's speed) once it has this many runs (time-weighted), this share of them in the value, and that share this many times the value's share of the time | runs / share / × | — | **benched, no change to the scores** (2026-09-28): Home 18-27 Sep with the Sock Eater's cycle phase, appliance state and sub-phase and the RF ceiling fan's speed - purity 71.7 %, wconc 31.1 % fed or not. Two loads tied: #413 5.8 kW A+B+C 6 s x16 (62 % of runs in Wash, 8.1× chance) and #578 127 W A+C 38 s x194 (73 % in Running, 4.1×). The washer's own parts - probably #274 1.8 kW on A (the heater), #7 48 W and #201 126 W on A (the inverter drum) - run in Wash 3-4× chance but share their signatures with look-alikes, so none reaches the share. Weighted by sighting instead of time, a 49 W load starting 285 times a day remembered eight hours - one wash - and read as tied (89 %, 4.7×): hence `INPUT_TIME_TAU_S` |
| `INPUT_TIME_TAU_S` | 14 d | how long a value's share of the time, and a load's runs in it, are remembered | s | — | see above; not swept |
| `INPUT_EVIDENCE` | **1** | a load tied to a value of a setting counts as tight about time (evidence's duration term raised to its share) | switch | — | **benched, scores unchanged; the naming page is not**: scores identical on or off; evidence of the two tied loads 0.72 → 0.77 and 0.50 → 0.65, none newly over the naming bar (2026-09-28). On ten days with the same four inputs (2026-10-01): scores identical again (Home SUBS=prod 77.4 / 49.1 %, the mat, kiln and pump too), but eight loads tied, four of the washer's clear the bar only with it - #1542 148 W in Wash 0.54 → 0.70, #1392 25 W and #1960 22 W in Dry 0.50 → 0.70, #150 294 W in Dry 0.62 → 0.77 - and Mansarda's list clears 7 instead of 5 |
| `INPUT_SPLIT` (`INPUT_RARE_SHARE` 0.25, `INPUT_SPLIT_MIN_TIME_S` 1 d, `INPUT_SPLIT_LIFT` 3, `INPUT_MIN_EPISODES` 3, `INPUT_MIN_COVERAGE` 0.5) | always on (the switch removed 2026-09-30) | a run made while a setting holds a rare value joins only signatures born in it; one born by chance goes back into an alike twin (pair lift < 3) or turns ordinary once it has run in under half of the value's episodes since its birth (at least 3) | switch | — | **benched, shipped (2026-09-29).** Home 18-27 Sep with the Sock Eater's phase, state and sub-phase: purity 63.8 → 65.4 %, wconc 29.8 → 30.5 % (office plug 19 → 16 %); kiln and pump benches identical (no washer there). Judged by runs alone, the kiln firing through one afternoon's washing split into Wash/Rinse/Spin/Dry signatures (a burst read as 7× chance) and the floor mat grew a Delayed Start one; by episodes they go back. Tied now: 119 W A+C in Rinse, 61 W C in Dry, 98 W B in End Of Cycle. The heater (~2 kW on A, 2-60 min, in wash AND dry) scatters into one- and two-run signatures and does not tie on 13 washes |
| ~~`HOLD_MIN_INTERVAL_S` / `HOLD_SUSTAIN_S`~~ | 20 s / 30 s, replaced by `SUSTAIN_CADENCES` (2026-10-01: one rule for every meter; see *A meter's cadence*) | on a meter this slow in a steady state (a Shelly heartbeating once a minute, a Zigbee plug reporting on change), a pending change counts as having held until the next reading, and holding 30 s is enough | s | — | **benched, shipped (2026-09-29).** Kozolec's IR panel meter alone: 13 runs of 164 min → 46 of 48 min (its readings: 52 runs, mean 40 min, off 2.4 min between); the house's ~500 W signature credited to the panel 8 → 27 of 63; the Boiler meter's library 132 runs of 36 min at 937 W (pulses merged) → 1467 of 3 min at 1906 W (its element: 1546 pulses of ~1 min at 1.9 kW). Kozolec purity 98.3 %, wconc 93.9 → 94.0 %; Home 63.8/29.8 → 63.9/29.6 % (production meters 64.1/29.1 → 64.1/29.2 %); kiln, pump, fridges identical. The Shelly needs no change: it reports each switch within 1-4 s |
| `HOURLY_KEEP_S` | 11 d | how far back each signature keeps its energy by clock hour (`hourly`): the window a named load's statistics are written from (`plan_rewrite`) - at its sensor's first hour, by `dynamic_ocpp_evse.backfill_statistics`, and checked every hour after (`DetectionRunner._check_named`: rewritten from the first hour more than `REWRITE_TOLERANCE_KWH`, 0.01 kWh, off). Hours age out as a run is filed and once an hour (`Signature.age`); the window never starts before now minus this | s | — | not a detector dial; sized to the 10-day backfill |
| `OLDER_MIN_COUNT` / `OLDER_MIN_WH` / `OLDER_MIN_EVIDENCE` / `OLDER_KEEP_S` | 10 / 500 Wh / 0.7 / 365 d | an unnamed load seen this often, this much in all, this sure, keeps the hours that age out of `hourly` in `older` for a year; naming it writes them onto its meter before the window (`plan_carry`), once. Stored apart: `dynamic_ocpp_evse.<entry>.detection.history`, written with the library, dropped with it | count / Wh / score / s | — | policy, not swept (2026-10-04) |
| `EDGE_LAG_REACH_S` / `EDGE_LAG_BIN_S` / `EDGE_LAG_MIN` / `EDGE_WINDOW_DEFAULT_S` | 60 s / 2 s / 50 / 10 s | how far either side of an edge an input's change is looked for, the lag histogram's bins, the changes seen before a lag is believed (`lag_window`: a peak 4x the even spread), and the window before that | s | — | not swept; Home's thermostat learned (-11, 0) s from 17k edges, the mat's edges at -5.8 +- 1.7 s |
| `EDGE_LIBRARY` | 150 | edge clusters kept per phase and direction, the weakest evicted as a new one is born (at a pass's end until 2026-10-02) | count | — | not swept; Home used ~400 in all |
| `EDGE_NOISE_SHARE` / `EDGE_SCALE_REL` | **0.25** / 0.02 | one measurement error on the edge-size scale: this share of the phase's measured noise at small steps, this share of the step at large | ratio | 0.25–1 | **swept 0.25 / 0.5 / 1 (2026-09-30)**: Home 82.6/66.4 vs 80.9/61.3 vs 76.3/50.2, pump 1153 / 915 / 410, Kozolec fridges 188 / 154 / 81. A fixed 15 W ran every small fall at Kozolec into one cluster. **The noise is the quietest measured** (2026-10-04): frozen at a group's first step, Home's A and C units were 93 and 55 W on 23 Sep - 2 Oct (a dawn seed's 372 / 218 W), one A cluster held starts of 12-370 W and "started again" was 15.9 % of hidden closes; re-binned down as the noise falls (`_rescale`), 9.7 %, and Home's card hidden / circuits / fed devices 19.7/15.9 -> 33.9/16.7, 32.9/16.1 -> 44.0/12.9, 53.9/11.0 -> 67.3/7.6, Kozolec and the third site identical |
| `EDGE_KERNEL` / `EDGE_BIN` / `EDGE_TAU_S` / ~~`EDGE_RECUT`~~ | 1.0 / 0.25 / 10 d / every step (32 steps until 2026-10-04) | smoothing of the size histogram (in measurement errors), its bin, how fast it fades; its valleys are cut again at every step, the step in it | count | — | offline: 1 error wins among 1, 1.5, 2, 3 on physics grounds; the score always prefers wider (only 15 % labelled). Every 32 steps counted from the group's first, a step dropped moved every later cut (exp4); on the clock (600 / 3600 s) as robust but 3-5 points less pure at Home hidden |
| `EDGE_ANGLE` (`EDGE_ANGLE_BIN` 3°, `EDGE_ANGLE_KERNEL` 6°) | **off** | the step's reactive angle, atan2(dQ, dP), as a second clustering dimension: within a size segment, steps are cut again at the valleys of their angle density, so a pump (~35°) and a heater (0°) of one size are two kinds of edge | switch | — | **not yet measurable**: only a SIGNED var gives the angle, and Home's grid meter signs it only from 2026-09-30 07:57 - ten days of it exist from about 2026-10-10 (Kozolec's Victron and the 3EMs are unsigned). Synthetic test only (900 W at 0 and at 630 var: one cluster off, two on). Bench it on Home's ten days then, against the purity, the pump (its cluster shares A with the compressor's leg) and the kiln, whose legs read 0.866 with opposite-signed var |
| `PAIR_MIN_RUNS` / `ABOVE_CHANCE_ODDS` | 8 / 100 | a pair is accepted once it has this many runs and a Chernoff bound puts the odds of its count by chance under 1 in `ABOVE_CHANCE_ODDS` - from the run that makes it (worked out once a pass until 2026-10-02) | count | — | **replaced shares of 30 % and 20 % (2026-09-30)**: mat hours outside heating 21.7 -> 11.5; odds 10, 100 and 1000 identical. `LINK_MIN` and the device union-find went with the all-phase events (a device is its start cluster) |
| `EVENT_WINDOW_INTERVALS` / `EVENT_BALANCE` | 3 / 0.2 | rises on different phases within this many of the slowest phase's reading intervals, the smallest at least this share of the largest, are ONE start event, clustered on their phase pattern and total size | count / ratio | 2–4 / 0.2–0.5 | measured on Home's ten days: at 2 intervals the compressor's three-leg event never formed, at 3 it did (70 steps, a cluster of 28), at 4 little more; the pump gets a false companion within 5 s 1 % of the time; 0.2 / 0.5 / 0.9 balance alike offline. In cadences since 2026-10-02 (3.3 s at Home by day, 6 s on the median): 5.5 - about the old seconds - on 66f190a cost purity 78.2 → 76.0 %, the kiln and pump unchanged |

**A group's voltage slope** (INS-7, 2026-10-19; `edges.volt_slope`, `summary(g)["volt_k"]`, the truth card's *voltage slope* line; a descriptor of a group, never a grouping input, so no dial and no effect on any other figure). The least-squares slope k of ln size on ln V (the voltage the load drew at, the on side's, averaged over a multi-phase edge's legs) across a group's edges, divided by the reliability of the voltages (1 less the edges' own voltage errors `ve` over the voltages' spread: regression dilution) and withheld where that is under a half or the group has under `GROUP_MIN` edges. Truth card on the ten days (k, se, edges): Home's oven E100 1.26 (0.30, 21), E165 0.97 (0.28, 24), E265 1.63 (0.20, 18), MW (constant power) 0.19 (0.56, 7); kettle 1.03 (0.27, 37), panini press 0.67 (0.21, 27); Hidrofor 1.00 (0.19, 249), Susilna 1.55 (0.20, 60); Kozolec's boiler -0.07 (0.09, 138; the inverter holds the voltage, reliability 0.84). So the order holds - constant power under the resistive elements - but the resistive loads read 1.0-1.6, not the 2 of P ~ V^2, with reliability ~1 at Home (so it is not the voltage's error that flattens them; not explained), and the groups of thousands of mixed edges (Blaževa Soba 3.1, Server UPS 3.7, Workshop boiler 7.8) read time-of-day, not a load: read k as a rank within a pure group, not an exponent, until a consumer needs more.

### Families (2026-10-26, stage 1; spec `docs/insights/specs/2026-10-26-signature-families.md`)

A family is the signatures of one start cluster on one phase set (and the several signatures one name sits on that are otherwise alike): `Signature.family`, `Detector.next_family`, `Detector.family_eps` (what each family has seen of each rare value), joined by `_join_families`. A family is named, not a signature: `rename` / `rename_family` write the name to every member, a new member inherits it, `name_load` takes a family id (the `family` in the diagnostics). A run in a rare value now goes to the family's ordinary signature unless `_splits` says the family depends on the value (pooled lift >= `INPUT_SPLIT_LIFT`, >= `INPUT_MIN_RUNS` runs, >= `INPUT_MIN_EPISODES` episodes since the family first ran in it, coverage >= `INPUT_MIN_COVERAGE`); a family not yet measured (< `INPUT_MIN_RUNS` runs) still splits, as before, and the run must `_fits` the signature (size within `MATCH_POWER_REL`, length within `MATCH_DURATION_FACTOR`). `files_in`, `_judge_born` and `apart` stay until stage 2; joining families whose start clusters neighbour is built (below), the rest of automatic joining is stage 2. No generation bump: a stored library loads into families, and a rebuild would read only the recorder's 4 days.

Benched on Home 15-25 Oct (SLICE=6, the seven input entities of production, `data/history/home-1015-25`), capture / impurity points against the committed code: fed all -0.3 / +0.4, circuits +0.2 / -0.0, hidden -0.7 / -0.0, every one inside the noise band; the fridge group impurity 27.0 -> 18.3 fed, 24.1 -> 11.7 circuits; Hidrofor impurity -0.6 circuits, 0 fed (before the `_fits` guard +2.1 fed: runs of other loads joined it). Hidden Workshop boiler capture 18.8 -> 4.1 and impurity 10.0 -> 26.0: its credit was four one-run signatures (1 kWh of 5.1) that no longer get made; it is not detected either way. Without inputs fed the card is identical to the digit. Replay of the same days: signatures born in a value 62 -> 49 (Hiša), 107 -> 96 (Mansarda); the named Hladilnik's 24 Oct energy 161 -> 522 Wh. The kiln's "missing" 9 kWh (25 Oct) was not a detection shortfall: it was filed in nine two-phase signatures and a dozen a-only / c-only ones that no name sat on (below).

**Neighbouring start clusters join (2026-10-26, `_join_neighbours`, `FAMILY_REACH_MADS` 3, `FAMILY_REACH_NOISES` 50).** The kiln's start step drifts over a firing (5.76 -> 6.05 kW, mad ~60 W), the size histogram cuts it into side-by-side two-phase clusters (Home: seven, 495 ... 1058), and every cluster made signatures of its own, so the family rule (one start cluster and phase set) gave seven families and the name sat on one that no longer took runs. Now families of one phase set, direction and meter whose start clusters lie within `FAMILY_REACH_MADS` of the larger `watts_mad` (nearest first) and whose signatures are `alike` join, for starts at least `FAMILY_REACH_NOISES` noises tall (below that the spread reaches every look-alike: without the floor 14 families of 17-22 W steps became one, and Home's families halved). `_join` still refuses a pair named differently, kept `apart` or split by length. It runs when a library loads and in the daily repair. Replay of Home's stored library: the nine two-phase kiln signatures are one family wearing "Peč za Glino"; the a-only ones (six families) are one family, also named. Phases stay separate (the owner, 2026-10-26: one family per phase set unless named the same). Bench, Home 15-25 Oct, SLICE=6: identical to the digit except Hiša fed 77.9/8.9 -> 77.8/8.8 and Mansarda share 66.1 -> 66.3, so it ships for the naming. Not a cause of the kiln's a-only fragments: the data shows both phases stepping within 1 ms, so those single-phase signatures come from the carried library (clean replay: one signature, family 343), still unexplained.

**One-leg fragments of the kiln (2026-10-26).** Home's kiln fires a and c together (their readings 1-2 ms apart, every time), yet the library held hundreds of a-only and c-only runs of it (#574 57, #575 79, #578 35 ...). Replayed on Hiša's own a/b/c readings (25 Oct 22:00 - 26 Oct 00:45 UTC, `data/history/home-1026b`; the peak of the firing: 40-45 s on, 11-18 s off, one reading per off gap) the cause was `Detector._corroborate`'s `as_of`: it took the other leg's last reading at or before this leg's timestamp, so a reading stamped a millisecond LATER was "the future" and the leg judged first (a) never saw the other's (c) matching fall. The off gaps are shorter than `SUSTAIN_CADENCES` (3) x the cadence (5 s), so a fall nothing corroborated was a dip, the a leg ran on across pulses, and once a leg held a stale open start no later pulse matched its partner's START either. Three changes, all in `_corroborate` / `_corroborated_stop` / `_pair`: (1) `as_of` reads readings up to `SAME_UPDATE_S` after the timestamp (the same instant); (2) a new `instant(drop, ts)` test - another phase fell by about the same amount in the same instant or closed its own run then, the fall at least `CORROBORATE_MIN_NOISES` (20) noises tall - lets an open edge of the drop's size close whatever its start (a leg left open by an earlier dip); (3) a start that read short because it met another load's fall in the same gap (c +2258 for a 2850 step at 21:50) closes with its partner leg when the legs vouch for the whole drop. Replay of Hiša 25-26 Oct: 23:30-23:40 all pulses are one two-phase run each (before: a-only 100-500 s beside c-only 40 s); single-phase kiln-sized runs in the replay about 60 -> 20 over the peak (the rest still open: a-only 16-79 s beside c-only at 23:59-00:43). Test: `test_the_legs_of_one_pulse_stamped_a_millisecond_apart_stop_together` (a 1 ms lag: a 1 / c 2 / ac 0 before, ac 63 after; no lag: ac 63 both). Bench, Home 15-25 Oct SLICE=6 (card): devices hidden 42.4/11.5 -> 42.7/11.9, circuits 52.2/9.9 -> 52.0/10.7, fed 56.2/7.4 -> 55.4/6.7; Hiša hidden 64.8/12.3 -> 63.2/13.2, Workshop boiler hidden 10.9/15.4 -> 19.1/17.0; Kozolec identical to the digit; the remote site (Stara Polnilnica) hidden 93.0/5.7 -> 89.2/6.6 (not deployed there). Judged a win for the unmetered kiln that no card scores. **Not the fix: shortening the sustain.** `SUSTAIN_CADENCES` 2.0 fixes most of these in a standalone replay but costs impurity (Home devices hidden 11.5 -> 15.4, Hidrofor 13.8 -> 21.4), as the 2026-10-01 sweep found (the kiln alone is best at 1.5).

**Meters that report on change (2026-10-26).** A Shelly sends a reading only when a value moves (a tick of 4.1 s at the fastest, a heartbeat of up to 15-60 s), a polled meter every poll. `PhaseState._classify` calls a meter change-driven when more than `CHANGE_DRIVEN_SHARE` (18 %) of its last `CADENCE_GAPS` gaps are longer than `CHANGE_DRIVEN_TAIL` (3) x its 10th-percentile gap; `latency()` then waits `SUSTAIN_CADENCES_CHANGE` cadences instead of `SUSTAIN_CADENCES`. Why not a percentile spread (p20/p80, p20/p90): a meter that mostly writes its heartbeat has p20 already on it (Kozolec hidrofor p90/p20 2.0, below the polled GX at 3.6); the share above the fast tick separates every meter of both sites (polled: grid 1-9 %, Victron/GX 12-14 %, Workshop total 16 %, UPS 4 %, Mansarda 3-6 %; on change: Hiša 27-30 %, the 60 s heartbeats 70-87 %, Blaž PC 44 %, EcoFlow 33-64 %, well pump 29 %). Day by day Hiša is 20-47 %, GX up to 16 %, so the cut has about 2 points either side; Mansarda's busy days reach 20-42 %. The settings page's "Meter reporting" section forces a meter's class (`change_meters` / `periodic_meters`, `Fleet.cadence_forced` -> `PhaseState.forced`); in neither list it is auto. `SUSTAIN_CADENCES_CHANGE` is 2.0 (polled: `SUSTAIN_CADENCES` 3.0). Bench, Home 15-25 Oct, circuits fed, capture/impurity: devices 52.2/11.3 -> 49.9/11.0, partition 59.3/9.1 -> 60.0/7.7, kiln on Hiša 215 -> 241 two-phase runs and 17.1 -> 17.6 kWh; 1.5 added nothing (17.9 kWh, 5 single-phase runs). What to force: Hiša and Mansarda change-driven (Hiša alone gives the kiln gain, Mansarda forced beats auto on its own loads, 55.0/8.1 against 49.4/10.1), everything else auto - forcing every Shelly gave nothing more at Home and cost Kozolec impurity (devices fed 3.2 -> 6.7): its Pond EVSE (a Shelly, 10 s regular reports, ramping charging load) is not change-driven and at 2 cadences its ramp steps confirm as levels. Never force by manufacturer.

### Suggesting one device across settings

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `MATCH_LEVEL_RATIO` | 10.0 | widest span of power a device's settings may have | ratio | 6–30 | **swept** at Home: the kiln's group holds 17 members for every value 10–25 with the smallest at 667 W; unbounded admits a 165 W load. Kozolec has no group wider than 9.4× |
| `RUN_MEMORY` | 12 | run windows each signature remembers for "never two at once" | budget | 6–50 | not tested |
| `MAX_RECENT_SESSIONS` | 200 | the rolling session list | budget | — | spans only ~2 h at Home; do not build new logic on it |

### Library housekeeping

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `MAX_PAIRS` | 200 | soft cap on the library; only unprotected pairs are evicted | budget | 100–500 | 2026-12-03, BY=signature, GONE=unowned, kWh right / wrong, 200 -> 1000 / 2000: Home hidden partition 102.9 / 27.2 -> 141.0 / 43.4 / 190.7 / 50.1, third hidden 144.1 / 7.2 -> 316.3 / 17.2 / 474.1 / 21.5; no cap at all 289.1 / 55.9 and 540.4 / 23.0 at 7,449 pairs and 2x CPU. Kept at 200: `KEEP_ENERGY_WH` gets most of the gain at ~700 pairs; expiry by age instead of the cap (1 / 3 days) also lost to it |
| `ESTABLISHED_EVIDENCE` | 0.5 | evidence at which a signature is never evicted | policy | 0.3–0.7 | not tested |
| `KEEP_ENERGY_WH` | 250 Wh | a pair whose runs used this much (`Pair.energy_wh`) is kept like an established one, whatever its evidence | policy | 100–1000 | 2026-12-03, BY=signature, GONE=unowned, kWh right / wrong, none -> 100 / 250 / 500 / 1000: Home hidden devices 23.2 / 6.1 -> 62.8 / 8.6, 54.3 / 7.9, 47.3 / 7.2, 41.8 / 6.7; circuits devices 28.4 / 5.0 -> 66.1 / 17.1, 59.4 / 7.3, 48.5 / 6.1, 39.3 / 5.5; fed devices 71.6 / 6.9 -> 129.3 / 12.8, 119.6 / 9.7, 112.1 / 8.5, 107.2 / 7.9; third hidden partition 144.1 / 7.2 -> 497.2 / 20.7, 472.1 / 19.0, 448.7 / 17.6, 422.8 / 15.0; Kozolec identical. 250 the knee (100 adds +9.8 wrong on Home circuits devices for +6.7 right). Home hidden library end 517 -> 692, CPU 315 -> 301 s. The loads it saves (kWh right / wrong at 250): Home's Polnilnica hidden 0.5 / 0.2 -> 24.8 / 1.1 (truth 45.8), Susilna hidden 9.9 / 0.3 -> 15.8 / 1.1, fed 35.2 / 2.0 -> 54.7 / 2.2 (truth 91.0), the third's Stara Polnilnica hidden 70.1 / 3.5 -> 301.3 / 14.5 (truth 322.1); Hidrofor barely moves (10.7 / 4.5 -> 11.1 / 4.8: its lost runs hold ~20 Wh each) |
| `ESTABLISHED_HORIZON_S` | 400 days | ...while seen within this | policy | — | not tested |
| `YOUNG_COUNT` | 3 | runs under which a new pair is young: protected from `_prune` within `PRUNE_GRACE_S`; also a fragment (fewer runs, `retake_fragments`, `fold_named_fragments`; was `FRAGMENT_MAX_RUNS` 2 until 2026-12-03) and the least a pair needs for Fleet's meter-held checks | policy | 2–5 | not tested |
| `NAME_RECLAIM_MIN_RUNS` | 3 | runs a pair needs before a carried name returns to it (`_reclaim`, INS-36 5a); its own constant since 2026-12-03 (was `YOUNG_COUNT`) | policy | — | not tested |
| `PRUNE_GRACE_S` | 6 h | ...for this long | policy | 1–48 h | not tested |
| `NAMED_FRAGMENT_AGE_S` | 1 day | in the daily rewrite a NAMED pair of fewer than `YOUNG_COUNT` runs unseen this long (`FRAGMENT_MAX_RUNS` 2, the same boundary, folded into `YOUNG_COUNT` 2026-12-03) goes back into its signature (`fold_named_fragments`): its alike twin of `YOUNG_COUNT`+ runs (born-in gate aside), or the signature's biggest pair carries its energy | policy | — | 2026-11-09, offline on Home's live libraries (no bench: the replay names nothing): grid 598 -> 397 pairs (named 322 -> 121; 166 swallowed, 35 carried), Hiša 665 -> 473, Mansarda 284 -> 207, every named load's energy unchanged; Kozolec has 7 named. The kitchen fridge's signature had 280 pairs (238 of one run, 99 born in Le Hottie's Keep Warm). Still at Home's grid: 121 named + 177 established + 100 young > `MAX_PAIRS`, so nothing unprotected survives its grace |
| `SUCCESSOR_*` | 7 d, 6 intervals, 0.5, 5 | when a quiet named load hints that an unnamed one is what it became | policy | — | not tested |

### Solar and supply

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `PV_SHARE_MIN` / `_MAX` | 0.25 / 1.25 | share of an array's step that may explain a phase's step | ratio | — | not tested |
| `PV_MIN_SAMPLES` | 30 | evidence needed before deciding whether a reading sees the sun | count | — | not tested |
| `EXPORT_FLOOR_W`, `EXPORT_SHARE` | 50 W, 0.005 | how much export marks a reading as carrying generation | physical/ratio | — | not tested |
| `GENERATION_MIN_SAMPLES` | 200 (= 1 / `EXPORT_SHARE`) | fewest readings `carries_generation` judges; fewer answer None, and a None keeps the last verdict (`floor_zero` is saved with the phase) | derived | — | **shipped 2026-09-25.** A one-minute live pass (~25 readings) judged alone read one dip as an export and switched `floor_zero` off every pass; one cloud edge then left Home's phase B floor at -1483 W, never corrected because the phase was never idle again. The bench did not show it: `replay.py` judges the whole series once |
| `SOURCE_IDLE_W` | 25 W | below this a reading carries nothing - a generator's idle AC input (`carries_load`, with `LIVE_SHARE`). `SOURCE_IDLE_SHARE` (0.9) went with `classify_source`, 2026-10-01 | physical | — | not tested |
| `LIVE_SHARE` | 0.2 | how often a reference circuit must carry something to be one | ratio | — | not tested |

### The day's repair (`Fleet._repair`, shipped c689283 2026-10-04; re-benched 2026-10-19)

Once a day, 25 min past each local midnight on the readings' clock (slicing
invariant by construction, and stored: `_repaired_to`, the day's runs and
readings survive a restart), every detector's runs of the finished day are
booked no higher than its phase drew above the day's floor (the level held a
tenth of the day, by time) plus its measured noise; the excess comes off the
runs no meter measured, the one open longest first, and their signatures'
hours with them; the hourly statistics check then rewrites the named loads'
hours. `REPAIR_SLACK_NOISE=1e9` switches it off (the bench's ablation).

| dial | value | what it does | kind | valid range | tested |
|---|---|---|---|---|---|
| `REPAIR_DAY_S` | 86400 | the repaired span | policy | - | `test_the_days_repair_*` |
| `REPAIR_FLOOR_SHARE` | 0.1 | the day's floor: the level a phase held this share of the day, by time | ratio | 0.05-0.2 | exp15 only |
| `REPAIR_SLACK_NOISE` | 2.0 | slack above the drawn level, in measured noise | count | 1-4 | exp15 and the 2026-10-19 off/on cards |
| `REPAIR_WAIT_S` | `MATCH_PATIENCE_S + METER_WAIT_CAP_S` | wait past the day's end so its last runs are filed | derived | - | - |

Bench (exp15, 2026-10-04): impurity down at every site (the third site hidden 9.7 -> 7.3,
Kozolec hidden 4.0 -> 2.2, Home fed devices 8.6 -> 6.7) for about a point of capture.
**Re-benched 2026-10-19** (off -> on, capture / impurity, same code, ten days):
Home devices hidden 33.2 / 15.4 -> 32.7 / 14.2, circuits 47.6 / 15.9 -> 44.9 / 13.1,
fed 67.5 / 12.1 -> 65.0 / 10.6; Home partition fed 62.3 / 10.8 -> 62.5 / 9.2; Kozolec
fed devices 84.8 / 5.5 -> 84.3 / 3.9, hidden 84.7 / 6.7 -> 84.3 / 5.3; the third site fed
devices 96.5 / 8.3 -> 95.4 / 5.0. Impurity is down everywhere; Home with meters loses
2.5-2.7 points of capture on the devices table (the plan's limit is two: left to the
owner, the repair being live), the other tables and sites a point or less. No load
loses more than 6 points (Vticnice - pisarna -5.9, Susilna -4.5); the pairing block
and the session counts are identical on and off; the slicings agree (card
`restart4`, repair on). The two candidates exp15 named (runs filed before their meter's
location was known, a share given to a plug whose phase was not mapped) moved 5 runs in
ten days; the kitchen fridge under the incubator (#64) is beyond a re-pairing: its
steps are never declared (they hit the declared ones at chance). Tests:
`test_the_days_repair_is_the_same_at_every_slicing`, `test_the_days_repair_after_a_restart`.
Job note: `data/scorecard/jobs/repair-2026-10-12.md`.

**Planned addition (2026-10-26, spec `docs/insights/specs/2026-10-26-signature-families.md` section 11):** the repair gets run length and time of day as hints, from a longer length memory and an hour histogram kept per family; together with the family's input weights they propose a split of a family into a minority member (Home's Workshop boiler against Hiša's 2 kW element on Y: 11 of 145 runs, 273-992 s against a median of 140 s, 12:00-15:00 only). One hint never splits.

### Steps and claims (shipped 2026-10-23; spec `docs/insights/specs/2026-10-23-steps-and-claims.md`, numbers `dev/steps-and-claims-results.md`)

Vocabulary in the root `AGENTS.md` (Terms): an edge is one meter's change, a step the edges of several
meters of one change, a run a start step with its stop. Code: `Run` (was `Session`), `StepGroup` (was
`EdgeCluster`), `StepGroup.owner` (was `where`), `Run.parent_signature` (was `Session.owner`); stored keys
unchanged. The grid's phases are the system phases X, Y, Z, shown as "X (L1)" (`display_phase`); keys stay
a/b/c. `insights/steps.py` is the pure inside-out claiming (`build_steps`, `dev/tests/insights/steps_bench.py`), not yet
the Fleet's stream. In the Fleet:

| dial | kind | value | what |
|---|---|---|---|
| `STATE_SUFFIX` | - | `@` | every fed input's state at the step keys the group, judged one input at a time against the state's share of the time (`Detector._by_state`); the five states joined into one key never piled up above chance |
| the born-in twin takeback | - | always (`_judge_born`) | a signature born in a rare input value, once the value has come round `INPUT_MIN_EPISODES` times, is swallowed by an alike ordinary twin that runs through the value at chance (pair lift < `INPUT_SPLIT_LIFT`, the test `Signature.alike` always had) before the coverage judgement, which an all-day load passes in every value; `input_lift` answers once the runs seen OR expected reach `INPUT_MIN_RUNS` (the rows decay, a small fragment never reached it), and the judgement waits while a twin's lift cannot be measured yet. Hiša's 60 W incubator with the washer's five inputs fed: 20 -> 11 signatures, 5,558 -> 6,410 runs in the main one, the 154 s load's three pieces one again; dishwasher scorer best signature purity 0.44 -> 0.78 at the same 7 runs, Sock Eater's 10 runs at purity 1.0 kept; Home fed without inputs identical - `dev/steps-and-claims-results.md` |
| falls placed | - | always, every meter | a grid fall a meter also fell by is grouped under it, as a rise is. Against several-device meters only: Home fed devices 64.7 / 11.2 -> 63.1 / 12.7 - the EVBox 79.5 -> 74.0 (one of ten charges changing shape; band 4.3) and the Hidrofor's impurity +2.3 from a few runs; Kozolec identical. Read as neutral, not a loss (the owner, 2026-10-23: single-run swings are noise) |
| the placed claim | - | always (dial `CLAIM_PLACED` removed 2026-10-23, both its levels kept) | a grid run whose start a meter's step placed (`Run.placed`) waits for that meter's own session and pairs on time alone; the session is not consumed, and later grid pieces inside it pair through the covered rule (`Fleet._owned`) and `_file_as` |

Measured, Home 13-22 Oct (`dev/tests/insights/dishwasher/dw_bench.py`, grid phase A, the AEG states fed): the
dishwasher's 12 runs in 8 signatures, best 3 at purity 0.23 -> 6 signatures, best 6 at 0.60; the Sock
Eater's best signature pure (Steam 9, Dry 4). Card, fed capture / impurity: Home devices 66.1 / 10.7 ->
64.7 / 11.2 (Mansarda partition 51.7 -> 57.9; Polnilnica 83.9 -> 79.5, Hidrofor 78.0 -> 73.2, inside
their bands), Kozolec 86.8 / 2.1 -> 86.8 / 2.2. The owner's rule: a big win at one load with a small loss
at another ships. Generation 20 -> 21.

### The daily rewrite by length (shipped 2026-10-23, neutral)

The owner, 2026-10-23: length decides in the once-a-day rewrite, which sees the runs' lengths and
spacing, never in the live filing. At the day's repair every signature reads its run memory
(`Signature.learn_split`): the largest gap in the log-lengths with at least `SPLIT_MIN_RUNS` (4) runs a
side, the two runs either side of the cut and the sides' medians at least `MATCH_DURATION_FACTOR` apart,
becomes its split (`split_s`, stored); the side with more runs is the signature's, a run on the other
side files apart (`takes_run` at the `files_in` gates), and split siblings are neither `alike` nor
device-merged. Bench: Home fed devices 63.4 / 12.7 -> 63.5 / 12.6, Kozolec 86.0 / 3.1 -> 86.0 / 3.2,
the dishwasher scorer unchanged - its mixed signature holds one or two foreign runs among the twelve
the memory keeps, under the four a side needs. Spacing is not read yet.

### The inverter on each phase: V x I share through a voltage-learned map (shipped 2026-10-23)

A one-figure three-phase inverter used to be a third on each grid phase. It IS balanced (Home's SE17K:
every change shows on M1's B and C as a third each within 20-40 W), but the share by each phase's V x I
carries the phase-voltage unbalance the third ignores (Home: 6 W of the output at the median, 136 W at a
15 kW noon). The inverter's phases against the grid meter's are learned from VOLTAGES - a balanced
inverter's steps vote nothing - as the correlation of each phase's voltage with each of the grid's
(`phases.voltage_votes`, 10 s samples), summed over passes (`Fleet.inverter_votes`), read by
`phase_mapping` once `INVERTER_MAP_MIN_VOTES` passes have voted and the matched pairs beat the next
permutation by `INVERTER_MAP_CLEAR` (`Fleet.inverter_map`, stored). Home's SE17K is wired a <-> b against
its M1 (0.98 on the matched pairs, 0.75-0.77 elsewhere). `detection._inverter_split` reads the inverter's
volts and amps from its page or its device and the grid's volts from the grid page; without them, thirds.
`phases.share_split` is the pure split; the bench's `_prod_house` does the same from the export. Shown in
the diagnostics (`inverter_phases`, `inverter_votes`) and the sensor (`inverter_phases`, "X (L1)").
Bench, Home fed: devices 63.5 / 12.6 -> 62.1 / 14.4, Susilna impurity 13.4 -> 17.5, Polnilnica 83.8 ->
80.3, Mansarda +1.0; midday grid edges 755 / 511 / 557 -> 728 / 405 / 506 on a / b / c; idle noise
unchanged (145 / 10 / 10 W - the instrument's, and phase A's loads). Kept by the owner's rule.
Measured, not changed: `COMBINE_SETTLE_S` 0.3 s - 95.0 % of inverter stamps are within 0.1 s of an M1
stamp and the same share within 1.5 s; the rest are a whole M1 poll (2 s) late, which a wider settle
could only merge by swallowing real readings.

### Setup pages and their headings (`flowgroups.py`, `sections.py`)

A page with many fields is shown under headed sections (plan, grid, inverters, heat, inputs, detection): `flowgroups.py` says which field sits under which heading (plain data), `sections.py` nests the form on the way out and flattens the input on the way back, so handlers and stored options stay flat. A section key must differ from every field key of its step. The headings and labels live under `sections.<key>` in the translations; `dev/tests/insights/test_flowgroups.py` checks both languages. `sections.py` is Load Juggler's `config_flow/sections.py` (one copy since 3.0.0). Errors on a field inside a section are shown as base errors, because the frontend shows none under a sectioned field.

### Naming page (policy, `const.py` / `detection.py` / `config_flow.py`)

| dial | value | what it does | valid range |
|---|---|---|---|
| `DEFAULT_MIN_EVIDENCE` | 0.7 | evidence needed to be offered (a setting until 2026-09-23) | 0.3–0.9 |
| `NAMING_START_ROWS` | 6 | rows the page opens with | 3–12 |
| `NAMING_ROWS_PER_NAME` | 4 | rows added per name given | 2–8 |
| `NAMING_MIN_ROWS` | 5 | rows shown even when too few clear the bar | 3–10 |
| `NAMING_MAX_ROWS` | 24 | the menu's hard length | 12–40 |
| `MIN_COUNT_TO_NAME` | 2 | a load seen once is not offered | 2–3 |
| `NAMING_MIN_WH` | 50 | energy a load must have used to be worth naming | 10–200 |
| `WHEN_*` | 0.65 / 7 d / 2 d / 3 | when "usually runs mornings" etc. may be said | — |

Two settings were REMOVED from the detection page on 2026-09-23 at the owner's
request; their values are fixed (`DEFAULT_MIN_EVIDENCE`, `MIN_NOISE_W`) and a
stored choice is ignored. What they did, measured before removing them:
"How sure before offering a load" (min evidence) only filters the naming
page, and changes it a lot - at Home 69 of 87 namable loads clear 0.5, 30
clear 0.7, 5 clear 0.9, and the first page differs at each. "Smallest change
to notice" (min_step_w, 10 W) is a floor under each phase's measured noise:
Kozolec measures 3 W on its own, so there the floor IS the threshold, but 1
to 10 W leave its scored loads alone (boiler 338-339); at Home it binds only
now and then (20 W costs 1.8 points of purity).

Each meter holding several devices has its own list of its own detector's
signatures (`Fleet.namable`, see *A load inside a meter holding several
devices is that meter's*); a row is (meter, id), the grid's under "".

A menu row's label is cut at the dialog's width, so each row is two lines:
the label (`Signature.menu_row`'s headline) and the option's description,
which wraps - `menu_option_descriptions` in the translations, filled from the
same placeholders. A menu is also the only way to give a page a Back row: a
form's one control is Submit, which is why a load's own page is a menu and
its name box is one step further in.

### Forecast covariates (covariates.py, nowcast.py, calendars.py, inputs.py)

A term engages when its coefficient's t-value, with the variance clustered by DAY
(`covariates.day_block_t`: CR1 plus a Newey-West lag of one day, the larger of the two), clears
Student's t at `ALPHA` - for the nowcast's best lead `ALPHA / LEADS`. Features are centred on the
same hour of day's weather and the residual is against what the profile expected WITHOUT that hour
(leave-one-out, `Profile.loo_kwh`: in-sample, a slot seen once has residual exactly 0). The
`explained` share is still computed and published; it gates nothing (it drives
`Nowcast.band_shrink`). **Removed gates (2026-10-19):** `covariates.MIN_HOURS` 336 and
`MIN_EXPLAINED` 0.03, `nowcast.MIN_HOURS` 336 and `MIN_EXPLAINED` 0.03. Calendars and attached sensors: shipped the same day, below. Benches: `dev/tests/insights/forecast_bench.py cov`,
W1 = 28 Sep - 11 Oct (both sites), W2 = Home 12 - 25 Jan, Kozolec 17 - 30 Aug (its whole house
starts 4 Jul, so no heating-season window with 12 weeks behind it exists); whole-house series,
signals and nowcast states as production builds them.

| constant | value | kind | tested |
|---|---|---|---|
| `ALPHA` | 0.0005 | policy (false-engagement rate per term per fit) | swept 0.05 / 0.005 / 0.0005, temperature + hour-of-day centring, whole house hour-ahead / day-ahead W, noon-tomorrow kWh, OLD -> NEW. Home W1 (1241.0 / 1166.9 / 10.694): 0.05 -> 1249.1 / 1176.3 / 10.798, 0.005 -> 1242.6 / 1169.5 / 10.692, **0.0005 -> equal**. Home W2 (1226.0 / 1207.4 / 12.889): 0.05 -> 1245.9 / 1224.5 / 12.456, 0.005 -> 1239.4 / 1206.9 / 12.361, **0.0005 -> 1217.5 / 1202.8 / 12.319**. Kozolec: equal at all three. Only 0.0005 passes at Home; at 0.005 the whole house's own weak response (66 W/degC, t 3.1 on 84 days) engages and costs 1-2 % hour-ahead. The bar it sets at G day blocks: t 11.4 at 4, 5.4 at 8, 4.1 at 15, 3.4 at 31 |
| `MIN_DAYS`, `MIN_DAY_ROWS` | 4, 12 | count | 4 day blocks of 12+ rows (the owner's ~72 h, plus one day for the test's degrees of freedom); not swept. At 4 days even t = 11.4 is the bar, so nothing real engages before ~6 days: the bee room heater (kozolec, from 4 Oct) engaged at 7.6 days of history (12 Oct 06:00, 40 W/degC, t 6.9 against 5.9 needed at 7 days) and stood down again at 13 days (t 3.1 against 4.3); hour-ahead 178.4 -> 176.4 W, day-ahead 195.1 -> 195.8 W against no temperature at all |
| `MIN_SPREAD_C` | 1.0 degC | physical | a feature is fitted only if its centred weighted SD reaches it; far below an ordinary week, above a fog week. Whole-house cuts to 4 / 7 / 14 days of both sites never engage in October (t 0-2.1, 4-14 days; reason shown) |
| `HEATING_BASE_C` / `COOLING_BASE_C` | 15 / 24 | physical | not tested |
| `JOINT_RIDGE` | 1e-3 | ratio | not tested (numerical guard; the nowcast's variance uses the ridged fit) |
| `MIN_PER_HOUR_OF_DAY` | 5 | count | not tested (calendar table fallback) |
| `FACTOR_CLAMP` | (0.1, 5.0) | physical | not tested |
| `HALF_LIFE_WEEKS` | 3 | policy | not tested here |
| `LEVEL_CLAMP`, `LEVEL_DAMPING`, `LEVEL_MIN_HOURS` | (0.5, 2.0), 0.5, 12 | policy | not tested here; the level still judges the last 24 h with the in-sample residual (it is not a fit) |

**Result, signals off (the plan's columns), OLD -> NEW, `site` series, hour-ahead W / day-ahead W / noon-tomorrow kWh, then the sum of
day-ahead MAE over all series.** Home W1: 1241.0 / 1166.9 / 10.694 -> equal; sum 3981.8 -> 3972.6.
Home W2: 1226.0 / 1207.4 / 12.889 -> 1217.5 / 1202.8 / 12.319; sum 2821.5 -> 2815.4 (without `workshop_total`, whose
history holds one 11.9-million-kWh hour). Kozolec W1: 331.4 / 331.4 / 2.892 -> equal; sum 2185.6 -> 2185.7 (+0.06 W, `pond_filter`,
which now engages). Kozolec W2: 269.8 / 261.7 / 2.220 -> equal; sum equal. No series rises by more than 1 % and 5 W. Newly engaged
(temperature, Home W1): `central_heating` 6.8 -> 10.5 W/degC (t 5.6, 84 days), `attic_ac` cooling 79 -> 88 W/degC (day-ahead 16.1 -> 10.7 W),
`blaz_pc` 6.3, `mansarda` 24 W/degC (t 3.8), `west_blinds` and the bathroom fan at 0.02-0.05 W/degC (t 3.5-6.5): all within 1 W. Nowcast (the
evidence rule replaces 336 h and 3 %): Kozolec `boiler` hour-ahead 169.8 -> 155.9 W, `well_pump` 13.9 -> 13.2 W (now engaged, t 7.1 at 66 days),
Home `talno_gretje` 115.5 -> 91.5 W, `attic_ac` loses its nowcast (t under 3.4) and still improves (15.4 -> 11.5 W): none worse by 1 % and 5 W.
Whole-house p10-p90 coverage 0.759 -> 0.759, 0.676 -> 0.673 (Home W1, W2), 0.486 and 0.664 unchanged (Kozolec).

**Calendars and attached sensors take the same rule (shipped 2026-10-19, the owner's decision, though it fails three cells).** A signal's
on-vs-off contrast (`calendars._contrast_t`: the weighted least squares of `a = e (c1 + c2 on)`, row weights `w / e`, day-clustered `t`) must
clear `t_crit(G - 1, ALPHA)` with on AND off each on `MIN_DAYS` days; `calendars.MIN_ON_HOURS` / `MIN_OFF_HOURS` / `MIN_EXPLAINED` and
`inputs.MIN_HOURS` are gone (the residual share is still computed, and a negative one still refuses). Calendars and the attached sensors
fit the residual leave-one-out, like the temperature term, and when a signal passes detection against the mixture profile but no effect
fit engages against the baseline, the MIXTURE profile stays (the baseline "was for nothing": the attic sensor from 3 Aug, day-ahead
10 -> 136 W; with the gate alone it took Home W1 hour-ahead 1312 -> 1243 W). Against the old gates, with production's signals on, `site`
hour-ahead W / day-ahead W / noon-tomorrow kWh, at `ALPHA` 0.0005, reproduced on the shipped code (2026-10-19): Home W1 1366.3 / 1171.5 / 10.575 ->
1241.0 / 1166.9 / 10.694; Home W2 1465.4 / 1268.0 / 14.660 -> 1221.5 / 1206.1 / 12.319; Kozolec W1 349.8 / 336.8 / 3.010 -> 331.4 / 331.4 / 2.892;
Kozolec W2 288.4 / 255.9 / 2.011 -> 268.5 / 262.1 / 2.215. Sums of day-ahead MAE 4129.2 -> 4029.3, 3006.0 -> 2818.9, 2222.6 -> 2189.3, 2091.1 -> 2035.1.
It fails three cells: Home W1 noon-tomorrow +0.12 kWh (1.1 %), Kozolec W2 day-ahead +6.2 W (2.4 %) and noon-tomorrow +0.20 kWh (the old gates engage
the boiler temperature at Kozolec W2, which happens to help the day-ahead). The owner shipped it regardless: Home's hour-ahead gain
(125 and 243 W) outweighs the small Kozolec loss. Without it, the temperature term on top of the old calendar gates left Home W2 with signals on
1.4 % worse hour-ahead than before INS-15 (1465.4 -> 1486.3 W). `DETECTOR_GENERATION` is not affected (forecast only, nothing stored changes meaning).

**What is running now (INS-17, 2026-10-18).** The `running_markdown` attribute of the Detected loads sensor (`Fleet.running` -> `running_markdown`) lists the GRID's runs, legs started within `MERGE_TOLERANCE_S` being one, each told through `_Open.meter` (the meter whose own step placed it) and that meter's run of it, the `_Open` opened at its `_steps_over` rise. A meter's run never makes a row of its own, so nothing is listed twice; a meter holding one device is a row named after it (or its signature's name); a run the grid placed on no meter, or whose meter run is gone, is the grid's own guess. A meter's load carries the meter's own signature id, the one `Fleet.namable` offers under that meter. Watts are the runs' `open_scale`d watts, as `Detector.active` reports them. The `#id` on a naming row's detail line is what the card links by; HA has no URL into an options-flow step or a single repair (frontend checked 2026-10-12), so the link opens the entry, highlighted. `Fleet.running` is the ONE answer to "is this load on": the named running sensors (`Fleet.active_by_name`), the naming page's "on now" and `signatures[].running` (`Fleet.running_refs`), and the card. The state, `unknown_load_power` and the `active` / `meters.*.active` lists stay phase totals, their `signature`/`name` the total's best match, not "is X running". Do not add a second way to say a load is on (`Detector.active_by_name` / `running_now` were deleted for it). A named load running past its typical length (`elapsed > duration_s x MATCH_DURATION_FACTOR + 60`) is not matched by `_guess` and reads off; a meter's run with no grid run behind it does not turn its sensor on (a placement miss to fix in detection, not a reason for a second source).

**The signature library is its own sensor (2026-10-25).** `signatures` and `meters` moved off the Detected loads sensor to `SignatureLibrarySensor` (entity `..._signature_library`, state = signature count, diagnostic, all attributes unrecorded). Why: Detected loads is rewritten every pass and its signatures were ~0.5 MB (356 KB signatures + 124 KB meters), so every connected dashboard and phone received them each pass and the state machine rebuilt them - on a Yellow already swapping (Home: 1.9 GiB RAM, 76-92 % used). The rows (`insights/detect.py` `signature_rows`) hold nothing that depends on the clock: no `running`, no `last_seen_ago_s`, no "last ran ... ago" in `description`; a pass that files nothing writes no state. What moved to the live sensor: `running_ids` (the signature ids running now) and `meters_active` (each sub-meter's active loads). A card works the age out of `last_seen_ts` (epoch s; `last_seen` stays as ISO) and tells running from `running_ids`. Every per-signature field is kept (the owner, 2026-10-25). Breaking for anything reading `signatures` / `meters` from Detected loads: Home's "To name" card and Kozolec's two cards (templates in the HA_Configs notes, applied at deploy). `dev/tests/insights/test_library_rows.py`.

### The house forecast and the SOC planning sensors (2026-10-17)

- **House forecast = its parts.** `profile.assemble` (pure; the coordinator and `dev/tests/insights/forecast_bench.py MODE=parts` call the same walk): a meter's own part is its series less its mature parts (`PART_MIN_WEEKS` = 6, swept 0-12), built = own + mature parts' forecasts, the whole's independent fit supplies the band only. The own part is SIGNED (`forecast(signed=True)`, `subtract_all(floor=None)`): Home's grid-derived consumption sits 99 W below its top-level meters, and a remainder clamped at zero put +216 W into the sum. Only the sum is clamped; the remainder sensor stays clamped. `forecast_exclude` ("Not in the house forecast") is never added back and always comes out of its holder's own part.
- **Planning sensors** (`insights/planning.py`, `PlanSensor`; options page "SOC planning", keys in `const.py`): `max_soc` (the old target, renamed 2026-12-11 with its history by `__init__._migrate_plan`; Load Juggler's inverter reads its state only, so the id stays), `min_soc`, `daily_excess`. The Max SOC is full - room - **Top buffer** (option key `plan_target_margin`, attribute `top_buffer`), the room counting only the surplus above `plan_export_limit` kW (default 0). Each number plans on the house forecast less its own left-out loads, `plan_exclude_max` (chargers - a Load Juggler EVSE entry's or ocpp's - ticked once, remembered in `plan_chargers_seeded`) and `plan_exclude_min` (empty by default); the old "Not in the house forecast" list (`forecast_exclude`) is gone, every load is in the house forecast (the owner, 2026-12-11). The rest: one balance `net_i = w_p(i) x production_scale x production_i - w_c(i) x consumption_scale x use_i`, raw values, last reading kept (`held_since`) when an hour of the horizon is missing. Ported from Kozolec's three template helpers; `plan_all` is what the coordinator and a replay both call. The sun is `_solar_forecast` (the dashboard's forecast integrations, arrays summed) - identical to the Open-Meteo day sensors' `wh_period` over the hours they share (checked 2026-10-17, max difference 0.0 Wh). Planning-only per-device flag `plan_spread_evenly` (the tanks): their energy spread evenly over the horizon, as the helpers did.
- **Room and rate sensors** (what Load Juggler's early start reads): *Room to absorb today* (`room_to_absorb`, kWh) and *Absorption rate* (`absorption_rate`, kW, the 95th percentile of the active hours) each exist for an Energy-dashboard device (`DeviceRoomSensor` / `DeviceRateSensor`, from the coordinator's hourly series, `device_room` / `device_rate`) and for a detected named load (`NamedLoadRoom` / `NamedLoadRate`, both from `Fleet.hourly_by_name`, hour start -> Wh, the last `HOURLY_KEEP_S` = 11 days of its filed runs; `rate_from_wh` divides by 1000). The same rule makes and forgets both of a name's: not for a name that is a dashboard device (its own) or a metered device. An hour's energy is its mean kW; a named load's history is shorter than a device's, so its rate needs five active hours inside 11 days.
- **Base consumption** (`base_consumption`, `PlanSensor` with `which="base"`, W): the LOWER of today's and tomorrow's 10th percentile (`BASE_PERCENTILE`, interpolated, so about the second-lowest hour of a twelve-hour day) of the house forecast's hours (`use`, kWh an hour x 1000) between the sun forecast's first and last lit hour of that day (`daylight`: above 1 % of the day's peak, as `sun_window` reads it; no `sun.sun` entity). Only the daylight hours the horizon still holds count; a day with none (today after dusk) or with no sun forecast is unknown and the other stands alone; both unknown = unavailable. Never held (no `held_since`), enabled with the planning sensors (sun forecast linked and a battery capacity). Load Juggler reads it through an optional entity field. Not the detector's idle `base_load` sensor. **P10, not the minimum (the owner, 2026-10-19):** Kozolec read 8 W for tomorrow 11:00 (today's 173 W), one odd forecast hour. Replayed (profile-only house forecast at 06:00 each day, the sun forecast stood in for by the day's measured solar; `scratchpad` throw-away script): Kozolec 15 Aug - 14 Oct, 61 days, P10 median 437 W (range 227-1,311, p10-p90 274-775) against the old minimum's 192 W (136-280); Home 1 Sep - 14 Oct, 44 days, P10 median 2,643 W (1,831-3,262) against 2,131 W (1,479-2,925). The minimum is mostly the sunrise or sunset shoulder hour; P10 skips it and reads the second-lowest hour of a twelve-hour day, not an outlier (the percentile was not adjusted). The replay's forecast has no temperature or nowcast, so it never produced the 8 W hour; that came from production's signals.

## Storage and generations

`DETECTOR_GENERATION` (in `detection.py`) gates the stored signature library.
**Bump it whenever the meaning of anything persisted changes** — a rebuild is
the only way to undo damage already baked into a library, because merging is
destructive. A fix to the merge rules stops new damage and cannot un-merge
what walked together before.

Adding a field with a default needs no bump; changing what an existing field
means does.

The hours a confident unnamed load keeps past the ten days (`Signature.older`,
a year of them) are not in the library's store but in
`dynamic_ocpp_evse.<entry>.detection.history`, saved with it (`_persist`) and
read only beside the library it was saved with: a reset or a generation
starts it empty.

## Deploying

Since 3.0.0 this ships inside Load Juggler: `dev` builds automatically and the
release workflow tells Home and Kozolec to download it (the Marketplace); the
other sites take a build only on the owner's word. Tokens live in
`../Load_Insights/data/<hostname>` (gitignored).

1. push to `dev` — `.gitea/workflows/GiteaRelease.yml` tags a pre-release
   build (its `PRE` flag: a push to `dev` or `dev-*`)
2. Home and Kozolec download it within a minute or two; it is installed at the next restart
3. restart each (`POST /api/services/homeassistant/restart`), wait for `RUNNING`
4. a generation bump rebuilds by itself; otherwise call
   `dynamic_ocpp_evse.reset_detection` to re-run the 10-day backfill
   (`forget_names: true` drops the carried names too - a full reset; the
   named loads' registry entities are then removed by hand, and naming a
   load again recreates the same entity ids, so its statistics carry on)
5. wait for `caught_up`, then read the numbers back off the sensor
   (a named load's sensors appear as its name re-attaches during the re-read;
   before the follow-up to build 1613 they stayed unavailable until a reload
   of the integration - `POST /api/config/config_entries/entry/<id>/reload`)

The detected-loads sensor publishes what the gates measured — `resolution_w`,
`pf_floor_w`, `noise_floor_w`, `baseline_w` — so a gate can be checked against
a site instead of assumed. Add to that list rather than debugging blind.

**Profiling on a site** (2026-11-09, Home's freezes): `dynamic_ocpp_evse.profile_passes`
(`passes`, default 10) runs the next passes' `fleet.process` under cProfile in its
executor thread (Home Assistant's own profiler sees only the event loop's thread),
then logs the top functions and each pass's `last_pass` as a warning and writes
`/config/load_insights_profile_<utc>.pstats`. `last_pass` also times the event
loop's own steps after detection: `live_s`, `persist_s`, `listeners_s`,
`dashboard_s`, and `total_s`. A replay on the Mac cannot stand in for the
site: Home's 1-minute pass replays in 71 ms and took 2.6-9.5 s on the Yellow.
With `seconds` (2026-11-10) it profiles the whole process for that long instead,
every thread, and the report opens with the CPU seconds per owner (integration,
library; a builtin's time split among its callers): the pass profile sees another
integration only in the second or two a pass takes, so it cannot price one.
The first whole-process window at Home (2026-11-10, 120 s, after the template and entity cuts) put Load
Insights at ~3.1 s CPU a minute, two parts of it pure waste, both fixed: `Detector._pair` rebuilt the
id -> pair dict on every miss, and ids merged or evicted away miss every time (a Home replay: 570,013 calls,
85 % misses, every answer checked equal to a fresh lookup; live ~0.4 s/min, nearly all from `start_name`) -
it is now rebuilt only when `pairs` is another list or grew; and every pass matched the same meter sensors
by name again (`match_meter_entities` via `beside` and `_resolve_submeters`, ~0.5 s/min), now remembered by
the rows' contents (`detection.match_rows` / `beside_of`, lru_cache) so `phases.py` stays Load Juggler's
verbatim copy. Then `start_homes` (the other half of the live naming, ~0.2 s/min): it scanned every key of
`pair_home` per call; now an index of the keys by start group (`_starts`), dropped when a key comes
(`_file`) or moves (`_promote`) or `pair_home` is another dict - a Home replay, 985 calls, every answer
equal to the old scan, order included.

Every attribute assembled per update must be in `_unrecorded_attributes`;
`dev/tests/insights/test_sensor_attributes.py` fails otherwise. The library runs to well
over 16 KB and the recorder will choke on it.

**Sub-meter reactive power (2026-09-30 night, Home's ten days):** a 3EM
publishes no reactive power and an UNSIGNED power factor (RPC and Modbus
alike, fw 2.0.1). Its reactive part is now sqrt(S^2 - P^2) from its apparent
power, each reading paired with the power reading of the SAME update
(SAME_UPDATE_S): read "as of", a kiln leg's switch-off paired 34 W with the
3505 VA before it. Checked on the kiln's legs at Hiša, which must read 0.866
(phase to phase): within 0.03 of it, A / C / A+C, 62 / 43 / 36 % before, 99 /
63 / 90 % with the pairing on the power factor, 98 / 86 / 98 % on the apparent
power; the step-weighted IQR of power factor inside a group Hiša 0.126 ->
0.022, Mansarda 0.244 -> 0.110. The house scores do not move (purity 79.4 %,
wconc 55.8 % either way, SUBS=prod): the house's grouping never reads a
sub-meter's reactive power. Ruled out: signing the size by the grid meter's
signed change (choose +size or -size by the nearer change) - its noise flips
small levels, 98 / 86 / 98 -> 94 / 39 / 82 %, spread 0.022 -> 0.198. The same
pairing on the grid meter's own signed var changed nothing.

**Ruled out 2026-09-30 night: a sub-meter's steps as evidence in the house's
clustering** (SUB_KEYS - each meter's steps a "meter:<name>" input, keying
house steps it saw at the same moment the way a thermostat's change does).
Home purity 79.4 -> 81.0 %, wconc 55.8 -> 57.6, kiln 454 -> 462 full-size, pump
451 -> 453 clean, the mat caught 53 -> 49 %; energy F0.5 30.4 -> 28.1 (precision
74.2 -> 80.3, recall 9.0 -> 7.8). Kozolec energy F0.5 72.7 -> 66.7, recall 73.8
-> 46.3: the Pond EVSE's rises and falls landed in differently keyed clusters,
its runs stopped closing, and one run of 10.5 kW for 289 min took 50 kWh.
Voltage-normalised sizes were measured earlier in the cluster lab: purity
0.860 / conc 0.760 against 0.861 / 0.766 for plain size (h 0.015).

**Experiments branch, 2026-10-01 (not on dev): measured on the corrected
benches** - energy: a run is a device's only when its meter switched on with
it, credited with the meter's draw above its idle floor; labels: against the
meter's draw just before the run (the old "minutes before" average read a
charge that followed another as no one's). Ten days, SUBS=prod:

| version | Home pur/wconc | mat over | Home F0.5 / wrong kWh | Koz wconc | Koz F0.5 / wrong |
|---|---|---|---|---|---|
| baseline (dev) | 75.4 / 48.1 | 1.8 h | 38.4 % / 8.0 | 89.9 | 80.9 % / 22.4 |
| split + close, noise as before | 78.3 / 52.1 | 1.8 h | 34.2 % / 8.1 | 89.6 | 81.3 % / 23.6 |
| + noise from moves, factor 4 | 72.0 / 44.4 | 5.9 h | 38.2 % / 7.2 | 95.0 | 82.9 % / 18.0 |
| ... factor 5 | 74.4 / 48.9 | 2.8 h | 36.9 % / 7.4 | 94.6 | 81.3 % / 21.9 |
| ... factor 3 | 71.0 / 38.5 | 5.4 h | 41.7 % / 10.2 | 97.1 | 82.4 % / 16.9 |
| ... factor 3 + EDGE_BY_METER | 70.8 / 35.9 | 3.9 h | 47.1 % / 5.7 | 97.4 | 83.8 % / 17.6 |
| ... + an unplaced step joins the busier located cluster (deployed, generation 17) | 71.4 / 36.0 | 3.9 h | 41.0 % / 3.6 | 97.4 | 82.6 % / 18.9 |
| hard, starts only (a; experiments default) | 70.5 / 35.3 | 6.8 h | 45.3 % / 3.0 | 97.3 | 82.7 % / 18.9 |
| soft, starts only | 70.9 / 37.6 (228 sigs) | 3.3 h | 43.9 % / 5.9 | 97.1 | 83.1 % / 16.7 |
| soft, all steps | 70.8 / 37.2 | 3.7 h | 40.9 % / 8.5 | 97.1 | 82.1 % / 17.8 |
| a device spans a plain and a placed cluster | 69.9 / 38.6 | 3.9 h | 40.4 % / 6.5 | 97.4 | 80.7 % / 25.2 |
| placement size tolerance 30 % | 69.9 / 37.7 | 20.6 h | 41.4 % / 3.8 | 97.5 | 82.6 % / 18.9 |
| meter window 3 x its interval | 69.2 / 37.6 | 5.9 h | 45.2 % / 11.4 | 97.1 | 78.6 % / 16.5 |
| meter window 2 x its cadence, placement only | 70.2 / 40.1 | 13.1 h | 43.2 % / 9.7 | 97.2 | 82.7 % / 18.9 |
| (a) with energy gated at quality 0.3 / 0.5 | - | - | 36.8 % / 2.0, 33.7 % / 1.7 | - | 82.3 % / 18.6, 81.7 % / 17.9 |
| unified: meters' own declared steps, same direction (hard) | 72.0 / 39.9 | 5.4 h | 46.1 % / 11.5 | 97.5 | 83.2 % / 17.3 |
| + meter vs grid over the meter's span (hard; kiln ladder 63 -> 27) | 70.0 / 38.8 | 4.7 h | 41.2 % / 5.7 | 97.4 | 83.3 % / 17.3 |
| + symmetric union with chaining, overlap as timing (hard) | 70.3 / 37.6 | 5.5 h | 45.1 % / 9.3 | 97.7 | 81.2 % / 19.3 |
| + span from one cadence before the first new reading, hard, gate 0.3 | 70.1 / 37.4 | 4.9 h | 38.6 % / 7.4 | 97.7 | 82.8 % / 16.7 |
| ... soft, gate 0.3 | 70.5 / 36.0 (233 sigs) | 3.3 h | 34.5 % / 5.2 | 98.1 | 83.2 % / 16.7 |
| + a reading followed by silence held, on any meter (hold fix; hard, gate 0.3 from here) | 69.9 / 39.5 | 5.8 h | 34.9 % / 6.6 | 97.6 | 81.6 % / 19.9 |
| level confirmed over time, p2 of 60 gaps, 2 / 3 cadences | 72.9 / 43.9, 76.4 / 48.5 | 14.1 h, 6.9 h | 36.3 % / 2.8, 36.9 % / 8.2 | 94.9, 95.7 | 66.2 % / 25.3, 57.0 % / 45.2 |
| confirmed over 1.5 / 2 periods, silence by the cadence | 70.0 / 38.2, 71.3 / 47.3 | 5.3 h, 25.0 h | 35.3 % / 4.0, 24.0 % / 1.7 | 96.0, 97.6 | 79.4 % / 21.5, 65.6 % / 1.5 |
| one cadence rule, p5 of 60 gaps, 2 / 3 cadences | 73.5 / 41.5, 72.6 / 43.9 | 2.2 h, 2.2 h | 34.7 % / 10.0, 37.6 % / 9.2 | 92.6, 96.7 | 53.8 % / 40.2, 80.3 % / 23.7 |
| ... p5 of 600 gaps, 2 / 3 cadences | 73.4 / 44.1, 76.1 / 48.4 | 2.4 h, 7.8 h | 34.2 % / 9.6, 37.1 % / 12.0 | 97.3, 97.2 | 69.1 % / 25.7, 82.9 % / 18.9 |
| moving-gap cadence (p10), 2 cadences | 73.1 / 42.3 | 2.5 h | 21.5 % / 1.5 | 97.6 | 83.1 % / 16.2 |
| ... 3 cadences | 75.3 / 48.2 | 4.2 h | 42.5 % / 7.8 | 98.1 | 84.2 % / 17.1 |
| + union capped by the slower meter's reach | 75.3 / 49.6 | 2.0 h | 42.6 % / 8.0 | 98.1 | 84.2 % / 17.1 |
| + a meter that held its value is no unplaced step's place (deployed, generation 18) | 73.6 / 47.0 | 2.3 h | 44.0 % / 2.8 | 98.1 | 84.3 % / 18.1 |
| ... the same ungated, as production runs; generation 17 ungated was 41.0 % / 3.6 and 82.6 % / 18.9 | - | - | 48.0 % / 3.7 | - | 84.6 % / 17.5 |

The symmetric versions file the pump's runs at the wrong size 91-95 times
(53-59 before) - open, not the span start. The hold fix took it to 47, the
moving-gap cadence at three to 43-44 (505-506 clean of 665); the kiln's ladder
from 41 to 30, and 24 with the union capped by the slower meter.

**A meter's cadence (2026-10-01).** One number sets how long a new level
must hold, how long a silence means the value held, and how far back a
change's span can start: SUSTAIN_CADENCES (3) of the meter's cadence.
- **Measured from all gaps, a low percentile misreads a polled meter.**
  Kozolec's Victron is polled every 5.3 s, and once a minute its integration
  refreshes every entity anywhere in the poll. While the EVSE charged, the
  5th percentile read 2.3 s, even over 600 gaps. A normal poll then counted as
  silence, a held stand-in confirmed the boiler's half-caught start, and its
  stop closed the EVSE's charge (27.09 11:37).
- **A high percentile misreads a heartbeat meter.** The IR panel and Susilna
  write every 60 s but report a change within 5-12 s.
- **The gaps after a reading that moved past the noise read both** - how
  often the meter writes while its value changes. At their 10th percentile:
  Victron 5.1 s, grid meter (Home) 1.1 s in the detector (1.6 for the meter
  alone), hidrofor 9.9, EVSE 10.1, IR panel 5.0, Hisa 4.8-6.0, Mansarda
  4.1-4.8. The 10th is the lowest that skips the Victron's refresh: at most
  9.3 % of its post-move gaps in any 600.
- **One update is readings under 0.5 s apart** (SAME_UPDATE_S). Pairs are
  all under 0.2 s - Home's grid meter and inverter, a 3EM's power and
  apparent power. Real readings come from 0.8 s: the grid meter 3,064 times
  0.8-1.0 s apart in ten days, which the old 1 s limit dropped.
- **The 3EMs write a phase no faster than about every 4 s**, as recorded:
  Hisa A 49 gaps of 1-2 s against 6,864 of 4-5 s. Hisa's 8-16 s writes
  merged the floor mat into the kiln's start (one reading at the mat's level).
- **Confirming over the period (the median gap) instead** held Hisa's levels
  30 s, its writes being 15 s apart when little moves.
- **One gap measure (2026-10-02).** The interval IS the cadence: every
  caller of the median of the last 60 gaps (`INTERVAL_PERCENTILE`) and of
  `reading_cadence` (the 5th percentile of all gaps, until ten moving gaps
  were known) reads the moving gaps' 10th percentile, taken from the first
  moving gap (the smallest until there are ten) and stored with the phase.
  The once-a-minute heartbeat meter (`test_a_slow_meters_silence_is_a_held_value`)
  keeps 18 of 20 cycles from cold and 20 of 20 after a restart, as with
  `reading_cadence` (14 / 16 with the moving gaps neither used from the
  first nor stored). The interval test pinned an artefact: its quiet leg
  skipped exactly a third of an alternating value's readings, so the median
  read 6 s while every gap after a move was 12; rewritten as the recorder
  behaves - the value changes on a quarter of the polls and holds between -
  the median reads 12-18 s and the cadence 6.0.
- **Why the pump lost runs under it** (the previous phase's lead: 490 -> 482
  clean, missing 25 -> 31). Run by run against its meter: 10 of the 18 runs
  lost were closed by `_unseen_stop` 5-11 s after their start, at their full
  size - "missing" (an 11 s run is a blip) or "short". Each time the phase
  already carried a shortfall nothing fitted - an older run followed while
  alone up to everything above the floor (a 407 W start followed to 1,348 W)
  - and the pump, the next run of about its size, was taken for the one that
  stopped unseen at its first settling drop. The gap estimate there 1.06 s
  against the median's 1.94, the sustain identical (it already ran on the
  cadence). Not caused by the estimator: `_unseen_stop` closes the same 680
  runs at Home either way, as young; the estimator only reshuffled which pump
  runs met the trap. Fixed where it is: a run is fitted only to what fell
  short SINCE it started (`_Open.short0`, the shortfall standing when it
  began, not stored). Kozolec's pond EVSE was its other victim (energy recall
  76 -> 95 %). Counting each run at min(followed, start) instead fixed the
  pump too but lost a ramping load's real growth (Kozolec's Scala2 signature
  took 9 kWh not its own) - checkpoint d067ce6, not kept.
- **Benched as a 2 x 2, each the mean of five pass slicings (SLICE 4-8)**:

  | | old estimators | one estimator | old + shortfall fix | shipped (both) |
  |---|---|---|---|---|
  | Home + thermostat pur / wconc | 78.1 / 48.1 | 78.5 / 49.4 | 77.1 / 47.7 | 79.1 / 50.1 |
  | Home SUBS=prod pur / wconc | 75.2 / 46.0 | 76.6 / 47.1 | 76.3 / 46.8 | 77.3 / 47.8 |
  | kiln full / ladder / single | 472.6 / 13.6 / 7.2 | 469.0 / 12.6 / 8.2 | 474.0 / 14.0 / 4.0 | 472.6 / 12.2 / 3.4 |
  | pump clean / missing (of 665) | 486.0 / 26.8 | 483.8 / 30.0 | 491.2 / 27.2 | 492.2 / 27.8 |
  | mat h / over | 48.7 / 2.1 | 49.5 / 2.1 | 48.9 / 2.1 | 49.4 / 2.1 |
  | Kozolec pur / wconc | 99.2 / 93.4 | 99.1 / 95.4 | 99.1 / 93.3 | 99.2 / 95.6 |
  | fridges within 25 % / purity | 64.8 / 87 | 64.8 / 87 | 65.0 / 86 | 65.0 / 86 |
  | energy Home P / R / F0.5 | 81.3 / 27.8 / 58.6 | 87.3 / 27.4 / 60.6 | 82.9 / 27.6 / 59.1 | 81.9 / 28.4 / 59.4 |
  | ... pooled P / wrong kWh | 81.5 / 10.1 | 85.8 / 7.2 | 79.7 / 11.2 | 82.8 / 9.3 |
  | energy Kozolec P / R / F0.5 | 94.6 / 81.3 / 91.6 | 94.3 / 81.3 / 91.4 | 95.4 / 93.8 / 95.1 | 95.3 / 93.6 / 95.0 |

  The estimator alone is the precision win (Home's pump signature 6.2 ->
  3.2 kWh not its own) and cost the kiln 3.6 pulses and the pump 3 more
  missing; the shortfall fix alone costs Home a point of purity and 1.8 of
  pooled energy precision for 5 pump runs, 3 kiln single-legs and Kozolec's
  charger; together every precision figure is at or above the old one but
  the fridges' A/B purity (87 -> 86 %, one run: the two fridges the owner would
  rather see as one). What the fix gives back of the estimator's Home
  precision (85.8 -> 82.8 pooled) is the trade still open: the pump
  signature's extra wrong energy is a handful of 25-67 min runs starting
  within a minute of the pump. The one traced (09-26 05:31, 613 Wh) is a
  phantom: a multi-close took a phase's last open runs while it still read
  700 W, the level fell back to the floor, and the 700 W came back as a new
  start - a fault older than either change.
- **The pass slicing is the bench's noise**: SLICE 4 / 5 / 6 / 7 / 8 on the
  old code moved the pump's clean runs 482-490, the kiln's full-size 469-475,
  Home's purity 77.1-78.6, Kozolec's wconc 89.8-95.8 (6 and 7 are the low
  ones: the Scala2's "69 -> 121" was mostly that) and Home's energy precision
  76-88 % (its headline weighs Susilna's 1 %-recall signatures by her 63 kWh;
  read the pooled precision beside it). PYTHONHASHSEED changes nothing.

Unplaced steps are a SIZE disagreement between the meter's step and the
grid's, not timing: Hisa 36 of 168, Mansarda 44 of 186 inside the window
(2026-10-01). Wider windows place and split wrongly. The quality score
(step: size over noise x settling x not crowded; run: lesser end x size
agreement) gates Home's wrong energy down; Kozolec's wrong energy sits in
runs the detector is sure of.

SPLIT_BY_METERS books a house step its meters stepped with as their shares
and the rest; TOO_BIG (`_unseen_stop`) closes a run bigger than the whole
reading, on its start size (its followed size carried held drops and booked a 3,346 W charge
at 4,448 W for 410 min). NOISE_FROM_MOVES re-learns noise from moves: a 65 W
load cycling on Hisa's phase C (25-50 s) had held the house's floor at 228 W.
EDGE_BY_METER groups a single-phase step under the innermost meter that saw
all of it; it splits devices whose meter misses steps (Home 279 signatures,
270 with the busier-cluster rule - the fragmentation is NOT solved: Home's
wconc 36 against the baseline's 48).

## Known shortfalls

Open defects, with what is measured and what is guessed. Numbers are from the
two sites' ten-day exports unless stated.

### To explore or discuss (2026-10-03)

- [ ] **Named-load absorption rate understates short loads** (seen 2026-10-21 on Home) - `NamedLoadRate` is the 95th percentile of a named load's active hours' mean power from hourly energy, so a load that runs minutes per hour reads low: the Kettle 0.095 kW (a ~2 kW element), Le Hottie 0.367 kW. Andrej's named loads read right (Hladilnik A 70 W 0.074 kW, Neznano C 78 W 0.084, Neznano B 43 W 0.047: they run long). Fine for the long-running loads early start pairs with (Kozolec's boiler 1.58 kW, heater 0.56 kW read right from device statistics); a short load should not be pointed at it as an early-start rate. A shorter-window rate (the load's own sessions' power) would fix it; not needed while nothing short is an early-start load.
- [ ] **Discuss: multi-step pairing** - a start that ramps in steps (Mansarda's
  ~400 W load: 142 -> 404 -> 465 W over 15 s) is booked at its first step and
  cannot pair with its full-size stop. Agreed meanwhile: a run placed at a
  meter is closed once that meter's total reads below the run's opening size.
- [ ] **Back burner (forecasts, parked 2026-10-03 - detection first): an input's
  "existence".** A sensor input's existence means "hours its history is known",
  so a sensor whose history starts mid-window (the attic living-room
  temperature, from 3 Aug) acts as a date marker. Since linked inputs act only
  on their device (d016699), Attic AC's baseline stands on its July and its
  day-ahead error rose 54 -> 145 W. Proposed: a sensor input fits only its
  states, never its existence; calendars and binary inputs keep both. Also
  parked: the site still forecasts worse with signals than without (1237 vs
  1070 W hour-ahead over 1-3 Oct; on the INS-15 windows, Home W1 1366 vs 1241 W,
  Home W2 1465 vs 1226 W hour-ahead). The first cause is found (2026-10-19): a signal that
  passes detection against the mixture profile replaces the profile by a baseline
  without its on-hours, and the fit of its effects against that baseline can then say
  no - the baseline stays; the attic sensor, from 3 Aug, is the case (day-ahead 10 -> 136 W).
  Keeping the mixture profile when no effect engages (shipped with the evidence gate, 2026-10-19) took Home W1 hour-ahead 1312 -> 1243 W. Backtest: `dev/tests/insights/forecast_bench.py cov`.
- [ ] **Temperature evidence re-opened 2026-10-12, shipped 2026-10-19 (INS-15):** the
  temperature response and the device-state nowcast engage on a day-clustered t-test,
  `ALPHA` 0.0005, `MIN_DAYS` 4; see "Forecast covariates" under the dials. Calendars and
  attached sensors under the same rule shipped the same day on the owner's decision, though it fails three cells (see the dials).

### Confirmed, unfixed

- **The day's repair and the clock.** After 25 October (end of summer time) the day boundary sits an hour off local midnight until the next restart (`main.tz_offset_s` is set once); any 24 h window is a valid day for the cap. A restart no longer shortens the day in progress: its runs and readings are stored.

- **The detector reacts to readings that should not matter - partly fixed**
  (2026-10-04, the noise cards on 77c3159; traced and fixed in exp4, the
  overnight log): dropping one reading in ten thousand, or moving each by up
  to 1 ms, changed Home's library by up to 14 % (circuits 813 -> 828-925
  signatures) and a load's capture by up to 27 points. Two root causes, both
  a schedule counted in readings or steps from the first, so one more or less
  moved it for good: the noise and relative noise re-measured in blocks of 120
  moves (now the median at every reading, and on the clock - `NOISE_WINDOW`,
  `REL_REFRESH_S`), and the size histogram cut every 32 steps (now at every
  step - `EDGE_RECUT`). Traced on Home circuits, a reading in 10,000 dropped:
  steps differing 23,439 -> ~1,000, sessions only one replay filed 146 -> 14
  kWh, filed into another signature 36.6 -> 3.6 kWh. Left: (1) a mark counted
  in cadences falls on a beat meter's readings (the 3EMs write on whole
  seconds; three cadences of 5.003 s = 15.009 s against readings 15.002-15.012
  s after a change) - a half or a tenth of a cadence's slack fixes it under
  jitter and costs Home hidden 2-5 points of impurity, not kept
  (`exp4-fragility-beat-slack.patch`); (2) the noise learns only while no run
  is open, so a run one replay keeps open freezes it at another value for
  hours; (3) the library's caps (200 signatures, 150 edges a group) evict by a
  ranking a small difference reorders, and each eviction refounds a load
  (without the cap, sessions in another signature 7.5 -> 3.7 kWh). The start-of-window
  copies the replay fed as readings are dropped since 0005337.

- **Signature churn with a device per start cluster** (2026-09-30, the
  all-phase events): Home makes 1,835 signatures in ten days and keeps 237 -
  the 200 cap evicts unnamed ones and their cluster's next run makes a new one.
  Named loads are never evicted, so the statistics are safe; what suffers is
  the library's memory of unnamed loads and the store's size. A per-cluster
  cap tied to the edge library (EDGE_LIBRARY) or signatures born only from
  established clusters are the candidates; the recurrence gate at 8 steps
  cost Home too much (see "ruled out").

- **Home's pump and the compressor's A leg share one size cluster, and the
  legs rule chains them into one device** (traced 2026-09-30, ten days,
  `dbg_blob.py`). Cluster #2 on A (911 W, 1,193 rises) holds the hidrofor's
  starts (470 labelled, alone on their phase 94 % of the time) AND the
  three-phase Kompresor's A leg (the unlabelled 710: 53 % come with a B and a
  C rise within 3 s, median legs 831 / 848 / 834 W - the notes say ~840 W per
  leg). The compressor's legs link #2 to #20 (B 859 W) and #3 (C 697 W): 291
  and 286 co-starts against 117 and 192 by chance, so the chance test joins
  them, and device filing then pools the pump's runs with the compressor's.
  Not PV: the chained clusters' steps come with SMALLER inverter swings than
  a random daytime step. A share rule on the links cannot fix it either: the
  pump dilutes the A leg's share to 24 %, so the compressor would lose its
  legs instead. Per phase the two starts are the same size and both are
  motors; as EVENTS they are (900, 0, 0) and (840, 850, 830) and trivially
  apart - the case for clustering joined all-phase events rather than
  per-phase steps (see the vector study under "ruled out": even on the
  scores, the kiln A+C on 99 % of its events).

**Sustain now costs loads that wander.** `SUSTAIN_SECONDS = 5.0` could never
fire at 6 s sampling; `SUSTAIN_INTERVALS = 1.5` fixed that, and was the
largest improvement found. But a level must now hold for about three
readings, and a continuously varying load rarely does: Home's NASA station
(computers) lost ground on both halves of the data. `ALIKE_MAD_SHARE`
recovers most of it. A cleaner fix would be to know which loads ramp or
wander - the transition-position test that told Kozolec's Scala2 pump apart
from an averaging meter - and not demand a plateau of them.

**The pairing cap binds, but moving it does not fix single-leg.** Home's
phase C sits at `MAX_OPEN_EDGES = 12` through a kiln firing. Swept 4-40 at
both sites: lower looks better by share at Home, which is mostly the
population trap; on absolute clusters Home prefers 8 and Kozolec 12, small and
opposite. Single-leg sessions stay at 134-184 throughout, and so they do across
every merge window from 8 to 40 s. The single-leg mechanism is still unknown -
it is neither the cap nor the merge window.

**A short surge is invisible at 6 s sampling, and a mean hides the rare
catch.** Home's Kompresor is an ABAC LN1 A39B 100 T3 DOL: 2.2 kW, three-phase,
started direct on line (no soft start, no star-delta) with a head unloader, so
it spins up against no compression and the inrush is over in well under a
second. Of 396 starts over fifteen days, the first reading caught a surge
>= 2.5x on 3 (0.8 %), up to 3.5x; the median first reading is exactly the
running level. That is an instrument limit, not a detector bug. But
`Signature.inrush_w` is a running MEAN, so three catches in 396 average to
nothing and the evidence is lost. Kozolec's fridge, a hermetic compressor
starting against pressure, catches its surge on most starts and shows +150 W.
For rare catches, the largest surge seen or the share of starts showing one
would keep what the mean discards.

**Sessions filed on one leg of a multi-phase load - diagnosed, partly fixed.**
Home's kiln (2-phase A+C, flat ~48 s pulses, ~9 s apart) produces ~150
single-leg sessions over ten days alongside ~305-337 proper A+C ones; the
grid meter shows 437 real pulses in its two firings. Classified by which of
`_merge_and_file`'s conditions refused each lone leg against its partner:
**ends apart** is
involved in ~150 of 175 and the sole reason in 88. The legs start at the same
instant (+0.0 s) but one runs on - median 72 s past its partner, up to 10 min
- which is why no merge window up to 40 s helped. Causes, by weight:

1. **The sustain guard swallows the kiln's short OFF-gaps.** The kiln is off
   for one or two readings between pulses; a dip that short is rejected like
   any transient, so consecutive pulses glue into one long session on
   whichever leg rejected the gap. 69 of 71 single-level long legs contain
   real off-gaps in the raw data (23 of one reading, 64 of two). Single-leg
   sessions rose 87 -> 147 when sustain went 0 -> 1.5, the direct cost of the
   day's biggest win.
2. **Each leg had a different interval.** A running mean of recorded gaps
   measures how often a value CHANGES; Home's quiet phase A came out 7.1 s
   against C's 6.0, so one meter judged its two legs by different sustain
   thresholds. Fixed by `INTERVAL_PERCENTILE = 0.5` (all three now 6.0 s) -
   real, but single-leg barely moved, so it was not the driver.
3. **A coincident load on one leg** (11 of 88): the step up included another
   load, so the kiln's stop read as a step DOWN of a still-running load and
   the session ran on with the leftover.
4. Minor: starts apart, a partner already taken by a first-fit group, an
   unrelated load being the nearest partner.

Tried: merge window 8-40 s and interval-based - no effect. Open-edge cap 4-40
- no effect on single-leg. **Matched-stop rule** (a drop the size of an open
edge needs less sustain; removed 2026-09-30) - kiln full-size
337 -> 364-381, single-leg 154 -> 114, but Kozolec's ramping Scala2 hidrofor
140 -> 106 and, at one reading, Home's wandering NASA station 114 -> 65. It
cannot tell a switched load stopping from a ramping one dipping.

Where it stands:

1. **Cross-leg corroboration - built and shipped.** `Detector.process` now
   walks all phases in time order (proven neutral: every bench figure
   identical), so a leg can ask whether a balanced edge on another phase that
   started with it is stopping at the same moment. If so, the stop passes on
   one reading, and the edge the other legs vouched for is the one closed -
   not whichever same-sized edge is newest, which let the Kompresor's stop
   close the hidrofor's session. Counted inside the firings, against the 437
   pulses the grid meter shows there: full-size 353 -> 399, single-leg
   212 -> 158, ladder 23 -> 22. (The old signature-band count read 337 -> 374
   and 154 -> 96; its "96" was mostly two unrelated 3 kW loads, so fewer kiln
   legs are fixed than it suggested.) Kozolec untouched, as a single-phase site must be. Its
   cost - the hidrofor 216 -> 208 held out, Home purity 77.6 -> 75.0 % - is
   EXPLAINED and gone: checked run by run against the pump's own meter, the
   runs that went wrong were levels taken as the median of readings that did
   not agree (a sag, a half-caught switch, the stop), and corroboration only
   reshuffled which runs that hit. `SUSTAIN_AGREE` fixed the cause; the
   hidrofor is at 219 held out. Following the pump's sessions by LABEL had
   been misleading: the energy-matched label lands on anything that overlapped
   a pump run.
2. **Re-measure on 2.4 s data.** Home now polls at 2.4 s, where a 9 s off-gap
   is three or four readings. Expected to help further; will not repair the
   history already recorded, which is why step 1 had to be built.
3. **Split on a coincident drop - built and shipped** (`CORROBORATED_SPLIT`,
   gen 13). Only a partner that has CLOSED may vouch for a split; the
   reading-level test let noisy phases vouch for small loads.
4. Longer term: know which loads RAMP and never ask them for a plateau.

The global matched-stop rule stays off - not for its cost on variable loads,
which is acceptable, but because it does not help the steady ones either
(Kozolec's boiler 499 -> 494, Home's workshop boiler 64 -> 62) and, added to
corroboration, makes the kiln worse (single-leg 80 -> 97): uncorroborated
one-leg stops pull the legs apart again.

Measure each step with `bench.py kiln`: full-size sessions toward the pulse
count (437), single-leg and ladder toward 0 - and purity and concentration at
both sites. After generation 13: full-size 410 of 437, single-leg 112 (41 of
them over 90 s: pulses glued across their off-gaps on one leg, cause 1 above,
which is where the faster polling should tell), ladder 23.

**The pump's sessions run ~4 s short** (60 s runs, timed off its own meter).
The kiln's are right - its pulses are 42.0 s off the grid meter, not the 48 s
this file used to say, and the sessions measure 42.0 - so pairing does not
shorten sessions in general. What remains is the hidrofor's start reading
+7.6 s late, partly the two meters' own clocks. Measure with `bench.py
lengths` before changing pairing.

**Edge congestion has no root cause yet.** A phase accumulates open starts
whose stops are never matched, up to 12 at once. Not caused by the sustain
problem (peak open edges is unchanged when that is fixed).

**A sub-meter's detection now overrides the main meter's - built (gen 14).**
The owner asked for it on 2026-09-22 and it was not built then (see "When the owner
lists several things"): *a detection on a sub-meter should always override
one at a higher level, especially if it is the less noisy one.* As built
(`SUB_OVERRIDE`, `SUB_METER_IDENTITY`): the main meter keeps the TIMING, and a
one-device meter decides which signature a session joins. What it does NOT
yet fix, with production's meters fed in (`bench.py attrib`): Home's NASA
station has 0 of its 100 held-out sessions in a signature placed at its plug,
and 112 of the hidrofor's 361 sit in signatures placed at the main meter -
sessions the house split so differently that the meter's own signature does
not fit them, which the override will not force.

Measured 2026-09-23, before building it (the bench's `HOUSE=residual` and
`HOUSE=<circuit>`, removed 2026-10-01 once this was settled): the sub-meters
are quieter but SLOWER - Home's Shellys report every 8-11 s against the
house's 6 s (2 s since the polling change), Kozolec's boiler Shelly every 52 s.
That decides both halves:
- *Subtracting* them from the house before detecting leaves a phantom pulse
  wherever the two meters see a step at different moments. Home held out:
  the whole house 80.6 % purity; less its sub-meters 64.3 %, with 106 sessions
  still labelled as the hidrofor that had been subtracted (phantoms at its
  switching moments). What is LEFT does gain a little - the workshop boiler,
  under no sub-meter, 34 -> 39 in its main cluster. The owner asked whether putting
  every series on one clock first would help: interpolating the sub-meters
  onto the house's readings gave 64.2 % and 92 phantoms; resampling everything
  to 1 s gave 57.9 % and 409, since the house's own steps become ramps. A
  slower meter never recorded WHEN inside its gap a step happened, and a line
  drawn across the gap only smears it. (Measured with the house pinned to
  the built series: a first run let the replay swap two phases for the attic
  3EM's own channels, and the 22 Sep test ran on a mis-configured house.)
- *Detecting on the circuit* loses what the slower meter cannot see: the kiln
  on the Hiša 3EM gave 236 full-size sessions against 409 on the house.
So the override has to keep the HOUSE meter's timing and take the sub-meter's
identity and power - session by session, matched - rather than hand detection
to the slower meter. Kozolec may be different: its Pro 4PM pushes a relay
switching within a second (reporting power only once a minute in between),
so subtracting THAT meter's steps is untested and could work. Test it
leave-one-out - subtract every meter but the one being scored. Its Shellys'
outbound websocket is already on and connected (checked on the devices,
2026-09-23); nothing on them sets how often power is reported.

**Orphaned starts run for hours.** A start whose stop is taken by another
edge stays open until `MAX_OPEN_S` (24 h) or a size-matching stop turns up.
`SUSTAIN_AGREE` removed one source (194 -> 157 sessions over three hours in
ten days at Home, 14 -> 11 at Kozolec). Expiring by how long a load of that
size is seen to run was built and TESTED (`ORPHAN_MARGIN`, since removed): size
alone cannot tell an orphan from a real long run of a size other loads run
briefly - Home's dryer lost a third of its sessions. A start should be given
up on when the phase shows it is no longer running, not by the clock.

**A fall to the idle floor closes what was open (2026-10-04,
`PhaseState._floor_stop`).** Until then such a fall DROPPED every run still
open, with no session at all - nearly all of the card's "starts never
closed": the grid's detector, SLICE=6, Home 1,212 / 1,183 / 907 runs (16.9 /
15.2 / 12.9 kWh at their start size) hidden / circuits / fed, Kozolec 40 / 12,
home-hisa 399 / 388, home-mansarda 73 / 71, the third site 161 / 169; the meters' own
detectors, fed, Home 649 runs and 81 kWh (the EVBox's tapering charges 41, the
Hiša 3EM 13, Susilna's 20-hour dehumidifier runs 12, Mansarda 11), Kozolec 60
/ 3.4, the third site's go-e 17 / 5.8. Mostly short and small (median 61 W, 42 s at
Home), a few hours long. Now the runs the fall's unpaired part covers close at
their share of it, the rest at their own size, as the conservation stop
closes a run the reading cannot carry; "starts never closed" is 0.0 % at every
site. Card against 9aa31bf, the effect in three paired cards (the plain one
and NOOP=drop:10000:1 and :2 on both sides): Home's capture up in every mode
and replicate (devices hidden 33.9 / 16.7 -> 36.1 / 16.3, circuits 44.0 / 12.9
-> 49.6 / 10.1, fed 67.3 / 7.6 -> 70.9 / 6.6; partition 49.8 / 16.5 -> 51.4 /
16.4, 62.1 / 9.0 -> 65.1 / 7.0, 73.4 / 6.9 -> 77.2 / 6.8), its impurity flat on
average; the third site fed the go-e 83.4 / 4.3 -> 92.8 / 7.7 (+3.4 impurity in all
three, the Rest's 13.6 -> 6.1); Kozolec +0.1 impurity; kiln and mat unchanged;
invariance 0. Closing only the covered runs (298 of Home's 1,212 hidden) moved
Home's hidden card nowhere. The washer-dryer's 03:56 and 05:47 cycles of
24 Sep (hidden) are filed, at 282 W for 548 s and 279 W for 55 s. Still open:
a run its stop went unseen hours before the floor is booked to the floor
(Mansarda's own detector, 09-29 21:14, a 1,439 W run 107 min, 2.6 kWh) - a
guard benched 2026-10-04 (the fall must carry the run, else it ends at the
first declared level under half its size) moved Home's card nowhere or a
little down in three paired cards, and also cut tapers (EV charges); its
stop-sized form (a fall of half its size reached that level) within 0.4
points in two paired cards - left out, patch and numbers in the overnight log
(exp6); the idle floor itself moves where a fall finds nothing
open (Home A's base 1,818 W on 09-28 evening), and a meter's own detector can
seed it wrong: Susilna's plug seeded 301 W with the dehumidifier on, so its
floor stops fire on 10 W wobbles of the 270 W run (its own runs hold 35 % of
its energy).

**A total-only meter that rose by a three-phase event's total owns it (2026-10-30, `Fleet._meter_rose`).**
An event on several phases is placed under a meter when every leg is the meter's own declared step; Home's EVBox,
one total ramping 0 -> 3,168 -> 4,000 W under legs of 1,237 / 1,002 / 1,135 W, never matched, so its charges were
nobody's and `MAX_OPEN_EDGES` evicted them on a +20 W rise (18 of 27 closes). Now a one-device meter whose readings
rose by the event's total over the step's span (plus its latency) owns an event on several phases no declared step
placed. Home fed 146.0 / 10.4 -> 153.3 / 11.7 kWh right / wrong (Polnilnica 31.8 -> 38.8), everything else identical;
on single-phase events too it cost Kozolec's pond EVSE 7.5 kWh, so several phases only. See
`dev/run-lifecycle-results.md`.

**A run its one-device meter owns is booked at what the meter drew
(2026-10-04, `Fleet._meter_wh`).** A session's energy is its levels times
their lengths, and a one-level run is booked at the mean of its start and stop
where they agree, else the smaller: Home's EVBox began a charge at 1,262 W -
its ramp's first plateau - and drew 3.48 kW for 8.5 hours (09-25 18:57), booked
10.7 of the 29.3 kWh it drew. A run a meter holding one device owns
(`_Open.meter`, `holds_one_device`) is now booked (`Session.wh`, per phase,
stored; `energy_wh` and the hourly statistics read it) at the meter's declared
level against just before its rise, in the grid's terms by the meter's gain
(8637651; it was the run's start scaled by that level against the rise).
Declared levels (each `declared` step carries the
level it stepped to), not readings: a spike never became a level (exp2's raw
integral booked an 88 W, 13 s run at 1,040 W). Every meter since 2026-10-30
(one-device meters only until then, "a circuit's change is every load in it"):
the runs open on a meter holding several loads share what it draws, as on a
one-device meter - Susilna's dehumidifier base was booked at its start while
the plug crept 286 -> ~500 W over 22 h. Home fed 137.1 / 9.6 -> 146.0 / 10.4
kWh right / wrong, circuits 104.0 / 11.2 -> 105.8 / 11.7, Kozolec fed 221.7 /
3.2 -> 227.1 / 3.2 (the car charger 24.1 -> 29.4), hidden identical both
sites. Where the run ends does not change (a
taper below its size less the pairing tolerance still ends it, `_ended_by`).
Card against d707840 - only fed moves, hidden and circuits identical; the
same moves in two paired NOOP replicates: Home fed devices 70.9 / 6.6 ->
81.5 / 6.2 (the EVBox 74.3 / 6.9 -> 96.0 / 6.2, the hidrofor 73.8 / 11.6 ->
76.6 / 13.2, the office 58.1 / 12.8 -> 54.4 / 11.5), partition 77.2 / 6.8 ->
82.0 / 6.6; Kozolec fed 95.0 / 3.2 -> 94.8 / 2.7 (its water pump 80.7 -> 96.6 %
captured). The grid's runs of 1 kW or more the EVBox switched on with, fed:
86.2 kWh booked against the 113.8 the meter drew over them -> 113.3. Not
reached: runs no meter owns (hidden, circuits) and meters holding several
(bench.PROD_SINGLE does not declare the third site's go-e; declared, a replay's fed
devices 92.9 / 8.0 -> 98.7 / 9.0). Following a run alone on its phase at the
phase's level above its floor was benched and left out: the grid's floor holds
cycling loads, and Home's hidden Hiša lost right energy as fast as wrong
(73.9 / 19.2 -> 63.9 / 11.3).

**Every run a one-device meter owns at a moment shares what it draws (exp9,
8637651), and a step the meter's readings show is its run's (ebfe46f).**
Two runs a meter owned at once - a charge's start and a later rise of it the
meter's step was all of, or a 10-68 W wobble - were each booked at the
meter's whole level: the EVBox's 09-25 charge 39.6 kWh of owned runs for 29.8
drawn (the fixed scorer, 9b7c69c, counts the second as wrong). The meter's
change since just before the LOWEST of the runs it owns at a moment (open, or
closed in the last day, `Fleet._owned_runs`) is split among them by their
starts' sizes; the lowest, not the oldest, since a wobble opened at 3.5 kW and
left open read a restart from its own base (Kozolec 09-28 15:18, 65 Wh of 3.1
kWh). A one-reading dip is under a meter's sustain: its detector declares
nothing, the grid's faster cadence declares both edges, and the EVBox's 22
dips in that charge each closed a run by size and opened a 2.15 kW run no
meter owned (~14 kWh beside it). `Fleet._meter_read`: a grid step a one-device
meter's readings show - two of them over the step's span and the meter's
latency, the step's size apart in the grid's terms - while a run it owns is
on there before and after it is that run's: a fall no stop, a rise no run.
Fed, against the night's baseline under the fixed scorer: Home devices 61.2 /
9.2 -> 64.1 / 8.6 (the EVBox 65.3 / 8.8 -> 71.8 / 8.9), Kozolec 91.9 / 5.5 ->
91.6 / 1.6 (the EVSE 98.2 / 6.8 -> 97.4 / 1.0); the 09-25 charge booked 51.7
-> 30.5 kWh for 29.8. Left as patches in the overnight log (Exp 9): a
three-phase event whose legs' sum a one-device meter's total rise was all of
owned by it, leg by leg (#43 - the EVBox +1.6 / -0.3 but the hidrofor's 2-leg
starts taken too, its impurity 13.6 -> 27.5 %; a ramp's first plateaus, 09-29
20:24's 8.75 kW of legs against the meter's 10.46, are outside the tolerance),
and exp8's "on until the meter shows it off" on top (neutral at Home now, +0.3
impurity at Kozolec).

**A load inside a meter holding several devices is that meter's (2026-10-03).**
The owner, naming Mansarda's fridge and freezer: "if a same load is detected by
both meters, shouldn't the reading collapse into a single device anyway?" A
parent's run (the grid's, or a meter's others hang under) that a child meter
holding several devices filed a session of - same moment, same size, its own
phase (`_session_pairs`) - is that session's signature's (`Session.owner`,
`Fleet._file_as`): the parent library grows no copy of it. A one-device
meter's word stays identity, as before. Two exceptions, both so a name stays
where it was given: the run's device files into a parent signature the user
named (`Detector.device_signature`), or a name a reset carries looks like the
run (`Detector.awaited`) - Home's Peč za glino and Inkubator sit in Hiša,
Kompresor in the Delavnica, all named on the grid; moving a name is the owner's
call. A name lives on any detector's signature, (meter, id) with the grid
under "" (`Fleet.names`, `energy_by_name`, `active_by_name`, `rename`,
`adopt`, `name_descriptors` / `carry_names` - a reset hands a meter's name
back to that meter's detector only); its energy, hours and running are its
own meter's sessions', its entities per NAME as ever. Naming
(`Fleet.namable`): each meter holding several devices offers its own
signatures under its name, the grid its own under "main"; a signature a
read meter below saw is not offered where it was seen (that meter offers its
own, or is the device), nor a meter's whose twin the grid filed under a name.
Rows show the meter's own channel letters, as the detected-loads sensor's
`meters` attribute always did (Mansarda's c is the grid's A). Measured, ten
days 23 Sep - 2 Oct, card against the same code without it: invariance 0
everywhere; hidden and Kozolec identical; Home fed devices 61.6 / 12.7 ->
61.1 / 13.1 (Blaževa Soba impurity 24.2 -> 18.5, the office 43.4 / 13.4 ->
41.7 / 10.4, the workshop boiler 9.2 -> 6.2; Susilna 12.3 -> 14.8), partition
68.7 / 7.6 either way (Hiša 86.9 / 7.3 -> 86.3 / 5.5, Mansarda 63.4 / 3.8 ->
59.3 / 3.5, Delavnica 64.8 / 6.0 -> 66.4 / 7.2); circuits devices 28.5 / 16.2
-> 28.5 / 15.5, partition 58.4 / 8.7 -> 58.3 / 7.8; home-hisa fed 6.7 / 7.9
-> 10.9 / 5.0. Fed, 3,768 grid runs (96 kWh) became the meters' own, the grid
library 255 -> 235 signatures; the grid's signatures placed at a meter
holding several (Hiša, Mansarda, and the four plugs the bench's ten days
guess so) 78 (45 namable, 139 kWh) -> 47 (17, 41.5 kWh) - Mansarda's 65 W
fragment (206 runs; Home's live #929) folds into the freezer, its 50 W one
into the fridge. Those left are not shown: 69 % of their runs have a session
of the circuit's own within 15 s, 58 % of their energy one of their size -
the same loads, seen worse where the pairing failed. Open, a guess not
traced: a grid run the circuit filed no session of no longer files with the
ones it did (they no longer vote for its device's signature) - likely most
of Mansarda's 4 points of capture and Susilna's 2.5 of impurity. A device
whose runs a meter's signature took taking the rest too would be a second
mechanism; not built.

**A sub-meter's phase labels need not be the grid connection's - fixed
(gen 14).** Home's attic 3EM ("Mansarda") calls the grid's C "b" and its A
"c"; the Hiša 3EM's line up. (Hiša is the house CIRCUIT's 3EM - say "under
the grid connection", not "under the house", for what sits at the top.)
`_same_load` demands the same letters, so the attic saw 627 main sessions live
and was credited with 92. `phase_mapping` now learns each channel's phase from
the single-phase sessions it shares with the main meter - a permutation, so
the kiln stepping on two phases cannot tie - and matching uses it: the attic's
credited sessions rose 214 -> 279 on held-out days. It is pure and
self-contained because Load Juggler needs the same answer to be easier to set
up (2026-09-23).

**A pass is only a pause (2026-10-02).** Production reads the recorder six
hours at a time while it catches up and a minute at a time after, and until
2026-10-02 a pass's end decided what later readings could have decided
otherwise: a change still pending was confirmed there, a start still in its
event window became an event alone, runs waiting for a partner leg were filed
in a batch, the meters below the grid were read a whole pass ahead of it, and
the fleet filed, placed and voted once a pass - so the same history gave
another library at every slicing (the scorecard baseline 500c275, fed: Home
9,790 of 15,813 sessions differed between 6-hour and 1-hour passes, 1,166
between 6-hour passes and live minutes, 14,292 against one call; Kozolec 192 /
25 / 335; the hidrofor's old 219 -> 203 at one-minute slices was this). Now
every meter is read on ONE clock (`Fleet.process` / `_run`): a meter's reading
at its own time, the grid's once the clock is the horizon past it, and every
deadline - a silence confirming a level (`PhaseState.silence_due`), an event
window (`Detector.event_wait`), the held tail, a house session's wait for its
meters (`Fleet._ready_at`), a meter session's vote (`_vote_blocked`) - fires
when its moment comes on that clock, before the next reading or in the next
pass; what is not due when a pass ends is carried, and stored (`pending_rises`,
the timed `unfiled` / `pending_main` / `unvoted` lists). Sessions are filed when
they become decidable, ties by start - one order the data fixes (the owner) - and
device merges run after each filing, never into a signature a run was kept out
of (`Signature.apart`). The horizon is the slowest meter's DECLARING lag against
the grid, learned from the steps the two share where each is the only one of
its kind within `LAG_REACH_S` on both meters (`Fleet._learn_lags`, p95 of the
last 200, believed from 20), at least `EDGE_LAG_REACH_S` with inputs fed, never
past `METER_WAIT_CAP_S` (300 s, the settings page's *Wait for slower meters*);
a meter's own levels are confirmed over three of its repeat intervals or its
learned report lag, whichever is longer - over the lag alone, Home's fed
impurity doubled (14.9 -> 24.7 %: half-caught readings founded levels, the
hidrofor's runs split over two signatures). Only a meter that has shared a
step with the grid sets the horizon (the owner: one that never does has nothing
the grid waits for - Home's Server UPS, a 60 s heartbeat, had held Home at
the 300 s cap at twice its latency); a meter with a step shared but fewer
than 20 sets it at twice its latency until its lag is believed - only the
believed ones setting it left Kozolec's first hours at no horizon and cost
its pond EVSE 99 -> 88 % captured. Ten-day horizons: Kozolec ~60 s (the pond
EVSE's 58 s declaring lag; the boiler reports within 4 s and declares within
36); Home ~190 s, set by the office plug's p95 declaring lag - suspect: a
wandering computer load matched "one of a kind" up to 109 s off (its report
p95), Mansarda's 149 s the same way; bounding a match by the two meters'
latencies is the proposal. Meters with fewer than 20 shared steps in ten days:
Home's Attic AC, Blaževa Soba, Polnilnica, Server UPS, Susilna, Workshop boiler
and charger; Kozolec's bug lamp, car charger, pastir, pond, washing machine and
well pump (19).
Result (card `64da1b1-dirty-20261002T173608Z`, with the four fixes of the
same day - a meter step the other way is netted into a grid step only where
the two spans truly overlap, a meter's stop ends only the run its own rise
started in size too, a one-level run is booked at the mean of start and stop
only where they agree and at the smaller otherwise, and a run a meter's own
step started is that meter's until the meter shows it stopped
(`PhaseState.owned`, `Fleet._meter_on` / `_meter_started` / `_meter_level`):
invariance 0 sessions / 0 kWh at every site, mode and pair of slicings - one
call, SLICE=6, SLICE=1 and LIVE=1 file the same sessions into the same
signatures, so one slicing is enough for a score and a session the
`invariance` command lists is a fault. Scorecard capture / impurity against
500c275 (SLICE=6): Home devices hidden 24.8 / 33.0 -> 22.6 / 26.9, circuits
28.8 / 22.8 -> 30.8 / 15.6, fed 25.5 / 14.9 -> 45.1 / 14.6 (Susilna 0.3 / 23.5
-> 44.9 / 11.3: its 20-hour runs survive the grid's closers now that its plug
owns them; the hidrofor 78.5 / 18.1 -> 72.7 / 17.9, the workshop boiler 85.8 /
12.7 -> 81.8 / 8.3, the office plug 15.2 / 13.6 -> 27.0 / 24.6); Home partition
hidden 50.8 / 13.0 -> 57.0 / 8.8, circuits 57.6 / 9.5 -> 65.7 / 5.7, fed 54.4 /
8.9 -> 69.6 / 5.4 (the scorer's `_started_with` now reads a meter's dip in the
ten seconds before a start, so a 2.15 kW load that drops out for six seconds
and restarts is the Delavnica's, 8.8 kWh); Kozolec devices hidden 68.0 / 9.0 ->
69.9 / 7.0, fed 86.9 / 4.6 -> 96.1 / 3.2 (the pond EVSE 91.9 / 4.3 -> 98.7 / 1.5,
the IR panel 83.0 / 6.6 -> 82.5 / 6.3, the water pump 88.4 / 33.3 -> 83.2 /
18.6; the car charger reads 128.9 % captured - two of its sessions overlap
and both are credited its draw, a scorer quirk); home-hisa hidden 8.7 / 31.7 ->
7.2 / 9.9, fed 2.4 / 31.5 -> 22.3 / 36.7; home-mansarda hidden 24.3 / 15.8 ->
27.9 / 11.2, fed 30.8 / 6.8 -> 32.3 / 6.4. A meter's rise inside a bigger start
takes its part since 2026-10-02 evening (`_split_rise`, `_meter_started`: the
plug's 265 W and a fan's 48 W switching on in one reading - the owner: "a separate
fan in all likelihood"), a leg of a multi-phase event can be a total-only
meter's, and a meter's own settling fall or a reading that dipped under the
run does not end it. Against the scorer-fixed card `0928354-20261002T175951Z`
(a meter's energy credited once across overlapping runs): Home fed devices
42.8 / 15.3 -> 51.5 / 14.0 (Susilna 44.9 / 11.3 -> 57.0 / 6.7, the office plug
23.1 / 27.9 -> 36.2 / 22.4, the hidrofor 65.3 / 20.1 -> 69.9 / 22.9), partition
67.6 / 7.6 -> 70.4 / 9.8; circuits 28.2 / 16.5 -> 29.2 / 17.8; Kozolec fed 93.0 /
5.4 -> 93.8 / 6.3; home-hisa fed 2.5 / 15.5 -> 8.4 / 20.7; home-mansarda fed
32.3 / 6.4 -> 46.8 / 22.5 (the office plug's suspect lags again). Still cut:
Susilna's 09-24 run - its 313 W start stepped down 30 W within a minute, then
multi-closed with the fan.
Replays cost more (Home ~160 s against 85-95 s:
the one-clock loop). A restart is only a pause too - see *A restart is only a
pause* below. The repeat-interval estimator stays: a meter's own transient
rejection needs a multiple of it, and the event, corroboration and crowding
windows and the sample counts read it.

**A restart is only a pause (2026-10-19, INS-13).** The same history read in
passes and stored through JSON and read back after every pass (the bench's
`RESTART=1`, with the store's rounding off, `TRIM=0`, so what is asked is
whether a restart LOSES state; the rounding is its own cost, `TRIM` on) files
the same sessions into the same signatures, at every site and mode, on the
card (`SLICINGS=all`, pairs `6~6R` and `L1~L1R`): 0 sessions differ, Home fed
2 of 29,226 (0.0 kWh). Before: Home circuits 6,345 sessions / 146 kWh, fed
2,853 / 84 kWh, hidden 37 / 0.7; Kozolec fed 5 / 3.0 kWh. What the store had
lost, found by running a held Fleet and one stored and read back after every
pass side by side and diffing their stored dicts and their memory (`LOCKSTEP`,
a throw-away patch of the replay, not kept): the declared steps and edges
beyond the last two hours (the votes of a meter first read after a restart
reach back to its first reading, so nothing is trimmed: `declared` is capped
at 4,000 a phase, `edge_at` trims itself), `step_diffs`, the open run's
`now` / `q` / `short0`, the day's runs, readings and repair mark, the size
densities and their segments, the phase each pair was learned on (its start
cluster may be gone: `_pair_index` rebuilt `?`, which moved a pair's chance of
being accepted), the devices `_merge_devices` still had to judge again (a full
walk after a restart merged what the pass-by-pass one had left apart:
`rejudge`, `rejudge_all`), the grid's voltage beside the steps, and the house's
runs the day keeps being the very ones waiting for a meter's answer (one object
in memory, two copies in the store: `Fleet.from_dict` joins them). The first
pass after a restart also reads its inputs and switches back as far as the
oldest run or session it still has to place (`detection.py`
`_read_inputs`, `_inputs_primed`), and each pass waits for the recorder to
write what it has been given before it reads (`RECORDER_FLUSH_S`, 30 s: a pass
reading rows the recorder had not yet committed was the one fault the card
could not show). `DERIVED` metadata on a field says it is a cache or a hook set
each pass; `test_every_field_is_persisted_or_derived` fails on any other
field the store leaves out, `test_a_restart_leaves_the_stored_state_as_it_was`
compares the whole stored state of a held and a restarted run. Cost: Home's
snapshot is now about 21 MB at the end of the ten days (JSON, default
separators) against about 5 MB before: the day's readings for the repair
(`day_rows` 3.7 MB at the grid, more per meter), the meters' own detectors (6.6 MB), the
meters' readings (`sub_rows`, 3.0 MB), the voltage (1.6 MB) and the day's runs
(1.3 MB). Written at most hourly (`SAVE_MAX_INTERVAL_S`). Open for the owner:
whether that is acceptable, or the day's readings are kept coarser.

*One run, one object, after a restart (2026-12-11, INS-41 restart noise; the owner: "go ahead", then "commit").*
A meter's run is held in several lists at once (its day log, the grid's `pending_sub`, `_unvoted`, `_owned`, the
detector's `held`; the grid's `unfiled` / `_recent_main` and its day log), and the store gave each list its own
copy: a filing then reached one copy and not the others. Traced on Home 10-11 00:30:26 (Mansarda@89, 0.113 kWh):
the restored Mansarda view (`_sync_views`, built from its own saved state) filed its copy into pair 89 while the
grid had linked the root's copy, which never got a pair - a production fault on every restart, not the bench's.
Fixed in `Fleet.from_dict` (every list takes the day log's object; every restored grid run's parent re-linked, not
only the day log's), `_owned` saved (it was DERIVED, so a restart forgot what the grid already owned), and a view
restored in `_sync_views` takes the root's objects for its meter's runs. Invariance on the 10-day bench, HEAD ->
fixed: Home fed 6~6R 28 sessions / 0.17 kWh -> 13 / 0.04, L1~L1R 47 / 0.17 -> 33 / 0.05; Kozolec fed 1 / 0.14 and
Home hidden 39 / 0.11 unchanged: those are the day's recoveries, which the bench read from `recovered_log` (DERIVED,
emptied by its restart; the energy stays booked on the pair) - `dev/tests/insights/replay.py` now carries it, and
`wait_cap_s`, across the bench's restart: both then 0 sessions on 6~6R and L1~L1R. The card (it restores nothing) identical, 0 cells differ. Home fed's last
13 (a few Wh of size, runs before 10-04) not chased. Test: `test_a_run_held_in_several_lists_comes_back_as_one_run`.

**The rolling session list is too short to reason with.** `MAX_RECENT_SESSIONS
= 200` spans about **2.1 hours** at Home and holds 11 of 199 signatures.
`suggest_levels` was fixed by giving each signature its own `runs` memory, but
anything else reading `recent` inherits the same blindness.

**Surge evidence: when-seen is not better than the mean.** Tried keeping a
surge's size WHEN caught (`SURGE_MIN_SEEN`) so rare catches count. It rescues
Home's hidrofor (7 catches at +1828 W on 871 W) but inflates the small
electronic signatures 5-20x - NASA station 0.34 -> 5.22, the 32 W signature
Server UPS and Susilna share 0.36 -> 8.63 - which would reach their
descriptions as "starts at 334 W before settling". A noise guard
(`SURGE_MIN_NOISE`) did nothing: those catches are genuine 270-340 W first
readings, most likely another load switching at the same moment, not noise.
The classifier's final guess changed for no device either way. Not adopted.
What would separate a motor from a coincidence is CONSISTENCY - a motor's
surge ratio repeats, a coincidence's is random. The counters
(`inrush_seen`, `inrush_when_seen`) were never read and went in the
2026-10-01 cleanup; build consistency, not a count, if this comes back.
Physically checked: kiln and both boilers carry no surge under any rule.
Kozolec's hidrofor is a Grundfos Scala2 with a built-in frequency converter,
so it soft-starts and should NOT surge.

**About a third of Home's house readings are phantoms.** Production sums grid
and inverter with `combine()`, which emits at every input's timestamp against
the other input's last value. When both update together - 26,310 of 26,466
sub-second gaps are under 50 ms - the first sum is computed against a stale
partner and corrected within 50 ms. `max_skew_s` (removed 2026-10-01) was
meant to catch this and cannot work on recorder data: Home Assistant only records a CHANGE, so an
inverter at 0 W all night looks hours stale and every night sample is dropped
(the kiln fell from 347 sessions to 119). `COMBINE_SETTLE_S` keeps only the
last reading of each burst instead, which needs no judgement about freshness.

**...and the two are not read at one moment** (exp12, 2026-10-04). Polled
together, the M1 reports part of each change of the inverter's a poll later:
least squares of its moves on the inverter's over ten days, the third site 66 % at
once, 22 % at the next 5 s poll, 8 % the poll before; Home 77-80 % at once,
17-19 % 2 s later. So every cloud shows in the house as a load for a reading,
and a ramp holds a phantom while it lasts: by day where the inverter moved
The third site's house moved 13 W a reading (4.7 where it did not; Home 19-23 against
5-14), and the idle noise learned from those moves sat at 12.5-14.5 W by day
against 10 at night (Home's A 14.5 / 10). Of the house steps declared by day,
the grid meter itself moved less than half of 11 % at the third site (613 of 5,651)
and 3.7 % at Home (1,222 of 32,899), the inverter the rest; at night 8 and 11.
Kept: the detector is handed what the inverters add to each phase of a house
built from them (`detection.array_in_house`, the bench's `|array` series) and
learns neither its idle noise, its relative noise nor its floor from a reading
the array moved under by the noise or more. Card, SLICE=6, capture / impurity,
three paired draws (plain, drop:10000:1, :2), mean move [band]: Home fed
devices +2.2 / -1.8 [2.2 / 1.0], partition +1.1 / -1.6 [0.8 / 0.8], hidden
+1.8 / -0.5 and +1.4 / -0.2 [1.7 / 2.5, 1.0 / 1.9], circuits +1.9 / -0.4 and
+2.0 / +0.7; the third site's charger -2.0 / -0.8 hidden, -2.1 / +0.6 fed [0.9 / 1.9,
0.7 / 1.5] - a trade, the third site's capture lost in every draw, its impurity
inside the band; Kozolec and the circuit sites read no inverter. Tried and dropped (patch
`exp12-dials.patch`): reading the inverter late by its measured share of a
poll (`_read_late`, 0.30 at the third site, 0.22 at Home; the house's moves fall by a
third, the day noise to the night's, but the card moves inside its band); a
house step declared only where the grid meter moved its way (a sun ramp under
a real step looks the same - the third site +3.5 to +4.5 impurity).

### Instrument limits, not bugs

- `sensor.workshop_boiler_power` has a **46 W quantum** and reports about every
  7 minutes. It cannot support the global step floor and contributes no
  signatures.
- Shelly *energy* sensors report in **0.10 kWh steps, ~1/hour**. Harmless
  today - the window matcher integrates the *power* series - but never build
  attribution on those entities.
- Kozolec's hidrofor (Grundfos Scala2) **ramps rather than switches**, running
  104-247 W and reading as one flat level. Its transition samples cluster at a
  fixed ~0.7 of the gap, which is how a ramping load can be told from an
  averaging meter.
- Three Home device meters contribute 0 signatures: `workshop_boiler_energy`,
  `attic_ac_energy`, `shellypmminig3_ecda3bc6b054_energy`.

### Upgrade caveat

`Signature.runs` only fills as sessions are absorbed. After deploying a build
that adds it, an existing library has none, so `suggest_levels` behaves as
before until a `reset_detection` re-runs the backfill.

## Things already ruled out

Don't re-chase these; each cost real time.

- **INS-39, a grid edge judged as soon as what could claim it has spoken, 2026-12-11 (on 84027f2; build kept in `data/held/ins39-option1b.diff`, option 1 in `ins39-option1.diff`; shelved by the owner).** A main (the grid, a meter others hang under) read at once; each edge waits only for the meters and inputs with `EDGE_WAIT_SHARE` of its candidate groups' signatures' runs (`_edge_wait`). What reading at once needs besides: (1) a main's readings past its oldest waiting edge's event window wait until that event formed (`Detector.read_gate`) - without it a delayed event was decided against the grid a minute later (Kozolec's pond EVSE charge closed at 14:15 instead of 15:28 by the 0.5 rule, during the charger's one-minute pause, 10-03); option 1's read lag (the lag of the meters owning an open run) held Home as long as the horizon, Hiša's fridge runs being open nearly always; (2) a main's own silence due skipped while its next reading waits at the gate - stood in for, the charger's ramp became three starts (10-05 16:41); (3) `_meter_ended` asks a meter's falls only up to what it has declared (`_meter_upto`), or a late-declared fall is never asked again; (4) an edge waits the horizon only when NONE of its candidate groups is in a pair (any pairless candidate - 145,688 of 145,802 Home edges - pinned every edge at the horizon); (5) inputs only where the edge's signatures list them. A hold for runs younger than `SHAPE_SETTLED_S`: no change on Kozolec, Home's grid p50 102 s - dropped. Latency, Home fed replay, edge to event p50: grid 70.9 -> 61.9 s (now waiting on the Susilna plug's 51 s declaring lag), Hiša 39.2 -> 25.0, Mansarda 44.4 -> 42.0. Card BY=signature SLICE=6 vs `nogit-ins41-v2`, kWh right / wrong: Home fed devices 124.5 / 9.1 -> 119.4 / 10.2, partition 270.9 / 21.3 -> 256.4 / 21.9; circuits devices 65.1 / 13.4 -> 61.7 / 11.2, partition 203.1 / 23.3 -> 204.9 / 24.2; Mansarda fed 20.2 / 3.3 -> 23.2 / 3.6; Hiša fed 3.7 / 0.7 -> 4.1 / 0.8; Kozolec fed devices 225.7 / 3.4 -> 222.1 / 3.8 (pond EVSE 146.1 -> 142.5; 10-07 10:06's charge closed at 10:34, not traced); third fed partition 487.9 / 11.6 -> 484.4 / 12.0; hidden identical. A loss for ~9 s on the grid, and ~250 more lines, three of its parts only there to undo what reading at once breaks. The cheaper road: shorten what sets the horizon (the Susilna plug's 51 s, Hiša's lag rising to 127 s on 12-08); the Running display already shows a meter's run off its own library (12-01).
- **Hidrofor's tail, A + B, 2026-12-04 (on 678188c; patch not kept).** (A) `device_of`: a start with no partner files under its stop group's strongest partner rise group (same phase, direction, owner, watts within `MIX_JOIN_WIDTHS` widths); (B) `_rekey_devices` after `mix_daily`'s joins, rebuilding the votes - B is (3) `PAIR_FOLD` below again, and lost the same way. Hidrofor trace (Home hidden, 798 pump runs): main signature 461 runs / 10.86 kWh -> 458 / 10.76; on-time tail 196 runs either way, evicted 152 -> 173; distinct signatures 264 -> 214. Card (SLICE=6, kWh right / wrong): Home hidden 54.26 / 5.59 -> 54.84 / 9.86 (Hidrofor 10.09 / 1.98 -> 11.92 / 4.60), circuits 59.79 / 6.97 -> 59.63 / 8.70, fed 119.72 / 9.76 -> 117.87 / 9.86; Kozolec hidden 210.21 / 5.60 -> 206.75 / 8.26 (Well pump 15 % -> 0 capture, Boiler wrong 2.99 -> 5.57); third hidden 301.17 / 13.69 -> 300.70 / 16.81. A never fired on Hidrofor: its fragment starts (groups 5700, 1202, 386, 216, joined into 137) already have a partner (fall group 58), so the lone-start path is not where the tail goes.
- **Hidrofor's tail, `EVICT_FOLD`, 2026-12-04 (on 678188c; patch not kept).** In `_prune`, an evicted pair's runs went into the kept pair of the same phases that closed on its main stop group (after the daily joins, holding >= `JOIN_STOP_MIN_SHARE` of the keeper's stops), most runs first, instead of being dropped. The trace (Home hidden, each pump run matched on start AND end - matching on the start alone took another load's session starting beside the pump and overstated the late tail 2-3x): main signature 485 runs / 11.24 kWh -> 563 / 12.98, evicted 228 -> 142. Card, kWh right / wrong: base Home hidden 54.26 / 5.59, circuits 59.79 / 6.97, fed 119.72 / 9.76, Mansarda hidden 11.13 / 2.17, third hidden 301.17 / 13.69, Kozolec unchanged in every variant. (1) `_loosely_alike` 56.73 / 10.35, 64.92 / 9.96, 120.33 / 10.45, 12.63 / 2.85, 301.88 / 14.55; (2) `Pair.alike` (tight) 57.73 / 10.97, 65.10 / 10.36, 122.59 / 11.26; the same without `_absorb` joining the two signatures (the evicted pair takes the keeper's first) - identical, so the joins were not the cost; Hidrofor itself +1.9-2.0 right for +1.8-2.0 wrong: a shared fall group is not enough, other loads' starts close on the pump's 808 W group too. (3)/(4) plus `partner_evidence(its start group, the stop) > 0`: 54.08 / 5.50 and 54.41 / 5.96 hidden, Hidrofor 10.45 / 2.28 - the gate blocks almost every fold, the fragments' rise groups are too young to have order evidence. No variant a clear win.
- **Hidrofor's late closes, `LATE_LOOKBACK_SPREADS`, 2026-12-04 (on 678188c; patch not kept).** `PhaseState._overdue`, after `_unseen_stop` on every fall: a run open past exp(its pair length's log mean + k spreads) closes at the best held drop since its start, within that limit, of a group above chance its partner and alike its expected stop size (`fall_similarity` >= 0.5). It closed NONE of Hidrofor's runs: the 60 pump runs closed late (start-and-end matching; 40 runs, 6.2 kWh booked against ~1.0 kWh pump energy on the base) have no fall >= 400 W anywhere near the pump's stop - netted out by another load's start in the same reading, so there is nothing held to look back to. Card, kWh right / wrong, base -> k 3 -> k 2: Home hidden 54.26 / 5.59 -> 56.77 / 7.73 -> 54.63 / 11.31 (Susilna, Polnilnica), circuits 59.79 / 6.97 -> 59.96 / 7.07 -> 61.17 / 9.01, fed 119.72 / 9.76 -> 120.74 / 8.75 -> 122.42 / 8.78, Mansarda hidden 11.13 / 2.17 -> 11.16 / 2.13 -> 13.77 / 3.20; Kozolec and the third site identical. Only Home fed better on both counts; no clear win.

- **The reactive angle where an inverter moved across a step, 2026-11-16/17 (b893a5a; shipped: `ANGLE_GRADED` = 1).** A step's reactive change is the load's only where the grid meter carried it; Dom's Deye battery covering the house took part of each step and its reactive with it (the boiler read -28 to +35 degrees by evening). Shipped: every step keeps its angle, trusted 1 - g x |the inverters' move| / the step's size (floored at 0). Card (devices hidden, capture / impurity; kWh of 227.9 at Home) and Dom's replay (eloBLOCK / 65 W pairs): no fix Home 40.4 / 8.6 (92.1), Kozolec 84.7 / 3.3, third 91.2 / 3.7, Dom 20 / 16; graded g = 1 Home 39.9 / 8.7 (90.9), Kozolec and third as before, Dom 13 / 14 (g 0.5 / 2 / 4: Home 39.0 / 8.7, 39.8 / 9.6, 39.4 / 10.4). Ruled out: (1) `ANGLE_STEADY`, no angle wherever the inverters moved past the phase's noise (a47f8fd): Home 37.1 / 12.5 (84.6) - it took the angle from 47 % of Home's >= 200 W steps, where the SolarEdge PV moves but carries ~no reactive - for Dom 7 / 11; only past a share of the step (0.1 / 0.25 / 0.5): Home 37.6 / 11.3, 39.5 / 12.0, 38.7 / 9.8, Dom 11 / 13, 12 / 12, 10 / 15. (2) `ANGLE_WIDTH_FIT`, a group's angle width from its own steps' spread: with g = 1 Home 37.4 / 12.7 (85.2), no gain anywhere. (3) `PAIR_FOLD`, the daily joins re-keying the devices filed under joined groups (6cbf5e0): Kozolec 84.7 / 3.3 -> 83.3 / 4.7 (212.8 -> 209.3 of 251.2 kWh), Home 39.2 / 10.0; Dom eloBLOCK 13 -> 8 but the 65 W load lost its main pair (198 runs, not ~1,100). (4) `ANGLE_SOFT`, the angle as a soft score with the size (z^2 + za^2 <= 2.5 / 2.83 / 3.5^2): Home 39.8 / 10.5, 40.2 / 10.5, 36.5 / 11.6, Dom 15 / 26, 15 / 12, 12 / 16. (5) `GROUP_CEIL`, a 2 / 3 / 5x size ceiling on a group (c39bfeb): Kozolec devices 78.4 / 79.2 / 70.6, the third 74.3 / 87.7 / 79.2. Not buildable: subtracting the inverters' measured reactive - Dom's Deye exposes no reactive, factor or apparent power (entity snapshot 2026-11-16).

- **A bigger pair budget, 2026-11-09 (the owner: bench MAX_PAIRS higher).** Home's grid library keeps more protected pairs than `MAX_PAIRS` (after `fold_named_fragments` ~121 named + 177 established + 100 young), so an unnamed pair lives only its grace and a once-a-day load never reaches a second run. Card on 8961cd6 (home, kozolec, third; `data/scorecard/8961cd6-mp{200,400,600}-*`), right / wrong kWh against 200: 400 - Home hidden devices -1.83 / +0.33, partition -3.18 / +2.71, circuits partition +0.58 / +1.81, fed partition -1.14 / +1.17, third hidden partition -2.11 / +2.21; 600 - Home hidden devices -3.78 / +0.46, partition -9.47 / +4.73, circuits partition -5.23 / +4.25, fed partition -3.35 / +4.11, third hidden partition -2.46 / +2.98; Kozolec identical (its library sits under the cap). Worse the bigger, every Home mode. The planted rare loads (hidden, 3-13 Oct) do not gain either: at 600 the daily 2 kW plant 1.24 kWh right of 7.33 against 3.41 at 200, the 700 W one 2.25 right both but impurity 6.1 -> 27.0 % (its runs land in a 16-run pair that holds other loads'). More pairs to file into dilutes every load. Not shipped.

- **Aligning Home's inverter with the grid meter, 2026-11-09.** Midday founding at Home (~2-3 new pairs a minute) looked like cloud edges seen by the M1 meter (~2.4 s) before the SE17K inverter's reading (~6 s): a phantom step in grid + inverter at each. The "~9 s lag" (median over 168 jumps on 9 Nov) was a measurement artefact of the inverter's cadence. Bench dials, both lost: `INV_LAG` (inverter readings moved earlier) - 9 s gave 2.97-3.15 founded/min at midday against 1.0-1.5 without, every other shift worse too; `INV_INTERP` (inverter interpolated onto the grid's times instead of held) - founded 954 -> 905, but Home hidden devices -3.14 / +0.92 kWh (right / wrong) and circuits partition -7.28 / +2.03. Removed from `dev/tests/insights/bench.py`; the library growth was handled by `YOUNG_CAP` (removed 2026-12-03, see below).
- **A cap on the young pairs (`YOUNG_CAP`), 2026-11-09 - removed 2026-12-03.** Only the 100 most recently seen young pairs kept the `PRUNE_GRACE_S` protection, because live Home held ~900 young pairs under the 6 h grace at midday (~1.9 founded a minute) and every filing walks them. Benched then on the card that let an evicted pair own its load: caps 10-200 all raised Home's right kWh (100: hidden partition +3.25 / -3.48 kWh). Its dial row read: 2026-11-09: Home's library grew well past `MAX_PAIRS` at midday (real one-off runs, all under the 6 h grace); caps 10-200 all raise Home's right kWh and cut its wrong (100: hidden +3.25 / -3.48 kWh), Kozolec and the third site unchanged, kiln identical at 0 / 100 / 20; 100 picked as ~36 min of grace at Home's founding rate. The narrower bench dial `YOUNG_CAP_W` (one-run pairs under a wattage only) was not kept. Rare loads, planted (`energy_bench.py PLANT=2000:1200:86400:a PLANT=700:900:43200:b`, Home 3-13 Oct, 7.33 / 3.85 kWh truth), right kWh / impurity, cap 0 -> 100: hidden 2 kW 3.88 / 11.4 -> 3.41 / 11.7 % (the one loss: -0.47 kWh), 700 W 2.25 / 6.1 both; fed 2 kW 5.10 / 7.7 both, 700 W 2.78 / 14.0 -> 2.78 / 9.1 %; 8-9 Nov at twice the rate, hidden: 2 kW 1.28 / 3.5 both, 700 W 0.83 / 15.1 -> 0.83 / 14.0 % (its top pair 13 -> 10 runs). Either way a once-a-day load's runs found a new pair each and are evicted by `MAX_PAIRS`: at Home named, established and young pairs fill it (live 2026-11-09: 316 named - 280 of them the kitchen fridge's, 238 of one run -, 177 established, 100 young, 0 evictable), so an unnamed pair lives only its grace. (Numbers committed before 2026-11-09 evening read the planted loads' broken scoring - see dev/tests/insights/energy_bench.py's plant credit - and said the cap helped them.) **Removed 2026-12-03** once the card scored evicted pairs as no one's (`GONE=unowned`, dev/tests/insights/AGENTS.md): same 10 days, BY=signature, kWh right / wrong, cap 100 -> none: Home devices hidden 23.5 / 6.5 -> 23.3 / 6.1, circuits 23.9 / 11.6 -> 28.3 / 5.0, fed 71.3 / 6.6 -> 71.6 / 6.9; partition hidden 94.9 / 23.6 -> 102.8 / 27.2, circuits 129.4 / 20.2 -> 138.5 / 16.1, fed 179.6 / 18.2 -> 182.6 / 18.9; Kozolec identical, the third site within 0.1 point. Cost: Home's library peaks 463 -> 884 pairs at midday (517 at the end), CPU per replay +2-3 %. Also benched and not taken: no cap and a pair kept past `YOUNG_COUNT` runs while inside its grace - partition +25-35 kWh right but +7-12 kWh wrong, devices hidden +2.7 / +1.8, the library staying ~850 pairs.

- **Long-running loads and the idle floor, 2026-10-30** (`docs/insights/specs/2026-10-30-floor-net-of-runs.md`). The floor learns only with nothing open, so it is not what loses a long load; the closes are. Kozolec's pond pump (46 W, on 84 %, 14.6 kWh, 0 % caught) shares its ~40 W step group with the unmetered fridges: a fridge's fall closes the pump's run (12 stretches, 7.2 kWh), or the pump starts in the reading a 1-3.5 kW load does and that load's alike fall ends the run "though a rest is carried" (26 starts, 4.5 kWh); the floor then takes the 46 W as idle. Benched against `base1030` (identical to 51427c4), kWh right / wrong: (1) `CARRY_REST` - a close must leave the reading without the run: carried whole, the fall was another load's; carried in part, the rest runs on from the same start. Both halves: Home hidden +4.2 / +3.5, circuits -8.4 / +2.1, fed +4.1 / +0.4, Kozolec hidden -2.4 / +2.3 (water pump 67 -> 14 %). Refuse only: circuits -3.1 / +2.8, fed +6.9 / -0.3, Kozolec +0.9 / +2.0. Split only: Home hidden +3.7 / +1.0, circuits -0.8 / +1.7, fed +3.1 / -0.7, Kozolec +0.3 / +3.5 (car charger -3.2 kWh): 133 splits at Kozolec, most of them 25-90 W left by 1-minute boiler pulses whose grid fall reads 2-5 % under its rise (a ramp, or a floor under the idle reading); measuring the rest from the reading before the run's start and after it settled (80 s) halved them and still lost the car charger's 3.1 kWh. (2) `TIE_OLDEST` - near-tied runs of one group, the oldest ends: circuits -8.6 / +1.5, nothing gained (the pump is the older of the two as often as the younger). (3) `SEEN_CARRY` - second_rise's seen-fall branch only where the reading no longer carries the run: circuits -6.5 / +2.6, fed +2.2 / -0.7, Kozolec +1.7 / +1.9; with split-only: Kozolec +4.1 / +2.3, circuits -2.3 / +2.6, hidden -2.2 / 0. Pond stayed at 0 % in every variant: nothing in size, angle or order tells the pump from a fridge in one group. Patch kept outside the repo (session scratchpad, `carry-rest-experiment.patch`); not shipped.
- **Splitting a multi-phase leg a meter's coincident rise is most of, 2026-10-30.** Home 7 Oct 18:16:06: Hiša's own +689 W start inside the EVBox's +793 W phase C leg took the leg whole (within MATCH_EDGE_REL) and Hiša's stop later ended it. Tried: where the rest is beyond the two meters' error (sqrt(2) noise, METER_CAL_SLACK), the meter's rise a run of its own and the leg the rest, as `_split_rise` does a single-phase start. Card against the co_run commit: Polnilnica fed 80.1 -> 68.9, circuits 61.2 -> 58.5; Home fed 56.1 / 6.0 -> 54.8 / 7.2; Blaž's PC fed +14.2 capture but +9.9 impurity. The EVBox's legs, cut down, stop matching its own meter's session. Not shipped.
- **A meter's fall read as its run's level change on every meter, 2026-10-29.** Fleet._ended_by's level rule (a fall smaller than the run's level, the grid falling about as much, is a level of the run; the meter's rise back up the same run's) on meters holding several devices: Home fed 54.0 / 5.3 -> 51.6 / 7.3 (Susilna 45.2 -> 37.8, the office strip 45.8 -> 33.4); with the rises back up only on one-device meters 52.6 / 7.4 (Blaž's PC 58.5 -> 46.4). A plug's or strip's devices stopping and starting became levels of one run (Susilna's compressor cycles beside its fan). Shipped on one-device meters only (`holds_one_device`); see `dev/run-lifecycle-results.md`.
- **The fall score's weights moved either side of their defaults, 2026-10-30.** `FALL_AGE_LONG_W` 0 / 0.25, `FALL_AGE_SHORT_W` 0.15 / 0.5, `FALL_NOTHING_MIN` 0.1 / 0.3, `FALL_NO_PAIR` 0.5 / 0.85, `FALL_OTHER_PAIR` 0.25 / 0.55, `FALL_PLATEAU_NOISES` 0.7 / 1.5, one at a time against base1030 (pre the 2026-10-30 fixes). Every setting loses Home circuits (104.6 kWh right -> 90.0 to 103.1); the fed gains (`FALL_AGE_LONG_W` 0: 124.7 -> 130.7; plateau 0.7 / 1.5: 129.3 / 130.4) cost circuits as much or more, Kozolec fed never moves. The defaults are a flat optimum within the bench's spread. Re-tested the same night on the three fixes: the fed gains were gone, the circuits losses stayed; `FALL_NO_PAIR` 0.5 alone an even trade (Home wrong -4.6 kWh over the modes, right +1.6, Kozolec hidden -1.2 / +0.5) while 0.6 between it and the default loses circuits 6.1 kWh - the dial's effect at this size is the bench's spread, not a trend; kept at 0.7. See `dev/run-lifecycle-results.md`.
- **Recovering a run another load's fall closed, at a later unmatched fall (`FLOOR_RECOVER`, 2026-10-30).** Susilna hidden: the base run is declared every night and closed within the hour by another load's fall, the floor then takes its 300-500 W. Remembering such a run while the reading stays its size above the floor, and filing it at a later fall that closes nothing: Home hidden 90.9 / 10.1 -> 100.1 / 11.4 kWh right / wrong, none of it Susilna's (24.7 either way), Hidrofor wrong +2.3, Kozolec hidden +0.85 / +1.9. A 0 W reading drops the memory and the recovery fires at early falls. Needs the floor's own history to work; see `dev/run-lifecycle-results.md`.
- **Choosing at an unmatched fall which run stepped down, 2026-10-29 (the owner: "test the options").** A fall that ended nothing and made the 0.5 rule close a run (Kozolec 3 Oct 08:38:51: the pond EVSE 3,570 -> 2,190 W, the boiler closed for it; both readings fit to 25 W) read at once as a step down of: (1) the run whose group most often changes level within its runs, (2) the largest, (3) the one whose stop the fall is least alike - (2) and (3) pick the same run. Cards against 6ba2df5, devices capture / impurity, Kozolec hidden 86.0 / 4.7 (216.0 kWh caught): (1) 83.7 / 5.5, Home flat; (2)/(3) 83.7 / 4.2 (boiler 92.8 -> 83.7), Home fed 53.9 -> 56.5 (+5.9 kWh, Polnilnica +9.9). Traced at Kozolec under (2): ~7 of ~70 step downs right (the EVSE), ~20 wrong - a boiler or IR panel stopping with its fall measured short (the chattering boiler) - and ~35 on unmetered loads. A choice made at the fall is wrong as often as right; the look back (`_step_down`, `LOOKBACK_S`) shipped instead. Also tried the same day: the emptied-run rule (`_score_held`) only for a fall no bigger than the run, for Susilna (43 of 60 of its closes are falls above it): Susilna hidden 28.5 / 10.0 -> 26.4 / 7.7 (25.9 -> 24.0 kWh caught), fed 45.5 -> 44.6, Home fed 53.9 -> 53.0 - those closes are not all wrong (a load that starts in two steps and stops in one would fall above each; not checked against the meter).
- **Filing a run that would found a signature into a look-alike one, and joining fragments in the daily repair, 2026-10-27 (INS-28 2; owner: "any signature, but needs testing").** Live: in `_file`, a run that would found a new signature joins an existing one on the same phases with `FILL_MIN_RUNS` or more runs when its size is within the match tolerance (`FILL_POWER`), its length within `FILL_LEN` (1.6), its factor within the error bars, none of that signature's remembered runs overlaps it in time, and the next candidate is at least `FILL_TIE` (0.5 tolerances) further. Repair: in `_repair`, a signature of under 10 runs joins the family (`_join`, both kept on the load) of the look-alike by the same score. What the missed runs looked like first (Home 15-25 Oct hidden, Hidrofor's plug as truth, 782 runs, 22.22 kWh): 104 missed = 2.36 kWh; only 30 runs / 0.77 kWh have a session of the right size (0.6-1.6x the length, 0.5-1.8x the Wh) - 54 / 1.12 kWh sit in a bigger or longer session (merged with other activity), 9 / 0.22 smaller, 11 / 0.25 none - spread over 63 signatures (58 hold two or fewer); Susilna 12 missed = 1.85 kWh of 71.4, right size 4 / 0.76 kWh. (My 2026-10-26 note that 104 of 116 had a session of about the right size was loose.) Bench Home 15-25 Oct (`CADENCE=listed CHANGE=Hiša CHANGE=Mansarda`, 7 W floor), devices capture / impurity %, hidden / circuits / fed: baseline 32.2/12.1, 35.8/10.9, 40.6/6.8. Live, 30 runs: 31.2/17.0, 35.3/14.6, 40.2/7.7; 10 runs: 31.5/18.0, 35.5/16.2, 39.7/7.5; 30 runs, wide (LEN 3, TIE 0.25): 31.1/17.5, 34.7/15.4, 39.8/7.9; tight (100 runs, POWER 0.5, TIE 1.0): 32.1/14.7, 35.8/12.9, 40.6/7.1. Hidrofor hidden capture / impurity 69.3 / 14.5 -> 69.2 / 27.1 (30 runs), 69.8 / 25.4 (tight): captured 15.4 kWh either way (+0.1 kWh at best), wrong 2.6 -> 5.7 kWh with the 30-run rule; Susilna 59.9 / 8.8 -> 59.4 / 12.1; the office plug 18.6 / 22.6 -> 18.7 / 26.7; the UPS and the workshop boiler lose capture too (14.1 -> 1.3 hidden). The impurity rise says the runs that found no signature of their own include many other loads' runs (not traced run by run): power and length alone are not evidence of the same device. Repair, scored at FAMILY credit (production names whole families; the bench option `CREDIT=family` is scratch only, a signature counts as its family's): family baseline 31.9/11.7, 35.9/12.3, 40.6/9.0; join (30 runs) 31.9/11.8, 35.7/12.3, 40.4/9.2; join tight 31.9/11.8, 35.7/12.1, 40.4/9.2 - inert (almost no pair passes), the pooled partition 43.2/12.2 -> 43.2/12.4. Neither is shipped. A side finding: scored by family, Hidrofor's FED impurity is 20.2 % against 10.4 % per signature (hidden 14.5 either way): the family a name goes to pulls in more than the one signature that owns it; family-level ownership is a risk for names, not only a scoring choice. **Traced and fixed the same day (shipped as the default, no dial): a new signature adopts its start cluster's family only when its run fits a member of it (`_fits`: size within the match tolerance, length within `MATCH_DURATION_FACTOR`), else it founds a family of its own.** Hidrofor's family held 7 signatures: #6 (827 W, 110 s, 768 runs, 16.78 kWh, 90 % Hidrofor's) and six ~1 kW, power-factor-1.0 signatures of 12-335 s (#926 33 runs 1.39 kWh, #2425, #875, #2780, #2771, #3636; 2.2 kWh, almost none Hidrofor's) from five different start clusters; cluster 39 (1096 W) overlaps the pump's surge-high starts (960-1056 W), so the heater's runs, kept out of the pump's signature, founded signatures that took its family. Power factor does not separate them (the pump's `pf_mad` is 0.041 against a 0.0047 difference). Bench Home 15-25 Oct scored by family, devices capture / impurity %, hidden / circuits / fed: family baseline 31.9/11.7, 35.9/12.3, 40.6/9.0 -> 32.0/11.7, 35.9/11.5, 40.7/7.5 (per signature: 32.2/12.1, 35.8/10.9, 40.6/6.8); Hidrofor fed 20.2 -> 12.6 % impure (per signature 10.4); partition fed impurity 8.5 -> 8.0 %, Kozolec and the third site identical. Kozolec's fridges by family (`WORTH=1`, hidden): 4.65 kWh truth, 68.9 / 22.4 % either way, the same four families (#18, #35, #1, #53). Not measured: the effect on names themselves (the bench scores energy). Test: `test_a_run_of_a_shared_start_cluster_joins_the_devices_family_only_when_it_fits_a_member`. Not tried: filing by the run's own step group with more care (a guess, not measured: the cause may sit in how step groups fragment, not in the filing), and the run-level re-filing of merged sessions (54 of Hidrofor's 104 missed runs).
- **An input whose integration is down has no value in force, 2026-10-28 (INS-28; owner: "test this fix", then "build, commit and push B").** `detection.py` dropped Home Assistant's `unavailable` / `unknown` rows from every input's history, so the last value carried on: the Sock Eater's Rinse (27 Oct 13:25) through 19 hours of `unavailable` (until the restart at 09:22 on 28 Oct), and each Inkubator pulse in that time was a run "in Rinse". Live Home after the 1301 build: 267 signatures named Inkubator, 262 of them one-to-few-run signatures born in a rare input value (216 in Rinse, 21 in Wash, 7 in a Le Hottie program), 259 first seen on 27-28 Oct, in bursts through the outage. The bench replay of the same days (Home 22-28 Oct, inputs fed) does NOT reproduce the fragmentation (the Rinse-born runs collapse into one 456-run signature, 414 of 998 pulse sessions in the outage window); why production fragments and the bench does not is not found. **Fixed (default, no dial): the down rows are kept as `INPUT_DOWN` ("unavailable"; `input_rows`, repeats collapsed) and the detector reads them as no value: no context for a run (`_input_context`), no note on the signature (`_file`), no state key on a step (`_classify_step`).** Variant A, `unavailable` as an ordinary value, moved the fragmentation into it (142 singletons born in `appliancestate=unavailable`, 752 of 877 sessions) and is rejected. Variant B (shipped): 0 of 1,001 pulse sessions in an input-born signature, Hiša signatures 141 -> 143, pulse signatures 16 -> 16. Scorecard Home 15-25 Oct with the live input list fed (the baseline is new: earlier cards fed no inputs), capture / impurity, baseline -> B: circuits devices 38.3/11.3 -> 37.7/11.0, circuits partition 50.4/6.9 -> 50.1/7.1, fed devices 42.5/6.5 -> 42.6/6.9, fed partition 52.1/6.3 -> 51.9/6.3, hidden devices 35.0/9.7 -> 34.1/9.8, hidden partition 45.4/8.7 -> 44.9/8.9; the office plug's impurity 5.1 -> 6.0 fed and 10.3 -> 12.1 hidden, the kitchen fridge's 25.1 -> 22.4 circuits; single-slicing cards, no noise band, moves under a point are not results; the window holds one outage only (the vacuum, 39 h). Shipped on the rule that the physically more accurate solution needs no bench win. The replay's `read_states` does the same, and collapses repeats (a fetch chunk's first row repeats the state in force; production's rows are changes). Tests: `test_a_run_while_an_input_is_unavailable_has_no_context`, `test_input_rows_keep_an_outage_as_one_row_and_a_fans_speed_as_its_value`. Switches still drop the rows (a dropout is not an off).
- **Fragments born in an input's value are taken back once on loading, 2026-10-28 (INS-28 6; owner: "go ahead with the manual join").** The fix above stops new fragments, not the stored ones: Home's library held 312 born-in, unjudged signatures of two runs or fewer (275 signatures named Inkubator, 266 of one or two runs). They do not heal: `input_lift` answers None until a fragment has `INPUT_MIN_RUNS` runs (so `_judge_born` waits for ever on a one-run fragment), and `_prune` never evicts a named signature, which the family's name gives them. A generation bump was not an option (a rebuild reads only the recorder's 4 days and would drop the older library). **`Detector.retake_fragments` (`FRAGMENT_MAX_RUNS` 2): each such signature goes into the alike ordinary twin (the born gate aside, as `_judge_born` looks for twins) with the most runs and at least `YOUNG_COUNT` of them, of its own name (an unnamed fragment: any), by `swallow` and `_absorb`. It runs in `Detector.from_dict` for a stored dict that lacks `fragments_retaken` (`to_dict` always writes it), so once per stored library, and never for a fresh one or the bench's restart round-trip.** Run offline on the 28 Oct libraries with the real `from_dict` / `alike` / `swallow` / `_absorb` (diagnostics dumps; no run lost in any, names kept): Home Hiša 453 -> 183 signatures (312 fragments, 270 taken back; Inkubator 275 -> 39; named signatures 298 -> 58 as named fragments join their same-named twins), Mansarda 200 -> 146, Delavnica 381 -> 226, the main library 531 -> 376 (12 named, still 12); Kozolec main 200 -> 183, Inverter 58 -> 56, the rest untouched; Andrej's not run. Not scrubbed: the twins' own input statistics keep the false tie to the washer's Rinse the outage taught them (#392 and #67 read 7.7 and 9.1 times chance with a fragment): it affects only what future Rinse-born fragments may join. Tests: `test_a_library_fragment_born_in_a_value_goes_back_into_its_named_twin`, `test_a_library_stored_before_fragments_were_retaken_is_retaken_once_on_loading`.
- **A stuck born-in fragment is judged in the daily rewrite, 2026-10-28 (INS-28 6; the permanent rule behind `retake_fragments`).** `_judge_born`'s coverage test already says a born-in signature that ran in fewer than `INPUT_MIN_COVERAGE` of the `INPUT_MIN_EPISODES`+ times its value came round is ordinary again, but `if any(lift is None ...): continue` stopped it reaching that test while a twin's lift cannot be measured, which for a fragment under `INPUT_MIN_RUNS` runs is for ever. **`_judge_born(daily=True)`, called from `Fleet._repair` for every detector the daily rewrite covers (the grid's and every meter's, Hiša and Mansarda included), never per filing: such a signature goes into its twin by `retake_fragments`' search (now `_fragment_twin`: born gate aside, at least `YOUNG_COUNT` runs, same name or unnamed fragment, the most runs; `swallow` then `_absorb`), else is made ordinary as the coverage test does (`takes_in` gains the value, `born_in` None).** Signatures whose lifts can be measured go through the same code as after a filing (the daily call can only judge them one filing earlier). Bench, Home 22-28 Oct single replay (fed, the live input list, washes on 25-27 Oct): over five daily passes 48 fragments taken into twins (grid 20, Hiša 13, Mansarda 15) and 3 made ordinary; at the end born-in unjudged 294 -> 282, of them stuck (value round 3+ times, coverage under half) 28 -> 0 (the other 280 have seen their value fewer than 3 times, 2 wait with coverage); signatures 752 -> 738 (the bench names nothing and the meters' libraries sit at `MAX_SIGNATURES`, so `_prune` evicts unnamed fragments in both: the counts cannot show production's named pile-up). Nothing merged that should not: every washer-tied signature (lift >= 3 in a Sock Eater value, >= 300 W) is there with as many runs or more (Hiša's 2.2 kW Wash heater 25 -> 26 runs, lift 4.8 -> 3.4), the kiln (Hiša 5.8 kW A+C, 210 + 13 runs) identical, the iron's ~400 W family (Hiša B, 180 runs) identical, a 3-run Dry fragment taken in. Cost 0.4-1.8 ms per detector per daily pass on 200-315 signatures. Scorecard Home 15-25 Oct with the live input list (baseline `nogit-20261028T111245Z`, band of 4 perturbed cards), capture / impurity: hidden devices 34.1/9.8 and partition 44.9/8.9, circuits 37.7/11.0 and 50.1/7.1, fed 42.6/6.9 and 51.9/6.3 -> 51.9/6.4, all unchanged to 0.1; home-hisa fed Blaževa Soba 46.0/9.1 -> 44.1/10.1 (9.13 kWh truth, -0.17 kWh captured; inside its band 2.1/2.3, its share pair -1.9/+3.1 beyond the share band); Kozolec and the third site identical. Test: `test_a_stuck_fragment_goes_back_in_the_daily_rewrite_once_its_value_came_round_without_it`.
- **Pairing a fall that matches no open run by the cluster's usual length, 2026-10-27.** In `_pair`, after the
  candidate block: an unowned open run whose cluster has a known usual length, aged 0.6-1.5 x that length, within
  `PAIR_CYCLE_TOL` (0.3 / 0.4 / 0.5) of the fall's size, is closed by it when exactly one run qualifies (aimed at
  the incubator's 16-22 s pulses, whose falls close nothing: 1 780 of 40-90 W falls on Hiša). Bench Home 15-25 Oct,
  `CADENCE=listed CHANGE=Hiša CHANGE=Mansarda`, 7 W floor, fresh baseline (a first comparison against a 10 W trace
  was confounded). Capture / impurity %, hidden / circuits / fed, partition: baseline 43.9/12.3, 49.1/8.8,
  51.2/7.8; 0.3 43.1/11.5, 49.2/8.3, 51.2/7.5; 0.4 43.0/11.8, 49.2/8.7, 51.2/7.6; 0.5 42.8/11.6, 49.0/8.9,
  50.8/8.0. Devices hidden 32.2/12.1 -> 32.5/12.0, 32.0/14.1, 32.3/13.0. Hiša trace, runs closed: 18 501 -> 18 498.
  A wash at every tolerance, so not shipped. Why the recovered falls add nothing was not traced.
- **Family-level scoring and naming, 2026-10-27 (INS-27).** (a) The scorecard crediting a load per detector
  FAMILY (every signature of a family takes the family's owner, as production names whole families):
  Home devices all-loads capture 33.4 / 45.0 / 61.0 % hidden / circuits / fed -> 33.5 / 44.5 / 61.0, impurity
  12.1 / 13.7 / 11.8 -> 12.4 / 13.8 / 12.8; Hidrofor fed capture 72.4 -> 72.6 % (0.04 kWh of 22.2) with impurity
  26.8 -> 30.3 %: the uncredited runs are not siblings of the main signature (they sit in other loads' signatures
  and in one-off ones), so the scatter is not bookkeeping. (b) Auto-naming on a family's POOLED facts (runs, hours,
  span, pooled start spacing): on both live libraries no family clears pooled that does not clear alone; across
  look-alike signatures ignoring families Home's 66 W / 11 min / 48 min cluster (11 signatures, 329 runs) fails
  only irregularity (0.66 against 0.6) and evidence (0.50 against 0.7), and Kozolec's fridge clusters hold ~25
  runs where hundreds are expected (the runs are not filed at all), so pooling cannot name them. Neither was
  built into the product. (c) Settings re-check with truth clipped to the main series (kWh captured hidden /
  circuits / fed; Home devices of 255 kWh: 76.8 / 93.9 / 103.6): sustain 3.0 for change-driven meters, 2.5 for
  polled, interval percentile 0.07 and 0.15 all move less than the baseline's own spread, with losses of 4-14 kWh
  at Kozolec's and Andrej's partitions for 2.5 and 0.07: 3 / 2 / p10 stays.

- **Steps and claims, 2026-10-23.** (a) The inputs' states joined into ONE key per step: no exact
  combination of five states repeats, 43 rises of 1.9 kW sat in Mansarda's plain group - judge each input
  on its own. (b) `MATCH_DURATION_FACTOR` 6 and 12: identical to 3 on the dishwasher scorer; duration does
  not fragment these loads. (c) Falls placed at several-device meters ONLY, to spare the plugs: declined - the
  plugs' swing is one EVBox charge and a few Hidrofor runs, noise, and the asymmetry had no physical
  reason. (d) The placed claim pairing on time while consuming the
  meter's session: a short grid piece took the EVBox's whole charge (83.9 -> 74.6) - keep the session for
  the later pieces instead. (e) The bench scorer itself was wrong three times (other meters' sessions on
  the same grid phase, merged signature ids counted apart, grid phase C counted as Mansarda C = grid A):
  check a scorer's phase, owner and merge resolution before trusting its numbers. (f) A LIFT floor on the
  state keying (`n >= INPUT_MIN_LIFT x expected` in `_keyed_above_chance`), to stop Hiša's all-day 60 W
  incubator being keyed "Sock Eater Running": the keys go, but so does the Sock Eater's one clean signature
  (10 runs at purity 1.0 -> a mixed one at 0.5), and the incubator stays in 16-19 pieces because the other
  half of its fragmentation is `INPUT_SPLIT`'s born-in signatures - fixed instead by the twin takeback in
  `_judge_born` (`dev/steps-and-claims-results.md`). Swept after the takeback (same evening): lift 1.5 and
  2 keep the Sock Eater's signature but make Hiša WORSE, 11 -> 15 / 14 signatures (the "Spin" key becomes
  a "Running" key, and more born-in pieces survive) - the state key's significance test stays as it is.

- **INS-9 (3) `SAME_SPAN`, a step's windows ending at its comparison's other meters' steps** (benched 2026-10-20, fixed and re-benched 2026-10-21; dial, `Step.lat` and the peers plumbing removed 2026-10-22 on the owner's yes). Once slicing-invariant (each step's own latency, `Step.lat`) it still costs conservation alone (grid>Hidrofor 44.2 -> 39.2 %, Hiša>Blaževa Soba 17.4 -> 13.3, Mansarda>office 41.2 -> 38.9, Kozolec IR panel 73.1 -> 69.2) and adds nothing to `FOLD_SLOW` (Hidrofor 48.0 -> 50.8, but Blaževa Soba 18.0 -> 14.1, office 41.2 -> 38.7, IR panel 73.1 -> 69.2, third site's charger 73.3 -> 70.9). Why: the grid declares the pump's start decay as its own small step a few seconds on, so the grid's window is a few seconds long; a 10 s plug cut to the same span reads its surge reading. The same span is only the same measure where both meters can read a level inside it. Shifted by the median report lag instead of the latency, grid>Hidrofor 23.0 %. Not tried: a same-span bound that waits for the slower meter's next reading.
- **INS-9 (1), the Fleet gain dials `GAIN_FALLS` / `MEDIAN` / `UNGATED` (benched 2026-10-20/21, results at the INS-9 rows above; closed 2026-12-14 by the owner).** Learning a meter pair's gain from falls too, as a median, ungated, left the energy card where it was and never reached the edge card; FOLD_SLOW, the part that won, shipped 2026-10-22. Parked since; the detector has moved on (run-lifecycle filing, INS-36/40/41), so re-bench from scratch rather than revive the dials.

- **INS-8 (b1) `LEFTOVER_PREFER_STARTED` and (b2) `LEFTOVER_NEEDS_RISE`** (benched 2026-10-19, dropped by the
  owner the same day; the dials, the `_leftover` plumbing and the `meter_rose` hook are removed). b1: a split
  leftover never joins the start group of a meter whose own run started in the same event; b2: it joins by
  likelihood only when that meter itself stepped over its span. No clear gain anywhere: Home fed capture +0.5
  at best, Kozolec, the third site and the pump bench unchanged, Home circuits / fed impurity moved 1-2 points
  both ways. The case they targeted (Home 27 Sep 13:01, an 858 W split leftover joining the pump meter's start
  group and staying open 31 min) no longer reproduces at the current code in any variant. The idea is not
  dead (the tested implementation did not help); a similar case turning up is the reason to revisit.
- **Per weekday-and-hour slot centring of the temperature features** (INS-15, 2026-10-19; the
  plan's choice, with the leave-one-out residual; bench dial `SLOT_CENTRE=1`). Centring each
  slot on its own twelve weeks of weather adds a dozen-sample mean of noise to every slot. At
  `ALPHA` 0.0005, signals off, Home W2 `site` hour-ahead 1226.0 -> 1228.7 W (worse, 0.2 %;
  day-ahead 1207.4 -> 1197.2 and noon-tomorrow 12.889 -> 12.715 better); at 0.005, 1226.0 -> 1255.1 and
  Home W1 1241.0 -> 1243.4. Centring on the hour of day alone (what shipped) holds on every window. A global
  centre with the leave-one-out residual (`SLOT_CENTRE=3`) equals the gate alone on the whole house but
  never lets a young series engage (bee room heater: no engagement, against 7.6 days with the hour-of-day centre).
- **`ALPHA` 0.005 and 0.05** (temperature, see the dials table): the whole house's own weak response engages at
  t about 3 and costs 1-2 % hour-ahead at Home. And the test is not sharper than its nominal
  level in young windows: at G = 4 to 14 day blocks with a smooth temperature drift and AR(1) 0.7 day offsets,
  150 simulated series falsely engaged 0.7 % (4 and 5 days), 2.0 % (7), 2.7 % (14), 0 % (28, 56) at 0.0005 - above
  the nominal 0.05 %, because few clusters make CR1 sloppy (at 0.005 and iid days: 4-9 %). A delete-one-day
  jackknife variance joining the maximum (`covariates.JACKKNIFE`, simulated only) took 5.6 -> 4.2 % at G = 5: not enough to carry.
- **All-phase events read off the raw house readings** (2026-09-30, the owner's window
  rule: each phase's level from the K readings nearest the step on each side,
  the window reaching at most 30 s and cut at the previous / next trigger on any
  phase, components under the phase's noise zero). Against 5,100 meter-labelled
  events at Home the vectors score V 0.257 / 0.320 / 0.375 for K 1 / 2 / 3, the
  detector's own per-phase groups 0.47 on the same events; 45 % of events come
  out multi-phase, the single-phase hidrofor among them ('ab' 384, 'abc' 265 of
  2,689). The house reading is the grid meter and the inverter combined, so PV
  swings and combination transients move all three phases together, and a
  level difference between two windows cannot tell that from a load. Joining
  per-phase DETECTED steps by time (V 0.466, device-in-top 0.387 vs 0.489 /
  0.322 per phase) is the viable form of a multi-phase event; scripts
  `vector_events_c.py` (raw windows) and `vector_events.py` (joined steps).
  The owner's objection (2026-09-30): the first comparison changed two things at
  once - the detector's steps carry a sustain check, the raw vectors did not.
  Re-run with each component required to hold across the next K readings
  (SUSTAIN=1): V 0.325 (K 2) and 0.374 (K 3) against 0.320 / 0.375 without,
  the detector's groups 0.477 / 0.479 on the same events. The sustain check
  is not the difference. The owner's second objection: "multi-phase" counted any
  component over its phase's own noise floor, so a 40 W wobble on B beside a
  900 W start on A made an 'ab' event. With a component counted only above a
  share of the event's biggest one (REL): K 3, sustain, 0.2 -> V 0.403,
  device-in-top 0.326; 0.35 -> V 0.409 / 0.337 (per-phase groups 0.479 /
  0.394); multi-phase events 31 % -> 28 %, the kiln 'ac' on 88 % of its
  events. What remains of the gap is the trigger's own component: ~15 % of the
  hidrofor's events come out as 'c' or 'b' because its A start, a motor with
  an inrush, fails the hold test while a coincident change elsewhere passes.
  Measuring components off raw windows is the weak part, not the vector;
  vectors built from the detector's own steps joined by time scored about
  even (V 0.466 / device-in-top 0.387 vs 0.489 / 0.322). The labelled set has
  one multi-phase device (the kiln), so it cannot show the vectors' upside.
  The baseline still differs in being the ONLINE grouping (fading histogram,
  input keys); the single-phase patterns are the same cut.
  The fair form, on the ten days (`vector_events.py edges_ten.json`): the
  detector's own per-phase steps joined into one event when they come within
  3 s and the smaller is at least BALANCE of the larger, clustered per
  pattern on the total size. BALANCE 0.2 / 0.5 / 0.9: V 0.451 / 0.456 /
  0.448, purity 0.878 / 0.875 / 0.865, device-in-top 0.369 / 0.373 / 0.370;
  the per-phase groups on the SAME events 0.460 / 0.867 / 0.373. Even. The
  kiln comes out 'ac' on 660 of 664 events without any device link, which is
  the structural gain; the labelled set cannot score it. BALANCE hardly
  matters, as the owner said (a real multi-phase load shows on its other phases at
  well over 20 %).
- **Capping an edge cluster's width** at what the meter resolves (8 units of the
  size scale, a noise either side at small steps, ~8 % at large; segments cut
  at their thinnest interior points), meant to break the catch-all groups
  (Home's phase C group #21: 10-700 W, 2,881 steps). Widths 6 / 8 / 12: Home
  purity 72.1 / 81.4 / 78.9 (86.2 without), wconc 67-74 (86.0), the mat's hours
  outside heating 140 h (2.4 h), pump clean 1048-1064 (1157), Kozolec wconc
  98.9 -> 89.6 (the variable-speed hidrofor over 18 signatures). Narrower
  segments leave too few thermostat-keyed steps per segment to clear the chance
  test, so the mat loses its keyed cluster and lands in the blob; and a
  variable load IS a continuum. The blob is not the cluster's width: it is one
  device chained from many rise clusters (see the energy bench).
- **Devices without chaining** (2026-09-30): two rise clusters one device only
  when their links are at least half of BOTH clusters' steps, instead of "more
  often than chance". It does what it says - the chance test had chained 32
  clusters (194-598 W, all three phases, 11,228 runs) and 46 more (730-2,192 W)
  into two devices at Home; the share rule left single-cluster devices plus
  the kiln's two legs (0.2, 0.3 and 0.5 alike). And the bench got worse:
  Home 86.2 / 86.0 -> 79.8 / 59.7 %, the mat 53.8 h caught 57 % -> 32.1 h
  caught 34 %, pump clean 1157 -> 1084, the hidrofor's signature 66 % -> 47 %
  pump by energy; Kozolec unchanged. The blob those chains make is where the
  coincidental and mis-paired runs collect, and while it holds them the named
  loads stay clean; dissolve it and they land in the load whose start size
  they share. Fix the runs (pairing), not the device rule. `dbg_devices.py`.
  Re-run on the ten days with runs filed on their own phases (0.3 and 0.5
  identical): Home purity 75.5 -> 81.5, wconc 58.6 -> 57.0, pump 443 -> 446
  clean, kiln 441 / 65 -> 450 / 61, mat unchanged, Kozolec unchanged; the
  pump's energy still 1 % caught, its runs in a 957-run signature that is
  44 % pump. The gain in purity is real, but the rule breaks exactly the
  case it was meant to protect: the compressor's A leg shares the pump's
  cluster, its co-start share is diluted to 24 %, and the compressor loses
  its legs. Not adopted; the event unit (Known shortfalls) is the fix.
- **The kiln-leg ideas** (branch `kiln-legs`, 2026-09-30, redone on the
  density / device base): LEARNED_SETTLE (a run settles by what its pairs
  learned it drops, pairs learning against the start step) and
  LEGS_STOP_TOGETHER (a smaller drop while the partner legs stopped whole
  closes the leg; 1 opens a run for the rest, 2 does not). Against 86.2 / 86.0,
  mat 53.8 h / 2.4 h outside heating / caught 57 %, kiln 861 / 176, pump 1157:
  settle alone 80.8 / 74.3, mat 201.7 / 127.3 h, kiln 863 / 156, pump 1103;
  legs 1 alone 70.6 / 71.3, mat 230.7 / 143.5 h, kiln 866 / 167; both (1, 1)
  75.0 / 63.7, mat 32.0 / 1.2 h caught 34 %, kiln 864 / 138, pump 1093;
  (0, 2) 73.8 / 66.0, mat 32.4 / 1.2 h, kiln 874 / 151; (1, 2) 82.0 / 70.7,
  mat 218.5 / 134.2 h, kiln 863 / 142. Thirty-odd single-leg pulses of 709
  against 4-15 points of purity and 60-70 clean pump runs: dropped, branch
  deleted.
- **A size scale that follows the phase's noise** (2026-09-30): the edge
  histogram's unit (a quarter of the phase's noise) is frozen at the phase's
  first step - at Home a quiet moment, 10 / 20 / 24 W on A / B / C, while the
  phases run at 80 / 43 / 121 W of noise by the end and C at 120-176 W all day
  (`dbg_unit.py`). Re-binning the histogram onto the current noise whenever it
  moved 1.5x from the unit: Kozolec's energy precision 72.5 -> 80.9 % (the pond
  EVSE's signature 66 -> 85 % its own; its noise settled from 28 to 10 W), score
  and fridges unchanged; Home 86.2 / 86.0 -> 70.3 / 69.4 %, the mat 53.8 h caught
  57 % -> 33.0 h caught 35 %, pump 1157 -> 1077. Home's noise swings tenfold
  between night and day, so the scale re-set several times a day and no segment
  held. The idea has something at Kozolec; if it comes back it is as a unit that
  settles slowly (a long-run noise, or one that only ever moves once the phase
  has been measured for days), never one that rides the daily swing. Shipped 2026-10-04 as a unit that only ever moves DOWN (see `EDGE_NOISE_SHARE`).
- **Filing a run only once its start cluster has recurred** (FILE_MIN_STEPS 8,
  on the all-phase events, ten days, 2026-09-30): Kozolec wconc 93.3 -> 99.8 %
  (the hidrofor 98 % in 3 signatures for 60 % in 10) but Home purity 82.5 ->
  80.4, wconc 59.7 -> 54.8, the hidrofor 74 -> 68 %, and a quarter of Home's
  detected energy left unfiled; signatures made 1,835 -> 973. Home is the
  harder site, so not adopted. The churn it aimed at stands as a shortfall.
- **Apparent power (V x I) as a fingerprint.** The step in |S| depends on the
  baseline's reactive and active power - a 1 kW load at PF 0.9 moves |S| by
  0.80-1.09 kVA depending on what else runs - and an inductive load can cancel
  a capacitive baseline and read resistive. Only the SIGNED reactive step dQ is
  the load's own (vars add; magnitudes do not), and given dP and dQ, S and PF
  follow, so a separate apparent-power feature adds nothing. Where the var is
  signed (Home's m1 from 2026-09-30) the coordinate to cluster on is dQ itself
  with the var resolution as its error bar, not the ratio PF (a flat 0.15 PF
  tolerance lumps 2 kW at 0.98 and 0.99, 120 var apart). Where it is V x I
  there is no usable reactive feature. Benched: ignoring reactive power
  entirely (`NOQ=1`) changes nothing at either site - no filing decision reads
  PF any more (`Signature.matches` was dead and is gone; `alike` serves only
  the orphan names), so the V x I factor is description only.

- **Home's kiln ladder** (one flat 2-phase load appearing as ~16 signatures at
  descending powers) is *not*: PV/template skew (it fires at night, 0-5 %
  daylight), meter averaging (no meter at either site averages - the Kozolec
  boiler has 36 clean switches and zero intermediate samples), partial
  transition samples (6 % of rises), or element heating decay (107 aligned
  pulses are flat to 1 %: 100.0 / 100.2 / 100.2 / 99.8 / 98.7 %). It *is* at
  least partly the inoperative `SUSTAIN_SECONDS` guard plus edge mis-pairing.
- **Home's kiln is wired phase to phase, A-C** (measured 2026-09-30 off the
  Hiša 3EM's per-phase real and apparent power at 256 pulses: the real step is
  0.868 of the apparent step on A, quartiles 0.867-0.870, and 0.871 on C; 99 %
  and 95 % of pulses within 0.04 of sqrt(3)/2, none near 1.0). One resistive
  element between two phases draws one current 30 degrees off each phase
  voltage, so each phase reads PF 0.866 with reactive parts of opposite sign;
  two elements to neutral would read 1.0 on both. The owner expected phase to
  neutral; the house meter's V x I gave 0.92, blurred by the baseline. So the
  kiln is always a two-phase load with equal currents on A and C, its per-phase
  power factor 0.87 is geometry, not the element, and with the signed var its
  dQ on A and C will have opposite signs. Script: `kiln_wiring.py` (session
  scratch), the `shellys-pf` export group.
- **`_pair` must stay most-recent-first.** Best-size-fit was tried and is worse
  at both sites.
- **Pairing on the edge library, tried 2026-09-29 and parked** (patch kept locally
  in `data/patches/2026-09-29-edge-pairing-experiments.patch`). All on Home 18-27
  Sep with the thermostat, `HOUSE=prod` - measure the mat that way; the replay's
  default house reading gives other hours (the 30 % gate's 91.1 -> 87.9 h was on
  it). Shipped baseline: purity 73.7, wconc 48.6, mat 106.4-110.5 h counted once
  against 89.9 h of heating.
  - *A device MOVES WITH an input* (it changed at >= 0.2 of its starts or stops):
    its runs need that change at an edge. Neutral alone (mat 106.6 h): most of
    the excess is real mat runs missing their stop, not look-alikes.
  - *Expected edges* from the input's changes, steering pairing (a drop as big or
    bigger closes the device's run at its size; a rise opens it and a second
    run for the rest; an unseen stop closes it once the window passes): purity
    74.0-74.7, wconc 50.1-51.8 - but the mat swung 98.7-140 h between near-
    identical variants. Tried with it and worse: a smaller drop read as the
    device stopping while something started (made up ~535 W runs); protecting
    the device's run while its input is on (mat 119 h, runs overlapping 45 h);
    keeping movers and non-movers from merging (mat 133 h); a run check (>= 30/
    50/70 % of the run inside the on-periods: 98.7 / 110.5 / 109.1 h - noise).
  - *Held drops* in place of the stepped-down guess (a drop fitting no run is
    held; held drops completing a run close it together): purity 72.3-74.2 but
    the mat 140.5 h (joint) or 80 h of overlapping runs (held only), the pump
    1118 -> 1088 clean, the fridges 230 -> 211 caught. The stepped-down guess is
    what erodes runs (the mat's +614 W lost -191 W to a stranger and stayed open
    15.8 h) AND what follows real drift (fridge, pump); removing it needs each
    pair's learned stop-to-start size first.
  Why they swing: a few runs the meter never closed - hours long - decide the
  mat, and they land wherever size-matching and merge chains put them (the 15.8 h
  run went into a 437 W signature, merged into 465 W, then into 443 W). The fix
  is pairing on learned edge pairs and devices with levels (stages B and C),
  not more rules on this one.
- **`_unseen_stop` waiting for the shortfall to hold across N settled levels**
  (The owner: "a couple impossible readings before we decide", 2026-09-29), checked
  at rises as well as drops. The closes that fall within 30 s of a >1 kW solar
  swing did not fall (23-30 % of sunny closes at N 1-3, against 13 % of sunny
  moments): the shortfall there persists, so it is not a one-reading blip. The
  mat was erratic - 100.6 / 146.2 / 85.4 h against the shipped 91.1 (thermostat
  89.9) - and Home purity 71.0 / 73.2 / 73.4 against 73.7. The shipped check
  closes at the first settled level after a drop.
- **Filing a run only into a signature it does not overlap, as first built**
  ("one device never runs twice at once", 2026-09-29) made Home's floor mat
  worse against its thermostat (89.9 h heating, 18-27.09): 114.0 -> 127.9 h
  counted once, though it held MORE runs that start with the thermostat (1579
  vs 1540). The idea is sound; the sessions it judged were not. In a busy
  stretch a mat start is paired with the wrong stop, so two real mat runs
  overlap and the guard refused the second, and a stop lost in another load's
  step left runs open for 9-16 h that then landed in the mat. Re-test it once
  sessions close properly (`_unseen_stop`). Home purity +0.2, wconc -0.4,
  Kozolec even. Its energy side did ship: `_spread` counts overlapping time
  once.
  Re-tested on top of `_unseen_stop`, at filing AND at merging (`alike`
  refusing two signatures whose runs overlap), 2026-09-29: Home purity 73.7 ->
  74.5 but wconc 48.6 -> 45.1 (the hidrofor over 59 signatures, not 35),
  Kozolec's fridge purity 86 -> 77 %, the mat 91.1 -> 94.0 h. Mis-paired runs
  of one device overlap each other too, so the guard splits real devices. It
  needs sessions that are right in the first place, not as a fix for wrong ones.
- **Imbalance alone does not mean two loads glued together.** A machine with a
  3-phase motor and single-phase parts is legitimately unbalanced. Rank the
  evidence: co-occurrence reliability first, size second, imbalance last. Real
  multi-phase loads here are large *and* balanced (2980/2935, 839/853/837);
  the small unbalanced ones (51/65 W) are coincidences.
- **2-phase loads are normal.** The kiln is A+C. Never assume multi-phase means
  three.
- **A varying load looks like an averaging meter** to a naive test. Require
  stable levels either side of a switch before calling a sample "blended", or
  a computer's power trace masquerades as instrument behaviour.
- **Dials that were off, removed with their code (2026-09-30)** - each was
  benched and lost or tied; kept only as these lines:
  `MATCHED_STOP_SAMPLES` (a drop the size of an open edge on fewer readings:
  kiln single-leg 154 -> 114 but Kozolec's ramping Scala2 140 -> 106);
  `SWITCH_IDENTITY` (a switch's runs join its usual signature: 71.9 vs 71.7 %
  purity - the credit alone places the mat); `MATCH_DURATION_SCORE` (duration
  scores between two fits: fridge purity +1, Kozolec 39 -> 45 signatures);
  `SUB_IDENTITY_CIRCUITS` (circuit meters deciding identity: worse at Home);
  `SUB_POWER` (the quieter sub-meter's power: NASA 26 -> 22). And run length in
  grouping at all - `keeps_time`, `duration_factor`, `LOOSE_DURATION_FACTOR`,
  `DURATION_IDENTITY_*`, the pairs' overdue close (`PAIR_OVERDUE`) and the
  newest-bigger-load step-down guess (`STEP_DOWN_GUESS`): the owner, 2026-09-29, run
  length and frequency raise confidence, they do not group. Without them Home
  76.0 / 56.2 % against 75.9 / 53.7 with, 147 signatures against 197.
- **Fixed dials and their dead branches, removed 2026-10-01** (pure deletion:
  every bench identical before and after): `EDGE_BY_METER` "soft" and off,
  and placing every step rather than starts only (`EDGE_WHERE_RISES_ONLY`) -
  see the experiments table; `EDGE_DEVICE_SPANS` (a device spanning a plain
  and a placed cluster: Home 69.9 / 38.6, Kozolec F0.5 80.7 %); `TOO_BIG`
  "shrink" and off; the running-mean interval under `INTERVAL_PERCENTILE`;
  the switches on `SAG_CLOSE`, `NOISE_FROM_MOVES`, `SPLIT_BY_METERS`.
- **Device-level pairing rules on the edge library, removed 2026-09-30**:
  learned part-way drops as immediate step-downs (never fired at Home once the
  rise and drop had to be one learned device; 3 joint stops instead of a device
  cost the kiln 8 full-size pulses), joint stops and multi-run closes limited
  to one device's runs (kiln full-size 863 -> 851, single-leg 180 -> 199 for
  +0.2 purity), and signatures kept apart by their starts' input keys (no
  effect: 76.7 vs 76.8 %, mat 108.1 vs 107.4 h). A first "apart" rule - never
  merge a signature with one the switch gate kept its runs out of - split the
  mat three ways (#20 58.6 h of 89.9 h heating, the rest in #312 and #38).
- **Ablation of every rule that was on, 2026-09-30** (Home 18-27 Sep with its
  thermostat, `bench.py home`; Kozolec `score` and `fridge`). Base: Home 76.1 /
  55.4 % (170 signatures), mat 93.9 h counted once of 89.9 h heating, 25.8 h of
  it not heating (73 % precision), kiln 864 full / 175 single-leg, pump 1117,
  Kozolec 98.3 / 94.1, fridges 167 at the right length. Removed as neutral:
  `START_SHAPE_SPLIT` and its shape machinery (Kozolec's two fridges kept apart
  by their starts: everything within noise, and one right combined fridge is
  what the owner wants), `PAIR_HOME` (identical: a device's home decides first),
  `ORPHAN_MARGIN` (was off). Kept, each clearly needed off it: the three
  cross-leg corroboration rules (kiln 864 -> 787 without the stop one),
  `SAG_CLOSE` (fridges 167 -> 92), `SAME_CLUSTER_ENDS` and `INPUT_ENDS` (mat
  OVER 25.8 -> 39.1 / 47.8 h), `_unseen_stop` (38.8 h), `DEVICE_HOME` (38.9 h),
  learned pairing (38.1 h, pump -11), the switch gate (33.8 h), input keys on
  edges (60.2 h), `SUB_OVERRIDE` / `SUB_METER_IDENTITY` (Kozolec wconc 94.1 ->
  87), `SUSTAIN_AGREE`, `STEP_AT_HALFWAY`, `PHASE_BALANCE_MIN`, the blip drop.
  Held drops and joint stops (`HELD_DROPS`) bench BETTER off (Home 77.3 / 57.5)
  but the bench has no stepped load: a washer's 2 kW -> 400 W is then one
  1.2 kW level, 29 % over its energy. Re-measured on ten days (2026-10-01,
  against 7b21e9e): off trades precision for recall, so kept. Home with the
  thermostat 77.1 / 47.8 -> 75.4 / 48.2 % (the server UPS's runs in NASA's
  signatures 81 -> 158, the pump's 61 -> 81), Home's energy P/R 78.4 / 27.1 ->
  68.8 / 37.7 % (NASA's and Susilna's loose signatures crossing half; the
  workshop boiler 92 -> 87 % precise), fridges at the right length 65 -> 62;
  Kozolec's energy recall 81.7 -> 95.1 % - the pond EVSE 76 -> 96 %, and that
  is the joint stops: dropping only the held drops' lift of the followed size
  leaves it at 76 and costs the workshop boiler 92 -> 80 %. Joint stops fire
  1,224 times in Home's ten days (205 of them closing a run a device meter
  accounts for), 33 at Kozolec. Mixed, kept: `SETTLE_SHARE` (off: kiln
  single-leg 175 -> 147, but pump -20 and the mat +7 h), `HOLD_MIN_INTERVAL_S`
  (Kozolec wconc -1.1, Home +1.5). `ENERGY_MATCH_LO` cannot be ablated - the
  score's labels use it too.
- **Repeated `consolidate` passes do nothing** - it reaches a fixed point after
  one pass. A library that shrank over time did so from merge damage that a
  rebuild undoes. (Consolidation itself is gone since 2026-09-30: signatures
  merge only when their runs are one device's.)
- **Clustering the edges, tried 2026-09-30** (offline, 7,858 house steps a
  device meter or the kiln's pulses labelled, 7-28 Sep; `V` = V-measure). As
  deployed, nearest within +-10 %: V 0.436, device in its top cluster 0.52,
  498 clusters. Density valleys on size in measurement errors: 0.593 / 0.82 /
  78 - shipped. Worse: scikit-learn's Gaussian mixture with BIC (0.397 with PF,
  0.516 size only), HDBSCAN (0.30-0.35, shatters devices), DBSCAN (0.167, merges
  everything); splitting by the V x I power factor, in every method, even
  weighted by each step's own PF error (the kiln's V x I factor moves with the
  other loads' reactive power, 0.88-0.95); normalising steps to 230 V (no
  change). scikit-learn is a candidate once the meter's signed reactive power
  gives a second real dimension - re-test then. Do not tune the width on V:
  unlabelled loads merge unseen, so wider always "wins".
- **Step P / (V x step I) as a factor** is steady only where the step dominates
  the phase's current (the kiln at night: 0.926, middle half 0.910-0.960); the
  pump reads 1.09 and a resistive boiler 1.25, because current magnitudes do
  not add. The meter's signed reactive power (Home, from 2026-09-30) is exact.
- **All-phase events measured from raw readings, as first tried** (every
  phase's shift over 20 s before and 6-24 s after any trigger): V 0.379 against
  0.466 joining per-phase steps within 3 s at a balance of 1:2, and 0.489
  per-phase - the wide windows took in other loads' changes. Measure the size
  over +-2 readings and widen only while no other phase triggers (the owner).
- **Edge grouping cut sized by each edge's own error** (2026-10-17; offline regroups of the 82bd24b
  replays, Home 10-03..12 / Kozolec 10-02..11, truth card first). The size density smoothed by every
  edge's own pe instead of the key's median (peak- or area-normalised kernels, x1 and x2, floored at the
  median or not), the angle density by each edge's own angle error or the key's median, with or without
  the segment's: the truths always lose what fine cuts hold - Home kettle 24 -> 33-83 %, Workshop boiler
  39 -> 59-84 %, E165 1.4 -> 5.6-11 %, Susilna 63 -> 69-74 % (MW 83 % with the key's angle error) -
  and the large steps barely stop fragmenting: Home >= 1 kW groups of one 1,257 -> 1,141-1,161 at the
  same kernel, 716-875 only at twice it. Cause: of those 1,257, 333 are alone after the size cut
  already and the rest are cut off by the angle (error ~0.2 deg at 1 kW); most sit within 2 combined
  errors of a group but not 1. Per-edge angle kernels alone (size as before) are within noise of the
  committed cut (E165 1.4 -> 2.8, Workshop 39 -> 43, dup 20.5 -> 19.8, singles 1,249): not kept. The
  fragmentation is the price of the truths' fine cut; singles are under-reporting, not mixing.
- **Merge pass with the groups' spreads in the error** (2026-10-15 and 17): kettle 24 -> 83 % dominated
  (all of it unlabelled Mansarda B steps: 0 % with unlabelled edges not counted, as for every variant),
  Workshop boiler 39 -> 57 %; the edges' errors alone (kept) 39 / 45.5 %.
  **The kettle merge is allowed and kept** (INS-6; the owner, 2026-10-17: "that merging is probably ok"),
  re-benched 2026-10-19 on the ten days in `data/history` with the merge off (a temporary dial) and on: the
  kettle reads 16.1 % dominated in both and 0 % with unlabelled Mansarda B edges not counted, so on today's
  days it merges nothing the truth minds; the merge's measured effect is elsewhere. Edge card, off -> on: Home
  groups 3,353 -> 3,074, duplicates 10.8 -> 7.5 %, unsure 7.3 -> 4.6, mixed 8.6 -> 8.2, mirror 96.4 -> 96.0,
  tightness 4.51 -> 4.60, >= 1 kW singles 1,323 -> 1,209; Kozolec groups 444 -> 413, duplicates 24.4 -> 21.1,
  unsure 10.5 -> 7.3, mixed 20.2 -> 20.1, mirror 89.9 -> 89.1. Truth card: Workshop boiler 51.4 -> 58.1 (the
  price), Pond EVSE 16.2 -> 18.8, IR panel 4.6 -> 5.7, E100 3.5 -> 1.8, the rest within a point.
- **A wider merge tolerance** (INS-5, 2026-10-19; `_merge` at 1.5 and 2 combined errors instead of 1, a
  temporary `EDGE_MERGE_D`; the ten days in `data/history` as of today; the sized-on-each-
  edge's-own-error merge itself is 4d46d50, already kept). Edge card at 2 (1 -> 2): Home groups 3,074 ->
  2,448, duplicates 7.5 -> 3.0 %, >= 1 kW singles 1,209 -> 907, mixed 8.2 -> 8.1, mirror 96.0 -> 95.2,
  unsure 4.6 -> 3.0, tightness 4.60 -> 4.80; Kozolec groups 413 -> 304, duplicates 21.1 -> 11.0, unsure
  7.3 -> 3.0 but mixed 20.1 -> 25.4, mirror 89.1 -> 78.7, tightness 1.12 -> 1.31. Truth card (dominated %,
  1 -> 1.5 / 2): oven E165 2.8 -> 5.6 / 4.2, E265 2.1 -> 2.1 / 0.0, E100 and MW unchanged; Workshop boiler
  58.1 -> 62.2 / 67.6, Polnilnica 76 -> 76 / 78, Susilna 27.8 -> 26.6 / 28.2; Kozolec Car charger 35 -> 45 / 45,
  Pond EVSE 18.8 -> 20.0 / 21.2; kettle 16.1 -> 33.9 / 33.9 (0 % with unlabelled edges not counted at all
  three). The truths gain nowhere and lose on five classes; the card's gain is fragmentation cured (Home's
  >= 1 kW singles fall by a quarter, the groups by a fifth), against Kozolec mixed +5 and mirror -10. Not
  shipped: no truth gain, and Kozolec's own proxies get worse. 1 combined error stays.

## Working rules behind the dials

- **Explore boldly, do not fine-tune** (2026-09-29, redesign work). Build the whole mechanism end to end on a branch, commit freely, bench it, and iterate before judging. A regression means dig further, not revert: stopping at the first dip keeps the work at the old pipeline's local maximum. Production changes still get backups and identical-or-better benches.
- **Fewest special rules** (2026-09-30). Remove overly specific rules whose effect on the end result is within bench noise (about 0.5 purity, a few kiln or pump runs, a few mat hours), with their dial and tests. Prefer a general mechanism (edge library, devices, input keys) over a rule for one load. When adding a fix, first ask whether an existing general mechanism should carry it.
- **One accurate detection over two unreliable ones** (2026-09-29). When two look-alike devices cannot be told apart reliably (Kozolec's two fridges), one accurate combined detection beats two noisy halves. Do not spend effort keeping look-alikes apart unless that also improves their combined accuracy.
- **Under-report over over-report** (2026-09-30): "Capturing 80% of actual energy a device (group) consumed is much preferred over assigning 20% over." Energy credited to a named load that it never drew is misinformation on the Energy dashboard and in forecasts. Weigh precision above recall; prefer closing runs early, gating, and keeping look-alikes out over catching every run.
- **Imbalance alone is not two loads** (2026-09-22). An unbalanced multi-phase signature may be one machine: a three-phase motor plus single-phase parts. Never split on imbalance alone. Rank the evidence: how reliably the legs co-occur first (one contactor switches them together), size second (real multi-phase loads here are large and balanced), imbalance last.
- **Carried names stay, kept to their meter** (2026-09-30, revised 2026-12-02). The carrying mechanism (`orphan_names`, `_reclaim`, `carry_names`, `name_descriptors`) is what keeps every named load - its devices, energy meters and Energy-dashboard place - across a `DETECTOR_GENERATION` bump on every installation, so it stays. What was dropped is chasing names with looser matching: since INS-36 task 5(a) a carried name remembers where it was given (`where`, `most_specific`) and is reclaimed only by that meter's detector, by a pair of at least `YOUNG_COUNT` runs placed there (Le Hottie had landed on a stray Sušilna run on the grid). A name that never finds its load stays an orphan; do not widen the match to place it. (The 2026-09-30 note said to propose deleting the mechanism if it got in the way; the owner left the choice to the assistant on 2026-12-02, and keeping it restricted was chosen because deleting it would drop every name at each generation bump.)
- **A load's power factor is its movement**, not the meter's factor (2026-09-17): how far its watts and its VAr moved when it switched. Ratios are not additive; watts and VAr are.

## Terms

Moved here from the former `docs/insights/AGENTS.md` (3.0.0). Call the main detector meter the **grid meter**, never "house" (Hiša is the house circuit at Home).

- **Terms (the owner, 2026-10-23). The classes carry them (`Run`, `StepGroup`, `StepGroup.owner`, `Run.parent_pair`, since the steps-and-claims work); two older names remain in method and field names: the detector's "step" (`_classify_step`, `_step_meter`, `declared`) is an edge in these terms, and the grid's phase keys stay `a/b/c` (they are also the config fields), shown as X/Y/Z by `display_phase`.**
  - *Rename status (2026-11-04):* done in code, tests and card text (`Pair`, `Detector.pairs`, `pair_rows` (since 2026-11-10 `card_rows`, the card's fields only), `Pair.signature` - the detector's own join, once called family -, `Fleet.rename_signature`, `MAX_PAIRS`). **Stored keys and HA-facing names kept on purpose**, so old data and dashboards read: the saved `signatures` list (the pairs) and a pair's `family` key, the sensor attribute `signatures` and the library sensor's `signature_library` id, the service fields `signature_id` (takes a PAIR id) and `load_id` (takes a SIGNATURE id), the option `signature_revision`. Slovenian strings were renamed by the assistant (par, podpis); listed under Translations: to review in `dev/TODO.md`. The behaviour change landed with INS-36 (2026-12-02): signatures are pairs joined on a shared rise or fall group (`_join_shared_stops` / `_join_shared_starts`, rise reach `JOIN_RISE_RANGES` 2.0 x the fall group's range), a length difference never blocks a join, and a name never joins signatures - several signatures under one name are a family.
  - **reading**: one sensor's value at one time; several values the same sensor sends a few hundredths of a second apart are one reading.
  - **edge**: one meter's own change between readings. **rise / fall** is its direction.
  - **step**: the edges several meters saw of one change, joined into one object on the shared system phases. A step with one edge is a step too. A step records the change on every system phase (an untouched phase reads about zero), so there is no separate multi-phase step; the phases it touches are its phase set (the owner, 2026-10-23: this stays whatever the bench shows). A detected step feeds a named signature's power figures.
  - **start / stop**: the role of a step in a run. **run**: a start step joined with its stop step, so energy can be worked out.
  - **step group**: steps of one phase set, direction and owner, grouped by size. Steps are what get grouped, not edges.
  - **library**: never bare. A **step-group library** is a meter's step groups, a **pair library** its pairs, a **signature library** its signatures; each belongs to the owner meter.
  - **pair** (step group pair; redefined 2026-11-02, the owner - what the code and these notes called a "signature" until then): exactly one rise step group and one fall step group, and the runs filed under them, by power, power factor, length and input state. Always two step groups, one rising and one falling; a step group can be in several pairs. Its learned figures (`A>B`, `Library.pairs`): stop/start size ratio, run length (log mean and spread), how often the two came together; learned only from runs a fall closed directly (`direct=True`), not from closes by conservation, floor, multi-close or `end_older`. Internal: the card shows signatures, not pairs.
  - **signature** (redefined 2026-11-02, the owner): the pairs of one load, joined by strong evidence: a shared rise group or a shared fall group, with alike power factor and length (loose); pairs that overlap in time are never joined (cannot-link). Hidrofor: three rise groups sharing one fall group are three pairs and one signature. Pairs split only by a weakly correlated attribute (an input setting) still join. This is what a user names.
  - **family** (redefined 2026-11-02, the owner): the signatures a user gave the same name, one device: a washer-dryer's heating-element signature and its heat-pump signature. Only a name makes a family; the detector never joins signatures into one. **load**: a family (a named device); the word is also used loosely for an appliance on a meter.
  - **phase**: a meter's own phase, as it labels it (Mansarda's C). **system phase**: the grid meter's phases are **X, Y, Z**, and every other meter's phase is mapped onto them once learned.
  - **claim**: a sub-meter's edge taking over a matching edge of the next meter outward, on the same system phase within size and timing tolerance. **owner**: the innermost meter that claimed a step. **unclaimed edge**: an edge no inner meter claimed, so an unmetered load.
  - **meter**: the physical measuring unit (a 3EM, a plug); **sensor**: the HA entity it reports through; **load**: an appliance connected to a meter. Say "inner" and "outer" for which meter hangs under which; avoid "device".
  - **ramp**: an edge spread over several readings; its size is the settled difference, not two raw readings.
  - **parent pair**: the pair a grid run was handed to (the code's `s.owner`; "owner" now means the meter that claimed a step).
  - **daily rewrite**: the once-a-day re-filing of runs into pairs, and of pairs into signatures. The one place that sees the spacing and length of all runs, and so the one place length may separate pairs.
  - Device states and their transitions attach to every step. Run pairing is loose on duration. Diagnostics show the system phase with the meter's own label beside it, "X (L1)".
  - **site consumption**: the computed total, the grid meter plus the inverters (`combine`); the grid meter is the raw meter alone.
  - **open start** (2026-10-28, run-lifecycle brainstorm; `_Open`, `open_edges`): a start step whose stop has not come. Until it closes its only identity is its step group, size and age; it has no pair. A run is started by a step (which belongs to a step group), never by a pair.
  - *Draft, run-lifecycle brainstorm 2026-10-28, not built:* pairing of individual steps into runs goes. Every step is classified into its step group; a rise group whose step was seen is **running**; a fall is matched to the running rise groups whose partner fall group it belongs to and ends that one. A fall whose group has no running partner is still classified, with no run to close - possibly a sign that the rise and fall of one load differ in size (a compressor settling lower once it has pressure), or that its rise was missed or misclassified: a fall with no running partner is a reason to **look back** in the data for that rise. A fall is scored against each running rise group on (1) size and power factor/angle fit, from the first sighting; (2) **partner evidence**: how far above chance its fall group has come while that rise group was running - order, not a fixed delay, counted whatever closed what, so a wrong close teaches nothing; (3) age against the pair's learned length, weighing less the wider its spread (a boiler's runtime follows the weather). A rise of a group already running is most often a missed fall, but can be a second identical unit (a water heater's two same-size elements overlapping, Kozolec's two fridges): idea under discussion - a running group carries a **count**, the phase reading at the second rise decides (still carrying the first: a second unit; not: a missed fall, found by looking back for where the reading dropped). Agreed: counting. And the count is evidence about the GROUP (the owner): groups may start wider, more tolerant of spread; a group whose runs never overlap is likely one device with a noisy readout, while one whose count reaches 2 may hold two similar devices (Kozolec's fridges, similar not identical) and is a candidate to be split finer - that group only, so the others are not tightened into fragments. Each overlap gives two rises that must be different devices (a cannot-link pair); a split that separates them is kept, and a group no feature splits is learned as one with several identical units (the heater's two elements). Splits are decided in the daily pass (on the readings' clock, so a rebuild's 6 h slices change nothing). The daily pass's midnight border loses runs today (a run filed after its day's repair is never repaired; the readings before midnight are dropped), so it needs overlap. Agreed: steps kept ~10 days in a store of their own; the readings for the look-back (~48 h) are read again from the recorder, which the runner reads every pass anyway (Home keeps ~4 days), not held by Load Insights. A rise group with no partner yet is closed on size and power factor alone, and TIGHTER (the owner): the tolerance comes from the two groups' own measured spreads and the phase's noise, and widens to the pair's learned ratio spread as partner evidence grows. A drifting load (rise 390 W, fall 300 W) fails the tight match at first, but its pair is still learned, because the order counting needs no close. A run with no fall to close it (the owner): (1) its fall missed - closed once the reading, less the other running groups, falls under half its size (agreed: today's 0.5 kept), the size being the pair's learned running level once the pair is known (the freezer), its rise until then; (2) its fall seen but in a non-partner group - a load whose start and stop differ (Home's old upright freezer starts well above where it stops), or a group holding more than one device; (3) the load still running - the case NOT to end; (4) a rise that was never a load - a transient, or the return of another load's dip. Agreed: a **dip** is not a pair of its own but a level change inside the running group's run (as a washer's heater-to-motor is): an unmatched fall while a group that can carry it runs is held as its possible dip; a matching rise within a few reading intervals makes both level changes of that run, nothing opens or closes; none, and the fall is an ordinary unmatched one. A staged device's stages are separate runs (the owner): that they are one physical device running in parallel is decided higher up the stack. Falls should be all-phase events like rises (the owner, "why on earth are fall steps per phase"): the per-phase fall dates from pairing each fall to one start at once. Agreed: rise and fall steps become one kind of object, an all-phase event either way. A run whose start a sub-meter owns is closed ONLY by that meter; its power, from the meter's own reading, is subtracted from the parent's reading in the parent's closing rules; and the meter's reading closes the meter's own runs left open (the 0.5 rule one level down). A running group draws its learned level (its rise, or the pair's running level once known), not the phase reading it is followed to; what the phase carries beyond the running groups is unknown (agreed; the Inkubator's 39 W pulse read 306 W by following the phase alone). Group width: today a group is cut at EVERY local minimum of the smoothed size density and wherever it is empty - the finest the data allows. Instead (the owner): keep steps together until there is evidence they are two devices - a valley deeper than the count noise explains, or overlap (cannot-link) - because one device's start varies with its conditions (a freezer restarting after a short gap starts near where it just stopped). Only a generous ceiling bounds a group, somewhere between 1.5x and under 10x from its smallest step to its largest; benched from 3x (the owner: wide enough for any device that is not multi-speed or multi-step), swept either side. At a fall, the size check compares the fall with the very rise that started the run, within the group-level match, not with the group's mean. Size: steps are not summed across meters (a step is one change, whatever meters saw it); the count is about the grid meter's (~9,750/day at Home, scorecard 9266953) plus the small steps only an inner meter resolves under the grid's noise, ~0.4 MB JSON per 10k steps before the per-meter edges.
  - **device** (filing sense): the component of start step groups a start belongs to; a run is filed into the pair most of its device's runs went to. The filing key is the run's pair - its start group and its stop group (the stop the reliable one; mixture grouping, 2026-10-29): a pair is the runs of one start/stop group pair (split further by the daily rewrite's lengths and inputs); pairs join into a signature on shared groups, signatures into a family by name. A run with no stop of its own takes its start's strongest partner; a start with no partner yet files alone.
  - **usual length** (`usual_length`): seconds a run of a start group usually lasts, from its accepted pairs.
  - **live power**: what a named load reads while running, from open starts (named by their start group's filed runs) plus the energy of runs filed since the last pass; capped at its signatures' strongest (`live_ceiling`).

## Before shipping a detector change

Measure it on the bench first. The bench process and the scorecard are in `dev/tests/insights/AGENTS.md`.

A change that wins its bench ships as the default, with no user option and no leftover dial: a dial exists only while measuring. "Wins" is judged across the sites, not cell by cell: a big improvement at one site with only a small degradation at another is a win and ships (the owner, 2026-10-19); record both sides' numbers in the commit and the AGENTS.md entry. A large loss, or no clear gain anywhere, does not. Nor is a change dropped for a small or insignificant loss when it was discussed to work together with another change: keep it, bench the pair, and judge them together (the owner, 2026-10-19). **A cleaner, simpler, or physically more accurate solution is accepted even when the bench shows no clear win** (the owner, 2026-10-21): only a really big loss stops it (the room thermal model, INS-24, `docs/insights/specs/2026-10-21-room-thermal-model.md`, is the first case). Write down what it lost and by how much. A failed attempt means the tested implementation was not good, not that the idea is useless; record it under "Things already ruled out" in the detector's AGENTS.md.

## Commit messages carry the evidence

Unusually for a repo this size, commit messages here record what was measured,
what was tried and rejected, and what a number came from. Keep that up. The
bodies are long on purpose — a future reader needs to know that a constant was
swept rather than picked, and which explanations were already ruled out.

State clearly when something was a judgement rather than a measurement. A
plausible story survives precisely because nobody checks it.

