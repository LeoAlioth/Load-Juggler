"""The Insights parts as children of the hub (3.0.0): load detection and forecasts, created through Load
Juggler's flow, each able to run without the other, finding each other through the hub."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse.const import (
    CONF_ENTITY_ID, CONF_GRID_METER_DEVICE, CONF_HUB_ENTRY_ID, CONF_NAME, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_DETECTION,
    ENTRY_TYPE_FORECASTS, ENTRY_TYPE_HUB,
)
from custom_components.dynamic_ocpp_evse.insights import const as IC
from custom_components.dynamic_ocpp_evse.insights.config_flow import DetectionOptionsFlow, ForecastsOptionsFlow
from custom_components.dynamic_ocpp_evse.insights.detection import RuntimeData, named_load_energy
from custom_components.dynamic_ocpp_evse.insights.runtime import site_of, site_options

HELPERS = "custom_components.dynamic_ocpp_evse.config_flow.helpers"
GRID = {"energy_sources": [{"type": "grid", "stat_energy_from": "sensor.imported"}]}


@pytest.fixture
def energy():
    state = {"prefs": GRID}

    async def get_manager(hass):
        return SimpleNamespace(data=state["prefs"])

    with patch(f"{HELPERS}.async_get_manager", get_manager):
        yield state


def _hub(hass, **options):
    hub = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title="Hub",
                          data={CONF_NAME: "Hub", CONF_ENTITY_ID: "hub", ENTRY_TYPE: ENTRY_TYPE_HUB}, options=options)
    hub.add_to_hass(hass)
    return hub


def _part(hass, hub, kind, **options):
    entry = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title=kind,
                            data={ENTRY_TYPE: kind, CONF_HUB_ENTRY_ID: hub.entry_id, CONF_NAME: kind}, options=options)
    entry.add_to_hass(hass)
    return entry


async def _choose(hass, kind):
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    return await flow.async_configure(result["flow_id"], {"setup_type": kind})


async def test_both_parts_are_offered_and_need_a_hub(hass, energy):
    def offered(result):
        return {o["value"] for o in result["data_schema"].schema["setup_type"].config["options"]}

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert offered(result) == {"hub"}
    _hub(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert {ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS} <= offered(result)


async def test_a_part_is_created_under_the_hub(hass, energy):
    hub = _hub(hass)
    result = await _choose(hass, ENTRY_TYPE_DETECTION)
    assert result["step_id"] == "insights_part"
    with patch("custom_components.dynamic_ocpp_evse.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_NAME: "Load detection"})
    assert result["type"] == "create_entry"
    assert result["data"] == {ENTRY_TYPE: ENTRY_TYPE_DETECTION, CONF_HUB_ENTRY_ID: hub.entry_id,
                              CONF_NAME: "Load detection"}


async def test_a_second_part_of_a_kind_aborts(hass, energy):
    hub = _hub(hass)
    _part(hass, hub, ENTRY_TYPE_DETECTION)
    result = await _choose(hass, ENTRY_TYPE_DETECTION)
    assert result["type"] == "abort" and result["reason"] == "already_configured_detection"
    result = await _choose(hass, ENTRY_TYPE_FORECASTS)
    assert result["step_id"] == "insights_part"


async def test_a_part_needs_an_energy_dashboard(hass, energy):
    _hub(hass)
    energy["prefs"] = None
    result = await _choose(hass, ENTRY_TYPE_FORECASTS)
    assert result["type"] == "abort" and result["reason"] == "no_energy_dashboard"


def test_options_pages_are_split():
    assert set(DetectionOptionsFlow.MENU) >= {"detection", "naming", "reset_detection"}
    assert set(ForecastsOptionsFlow.MENU) >= {"inputs", "input_links", "suggested_inputs", "plan", "solar", "heat"}
    assert not {"grid", "inverters"} & (set(DetectionOptionsFlow.MENU) | set(ForecastsOptionsFlow.MENU))


def test_every_option_key_belongs_to_exactly_one_part():
    # every top-level option of insights/const.py; CONF_NAME is entry data, the rest live inside CONF_DETECTION
    nested = {"grid_device", "device", "topology", "in_", "layout", "source_kind", "meter_wait_s", "single_device",
              "ignore_meters", "horizon_skip", "change_meters", "periodic_meters", "autoname", "autoname_dashboard",
              "base_load_meters", "base_load_phases", "name"}
    keys = {v for k, v in vars(IC).items() if k.startswith("CONF_") and isinstance(v, str)} - nested
    parts = (IC.DETECTION_KEYS, IC.FORECASTS_KEYS, IC.SITE_KEYS)
    for key in keys:
        assert sum(key in p for p in parts) == 1, key
    assert not (IC.DETECTION_KEYS & IC.FORECASTS_KEYS) and not (IC.SITE_KEYS & (IC.DETECTION_KEYS | IC.FORECASTS_KEYS))


async def test_forecasts_works_without_detection(hass):
    hub = _hub(hass)
    forecasts = _part(hass, hub, ENTRY_TYPE_FORECASTS, input_entities=["switch.x"])
    site = site_of(hass, hub.entry_id)
    site.forecasts_entry = forecasts
    forecasts.runtime_data = RuntimeData(site, "dev")
    assert forecasts.runtime_data.runner is None
    assert named_load_energy(hass, forecasts, "Fridge") is None
    assert site_options(hass, forecasts)["input_entities"] == ["switch.x"]


async def test_detection_works_without_forecasts(hass):
    hub = _hub(hass, inverters=[{"device": "inv"}])
    detection = _part(hass, hub, ENTRY_TYPE_DETECTION, detection={"power_a": "sensor.p"})
    site = site_of(hass, hub.entry_id)
    site.detection_entry = detection
    detection.runtime_data = RuntimeData(site, "dev")
    assert detection.runtime_data.coordinator is None
    opts = site_options(hass, detection)
    assert opts["detection"] == {"power_a": "sensor.p"} and opts["inverters"] == [{"device": "inv"}]
    assert "input_entities" not in opts


async def test_with_both_the_forecast_uses_the_named_loads(hass):
    from homeassistant.helpers import entity_registry as er
    from custom_components.dynamic_ocpp_evse.insights.detection import load_uid

    hub = _hub(hass)
    detection = _part(hass, hub, ENTRY_TYPE_DETECTION)
    forecasts = _part(hass, hub, ENTRY_TYPE_FORECASTS, input_entities=["switch.x"])
    site = site_of(hass, hub.entry_id)
    site.detection = SimpleNamespace(entry=detection, metered_device=lambda name: None)
    site.detection_entry, site.forecasts_entry = detection, forecasts
    forecasts.runtime_data = RuntimeData(site, "dev")
    er.async_get(hass).async_get_or_create("sensor", DOMAIN, load_uid(detection.entry_id, "energy", "Fridge"),
                                           suggested_object_id="fridge_energy")
    assert named_load_energy(hass, forecasts, "Fridge") == "sensor.fridge_energy"
    # and the detector reads the forecasts' inputs
    assert site_options(hass, detection)["input_entities"] == ["switch.x"]


async def test_insights_reads_the_grid_meter_from_the_hub(hass):
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    from custom_components.dynamic_ocpp_evse.insights.detection import hub_grid_readings

    source = MockConfigEntry(domain="meter")
    source.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=source.entry_id, identifiers={("meter", "m")},
                                                    name="Grid meter")
    for p in "abc":
        er.async_get(hass).async_get_or_create(
            "sensor", "meter", f"grid_power_{p}", suggested_object_id=f"grid_power_{p}", config_entry=source,
            device_id=device.id, original_device_class="power", unit_of_measurement="W")
        hass.states.async_set(f"sensor.grid_power_{p}", "1", {"unit_of_measurement": "W", "device_class": "power"})
    hub = _hub(hass, **{CONF_GRID_METER_DEVICE: device.id})
    detection = _part(hass, hub, ENTRY_TYPE_DETECTION)
    readings = hub_grid_readings(hass, detection)
    assert readings["grid_device"] == device.id
    assert {readings.get(f"grid_power_{p}") for p in "abc"} == {f"sensor.grid_power_{p}" for p in "abc"}
    assert hub_grid_readings(hass, _part(hass, _hub(hass), ENTRY_TYPE_DETECTION)) == {}


def test_home_assistant_finds_the_insights_platforms_at_the_top_level():
    # Home Assistant imports <integration>.energy and <integration>.repairs, never a subpackage
    from custom_components.dynamic_ocpp_evse import energy, repairs
    from custom_components.dynamic_ocpp_evse.insights import energy as ie, repairs as ir_

    assert energy.async_get_solar_forecast is ie.async_get_solar_forecast
    assert repairs.async_create_fix_flow is ir_.async_create_fix_flow


async def test_insights_services_are_under_load_juggler(hass):
    from custom_components.dynamic_ocpp_evse.insights import async_setup_component_parts

    await async_setup_component_parts(hass)
    for service in ("reset_detection", "name_load", "backfill_statistics", "profile_passes"):
        assert hass.services.has_service(DOMAIN, service), service


async def test_solar_forecast_platform_answers_for_the_forecasts_part(hass):
    from custom_components.dynamic_ocpp_evse.energy import async_get_solar_forecast

    hub = _hub(hass)
    forecasts = _part(hass, hub, ENTRY_TYPE_FORECASTS)
    site = site_of(hass, hub.entry_id)
    site.forecasts = SimpleNamespace(data=SimpleNamespace(solar=SimpleNamespace(hourly_kwh={3600: 1.5}),
                                                          solar_dashboard=None))
    forecasts.runtime_data = RuntimeData(site, "dev")
    assert await async_get_solar_forecast(hass, forecasts.entry_id) == {
        "wh_hours": {"1970-01-01T01:00:00+00:00": 1500}}
    assert await async_get_solar_forecast(hass, hub.entry_id) is None
