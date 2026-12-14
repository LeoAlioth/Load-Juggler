"""The import of the old dynamic_ocpp_evse / load_insights entries (3.0.0, spec 6.2 steps 1-3). The new entries'
setup is patched away, so only what the import creates is checked."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.load_juggler import migration
from custom_components.load_juggler.const import DOMAIN

OLD = "dynamic_ocpp_evse"


@pytest.fixture(autouse=True)
def _no_setup():
    async def nothing(hass):
        return SimpleNamespace(grid_import=[], grid_export=[], grid_power=[]), {}

    with patch("custom_components.load_juggler.async_setup_entry", return_value=True), \
         patch.object(migration, "_dashboard", nothing):
        yield


def _old(hass, domain, data, options=None, minor=12, version=2, **kw):
    e = MockConfigEntry(domain=domain, version=version, minor_version=minor, title=data.get("name", "x"),
                        data=data, options=options or {}, **kw)
    e.add_to_hass(hass)
    return e


def _new(hass):
    return {e.data["migrated_from"]["entry_id"]: e for e in hass.config_entries.async_entries(DOMAIN)
            if isinstance(e.data.get("migrated_from"), dict)}


def _two_hubs(hass):
    a = _old(hass, OLD, {"entry_type": "hub", "name": "A", "entity_id": "a"},
             {"phase_a_current_entity_id": "sensor.ct_a"})
    b = _old(hass, OLD, {"name": "B", "entity_id": "b"}, minor=3)          # no entry_type: a hub
    load = _old(hass, OLD, {"entry_type": "charger", "name": "EV", "hub_entry_id": b.entry_id,
                            "charger_priority": 1}, minor=4, unique_id=f"{OLD}_cp1")
    inv = _old(hass, OLD, {"entry_type": "inverter", "name": "Inv", "hub_entry_id": a.entry_id})
    return a, b, load, inv


async def test_one_new_entry_per_old_entry_in_order(hass):
    a, b, load, inv = _two_hubs(hass)
    order = [e.entry_id for e in migration.legacy_entries(hass)[0]]
    assert order[:2] == [a.entry_id, b.entry_id] and order[2:] == [load.entry_id, inv.entry_id]
    idmap = await migration.async_import_all(hass)
    assert set(idmap) == {a.entry_id, b.entry_id, load.entry_id, inv.entry_id}
    new = _new(hass)
    assert new[load.entry_id].data["entry_type"] == "load" and new[load.entry_id].data["load_priority"] == 1
    assert new[b.entry_id].options["site_type"] == "off_grid" and new[a.entry_id].options["site_type"] == "grid_tied"


async def test_each_child_points_at_its_own_hubs_new_entry(hass):
    a, b, load, inv = _two_hubs(hass)
    idmap = await migration.async_import_all(hass)
    new = _new(hass)
    assert new[load.entry_id].data["hub_entry_id"] == idmap[b.entry_id]
    assert new[inv.entry_id].data["hub_entry_id"] == idmap[a.entry_id]


async def test_a_discovered_charger_keeps_its_unique_id_in_the_new_domain(hass):
    _, _, load, _ = _two_hubs(hass)
    await migration.async_import_all(hass)
    assert _new(hass)[load.entry_id].unique_id == f"{DOMAIN}_cp1"


async def test_old_entries_are_disabled_not_removed(hass):
    a, *_ = _two_hubs(hass)
    await migration.async_import_all(hass)
    assert hass.config_entries.async_get_entry(a.entry_id).disabled_by is not None


async def test_an_old_entry_the_user_had_disabled_gives_a_disabled_new_entry(hass):
    from homeassistant.config_entries import ConfigEntryDisabler

    a = _old(hass, OLD, {"entry_type": "hub", "name": "A", "entity_id": "a"}, disabled_by=ConfigEntryDisabler.USER)
    await migration.async_import_all(hass)
    new = _new(hass)[a.entry_id]
    assert new.disabled_by is not None and new.data["migrated_from"]["was_disabled"] is True


async def test_running_the_import_twice_creates_nothing_new(hass):
    _two_hubs(hass)
    await migration.async_import_all(hass)
    count = len(hass.config_entries.async_entries(DOMAIN))
    await migration.async_import_all(hass)
    assert len(hass.config_entries.async_entries(DOMAIN)) == count


async def test_the_insights_entry_splits_into_detection_and_forecasts(hass):
    a, *_ = _two_hubs(hass)
    li = _old(hass, "load_insights", {"name": "Home"}, {"weather_entity": "weather.home", "detection": {"x": 1},
                                                       "device_state_sensors": {"sensor.w": ["binary_sensor.d"]}},
              version=1, minor=1)
    idmap = await migration.async_import_all(hass)
    parts = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") in ("detection", "forecasts")]
    by = {e.data["entry_type"]: e for e in parts}
    assert by["detection"].options == {"detection": {"x": 1}}
    assert by["forecasts"].options["weather_entity"] == "weather.home"
    assert by["forecasts"].options["input_entities"] == ["binary_sensor.d"]
    assert {e.data["hub_entry_id"] for e in parts} == {idmap[a.entry_id]}
    assert idmap[li.entry_id] == by["forecasts"].entry_id


async def test_an_insights_only_site_gets_a_hub_with_no_breaker(hass):
    _old(hass, "load_insights", {"name": "Home"}, {}, version=1, minor=1)
    await migration.async_import_all(hass)
    hubs = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "hub"]
    assert len(hubs) == 1 and "main_breaker_rating" not in hubs[0].options
    parts = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") in ("detection", "forecasts")]
    assert {e.data["hub_entry_id"] for e in parts} == {hubs[0].entry_id}


async def test_an_unpaired_insights_inverter_becomes_readings_only(hass):
    _old(hass, OLD, {"entry_type": "hub", "name": "A", "entity_id": "a"})
    _old(hass, "load_insights", {"name": "Home"}, {"inverters": [{"device": "d1", "power_a": "sensor.p",
                                                                   "topology": "parallel"}]}, version=1, minor=1)
    await migration.async_import_all(hass)
    [inv] = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "inverter"]
    assert inv.options["inverter_readings_only"] is True and inv.options["insights_readings"]["power_a"] == "sensor.p"
    assert inv.options["inverter_output_phase_a_entity_id"] == "sensor.p"


def _sean(hass, rows, grid_w=500.0, out_w=1500.0, port_w=None):
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "S", "entity_id": "s"},
               {"phase_a_current_entity_id": "sensor.ct_a", "phase_voltage": 230})
    _old(hass, OLD, {"entry_type": "inverter", "name": "Deye", "hub_entry_id": hub.entry_id},
         {"inverter_output_phase_a_entity_id": "sensor.load_port", "inverter_input_is_grid": True})
    _old(hass, "load_insights", {"name": "Home"}, {"inverters": [{"device": None, "power_a": "sensor.out",
                                                                   "topology": "parallel"}]}, version=1, minor=1)
    stats = {"sensor.load_port": {t: port_w or grid_w + out_w for t in range(rows)},
             "sensor.out": {t: out_w for t in range(rows)}, "sensor.ct_a": {t: grid_w / 230 for t in range(rows)}}

    async def fake(hass, ids):
        return {k: v for k, v in stats.items() if k in ids}

    return patch.object(migration, "_house_stats", fake)


def _inverter(hass):
    return next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "inverter")


async def test_agreeing_inverters_merge_without_a_repair(hass):
    with _sean(hass, 300):
        await migration.async_import_all(hass)
    inv = _inverter(hass)
    assert "insights_readings" not in inv.options
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{inv.entry_id}") is None


async def test_disagreeing_inverters_keep_both_and_raise_inverter_readings_differ(hass):
    with _sean(hass, 300, port_w=2600.0):          # the load port reads 30 % above grid + output
        await migration.async_import_all(hass)
    inv = _inverter(hass)
    assert inv.options["insights_readings"]["power_a"] == "sensor.out"
    assert inv.options["inverter_output_phase_a_entity_id"] == "sensor.load_port"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{inv.entry_id}") is not None


async def test_too_few_statistics_keep_both(hass):
    with _sean(hass, 12):
        await migration.async_import_all(hass)
    inv = _inverter(hass)
    assert inv.options["insights_readings"]["power_a"] == "sensor.out"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{inv.entry_id}") is not None


async def test_same_point_inverters_merge(hass):
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "H", "entity_id": "h"})
    _old(hass, OLD, {"entry_type": "inverter", "name": "SE", "hub_entry_id": hub.entry_id},
         {"inverter_output_phase_a_entity_id": "sensor.se_i_a"})
    _old(hass, "load_insights", {"name": "Home"}, {"inverters": [{"device": None, "current_a": "sensor.se_i_a",
                                                                   "voltage_a": "sensor.v"}]}, version=1, minor=1)
    await migration.async_import_all(hass)
    assert "insights_readings" not in _inverter(hass).options


async def test_the_import_waits_until_home_assistant_has_started(hass):
    """Old code still installed loads its entries at the same start; disabling one mid-setup fails to unload it
    and its setup re-creates its device (stage 0, 2026-12-14). The import starts once Home Assistant has started."""
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from homeassistant.core import CoreState
    from homeassistant.setup import async_setup_component

    _old(hass, OLD, {"entry_type": "hub", "name": "A", "entity_id": "a"})
    hass.set_state(CoreState.starting)
    with patch.object(migration, "async_import_all") as run:
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        assert not run.called
        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()
        assert run.called
