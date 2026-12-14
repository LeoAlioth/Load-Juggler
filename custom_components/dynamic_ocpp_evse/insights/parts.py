"""Which Insights part publishes an entity or owns a device, by the part of its unique id (or device key) after
the entry id - the table the import (3.0.0) sorts Load Insights' registry rows by."""
from __future__ import annotations

DETECTION_PREFIXES = ("load_", "baseload_")
DETECTION_KEYS = {"detected_loads", "signature_library", "unknown_load_power", "base_load", "reset_detection_button"}


def part_of(suffix: str) -> str:
    """"detection" for named loads (power, room, rate, energy, running), base loads, the detector's sensors and its
    reset button; "forecasts" for everything else (the site's forecasts, planning, solar, per-device and heat)."""
    return "detection" if suffix.startswith(DETECTION_PREFIXES) or suffix in DETECTION_KEYS else "forecasts"
