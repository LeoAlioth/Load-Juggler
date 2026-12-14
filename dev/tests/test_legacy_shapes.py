"""The 2.x settings shapes (legacy/): what the import (3.0.0) runs on an old entry before it becomes a
load_juggler one. Load Juggler's 2.x migration chain, unchanged, then to_v3; Load Insights' options upgraded and
split between the hub, its inverters and the two parts."""

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse import async_migrate_entry
from custom_components.dynamic_ocpp_evse.const import DOMAIN
from custom_components.dynamic_ocpp_evse.insights import const as IC
from custom_components.dynamic_ocpp_evse.legacy import insights, juggler


def _old(hass, data, options, minor):
    e = MockConfigEntry(domain="dynamic_ocpp_evse", version=2, minor_version=minor, data=data, options=options)
    e.add_to_hass(hass)
    return e


async def test_a_minor_3_hub_reaches_the_12_shape(hass):
    e = _old(hass, {"entry_type": "hub", "entity_id": "hub", "phase_a_current_entity_id": "sensor.ct_a"},
             {"excess_export_threshold": 4000}, 3)
    await juggler.async_upgrade(hass, e)
    assert (e.version, e.minor_version) == (2, 12)
    assert e.options["grid_export_limit"] == 4500 and "excess_export_threshold" not in e.options


async def test_a_charger_entry_becomes_a_load(hass):
    e = _old(hass, {"entry_type": "charger", "charger_priority": 2}, {}, 4)
    await juggler.async_upgrade(hass, e)
    assert e.data["entry_type"] == "load" and e.data["load_priority"] == 2 and "charger_priority" not in e.data


async def test_upgrade_is_idempotent_at_12(hass):
    e = _old(hass, {"entry_type": "hub", "entity_id": "hub"}, {"grid_export_limit": 0}, 12)
    before = (dict(e.data), dict(e.options))
    await juggler.async_upgrade(hass, e)
    assert (dict(e.data), dict(e.options)) == before


def test_a_hub_with_cts_is_grid_tied():
    _, opts = juggler.to_v3({"entry_type": "hub", "phase_a_current_entity_id": "sensor.ct_a"}, {})
    assert opts["site_type"] == "grid_tied"


def test_a_hub_without_cts_is_off_grid():
    _, opts = juggler.to_v3({"entry_type": "hub"}, {})
    assert opts["site_type"] == "off_grid"


def test_a_generator_hub_is_off_grid():   # Kozolec: phase A = generator current, grid_input_is_generator
    _, opts = juggler.to_v3({"entry_type": "hub", "phase_a_current_entity_id": "sensor.generator_current_l1"},
                            {"grid_input_is_generator": True})
    assert opts["site_type"] == "off_grid"


def test_a_load_passes_to_v3_unchanged():
    assert juggler.to_v3({"entry_type": "load"}, {"x": 1}) == ({"entry_type": "load"}, {"x": 1})


async def test_a_2x_entry_of_the_new_domain_migrates_to_3_1(hass):
    e = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, data={"entry_type": "hub", "entity_id": "hub"})
    e.add_to_hass(hass)
    assert await async_migrate_entry(hass, e)
    assert (e.version, e.minor_version) == (3, 1) and e.options["site_type"] == "off_grid"


async def test_a_newer_entry_is_refused(hass):
    e = MockConfigEntry(domain=DOMAIN, version=4, minor_version=1, data={"entry_type": "hub"})
    e.add_to_hass(hass)
    assert not await async_migrate_entry(hass, e)


def test_legacy_device_state_sensors_become_inputs():
    out = insights.upgrade({"device_state_sensors": {"sensor.washer_energy": ["binary_sensor.door"]}})
    assert "device_state_sensors" not in out and out["input_entities"] == ["binary_sensor.door"]


def test_split_puts_every_option_in_exactly_one_part():
    # every option Load Insights 0.5.x / dev stores, as in a site's diagnostics dump
    options = {v: f"<{v}>" for k, v in vars(IC).items() if k.startswith("CONF_") and isinstance(v, str)}
    options.pop(IC.CONF_NAME)
    parts = insights.split(options)
    assert parts.inverters == "<inverters>"
    seen = {}
    for name in ("detection", "forecasts"):
        for key in getattr(parts, name):
            assert key not in seen, (key, seen.get(key), name)
            seen[key] = name
    assert set(seen) | {IC.CONF_INVERTERS} >= set(options) - set(parts.dropped)
    assert set(parts.dropped) <= {k for k in options if k not in IC.DETECTION_KEYS | IC.FORECASTS_KEYS | IC.SITE_KEYS}


def test_a_hub_that_never_stored_a_breaker_keeps_the_2x_default():
    # 2.x fell back to the default; 3.0 hubs (with a site type) have none - the import must not change behaviour
    from custom_components.dynamic_ocpp_evse.const import DEFAULT_MAIN_BREAKER_RATING

    _, opts = juggler.to_v3({"entry_type": "hub"}, {})
    assert opts["main_breaker_rating"] == DEFAULT_MAIN_BREAKER_RATING
    _, opts = juggler.to_v3({"entry_type": "hub", "main_breaker_rating": 40}, {})
    assert "main_breaker_rating" not in opts
