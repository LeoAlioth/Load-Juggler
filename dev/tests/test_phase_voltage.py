"""A grid or inverter phase read in watts is turned into amps with ITS phase's
measured voltage (JUG-51): the third site's phase B sagged to ~216 V under a
one-phase charge, the fixed 230 V read it 1.3 A low, and the charger was
permitted that much over the 20 A breaker (B up to 21.18 A on 2026-12-01)."""

from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse.engine import readers

W = {"unit_of_measurement": "W", "device_class": "power"}
V = {"unit_of_measurement": "V", "device_class": "voltage"}


def _meter(hass, names):
    """A device with sensors ``names`` (entity object ids) on it."""
    entry = MockConfigEntry(domain="solaredge_modbus")
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("x", "m1")})
    reg = er.async_get(hass)
    for n in names:
        reg.async_get_or_create("sensor", "solaredge_modbus", n, suggested_object_id=n,
                                device_id=dev.id, config_entry=entry,
                                original_device_class="voltage" if "voltage" in n else "power")


async def test_a_power_phase_is_divided_by_its_own_measured_voltage(hass):
    readers._VOLTS_FOR.clear()
    _meter(hass, [f"m1_ac_power_{p}" for p in "abc"] + [f"m1_ac_voltage_{p}" for p in "abc"])
    hass.states.async_set("sensor.m1_ac_power_b", "4520", W)          # 1 Dec 19:30 UTC, phase B
    hass.states.async_set("sensor.m1_ac_voltage_b", "215.8", V)
    hass.states.async_set("sensor.m1_ac_voltage_a", "231.0", V)
    amps = readers._read_signed_amps(hass, "sensor.m1_ac_power_b", 230.0)
    assert abs(amps - 4520 / 215.8) < 0.01, amps                     # 20.95 A, the meter's - not 19.65
    assert readers.phase_voltage_entity(hass, "sensor.m1_ac_power_b") == "sensor.m1_ac_voltage_b"


async def test_the_fixed_voltage_stands_in_for_a_missing_or_implausible_one(hass):
    readers._VOLTS_FOR.clear()
    _meter(hass, ["m1_ac_power_a", "m1_ac_voltage_a"])
    hass.states.async_set("sensor.m1_ac_power_a", "2300", W)
    hass.states.async_set("sensor.m1_ac_voltage_a", "unavailable", V)
    assert abs(readers._read_signed_amps(hass, "sensor.m1_ac_power_a", 230.0) - 10.0) < 1e-9
    hass.states.async_set("sensor.m1_ac_voltage_a", "12.0", V)          # a glitch
    assert abs(readers._read_signed_amps(hass, "sensor.m1_ac_power_a", 230.0) - 10.0) < 1e-9


async def test_a_dc_voltage_on_the_device_is_never_the_phase_voltage(hass):
    readers._VOLTS_FOR.clear()
    _meter(hass, ["gx_device_consumption_power_l1", "gx_device_dc_battery_voltage"])   # Kozolec's GX
    hass.states.async_set("sensor.gx_device_consumption_power_l1", "2300", W)
    hass.states.async_set("sensor.gx_device_dc_battery_voltage", "52.4", V)
    assert readers.phase_voltage_entity(hass, "sensor.gx_device_consumption_power_l1") is None
    assert abs(readers._read_signed_amps(hass, "sensor.gx_device_consumption_power_l1", 230.0) - 10.0) < 1e-9


async def test_a_one_phase_meter_uses_its_only_voltage_and_amps_are_left_alone(hass):
    readers._VOLTS_FOR.clear()
    _meter(hass, ["multiplus_input_power_l1", "multiplus_input_voltage"])
    hass.states.async_set("sensor.multiplus_input_power_l1", "1100", W)
    hass.states.async_set("sensor.multiplus_input_voltage", "220.0", V)
    assert abs(readers._read_signed_amps(hass, "sensor.multiplus_input_power_l1", 230.0) - 5.0) < 1e-9
    hass.states.async_set("sensor.ct_current_a", "-5.75", {"unit_of_measurement": "A"})
    assert readers._read_signed_amps(hass, "sensor.ct_current_a", 230.0) == -5.75
