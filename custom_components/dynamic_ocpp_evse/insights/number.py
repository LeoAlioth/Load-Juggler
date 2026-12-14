"""The SOC planning's three hand-set numbers as dashboard sliders (the owner, 2026-12-11).

Full SOC, the Top buffer and the Min SOC floor are options of the SOC planning page; each is also a
number entity here, so a dashboard can move it. A move writes the same option back, and the options
listener (``__init__._async_options_changed``) re-plans on the last refresh's inputs instead of reloading
the entry: the detector keeps running, and the Max / Min SOC move at once.
"""
from __future__ import annotations

from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (CONF_BATTERY_CAPACITY_ENTITY, CONF_PLAN_FULL_SOC, CONF_PLAN_FULL_SOC_ENTITY,
                    CONF_PLAN_MINIMUM_FLOOR, CONF_PLAN_TARGET_MARGIN, PLAN_DEFAULTS)
from .detection import base_load_entities
from ..energy_prefs import SiteModel
from .sensor import on_site

# (translation key, option, min, max): the options page's own ranges (config_flow._plan_fields)
from .runtime import detection_entry_id, is_forecasts

PLAN_NUMBERS = (
    ("plan_full_soc", CONF_PLAN_FULL_SOC, 50, 100),
    ("plan_top_buffer", CONF_PLAN_TARGET_MARGIN, 0, 50),
    ("plan_minimum_floor", CONF_PLAN_MINIMUM_FLOOR, 0, 100),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    # only where the planning sensors exist (sensor.async_setup_entry): a sun forecast and the pack's size
    if not is_forecasts(entry):
        return
    site = SiteModel.from_prefs((await async_get_manager(hass)).data,
                                ignore=base_load_entities(hass, detection_entry_id(hass, entry) or ""))
    if site.solar_forecast_entries and (site.battery_capacity_kwh or entry.options.get(CONF_BATTERY_CAPACITY_ENTITY)):
        add([PlanNumber(entry, *n) for n in PLAN_NUMBERS])


class PlanNumber(NumberEntity):
    """One SOC planning option, in % of the pack."""

    _attr_should_poll = False
    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ConfigEntry, key: str, option: str, low: float, high: float) -> None:
        on_site(self, entry, key)
        self._entry, self._option = entry, option
        self._attr_native_min_value, self._attr_native_max_value = low, high

    @property
    def native_value(self) -> float:
        return float(self._entry.options.get(self._option, PLAN_DEFAULTS[self._option]))

    @property
    def extra_state_attributes(self):
        # Full SOC: a full SOC entity set on the options page takes over from this number
        if self._option == CONF_PLAN_FULL_SOC and self._entry.options.get(CONF_PLAN_FULL_SOC_ENTITY):
            return {"overridden_by": self._entry.options[CONF_PLAN_FULL_SOC_ENTITY]}
        return None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._entry.add_update_listener(self._options_changed))

    async def _options_changed(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        self.hass.config_entries.async_update_entry(self._entry, options={**self._entry.options, self._option: round(value)})
