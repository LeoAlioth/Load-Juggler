"""The scorecard: per MEASURED load, how much of its energy the detector puts
in that load's pairs, and how much of those pairs' energy is really
its own - in watt-hours, the way a named load's energy statistics will be
right or wrong. Loads can also be PLANTED into the house reading, a square
wave of known size and timing, to score a load no meter watches.

    python3 tests/energy_bench.py card [SITE ...] [DIAL=value ...]
    python3 tests/energy_bench.py invariance SITE FOLDER [DIAL=value ...]
    python3 tests/energy_bench.py diff A.json B.json [NOISE.json]
    python3 tests/energy_bench.py noise BASE.json NOOP1.json [NOOP2.json ...]
    python3 tests/energy_bench.py worth SITE [DIAL=value ...]
    python3 tests/energy_bench.py SITE FOLDER [DIAL=value ...] [PLANT=...] [QGATE=x] [WORTH=1] [OUT=run.json]
    python3 tests/energy_bench.py check

Two numbers per measured load L (2026-10-02; a boiler that used 10 kWh,
9.5 kWh attributed to it, 9 kWh of that rightly):
    capture  = energy rightly attributed to L / L's measured energy    9 / 10    = 90 %
    impurity = energy wrongly attributed to L / all attributed to L    0.5 / 9.5 = 5.3 %
L's measured energy is its meter's above its idle floor - the level it holds a
tenth of the TIME, by time, since a meter that reports on change reads mostly
while running; the floor's kWh is printed beside it. Attributed to L: every
session in a pair L owns, one holding at least half of its energy - the
pair that would be named after L. A session's energy is L's where L's
meter switched on with it (_started_with), as far as the meter drew above its
floor while it ran (_above). Over a site: capture weighted by energy, impurity
pooled (all wrong / all attributed).

Beside them the SHARE-CREDITED pair (2026-10-04: the >= 50 % line flips -
one pair moved the hidrofor 41 points): every pair counts for L by
L's share of its energy instead of all-or-nothing - as if each pair were
named after a load drawn by its share. Attributed to L: the sum of its energy
in every pair; rightly: each pair's L-energy times L's share of it.
The same figures where every pair is pure; smooth across the line.

Each site is scored against two truth sets (_tables), each one owner per
pair: its DEVICES - every meter that holds no other: Home's seven plugs
under the grid connection plus Blaževa Soba (inside Hiša) and the office
(inside Mansarda), a session credited to a device inside a circuit and never
to the circuit - and its PARTITION: the meters directly under the main meter
and, named in REST, what is left of the main without them (Home's Delavnica,
Kozolec's and the third site's Rest) - everything the main meter reads, once. The third site (third) is one meter, the go-e charger's own total, its truth masked
over any charge the house did not draw - a portable unit charging elsewhere
(PORTABLE, _away). Home and home-hisa add a table of their own, fridge: the
kitchen fridge under the incubator on Hiša's C (overnight #64) - a HEURISTIC
truth, bench._kitchen_fridge_runs' runs off the 3EM's minimum envelope, each
credited to the session starting within KITCHEN_RUN_S of it, scored over every
session (a pulse beside it takes its overlap's share, never the pair).

Modes (bench.py's SUBS): hidden (SUBS=none - no meter fed, the main-meter
estimate), circuits (SUBS=circuits - only the meters others hang under, Home's
two 3EMs) and fed (SUBS=prod - every meter production reads). The meters are
the truth in every mode, read from the history.

card        every site (default home, kozolec, the circuits home-hisa and
            home-mansarda, and third) in every mode at SLICE=6, PARALLEL replays
            at once, and how runs were closed (the pairing). SLICINGS=all replays
            each at SLICE=0, 6 and 1 and LIVE=1 too, and with a restart (the
            Fleet stored and read back) at every pass of an hour or more
            (6R, L1R: RESTART=1) - one figure where the
            slicings agree, each one's (0|6|1|L1|6R|L1R) where they do not, and the
            slicing invariance with its worklist for every site and mode beside
            the card; since 2026-10-02 they agree, so once in a while is enough.
            Written to data/scorecard/<commit>-<utc>.json;
            LABEL=x names it <commit>-x-<utc>.json. BENCH_PARALLEL in the
            environment sets PARALLEL.
invariance  the slicings two by two (PAIRS), fed unless a SUBS= dial says
            otherwise: every filed session one files and the other does not, or
            files differently, with how far it lies from the nearest pass
            boundary; also written to data/scorecard/invariance-<site>-<mode>-<commit>-<utc>.txt.
            None of them is the truth: one call (SLICE=0) is today the most
            distorted - sub-meters run over everything before the grid, nothing
            is filed until the end - and should agree once the detector streams.
diff        two card files, capture and impurity load by load, each move
            beside its NOISE BAND - the newest noise-*.json, or the one given:
            a move inside it reads as noise (~), one beyond it as a result (!).
noise       the noise band: cards of the same code apart only by a perturbation
            that should mean nothing (NOOP=drop:N:seed drops each reading with
            chance 1/N, NOOP=jitter:ms:seed moves each by up to +-ms; the truth
            is read unperturbed), how far each load's figures spread at SLICE=6
            - max less min over the cards - per site, mode and table; written
            to data/scorecard/noise-<commit>-<utc>.json.
worth       what a meter is worth (2026-10-02: "how much adding a sensor
            to device X improves the prediction for device Y"): none fed, all
            fed, and per meter X only X fed (add-one) and all but X
            (remove-one), WORTH_PARALLEL replays at once at SLICE=6; every
            target Y scored each time, and two matrices printed - Y rows x X
            columns, capture / impurity points, add-one less none and
            remove-one less all - with the none and all baselines; written to
            data/scorecard/worth-<site>-<commit>-<utc>.json. The meters are
            PROD_SUBS plus WORTH_FED (Home's bathroom fan); the targets every
            load of the card plus, with WORTH=1, loads no meter of production
            reads: Home's bathroom fan and blinds (bench.EXTRA_SUBS, read from
            data/history/home-extra by the EXTRA= dial, scored from their first
            reading), its CEILING fan - a MODELLED truth, the watts of the
            speed HA assumes - and Kozolec's two fridges - a HEURISTIC truth,
            bench._fridge_runs' runs off the house reading, each credited to
            the session starting within FRIDGE_RUN_S of it, scored over the
            sessions those runs can judge, and pooled as FRIDGES. The same
            truth in every replay, so the deltas are meaningful whatever the
            truth's own error.

PLANT=set1 plants three loads at Home: 1.2 kW for 8 min every 5 h on A,
150 W for 20 min every 3 h on B, 40 W for 45 min every 2 h on B. A plant is
added to the house reading, and to the grid meter's power and current so the
power factor stays consistent (a resistive load); it is a load of every truth
set. QGATE=x: only runs of at least that quality have their energy attributed.
"""
from __future__ import annotations

import bisect
import collections
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench as B  # noqa: E402

D, R = B.D, B.R
ROOT = Path(__file__).resolve().parents[1]
SOURCE = hashlib.sha1(Path(__file__).read_bytes()).hexdigest()   # a change here rebuilds the truth series
PLANTS: list = []          # (name, watts, phase, [(on, off), ...])
GRID = "sensor.solaredge_se17k_m1_ac_"
SETS = {"set1": ["1200:480:18000:a", "150:1200:10800:b", "40:2700:7200:b"]}
REST = {"home": "Delavnica", "kozolec": "Rest", "third": "Rest"}    # what the main meter reads and no meter below it
PORTABLE = {"third": "Stara Polnilnica"}   # a charger that leaves the site: its truth masked where the house did not draw it (_away)
CHARGE_MIN_W = 6 * 230.0   # the least an EV charges at, 6 A on one phase (IEC 61851): a charge is a span at or above it
MODES = {"hidden": "SUBS=none", "circuits": "SUBS=circuits", "fed": "SUBS=prod"}
SLICINGS = {"0": ["SLICE=0"], "6": ["SLICE=6"], "1": ["SLICE=1"], "L1": ["LIVE=1"],
            # R: stored and read back every hour or so, with the store's rounding off (TRIM=0): does a restart lose STATE?
            # the rounding itself (a restart's deliberate cost) is `invariance ... TRIM=1`'s 6~6R line
            "6R": ["SLICE=6", "RESTART=1", "TRIM=0"], "L1R": ["LIVE=1", "RESTART=1", "TRIM=0"]}
PAIRS = [("6", "1"), ("6", "L1"), ("0", "6"), ("6", "6R"), ("L1", "L1R")]     # the slicings invariance compares, two by two
PARALLEL = int(os.environ.get("BENCH_PARALLEL", "8"))   # replays at once: each is one core and ~0.1 GB
MOVED_S = 60.0             # a run starting this near one of the other slicing's, same phases, is that run moved
# what closed a run, by the function that closed it - see _instrument
KINDS = {"_unseen_stop": "unseen stop", "<genexpr>": "multi-close", "_joint_stop": "joint stop",
         "second_rise": "started again", "_input_ended": "input ended", "_pair": "leg split off"}
# worth's targets no meter reads (WORTH=1)
CEILING = "Ceiling fan"    # Home's CasaFan Eco Neo III 132 - MODELLED truth, see _fan_rows
CEILING_W = (0.0, 2.3, 3.5, 6.3, 11.2, 18.3, 27.0)   # its watts at speed 0-6 (2026-10-02)
FRIDGE_RUN_S = 30.0        # Kozolec's fridges - HEURISTIC truth: a run is the session starting this near it
FRIDGES = "Fridges"        # ...both as one load, a table of its own: two look-alikes are as good as one (the owner)
KITCHEN = "Kitchen fridge" # Home's, under the incubator on Hiša's C - HEURISTIC truth (bench._kitchen_fridge_runs), a table of its own
KITCHEN_RUN_S = 60.0       # ...a run is the session starting this near it: its start is good to an incubator pulse
WORTH_FED = {"home": ["Bathroom fan"]}   # worth's meters beyond PROD_SUBS
WORTH_PARALLEL = 4         # worth's replays at once


def _intervals(t0: float, t1: float, on_s: float, every_s: float, seed: int) -> list:
    rnd = random.Random(seed)
    out, t = [], t0 + rnd.uniform(0.2, 0.8) * every_s
    while t + on_s < t1:
        out.append((t, t + on_s))
        t += every_s * rnd.uniform(0.8, 1.2)
    return out


def _square(rows: list, ivs: list, amp) -> list:
    """rows plus a square wave: ``amp(ts, level_change)`` says what a change of
    level adds to the reading at that instant; a row is inserted at each edge
    so the step shows when it happened, not at the next reading."""
    edges = sorted([(a, 1) for a, b in ivs] + [(b, -1) for a, b in ivs])
    out, level, k, held = [], 0, 0, None
    for ts, w in rows:
        while k < len(edges) and edges[k][0] <= ts:
            level += edges[k][1]
            if held is not None and (not out or out[-1][0] < edges[k][0]):
                out.append((edges[k][0], held + amp(edges[k][0], level)))
            k += 1
        held = w
        out.append((ts, w + amp(ts, level)))
    return out


def planted(plants: list):
    """The series with the loads planted, for the bench to build its house
    from - or None, nothing to plant."""
    specs = []
    for p in plants:
        specs += SETS.get(p, [p])
    if not specs:
        return None

    def plant(s):
        for k, spec in enumerate(specs):
            watts, on_s, every_s, ph = spec.split(":")
            watts, on_s, every_s = float(watts), float(on_s), float(every_s)
            house = s.get(B.HOUSE_IDS[ph])
            if not house:
                continue
            name = f"plant {watts:g} W {ph.upper()}"
            ivs = _intervals(house[0][0], house[-1][0], on_s, every_s, seed=11 + k)
            if not any(x[0] == name for x in PLANTS):
                PLANTS.append((name, watts, ph, ivs))
            s[B.HOUSE_IDS[ph]] = _square(house, ivs, lambda ts, lv: lv * watts)
            grid, amps = s.get(f"{GRID}power_{ph}"), s.get(f"{GRID}current_{ph}")
            volts = s.get(f"{GRID}voltage_{ph}n") or []
            if grid:
                raw = list(grid)
                s[f"{GRID}power_{ph}"] = _square(grid, ivs, lambda ts, lv: -lv * watts)
                if amps:
                    # the meter's current is unsigned: what the extra import does to it
                    def more(ts, lv, raw=raw, volts=volts):
                        g = B._at(raw, ts, 0.0)
                        return (abs(g - lv * watts) - abs(g)) / max(B._at(volts, ts, 230.0), 100.0)
                    s[f"{GRID}current_{ph}"] = _square(amps, ivs, more)
        return s
    return plant


def _noop(spec: str, before=None):
    """A perturbation that should mean nothing, for the noise band: every
    series the replay reads (after any plant; never the truth) with, for
    drop:N:seed, each reading but the first dropped with chance 1/N, and for
    jitter:ms:seed, each moved by up to +-ms."""
    kind, amount, seed = spec.split(":")
    amount, rnd = float(amount), random.Random(int(seed))

    def perturb(s):
        s = before(s) if before else s
        for e in sorted(s):
            if kind == "drop":
                s[e] = [r for i, r in enumerate(s[e]) if i == 0 or rnd.random() >= 1.0 / amount]
            elif kind == "jitter":
                s[e] = sorted((t + rnd.uniform(-amount, amount) / 1000.0, w) for t, w in s[e])
            else:
                raise SystemExit(f"NOOP={spec}: drop:N:seed or jitter:ms:seed")
        return s
    return perturb


def _above(rows: list, times: list, a: float, b: float, floor: float) -> float:
    """The device's energy above its idle floor over [a, b], its readings held
    until the next - the same measure as its truth. Not what its meter ROSE
    by against the minutes before, as bench.label once read it: a charge
    that follows another has the last one in its "before", and read as
    nothing - 13.8 kWh of Kozolec's charger scored as no one's (2026-10-01)."""
    i = max(bisect.bisect_right(times, a) - 1, 0)
    wh, t = 0.0, a
    while i < len(rows) and t < b:
        nxt = rows[i + 1][0] if i + 1 < len(rows) else b
        end = min(b, nxt)
        if end > t and rows[i][0] <= t:
            wh += max(0.0, rows[i][1] - floor) * (end - t)
        t = max(t, end)
        i += 1
    return wh / 3600.0


def _started_with(rows: list, times: list, s) -> bool:
    """Did the device's meter switch on with the run - rise, at any moment
    from just before its start to a minute after, by at least half of what the
    run started at? Only then is the run the device's. Energy drawn DURING it
    is not enough: that credits every long run a device merely ran beside, and
    each of the overlapping ones again - Susilna scored 86 kWh right of 63
    (2026-10-01). And the peak, not the reading a minute on: a pump runs 60-70
    s, was off again by then, and a third of its own runs scored as nobody's -
    its group under half its own, and all of it "not found" (2026-10-01).
    "Before" is the LOWEST the meter read in the ten seconds before the start,
    not its reading ten seconds before: a 2.15 kW load at Home drops out for
    six seconds and restarts, and read against the reading before the drop it
    was nobody's run - 8.8 kWh of the Delavnica's, counted as wrongly
    attributed once its pair was hers (2026-10-02)."""
    first = sum(rows_[0][1] for rows_ in s.levels.values() if rows_)
    i, k, j = (bisect.bisect_right(times, s.start - 10.0), bisect.bisect_right(times, s.start),
               bisect.bisect_right(times, s.start + 60.0))
    before = min([B._at(rows, s.start - 10.0, 0.0)] + [r[1] for r in rows[i:k]])
    peak = max([before] + [r[1] for r in rows[i:j]])
    return first > 0 and peak - before >= 0.5 * first


def _credit(left: list, rows: list, times: list, floor: float, a: float, b: float, booked: float) -> float:
    """The meter's energy (above ``floor``) a session over [a, b] booked at
    ``booked`` Wh is credited, every moment of the meter credited once in
    all: ``left`` - sorted, disjoint (x, y, share) - holds the share of the
    meter's energy over [x, y] no session has been credited yet, 1 where no
    interval lies. The session is credited min(booked, what is left over its
    span) and takes that same share of every moment of it, leaving the rest
    to the next - so the credit never exceeds what the meter drew. Until
    2026-10-04 a session took its span only when credited 80 % of what was
    left there: one booked under what the meter drew took nothing, and a
    longer run over the same moments was credited them again - Home's EVBox
    sessions 142.7 kWh of its 137.4 fed, Kozolec's EVSE 102.6 % (9020ea9).
    By bisection: the boiler's 750 runs made a scan of every interval per
    session the dearest part of a replay (46 s)."""
    i = max(bisect.bisect_right(left, (a, float("inf"))) - 1, 0)
    if i < len(left) and left[i][1] <= a:
        i += 1
    j, t, parts = i, a, []
    while j < len(left) and left[j][0] < b:
        x, y, f = left[j]
        if x > t:
            parts.append((t, x, 1.0))
        parts.append((max(x, a), min(y, b), f))
        t, j = y, j + 1
    if t < b:
        parts.append((t, b, 1.0))
    got = sum(f * _above(rows, times, x, y, floor) for x, y, f in parts if f > 0)
    credit = min(got, booked)
    if credit <= 0:
        return 0.0
    keep = 1.0 - credit / got
    head = [(left[i][0], a, left[i][2])] if i < j and left[i][0] < a else []
    tail = [(b, left[j - 1][1], left[j - 1][2])] if i < j and left[j - 1][1] > b else []
    left[i:j] = head + [(x, y, f * keep) for x, y, f in parts] + tail
    return credit


def _overlap(ivs: list, a: float, b: float) -> float:
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in ivs)


def _tables(site: str) -> dict:
    """The two truth sets a site is scored against - see the docstring - or
    one, where they are the same loads. A meter of EXTRA_SUBS is one of them
    where its history is read (an EXTRA= folder): West Blinds then leaves
    Home's Delavnica."""
    subs, parents = {**B.PROD_SUBS[site], **B.EXTRA_SUBS.get(site, {})}, B.PROD_PARENTS.get(site, {})
    circuits = set(parents.values())
    out = {"devices": [n for n in subs if n not in circuits],
           "partition": [n for n in subs if n not in parents] + ([REST[site]] if site in REST else [])}
    return out if out["partition"] != out["devices"] else {"devices": out["devices"]}


def _remainder(main: list, meters: list) -> list:
    """What the main meter reads that no meter below it does: the main's
    readings less every meter's, each held at its last reading. A meter not
    heard from yet counts as nothing: a plug reporting on change is silent
    while off (Kozolec's washing machine wrote one reading in ten days, Home's
    workshop charger four), and waiting for it would start the rest days late."""
    t0 = min(r[0][0] for r in main)
    return D.combine([(r, 1.0) for r in main] + [(r if r[0][0] <= t0 else [(t0, 0.0)] + r, -1.0) for r in meters])


def _held_wh(rows: list, a: float, b: float) -> float:
    """Watt-hours of ``rows`` over [a, b], each reading held until the next
    and the last until b; nothing before the first."""
    wh = 0.0
    for (t, w), nxt in zip(rows, [r[0] for r in rows[1:]] + [b]):
        lo, hi = max(t, a), min(nxt, b)
        if hi > lo:
            wh += w * (hi - lo)
    return wh / 3600.0


def _clip(rows: list, a: float, b: float) -> list:
    """``rows`` over [a, b]: what they held at a stamped a, where they held
    anything yet, and the last held to b."""
    out = [(a, r[1]) for r in rows if r[0] <= a][-1:] + [r for r in rows if a < r[0] < b]
    return out + [(b, out[-1][1])] if out else []


def _fan_rows(pcts: list, speeds: list) -> list:
    """Home's ceiling fan's MODELLED power, [(ts, W)]: the watts of its speed
    (CEILING_W) from HA's assumed state - an RF fan run by a learned remote
    reports nothing itself. Its speed from either source, whichever spoke
    last: fan.ceiling_fan's percentage ("off", or speed x 16.67) and the
    speed sensor beside it."""
    ev = [(t, round(float(v) / 16.667) if v.replace(".", "", 1).isdigit() else 0) for t, v in pcts]
    ev += [(t, round(float(v))) for t, v in speeds]
    return [(t, CEILING_W[max(0, min(sp, 6))]) for t, sp in sorted(ev)]


def measured(folder: str, site: str, worth: bool = False):
    """Every load of the site's truth sets, name -> [(ts, watts)], read from
    the history whatever the Fleet was fed - a three-phase meter's phases
    summed - and the remainder's check: (main, meters, remainder) kWh over the
    remainder's span, or None where the site has none. A series only an
    EXTRA= folder holds is cut to the main meter's span; ``worth`` adds Home's
    ceiling fan, modelled. Kept in replay's CACHE under the files it is built
    from and this file's and bench's source: the remainder is ~30 s of every
    Home replay."""
    return R._cached(("measured", site, B.stamps(folder), worth, D.COMBINE_SETTLE_S, SOURCE, B.SOURCE),
                     lambda: _measured(folder, site, worth))


def _measured(folder: str, site: str, worth: bool):
    quiet = lambda *a, **k: None  # noqa: E731
    s = R.read_csv([folder], False, say=quiet)
    if site in B.PROD_HOUSE:
        B._prod_house(s, site=site)   # the house as production builds it: Home's delavnica's solar added back
    main = [s[e] for e in B.SITES[site]["main"].values() if s.get(e)]
    a, b = min(r[0][0] for r in main), max(r[-1][0] for r in main)
    for e, rows in (R.read_csv(B.EXTRAS, False, say=quiet) if B.EXTRAS else {}).items():
        if e not in s and _clip(rows, a, b):
            s[e] = _clip(rows, a, b)
    subs = {**B.PROD_SUBS[site], **B.EXTRA_SUBS.get(site, {})}
    # every load's truth only over the span the main meter's series covers: Home's house series begins when the
    # inverter's does (15 Oct 06:38), and a plug read from midnight scored 6 h the detector never saw (2026-10-27)
    parts = {n: [_clip(s[e], a, b) for e in (e if isinstance(e, list) else [e]) if s.get(e) and _clip(s[e], a, b)] for n, e in subs.items()}
    away = []
    if parts.get(PORTABLE.get(site)):
        house: list = []
        for r in main:
            house = D._sum_series(house, r)
        away = _away(parts[PORTABLE[site]][0], house)
        parts[PORTABLE[site]] = [[(t, 0.0 if any(x <= t < y for x, y, _ in away) else w) for t, w in r]
                                 for r in parts[PORTABLE[site]]]
    out = {}
    for n, rows in parts.items():
        total: list = []
        for r in rows:
            total = D._sum_series(total, r)
        if total:
            out[n] = total
    if worth and site == "home":
        paths = [folder] + B.EXTRAS
        fan = _clip(_fan_rows(R.read_states(paths, "fan.ceiling_fan:percentage"),
                              R.read_states(paths, "sensor.living_room_ceiling_fan_speed")), a, b)
        if fan:
            out[CEILING] = fan
    if site not in REST:
        return out, None
    main = [s[e] for e in B.SITES[site]["main"].values() if s.get(e)]
    meters = [r for n in _tables(site)["partition"] for r in parts.get(n, [])]
    rest = out[REST[site]] = _remainder(main, meters)
    a, b = rest[0][0], rest[-1][0]
    kwh = lambda rows: sum(_held_wh(r, a, b) for r in rows) / 1000.0   # noqa: E731
    return out, (kwh(main), kwh(meters), kwh([rest]), away)


def _away(meter: list, house: list) -> list:
    """The charges a portable charger drew away from the site, [(start, end,
    kWh)]: each span its meter read CHARGE_MIN_W or more over which, from
    half a minute before to a minute after for the meters' lag, the house
    drew less than half of what the charger did - at home the house holds the
    charger's draw and more. The third site's go-e counts what it charges elsewhere.
    A charge before the house's first reading is not judged."""
    spans, on = [], None
    for t, w in meter:
        if w >= CHARGE_MIN_W and on is None:
            on = t
        elif w < CHARGE_MIN_W and on is not None:
            spans.append((on, t))
            on = None
    spans += [(on, meter[-1][0])] if on is not None else []
    out = []
    for a, b in spans:
        if not house or a < house[0][0]:
            continue                       # before the house reads anything: not known to be away
        got = _held_wh(meter, a - 30.0, b + 60.0)
        if _held_wh(house, a - 30.0, b + 60.0) < 0.5 * got:
            out.append((a, b, got / 1000.0))
    return out


def _truth(rows: list) -> tuple:
    """(Wh above the meter's idle floor, the floor in W, the floor's Wh): the
    floor the level it holds a tenth of the TIME - by time, since a meter
    that reports on change reads mostly while running."""
    held = sorted((w, t2 - t1) for (t1, w), (t2, _) in zip(rows, rows[1:]))
    span, acc, floor = sum(d for _, d in held), 0.0, 0.0
    for w, d in held:
        acc += d
        if acc >= 0.1 * span:
            floor = w
            break
    return sum(max(0.0, w - floor) * d for w, d in held) / 3600.0, floor, floor * span / 3600.0


GONE_UNOWNED = True    # an evicted pair ("gone N") owns no load - production can never name it; GONE=owner: the old card


def _gone(sid) -> bool:
    return isinstance(sid, str) and "gone " in sid


def _own(per_pair: dict, names) -> dict:
    """pair -> the load among ``names`` holding the most of its energy,
    where that is at least half of it (never an evicted pair under GONE=unowned)."""
    out = {}
    for sid, row in per_pair.items():
        if GONE_UNOWNED and _gone(sid):
            continue
        best = max((n for n in names if n in row), key=row.get, default=None)
        if best is not None and row[best] >= 0.5 * row["total"]:
            out[sid] = best
    return out


def _pool(per_pair: dict, key_of) -> dict:
    """``per_pair``'s rows summed by ``key_of(pair)`` - the signature each pair is in (BY=signature, INS-36)."""
    out: dict = {}
    for sid, row in per_pair.items():
        acc = out.setdefault(key_of(sid), {"total": 0.0, "n": 0})
        for k, v in row.items():
            acc[k] = acc.get(k, 0) + v
    return out


def _rates(truth_wh: float, attributed_wh: float, correct_wh: float) -> tuple:
    """(capture, impurity) - impurity None where nothing was attributed."""
    return correct_wh / truth_wh, ((attributed_wh - correct_wh) / attributed_wh if attributed_wh else None)


def _table(per_pair: dict, truth: dict, floors: dict, names: list, small=(), scope=None) -> tuple:
    """One truth set's scorecard, and which load owns which pair. A load
    under 50 Wh over the replay is not scored, unless it is one of ``small``;
    one in ``scope`` (load -> (what it says of itself, per_pair over fewer
    sessions)) is scored over those alone, its pairs owned as they
    decide: a meter whose history begins late over what it covers, a
    heuristic truth over the sessions it can judge."""
    owner = _own(per_pair, names)
    loads, tot = {}, {"truth": 0.0, "of": 0.0, "in": 0.0, "sof": 0.0, "sin": 0.0}
    for n in names:
        if n not in truth or not (truth[n] >= 50.0 or n in small and truth[n] > 0):
            continue
        note, pair_e = (scope or {}).get(n, ({}, per_pair))
        own = owner if pair_e is per_pair else _own(pair_e, names)
        mine = [(sid, pair_e[sid]) for sid, m in own.items() if m == n]
        right, of = sum(r[n] for _, r in mine), sum(r["total"] for _, r in mine)
        cap, imp = _rates(truth[n], of, right)
        # share-credited: each pair L holds energy in, weighted by L's share of it
        held = [r for r in pair_e.values() if r.get(n, 0.0) > 0]
        s_of, s_in = sum(r[n] for r in held), sum(r[n] * r[n] / r["total"] for r in held)
        s_cap, s_imp = _rates(truth[n], s_of, s_in)
        floor = floors.get(n, (0.0, 0.0))
        loads[n] = {"truth_kwh": truth[n] / 1000.0, "floor_w": floor[0], "floor_kwh": floor[1],
                    "attributed_kwh": of / 1000.0, "correct_kwh": right / 1000.0, "capture": cap, "impurity": imp,
                    "capture_share": s_cap, "impurity_share": s_imp,
                    "sigs": sorted(([sid, r["n"], round(r["total"] / 1000.0, 2), round(r[n] / r["total"], 2)]
                                    for sid, r in mine), key=lambda x: -x[2])}
        loads[n].update(note)
        tot["truth"] += truth[n]
        tot["of"] += of
        tot["in"] += right
        tot["sof"] += s_of
        tot["sin"] += s_in
    cap, imp = _rates(tot["truth"], tot["of"], tot["in"]) if tot["truth"] else (None, None)
    s_cap, s_imp = _rates(tot["truth"], tot["sof"], tot["sin"]) if tot["truth"] else (None, None)
    return {"loads": loads, "capture": cap, "impurity": imp, "capture_share": s_cap, "impurity_share": s_imp,
            "truth_kwh": tot["truth"] / 1000.0,
            "attributed_kwh": tot["of"] / 1000.0, "wrong_kwh": (tot["of"] - tot["in"]) / 1000.0}, owner


def _fridges(folder: str) -> dict:
    """Kozolec's two fridges, which no meter reads - HEURISTIC truth: bench's
    run finder over the house reading (_fridge_runs: A starts with a surge, B
    some 12 W high, ? neither), each run's energy what the house drew above
    its level just before, at most its rise held over the run - more is
    another load beside it (the excess ran to 33x on 2026-10-02). name ->
    [(start, end, Wh)]."""
    rows = R.read_csv([folder], False, say=lambda *a, **k: None).get(B.FRIDGE_POWER) or []
    times = [r[0] for r in rows]
    out = collections.defaultdict(list)
    for t0, t1, step, kind in B._fridge_runs(folder):
        i = bisect.bisect_left(times, t0)
        base = statistics.median(v for _, v in rows[max(i - 6, 0):i])
        out[f"Fridge {kind}"].append((t0, t1, min(_above(rows, times, t0, t1, base), step * (t1 - t0) / 3600.0)))
    return dict(out)


def _kitchen(folder: str) -> dict:
    """Home's kitchen fridge, which no meter reads - HEURISTIC truth: its runs
    under the incubator (bench._kitchen_fridge_runs), each at its rise held
    over the run. name -> [(start, end, Wh)]."""
    return {KITCHEN: [(t0, t1, step * (t1 - t0) / 3600.0) for t0, t1, step in B._kitchen_fridge_runs(folder)]}


def _run_credit(sessions: list, runs: dict, reach: float = FRIDGE_RUN_S) -> dict:
    """id(session) -> [(load, Wh)]: each run of ``runs`` (load -> [(start,
    end, Wh)]) credited to the session starting nearest it within
    ``reach`` that overlaps it, as much of its energy as that covers."""
    at = B._near(sessions)
    out = collections.defaultdict(list)
    for name, rs in runs.items():
        for t0, t1, wh in rs:
            near = [s for s in at(t0, reach) if s.start < t1 and s.end > t0]
            if near:
                s = min(near, key=lambda s: abs(s.start - t0))
                out[id(s)].append((name, wh * _overlap([(t0, t1)], s.start, s.end) / (t1 - t0)))
    return out


def _instrument():
    """Watch the house detector's pairing without changing it, the way replay
    watches what it files. Every run ends in PhaseState._close: ``direct`` when
    the fall being paired is its own observed stop, otherwise inferred, the
    kind being the function that closed it (KINDS). Every fall is paired in
    PhaseState._pair: one that closes nothing and steps no run down to a lower
    level is a stop that closed nothing. Every rise opens a run in
    PhaseState._declare: one that never reaches _close is a start never
    closed - still open at the end, or given up on - unless a run took it in
    as the rest of its ramp (Detector._form_first, _form_event: absorb_until),
    an ABSORBED start. Each closed run carries
    its close ("closes": kind, start and stop watts), through Detector._combine
    for a run merged across phases. Each Fleet.process is a pass, its end a
    pass boundary. Returns (log, undo)."""
    log: dict = {"closes": [], "rises": [], "falls": [], "bounds": [], "fleet": None, "absorbed": set()}
    P, Det, F = D.PhaseState, D.Detector, D.Fleet
    saved = [(c, n, c.__dict__[n]) for c, n in ((P, "_close"), (P, "_pair"), (P, "_declare"), (Det, "_combine"),
                                                 (Det, "_form_first"), (Det, "_form_event"), (F, "process"))]
    close0, pair0, declare0, combine0, process0 = P._close, P._pair, P._declare, Det._combine, F.process
    first0, event0 = Det._form_first, Det._form_event

    def close(st, o, at, watts, var=None, direct=False):
        s = close0(st, o, at, watts, var, direct)
        f = sys._getframe(1)
        if f.f_code.co_name == "_end":            # PhaseState._end: the closer is its caller
            f = f.f_back
        name = f.f_code.co_name
        kind = ("observed" if direct else "too big" if name == "_unseen_stop" and "out" in f.f_locals
                else KINDS.get(name, name))
        s.closes = [(kind, o.watts, watts)]
        log["closes"].append((st, o, kind, o.watts, watts))
        return s

    def pair(st, at, watts, var, new_level):
        out = pair0(st, at, watts, var, new_level)
        lost = not out and (not st.open_edges or bool(st.held_drops) and st.held_drops[-1][:2] == (at, watts))
        log["falls"].append((st, lost))
        return out

    def declare(st, since, step, *a, **kw):
        out = declare0(st, since, step, *a, **kw)
        if step > 0:
            log["rises"].append((st, st.open_edges[-1]))
        return out

    def combine(g):
        s = combine0(g)
        if len(g) > 1:
            s.closes = [c for m in g for c in getattr(m, "closes", ())]
        return s

    def form_first(det):
        # the oldest waiting rise, inside a ramp a run already holds whole
        pend = min(det._pending, key=lambda x: x["since"]) if det._pending else None
        st = det.phases.get(pend["ph"]) if pend else None
        held = st is not None and "open" in pend and pend["since"] <= st.absorb_until and pend["open"] in st.open_edges
        out = first0(det)
        if held and pend["open"] not in st.open_edges:
            log["absorbed"].add(id(pend["open"]))
        return out

    def form_event(det, *a, **kw):
        # a run placed by a meter's whole ramp takes in the rises inside it
        was = {p: (st.absorb_until, list(st.open_edges)) for p, st in det.phases.items()}
        out = event0(det, *a, **kw)
        for p, st in det.phases.items():
            if st.absorb_until != was[p][0]:
                log["absorbed"].update(id(o) for o in was[p][1]
                                       if o not in st.open_edges and o.since <= st.absorb_until)
        return out

    def process(fleet, *a, **kw):
        log["fleet"] = fleet
        log["bounds"].append(kw["now_ts"] if "now_ts" in kw else a[4])
        return process0(fleet, *a, **kw)

    P._close, P._pair, P._declare, F.process = close, pair, declare, process
    Det._form_first, Det._form_event = form_first, form_event
    Det._combine = staticmethod(combine)

    def undo():
        for c, n, v in saved:
            setattr(c, n, v)
    return log, undo


def _close_stats(closes: list) -> dict:
    """Of these closes (kind, start W, stop W): the share each kind closed,
    and how near each OBSERVED stop came to its start's size - an inferred one
    is handed a size, so it measures nothing."""
    n = len(closes)
    err = sorted(abs(b - a) / max(abs(a), 1e-9) for k, a, b in closes if k == "observed")
    share = (lambda x: x / len(err)) if err else (lambda x: None)
    return {"closes": n, "kinds": {k: c / n for k, c in collections.Counter(k for k, _, _ in closes).most_common()},
            "within10": share(sum(e <= 0.1 for e in err)), "within20": share(sum(e <= 0.2 for e in err)),
            "median_err": err[len(err) // 2] if err else None}


def _pairing(log: dict, credited: dict) -> dict:
    """The house detector's pairing, site-wide and over each load's credited
    sessions - see _instrument. Sub-meters' detectors are left out."""
    main = {id(st) for st in log["fleet"].main.phases.values()} if log["fleet"] else set()
    closes = [c for c in log["closes"] if id(c[0]) in main]
    rises = [o for st, o in log["rises"] if id(st) in main]
    falls = [lost for st, lost in log["falls"] if id(st) in main]
    shut = {id(c[1]) for c in closes}
    site = _close_stats([c[2:] for c in closes])
    steps = len(rises) + len(falls)
    absorbed = [id(o) not in shut and id(o) in log["absorbed"] for o in rises]
    site.update(starts=len(rises), stops=len(falls), absorbed_starts=sum(absorbed),
                unpaired_starts=sum(id(o) not in shut and not a for o, a in zip(rises, absorbed)),
                unpaired_stops=sum(falls), steps=steps)
    return {"site": site,
            "loads": {n: _close_stats([c for s in ss for c in getattr(s, "closes", ())]) for n, ss in credited.items()}}


def energy(site: str, folder: str, dials: list) -> dict:
    """One replay scored: printed, written to OUT= if given, and returned."""
    plants = [d[6:] for d in dials if d.startswith("PLANT=")]
    gate = next((float(d[6:]) for d in dials if d.startswith("QGATE=")), 0.0)
    out_path = next((d[4:] for d in dials if d.startswith("OUT=")), None)
    worth = any(d == "WORTH=1" for d in dials)
    noop = next((d[5:] for d in dials if d.startswith("NOOP=")), None)
    # BY=signature: a load owns signatures (Pair.signature, the pairs joined on a shared group), not pairs (INS-36)
    by = next((d[3:] for d in dials if d.startswith("BY=")), "pair")
    if by not in ("pair", "signature"):
        raise SystemExit(f"BY={by}: pair or signature")
    # GONE=unowned, the default since 2026-12-03: an evicted pair's runs stay detected energy but own no load.
    # GONE=owner (the old card) lets a "gone N" pair own its load - up to 68 % of Home's detected kWh,
    # Polnilnica hidden 35.4 kWh "right" of which 34.9 in pairs production evicted and can never name
    global GONE_UNOWNED
    gone = next((d[5:] for d in dials if d.startswith("GONE=")), "unowned")
    if gone not in ("owner", "unowned"):
        raise SystemExit(f"GONE={gone}: owner or unowned")
    GONE_UNOWNED = gone == "unowned"
    tag = (B._apply([d for d in dials if not d.startswith(("PLANT=", "QGATE=", "OUT=", "WORTH=", "NOOP=", "BY=",
                                                           "GONE="))])
           + (f" QGATE={gate:g}" if gate else "") + (" WORTH=1" if worth else "") + (f" NOOP={noop}" if noop else "")
           + (" BY=signature" if by == "signature" else "") + ("" if GONE_UNOWNED else " GONE=owner"))
    log, undo = _instrument()
    try:
        fleet, filed, _ = B._run(folder, site, _noop(noop, planted(plants)) if noop else planted(plants))
    finally:
        undo()
    det = fleet.main
    # the cycles the daily repair found again (detect._recover_day) are sessions of the main meter like any other;
    # RECOVER_ON=0 scores without them, the live detection alone
    filed = filed + list(det.recovered_log)
    devices, rest = measured(folder, site, worth)
    tables = _tables(site)
    runs = _fridges(folder) if worth and site == "kozolec" else {}
    kitchen = _kitchen(folder) if site in ("home", "home-hisa") else {}
    tables["devices"] += ([CEILING] if CEILING in devices else []) + sorted(runs)
    truth, floors = {}, {}
    for name, rows in devices.items():
        truth[name], w, wh = _truth(rows)
        floors[name] = (w, wh / 1000.0)
    for name, rs in [*runs.items(), *kitchen.items()]:
        truth[name], floors[name] = sum(wh for *_, wh in rs), (0.0, 0.0)
    if kitchen:
        tables["fridge"] = [KITCHEN]
    times = {name: [r[0] for r in rows] for name, rows in devices.items()}
    plant_rows = {}     # each plant as a meter would read it: its square wave, held
    for name, watts, _, ivs in PLANTS:
        truth[name] = watts * sum(b - a for a, b in ivs) / 3600.0
        floors[name] = (0.0, 0.0)
        for names in tables.values():
            names.append(name)
        rows = [(0.0, 0.0)] + [r for a, b in ivs for r in ((a, watts), (b, 0.0))]
        plant_rows[name] = (rows, [t for t, _ in rows])
    by_id = {x.id: x for x in det.pairs}
    by_id.update({f"{n}#{x.id}": x for n, d in fleet.subs.items() for x in d.pairs})   # a meter's own, see sid_of

    def sid_of(s):
        # the pair it stands in now, merges followed; one since evicted
        # still counts - its runs were detected and their energy written
        if s.parent_pair:                     # a meter's own pair's (Run.parent_pair): "Mansarda#11"
            name, own = s.parent_pair
            while own.parent_pair:            # ...or the meter's own run is a meter's inside it
                name, own = own.parent_pair
            cur = f"{name}#{fleet.subs[name]._current(own.pair_id)}" if own.pair_id is not None else None
            return cur if cur in by_id else f"{name}#gone {own.pair_id}"
        cur = det._current(s.pair_id) if s.pair_id is not None else None
        return cur if cur in by_id else f"gone {s.pair_id}"
    sids = [sid_of(s) for s in filed]

    def gid_of(s):
        # the start group the run began in, followed through the daily joins (Detector._final)
        d, name = det, ""
        if s.parent_pair:
            name, s = s.parent_pair
            while s.parent_pair:
                name, s = s.parent_pair
            d = fleet.subs[name]
        p = next((x for x in ([s.pair] if getattr(s, "pair", None) else []) + list(getattr(s, "legs", ()))
                  if x and x[0] is not None), None)
        return f"{name}:{d._final(p[0])}" if p else f"{name}:none"
    gids = [gid_of(s) for s in filed]
    by_group: dict = collections.defaultdict(lambda: collections.defaultdict(float))
    run_wh = _run_credit([s for s in filed if s.energy_wh > 0 and s.quality >= gate], runs)
    kitchen_wh = _run_credit([s for s in filed if s.energy_wh > 0 and s.quality >= gate], kitchen, KITCHEN_RUN_S)

    def attribute(keep=lambda s: True, group=None):
        """(per pair: its energy, runs and each load's share; each
        load's credited sessions; Wh below the quality gate) over the sessions
        ``keep`` keeps."""
        per_pair: dict = {}
        credited = collections.defaultdict(list)
        gated = 0.0
        # a meter's energy is credited ONCE: two runs of one load overlapping in
        # time each took the meter's whole draw over their span - Kozolec's car
        # charger scored 128.9 % capture (2026-10-02). Shortest run first, each
        # taking what it is credited of every moment it spans (_credit): a
        # boiler pulse takes its own minute before a four-hour charge that
        # happened to start with a pulse can take the boiler's whole afternoon,
        # and a pulse that starts as the EVSE ramps back up takes only its own
        # energy's share of the EVSE's minute.
        left = {name: [] for name in [*devices, *plant_rows]}       # each meter's moments, the share not yet credited
        for k in sorted(range(len(filed)), key=lambda k: (filed[k].end - filed[k].start, filed[k].start)):
            s, sid = filed[k], sids[k]
            if s.energy_wh <= 0 or not keep(s):
                continue
            if s.quality < gate:
                gated += s.energy_wh
                continue
            row = per_pair.setdefault(sid, {"total": 0.0, "n": 0})
            row["total"] += s.energy_wh
            row["n"] += 1
            for name, rows in devices.items():
                if not _started_with(rows, times[name], s):
                    continue
                credit = _credit(left[name], rows, times[name], floors[name][0], s.start, s.end, s.energy_wh)
                if credit > 0:
                    row[name] = row.get(name, 0.0) + credit
                    credited[name].append(s)
                    if group is not None:
                        group[name][gids[k]] += credit
            for name, (rows, ptimes) in plant_rows.items():
                # as a meter's: only a run the plant switched on with, each moment once - credited by overlap alone,
                # every run spanning a pulse took it again (a daily 2 kW plant 13.7 kWh right of 7.3, 2026-11-09)
                if not _started_with(rows, ptimes, s):
                    continue
                credit = _credit(left[name], rows, ptimes, 0.0, s.start, s.end, s.energy_wh)
                if credit > 0:
                    row[name] = row.get(name, 0.0) + credit
                    credited[name].append(s)
            for name, wh in [*run_wh.get(id(s), ()), *kitchen_wh.get(id(s), ())]:
                row[name] = row.get(name, 0.0) + min(wh, s.energy_wh)
                credited[name].append(s)
            if id(s) in run_wh:       # the fridges as one load, too
                row[FRIDGES] = row.get(FRIDGES, 0.0) + min(sum(wh for _, wh in run_wh[id(s)]), s.energy_wh)
        return per_pair, credited, gated
    per_pair, credited, gated = attribute(group=by_group)

    def sig_of(sid):
        # the signature a pair is in: "@<sig>" for the grid meter's, "Mansarda@<sig>" for a meter's own; an
        # evicted pair stays its own
        x = by_id.get(sid)
        if x is None or not x.signature:
            return sid
        return f"{sid.split('#')[0] if isinstance(sid, str) else ''}@{x.signature}"
    for sid in list(by_id):
        key = sig_of(sid)
        if key != sid and (key not in by_id or by_id[key].count < by_id[sid].count):
            by_id[key] = by_id[sid]               # the signature printed as its largest pair
    per_sig = _pool(per_pair, sig_of)
    pooled = (lambda pp: _pool(pp, sig_of)) if by == "signature" else (lambda pp: pp)
    by_pair, per_pair = per_pair, pooled(per_pair)
    if by == "signature":
        sids = [sig_of(sid) for sid in sids]
    # a meter of EXTRA_SUBS is scored from its first reading - Home's fan and
    # blinds from 22 Sep; the fridges over the sessions credited a run the
    # finder found - it finds about half of them (2026-10-02: 46 of the 126
    # runs of 49 W / 29 min in the fridges' main pair), and a session it
    # missed is not known to be anyone else's
    scope = {n: ({"from": devices[n][0][0]}, attribute(lambda s, t=devices[n][0][0]: s.start >= t)[0])
             for n in B.EXTRA_SUBS.get(site, {}) if n in devices}
    if runs:
        judged = attribute(lambda s: id(s) in run_wh)[0]
        scope.update({n: ({"over": "found runs"}, judged) for n in [*runs, FRIDGES]})
        truth[FRIDGES], floors[FRIDGES], tables["fridges"] = sum(truth[n] for n in runs), (0.0, 0.0), [FRIDGES]
    small = set(B.EXTRA_SUBS.get(site, {})) | {CEILING}
    res = {"site": site, "folder": folder, "dials": tag, "mode": B.SUBS,
           "detected_kwh": sum(r["total"] for r in per_pair.values()) / 1000.0, "gated_kwh": gated / 1000.0,
           "signatures": len(per_pair), "tables": {}, "owners": {},
           "rest": None if rest is None else dict(zip(("main_kwh", "meters_kwh", "rest_kwh", "away"), rest)),
           "pairing": _pairing(log, credited)}
    for k, names in tables.items():
        res["tables"][k], res["owners"][k] = _table(per_pair, truth, floors, names, small, scope)
    # fragmentation (the wider groups' bench, 2026-11-16): how many pairs and how many start
    # groups (after the daily joins) hold 90 % of each measured load's credited energy
    def n90(vals):
        vals, acc = sorted(vals, reverse=True), 0.0
        for i, v in enumerate(vals):
            acc += v
            if acc >= 0.9 * sum(vals):
                return i + 1
        return 0
    for tab in res["tables"].values():
        for n, g in tab["loads"].items():
            g["pairs90"] = n90([r[n] for r in by_pair.values() if r.get(n, 0.0) > 0])
            g["sigs90"] = n90([r[n] for r in per_sig.values() if r.get(n, 0.0) > 0])
            g["groups90"] = n90(list(by_group.get(n, {}).values()))
    res["groups"] = len(det.edges), sum(c.joined is None for c in det.edges)
    own = res["owners"]["devices"]
    res["sessions"] = [[s.phases, round(s.start, 3), round(s.end, 3), round(s.energy_wh, 3), sid, own.get(sid)]
                       for s, sid in zip(filed, sids)]
    res["session_closes"] = [[c[0] for c in getattr(s, "closes", ())] for s in filed]   # how each session's run was closed, aligned with "sessions"
    res["bounds"] = sorted(log["bounds"])
    _print_run(res, per_pair, by_id)
    if out_path:
        res["owners"] = {k: {str(sid): n for sid, n in v.items()} for k, v in res["owners"].items()}
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(res, f)
    return res


def _pct(v, signed: bool = False) -> str:
    return "-" if v is None else (f"{100 * v:+.1f}" if signed else f"{100 * v:.1f}")


def _away_s(away) -> str:
    return ", ".join(f"{datetime.fromtimestamp(a):%m-%d %H:%M}-{datetime.fromtimestamp(b):%H:%M} {kwh:.2f} kWh"
                     for a, b, kwh in away) if away else "never - every charge drawn by the house"


def _kinds(st: dict) -> str:
    return ", ".join(f"{k} {100 * v:.1f} %" for k, v in st["kinds"].items())


def _print_run(res: dict, per_pair: dict, by_id: dict) -> None:
    total = res["detected_kwh"] * 1000.0
    print(f"  {res['dials']}   {res['signatures']} pairs with energy, {res['detected_kwh']:.0f} kWh detected in all"
          + (f", {res['gated_kwh']:.0f} kWh more left unattributed below the quality gate" if res["gated_kwh"] else ""))
    # the pairs holding most of the detected energy: a blob here is
    # energy no name will ever fit
    for sid, row in sorted(per_pair.items(), key=lambda kv: -kv[1]["total"])[:5]:
        pair = by_id.get(sid)
        what = (f"{pair.phases.upper()} {sum(pair.power.values()):.0f} W ~{pair.duration_s/60:.0f} min" if pair is not None else "evicted")
        devs = " ".join(f"{k}:{v/row['total']:.0%}" for k, v in sorted(row.items(), key=lambda kv: -kv[1] if isinstance(kv[1], float) else 0)
                        if k not in ("total", "n") and v >= 0.02 * row["total"])
        print(f"     #{sid}: {row['n']} runs, {row['total']/1000:.1f} kWh ({row['total']/max(total, 1e-9):.0%}), {what}  {devs}")
    for k, tab in res["tables"].items():
        print(f"  {k}: {'load':20s} {'truth kWh':>9s} {'floor kWh':>9s} {'attrib kWh':>10s} {'right kWh':>9s} "
              f"{'capture':>7s} {'impurity':>8s}  pairs (id, runs, kWh, share)   holds most")
        for name, g in sorted(tab["loads"].items(), key=lambda kv: -kv[1]["truth_kwh"]):
            pairs = " ".join(f"#{sid}:{n}x{kwh}kWh@{sh:.0%}" for sid, n, kwh, sh in g["sigs"][:4])
            # ...and where the rest of its energy went: the pairs holding
            # most of it, whether or not it is their majority
            went = sorted(((row.get(name, 0.0), sid, row) for sid, row in per_pair.items() if row.get(name, 0.0) > 0),
                          key=lambda x: x[0], reverse=True)[:3]   # ids mix numbers and "gone N"
            went_s = " ".join(f"#{sid}:{e/1000:.2f}kWh={e/row['total']:.0%}of{row['n']}" for e, sid, row in went)
            print(f"  {'':{len(k) + 1}s} {name:20s} {g['truth_kwh']:9.2f} {g['floor_kwh']:9.2f} {g['attributed_kwh']:10.2f} "
                  f"{g['correct_kwh']:9.2f} {_pct(g['capture']):>7s} {_pct(g['impurity']):>8s}  90%-in {g.get('pairs90')}p/{g.get('sigs90')}s/{g.get('groups90')}g  {pairs}   {went_s}")
        print(f"  {'':{len(k) + 1}s} {'all':20s} {tab['truth_kwh']:9.2f} {'':9s} {tab['attributed_kwh']:10.2f} "
              f"{tab['attributed_kwh'] - tab['wrong_kwh']:9.2f} {_pct(tab['capture']):>7s} {_pct(tab['impurity']):>8s}"
              f"   capture weighted by energy, impurity pooled")
    if res["rest"]:
        r = res["rest"]
        print(f"  {REST[res['site']]} = main {r['main_kwh']:.2f} kWh - meters {r['meters_kwh']:.2f} kWh = "
              f"{r['main_kwh'] - r['meters_kwh']:.2f} kWh; its series integrates to {r['rest_kwh']:.2f} kWh")
        if res["site"] in PORTABLE:
            print(f"  {PORTABLE[res['site']]} away, its truth masked: {_away_s(r.get('away'))}")
    p = res["pairing"]["site"]
    print(f"  pairing: {p['closes']} runs closed - {_kinds(p)}")
    print(f"           observed stops within 10 % of their start's size {_pct(p['within10'])} %, within 20 % "
          f"{_pct(p['within20'])} %, median off {_pct(p['median_err'])} %; never closed: {p['unpaired_starts']} of "
          f"{p['starts']} starts ({p.get('absorbed_starts', 0)} more absorbed into a ramp), closed nothing: "
          f"{p['unpaired_stops']} of {p['stops']} stops ({_pct(p['unpaired_starts'] / max(p['steps'], 1))} / "
          f"{_pct(p['unpaired_stops'] / max(p['steps'], 1))} % of all steps)")
    for name, st in sorted(res["pairing"]["loads"].items(), key=lambda kv: -kv[1]["closes"]):
        print(f"    {name:20s} {st['closes']:6d} closes, within 10/20 % {_pct(st['within10'])}/{_pct(st['within20'])}, "
              f"median off {_pct(st['median_err'])} % - {_kinds(st)}")


# ------------------------------------------------------------- invariance
def _near(t: float, bounds: list):
    """t less the nearest pass boundary (positive: after it), or None."""
    i = bisect.bisect_left(bounds, t)
    return min((t - b for b in bounds[max(i - 1, 0):i + 1]), key=abs, default=None)


def compare(a: list, b: list, bounds: list) -> list:
    """Every session (phases, start, end, Wh, pair, its owner) that two
    slicings of the same history, ``a`` and ``b``, file differently: only in
    A, only in B, or matched by its start (the same, or within MOVED_S on the
    same phases) with another start, end, size or pair. A pair of A
    is "the same" as the one of B most of its matched sessions went to.
    Biggest first, each with how far it lies from the nearest pass boundary
    in ``bounds``."""
    by_key = collections.defaultdict(list)
    for y in b:
        by_key[(y[0], y[1])].append(y)
    pairs, missing = [], []
    for x in a:
        got = by_key.get((x[0], x[1]))
        if got:                                      # two runs may start together: the nearer end
            y = min(got, key=lambda y: abs(y[2] - x[2]))
            got.remove(y)
            pairs.append((x, y))
        else:
            missing.append(x)
    pool = collections.defaultdict(list)
    for ys in by_key.values():
        for y in ys:
            pool[y[0]].append(y)
    still = []
    for x in missing:
        ys = pool.get(x[0], [])
        y = min((y for y in ys if abs(y[1] - x[1]) <= MOVED_S), key=lambda y: abs(y[1] - x[1]), default=None)
        if y is None:
            still.append(x)
        else:
            ys.remove(y)
            pairs.append((x, y))
    votes = collections.defaultdict(collections.Counter)
    for x, y in pairs:
        votes[x[4]][y[4]] += 1
    twin = {sid: c.most_common(1)[0][0] for sid, c in votes.items()}

    def diff(x, y, what):
        ts = [t for s in (x, y) if s for t in (s[1], s[2])]
        near = min((d for d in (_near(t, bounds) for t in ts) if d is not None), key=abs, default=None)
        return {"kind": what[0][0], "what": "; ".join(w for _, w in what), "a": x, "b": y,
                "kwh": max(s[3] for s in (x, y) if s) / 1000.0, "near_s": near}
    out = []
    for x, y in pairs:
        what = []                                  # (kind, what), the first the session's kind
        if x[1] != y[1]:
            what.append(("start", f"start {y[1] - x[1]:+.1f} s"))
        if x[2] != y[2]:
            what.append(("end", f"end {y[2] - x[2]:+.1f} s"))
        if abs(x[3] - y[3]) > 0.01 + 1e-4 * abs(x[3]):
            what.append(("size", f"{x[3]:.1f} -> {y[3]:.1f} Wh"))
        if twin[x[4]] != y[4]:
            what.append(("signature", f"pair -> #{y[4]} ({y[5] or '-'}), where most of #{x[4]}'s went to #{twin[x[4]]}"))
        if what:
            out.append(diff(x, y, what))
    out += [diff(x, None, [("only A", "")]) for x in still]
    out += [diff(None, y, [("only B", "")]) for ys in pool.values() for y in ys]
    return sorted(out, key=lambda d: -d["kwh"])


def _pair_diff(a: dict, b: dict) -> list:
    """compare() two replays' results, against both one's pass boundaries."""
    return compare(a["sessions"], b["sessions"], sorted(a["bounds"] + b["bounds"]))


def _summary(diffs: list, n: tuple) -> dict:
    kinds = collections.Counter(d["kind"] for d in diffs)
    return {"sessions": list(n), "differ": len(diffs), "kwh": sum(d["kwh"] for d in diffs),
            "kinds": {k: [c, sum(d["kwh"] for d in diffs if d["kind"] == k)] for k, c in kinds.most_common()}}


def _worklists(site: str, mode: str, runs: dict, stamp: tuple, head: str) -> tuple:
    """Every PAIR's worklist for one site and mode, written to
    data/scorecard/invariance-<site>-<mode>-<commit>-<utc>.txt: (its lines,
    each pair's summary, the file)."""
    lines, sums = [f"invariance {site} {mode} {stamp[0]} {stamp[1]}  {head}; pass boundary = the session's "
                   "start or end less the nearest pass end of either slicing"], {}
    for x, y in PAIRS:
        diffs, n = _pair_diff(runs[x], runs[y]), (len(runs[x]["sessions"]), len(runs[y]["sessions"]))
        sums[f"{x}~{y}"] = _summary(diffs, n)
        lines += [""] + _worklist(f"A = {' '.join(SLICINGS[x])} vs B = {' '.join(SLICINGS[y])}", diffs, n)
    out = ROOT / "data" / "scorecard" / f"invariance-{site}-{mode}-{stamp[0]}-{stamp[1]}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lines, sums, out


def _worklist(title: str, diffs: list, n: tuple) -> list:
    sm = _summary(diffs, n)
    out = [f"{title}: {sm['differ']} sessions differ, of {n[0]} / {n[1]}, {sm['kwh']:.2f} kWh",
           "   " + ", ".join(f"{k} {c} ({e:.2f} kWh)" for k, (c, e) in sm["kinds"].items()),
           f"   {'kind':9s} {'start (local)':14s} {'ph':3s} {'kWh':>7s} {'W':>6s} {'min':>6s}  "
           f"{'pair (owner)':26s} {'pass boundary':>13s}  what differs"]
    for d in diffs:
        s = d["a"] or d["b"]
        when = datetime.fromtimestamp(s[1]).strftime("%m-%d %H:%M:%S")
        dur = s[2] - s[1]
        pair = f"#{s[4]}" + (f" ({s[5]})" if s[5] else "")
        near = "-" if d["near_s"] is None else f"{d['near_s']:+.0f} s"
        out.append(f"   {d['kind']:9s} {when:14s} {s[0].upper():3s} {d['kwh']:7.3f} {s[3] * 3600 / max(dur, 1e-9):6.0f} "
                   f"{dur / 60:6.1f}  {pair:26s} {near:>13s}  {d['what']}")
    return out


# ------------------------------------------------------------- card
def _stamp() -> tuple:
    """(commit, UTC time) to name a result by."""
    commit = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip() or "nogit"
    return commit, datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _folder(site: str) -> str:
    return str(ROOT / "data" / "history" / site.split("-")[0])


def _parallel(jobs: list, n: int = PARALLEL) -> list:
    """Each job (site, folder, dials) replayed by this file in a process of
    its own, ``n`` at once, one hash seed for all - a difference between
    them is never the seed's; their results, in order."""
    with tempfile.TemporaryDirectory() as tmp:
        def one(k):
            site, folder, dials = jobs[k]
            out = f"{tmp}/{k}.json"
            p = subprocess.run([sys.executable, __file__, site, folder, *dials, f"OUT={out}"],
                               capture_output=True, text=True, env={**os.environ, "PYTHONHASHSEED": "0"})
            if p.returncode:
                raise RuntimeError(f"{site} {' '.join(dials)} failed:\n{p.stdout[-2000:]}{p.stderr[-2000:]}")
            with open(out, encoding="utf-8") as f:
                return json.load(f)
        with ThreadPoolExecutor(n) as pool:
            return list(pool.map(one, range(len(jobs))))


def _site_dials(site: str) -> list:
    return ["HOUSE=prod"] if site in B.PROD_HOUSE else []   # always at Home, and the third site has no other house - see bench.py


def _fig(vals: list, signed: bool = False) -> str:
    """One figure where the slicings agree, each one's (0|6|1|L1) where not."""
    s = [_pct(v, signed) for v in vals]
    return s[0] if len(set(s)) == 1 else "|".join(s)


def card(args: list) -> None:
    sites = [a for a in args if "=" not in a] or ["home", "kozolec", "home-hisa", "home-mansarda", "third"]
    label = next((a[6:] for a in args if a.startswith("LABEL=")), None)
    # One slicing - since 2026-10-02 they file the same sessions (AGENTS.md),
    # so the other three only cost three replays each. SLICINGS=all replays
    # every one and counts what they file differently.
    slicings = list(SLICINGS) if "SLICINGS=all" in args else ["6"]
    dials = [a for a in args if "=" in a and not a.startswith(("LABEL=", "SLICINGS="))]
    keys = sorted([(site, mode, sl) for site in sites for mode in MODES
                   if mode != "circuits" or B.PROD_PARENTS.get(site) for sl in slicings],
                  key=lambda k: (k[2] != "0", k[0] != "home"))   # the slowest first: Home in one call, ~6 min
    t0 = time.time()
    got = dict(zip(keys, _parallel([(site, _folder(site), [MODES[mode]] + SLICINGS[sl] + _site_dials(site) + dials)
                                    for site, mode, sl in keys])))
    took = time.time() - t0
    commit, utc = _stamp()
    commit = f"{commit}-{label}" if label else commit
    inv, files = {}, []
    for site, mode, sl in keys:
        if sl == "0":
            _, inv[f"{site}|{mode}"], f = _worklists(site, mode, {s: got[(site, mode, s)] for s in slicings},
                                                    (commit, utc), " ".join(dials) or "defaults")
            files.append(f)
    lines = [f"scorecard {commit} {utc}  {' '.join(dials) or 'defaults'}  - {len(keys)} replays in {took:.0f} s",
             ("capture / impurity %, one figure where SLICE=0, 6, 1 and LIVE=1 agree, each one's (0|6|1|L1) where not;"
              if len(slicings) > 1 else "capture / impurity % at SLICE=6 (SLICINGS=all for every slicing);")
             + " share: the share-credited pair at SLICE=6"]
    for site in sites:
        modes = [m for m in MODES if (site, m, slicings[0]) in got]
        first = got[(site, modes[0], slicings[0])]
        for tname in first["tables"]:
            names = sorted(first["tables"][tname]["loads"], key=lambda n: -first["tables"][tname]["loads"][n]["truth_kwh"])
            lines.append("")
            lines.append(f"{site} - {tname} (truth, floor kWh)".ljust(48)
                         + "".join(f" {m + ' capture':>20s} {'impurity':>20s} {'share':>11s}" for m in modes))
            for name in names + ["all"]:
                t = first["tables"][tname]["loads"].get(name)
                row = (f"  {name:20s} {(t or first['tables'][tname])['truth_kwh']:7.2f} kWh"
                       + (f", floor {t['floor_kwh']:6.2f}" if t else " " * 14))
                for m in modes:
                    vals = []
                    for metric in ("capture", "impurity"):
                        v = [(got[(site, m, sl)]["tables"][tname]["loads"].get(name) or {}).get(metric)
                             if t else got[(site, m, sl)]["tables"][tname][metric] for sl in slicings]
                        vals.append(_fig(v))
                    six = got[(site, m, "6")]["tables"][tname]
                    sh = [(six["loads"].get(name) or {}).get(k) if t else six.get(k) for k in ("capture_share", "impurity_share")]
                    row += f" {vals[0]:>20s} {vals[1]:>20s} {_pct(sh[0]) + '/' + _pct(sh[1]):>11s}"
                    if t:
                        g6 = six["loads"].get(name) or {}
                        row += f" {str(g6.get('pairs90')) + 'p/' + str(g6.get('sigs90')) + 's/' + str(g6.get('groups90')) + 'g':>12s}"
                lines.append(row)
        if first["rest"]:
            r = first["rest"]
            lines.append(f"  {REST[site]} = main {r['main_kwh']:.2f} - meters {r['meters_kwh']:.2f} = "
                         f"{r['main_kwh'] - r['meters_kwh']:.2f} kWh; its series integrates to {r['rest_kwh']:.2f} kWh")
            if site in PORTABLE:
                lines.append(f"  {PORTABLE[site]} away, its truth masked: {_away_s(r.get('away'))}")
        if inv:
            lines.append("  invariance, sessions / kWh two slicings file differently: " + "   ".join(
                f"{m}: " + ", ".join(f"{k} {v['differ']}/{v['kwh']:.1f}" for k, v in inv[f"{site}|{m}"].items()) for m in modes))
        lines.append("  pairing at SLICE=6 - closes, observed stops within 10/20 % of their start, median off; never closed "
                     "(absorbed into a ramp) / closed nothing, % of steps")
        for m in modes:
            p = got[(site, m, "6")]["pairing"]
            s = p["site"]
            lines.append(f"    {m:9s} {s['closes']:6d} closes, {_pct(s['within10'])}/{_pct(s['within20'])}, "
                         f"{_pct(s['median_err'])} %; starts {_pct(s['unpaired_starts'] / max(s['steps'], 1))} "
                         f"({_pct(s.get('absorbed_starts', 0) / max(s['steps'], 1))}), stops "
                         f"{_pct(s['unpaired_stops'] / max(s['steps'], 1))}  - {_kinds(s)}")
            for name in sorted(p["loads"], key=lambda n: -p["loads"][n]["closes"]):
                st = p["loads"][name]
                lines.append(f"      {name:20s} {st['closes']:6d}, {_pct(st['within10'])}/{_pct(st['within20'])}, "
                             f"{_pct(st['median_err'])} % - {_kinds(st)}")
    print("\n".join(lines))
    out = ROOT / "data" / "scorecard" / f"{commit}-{utc}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    keep = {f"{s}|{m}|{sl}": {k: v for k, v in r.items() if k not in ("sessions", "bounds", "owners")}
            for (s, m, sl), r in got.items()}
    out.write_text(json.dumps({"commit": commit, "utc": utc, "dials": dials, "seconds": took,
                               "runs": keep, "invariance": inv}, indent=1), encoding="utf-8")
    print(f"\nwritten {out}\n" + "\n".join(f"        {f}" for f in files))


def invariance(site: str, folder: str, dials: list) -> None:
    subs = next((d for d in dials if d.startswith("SUBS=")), MODES["fed"])
    mode = next((m for m, d in MODES.items() if d == subs), subs)
    rest = [d for d in dials if not d.startswith("SUBS=")]
    t0 = time.time()
    runs = dict(zip(SLICINGS, _parallel([(site, folder, [subs] + SLICINGS[sl] + _site_dials(site) + rest)
                                         for sl in SLICINGS])))
    lines, _, out = _worklists(site, mode, runs, _stamp(), f"{' '.join(dials) or 'defaults'} - {time.time() - t0:.0f} s")
    print("\n".join(lines) + f"\n\nwritten {out}")


# ------------------------------------------------------------- worth
def _targets(run: dict) -> dict:
    """worth's targets in one replay, name -> its scorecard entry: the
    devices, then what only the partition and the fridges' table hold."""
    out: dict = {}
    for tab in run["tables"].values():
        out.update({n: g for n, g in tab["loads"].items() if n not in out})
    return out


def _delta(a, b, metric: str):
    """b's metric less a's, or None where either has none."""
    va, vb = (a or {}).get(metric), (b or {}).get(metric)
    return None if va is None or vb is None else vb - va


def worth(site: str, dials: list) -> None:
    """What a meter is worth: none fed, all fed, and per meter X only X fed
    and all but X - every target scored in each - see the docstring."""
    meters = list(B.PROD_SUBS[site]) + WORTH_FED.get(site, [])
    extra = ROOT / "data" / "history" / f"{site}-extra"
    base = _site_dials(site) + ["WORTH=1"] + ([f"EXTRA={extra}"] if extra.is_dir() else [])
    feeds = {"none": ["SUBS=none"], "all": ["SUBS=prod"] + [f"FEED={m}" for m in meters]}
    for m in meters:
        feeds[f"+{m}"] = ["SUBS=prod", f"FEED={m}"]
        feeds[f"-{m}"] = ["SUBS=prod"] + [f"FEED={x}" for x in meters if x != m]
    t0 = time.time()
    got = dict(zip(feeds, _parallel([(site, _folder(site), base + f + dials) for f in feeds.values()],
                                    WORTH_PARALLEL)))
    took = time.time() - t0
    commit, utc = _stamp()
    tg = {k: _targets(r) for k, r in got.items()}
    names = list(tg["none"])

    def what(n):
        g = tg["none"][n]
        return ("heuristic truth" if n.startswith("Fridge") else "modelled truth" if n == CEILING else
                f"from {datetime.fromtimestamp(g['from']).strftime('%m-%d %H:%M')}" if "from" in g else "")
    pts = lambda v: "-" if v is None else f"{100 * v:+.0f}"  # noqa: E731
    lines = [f"worth {site} {commit} {utc}  {' '.join(dials) or 'defaults'}  - {len(feeds)} replays in {took:.0f} s",
             "", f"{'target':22s} {'truth kWh':>9s} {'':16s} {'none fed':>15s} {'all fed':>15s}   capture / impurity %"]
    for n in names:
        a, b = tg["none"][n], tg["all"].get(n)
        lines.append(f"  {n:20s} {a['truth_kwh']:9.3f} {what(n):16s} {_pct(a['capture']):>7s} {_pct(a['impurity']):>7s} "
                     f"{_pct((b or {}).get('capture')):>7s} {_pct((b or {}).get('impurity')):>7s}")
    lines.append("")
    lines.append("meters X: " + "  ".join(f"{i + 1} {m}" for i, m in enumerate(meters)))
    out = {"site": site, "commit": commit, "utc": utc, "dials": dials, "seconds": took, "meters": meters,
           "runs": {k: {"dials": r["dials"], "tables": r["tables"]} for k, r in got.items()}}
    for key, ref, sign, title in (("add", "none", "+", "add-one: only X fed, less none fed"),
                                  ("remove", "all", "-", "remove-one: all but X fed, less all fed")):
        lines += ["", f"{title} - capture / impurity points, '.' both under 1"]
        lines.append(f"  {'target':20s}" + "".join(f"{i + 1:>9d}" for i in range(len(meters))))
        out[key] = {}
        for n in names:
            row = f"  {n:20s}"
            for m in meters:
                a, b = tg[ref].get(n), tg[f"{sign}{m}"].get(n)
                dc, di = _delta(a, b, "capture"), _delta(a, b, "impurity")
                out[key].setdefault(m, {})[n] = [dc, di]
                quiet = all(v is None or abs(v) < 0.01 for v in (dc, di))
                row += f"{'.' if quiet else pts(dc) + '/' + pts(di):>9s}"
            lines.append(row)
    print("\n".join(lines))
    path = ROOT / "data" / "scorecard" / f"worth-{site}-{commit}-{utc}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwritten {path}")


METRICS = ("capture", "impurity", "capture_share", "impurity_share")


def _val(run: dict, tname: str, name: str, metric: str):
    tab = run["tables"][tname]
    return tab.get(metric) if name == "all" else (tab["loads"].get(name) or {}).get(metric)


def noise(paths: list) -> None:
    """The noise band - see the docstring: per site and mode, table, load and
    metric, how far the cards spread at SLICE=6."""
    cards = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    band: dict = {}
    for key in cards[0]["runs"]:
        if not key.endswith("|6") or any(key not in c["runs"] for c in cards):
            continue
        for tname, tab in cards[0]["runs"][key]["tables"].items():
            for name in list(tab["loads"]) + ["all"]:
                for m in METRICS:
                    vs = [_val(c["runs"][key], tname, name, m) for c in cards]
                    if all(v is not None for v in vs):
                        band.setdefault(key[:-2], {}).setdefault(tname, {}).setdefault(name, {})[m] = max(vs) - min(vs)
    lines = [f"noise band over {len(cards)} cards at SLICE=6, max less min, points: " + ", ".join(
        f"{c['commit']} {' '.join(c['dials']) or 'defaults'}" for c in cards),
        f"  {'':20s} {'capture':>8s} {'impurity':>8s}  {'share c':>8s} {'share i':>8s}   (truth kWh)"]
    for g, tabs in band.items():
        for tname, loads in tabs.items():
            lines.append(f"{g} - {tname}")
            run = cards[0]["runs"][f"{g}|6"]["tables"][tname]
            for name, ms in sorted(loads.items(), key=lambda kv: (kv[0] == "all", -(run["loads"].get(kv[0]) or run)["truth_kwh"])):
                lines.append(f"  {name:20s}" + "".join(f" {_pct(ms.get(m)):>8s}" + (" " if m == "impurity" else "") for m in METRICS)
                             + f"   ({(run['loads'].get(name) or run)['truth_kwh']:.2f})")
    print("\n".join(lines))
    commit, utc = _stamp()
    out = ROOT / "data" / "scorecard" / f"noise-{commit}-{utc}.json"
    out.write_text(json.dumps({"cards": [str(p) for p in paths], "band": band}, indent=1), encoding="utf-8")
    print(f"\nwritten {out}")


def _moved(dv: list, band) -> str:
    """A move beside its band: ~ inside it (noise), ! beyond it."""
    d = max((abs(v) for v in dv if v is not None), default=None)
    if band is None or d is None:
        return ""
    return f" [{100 * band:.1f}{'~' if d <= band + 1e-9 else '!'}]"


def diff(a_path: str, b_path: str, band_path: str | None = None) -> None:
    """Capture and impurity load by load, A -> B and the change, beside the
    noise band."""
    A, Bj = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (a_path, b_path))
    bands = sorted((ROOT / "data" / "scorecard").glob("noise-*.json"), key=lambda p: p.stat().st_mtime)
    band_path = band_path or (str(bands[-1]) if bands else None)
    band = json.loads(Path(band_path).read_text(encoding="utf-8"))["band"] if band_path else {}
    print(f"{A['commit']} {A['utc']} -> {Bj['commit']} {Bj['utc']}   capture / impurity %, (0|6|1|L1) where the slicings differ;"
          f" [band] the noise band, ~ a move inside it, ! beyond - {band_path or 'no noise band'}")
    groups = sorted({k.rsplit("|", 1)[0] for k in A["runs"]} & {k.rsplit("|", 1)[0] for k in Bj["runs"]})
    for g in groups:
        sls = [sl for sl in SLICINGS if f"{g}|{sl}" in A["runs"] and f"{g}|{sl}" in Bj["runs"]]
        for tname in A["runs"][f"{g}|{sls[0]}"]["tables"]:
            print(f"{g} - {tname}")
            names = sorted(set(A["runs"][f"{g}|{sls[0]}"]["tables"][tname]["loads"])
                           | set(Bj["runs"][f"{g}|{sls[0]}"]["tables"][tname]["loads"]))
            for name in names + ["all"]:
                row = f"  {name:20s}"
                for metric in ("capture", "impurity"):
                    va, vb = [[(r["runs"][f"{g}|{sl}"]["tables"][tname]["loads"].get(name) or {}).get(metric)
                               if name != "all" else r["runs"][f"{g}|{sl}"]["tables"][tname][metric] for sl in sls]
                              for r in (A, Bj)]
                    dv = [None if a is None or b is None else b - a for a, b in zip(va, vb)]
                    row += (f"  {metric} {_fig(va):>9s} -> {_fig(vb):>9s} ({_fig(dv, True)})"
                            + _moved(dv, band.get(g, {}).get(tname, {}).get(name, {}).get(metric)))
                six = [_val(r["runs"][f"{g}|6"], tname, name, m) if f"{g}|6" in r["runs"] else None
                       for r in (A, Bj) for m in METRICS[2:]]
                if all(v is not None for v in six):
                    dv = [six[2] - six[0], six[3] - six[1]]
                    row += (f"  share {_pct(six[2])}/{_pct(six[3])} ({_pct(dv[0], True)}/{_pct(dv[1], True)})"
                            + "".join(_moved([d], band.get(g, {}).get(tname, {}).get(name, {}).get(m))
                                      for d, m in zip(dv, METRICS[2:])))
                print(row)
        ia, ib = A["invariance"].get(g, {}), Bj["invariance"].get(g, {})
        print("  invariance " + ", ".join(f"{sl}: {ia[sl]['differ']}/{ia[sl]['kwh']:.1f} -> {ib[sl]['differ']}/{ib[sl]['kwh']:.1f}"
                                          for sl in ia if sl in ib) + " sessions/kWh")


def check() -> None:
    """python3 tests/energy_bench.py check"""
    rows = [(0.0, 5.0), (100.0, 3005.0), (200.0, 5.0)]
    t = [r[0] for r in rows]
    assert round(_above(rows, t, 0, 300, 5.0), 2) == 83.33          # 3 kW above a 5 W floor for 100 s
    assert round(_above(rows, t, 120, 140, 5.0), 2) == 16.67        # ...of which 20 s
    assert _above(rows, t, 250, 300, 5.0) == 0.0                     # idle: nothing
    class S:                                                          # a run of 3 kW from 100 s
        start, levels = 100.0, {"a": [(100.0, 3000.0)]}
    assert _started_with(rows, t, S)
    S.start = 150.0                                                   # a run beside it, started later
    assert not _started_with(rows, t, S)
    pump = [(0.0, 0.5), (100.0, 1100.0), (110.0, 880.0), (150.0, 0.5)]  # on 50 s: off again a minute on
    S.start, S.levels = 101.0, {"a": [(101.0, 900.0)]}
    assert _started_with(pump, [r[0] for r in pump], S)
    # a load that drops out for six seconds and restarts: before is the dip, not the reading before it
    restart = [(0.0, 3720.0), (94.0, 1600.0), (100.0, 3725.0), (200.0, 3720.0)]
    S.start, S.levels = 100.0, {"a": [(100.0, 2150.0)]}
    assert _started_with(restart, [r[0] for r in restart], S)
    S.start = 50.0                                                     # mid-run, no restart near: not started here
    assert not _started_with(restart, [r[0] for r in restart], S)
    # a meter's moments credited once, whatever the sessions overlapping them
    # were booked at: 3 kW for an hour, 3 kWh. A run booked under what the meter
    # drew over its span takes that share of each moment and leaves the rest, so
    # a longer run over them is not credited them again (the old rule: 3.5 kWh)
    meter = [(0.0, 0.0), (100.0, 3000.0), (3700.0, 0.0)]
    mt, left = [r[0] for r in meter], []
    got = [round(_credit(left, meter, mt, 0.0, a, b, wh), 2) for a, b, wh in (
        (100.0, 1000.0, 500.0),       # booked 500 of the 750 Wh under it: takes 2/3 of each moment
        (500.0, 600.0, 1000.0),       # inside it: the third left of those 100 s
        (1000.0, 2000.0, 900.0),      # all of its 833 Wh
        (100.0, 3700.0, 3000.0),      # the rest of the hour, not its 3 kWh
        (100.0, 3700.0, 3000.0))]     # ...and nothing to a second one over it
    assert got == [500.0, 27.78, 833.33, 1638.89, 0.0] and round(sum(got), 6) == round(_above(meter, mt, 0, 3700, 0.0), 6) == 3000
    # the floor: 5 W for 900 s, 1005 W for 100 s - the level of a tenth of the time
    wh, floor, floor_wh = _truth([(0.0, 5.0), (900.0, 1005.0), (1000.0, 5.0)])
    assert floor == 5.0 and round(wh, 2) == 27.78 and round(floor_wh, 2) == 1.39
    # the owner's boiler: 10 kWh used, its pair 9.5 kWh of which 9 its own -
    # capture 90 %, impurity 5.3 %; a pair nobody holds half of is nobody's
    per_pair = {1: {"total": 9500.0, "n": 40, "Boiler": 9000.0, "Pump": 300.0},
               2: {"total": 1000.0, "n": 5, "Boiler": 400.0, "Pump": 450.0}}
    tab, owner = _table(per_pair, {"Boiler": 10000.0, "Pump": 2000.0}, {}, ["Boiler", "Pump"])
    b = tab["loads"]["Boiler"]
    assert owner == {1: "Boiler"} and round(b["capture"], 3) == 0.9 and round(b["impurity"], 3) == 0.053
    assert tab["loads"]["Pump"]["capture"] == 0.0 and tab["loads"]["Pump"]["impurity"] is None
    assert round(tab["capture"], 2) == 0.75 and round(tab["impurity"], 3) == 0.053   # 9 of 12; 0.5 of 9.5
    assert _own(per_pair, ["Pump"]) == {}          # a truth set without the boiler: still nobody's
    # GONE=unowned (the default): an evicted pair owns nothing, its energy stays detected (2026-12-03)
    global GONE_UNOWNED
    ev = {"gone 7": {"total": 100.0, "n": 1, "Boiler": 100.0}, "M#gone 3": {"total": 50.0, "n": 1, "Boiler": 50.0}}
    keep = GONE_UNOWNED
    try:
        GONE_UNOWNED = True
        assert _own(ev, ["Boiler"]) == {} and _own(per_pair, ["Boiler"]) == {1: "Boiler"}
        GONE_UNOWNED = False                       # GONE=owner, the old card
        assert set(_own(ev, ["Boiler"])) == {"gone 7", "M#gone 3"}
    finally:
        GONE_UNOWNED = keep
    # share-credited: each pair by the load's share of it - 9000^2/9500 + 400^2/1000 right of 9400
    assert round(b["capture_share"], 4) == 0.8686 and round(b["impurity_share"], 4) == 0.0759
    p = tab["loads"]["Pump"]                      # nobody's pair #2 still credits it its 45 %
    assert round(p["capture_share"], 4) == 0.106 and round(p["impurity_share"], 4) == 0.7174
    # ...and smooth across the ownership line: 49 -> 51 % of a pair flips the headline, not the share
    near = [_table({1: {"total": 100.0, "n": 1, "L": x}}, {"L": 100.0}, {}, ["L"])[0]["loads"]["L"] for x in (49.0, 51.0)]
    assert near[0]["capture"] == 0.0 and near[1]["capture"] == 0.51
    assert abs(near[1]["capture_share"] - near[0]["capture_share"]) < 0.021
    # the no-op perturbations: a reading in N dropped (never the first), each moved by up to +-ms
    rows = [(float(t), 1.0) for t in range(1000)]
    dropped = _noop("drop:10:1")({"x": list(rows)})["x"]
    assert dropped[0] == rows[0] and 850 < len(dropped) < 950
    moved = _noop("jitter:1:1")({"x": list(rows)})["x"]
    assert len(moved) == 1000 and all(abs(m[0] - r[0]) <= 0.001 for m, r in zip(moved, rows))
    # the remainder: the main less its meters, each held; one not heard from yet is nothing
    rest = _remainder([[(0.0, 100.0), (10.0, 300.0), (20.0, 100.0), (30.0, 100.0)]],
                      [[(0.0, 50.0), (15.0, 150.0)], [(5.0, 10.0)]])
    assert rest == [(0.0, 50.0), (5.0, 40.0), (10.0, 240.0), (15.0, 140.0), (20.0, -60.0), (30.0, -60.0)]
    assert round(_held_wh([(0.0, 100.0), (10.0, 300.0)], 5.0, 20.0) * 3600) == 3500
    # invariance: one the same (its pair renumbered), another end, one
    # missing, one moved, one extra; the boundary 10 s after the second start
    ref = [["a", 0.0, 60.0, 10.0, 1, None], ["a", 100.0, 160.0, 10.0, 1, None], ["b", 200.0, 260.0, 5.0, 2, None],
           ["a", 300.0, 360.0, 10.0, 1, None]]
    oth = [["a", 0.0, 60.0, 10.0, 7, None], ["a", 100.0, 166.0, 10.0, 7, None], ["a", 306.0, 360.0, 10.0, 7, None],
           ["c", 400.0, 460.0, 3.0, 8, None]]
    got = {d["kind"]: d for d in compare(ref, oth, [110.0])}
    assert set(got) == {"end", "only A", "start", "only B"} and got["end"]["near_s"] == -10.0
    two = [["a", 0.0, 60.0, 10.0, 1, None], ["a", 0.0, 600.0, 50.0, 2, None]]     # two runs starting together
    assert compare(two, two[::-1], []) == []
    # worth's targets: the ceiling fan's speed from whichever source spoke last...
    assert _fan_rows([(0.0, "off"), (10.0, "16"), (20.0, "33")], [(15.0, "2")]) == [
        (0.0, 0.0), (10.0, 2.3), (15.0, 3.5), (20.0, 3.5)]
    # ...a series cut to the main's span, held at both ends where it reached them
    assert _clip([(0.0, 1.0), (10.0, 2.0), (20.0, 3.0)], 5.0, 15.0) == [(5.0, 1.0), (10.0, 2.0), (15.0, 2.0)]
    assert _clip([(10.0, 2.0)], 5.0, 15.0) == [(10.0, 2.0), (15.0, 2.0)] and _clip([(20.0, 1.0)], 5.0, 15.0) == []
    # ...a fridge run to the session starting nearest it within 30 s, as far as that covers it
    class Run:
        def __init__(self, start, end):
            self.start, self.end = start, end
    near, late = Run(110.0, 400.0), Run(105.0, 130.0)
    got = _run_credit([near, late, Run(140.0, 900.0)], {"Fridge A": [(100.0, 700.0, 30.0)]})
    assert dict(got) == {id(late): [("Fridge A", 1.25)]}           # 25 of its 600 s
    got = _run_credit([near, Run(140.0, 900.0)], {"Fridge A": [(100.0, 700.0, 30.0)]})
    assert dict(got) == {id(near): [("Fridge A", 14.5)]}
    # ...and a load scored over fewer sessions, owning what those decide; one under 50 Wh only if small
    whole = {1: {"total": 100.0, "n": 4, "Fan": 30.0}}
    later = {1: {"total": 40.0, "n": 2, "Fan": 30.0}}
    tab, _ = _table(whole, {"Fan": 40.0}, {}, ["Fan"], small={"Fan"}, scope={"Fan": ({"from": 7.0}, later)})
    f = tab["loads"]["Fan"]
    assert f["capture"] == 0.75 and f["impurity"] == 0.25 and f["from"] == 7.0
    assert _table(whole, {"Fan": 40.0}, {}, ["Fan"])[0]["loads"] == {}
    # a portable charger: a charge the house drew is at home, one it did not is away
    meter = [(0.0, 0.0), (100.0, 11000.0), (400.0, 0.0), (1000.0, 11000.0), (1300.0, 0.0)]
    house = [(0.0, 200.0), (102.0, 11200.0), (402.0, 200.0), (2000.0, 200.0)]
    assert [(a, b) for a, b, _ in _away(meter, house)] == [(1000.0, 1300.0)]
    assert _away(meter, house[1:]) == [(1000.0, 1300.0, _away(meter, house)[0][2])]   # before the house: not judged
    print("ok")


if __name__ == "__main__":
    cmd = sys.argv[1:2]
    if cmd == ["check"]:
        check()
    elif cmd == ["card"]:
        card(sys.argv[2:])
    elif cmd == ["invariance"] and len(sys.argv) >= 4:
        invariance(sys.argv[2], sys.argv[3], sys.argv[4:])
    elif cmd == ["worth"] and len(sys.argv) >= 3:
        worth(sys.argv[2], sys.argv[3:])
    elif cmd == ["diff"] and len(sys.argv) in (4, 5):
        diff(*sys.argv[2:])
    elif cmd == ["noise"] and len(sys.argv) >= 4:
        noise(sys.argv[2:])
    elif len(sys.argv) >= 3 and cmd[0] not in ("card", "invariance", "diff", "worth", "noise"):
        energy(sys.argv[1], sys.argv[2], sys.argv[3:])
    else:
        print(__doc__)
        raise SystemExit(1)
