"""Config-entry relationship lookups (hub ↔ loads / inverters / groups).

The integration's entries form a tree: one hub entry per site, with load,
inverter and circuit-group entries pointing at it via ``CONF_HUB_ENTRY_ID``.
These helpers are the single place that walks that tree, for anything that
needs "the hub of this load" or "the inverters of this hub".

Deliberately free of any runtime ``homeassistant`` import - the HA types are
annotations only, under ``TYPE_CHECKING``. That is what lets this module live
outside the package root: it used to sit in ``__init__.py``, where every
caller in ``engine/``, ``entities/`` and ``config_flow.py`` had to defer its
import to function scope to dodge the circular dependency back through the
HA-importing package root.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .const import (
    CONF_ENTITY_ID,
    CONF_HUB_ENTRY_ID,
    DOMAIN,
    ENTRY_TYPE,
    ENTRY_TYPE_GROUP,
    ENTRY_TYPE_INVERTER,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


def own_entity_id(hass: HomeAssistant, entry: ConfigEntry, platform: str, suffix: str) -> str | None:
    """The entity_id of one of ``entry``'s own entities - its unique_id is the
    entry's entity-id prefix plus ``suffix`` - or None."""
    from homeassistant.helpers import entity_registry as er

    return er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.data.get(CONF_ENTITY_ID)}{suffix}"
    )


def get_hub_for_load(hass: HomeAssistant, load_entry_id: str) -> ConfigEntry | None:
    """Get the hub config entry for a load."""
    load_data = hass.data[DOMAIN]["loads"].get(load_entry_id)
    if not load_data:
        return None

    hub_entry_id = load_data.get("hub_entry_id")
    hub_data = hass.data[DOMAIN]["hubs"].get(hub_entry_id)
    if not hub_data:
        return None

    return hub_data.get("entry")


def get_loads_for_hub(hass: HomeAssistant, hub_entry_id: str) -> list[ConfigEntry]:
    """Get all load config entries for a hub."""
    hub_data = hass.data[DOMAIN]["hubs"].get(hub_entry_id)
    if not hub_data:
        return []

    loads = []
    for load_entry_id in hub_data.get("loads", []):
        load_data = hass.data[DOMAIN]["loads"].get(load_entry_id)
        if load_data:
            loads.append(load_data.get("entry"))

    return loads


def _children_of_hub(hass: HomeAssistant, hub_entry_id: str, entry_type: str) -> list[ConfigEntry]:
    """Config entries of one type linked to a hub, ordered by entry_id.

    Resolved from the config-entry registry rather than the hub's runtime
    child lists. Those lists are rebuilt empty every time the hub reloads and
    are only refilled by children that set up afterwards, so a hub reload
    (adding an inverter schedules one) would silently drop already-loaded
    children from the site until the next restart - an inverter vanishing
    from the fleet takes its capacity with it. Config is config: read it from
    the entries themselves. Disabled entries are excluded, since HA never
    sets them up and they represent hardware the user switched off.
    """
    return sorted(
        (
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.data.get(ENTRY_TYPE) == entry_type
            and entry.data.get(CONF_HUB_ENTRY_ID) == hub_entry_id
            and entry.disabled_by is None
        ),
        key=lambda entry: entry.entry_id,
    )


def get_inverters_for_hub(
    hass: HomeAssistant, hub_entry_id: str, include_readings_only: bool = False
) -> list[ConfigEntry]:
    """Get all inverter config entries for a hub, in a deterministic order.

    Sorted by entry_id - per-inverter runtime keys (EMA smoothing state,
    result attribution) rely on a stable iteration order. A readings-only
    inverter (3.0.0) is Load Insights' alone: load control never sees it.
    """
    from .const import CONF_INVERTER_READINGS_ONLY
    from .helpers import get_entry_value

    return [
        inv for inv in _children_of_hub(hass, hub_entry_id, ENTRY_TYPE_INVERTER)
        if include_readings_only or not get_entry_value(inv, CONF_INVERTER_READINGS_ONLY, False)
    ]


def get_groups_for_hub(hass: HomeAssistant, hub_entry_id: str) -> list[ConfigEntry]:
    """Get all circuit group config entries for a hub."""
    return _children_of_hub(hass, hub_entry_id, ENTRY_TYPE_GROUP)


def follow_renames(value, renames: dict):
    """``value`` - an entry's data or options - with every string that IS a
    renamed entity id, key or value, swapped for its new id. Home Assistant
    moves an entity's history on a rename but not the settings that name it:
    after the owner's renames of 2026-09-28 the well pump's switch, the plugs and
    the meters here pointed at entities that no longer existed."""
    if isinstance(value, str):
        return renames.get(value, value)
    if isinstance(value, list):
        return [follow_renames(v, renames) for v in value]
    if isinstance(value, tuple):
        return tuple(follow_renames(v, renames) for v in value)
    if isinstance(value, dict):
        return {follow_renames(k, renames): follow_renames(v, renames) for k, v in value.items()}
    return value


def hub_has_control(hass: HomeAssistant, hub_entry_id: str) -> bool:
    """Whether the hub has anything to control (3.0.0): a load, or an inverter whose battery it
    controls. Without one it is a site entry only - no control cycle, no control entities."""
    from .const import CONF_INVERTER_FEATURES, ENTRY_TYPE_LOAD, INVERTER_FEATURE_BATTERY_CONTROL
    from .helpers import get_entry_value

    if _children_of_hub(hass, hub_entry_id, ENTRY_TYPE_LOAD):
        return True
    return any(
        INVERTER_FEATURE_BATTERY_CONTROL in (get_entry_value(inv, CONF_INVERTER_FEATURES, None) or [])
        for inv in get_inverters_for_hub(hass, hub_entry_id)
    )
