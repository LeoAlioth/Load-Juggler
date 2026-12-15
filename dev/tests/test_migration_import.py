"""The import of the load_insights entry (3.0.0, spec 6.2 steps 1-3); Load Juggler's own entries keep their domain
and migrate in place. The new entries' setup is patched away, so only what the import creates is checked."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse import migration
from custom_components.dynamic_ocpp_evse.const import DOMAIN

OLD = "dynamic_ocpp_evse"


@pytest.fixture(autouse=True)
def _no_setup():
    async def nothing(hass):
        return SimpleNamespace(grid_import=[], grid_export=[], grid_power=[]), {}

    with patch("custom_components.dynamic_ocpp_evse.async_setup_entry", return_value=True), \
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


def _li(hass, options=None, **kw):
    return _old(hass, "load_insights", {"name": "Home"}, options or {}, version=1, minor=1, **kw)


async def test_only_the_insights_entry_is_imported(hass):
    a, *_ = _two_hubs(hass)
    li = _li(hass)
    assert migration.legacy_entries(hass) == [li]
    idmap = await migration.async_import_all(hass)
    assert set(idmap) == {li.entry_id}
    assert hass.config_entries.async_get_entry(a.entry_id).disabled_by is None


async def test_the_old_insights_entry_is_disabled_not_removed(hass):
    _two_hubs(hass)
    li = _li(hass)
    await migration.async_import_all(hass)
    assert hass.config_entries.async_get_entry(li.entry_id).disabled_by is not None


async def test_an_insights_entry_the_user_had_disabled_gives_disabled_parts(hass):
    from homeassistant.config_entries import ConfigEntryDisabler

    _two_hubs(hass)
    li = _li(hass, disabled_by=ConfigEntryDisabler.USER)
    await migration.async_import_all(hass)
    new = _new(hass)[li.entry_id]
    assert new.disabled_by is not None and new.data["migrated_from"]["was_disabled"] is True


async def test_running_the_import_twice_creates_nothing_new(hass):
    _two_hubs(hass)
    _li(hass)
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
    assert all(not isinstance(e.data.get("migrated_from"), dict) or e.data["migrated_from"]["domain"] == "load_insights"
               for e in hass.config_entries.async_entries(DOMAIN))
    assert by["detection"].options == {"detection": {"x": 1}}
    assert by["forecasts"].options["weather_entity"] == "weather.home"
    assert by["forecasts"].options["input_entities"] == ["binary_sensor.d"]
    assert {e.data["hub_entry_id"] for e in parts} == {a.entry_id}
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
    assert inv.options["insights_readings"]["power_a"] == "sensor.out"   # not on the inverter's device: Insights keeps its own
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

    _li(hass)
    hass.set_state(CoreState.starting)
    with patch.object(migration, "async_import_all") as run:
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        assert not run.called
        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()
        assert run.called


async def test_a_retry_after_a_failure_between_the_parts_creates_no_second_part_and_keeps_them_enabled(hass):
    """Review I1: the first run disables the old entry and creates detection, then fails at forecasts; detection's
    own setup has already finished (its marker gone). The retry must not read the old entry as user-disabled, nor
    create a second detection part."""
    _two_hubs(hass)
    li = _li(hass)
    real = migration._create

    async def fail_forecasts(hass, title, data, options, unique_id=None, disabled=False):
        if data.get("entry_type") == "forecasts":
            raise RuntimeError("stop")
        return await real(hass, title, data, options, unique_id, disabled)

    with patch.object(migration, "_create", fail_forecasts):
        await migration.async_import_all(hass)
    [det] = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "detection"]
    hass.config_entries.async_update_entry(det, data={k: v for k, v in det.data.items() if k != "migrated_from"})
    await migration.async_import_all(hass)
    parts = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") in ("detection", "forecasts")]
    assert sorted(e.data["entry_type"] for e in parts) == ["detection", "forecasts"]
    assert all(e.disabled_by is None for e in parts)
    assert _new(hass)[li.entry_id].data["migrated_from"]["was_disabled"] is False


async def test_two_hubs_with_no_meter_match_get_a_hub_of_their_own(hass):
    """Review I2 / spec: the matching hub, else the only hub, else a new hub - never an arbitrary first one."""
    a = _old(hass, OLD, {"entry_type": "hub", "name": "A", "entity_id": "a"})
    b = _old(hass, OLD, {"entry_type": "hub", "name": "B", "entity_id": "b"})
    _li(hass)
    await migration.async_import_all(hass)
    parts = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") in ("detection", "forecasts")]
    hub_ids = {e.data["hub_entry_id"] for e in parts}
    assert len(hub_ids) == 1 and hub_ids.isdisjoint({a.entry_id, b.entry_id})
    assert "grid_meter_device" not in a.options and "grid_meter_device" not in b.options


async def test_a_disabled_hub_is_never_chosen(hass):
    from homeassistant.config_entries import ConfigEntryDisabler

    a = _old(hass, OLD, {"entry_type": "hub", "name": "A", "entity_id": "a"}, disabled_by=ConfigEntryDisabler.USER)
    _li(hass)
    await migration.async_import_all(hass)
    parts = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") in ("detection", "forecasts")]
    assert {e.data["hub_entry_id"] for e in parts} != {a.entry_id}


async def test_an_agreeing_total_only_description_never_empties_the_outputs(hass):
    """Review I4: Load Insights described the inverter by a total "power" only; the figures agree, but replacing
    Load Juggler's per-phase outputs with it would leave all three empty."""
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "S", "entity_id": "s"},
               {"phase_a_current_entity_id": "sensor.ct_a", "phase_voltage": 230})
    _old(hass, OLD, {"entry_type": "inverter", "name": "Deye", "hub_entry_id": hub.entry_id},
         {"inverter_output_phase_a_entity_id": "sensor.load_port", "inverter_input_is_grid": True})
    _old(hass, "load_insights", {"name": "Home"}, {"inverters": [{"device": "dev1", "power": "sensor.out",
                                                                   "topology": "parallel"}]}, version=1, minor=1)
    stats = {"sensor.load_port": {t: 2000.0 for t in range(300)}, "sensor.out": {t: 1500.0 for t in range(300)},
             "sensor.ct_a": {t: 500.0 / 230 for t in range(300)}}

    async def fake(hass, ids):
        return {k: v for k, v in stats.items() if k in ids}

    with patch.object(migration, "_house_stats", fake), \
         patch.object(er.EntityRegistry, "async_get", lambda self, eid: SimpleNamespace(device_id="dev1")):
        await migration.async_import_all(hass)
    opts = _inverter(hass).options
    assert opts["inverter_output_phase_a_entity_id"] == "sensor.load_port" and opts["inverter_input_is_grid"] is True
    # Load Insights keeps reading its own total: detection cannot use a description it was not set up with
    # (Andrej rehearsal: his SolarEdge by phase currents left the solar out, the house went -400 W a phase)
    assert opts["insights_readings"]["power"] == "sensor.out"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{_inverter(hass).entry_id}") is None


async def test_the_parts_take_the_name_the_user_gave_the_insights_entry(hass):
    """Kozolec's entry was renamed "Kozolec Insights" while its stored name stayed the default "Home" (rehearsal)."""
    _two_hubs(hass)
    li = MockConfigEntry(domain="load_insights", version=1, minor_version=1, title="Kozolec Insights",
                         data={"name": "Home"})
    li.add_to_hass(hass)
    await migration.async_import_all(hass)
    parts = {e.data["entry_type"]: e for e in hass.config_entries.async_entries(DOMAIN)
             if e.data.get("entry_type") in ("detection", "forecasts")}
    assert parts["detection"].title == "Kozolec Insights load detection"
    assert parts["forecasts"].title == "Kozolec Insights forecasts"
    assert parts["detection"].data["name"] == parts["forecasts"].data["name"] == "Kozolec Insights"


async def test_an_agreeing_description_on_the_inverters_own_device_wins_a_tie(hass):
    """Kozolec rehearsal: Load Juggler read the GX device's consumption, Load Insights the MultiPlus output - one
    phase each, the same figures. The tie kept Load Juggler's; the spec keeps the reading on the inverter's device."""
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "K", "entity_id": "k"}, {"phase_voltage": 230})
    _old(hass, OLD, {"entry_type": "inverter", "name": "MP", "hub_entry_id": hub.entry_id},
         {"inverter_output_phase_a_entity_id": "sensor.gx_consumption_l1", "inverter_input_is_grid": True})
    _old(hass, "load_insights", {"name": "Home"}, {"inverters": [{"device": "multiplus", "power_a": "sensor.mp_out_l1",
                                                                   "topology": "series"}]}, version=1, minor=1)
    stats = {"sensor.gx_consumption_l1": {t: 605.0 for t in range(300)}, "sensor.mp_out_l1": {t: 605.0 for t in range(300)}}
    devices = {"sensor.gx_consumption_l1": "gx", "sensor.mp_out_l1": "multiplus"}

    async def fake(hass, ids):
        return {k: v for k, v in stats.items() if k in ids}

    with patch.object(migration, "_house_stats", fake), \
         patch.object(er.EntityRegistry, "async_get", lambda self, eid: SimpleNamespace(device_id=devices.get(eid))):
        await migration.async_import_all(hass)
    assert _inverter(hass).options["inverter_output_phase_a_entity_id"] == "sensor.mp_out_l1"


async def test_grid_readings_in_watts_are_not_taken_for_amps(hass):
    """Dom rehearsal: the hub's phase "current" fields hold the Deye's external CT POWER sensors (W). Taken as amps
    and multiplied by the voltage, Load Juggler's house figure was off and the agreeing inverters 'differed'."""
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "D", "entity_id": "d"},
               {"phase_a_current_entity_id": "sensor.ct1_power", "phase_voltage": 230})
    _old(hass, OLD, {"entry_type": "inverter", "name": "Deye", "hub_entry_id": hub.entry_id},
         {"inverter_output_phase_a_entity_id": "sensor.load_port", "inverter_input_is_grid": True})
    _old(hass, "load_insights", {"name": "Home"}, {"inverters": [{"device": None, "power_a": "sensor.out",
                                                                   "topology": "parallel"}]}, version=1, minor=1)
    hass.states.async_set("sensor.ct1_power", "500", {"unit_of_measurement": "W"})
    stats = {"sensor.load_port": {t: 2000.0 for t in range(300)}, "sensor.out": {t: 1500.0 for t in range(300)},
             "sensor.ct1_power": {t: 500.0 for t in range(300)}}

    async def fake(hass, ids):
        return {k: v for k, v in stats.items() if k in ids}

    with patch.object(migration, "_house_stats", fake):
        await migration.async_import_all(hass)
    inv = _inverter(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{inv.entry_id}") is None


async def test_a_disabled_insights_entry_changes_no_inverter_reading(hass):
    """#57 M6: Load Insights switched off by the user - the import keeps its readings beside Load Juggler's, never
    swaps what control reads, and raises no repair about a comparison nobody asked for."""
    from homeassistant.config_entries import ConfigEntryDisabler

    hub = _old(hass, OLD, {"entry_type": "hub", "name": "K", "entity_id": "k"}, {"phase_voltage": 230})
    _old(hass, OLD, {"entry_type": "inverter", "name": "MP", "hub_entry_id": hub.entry_id},
         {"inverter_output_phase_a_entity_id": "sensor.gx_consumption_l1", "inverter_input_is_grid": True})
    _old(hass, "load_insights", {"name": "Home"}, {"inverters": [{"device": "multiplus", "power_a": "sensor.mp_out_l1",
                                                                   "topology": "series"}]}, version=1, minor=1,
         disabled_by=ConfigEntryDisabler.USER)
    stats = {"sensor.gx_consumption_l1": {t: 605.0 for t in range(300)}, "sensor.mp_out_l1": {t: 605.0 for t in range(300)}}
    devices = {"sensor.gx_consumption_l1": "gx", "sensor.mp_out_l1": "multiplus"}

    async def fake(hass, ids):
        return {k: v for k, v in stats.items() if k in ids}

    with patch.object(migration, "_house_stats", fake), \
         patch.object(er.EntityRegistry, "async_get", lambda self, eid: SimpleNamespace(device_id=devices.get(eid))):
        await migration.async_import_all(hass)
    inv = _inverter(hass)
    assert inv.options["inverter_output_phase_a_entity_id"] == "sensor.gx_consumption_l1"
    assert inv.options["insights_readings"]["power_a"] == "sensor.mp_out_l1"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"inverter_readings_differ_{inv.entry_id}") is None


async def test_a_disabled_insights_entrys_parts_are_never_set_up(hass):
    """#57 M2: the parts of an Insights entry the user had disabled are created disabled - not set up and then
    disabled a moment later (a detection pass or a forecast write could run in between)."""
    from homeassistant.config_entries import ConfigEntryDisabler
    import custom_components.dynamic_ocpp_evse as integration

    _two_hubs(hass)
    li = _li(hass, disabled_by=ConfigEntryDisabler.USER)
    set_up = []

    async def spy(hass, entry):
        set_up.append(entry.data.get("entry_type"))
        return True

    with patch.object(integration, "async_setup_entry", spy):
        await migration.async_import_all(hass)
        await hass.async_block_till_done()
    assert _new(hass)[li.entry_id].disabled_by is not None
    assert "forecasts" not in set_up and "detection" not in set_up
