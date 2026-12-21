"""3.2 -> 3.3: a hub loses the 2.x own-entity keys nothing reads; a Load detection / Forecasts part loses the input
entities deleted for good (in the registry's deleted list, in neither the registry nor the state machine)."""

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse import async_migrate_entry
from custom_components.dynamic_ocpp_evse.const import (
    CONF_ENTITY_ID, CONF_HUB_ENTRY_ID, CONF_NAME, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_FORECASTS, ENTRY_TYPE_HUB,
)
from custom_components.dynamic_ocpp_evse.insights.const import CONF_INPUT_ENTITIES
from custom_components.dynamic_ocpp_evse.legacy.juggler import drop_dead_hub_keys, prune_deleted_inputs

_DEAD = {"allow_grid_charging_entity_id": "switch.dynamic_ocpp_evse_allow_grid_charging",
         "battery_soc_target_entity_id": "number.dynamic_ocpp_evse_home_battery_soc_target",
         "charging_mode_entity_id": "select.dynamic_ocpp_evse_charging_mode",
         "power_buffer_entity_id": "number.dynamic_ocpp_evse_power_buffer"}


def test_the_dead_hub_keys_leave_both_stores_and_nothing_else_moves():
    data, options = drop_dead_hub_keys({CONF_NAME: "Grid", **_DEAD}, {"site_type": "grid_tied", **_DEAD})
    assert data == {CONF_NAME: "Grid"}
    assert options == {"site_type": "grid_tied"}


def test_only_the_gone_inputs_are_pruned_and_an_absent_list_stays_absent():
    gone = {"switch.dryer"}.__contains__
    assert prune_deleted_inputs({CONF_INPUT_ENTITIES: ["sensor.a", "switch.dryer"]}, CONF_INPUT_ENTITIES, gone) == \
        {CONF_INPUT_ENTITIES: ["sensor.a"]}
    assert prune_deleted_inputs({}, CONF_INPUT_ENTITIES, gone) == {}
    assert prune_deleted_inputs({CONF_INPUT_ENTITIES: ["sensor.a"]}, CONF_INPUT_ENTITIES, gone) == \
        {CONF_INPUT_ENTITIES: ["sensor.a"]}


def _entry(hass, data, options):
    e = MockConfigEntry(domain=DOMAIN, version=3, minor_version=2, title=data[ENTRY_TYPE], data=data, options=options)
    e.add_to_hass(hass)
    return e


async def test_migrating_a_hub_drops_the_dead_keys_and_is_idempotent(hass):
    hub = _entry(hass, {CONF_NAME: "Grid", CONF_ENTITY_ID: "grid", ENTRY_TYPE: ENTRY_TYPE_HUB, **_DEAD},
                 {"site_type": "grid_tied", **_DEAD})
    assert await async_migrate_entry(hass, hub)
    assert (hub.version, hub.minor_version) == (3, 3)
    assert not set(_DEAD) & (set(hub.data) | set(hub.options))
    assert hub.options["site_type"] == "grid_tied"
    assert await async_migrate_entry(hass, hub)      # a second pass changes nothing
    assert hub.minor_version == 3


async def test_a_forecasts_part_keeps_live_and_unknown_inputs_and_loses_the_deleted_ones(hass):
    registry = er.async_get(hass)
    gone = registry.async_get_or_create("switch", "mqtt", "dryer", suggested_object_id="dryer")
    registry.async_remove(gone.entity_id)                                    # deleted for good
    live = registry.async_get_or_create("sensor", "mqtt", "kept", suggested_object_id="kept").entity_id
    hass.states.async_set("sensor.yaml_only", "1")                           # no registry entry, but alive
    forecasts = _entry(hass, {ENTRY_TYPE: ENTRY_TYPE_FORECASTS, CONF_HUB_ENTRY_ID: "x", CONF_NAME: "F"},
                       {CONF_INPUT_ENTITIES: [gone.entity_id, live, "sensor.yaml_only", "sensor.never_known"]})
    assert await async_migrate_entry(hass, forecasts)
    assert forecasts.options[CONF_INPUT_ENTITIES] == [live, "sensor.yaml_only", "sensor.never_known"]
    assert forecasts.minor_version == 3
