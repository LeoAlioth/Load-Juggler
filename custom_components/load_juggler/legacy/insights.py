"""Load Insights' settings shapes (3.0.0): its options brought to the last shape, then split between the hub's
inverters and the two parts. The SOC planning renames and the charger seeding still run at every forecasts
part's setup (insights/__init__._migrate_plan): the seeding is ongoing, not a migration."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..insights.const import CONF_INVERTERS, DETECTION_KEYS, FORECASTS_KEYS
from ..insights.core.inputs import migrate_inputs


@dataclass
class InsightsSplit:
    inverters: list = field(default_factory=list)
    detection: dict = field(default_factory=dict)
    forecasts: dict = field(default_factory=dict)
    dropped: dict = field(default_factory=dict)       # keys no part owns: logged by the import, not kept


def upgrade(options: dict) -> dict:
    """The options in their last shape: the pre-2026-09-28 per-device state sensors as inputs."""
    return migrate_inputs(dict(options))


def split(options: dict) -> InsightsSplit:
    out = InsightsSplit(inverters=options.get(CONF_INVERTERS) or [])
    for key, value in options.items():
        if key == CONF_INVERTERS:
            continue
        target = out.detection if key in DETECTION_KEYS else out.forecasts if key in FORECASTS_KEYS else out.dropped
        target[key] = value
    return out
