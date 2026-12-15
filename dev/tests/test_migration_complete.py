"""The second half of the import (3.0.0, spec 6.2 steps 4-8), in each new entry's setup before its platforms:
registry rows, devices, stores, the Energy dashboard's solar forecast link, then the old entry removed."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse import migration
from custom_components.dynamic_ocpp_evse.const import DOMAIN
from custom_components.dynamic_ocpp_evse.insights.parts import part_of

OLD = "dynamic_ocpp_evse"


@pytest.fixture(autouse=True)
async def _unload_after(hass):
    yield
    # a rename (soc_target -> max_soc) wakes Insights' rename follower, which waits a few seconds first
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5), fire_all=True)
    await hass.async_block_till_done()
    from homeassistant.config_entries import ConfigEntryState

    for e in hass.config_entries.async_entries(DOMAIN):
        if e.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY):
            await hass.config_entries.async_unload(e.entry_id)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=10), fire_all=True)
    await hass.async_block_till_done()


def _old(hass, domain, data, options=None, **kw):
    import uuid

    # an id of its own: under the test clock a new entry's ULID can equal an old MockConfigEntry's
    kw.setdefault("entry_id", f"old{uuid.uuid4().hex}")
    e = MockConfigEntry(domain=domain, version=2 if domain == OLD else 1, minor_version=12 if domain == OLD else 1,
                        title=data.get("name", "x"), data=data, options=options or {}, **kw)
    e.add_to_hass(hass)
    return e


def _new(hass, old_id, kind=None):
    for e in hass.config_entries.async_entries(DOMAIN):
        m = e.data.get("migrated_from") or {}
        if m.get("entry_id") == old_id and (kind is None or e.data.get("entry_type") == kind):
            return e
    return None


@pytest.fixture
def site(hass, hass_storage):
    """An old hub with a sensor and its device; a Load Insights entry with entities, devices and stores."""
    ents, devs = er.async_get(hass), dr.async_get(hass)
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"})
    hub_dev = devs.async_get_or_create(config_entry_id=hub.entry_id, identifiers={(OLD, hub.entry_id)}, name="Hub")
    ents.async_get_or_create("sensor", OLD, "lj_site_load_management_hub_status", config_entry=hub,
                             device_id=hub_dev.id, suggested_object_id="hub_status")
    li = _old(hass, "load_insights", {"name": "Home"})
    lid = li.entry_id
    site_dev = devs.async_get_or_create(config_entry_id=lid, identifiers={("load_insights", lid)}, name="Home")
    fridge_dev = devs.async_get_or_create(config_entry_id=lid, identifiers={("load_insights", f"{lid}_load_Fridge")},
                                          name="Fridge")
    ents.async_get_or_create("sensor", "load_insights", f"{lid}_max_soc", config_entry=li, device_id=site_dev.id,
                             suggested_object_id="home_max_soc")
    ents.async_get_or_create("sensor", "load_insights", f"{lid}_soc_target", config_entry=li, device_id=site_dev.id,
                             suggested_object_id="my_own_target")      # a stable 0.5.2 site, an id the user chose
    ents.async_get_or_create("sensor", "load_insights", f"{lid}_load_power_fridge", config_entry=li,
                             device_id=fridge_dev.id, suggested_object_id="fridge_power")
    ents.async_get_or_create("sensor", "load_insights", f"{lid}_detected_loads", config_entry=li,
                             device_id=site_dev.id, suggested_object_id="detected_loads",
                             disabled_by=er.RegistryEntryDisabler.USER)
    hass_storage[f"load_insights.{lid}.scoring"] = {"version": 1, "key": "x", "data": {"s": 1}}
    hass_storage[f"load_insights.{lid}.autoname"] = {"version": 1, "key": "x", "data": {"a": 1}}
    hass_storage[f"load_insights.{lid}.detection.steps"] = {"version": 1, "key": "x", "data": {}}
    hass_storage[f"{OLD}.{hub.entry_id}.ocpp_refused"] = {"version": 1, "key": "x", "data": {"r": 1}}
    return hub, li


async def _run(hass):
    async def nothing(hass):
        from types import SimpleNamespace
        return SimpleNamespace(grid_import=[], grid_export=[], grid_power=[]), {}

    async def no_energy(hass, old_id, new_id):
        return None

    # _forget drops planning sensors a site with no battery cannot have; these sites have none
    with patch.object(migration, "_dashboard", nothing), patch.object(migration, "_async_point_energy", no_energy), \
         patch("custom_components.dynamic_ocpp_evse.insights.sensor._forget"):
        idmap = await migration.async_import_all(hass)
        await hass.async_block_till_done()
    return idmap


def test_part_of():
    assert part_of("load_power_fridge") == part_of("baseload_energy_x_all") == "detection"
    assert part_of("detected_loads") == part_of("signature_library") == part_of("reset_detection_button") == "detection"
    assert part_of("max_soc") == part_of("device_sensor_x_room") == part_of("heatnudge_d_nudge") == "forecasts"


async def test_entities_devices_and_stores_move(hass, site, hass_storage):
    hub, li = site
    await _run(hass)
    ents, devs = er.async_get(hass), dr.async_get(hass)
    detection = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "detection")
    forecasts = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "forecasts")
    # Juggler keeps its domain: its entry and entities are untouched
    e = ents.async_get("sensor.hub_status")
    assert (e.platform, e.config_entry_id, e.unique_id) == (DOMAIN, hub.entry_id, "lj_site_load_management_hub_status")
    assert detection.data["hub_entry_id"] == forecasts.data["hub_entry_id"] == hub.entry_id
    # Insights: each to its part, unique id on the part's id
    e = ents.async_get("sensor.fridge_power")
    assert (e.platform, e.config_entry_id, e.unique_id) == (DOMAIN, detection.entry_id,
                                                            f"{detection.entry_id}_load_power_fridge")
    e = ents.async_get("sensor.home_max_soc")
    assert (e.config_entry_id, e.unique_id) == (forecasts.entry_id, f"{forecasts.entry_id}_max_soc")
    # a stable site's soc_target becomes min... max_soc only when no max_soc exists: here it does, so it stays
    assert ents.async_get("sensor.my_own_target").unique_id == f"{forecasts.entry_id}_soc_target"
    # a user-disabled entity stays disabled
    assert ents.async_get("sensor.detected_loads").disabled_by == er.RegistryEntryDisabler.USER
    # devices keep their ids, with new identifiers; the site device is the forecasts part's
    assert devs.async_get_devices(identifiers={(DOMAIN, forecasts.entry_id)})
    [fridge] = devs.async_get_devices(identifiers={(DOMAIN, f"{detection.entry_id}_load_Fridge")}) or [None]
    assert fridge is not None and _device_entries(fridge) == {detection.entry_id}
    # stores
    assert hass_storage[f"{DOMAIN}.{forecasts.entry_id}.scoring"]["data"] == {"s": 1}
    assert hass_storage[f"{DOMAIN}.{detection.entry_id}.autoname"]["data"] == {"a": 1}
    assert hass_storage[f"{DOMAIN}.{hub.entry_id}.ocpp_refused"]["data"] == {"r": 1}
    assert not any(k.startswith("load_insights.") for k in hass_storage)
    # the old entry gone, no marker left
    assert hass.config_entries.async_get_entry(hub.entry_id) is not None
    assert not hass.config_entries.async_entries("load_insights")
    assert not any("migrated_from" in e.data for e in hass.config_entries.async_entries(DOMAIN))


async def test_a_stable_sites_soc_target_becomes_max_soc(hass, hass_storage):
    li = _old(hass, "load_insights", {"name": "Home"})
    er.async_get(hass).async_get_or_create("sensor", "load_insights", f"{li.entry_id}_soc_target", config_entry=li,
                                           suggested_object_id="home_soc_target")
    await _run(hass)
    forecasts = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "forecasts")
    e = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{forecasts.entry_id}_max_soc")
    assert e == "sensor.home_max_soc"


async def test_entities_disabled_only_by_the_import_are_enabled_again(hass):
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"})
    er.async_get(hass).async_get_or_create("sensor", OLD, "lj_x", config_entry=hub, suggested_object_id="x")
    await _run(hass)
    assert er.async_get(hass).async_get("sensor.x").disabled_by is None


async def test_a_was_disabled_import_enables_nothing(hass):
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"},
               disabled_by=ConfigEntryDisabler.USER)
    er.async_get(hass).async_get_or_create("sensor", OLD, "lj_x", config_entry=hub, suggested_object_id="x",
                                           disabled_by=er.RegistryEntryDisabler.CONFIG_ENTRY)
    await _run(hass)
    assert er.async_get(hass).async_get("sensor.x").disabled_by is not None


async def test_a_second_start_changes_nothing(hass, site):
    await _run(hass)
    before = (len(hass.config_entries.async_entries(DOMAIN)), len(er.async_get(hass).entities))
    await _run(hass)
    assert (len(hass.config_entries.async_entries(DOMAIN)), len(er.async_get(hass).entities)) == before


async def test_the_energy_solar_forecast_points_at_the_forecasts_part(hass):
    from types import SimpleNamespace

    prefs = {"energy_sources": [{"type": "solar", "config_entry_solar_forecast": ["old", "other"]}]}
    updated = []
    manager = SimpleNamespace(data=prefs, async_update=lambda u: updated.append(u) or _done())

    async def _done():
        return None

    async def get_manager(hass):
        return manager

    with patch("homeassistant.components.energy.data.async_get_manager", get_manager):
        await migration._async_point_energy(hass, "old", "new")
    assert updated[0]["energy_sources"][0]["config_entry_solar_forecast"] == ["new", "other"]


async def test_the_raw_detection_file_is_renamed(hass, site):
    import os

    _, li = site
    src = hass.config.path(".storage", f"load_insights.{li.entry_id}.detection")
    os.makedirs(os.path.dirname(src), exist_ok=True)
    with open(src, "w") as fh:
        fh.write("{}")
    await _run(hass)
    detection = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "detection")
    assert not os.path.exists(src)
    assert os.path.exists(hass.config.path(".storage", f"{DOMAIN}.{detection.entry_id}.detection"))


async def test_a_stop_halfway_finishes_at_the_next_try(hass, site, hass_storage):
    """Driven by hand (setup patched away), so Home Assistant's retry timing stays out of it."""
    from homeassistant.exceptions import ConfigEntryNotReady
    from homeassistant.helpers import issue_registry as ir

    _, li = site
    real = migration._move_stores
    calls = []

    async def once(hass, old, entry, part):
        if not calls:
            calls.append(1)
            raise OSError("disk full")
        await real(hass, old, entry, part)

    async def nothing(hass):
        return SimpleNamespace(grid_import=[], grid_export=[], grid_power=[]), {}

    with patch("custom_components.dynamic_ocpp_evse.async_setup_entry", return_value=True), \
         patch.object(migration, "_dashboard", nothing):
        await migration.async_import_all(hass)
    new = _new(hass, li.entry_id, "forecasts")
    with patch.object(migration, "_move_stores", once), \
         patch("custom_components.dynamic_ocpp_evse.insights.sensor._forget"):
        with pytest.raises(ConfigEntryNotReady):
            await migration.async_complete_import(hass, new)
        assert ir.async_get(hass).async_get_issue(DOMAIN, f"migration_failed_{new.entry_id}") is not None
        assert "migrated_from" in new.data
        await migration.async_complete_import(hass, new)
        await hass.async_block_till_done()
    assert "migrated_from" not in new.data
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"migration_failed_{new.entry_id}") is None
    assert hass_storage[f"{DOMAIN}.{new.entry_id}.scoring"]["data"] == {"s": 1}


async def test_a_forecast_only_load_device_goes_to_forecasts_with_its_entities(hass):
    """0.5.x keyed a dashboard device's forecast device "load_<label>", like a named load's; the forecast
    entities on it must move to Forecasts with the device, not be lost with it (stage 0, 2026-12-14)."""
    from homeassistant.helpers import device_registry as dr

    li = _old(hass, "load_insights", {"name": "Home"})
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=li.entry_id,
                                                 identifiers={("load_insights", f"{li.entry_id}_load_Pond pump")},
                                                 name="Pond pump")
    er.async_get(hass).async_get_or_create("sensor", "load_insights", f"{li.entry_id}_device_sensor_pond_pump_power",
                                           config_entry=li, device_id=dev.id, suggested_object_id="pond_pump_forecast")
    await _run(hass)
    forecasts = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "forecasts")
    ent = er.async_get(hass).async_get("sensor.pond_pump_forecast")
    assert ent is not None and ent.config_entry_id == forecasts.entry_id
    moved = dr.async_get(hass).async_get(dev.id)
    assert moved is not None and forecasts.entry_id in _device_entries(moved)


async def test_forecasts_finishing_first_never_deletes_detection_entities(hass, site):
    """Review I5: a device has one owner in HA 2026.9; moving it drops entities the old entry still owns on it.
    The site device holds detected_loads (detection) and max_soc (forecasts); forecasts finishes first."""
    _, li = site

    async def nothing(hass):
        return SimpleNamespace(grid_import=[], grid_export=[], grid_power=[]), {}

    with patch("custom_components.dynamic_ocpp_evse.async_setup_entry", return_value=True), \
         patch.object(migration, "_dashboard", nothing):
        await migration.async_import_all(hass)
    with patch("custom_components.dynamic_ocpp_evse.insights.sensor._forget"), \
         patch.object(migration, "_async_point_energy", AsyncMock()):
        await migration.async_complete_import(hass, _new(hass, li.entry_id, "forecasts"))
        assert er.async_get(hass).async_get("sensor.detected_loads") is not None
        await migration.async_complete_import(hass, _new(hass, li.entry_id, "detection"))
        await hass.async_block_till_done()
    ents = er.async_get(hass)
    assert ents.async_get("sensor.detected_loads") is not None and ents.async_get("sensor.home_max_soc") is not None
    assert hass.config_entries.async_get_entry(li.entry_id) is None


def _device_entries(device):
    """A device's config entries on either Core: one since 2026.12 (config_entry_id), a set before."""
    if hasattr(type(device), "config_entry_id"):
        return {device.config_entry_id}
    return set(device.config_entries)
