"""The direct link (3.0.0, spec 4.5): a Load Juggler field that reads an Insights figure, left empty, reads the
hub's own Forecasts part while its toggle (``<field>_from_insights``) is on - on for new setups, off after the
update wherever the field was empty (owner, 2026-12-14: the update changes nothing). The figure's sensor is found
by its unique id, so a rename never breaks the link, and each reader keeps its own unit, attribute and
unavailability handling. A field that is set (a custom source) wins."""
from __future__ import annotations

from typing import Optional

from homeassistant.helpers import entity_registry as er

from ..const import (
    CONF_EARLY_RATE_ENTITY_ID, CONF_EARLY_ROOM_ENTITY_ID, CONF_FORECAST_EXCESS_FULL_ENTITY_ID, CONF_HUB_ENTRY_ID,
    CONF_PACING_ENERGY_ENTITY_ID, CONF_PACING_HORIZON_ENTITY_ID, CONF_SG_HOUSE_FORECAST_ENTITY_ID,
    CONF_SOC_LIMIT_NORMAL_ENTITY_ID, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_FORECASTS,
)
from ..helpers import get_entry_value

# field -> the Forecasts part's sensor key (unique id "<forecasts entry id>_<key>")
SITE_FIGURES = {
    CONF_SOC_LIMIT_NORMAL_ENTITY_ID: "max_soc",
    CONF_PACING_ENERGY_ENTITY_ID: "daily_excess",
    CONF_PACING_HORIZON_ENTITY_ID: "production_ends",
    CONF_FORECAST_EXCESS_FULL_ENTITY_ID: "next_full_charge",
    CONF_SG_HOUSE_FORECAST_ENTITY_ID: "consumption_forecast",
}
# field -> the suffix of the per-device sensor's unique id, found on the load's own devices
LOAD_FIGURES = {CONF_EARLY_ROOM_ENTITY_ID: "_room", CONF_EARLY_RATE_ENTITY_ID: "_rate"}
LINKED_FIELDS = (*SITE_FIGURES, *LOAD_FIGURES)
TOGGLE_SUFFIX = "_from_insights"


def toggle_key(conf_key: str) -> str:
    return f"{conf_key}{TOGGLE_SUFFIX}"


def links_off_where_empty(data: dict, options: dict) -> dict:
    """The 3.1 -> 3.2 step: every linked field empty in 2.x (the feature off) gets its toggle off."""
    out = dict(options)
    for key in LINKED_FIELDS:
        if toggle_key(key) not in out and not (options.get(key) or data.get(key)):
            out[toggle_key(key)] = False
    return out


def _forecasts_of(hass, entry):
    if getattr(hass, "config_entries", None) is None:      # a stand-in hass in the engine's unit tests
        return None
    hub_id = (getattr(entry, "data", None) or {}).get(CONF_HUB_ENTRY_ID) or getattr(entry, "entry_id", None)
    return next((e for e in hass.config_entries.async_entries(DOMAIN)
                 if e.data.get(ENTRY_TYPE) == ENTRY_TYPE_FORECASTS and e.data.get(CONF_HUB_ENTRY_ID) == hub_id), None)


def linked_entity(hass, entry, conf_key: str) -> Optional[str]:
    """The entity ``entry`` reads for ``conf_key``: the field when set, else the Forecasts part's sensor."""
    own = get_entry_value(entry, conf_key, None)
    if own or conf_key not in LINKED_FIELDS or not get_entry_value(entry, toggle_key(conf_key), True):
        return own or None
    forecasts = _forecasts_of(hass, entry)
    if forecasts is None:
        return None
    registry = er.async_get(hass)
    if conf_key in SITE_FIGURES:
        return registry.async_get_entity_id("sensor", DOMAIN, f"{forecasts.entry_id}_{SITE_FIGURES[conf_key]}")
    # a load's figure sits on the device of the sensor it forecasts (Task 8): the devices of the load's own entities
    devices = set()
    for value in list(entry.options.values()) + list(entry.data.values()):
        ent = registry.async_get(value) if isinstance(value, str) and "." in value else None
        if ent is not None and ent.device_id:
            devices.add(ent.device_id)
    suffix = LOAD_FIGURES[conf_key]
    return next((e.entity_id for e in er.async_entries_for_config_entry(registry, forecasts.entry_id)
                 if e.device_id in devices and e.unique_id.startswith(f"{forecasts.entry_id}_device_")
                 and e.unique_id.endswith(suffix)), None)
