"""Periodic full charge (JUG-52): the battery to full every N days.

Machine-authored tests - not yet human-reviewed.

Three layers, bottom up: the pure rule (calculations/full_charge.py), the hub
calculation acting on it (the last full stamp, the target raised to full while
due, the slots lifted from the start hour through the outage pre-charge path,
the status notes, held off while the grid is lost), and the Last Full Charge
sensor that carries the stamp across a restart.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from homeassistant.core import State
from homeassistant.util import dt as dt_util

from custom_components.dynamic_ocpp_evse.calculations.full_charge import (
    days_since,
    full_charge_note,
    full_charge_state,
    full_since_after,
    stamp_last_full,
)
from custom_components.dynamic_ocpp_evse.const import (
    DOMAIN,
    LAST_FULL_CHARGE_KEY,
    LAST_FULL_SEEDED_KEY,
)

UTC = timezone.utc
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
D = timedelta(days=1)
H = timedelta(hours=1)


# --- the pure rule -------------------------------------------------------------


def test_full_since_tracks_the_unbroken_stretch():
    assert full_since_after(None, 97, 97, NOW) == NOW
    assert full_since_after(NOW - H, 99, 97, NOW) == NOW - H
    assert full_since_after(NOW - H, 96.9, 97, NOW) is None
    assert full_since_after(NOW - H, None, 97, NOW) is None


def test_full_needs_the_charge_power_under_the_finish_power():
    # charging 300 W at 100 %: absorbing, not full
    assert full_since_after(NOW - H, 100, 97, NOW, -300, 100) is None
    # tailed off under 100 W, or discharging: full
    assert full_since_after(None, 100, 97, NOW, -60, 100) == NOW
    assert full_since_after(NOW - H, 100, 97, NOW, 200, 100) == NOW - H
    # off (0) or no power reading: the SOC alone
    assert full_since_after(None, 100, 97, NOW, -300, 0) == NOW
    assert full_since_after(None, 100, 97, NOW, None, 100) == NOW


def test_the_stamp_waits_for_the_hold():
    old = NOW - 3 * D
    assert stamp_last_full(old, NOW, NOW) == NOW  # hold 0: at once
    assert stamp_last_full(old, NOW - 59 * timedelta(minutes=1), NOW, H) == old
    assert stamp_last_full(old, NOW - H, NOW, H) == NOW
    assert stamp_last_full(old, None, NOW, H) == old


def test_no_stamp_yet_counts_from_now():
    """A new hub is not due on day one."""
    assert stamp_last_full(None, None, NOW, H) == NOW


def test_due_after_n_days():
    assert full_charge_state(14, NOW - 13.9 * D, NOW, 22, False) == (False, False)
    assert full_charge_state(14, NOW - 14 * D, NOW, 22, False) == (True, False)


def test_zero_is_off():
    assert full_charge_state(0, NOW - 100 * D, NOW, 22, False) == (False, False)
    assert full_charge_state(None, NOW - 100 * D, NOW, 22, True) == (False, False)


def test_it_lifts_from_the_start_hour():
    evening = NOW.replace(hour=22)
    assert full_charge_state(14, NOW - 20 * D, evening, 22, False) == (True, True)
    assert full_charge_state(14, NOW - 20 * D, evening - H, 22, False) == (True, False)


def test_once_lifting_it_holds_past_midnight_until_full():
    after_midnight = NOW.replace(hour=1)
    assert full_charge_state(14, NOW - 20 * D, after_midnight, 22, True) == (True, True)
    # full again: not due, and the latch goes with it
    assert full_charge_state(14, after_midnight, after_midnight, 22, True) == (False, False)


def test_an_end_hour_keeps_the_lift_inside_the_window():
    """22-06: on at night, paused in the day, still due; the same hour as the start is no end."""
    due = NOW - 20 * D
    at = lambda h: NOW.replace(hour=h)
    assert full_charge_state(14, due, at(23), 22, False, 6) == (True, True)
    assert full_charge_state(14, due, at(3), 22, True, 6) == (True, True)
    assert full_charge_state(14, due, at(6), 22, True, 6) == (True, False)
    assert full_charge_state(14, due, at(12), 22, False, 6) == (True, False)
    assert full_charge_state(14, due, at(1), 1, False, 6) == (True, True)
    assert full_charge_state(14, due, at(7), 1, True, 6) == (True, False)
    assert full_charge_state(14, due, at(3), 22, True, 22) == (True, True)


def test_the_notes():
    last = NOW - 15.5 * D
    assert days_since(last, NOW) == 15
    assert full_charge_note(True, False, last, NOW) == "Full charge due (last full 15 days ago)"
    assert full_charge_note(True, True, last, NOW) == "Full charge running"
    assert full_charge_note(False, False, last, NOW) is None


# --- the hub calculation -------------------------------------------------------


def _local(day, hour):
    """A frozen-clock string for ``hour`` local time on December ``day``."""
    tz = dt_util.get_default_time_zone()
    return datetime(2026, 12, day, hour, 0, tzinfo=tz).isoformat()


def _rig(hass, **extra):
    from .test_outage_precharge import _rig as outage_rig

    states, calendar, run = outage_rig(hass, **extra)
    runtime = hass.data[DOMAIN]["hubs"][next(iter(hass.data[DOMAIN]["hubs"]))]
    return states, calendar, run, runtime


async def test_a_new_hub_starts_counting_and_is_not_due(hass):
    states, _, run, runtime = _rig(hass)
    states(soc=40)
    result = run(_local(6, 12))
    assert result["outage_precharge"] is False
    assert result["hub_status"] == "OK"
    assert result["last_full_charge"] == dt_util.parse_datetime(_local(6, 12))
    assert runtime[LAST_FULL_SEEDED_KEY] is True


async def test_due_raises_the_target_and_waits_for_the_sun(hass):
    states, _, run, runtime = _rig(hass)
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 15 * D
    result = run(_local(6, 12))
    assert result["battery_soc_target"] == 97  # full: Solar loads wait
    assert result["outage_precharge"] is False  # before 22:00: no lift
    assert result["hub_status"] == "Full charge due (last full 15 days ago)"
    # the clipping advice is not stood down until the lift
    assert result["forecast_battery_max_soc"] is not None


async def test_not_due_changes_nothing(hass):
    states, _, run, runtime = _rig(hass)
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 3 * D
    result = run(_local(6, 12))
    assert result["battery_soc_target"] == 77  # as test_outage_precharge's "unchanged"
    assert result["outage_precharge"] is False
    assert result["hub_status"] == "OK"


async def test_from_the_start_hour_the_slots_lift_until_full(hass):
    states, _, run, runtime = _rig(hass)
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 15 * D

    result = run(_local(6, 22))
    assert result["outage_precharge"] is True  # the SOC write-control lifts
    assert result["hub_status"] == "Full charge running"
    # the clipping advice stands down as for the outage pre-charge
    assert result["forecast_battery_max_soc"] is None
    assert result["forecast_charge_limit_w"] is None

    # past midnight, before 22:00 again: it carries on
    result = run(_local(7, 2))
    assert result["outage_precharge"] is True
    assert result["hub_status"] == "Full charge running"

    # the battery reaches Full SOC still taking 500 W: absorbing, not full yet
    states(soc=97)
    result = run(_local(7, 3))
    assert result["outage_precharge"] is True
    assert result["hub_status"] == "Full charge running"
    result = run(_local(7, 4))
    assert result["outage_precharge"] is True  # an hour at 97 % but absorbing

    # the charge tails off under 100 W: the slots stay at full for the hold (60 min)
    hass.states.async_set(
        "sensor.dst_battery_power", "-50",
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    for _ in range(10):  # the power reading is smoothed: let it settle
        result = run(_local(7, 4))
    assert result["outage_precharge"] is True

    # an hour full: restamped, back to normal
    result = run(_local(7, 5))
    assert result["outage_precharge"] is False
    assert result["last_full_charge"] == dt_util.parse_datetime(_local(7, 5))
    assert result["hub_status"] == "OK"
    assert runtime[LAST_FULL_SEEDED_KEY] is False

    # and the next evening there is nothing to do
    states(soc=85)
    assert run(_local(7, 22))["outage_precharge"] is False


async def test_the_start_hour_is_the_setting(hass):
    states, _, run, runtime = _rig(hass, full_charge_start_hour=13)
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 15 * D
    assert run(_local(6, 12))["outage_precharge"] is False
    assert run(_local(6, 13))["outage_precharge"] is True


async def test_the_end_hour_pauses_the_lift(hass):
    states, _, run, runtime = _rig(hass, full_charge_start_hour=13, full_charge_end_hour=15)
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 15 * D
    assert run(_local(6, 14))["outage_precharge"] is True
    assert run(_local(6, 15))["outage_precharge"] is False


async def test_zero_days_is_off(hass):
    states, _, run, runtime = _rig(hass, full_charge_every_days=0)
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 100 * D
    result = run(_local(6, 22))
    assert result["outage_precharge"] is False
    assert result["battery_soc_target"] == 77
    assert result["hub_status"] == "OK"


async def test_no_lift_while_the_grid_is_lost(hass):
    """JUG-53: the lift waits for the grid, and resumes when it is back."""
    states, _, run, runtime = _rig(hass, grid_present_entity_id="binary_sensor.grid")
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 15 * D
    hass.states.async_set("binary_sensor.grid", "off")
    result = run(_local(6, 22))
    assert result["outage_precharge"] is False
    assert result["hub_status"] == "Grid lost - running on battery"
    hass.states.async_set("binary_sensor.grid", "on")
    result = run(_local(7, 1))  # after midnight: the latch survived the loss
    assert result["outage_precharge"] is True
    assert result["hub_status"] == "Full charge running"


async def test_an_outage_note_takes_precedence(hass):
    from .test_outage_precharge import CAL

    states, calendar, run, runtime = _rig(hass, outage_entity_id=CAL)
    states(soc=85)
    at = dt_util.parse_datetime(_local(6, 12))
    runtime[LAST_FULL_CHARGE_KEY] = at - 15 * D
    calendar("on", at - H, at + 2 * H)
    result = run(_local(6, 12))
    assert result["outage_precharge"] is True
    assert result["hub_status"].startswith("Pre-charging for the planned outage")


async def test_an_off_grid_site_is_never_due(hass):
    states, _, run, runtime = _rig(hass, phase_a_current_entity_id=None)
    states(soc=85)
    runtime[LAST_FULL_CHARGE_KEY] = dt_util.parse_datetime(_local(6, 12)) - 15 * D
    result = run(_local(6, 22))
    assert result["outage_precharge"] is False
    assert result["battery_soc_target"] == 77


# --- the Last Full Charge sensor -------------------------------------------------


async def _added(hass, runtime, last_state):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.dynamic_ocpp_evse.entities.hub import (
        LoadJugglerHubLastFullChargeSensor,
    )

    hub = MockConfigEntry(domain=DOMAIN, data={"name": "Hub"})
    hass.data.setdefault(DOMAIN, {}).setdefault("hubs", {})[hub.entry_id] = runtime
    sensor = LoadJugglerHubLastFullChargeSensor(hass, hub, "Hub", "hub")
    sensor.entity_id = "sensor.hub_last_full_charge"
    with patch.object(sensor, "async_get_last_state", AsyncMock(return_value=last_state)):
        await sensor.async_added_to_hass()
    return sensor


async def test_the_restored_stamp_seeds_the_engine(hass):
    stamp = datetime(2026, 11, 30, 21, 15, tzinfo=UTC)
    runtime = {}
    sensor = await _added(hass, runtime, State("sensor.hub_last_full_charge", stamp.isoformat()))
    assert runtime[LAST_FULL_CHARGE_KEY] == stamp
    assert sensor.native_value == stamp


async def test_the_restored_stamp_replaces_the_engines_first_seen_seed(hass):
    stamp = datetime(2026, 11, 30, 21, 15, tzinfo=UTC)
    runtime = {LAST_FULL_CHARGE_KEY: NOW, LAST_FULL_SEEDED_KEY: True}
    await _added(hass, runtime, State("sensor.hub_last_full_charge", stamp.isoformat()))
    assert runtime[LAST_FULL_CHARGE_KEY] == stamp
    assert runtime[LAST_FULL_SEEDED_KEY] is False


async def test_a_real_stamp_since_the_start_is_kept(hass):
    stamp = datetime(2026, 11, 30, 21, 15, tzinfo=UTC)
    runtime = {LAST_FULL_CHARGE_KEY: NOW, LAST_FULL_SEEDED_KEY: False}
    await _added(hass, runtime, State("sensor.hub_last_full_charge", stamp.isoformat()))
    assert runtime[LAST_FULL_CHARGE_KEY] == NOW


async def test_nothing_to_restore_leaves_the_engine_alone(hass):
    runtime = {}
    for state in (None, State("sensor.hub_last_full_charge", "unknown")):
        sensor = await _added(hass, runtime, state)
        assert LAST_FULL_CHARGE_KEY not in runtime
        assert sensor.native_value is None
