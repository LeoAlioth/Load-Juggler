"""Inverter entries carry Load Insights' readings (3.0.0): one entry per physical inverter, read by load
control and by Insights; a readings-only inverter is Insights' alone."""

from pytest_homeassistant_custom_component.common import MockConfigEntry
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.dynamic_ocpp_evse.const import (
    CONF_ENTITY_ID, CONF_HUB_ENTRY_ID, CONF_INSIGHTS_READINGS, CONF_INVERTER_INPUT_IS_GRID,
    CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID, CONF_INVERTER_OUTPUT_PHASE_B_ENTITY_ID,
    CONF_INVERTER_OUTPUT_PHASE_C_ENTITY_ID, CONF_INVERTER_READINGS_ONLY, CONF_NAME, DOMAIN, ENTRY_TYPE,
    ENTRY_TYPE_HUB, ENTRY_TYPE_INVERTER,
)
from custom_components.dynamic_ocpp_evse.insights.runtime import site_inverters, topology_of
from custom_components.dynamic_ocpp_evse.registry import get_inverters_for_hub

OUT = (CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID, CONF_INVERTER_OUTPUT_PHASE_B_ENTITY_ID,
       CONF_INVERTER_OUTPUT_PHASE_C_ENTITY_ID)


def _hub(hass):
    hub = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title="Hub",
                          data={CONF_NAME: "Hub", CONF_ENTITY_ID: "hub", ENTRY_TYPE: ENTRY_TYPE_HUB})
    hub.add_to_hass(hass)
    return hub


def _inverter(hass, hub, **options):
    inv = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title="Inverter",
                          data={ENTRY_TYPE: ENTRY_TYPE_INVERTER, CONF_HUB_ENTRY_ID: hub.entry_id}, options=options)
    inv.add_to_hass(hass)
    return inv


def _device(hass, name, readings):
    """A device with sensors ``(object_id, device_class, unit)``; returns its id."""
    source = MockConfigEntry(domain="vendor")
    source.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=source.entry_id, identifiers={("vendor", name)},
                                                    name=name)
    for object_id, cls, unit in readings:
        er.async_get(hass).async_get_or_create("sensor", "vendor", object_id, suggested_object_id=object_id,
                                               config_entry=source, device_id=device.id, original_device_class=cls,
                                               unit_of_measurement=unit)
        hass.states.async_set(f"sensor.{object_id}", "1", {"unit_of_measurement": unit, "device_class": cls})
    return device.id


def test_series_is_input_is_grid():
    assert topology_of(True) == "series" and topology_of(False) == "parallel"


async def test_readings_only_inverter_is_left_out_of_control(hass):
    hub = _hub(hass)
    control = _inverter(hass, hub, **{OUT[0]: "sensor.a"})
    _inverter(hass, hub, **{OUT[0]: "sensor.b", CONF_INVERTER_READINGS_ONLY: True})
    assert get_inverters_for_hub(hass, hub.entry_id) == [control]
    assert len(site_inverters(hass, hub.entry_id)) == 2


async def test_insights_reads_a_merged_inverter_in_its_old_shape(hass):
    # Home's SolarEdge: Load Juggler reads its per-phase currents; Insights finds the volts beside them
    device = _device(hass, "SolarEdge", [*((f"se_ac_current_{p}", "current", "A") for p in "abc"),
                                         *((f"se_ac_voltage_{p}", "voltage", "V") for p in "abc")])
    hub = _hub(hass)
    _inverter(hass, hub, **{c: f"sensor.se_ac_current_{p}" for c, p in zip(OUT, "abc")},
              **{CONF_INVERTER_INPUT_IS_GRID: False})
    [inv] = site_inverters(hass, hub.entry_id)
    assert inv["device"] == device and inv["topology"] == "parallel"
    assert inv["current_a"] == "sensor.se_ac_current_a" and inv["voltage_c"] == "sensor.se_ac_voltage_c"


async def test_insights_keeps_its_own_readings_when_they_differ(hass):
    # Sean's Deye: Load Juggler reads the load port, Insights the inverter output - until one is chosen
    hub = _hub(hass)
    own = {"device": "deye", "power_a": "sensor.deye_output_l1", "topology": "series"}
    _inverter(hass, hub, **{OUT[0]: "sensor.deye_load_l1", CONF_INSIGHTS_READINGS: own})
    assert site_inverters(hass, hub.entry_id) == [own]


async def _keep(hass, inv, which):
    flow = hass.config_entries.options
    result = await flow.async_init(inv.entry_id)
    assert "inverter_readings" in result["menu_options"]
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "inverter_readings"})
    return await flow.async_configure(result["flow_id"], {"keep": which})


async def test_choosing_one_description_drops_the_other_and_the_repair(hass, mock_setup):
    from homeassistant.helpers import issue_registry as ir

    hub = _hub(hass)
    own = {"device": "deye", "power_a": "sensor.deye_output_l1", "topology": "series"}
    juggler = _inverter(hass, hub, **{OUT[0]: "sensor.deye_load_l1", CONF_INSIGHTS_READINGS: own})
    insights = _inverter(hass, hub, **{OUT[0]: "sensor.deye_load_l1", CONF_INSIGHTS_READINGS: own})
    for inv in (juggler, insights):
        ir.async_create_issue(hass, DOMAIN, f"inverter_readings_differ_{inv.entry_id}", is_fixable=False,
                              severity=ir.IssueSeverity.WARNING, translation_key="inverter_readings_differ")

    await _keep(hass, juggler, "dynamic_ocpp_evse")
    assert CONF_INSIGHTS_READINGS not in juggler.options and juggler.options[OUT[0]] == "sensor.deye_load_l1"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{juggler.entry_id}") is None

    await _keep(hass, insights, "insights")
    assert CONF_INSIGHTS_READINGS not in insights.options
    assert insights.options[OUT[0]] == "sensor.deye_output_l1"
    assert insights.options[CONF_INVERTER_INPUT_IS_GRID] is True
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{insights.entry_id}") is None
