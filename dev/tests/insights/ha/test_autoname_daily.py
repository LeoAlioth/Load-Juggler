"""INS-22: auto-naming runs over the daily repair, not on the hour - once per repaired day, a restart never repeating
one - and a piece of a named fridge joins it through the same hysteresis and rename, the owner's undo a tombstone.
Runs AutoNamer on stand-ins, without Home Assistant running."""
import asyncio
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
from custom_components.dynamic_ocpp_evse.insights.autonaming import AutoNamer  # noqa: E402
from custom_components.dynamic_ocpp_evse.insights.core import autoname as A  # noqa: E402

DAY = 86400.0
T0 = 1_789_000_000.0 // DAY * DAY


class Store:
    def __init__(self):
        self.data = None

    async def async_load(self):
        return self.data

    async def async_save(self, data):
        self.data = data


def namer(fleet, store=None):
    n = object.__new__(AutoNamer)
    n._runner = NS(enabled=True, refiling=False, caught_up=True, fleet=fleet, config={})
    n._store = store or Store()
    n.cands, n.marks, n.tombs, n.added, n.declined = {}, {}, [], [], []
    n.repaired_to, n.join_cands, n.joins = None, {}, {}
    n.days = []

    async def name(today):
        n.days.append(today)
        return False

    async def dashboard():
        return False
    n._name, n._dashboard = name, dashboard
    return n


def test_no_check_between_repairs_one_after_each_and_a_restart_repeats_none():
    fleet = NS(_repaired_to=None)
    n = namer(fleet)
    asyncio.run(n.async_check())
    assert n.days == []                                   # nothing repaired yet
    fleet._repaired_to = T0
    asyncio.run(n.async_check())
    asyncio.run(n.async_check())                          # the next hour: the same day, no check
    assert len(n.days) == 1
    fleet._repaired_to = T0 + 2 * DAY                     # a catch-up of two days: one check, the last day
    asyncio.run(n.async_check())
    assert len(n.days) == 2 and n.days[0] != n.days[1]
    again = namer(fleet, n._store)                        # a restart: loaded from the store
    asyncio.run(again.async_load())
    asyncio.run(again.async_check())
    assert again.days == [] and again.repaired_to == T0 + 2 * DAY


def _pair(id, watts, name=None, count=40, signature=0, day_wh=(100.0,) * 7):
    g = NS(kind=None, confidence=0.0, appliance=None)
    return NS(id=id, phases="a", watts=watts, duration_s=480.0, interval_s=1260.0, count=count, first_seen=0.0,
              last_seen=9 * DAY, evidence=0.6, hour_wh=[1.0] * 24, day_wh=list(day_wh), level_count=1.0,
              interval_mad=None, name=name, guess=lambda: g, power_mad=1.5, signature=signature)


def test_a_piece_joins_the_named_fridge_after_three_repaired_days_and_the_owners_undo_buries_it():
    fridge = _pair(72, 72.0, name="Hladilnik", count=106, signature=1)
    piece = _pair(89, 69.0, count=11, signature=2, day_wh=(10.0,) * 7)
    det = NS(pairs=[fridge, piece], phases={"a": NS(noise=5.0)},
             # one compressor: the piece holds every tenth cycle up to the 100th, the fridge's signature the rest
             day_windows={1: [(k * 1260.0, k * 1260.0 + 450.0) for k in range(300) if k % 10 or k > 100],
                          2: [(k * 1260.0 + 10.0, k * 1260.0 + 440.0) for k in range(0, 110, 10)]})
    fleet = NS(detectors=lambda: [("", det)], _det=lambda m: det,
               pair=lambda ref: next((p for p in det.pairs if p.id == ref[1]), None))
    renamed = []

    async def rename(ref, name):
        renamed.append((ref, name))
        fleet.pair(ref).name = name
        return True
    n = namer(fleet)
    n._runner.async_rename = rename
    n._join = AutoNamer._join.__get__(n)
    n._owner_names = AutoNamer._owner_names.__get__(n)
    n._noise = AutoNamer._noise.__get__(n)
    rows = [(("", 89), piece)]
    for day in ("2026-12-01", "2026-12-02"):
        assert not asyncio.run(n._join(rows, day))
    assert renamed == [] and n.join_cands["#89"].kind == "join:Hladilnik"
    assert asyncio.run(n._join(rows, "2026-12-03"))
    assert renamed == [(("", 89), "Hladilnik")] and "#89" in n.joins and n.join_cands == {}
    piece.name = None                                     # the owner takes it off again
    assert asyncio.run(n._join(rows, "2026-12-04"))
    assert n.joins == {} and [t.name for t in n.tombs] == ["Hladilnik"]
    for day in ("2026-12-05", "2026-12-06", "2026-12-07", "2026-12-08"):
        asyncio.run(n._join(rows, day))
    assert renamed == [(("", 89), "Hladilnik")]          # never joined again
    assert A.buried(A.facts_of(("", 89), piece), A.FRIDGE_KIND, n.tombs)


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"OK - 0 failure(s)" if not failed else f"FAILED - {failed} failure(s)")
    sys.exit(1 if failed else 0)
