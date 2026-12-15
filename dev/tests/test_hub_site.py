"""The hub as the site (3.0.0): site type, one grid meter, grid total power, optional breaker."""

from custom_components.dynamic_ocpp_evse.calculations.models import PhaseValues
from custom_components.dynamic_ocpp_evse.engine.readers import phases_from_total


def test_grid_total_import_is_the_worst_case_on_every_phase():
    assert phases_from_total(6900, 230, 3) == PhaseValues(30.0, 30.0, 30.0)


def test_grid_total_export_is_spread_over_the_phases():
    assert phases_from_total(-6900, 230, 3) == PhaseValues(-10.0, -10.0, -10.0)


def test_grid_total_on_one_phase_is_exact():
    assert phases_from_total(2300, 230, 1) == PhaseValues(10.0, 0.0, 0.0)
    assert phases_from_total(-2300, 230, 1) == PhaseValues(-10.0, 0.0, 0.0)


def _hub(**opts):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.dynamic_ocpp_evse.const import DOMAIN, ENTRY_TYPE, ENTRY_TYPE_HUB

    return MockConfigEntry(domain=DOMAIN, data={ENTRY_TYPE: ENTRY_TYPE_HUB}, options=opts)


async def test_off_grid_comes_from_the_setting_not_from_missing_cts(hass):
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_GRID_TOTAL_POWER_ENTITY_ID, CONF_PHASE_A_CURRENT_ENTITY_ID, CONF_SITE_TYPE,
        SITE_TYPE_GRID_TIED, SITE_TYPE_OFF_GRID,
    )
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import _read_site_phases

    hass.states.async_set("sensor.grid_total", "4600", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.ct_a", "5", {"unit_of_measurement": "A"})
    # grid-tied with only a total reading: grid-tied, import on every phase
    raw, has_grid, _ = _read_site_phases(
        hass, _hub(**{CONF_SITE_TYPE: SITE_TYPE_GRID_TIED, CONF_GRID_TOTAL_POWER_ENTITY_ID: "sensor.grid_total"}), 230)
    assert has_grid and raw == [20.0, 20.0, 20.0]
    # off-grid by setting although a CT is configured
    raw, has_grid, _ = _read_site_phases(
        hass, _hub(**{CONF_SITE_TYPE: SITE_TYPE_OFF_GRID, CONF_PHASE_A_CURRENT_ENTITY_ID: "sensor.ct_a"}), 230)
    assert not has_grid


async def test_per_phase_readings_win_over_the_total(hass):
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_GRID_TOTAL_POWER_ENTITY_ID, CONF_PHASE_A_CURRENT_ENTITY_ID, CONF_SITE_TYPE, SITE_TYPE_GRID_TIED,
    )
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import _read_site_phases

    hass.states.async_set("sensor.grid_total", "4600", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.ct_a", "5", {"unit_of_measurement": "A"})
    raw, has_grid, _ = _read_site_phases(hass, _hub(**{
        CONF_SITE_TYPE: SITE_TYPE_GRID_TIED, CONF_PHASE_A_CURRENT_ENTITY_ID: "sensor.ct_a",
        CONF_GRID_TOTAL_POWER_ENTITY_ID: "sensor.grid_total"}), 230)
    assert has_grid and raw[0] == 5.0 and raw[1] is None


def test_empty_breaker_gives_the_loads_no_grid_share():
    from custom_components.dynamic_ocpp_evse.calculations.models import PhaseConstraints, SiteContext
    from custom_components.dynamic_ocpp_evse.calculations.target_calculator import _calculate_grid_limit, grid_headrooms_w

    site = SiteContext(voltage=230, main_breaker_rating=None,
                       consumption=PhaseValues(2.0, 2.0, 2.0))
    assert _calculate_grid_limit(site) == PhaseConstraints.zeros()
    assert grid_headrooms_w(site, "ABC") == (None, None)


def _site_hub(mock_hub_entry):
    from custom_components.dynamic_ocpp_evse.const import CONF_SITE_TYPE, SITE_TYPE_GRID_TIED

    return type(mock_hub_entry)(
        domain=mock_hub_entry.domain, version=mock_hub_entry.version, minor_version=mock_hub_entry.minor_version,
        title=mock_hub_entry.title, data=dict(mock_hub_entry.data),
        options={**mock_hub_entry.options, CONF_SITE_TYPE: SITE_TYPE_GRID_TIED},
    )


def _forwarded(mock_setup, entry):
    return [c for c in mock_setup["forward"].call_args_list if c.args[0] is entry]


async def test_hub_without_loads_runs_no_cycle_and_has_no_control_entities(hass, mock_hub_entry, mock_setup):
    from custom_components.dynamic_ocpp_evse.const import DOMAIN

    hub = _site_hub(mock_hub_entry)
    hub.add_to_hass(hass)
    await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    assert hass.data[DOMAIN]["hubs"][hub.entry_id]["has_control"] is False
    assert not _forwarded(mock_setup, hub)
    assert hub.entry_id not in hass.data[DOMAIN].get("hub_coordinators", {})
    assert await hass.config_entries.async_unload(hub.entry_id)


async def test_adding_the_first_load_reloads_the_hub_and_starts_the_cycle(hass, mock_hub_entry, mock_setup):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_HUB_ENTRY_ID, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_LOAD,
    )

    hub = _site_hub(mock_hub_entry)
    hub.add_to_hass(hass)
    await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    load = MockConfigEntry(domain=DOMAIN, version=hub.version, minor_version=hub.minor_version, title="Plug",
                           data={ENTRY_TYPE: ENTRY_TYPE_LOAD, CONF_HUB_ENTRY_ID: hub.entry_id, "entity_id": "plug_1"})
    load.add_to_hass(hass)
    await hass.config_entries.async_setup(load.entry_id)
    await hass.async_block_till_done()
    assert hass.data[DOMAIN]["hubs"][hub.entry_id]["has_control"] is True
    assert _forwarded(mock_setup, hub)


async def test_empty_breaker_with_a_load_raises_breaker_rating_missing(hass, mock_hub_entry, mock_setup):
    from homeassistant.helpers import issue_registry as ir
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_HUB_ENTRY_ID, CONF_MAIN_BREAKER_RATING, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_LOAD,
    )

    hub = _site_hub(mock_hub_entry)
    opts = dict(hub.options)
    opts.pop(CONF_MAIN_BREAKER_RATING)
    hub = MockConfigEntry(domain=DOMAIN, version=hub.version, minor_version=hub.minor_version,
                          title=hub.title, data=dict(hub.data), options=opts)
    hub.add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, version=hub.version, minor_version=hub.minor_version, title="Plug",
                    data={ENTRY_TYPE: ENTRY_TYPE_LOAD, CONF_HUB_ENTRY_ID: hub.entry_id, "entity_id": "plug_1"}
                    ).add_to_hass(hass)
    await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"breaker_rating_missing_{hub.entry_id}")


async def test_a_hub_that_already_has_entities_keeps_them_without_loads(hass, mock_hub_entry, mock_setup):
    """#57 M4: a 2.x hub with no load (its site type comes from the 3.0 migration) must keep its hub entities -
    they are registered already; only a new hub starts without control entities."""
    from homeassistant.helpers import entity_registry as er
    from custom_components.dynamic_ocpp_evse.const import DOMAIN

    hub = _site_hub(mock_hub_entry)
    hub.add_to_hass(hass)
    er.async_get(hass).async_get_or_create("sensor", DOMAIN, f"{hub.entry_id}_site_available_power",
                                           config_entry=hub)
    await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    assert hass.data[DOMAIN]["hubs"][hub.entry_id]["has_control"] is True
    assert _forwarded(mock_setup, hub)
    assert await hass.config_entries.async_unload(hub.entry_id)
