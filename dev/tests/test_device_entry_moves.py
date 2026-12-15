"""#57 M1: a device moves to another config entry in one call (new_config_entry_id) where Core has it; the separate
add_config_entry_id / remove_config_entry_id calls are deprecated and raise from Core 2027.8."""
from unittest.mock import patch

from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse.helpers import drop_device_entry, move_device_entry


async def test_a_device_moves_in_one_call(hass):
    old = MockConfigEntry(domain="dynamic_ocpp_evse"); old.add_to_hass(hass)
    new = MockConfigEntry(domain="dynamic_ocpp_evse"); new.add_to_hass(hass)
    devs = dr.async_get(hass)
    dev = devs.async_get_or_create(config_entry_id=old.entry_id, identifiers={("dynamic_ocpp_evse", "a")})
    calls = []
    real = devs.async_update_device

    def spy(device_id, **kw):
        calls.append(set(kw))
        return real(device_id, **kw)

    with patch.object(devs, "async_update_device", spy):
        move_device_entry(devs, dev.id, old.entry_id, new.entry_id, new_identifiers={("dynamic_ocpp_evse", "b")})
    assert not any(c & {"add_config_entry_id", "remove_config_entry_id"} for c in calls)
    moved = devs.async_get(dev.id)
    assert moved.identifiers == {("dynamic_ocpp_evse", "b")}
    assert new.entry_id in _device_entries(moved) and old.entry_id not in _device_entries(moved)


async def test_dropping_a_device_removes_it(hass):
    entry = MockConfigEntry(domain="dynamic_ocpp_evse"); entry.add_to_hass(hass)
    devs = dr.async_get(hass)
    dev = devs.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("dynamic_ocpp_evse", "x")})
    calls = []
    real = devs.async_update_device

    def spy(device_id, **kw):
        calls.append(set(kw))
        return real(device_id, **kw)

    with patch.object(devs, "async_update_device", spy):
        drop_device_entry(devs, devs.async_get(dev.id), entry.entry_id)
    assert not any("remove_config_entry_id" in c for c in calls)
    assert devs.async_get(dev.id) is None


def _device_entries(device):
    if hasattr(type(device), "config_entry_id"):
        return {device.config_entry_id}
    return set(device.config_entries)
