"""Forecasts sit on the device of the sensor they forecast (3.0.0, async_entity_id_to_device, as Home
Assistant's own helpers do); our own device only where that sensor has none. Part devices hang under the hub's."""

from types import SimpleNamespace

from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import Entity
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse.const import (
    CONF_ENTITY_ID, CONF_HUB_ENTRY_ID, CONF_NAME, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_FORECASTS, ENTRY_TYPE_HUB,
)
from custom_components.dynamic_ocpp_evse.insights.detection import RuntimeData
from custom_components.dynamic_ocpp_evse.insights.runtime import site_of
from custom_components.dynamic_ocpp_evse.insights.sensor import attach_to_source, part_device_info


def _entries(hass):
    hub = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title="Hub",
                          data={CONF_NAME: "Hub", CONF_ENTITY_ID: "hub", ENTRY_TYPE: ENTRY_TYPE_HUB})
    hub.add_to_hass(hass)
    part = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title="Forecasts",
                           data={ENTRY_TYPE: ENTRY_TYPE_FORECASTS, CONF_HUB_ENTRY_ID: hub.entry_id, CONF_NAME: "F"})
    part.add_to_hass(hass)
    part.runtime_data = RuntimeData(site_of(hass, hub.entry_id), "site-device")
    return hub, part


def _plug(hass):
    shelly = MockConfigEntry(domain="shelly")
    shelly.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=shelly.entry_id,
                                                    identifiers={("shelly", "plug")}, name="Shelly Plug S")
    er.async_get(hass).async_get_or_create("sensor", "shelly", "washer_energy", suggested_object_id="washer_energy",
                                           config_entry=shelly, device_id=device.id)
    return shelly, device


async def test_a_dashboard_device_forecast_is_on_the_plug_device(hass):
    _, part = _entries(hass)
    _, device = _plug(hass)
    entity = Entity()
    attach_to_source(hass, entity, "sensor.washer_energy", part, "load_Washer", "Washer", "Load")
    assert entity.device_entry.id == device.id
    assert getattr(entity, "_attr_device_info", None) is None


async def test_a_template_sensor_forecast_gets_a_device_of_its_own(hass):
    _, part = _entries(hass)
    hass.states.async_set("sensor.template_energy", "1")       # no registry entry, no device
    entity = Entity()
    attach_to_source(hass, entity, "sensor.template_energy", part, "load_Boiler", "Boiler", "Load")
    assert entity.device_entry is None
    info = entity._attr_device_info
    assert info["identifiers"] == {(DOMAIN, f"{part.entry_id}_load_Boiler")} and info["name"] == "Boiler"
    assert info["via_device_id"] == "site-device"


async def test_no_device_is_created_or_claimed_for_an_attached_forecast(hass):
    _, part = _entries(hass)
    shelly, device = _plug(hass)
    before = len(dr.async_get(hass).devices)
    attach_to_source(hass, Entity(), "sensor.washer_energy", part, "load_Washer", "Washer", "Load")
    assert len(dr.async_get(hass).devices) == before
    assert _device_entries(dr.async_get(hass).async_get(device.id)) == {shelly.entry_id}


async def test_a_named_load_forecast_is_on_its_detection_device(hass):
    hub, part = _entries(hass)
    detection = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title="Detection",
                                data={ENTRY_TYPE: "detection", CONF_HUB_ENTRY_ID: hub.entry_id, CONF_NAME: "D"})
    detection.add_to_hass(hass)
    load = dr.async_get(hass).async_get_or_create(config_entry_id=detection.entry_id,
                                                  identifiers={(DOMAIN, f"{detection.entry_id}_load_Fridge")},
                                                  name="Fridge")
    er.async_get(hass).async_get_or_create("sensor", DOMAIN, "fridge_energy_uid", suggested_object_id="fridge_energy",
                                           config_entry=detection, device_id=load.id)
    entity = Entity()
    attach_to_source(hass, entity, "sensor.fridge_energy", part, "load_Fridge", "Fridge", "Load")
    assert entity.device_entry.id == load.id


async def test_part_devices_hang_under_the_hub_device(hass):
    hub, part = _entries(hass)
    hub_device = dr.async_get(hass).async_get_or_create(config_entry_id=hub.entry_id,
                                                        identifiers={(DOMAIN, hub.entry_id)}, name="Hub")
    info = part_device_info(hass, part, "Forecasts")
    assert info["identifiers"] == {(DOMAIN, part.entry_id)} and info["via_device_id"] == hub_device.id
    assert info["manufacturer"] == "Load Juggler" and info["model"] == "Forecasts"
    assert "via_device_id" not in part_device_info(hass, SimpleNamespace(entry_id="x", data={}), "Forecasts")


async def test_an_entity_already_on_the_site_device_moves_to_the_plug_device(hass):
    """The per-device forecast is built on the site device first (on_site); a device_info left set wins over
    device_entry when the platform adds it, so the forecast stayed on the site device (Kozolec rehearsal)."""
    from homeassistant.helpers.device_registry import DeviceInfo

    _, part = _entries(hass)
    _, device = _plug(hass)
    entity = Entity()
    entity._attr_device_info = DeviceInfo(identifiers={(DOMAIN, part.entry_id)})
    attach_to_source(hass, entity, "sensor.washer_energy", part, "load_Washer", "Washer", "Load")
    assert entity.device_entry.id == device.id
    assert entity.device_info is None


def _device_entries(device):
    """A device's config entries on either Core: one since 2026.12 (config_entry_id), a set before."""
    if hasattr(type(device), "config_entry_id"):
        return {device.config_entry_id}
    return set(device.config_entries)
