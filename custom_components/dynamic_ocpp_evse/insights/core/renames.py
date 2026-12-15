"""Following renamed entities through the Energy dashboard; the settings use registry.follow_renames.
No Home Assistant import.
"""
from __future__ import annotations

from typing import Optional

from ...registry import follow_renames  # one copy since 3.0.0


# The Energy dashboard's lists that name statistics - what
# EnergyManager.async_update takes.
ENERGY_PREF_KEYS = ("energy_sources", "device_consumption", "device_consumption_water")


def dashboard_renames(prefs: Optional[dict], renames: dict) -> tuple:
    """(the renames the Energy dashboard still names, each of its lists as
    following them leaves it - only the lists that change). Home Assistant
    moves a statistic on a rename but not the dashboard entry naming it, so
    the dashboard goes blank for that device (2026-09-29)."""
    lists = {k: (prefs or {})[k] for k in ENERGY_PREF_KEYS if k in (prefs or {})}
    named = {o: n for o, n in renames.items() if follow_renames(lists, {o: n}) != lists}
    moved = {k: follow_renames(v, named) for k, v in lists.items()}
    return named, {k: v for k, v in moved.items() if v != lists[k]}
