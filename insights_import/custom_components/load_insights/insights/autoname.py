"""Auto-naming of confidently detected loads (INS-21; plan `docs/auto-naming-plan.md`). Pure.

Two kinds only: a FRIDGE or freezer (a compressor cycling) and a HEATER (a
heating element). Everything here is replayable: the recogniser (`recognise`)
over a load's `Facts`, the bar's hysteresis (`Tracker`), the numbering
(`next_name`), the tombstones (`Tombstone`), and the Energy dashboard's list as
it should read (`plan_dashboard`). Nothing here reads Home Assistant; the layer
above (`autonaming.py`) owns the store, the rename and the dashboard write.

Every number below is POLICY about what to put a name on, not a constant that
describes the world, and each says what it was calibrated on. Calibrated on
2026-10-20 on the live exports of Home, Kozolec and Andrej's site and on
production-style replays of Home's and Kozolec's last ten days
(`tests/autoname_bench.py`; the table is in the plan).
"""
from __future__ import annotations

import statistics

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .classify import COOKING, HEATER, WORKSHOP

FRIDGE_KIND = "fridge"
HEATER_KIND = "heater"
KINDS = (FRIDGE_KIND, HEATER_KIND)

# ---------------------------------------------------------------- the bar
# Shared. Evidence is the detector's own "a real repeating load" score
# (`Pair.evidence`); 0.7 is the naming page's bar (`DEFAULT_MIN_EVIDENCE`),
# and the hand-named loads that are fridges or heaters at Home all sit above it
# (Mansarda's fridge and freezer 0.85 / 0.71) while Kozolec's fridges, split by
# the detector over dozens of pairs, sit at 0.5-0.67 and so are NOT
# named automatically (the plan says so).
MIN_EVIDENCE = 0.7
MIN_DAYS_ACTIVE = 3            # weekdays the load has energy on; ten days of history, so ~ days seen

# A fridge: a compressor cycling, one phase, a level that does not change.
FRIDGE_PHASES = 1
FRIDGE_WATTS = (30.0, 400.0)       # Kozolec's two (40-75 W), Home's kitchen fridge 65 W, Mansarda's 47 and 66 W, Andrej's 72 W
FRIDGE_RUN_S = (360.0, 5400.0)     # runs of 7-90 min: Andrej 7.5 min, Mansarda 19-22 min, Kozolec's median 29 min
FRIDGE_PERIOD_S = (600.0, 10800.0) # start to start, 10 min - 3 h: Andrej 21 min, Mansarda 41-90 min
FRIDGE_DUTY = (0.1, 0.85)          # run / period
FRIDGE_MIN_RUNS = 40               # a day or two of a fridge is 15-30 cycles; ten days is hundreds
FRIDGE_MIN_PER_DAY = 6.0           # cycles a day while it is seen (needs a day or more of span)
FRIDGE_MIN_BUSY_HOURS = 6          # hours of the day with real energy: a compressor does not run in one burst
FRIDGE_MAX_LEVELS = 1.6            # one level (a washing programme or a heater with two stages is not a compressor)
FRIDGE_MAX_JITTER = 0.6            # interval_mad / interval, where known (Mansarda 0.19-0.45)

# A heater: the classifier's own guess, its evidence and a repeated size.
HEATER_MIN_CONFIDENCE = 0.6        # of a 0.85 ceiling: pf >= 0.93 trusted, a steady level, 80 W - 20 kW
HEATER_MIN_WATTS = 500.0           # under it a "heater" is a chart of small steps (Home: dozens at 100-300 W)
HEATER_MIN_RUNS = 8                # Le Hottie's smallest named piece has 5 runs; the bar asks for 8
HEATER_MAX_LEVELS = 1.5
HEATER_MIN_SPAN_DAYS = 5.0         # first to last sighting: Andrej's night-time pulses span 2.2 days, Le Hottie's 6.5 (the best piece)
HEATER_NOT = (COOKING, WORKSHOP)   # a kettle or an oven is a heating element too, and "Heater 1" would be wrong

# Hysteresis. The load is checked once an hour; a day counts once.
DAYS_TO_NAME = 3                   # distinct days on which it cleared the bar before it is named
DAYS_TO_REVOKE = 7                 # consecutive days it has NOT cleared before its name is taken back
KEEP_DAYS = 30                     # how many past days a candidate remembers

# One device or two: look-alikes share a name. The detector splits one fridge
# over several pairs (Kozolec's two fridges over 30), so a second look-alike
# is never "Fridge 2" - only a load of another size or phase is.
SAME_WATTS = 0.25                  # within this share of the larger
TOMBSTONE_WATTS = 0.15             # an owner's removal covers a load this close in size...
TOMBSTONE_DURATION = 2.0           # ...and within this factor in duration


@dataclass(frozen=True)
class Facts:
    """What the recogniser reads of one pair. Optional fields may be None
    (the exported attribute does not carry them): a None skips its test."""
    ref: Tuple[str, int]
    phases: str
    watts: float
    duration_s: float
    interval_s: Optional[float]
    count: int
    span_days: Optional[float]
    evidence: float
    hour_wh: Sequence[float] = ()
    day_wh: Sequence[float] = ()
    level_count: Optional[float] = None
    interval_mad: Optional[float] = None
    guess_kind: Optional[str] = None
    guess_confidence: float = 0.0
    appliance: Optional[str] = None
    named: Optional[str] = None           # its name now, if any (an owner's, or ours)
    metered: bool = False                 # a metered device sits behind it: never touched
    power_mad: Optional[float] = None     # its watts' spread across sightings, per phase (Pair.power_mad) - INS-22's band
    noise: Optional[float] = None         # its phase's measured noise (PhaseState.noise) - INS-22's band


@dataclass(frozen=True)
class Verdict:
    kind: Optional[str]                   # FRIDGE_KIND, HEATER_KIND or None
    failed: Tuple[str, ...] = ()          # what stopped it (the nearest kind's failures), for the table
    nearest: Optional[str] = None


def busy_hours(hour_wh: Sequence[float]) -> int:
    """Hours of the day holding more than a quarter of an even share of the energy."""
    total = sum(hour_wh)
    return sum(1 for w in hour_wh if total > 0 and w > total / 96.0)


def days_active(day_wh: Sequence[float]) -> int:
    return sum(1 for w in day_wh if w > 0)


def fridge_failures(f: Facts) -> List[str]:
    out = []
    if len(set(f.phases)) != FRIDGE_PHASES:
        out.append("phases")
    if not FRIDGE_WATTS[0] <= f.watts <= FRIDGE_WATTS[1]:
        out.append("watts")
    if not FRIDGE_RUN_S[0] <= f.duration_s <= FRIDGE_RUN_S[1]:
        out.append("run length")
    if f.interval_s is None or not FRIDGE_PERIOD_S[0] <= f.interval_s <= FRIDGE_PERIOD_S[1]:
        out.append("period")
    elif not FRIDGE_DUTY[0] <= f.duration_s / f.interval_s <= FRIDGE_DUTY[1]:
        out.append("duty")
    if f.count < FRIDGE_MIN_RUNS:
        out.append("runs")
    if f.span_days is not None and f.span_days >= 1.0 and (f.count - 1) / f.span_days < FRIDGE_MIN_PER_DAY:
        out.append("cycles a day")
    if f.hour_wh and busy_hours(f.hour_wh) < FRIDGE_MIN_BUSY_HOURS:
        out.append("hours of the day")
    if f.level_count is not None and f.level_count >= FRIDGE_MAX_LEVELS:
        out.append("levels")
    if f.interval_mad is not None and f.interval_s and f.interval_mad / f.interval_s > FRIDGE_MAX_JITTER:
        out.append("irregular")
    if f.evidence < MIN_EVIDENCE:
        out.append("evidence")
    if f.day_wh and days_active(f.day_wh) < MIN_DAYS_ACTIVE:
        out.append("days")
    return out


def heater_failures(f: Facts) -> List[str]:
    out = []
    if f.guess_kind != HEATER:
        out.append("not a heating element")
    elif f.guess_confidence < HEATER_MIN_CONFIDENCE:
        out.append("guess confidence")
    if f.appliance in HEATER_NOT:
        out.append("appliance")
    if f.watts < HEATER_MIN_WATTS:
        out.append("watts")
    if f.count < HEATER_MIN_RUNS:
        out.append("runs")
    if f.level_count is not None and f.level_count >= HEATER_MAX_LEVELS:
        out.append("levels")
    if f.evidence < MIN_EVIDENCE:
        out.append("evidence")
    if f.span_days is not None and f.span_days < HEATER_MIN_SPAN_DAYS:
        out.append("days seen")
    return out


def recognise(f: Facts) -> Verdict:
    """The kind this load clears the bar for, or None - with what stopped the
    nearest kind (fewest failures), so a table can say why a load was left."""
    if f.metered:
        return Verdict(None, ("a metered device",), None)
    fridge, heater = fridge_failures(f), heater_failures(f)
    if not fridge:
        return Verdict(FRIDGE_KIND)
    if not heater:
        return Verdict(HEATER_KIND)
    near = FRIDGE_KIND if len(fridge) <= len(heater) else HEATER_KIND
    return Verdict(None, tuple(fridge if near == FRIDGE_KIND else heater), near)


# ---------------------------------------------------------------- hysteresis
@dataclass
class Candidate:
    kind: str
    days: List[str] = field(default_factory=list)       # ISO dates it cleared the bar on, oldest first
    missed: List[str] = field(default_factory=list)     # ISO dates it was checked and did not, since it last cleared
    descriptor: dict = field(default_factory=dict)      # phases, watts, duration_s - for tombstones and look-alikes

    def to_dict(self) -> dict:
        return {"kind": self.kind, "days": self.days, "missed": self.missed, "descriptor": self.descriptor}

    @classmethod
    def from_dict(cls, d: dict) -> "Candidate":
        return cls(d["kind"], list(d.get("days") or []), list(d.get("missed") or []), dict(d.get("descriptor") or {}))


def descriptor(f: Facts) -> dict:
    return {"phases": f.phases, "watts": round(f.watts, 1), "duration_s": round(f.duration_s, 1)}


def alike(a: dict, b: dict, watts: float = SAME_WATTS, duration: Optional[float] = None) -> bool:
    """Two descriptors of one phase set and size (and, if asked, length)."""
    if a.get("phases") != b.get("phases"):
        return False
    big = max(a["watts"], b["watts"], 1.0)
    if abs(a["watts"] - b["watts"]) / big > watts:
        return False
    if duration is not None:
        lo, hi = sorted((max(a["duration_s"], 1.0), max(b["duration_s"], 1.0)))
        return hi / lo <= duration
    return True


def tick(cands: Dict[str, Candidate], seen: Dict[str, Facts], day: str,
         judge: Callable[[Facts], Optional[str]] = lambda f: recognise(f).kind) -> Dict[str, Candidate]:
    """One check on ``day`` (ISO date): every candidate key in ``seen``
    (its Facts now) clears or misses; a day counts once, and clearing wins over
    missing on the same day. Keys not in ``seen`` (gone or named by someone
    else) are dropped. ``judge`` says what a load clears as (the recogniser's
    kind; a fragment join's ``join:<name>``, INS-22) - another answer starts the
    days again. Returns the new candidates; the input is not changed."""
    out: Dict[str, Candidate] = {}
    for key, f in seen.items():
        kind = judge(f)
        c = Candidate.from_dict(cands[key].to_dict()) if key in cands else None
        if kind is None and c is None:
            continue
        if c is None or (kind is not None and kind != c.kind):
            c = Candidate(kind) if kind else c
        if kind is not None:
            if day not in c.days:
                c.days = (c.days + [day])[-KEEP_DAYS:]
            c.missed = []                                  # a clear day ends a streak of misses
            c.descriptor = descriptor(f)
        elif day not in c.days and day not in c.missed:
            c.missed = (c.missed + [day])[-KEEP_DAYS:]
        out[key] = c
    return out


def ready(c: Candidate) -> bool:
    """Cleared the bar on enough distinct days."""
    return len(c.days) >= DAYS_TO_NAME


def lapsed(c: Candidate) -> bool:
    """Has not cleared for DAYS_TO_REVOKE days in a row (one bad day never revokes)."""
    return len(c.missed) >= DAYS_TO_REVOKE


# ---------------------------------------------------------------- names
@dataclass(frozen=True)
class Tombstone:
    """What the owner removed or renamed away: an auto-name is never made again for a load like it."""
    kind: str
    descriptor: dict
    name: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "descriptor": self.descriptor, "name": self.name}

    @classmethod
    def from_dict(cls, d: dict) -> "Tombstone":
        return cls(d["kind"], dict(d.get("descriptor") or {}), d.get("name") or "")


def buried(f: Facts, kind: str, tombs: Iterable[Tombstone]) -> bool:
    mine = descriptor(f)
    return any(t.kind == kind and alike(mine, t.descriptor, TOMBSTONE_WATTS, TOMBSTONE_DURATION) for t in tombs)


def next_name(pattern: str, taken: Iterable[str]) -> str:
    """``pattern`` ("Fridge {n}") with the lowest n not in ``taken`` (case and
    surrounding spaces ignored): never a name that is already someone's."""
    used = {(t or "").strip().casefold() for t in taken}
    n = 1
    while pattern.format(n=n).strip().casefold() in used:
        n += 1
    return pattern.format(n=n)


def name_for(f: Facts, kind: str, patterns: Dict[str, str], marks: Dict[str, dict], taken: Iterable[str]) -> str:
    """The name for a load about to be named: that of an auto-named look-alike
    of the same kind (the same device, split by the detector), else the next
    free number. ``marks`` is name -> {"kind", "descriptor"} of our own names."""
    mine = descriptor(f)
    for name, m in sorted(marks.items()):
        if m.get("kind") == kind and alike(mine, m.get("descriptor") or {}):
            return name
    return next_name(patterns[kind], taken)


def decide(facts: Dict[str, Facts], cands: Dict[str, Candidate], marks: Dict[str, dict], tombs: Sequence[Tombstone],
           patterns: Dict[str, str], taken: Iterable[str], owned: Sequence[Tuple[str, dict]] = (),
           fridge_word=lambda name: False) -> List[Tuple[str, str, str]]:
    """Who is named now: ``[(key, name, kind)]`` for each ready candidate that
    wears no name, is not buried and is not metered. A name an owner already
    gave is never in here (``Facts.named`` set), and the numbering sees the
    names handed out earlier in the same call."""
    taken = list(taken)
    marks = dict(marks)
    out = []
    for key in sorted(cands):
        c, f = cands[key], facts.get(key)
        if f is None or f.named or f.metered or not ready(c) or buried(f, c.kind, tombs) \
                or claimed(f, c.kind, owned, fridge_word):
            continue
        name = name_for(f, c.kind, patterns, marks, taken)
        marks[name] = {"kind": c.kind, "descriptor": c.descriptor}
        taken.append(name)
        out.append((key, name, c.kind))
    return out


# ---------------------------------------------------------------- joining a fragment (INS-22)
# The detector splits one fridge over several signatures (Kozolec's two over ~30, Andrej's over #72, #8, #37, #89);
# a piece that can only be part of a NAMED fridge takes its name, so its energy counts toward it (a name is a family).
JOIN_MADS = 3.0                    # the band: this many of the named fridge's power_mad, or the phase's noise if wider
                                   # (no ceiling in % of its watts: 10 / 15 / 20 % / none benched alike, 2026-12-02)
JOIN_MIN_RUNS = FRIDGE_MIN_RUNS // 4   # runs of the piece in the windows (the last DAYS_TO_NAME repaired days), none
                                   # of them with the fridge running


def overlaps(a: Sequence[Tuple[float, float]], b: Sequence[Tuple[float, float]]) -> int:
    """In how many pairs of their run windows two loads ran at once (Detector._overlaps's test, on windows)."""
    return sum(1 for s1, e1 in a for s2, e2 in b if s1 < e2 and s2 < e1)


def one_compressor_beside(mine: Sequence[Tuple[float, float]], its: Sequence[Tuple[float, float]]) -> bool:
    """Do the fridge's own run windows ``its`` show one compressor cycling, with ``mine`` filling its missing cycles?
    Measured on the windows, no new constant: its runs never overlap one another (one compressor cannot run twice
    at once - Kozolec's two fridges under one signature do); they repeat regularly, start to start (median absolute
    deviation over the median within FRIDGE_MAX_JITTER, the recogniser's own bar); at least JOIN_MIN_RUNS of the
    piece's runs fall between the fridge's first and last run (a piece only before or after it says nothing about
    running with it); and no more of them than the cycles missing from the fridge's runs (one compressor runs once a
    cycle, another load as often as it likes). A signature holding a small, scattered share of its fridge shows no
    cycle to fill (Home's kitchen fridge, grid sig 589 with 0.16 of its 1.18 kWh, took three other loads on the
    bench, 2026-12-02). Bench 2026-12-03 (Home replay; every pair of unnamed signatures with >= JOIN_MIN_RUNS windows
    on one meter and phase, within the band and never overlapping, one standing in as the named fridge - all of them
    other loads): 528 pairs (73.13 kWh) join on the overlap test alone, 4 (0.58 kWh) with this; a real ~65 W
    Mansarda compressor (Mansarda sigs 820 + 1018 + 1459) split at random into a named share and a piece of
    20-50 % joins in 147 of 173 splits."""
    its = sorted(its)
    if len(its) < 3 or any(b[0] < a[1] for a, b in zip(its, its[1:])):
        return False
    every = [b[0] - a[0] for a, b in zip(its, its[1:])]
    period = statistics.median(every)
    if period <= 0 or statistics.median([abs(x - period) for x in every]) / period > FRIDGE_MAX_JITTER:
        return False
    among = sum(1 for s, _ in mine if its[0][1] <= s and s < its[-1][0])
    # ...and no more of them than the cycles missing from the fridge's own run (a start-to-start of k cycles leaves
    # k - 1 for the piece): one compressor runs once a cycle, another load as often as it likes
    cycle = sorted(every)[len(every) // 4]            # its lower quartile: back-to-back runs, the share it holds whole
    missing = sum(max(0, round(x / cycle) - 1) for x in every)
    return JOIN_MIN_RUNS <= among <= missing


def join_band(n: Facts) -> float:
    """Watts a piece may differ from named fridge ``n``: its own spread, or its phase's noise where wider."""
    return max(JOIN_MADS * (n.power_mad or 0.0), n.noise or 0.0)


def join_target(f: Facts, named: Sequence[Tuple[str, Facts]], windows: Optional[Dict[str, List[Tuple[float, float]]]],
                tombs: Iterable[Tombstone] = ()) -> Optional[str]:
    """The named fridge or freezer ``f`` is a piece of, or None. ``named`` is (name, Facts) of every pair wearing a
    fridge's name (several per name: one name, one candidate); ``windows`` the run windows of ``f`` (by
    ``key_of(f.ref)``) and of each name (by name) - None skips the overlap test and counts the pair's runs instead
    (the bench's exports carry no windows).
    All of: ``f`` unnamed, not metered, not buried; the same meter and phases; watts within ``join_band``; at
    least JOIN_MIN_RUNS runs, none with the fridge, in among the fridge's own regular runs (``one_compressor_beside``);
    exactly one name passing (ambiguous - Kozolec's two fridges - joins neither). A heating element is never
    a candidate: HEATER_MIN_WATTS sits above every fridge's band."""
    if f.named or f.metered or buried(f, FRIDGE_KIND, tombs):
        return None
    mine = None if windows is None else windows.get(key_of(f.ref)) or []
    if (f.count if mine is None else len(mine)) < JOIN_MIN_RUNS:
        return None
    fits = set()
    for name, n in named:
        if n.ref[0] != f.ref[0] or n.phases != f.phases or abs(f.watts - n.watts) > join_band(n):
            continue
        # never ran at once - which says something only while the fridge itself ran (Home's kitchen fridge, its head
        # pair without a run in the last three days, took 11-15 pieces of other loads on the bench, 2026-12-02)
        # ...and the fridge's own runs one regular compressor, the piece's in among them (2026-12-03)
        if mine is not None and (len(windows.get(name) or []) < JOIN_MIN_RUNS or overlaps(mine, windows[name])
                                 or not one_compressor_beside(mine, windows[name])):
            continue
        fits.add(name)
    return fits.pop() if len(fits) == 1 else None


# ---------------------------------------------------------------- the Energy dashboard
def plan_dashboard(devices: Sequence[dict], wanted: Dict[str, str], added: Sequence[str],
                   declined: Sequence[str] = (), rates: Optional[Dict[str, str]] = None,
                   parents: Optional[Dict[str, str]] = None
                   ) -> Tuple[Optional[List[dict]], List[str], List[str]]:
    """The Energy dashboard's ``device_consumption`` as it should read.

    ``wanted`` is the energy statistic of each named load -> its name (``rates``: the
    power sensor of some of them, which the power Sankey needs; ``parents``: the
    statistic some sit under, ``included_in_stat`` - a meter's base load under its meter);
    ``added`` the statistics Load Insights put there before, ``declined`` those
    the owner took out again. Returns ``(new list or None when nothing changes,
    added, declined)``:

    * a wanted statistic that is not listed (by anyone) is appended as
      ``{"stat_consumption": stat, "name": name[, "stat_rate": power]}``; one already listed, by the
      owner or by us, is left alone - no duplicates;
    * a statistic in ``added`` that is no longer wanted is removed - only that
      entry, and only if it is still one of ours (a stat in ``added``);
    * a statistic in ``added`` that is wanted but no longer listed was taken
      out by the owner: it goes to ``declined`` and is never added again.
    Entries the owner made are never touched."""
    listed = {d.get("stat_consumption") for d in devices}
    added, declined = list(added), list(declined)
    new = list(devices)
    for stat in list(added):
        if stat not in wanted:
            new = [d for d in new if d.get("stat_consumption") != stat]
            added.remove(stat)
        elif stat not in listed:
            added.remove(stat)
            declined.append(stat)
    for i, d in enumerate(new):
        # one of ours whose meter is now known, or has changed: nested under it - never un-nested, so a parent
        # the owner set by hand on one of ours stays where it is when we know none
        stat = d.get("stat_consumption")
        if stat in added and stat in wanted and parents and parents.get(stat) and d.get("included_in_stat") != parents[stat]:
            new[i] = {**d, "included_in_stat": parents[stat]}
    for stat, name in sorted(wanted.items()):
        if stat in declined or any(d.get("stat_consumption") == stat for d in new):
            continue
        new.append({"stat_consumption": stat, "name": name, **({"stat_rate": rates[stat]} if rates and rates.get(stat) else {}),
                    **({"included_in_stat": parents[stat]} if parents and parents.get(stat) else {})})
        added.append(stat)
    declined = [s for s in dict.fromkeys(declined) if s in wanted]
    return (new if new != list(devices) else None), added, declined


# ---------------------------------------------------------------- reading a pair, and the owner's hand
def key_of(ref: Tuple[str, int]) -> str:
    return f"{ref[0]}#{ref[1]}"


def facts_of(ref: Tuple[str, int], pair, noise: Optional[float] = None) -> Facts:
    """The Facts of a ``Pair`` (duck-typed: this module imports no detector); ``noise`` its phase's."""
    g = pair.guess()
    return Facts(ref=ref, phases=pair.phases, watts=float(pair.watts), duration_s=float(pair.duration_s),
                 interval_s=pair.interval_s, count=pair.count, span_days=max(0.0, pair.last_seen - pair.first_seen) / 86400.0,
                 evidence=pair.evidence, hour_wh=list(pair.hour_wh), day_wh=list(pair.day_wh),
                 level_count=pair.level_count, interval_mad=pair.interval_mad, guess_kind=g.kind,
                 guess_confidence=g.confidence, appliance=g.appliance, named=pair.name,
                 power_mad=getattr(pair, "power_mad", None), noise=noise)


def reconcile(marks: Dict[str, dict], present: Iterable[str]) -> Tuple[Dict[str, dict], List[Tombstone]]:
    """Our names against the names the library holds now (``present``, those a
    reset is carrying included). A name of ours that nothing wears any more was
    removed, renamed away or forgotten by the owner: it leaves ``marks`` and a
    Tombstone is made, so it is never made again for a load like it."""
    here = {(n or "").strip().casefold() for n in present}
    kept, buried_ = {}, []
    for name, m in marks.items():
        if name.strip().casefold() in here:
            kept[name] = m
        else:
            buried_.append(Tombstone(m.get("kind", ""), dict(m.get("descriptor") or {}), name))
    return kept, buried_


def claimed(f: Facts, kind: str, owned: Iterable[Tuple[str, dict]], fridge_word) -> bool:
    """Does an owner-named load already stand for this one - the detector having
    split a load the owner named? ``owned`` is (name, descriptor) of every
    pair wearing a name that is not ours. A fridge is claimed by a
    fridge-worded name (``fridge_word(name)``) of the same phases and size; a
    heater by any owner-named load of the same phases and size (an element's
    power is exact)."""
    mine = descriptor(f)
    for name, d in owned:
        if not alike(mine, d):
            continue
        if kind == HEATER_KIND or fridge_word(name):
            return True
    return False


async def write_dashboard(manager, wanted: Dict[str, str], added: Sequence[str],
                          declined: Sequence[str], rates: Optional[Dict[str, str]] = None,
                          parents: Optional[Dict[str, str]] = None
                          ) -> Tuple[bool, List[str], List[str]]:
    """Read the dashboard's device list off ``manager`` (Home Assistant's
    EnergyManager, or anything with ``data`` and an async ``async_update``),
    plan it (``plan_dashboard``) and write the whole list once if it changes.
    Returns (written, added, declined). Nothing is written while the dashboard
    has no preferences at all (``data`` is None: never set up)."""
    if manager.data is None:
        return False, list(added), list(declined)
    new, added, declined = plan_dashboard(list(manager.data.get("device_consumption") or []), wanted, added, declined, rates,
                                          parents)
    if new is not None:
        await manager.async_update({"device_consumption": new})
    return new is not None, added, declined
