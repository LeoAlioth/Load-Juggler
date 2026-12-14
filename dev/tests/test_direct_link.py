"""The direct link (3.0.0, spec 4.5): a hub field Load Juggler reads Insights through, left empty, reads its own
Forecasts part's figure - found by unique id, so no rename can break it; a field that is set wins."""

from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse.const import (
    CONF_EARLY_RATE_ENTITY_ID, CONF_EARLY_ROOM_ENTITY_ID, CONF_ENTITY_ID, CONF_FORECAST_EXCESS_FULL_ENTITY_ID,
    CONF_HUB_ENTRY_ID, CONF_NAME, CONF_PACING_ENERGY_ENTITY_ID, CONF_PACING_HORIZON_ENTITY_ID,
    CONF_SG_HOUSE_FORECAST_ENTITY_ID, CONF_SOC_LIMIT_NORMAL_ENTITY_ID, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_FORECASTS,
    ENTRY_TYPE_HUB, ENTRY_TYPE_INVERTER,
)
from custom_components.dynamic_ocpp_evse.insights.link import linked_entity


def _entry(hass, data, **options):
    e = MockConfigEntry(domain=DOMAIN, version=2, minor_version=12, title=data[ENTRY_TYPE], data=data, options=options)
    e.add_to_hass(hass)
    return e


def _site(hass, **hub_options):
    hub = _entry(hass, {CONF_NAME: "Hub", CONF_ENTITY_ID: "hub", ENTRY_TYPE: ENTRY_TYPE_HUB}, **hub_options)
    forecasts = _entry(hass, {ENTRY_TYPE: ENTRY_TYPE_FORECASTS, CONF_HUB_ENTRY_ID: hub.entry_id, CONF_NAME: "F"})
    return hub, forecasts


def _sensor(hass, entry, unique_id, object_id, device_id=None):
    return er.async_get(hass).async_get_or_create("sensor", DOMAIN, unique_id, suggested_object_id=object_id,
                                                  config_entry=entry, device_id=device_id).entity_id


async def test_an_empty_field_reads_the_forecasts_part(hass):
    hub, forecasts = _site(hass)
    fid = forecasts.entry_id
    expect = {CONF_PACING_ENERGY_ENTITY_ID: _sensor(hass, forecasts, f"{fid}_daily_excess", "renamed_by_user"),
              CONF_PACING_HORIZON_ENTITY_ID: _sensor(hass, forecasts, f"{fid}_production_ends", "ends"),
              CONF_FORECAST_EXCESS_FULL_ENTITY_ID: _sensor(hass, forecasts, f"{fid}_next_full_charge", "full")}
    for key, entity_id in expect.items():
        assert linked_entity(hass, hub, key) == entity_id, key
    inverter = _entry(hass, {ENTRY_TYPE: ENTRY_TYPE_INVERTER, CONF_HUB_ENTRY_ID: hub.entry_id})
    max_soc = _sensor(hass, forecasts, f"{fid}_max_soc", "max_soc")
    assert linked_entity(hass, inverter, CONF_SOC_LIMIT_NORMAL_ENTITY_ID) == max_soc
    load = _entry(hass, {ENTRY_TYPE: "sg_ready", CONF_HUB_ENTRY_ID: hub.entry_id})
    house = _sensor(hass, forecasts, f"{fid}_consumption_forecast", "house")
    assert linked_entity(hass, load, CONF_SG_HOUSE_FORECAST_ENTITY_ID) == house


async def test_a_set_field_wins(hass):
    hub, forecasts = _site(hass, **{CONF_PACING_ENERGY_ENTITY_ID: "sensor.my_own"})
    _sensor(hass, forecasts, f"{forecasts.entry_id}_daily_excess", "daily_excess")
    assert linked_entity(hass, hub, CONF_PACING_ENERGY_ENTITY_ID) == "sensor.my_own"


async def test_no_forecasts_part_or_figure_reads_nothing(hass):
    hub = _entry(hass, {CONF_NAME: "Hub", CONF_ENTITY_ID: "hub", ENTRY_TYPE: ENTRY_TYPE_HUB})
    assert linked_entity(hass, hub, CONF_PACING_ENERGY_ENTITY_ID) is None
    hub2, _ = _site(hass)
    assert linked_entity(hass, hub2, CONF_PACING_ENERGY_ENTITY_ID) is None       # no planning sensors yet


async def test_a_loads_room_and_rate_resolve_through_its_device(hass):
    hub, forecasts = _site(hass)
    shelly = MockConfigEntry(domain="shelly")
    shelly.add_to_hass(hass)
    plug = dr.async_get(hass).async_get_or_create(config_entry_id=shelly.entry_id, identifiers={("shelly", "p")})
    er.async_get(hass).async_get_or_create("switch", "shelly", "relay", suggested_object_id="boiler",
                                           config_entry=shelly, device_id=plug.id)
    # Task 8 put the forecasts' per-device sensors on the plug's device
    room = _sensor(hass, forecasts, f"{forecasts.entry_id}_device_sensor_boiler_energy_room", "boiler_room", plug.id)
    rate = _sensor(hass, forecasts, f"{forecasts.entry_id}_device_sensor_boiler_energy_rate", "boiler_rate", plug.id)
    load = _entry(hass, {ENTRY_TYPE: "plug", CONF_HUB_ENTRY_ID: hub.entry_id},
                  plug_switch_entity_id="switch.boiler")
    assert linked_entity(hass, load, CONF_EARLY_ROOM_ENTITY_ID) == room
    assert linked_entity(hass, load, CONF_EARLY_RATE_ENTITY_ID) == rate
    other = _entry(hass, {ENTRY_TYPE: "plug", CONF_HUB_ENTRY_ID: hub.entry_id}, plug_switch_entity_id="switch.x")
    assert linked_entity(hass, other, CONF_EARLY_ROOM_ENTITY_ID) is None


async def test_a_toggle_switched_off_reads_nothing_even_with_a_forecasts_part(hass):
    """Owner 2026-12-14: each linked figure is an on/off toggle (on for new setups); off reads nothing."""
    from custom_components.dynamic_ocpp_evse.insights.link import toggle_key

    hub, forecasts = _site(hass, **{toggle_key(CONF_PACING_ENERGY_ENTITY_ID): False})
    _sensor(hass, forecasts, f"{forecasts.entry_id}_daily_excess", "daily_excess")
    assert linked_entity(hass, hub, CONF_PACING_ENERGY_ENTITY_ID) is None


async def test_a_custom_source_wins_over_a_toggle_switched_off(hass):
    from custom_components.dynamic_ocpp_evse.insights.link import toggle_key

    hub, _ = _site(hass, **{CONF_PACING_ENERGY_ENTITY_ID: "sensor.my_own",
                           toggle_key(CONF_PACING_ENERGY_ENTITY_ID): False})
    assert linked_entity(hass, hub, CONF_PACING_ENERGY_ENTITY_ID) == "sensor.my_own"


def test_the_update_switches_off_every_link_whose_field_was_empty():
    """The update changes nothing: an empty field (feature off in 2.x) becomes its toggle off; a set field keeps
    its toggle on (absent = on)."""
    from custom_components.dynamic_ocpp_evse.insights.link import LINKED_FIELDS, links_off_where_empty, toggle_key

    out = links_off_where_empty({}, {CONF_PACING_ENERGY_ENTITY_ID: "sensor.li_daily_excess",
                                     CONF_PACING_HORIZON_ENTITY_ID: ""})
    assert out[toggle_key(CONF_PACING_HORIZON_ENTITY_ID)] is False
    assert toggle_key(CONF_PACING_ENERGY_ENTITY_ID) not in out
    assert all(out[toggle_key(k)] is False for k in LINKED_FIELDS if k != CONF_PACING_ENERGY_ENTITY_ID)


async def test_migrating_a_2x_entry_switches_off_its_empty_links(hass):
    from custom_components.dynamic_ocpp_evse import async_migrate_entry
    from custom_components.dynamic_ocpp_evse.insights.link import toggle_key

    hub = _entry(hass, {CONF_NAME: "Hub", CONF_ENTITY_ID: "hub", ENTRY_TYPE: ENTRY_TYPE_HUB},
                 **{CONF_PACING_ENERGY_ENTITY_ID: "sensor.li_daily_excess"})
    assert await async_migrate_entry(hass, hub)
    assert (hub.version, hub.minor_version) == (3, 2)
    assert hub.options[toggle_key(CONF_PACING_HORIZON_ENTITY_ID)] is False
    assert toggle_key(CONF_PACING_ENERGY_ENTITY_ID) not in hub.options


async def test_a_new_setup_offers_the_links_switched_on(hass):
    from custom_components.dynamic_ocpp_evse.config_flow.schemas import _build_hub_grid_schema
    from custom_components.dynamic_ocpp_evse.insights.link import toggle_key

    fields = {str(marker): marker for marker, _ in _build_hub_grid_schema(hass, {})}
    for key in (CONF_PACING_ENERGY_ENTITY_ID, CONF_PACING_HORIZON_ENTITY_ID, CONF_FORECAST_EXCESS_FULL_ENTITY_ID):
        assert fields[toggle_key(key)].default() is True
    keys = list(fields)
    assert keys.index(toggle_key(CONF_PACING_ENERGY_ENTITY_ID)) + 1 == keys.index(CONF_PACING_ENERGY_ENTITY_ID)
