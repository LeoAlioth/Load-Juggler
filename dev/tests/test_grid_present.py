"""Grid present sensor (JUG-53): a lost grid is off-grid for the allocation.

Machine-authored tests - not yet human-reviewed.

The Juggler cannot tell a lost grid from an idle one: the CTs read 0 and that
looks like full grid headroom, so a charger keeps its allocation and the
inverter carries it from the battery. With the hub's grid present sensor
reading off, the cycle runs as an off-grid site does - no grid headroom, solar
and the battery above its minimum only.

The rig is the closed loop of test_offgrid_battery_household.py on a grid-tied
site: a grid CT on phase A, an 11 A breaker, a steady 1 kW house and a battery
below its minimum SOC, no sun. A 6-32 A Standard charger runs at what the
breaker leaves (6.7 A); while the grid is gone the battery carries the bus.
"""

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_ocpp_evse.calculations.full_charge import grid_present
from custom_components.dynamic_ocpp_evse.const import (
    CONF_BATTERY_MAX_CHARGE_POWER,
    CONF_BATTERY_MAX_DISCHARGE_POWER,
    CONF_BATTERY_POWER_ENTITY_ID,
    CONF_BATTERY_SOC_ENTITY_ID,
    CONF_ENTITY_ID,
    CONF_GRID_PRESENT_ENTITY_ID,
    CONF_INVERTER_MAX_POWER,
    CONF_MAIN_BREAKER_RATING,
    CONF_NAME,
    CONF_PHASE_A_CURRENT_ENTITY_ID,
    CONF_PHASE_VOLTAGE,
    DOMAIN,
    ENTRY_TYPE,
    ENTRY_TYPE_HUB,
)

from .closed_loop import AMPS, BATTERY_PCT, SOC_BOUNDS, V, WATTS, close_loop, evse_entry, slew
from .conftest import with_inverter

HOUSE_A = 1000.0 / V
GRID = "sensor.gp_grid_current"
BATTERY = "sensor.gp_battery_power"
SOC = "sensor.gp_battery_soc"
CAR = "sensor.gp_evse_current"
STATUS = "sensor.gp_evse_status_connector"
PRESENT = "binary_sensor.gp_inverter_grid"
PHASE = 40  # cycles per phase of the test: present, lost, present again


def test_only_off_or_false_is_a_lost_grid():
    for state in ("off", "OFF", "false", "False"):
        assert grid_present(state) is False
    for state in ("on", "true", "unavailable", "unknown", None, "", "42"):
        assert grid_present(state) is True


def _hub(present_sensor=True):
    options = {
        CONF_PHASE_VOLTAGE: int(V),
        CONF_MAIN_BREAKER_RATING: 11,
        CONF_PHASE_A_CURRENT_ENTITY_ID: GRID,
        CONF_INVERTER_MAX_POWER: 6000,
        CONF_BATTERY_SOC_ENTITY_ID: SOC,
        CONF_BATTERY_POWER_ENTITY_ID: BATTERY,
        CONF_BATTERY_MAX_DISCHARGE_POWER: 5000,
        CONF_BATTERY_MAX_CHARGE_POWER: 5000,
    }
    if present_sensor:
        options[CONF_GRID_PRESENT_ENTITY_ID] = PRESENT
    return MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=4, title="Grid Hub",
        data={CONF_NAME: "Grid Hub", CONF_ENTITY_ID: "gp_hub", ENTRY_TYPE: ENTRY_TYPE_HUB},
        options=options,
    )


async def _run(hass, lost_state="off", present_sensor=True):
    """Grid present for PHASE cycles, ``lost_state`` for PHASE, present again."""
    hub = with_inverter(hass, _hub(present_sensor))
    hass.states.async_set(STATUS, "Charging")
    hass.states.async_set(SOC, "15", BATTERY_PCT)  # below the 20 % minimum
    draw = 0.0

    def plant(i, command):
        nonlocal draw
        lost = PHASE <= i < 2 * PHASE
        hass.states.async_set(PRESENT, lost_state if lost else "on")
        draw = slew(draw, command, 100.0)
        if lost and lost_state == "off":
            # the inverter carries the house and the car from the battery
            hass.states.async_set(GRID, "0.0", AMPS)
            hass.states.async_set(BATTERY, f"{(HOUSE_A + draw) * V:.1f}", WATTS)
        else:
            hass.states.async_set(GRID, f"{HOUSE_A + draw:.3f}", AMPS)
            hass.states.async_set(BATTERY, "0.0", WATTS)
        hass.states.async_set(CAR, f"{draw:.3f}", AMPS)
        return {"draw": draw}

    return await close_loop(
        hass, hub, evse_entry(hub, "gp_evse"), 3 * PHASE, plant,
        at="2026-12-06 20:00:00+00:00", hub_data=SOC_BOUNDS,
    )


async def test_a_lost_grid_takes_the_chargers_grid_allocation_away(hass):
    trace = await _run(hass)
    before, lost, back = trace[PHASE - 1], trace[2 * PHASE - 1], trace[-1]

    # on the grid: what the 11 A breaker leaves after the 1 kW house
    assert before["permit"] >= 6.0
    assert before["result"]["grid_lost"] is False
    assert before["result"]["hub_status"] == "OK"

    # grid gone: solar 0, the battery below its minimum - nothing to give
    assert lost["permit"] == 0.0
    assert lost["result"]["grid_lost"] is True
    assert lost["result"]["available_grid_current"] in (0, 0.0, None)
    assert lost["result"]["hub_status"] == "Grid lost - running on battery"
    # the cut is at once, not after a ramp
    assert trace[PHASE + 1]["permit"] == 0.0

    # grid back: the allocation returns
    assert back["permit"] >= 6.0
    assert back["result"]["grid_lost"] is False
    assert back["result"]["hub_status"] == "OK"


async def test_an_unavailable_sensor_is_a_present_grid(hass):
    trace = await _run(hass, lost_state="unavailable")
    assert all(row["permit"] >= 6.0 for row in trace[PHASE:2 * PHASE])
    assert all(row["result"]["grid_lost"] is False for row in trace)


async def test_no_sensor_changes_nothing(hass):
    trace = await _run(hass, present_sensor=False)
    # Without it the lost grid reads as an idle one (the CT at 0 A): the charger
    # keeps its allocation and the battery carries it - the reason for JUG-53.
    assert all(row["result"]["grid_lost"] is False for row in trace)
    assert trace[2 * PHASE - 1]["permit"] >= 6.0
