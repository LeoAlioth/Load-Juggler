"""Periodic full charge (JUG-52, pure Python).

A battery that never reaches full loses its capacity reckoning: a Bluesun pack
at Sean's site warned of low capacity at a bank SOC of 15 % and cut out on
battery during an outage. Every ``every_days`` days the battery is taken to the
hub's Full SOC.

* Last full: the moment the battery SOC was last at or above Full SOC after
  staying there ``hold`` (default 60 min) without a break, so the BMS gets time
  to balance at the top (the engine stamps it every cycle that holds, and a hub
  sensor restores it across restarts). Until the hold is met the charge stays
  due and lifting, which keeps the slots at full.
* Due: ``every_days`` or more since the last full. The engine then runs the
  allocation on "full" as the battery target (``outage_window.precharge_target``),
  so Solar Only / Solar Priority loads wait and the battery takes the sun first.
* Lifting: still due at or after ``start_hour`` - the SOC slots go to full
  through the planned-outage pre-charge path. Once started it holds until the
  battery is full, past midnight too (the hour is "before the start" again
  then). Holding full for ``hold`` restamps the last full, which ends both.

This module only decides; the engine (hub_calculation._apply_full_charge) acts.
"""

from __future__ import annotations

from datetime import datetime, timedelta


def full_since_after(full_since: datetime | None, soc, full, now: datetime):
    """When the SOC reached ``full`` in the current unbroken stretch: kept while
    it stays at or above, ``now`` when it gets there, None below it."""
    if soc is None or full is None or soc < full:
        return None
    return full_since or now


def stamp_last_full(last_full: datetime | None, full_since: datetime | None,
                    now: datetime, hold: timedelta = timedelta(0)) -> datetime:
    """The last full charge after this cycle: ``now`` once the SOC has held full
    (``full_since``) for ``hold``; ``now`` too when there is no stamp yet (a new
    hub counts from the first time it is seen - it is not due at once); else
    unchanged."""
    if last_full is None or (full_since is not None and now - full_since >= hold):
        return now
    return last_full


def days_since(last_full: datetime, now: datetime) -> int:
    """Whole days since the last full charge (for the hub status)."""
    return max(int((now - last_full) / timedelta(days=1)), 0)


def full_charge_state(every_days, last_full, now, start_hour, lifting):
    """``(due, lifting)`` for this cycle.

    ``every_days`` 0 (or unset) is off. ``lifting`` in is the previous cycle's
    verdict: once on it stays on while due, whatever the hour.
    """
    if not every_days or every_days <= 0 or last_full is None:
        return False, False
    if now - last_full < timedelta(days=every_days):
        return False, False
    return True, bool(lifting) or now.hour >= int(start_hour or 0)


def grid_present(state) -> bool:
    """A grid-present sensor's verdict (JUG-53): only ``off`` / ``false`` say the
    grid is gone. Anything else - ``on``, ``true``, unavailable, unknown or no
    state at all - counts as present, so a dead sensor changes nothing."""
    return not (isinstance(state, str) and state.strip().lower() in ("off", "false"))


def full_charge_note(due, lifting, last_full, now):
    """The hub status text, or None: "Full charge running" while lifting,
    "Full charge due (last full N days ago)" while due and waiting."""
    if lifting:
        return "Full charge running"
    if due:
        return f"Full charge due (last full {days_since(last_full, now)} days ago)"
    return None
