"""After every old entry is in (3.0.0, spec 6.3): ids, direct-link fields, ignored entries, card resources,
leftover folders, old issues."""
import os
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.load_juggler import migration
from custom_components.load_juggler.const import DOMAIN

from .test_migration_complete import _old, _run, _unload_after  # noqa: F401 - the autouse clean-up

OLD = "dynamic_ocpp_evse"


def _by_type(hass, kind):
    return [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == kind]


async def test_old_entry_ids_in_settings_are_replaced(hass):
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"})
    load = _old(hass, OLD, {"entry_type": "load", "name": "EV", "hub_entry_id": hub.entry_id})
    _old(hass, OLD, {"entry_type": "group", "name": "G", "hub_entry_id": hub.entry_id},
         {"circuit_group_members": [load.entry_id]})
    idmap = await _run(hass)
    [group] = _by_type(hass, "group")
    assert group.options["circuit_group_members"] == [idmap[load.entry_id]]


def _pacing_site(hass, field_value):
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"},
               {"pacing_energy_entity_id": field_value})
    li = _old(hass, "load_insights", {"name": "Home"})
    er.async_get(hass).async_get_or_create("sensor", "load_insights", f"{li.entry_id}_daily_excess", config_entry=li,
                                           suggested_object_id="home_daily_excess")
    return hub


async def test_a_field_pointing_at_the_imported_insights_entity_is_cleared(hass):
    _pacing_site(hass, "sensor.home_daily_excess")
    await _run(hass)
    [hub] = _by_type(hass, "hub")
    assert not hub.options.get("pacing_energy_entity_id")


async def test_a_field_pointing_elsewhere_is_kept(hass):
    _pacing_site(hass, "sensor.my_template")
    await _run(hass)
    [hub] = _by_type(hass, "hub")
    assert hub.options["pacing_energy_entity_id"] == "sensor.my_template"


async def test_a_field_whose_direct_read_would_differ_is_kept(hass):
    # names an Insights sensor, but not the one the direct read would find (max SOC wired as the pacing energy)
    hub = _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"},
               {"pacing_energy_entity_id": "sensor.home_max_soc"})
    li = _old(hass, "load_insights", {"name": "Home"})
    er.async_get(hass).async_get_or_create("sensor", "load_insights", f"{li.entry_id}_max_soc", config_entry=li,
                                           suggested_object_id="home_max_soc")
    await _run(hass)
    [hub] = _by_type(hass, "hub")
    assert hub.options["pacing_energy_entity_id"] == "sensor.home_max_soc"


async def test_ignored_entries_carry_over_as_ignored(hass):
    _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"})
    MockConfigEntry(domain=OLD, source=SOURCE_IGNORE, unique_id=f"{OLD}_cp9", title="Ignored", data={}).add_to_hass(hass)
    await _run(hass)
    ignored = [e for e in hass.config_entries.async_entries(DOMAIN, include_ignore=True) if e.source == SOURCE_IGNORE]
    assert [e.unique_id for e in ignored] == [f"{DOMAIN}_cp9"]
    assert not hass.config_entries.async_entries(OLD, include_ignore=True)


async def test_old_card_resources_go_and_the_new_ones_stay():
    items = [{"id": "1", "url": "/dynamic_ocpp_evse/load-juggler-priorities-card.js?v=1"},
             {"id": "2", "url": "/load_insights/load-insights-card.js"},
             {"id": "3", "url": "/load_juggler/load-insights-card.js?v=2"}, {"id": "4", "url": "/hacsfiles/x.js"}]
    deleted = []

    async def info():
        return None

    async def delete(i):
        deleted.append(i)

    data = SimpleNamespace(resource_mode="storage", resources=SimpleNamespace(
        async_get_info=info, async_items=lambda: items, async_delete_item=delete))
    hass = SimpleNamespace(data={})
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    hass.data[LOVELACE_DATA] = data
    await migration._drop_old_card_resources(hass)
    assert deleted == ["1", "2"]


async def test_a_leftover_old_folder_raises_legacy_folders(hass):
    folder = hass.config.path("custom_components", "load_insights")
    os.makedirs(folder, exist_ok=True)
    await migration._check_old_folders(hass)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "legacy_folders")
    assert issue is not None and "custom_components/load_insights" in issue.translation_placeholders["folders"]
    os.rmdir(folder)
    await migration._check_old_folders(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "legacy_folders") is None


async def test_issues_of_the_old_domains_are_gone_when_no_old_entry_is_left(hass):
    _old(hass, OLD, {"entry_type": "hub", "name": "Hub", "entity_id": "site"})
    ir.async_create_issue(hass, "load_insights", "stale_thing", is_fixable=False, severity=ir.IssueSeverity.WARNING,
                          translation_key="x")
    await _run(hass)
    assert ir.async_get(hass).async_get_issue("load_insights", "stale_thing") is None
