"""Pure, stdlib only: the inverter merge at the import (3.0.0, spec 4.3). Load Juggler and Load Insights each
described a site's inverters; one entry per physical inverter keeps one description when both give the same
house figure, row by row over the last days' 5-minute statistics."""
from __future__ import annotations

from typing import Callable, Optional

PHASES = "abc"
OUTPUT_KEYS = ("inverter_output_phase_a_entity_id", "inverter_output_phase_b_entity_id",
               "inverter_output_phase_c_entity_id")
INPUT_IS_GRID = "inverter_input_is_grid"
INSIGHTS_READINGS = "insights_readings"
MIN_ROWS = 288              # a day of 5-minute rows
TOLERANCE = 0.02            # mean |a - b| within 2 % of the house (a judgement, 2026-12-14)


def _outputs(description: dict) -> list[tuple[str, bool]]:
    """(entity id, is amps) of each phase's output reading."""
    out = []
    for p in PHASES:
        if description.get(f"power_{p}"):
            out.append((description[f"power_{p}"], False))
        elif description.get(f"current_{p}"):
            out.append((description[f"current_{p}"], True))
    if not out and description.get("power"):
        out.append((description["power"], False))
    return out


def house_rows(description: dict, stats: dict, grid_rows: dict, voltage: float) -> dict:
    """{row start: house W} by one description: its output alone when the house hangs off it (series - an
    input that is the grid), else the grid plus its output. A row missing any reading is left out."""
    outputs = _outputs(description)
    series = description.get("topology") == "series"
    if not outputs:
        return {}
    rows = set.intersection(*(set(stats.get(eid) or {}) for eid, _ in outputs))
    if not series:
        rows &= set(grid_rows)
    out = {}
    for t in rows:
        w = sum(stats[eid][t] * (voltage if amps else 1.0) for eid, amps in outputs)
        out[t] = w if series else w + grid_rows[t]
    return out


def agree(a: dict, b: dict) -> bool:
    common = set(a) & set(b)
    if len(common) < MIN_ROWS:
        return False
    house = sum(abs(a[t]) for t in common) / len(common)
    diff = sum(abs(a[t] - b[t]) for t in common) / len(common)
    return house > 0 and diff <= TOLERANCE * house


def pair(insights_inverters: list, inverter_entries: list, device_of: Callable) -> list:
    """Each Load Insights inverter with the inverter entry it describes: the only with the only, else by
    device; None where none matches."""
    if len(insights_inverters) == 1 and len(inverter_entries) == 1:
        return [(insights_inverters[0], inverter_entries[0])]
    by_device = {device_of(e): e for e in inverter_entries}
    return [(inv, by_device.get(inv.get("device")) if inv.get("device") else None) for inv in insights_inverters]


def same_point(options: dict, insights: dict) -> bool:
    """Both read the inverter's output from the same sensors (Home's SolarEdge)."""
    own = {options.get(k) for k in OUTPUT_KEYS} - {None, ""}
    return bool(own) and own == {eid for eid, _ in _outputs(insights)}


def apply_insights_description(options: dict, insights: dict) -> dict:
    """The entry's options with Load Insights' description as its output and topology (its own readings no
    longer kept apart)."""
    out = {k: v for k, v in options.items() if k != INSIGHTS_READINGS}
    for p, key in zip(PHASES, OUTPUT_KEYS):
        out[key] = insights.get(f"power_{p}") or insights.get(f"current_{p}")
    out[INPUT_IS_GRID] = insights.get("topology") == "series"
    return out


def description_of(options: dict, unit_of: Callable[[str], Optional[str]]) -> dict:
    """Load Juggler's description in Load Insights' shape, for house_rows."""
    d = {}
    for p, key in zip(PHASES, OUTPUT_KEYS):
        eid = options.get(key)
        if eid:
            d[f"{'current' if (unit_of(eid) or '').upper() in ('A', 'MA') else 'power'}_{p}"] = eid
    d["topology"] = "series" if options.get(INPUT_IS_GRID) else "parallel"
    return d
