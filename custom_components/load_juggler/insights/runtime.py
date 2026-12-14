"""How the two Insights parts find each other (3.0.0).

Load detection (a ``detection`` entry, its DetectionRunner) and the forecasts (a ``forecasts`` entry, its
InsightsCoordinator) are separate children of one hub. Each registers here, under its hub, and reads the
other through ``site_of`` - either may be missing, or loaded later. Kept in its own hass.data key rather
than the hub's bucket, which a hub reload rebuilds.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from ..const import CONF_HUB_ENTRY_ID, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS

SITES_KEY = "insights_sites"


@dataclass
class InsightsSite:
    detection: Any = None          # DetectionRunner of the hub's detection entry, None while not loaded
    forecasts: Any = None          # InsightsCoordinator of the hub's forecasts entry
    detection_entry: Any = None    # the ConfigEntry of each, while loaded
    forecasts_entry: Any = None


def site_of(hass, hub_entry_id: str) -> InsightsSite:
    return hass.data.setdefault(DOMAIN, {}).setdefault(SITES_KEY, {}).setdefault(hub_entry_id, InsightsSite())


def hub_of(entry) -> Optional[str]:
    return (getattr(entry, "data", None) or {}).get(CONF_HUB_ENTRY_ID)


def is_part(entry) -> bool:
    return (getattr(entry, "data", None) or {}).get(ENTRY_TYPE) in (ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS)


def site_options(hass, entry) -> dict:
    """The options a part reads: the hub's site keys, then the other part's, then its own (which win).
    A key the other part owns (detection reads the forecast inputs, the forecasts the detector layout)
    is found wherever it is stored."""
    hub_id = hub_of(entry)
    if hass is None or hub_id is None:
        return dict(getattr(entry, "options", None) or {})
    hub = hass.config_entries.async_get_entry(hub_id)
    site = site_of(hass, hub_id)
    out: dict = {}
    if hub is not None:
        from .const import SITE_KEYS
        out.update({k: v for k, v in (hub.options or {}).items() if k in SITE_KEYS})
    for other in (site.detection_entry, site.forecasts_entry):
        if other is not None and other is not entry:
            out.update(other.options or {})
    out.update(entry.options or {})
    return out


def is_forecasts(entry) -> bool:
    return (getattr(entry, "data", None) or {}).get(ENTRY_TYPE) == ENTRY_TYPE_FORECASTS


def detection_entry_id(hass, entry) -> Optional[str]:
    """The hub's detection part's entry id, whose base loads and named loads the forecasts read."""
    if not is_forecasts(entry):
        return entry.entry_id if entry is not None else None
    other = site_of(hass, hub_of(entry)).detection_entry if hub_of(entry) else None
    return other.entry_id if other is not None else None


def topology_of(input_is_grid: bool) -> str:
    """Load Juggler's inverter_input_is_grid as Load Insights' topology: an input that is the grid means
    the house hangs off the inverter's output alone (series), otherwise output and grid both feed it."""
    from .const import LAYOUT_PARALLEL, LAYOUT_SERIES

    return LAYOUT_SERIES if input_is_grid else LAYOUT_PARALLEL


def site_inverters(hass, hub_entry_id: str) -> list:
    """The hub's inverter entries in Load Insights' old dict shape: its own readings where the entry keeps
    them (CONF_INSIGHTS_READINGS), else built from the entry's output and input sensors (watts or amps by the
    sensor's unit), its topology and the device of its output, completed with the readings found beside them
    on that device. Readings-only inverters included."""
    from homeassistant.helpers import entity_registry as er

    from ..const import (
        CONF_INSIGHTS_READINGS, CONF_INVERTER_INPUT_IS_GRID, CONF_INVERTER_INPUT_PHASE_A_ENTITY_ID,
        CONF_INVERTER_INPUT_PHASE_B_ENTITY_ID, CONF_INVERTER_INPUT_PHASE_C_ENTITY_ID,
        CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID, CONF_INVERTER_OUTPUT_PHASE_B_ENTITY_ID,
        CONF_INVERTER_OUTPUT_PHASE_C_ENTITY_ID,
    )
    from ..helpers import get_entry_value
    from ..phases import match_meter_entities
    from ..registry import get_inverters_for_hub
    from .detection import device_rows

    def kind(eid: str) -> str:
        state = hass.states.get(eid)
        unit = (state.attributes.get("unit_of_measurement") if state else None) or ""
        return "current" if unit.upper() in ("A", "MA") else "power"

    registry = er.async_get(hass)
    out = []
    for inv in get_inverters_for_hub(hass, hub_entry_id, include_readings_only=True):
        own = get_entry_value(inv, CONF_INSIGHTS_READINGS, None)
        if own:
            out.append(dict(own))
            continue
        d: dict = {}
        for prefix, confs in (("", (CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID, CONF_INVERTER_OUTPUT_PHASE_B_ENTITY_ID,
                                    CONF_INVERTER_OUTPUT_PHASE_C_ENTITY_ID)),
                              ("in_", (CONF_INVERTER_INPUT_PHASE_A_ENTITY_ID, CONF_INVERTER_INPUT_PHASE_B_ENTITY_ID,
                                       CONF_INVERTER_INPUT_PHASE_C_ENTITY_ID))):
            for phase, conf in zip("abc", confs):
                eid = get_entry_value(inv, conf, None)
                if eid:
                    d[f"{prefix}{kind(eid)}_{phase}"] = eid
        if not d:
            continue
        outputs = [v for k, v in d.items() if not k.startswith("in_")]
        ent = registry.async_get((outputs or list(d.values()))[0])
        device = ent.device_id if ent is not None else None
        if device:
            for k, v in match_meter_entities(device_rows(hass, device), "load").items():
                d.setdefault(k, v)
        out.append({"device": device, **d,
                    "topology": topology_of(bool(get_entry_value(inv, CONF_INVERTER_INPUT_IS_GRID, False)))})
    return out


def inverters_of(hass, entry) -> list:
    """What a part reads as the site's inverters: the hub's inverter entries, else (an entry not yet moved
    to inverter entries) the old list under CONF_INVERTERS."""
    from .const import CONF_INVERTERS

    hub_id = hub_of(entry)
    found = site_inverters(hass, hub_id) if hass is not None and hub_id else []
    return found or list(site_options(hass, entry).get(CONF_INVERTERS) or [])
