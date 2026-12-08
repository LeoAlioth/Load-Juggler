"""OCPP connector states: the charge-control switch (RemoteStartTransaction)
waits for a charger that starts its own transaction - Home's EVBox started one
6 s after the plug and the remote start sent in that window was rejected
(2026-11-29) - and a Faulted connector does not read as charging (JUG-38)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from custom_components.dynamic_ocpp_evse.const import EVSE_RT_REMOTE_START_LEARNED, REMOTE_START_ALWAYS, REMOTE_START_NEVER
from custom_components.dynamic_ocpp_evse.control.ocpp import (
    REMOTE_START_BACKOFF_S,
    REMOTE_START_SETTLE_S,
    learn_remote_start,
    note_remote_start,
    remote_start_due,
    remote_start_wait_over,
)
from custom_components.dynamic_ocpp_evse.control.status import determine_charging_status

NOW = datetime(2026, 11, 29, 10, 51, 34, tzinfo=timezone.utc)


def _status(seconds_ago):
    return SimpleNamespace(state="Preparing", last_changed=NOW - timedelta(seconds=seconds_ago))


def test_no_remote_start_in_the_seconds_after_the_plug():
    assert not remote_start_due(_status(6), NOW)
    assert not remote_start_due(_status(REMOTE_START_SETTLE_S - 1), NOW)


def test_a_remote_start_once_the_status_has_held():
    assert remote_start_due(_status(REMOTE_START_SETTLE_S), NOW)


def test_nothing_to_wait_on_holds_nothing_up():
    assert remote_start_due(None, NOW)
    assert remote_start_due(SimpleNamespace(state="Preparing"), NOW)


def test_a_faulted_connector_reads_as_a_fault_not_charging():
    """The third site's go-e, 2026-11-05: "Contactor missing", connector Faulted,
    and the status read Charging because a limit was set."""
    assert determine_charging_status(SimpleNamespace(), {}, 16.0, "Faulted", True, 6.0) == "Charger fault"
    assert determine_charging_status(SimpleNamespace(), {}, 0.0, "Faulted", False, 6.0) == "Charger fault"


def test_no_stuck_note_when_the_verdict_was_against_a_0_a_limit():
    """JUG-49, Home's EVBox 2026-11-26: paused at 0 A, its per-phase readings
    stood at 6.1 / 5.6 / 5.5 A and the watch rightly controlled on 0 A - but every
    pause read '(readout stuck ...)'. Against a real limit the note stays."""
    from custom_components.dynamic_ocpp_evse.entities.readout import status_with_readout_note

    held = {"stuck": True, "stuck_how": "above_limit", "stuck_limit": 0.0}
    assert status_with_readout_note("Paused: 124s", held) == "Paused: 124s"
    cut = {"stuck": True, "stuck_how": "above_limit", "stuck_limit": 8.0}
    assert status_with_readout_note("Charging", cut) != "Charging"


def test_always_starts_at_once_and_never_never_does():
    assert remote_start_due(_status(1), NOW, mode=REMOTE_START_ALWAYS)
    assert not remote_start_due(_status(3600), NOW, mode=REMOTE_START_NEVER)


def test_auto_learns_a_charger_that_starts_by_itself():
    """Home's EVBox: plugged in, its own session within seconds, no start of ours - 'self'."""
    rt = {}
    learn_remote_start(rt, plugged_in=True, session_on=False)
    assert EVSE_RT_REMOTE_START_LEARNED not in rt
    learn_remote_start(rt, plugged_in=True, session_on=True)
    assert rt[EVSE_RT_REMOTE_START_LEARNED] == "self"
    # it still waits the settle time at the next plug-in, so it is never raced
    assert not remote_start_due(_status(6), NOW, learned="self")


def test_auto_starts_at_once_once_a_charger_was_seen_waiting():
    """A charger that needs a start: the first plug-in waits, sends, and learns 'needs'
    (send_ocpp_command); from then on the start goes out at once."""
    assert remote_start_due(_status(2), NOW, learned="needs")
    rt = {"_remote_start_sent": True, EVSE_RT_REMOTE_START_LEARNED: "needs"}
    learn_remote_start(rt, plugged_in=True, session_on=True)       # our own start began it
    assert rt[EVSE_RT_REMOTE_START_LEARNED] == "needs"
    learn_remote_start(rt, plugged_in=False, session_on=False)     # unplugged: a fresh plug-in
    assert "_remote_start_sent" not in rt and rt[EVSE_RT_REMOTE_START_LEARNED] == "needs"


def test_a_turned_down_remote_start_backs_off():
    """Sean's Huawei, 2026-12-08: the car's own charge timer turns every start down
    (the charger opens a transaction and ends it half a second later, reason Other),
    and a start went out every 15-20 s - up to ~400 an hour. Each start the car
    turns down waits longer for the next: 1, 2, 5, then every 10 minutes."""
    rt = {}
    assert remote_start_wait_over(rt, 0.0)
    for sent_at, wait in ((0.0, 60.0), (60.0, 120.0), (180.0, 300.0), (480.0, 600.0), (1080.0, 600.0)):
        note_remote_start(rt, sent_at)
        learn_remote_start(rt, plugged_in=True, session_on=False)   # switch off again: turned down
        assert not remote_start_wait_over(rt, sent_at + wait - 1)
        assert remote_start_wait_over(rt, sent_at + wait)
    assert REMOTE_START_BACKOFF_S == (60.0, 120.0, 300.0, 600.0)


def test_a_session_or_an_unplug_ends_the_back_off():
    for plugged_in, session_on in ((True, True), (False, False)):
        rt = {}
        note_remote_start(rt, 0.0)
        note_remote_start(rt, 60.0)
        learn_remote_start(rt, plugged_in=plugged_in, session_on=session_on)
        assert remote_start_wait_over(rt, 61.0)


async def test_a_charger_capped_by_its_own_setting_gets_no_resets_and_a_repair(hass):
    """JUG-46, the third site 19-20 Nov: Nova's own current setting was 6 A; it
    accepted every profile and offered 6 A, and compliance ran three resets and a
    hard reboot. The setting is read once; matching the offer, it holds the resets,
    raises a repair and shows in the status; the offer following again clears both."""
    from homeassistant.helpers import issue_registry as ir

    from custom_components.dynamic_ocpp_evse.control import compliance as c

    rt = {"_station_max": 6.0}
    sensor = SimpleNamespace(_runtime=lambda: rt, hass=hass,
                             config_entry=SimpleNamespace(entry_id="nova", data={"name": "Nova"}, options={}, title="Nova"))
    assert c.charger_limits_itself(sensor, 6.0, 16.0, 1.0)
    assert rt[c.EVSE_RT_CHARGER_LIMIT] == 6.0
    assert ir.async_get(hass).async_get_issue("dynamic_ocpp_evse", "charger_limited_nova") is not None
    status_sensor = SimpleNamespace(_runtime=lambda: rt, _grace_started_at=None, _pause_started_at=None,
                                    _operating_mode="Standard", _available_current=16.0, config_entry=sensor.config_entry)
    assert determine_charging_status(status_sensor, {}, 16.0, "Charging", True, 6.0).endswith("(6 A)")
    # a setting that is not what holds the offer: the resets go on
    rt2 = {"_station_max": 32.0}
    assert not c.charger_limits_itself(SimpleNamespace(**{**sensor.__dict__, "_runtime": lambda: rt2}), 6.0, 16.0, 1.0)
    c.clear_charger_limit(sensor)
    assert c.EVSE_RT_CHARGER_LIMIT not in rt and "_station_max" not in rt
    assert ir.async_get(hass).async_get_issue("dynamic_ocpp_evse", "charger_limited_nova") is None


def test_watts_follow_the_chargers_legs_not_the_car():
    """Sean's Huawei divides a W limit by three whatever the car draws on
    (2026-12-08): the profile's phase count is the numberPhases sent, else
    the charger's wired legs."""
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_CHARGER_L1_PHASE, CONF_CHARGER_L2_PHASE, CONF_CHARGER_L3_PHASE,
    )
    from custom_components.dynamic_ocpp_evse.control.ocpp import profile_phases

    def entry(legs):
        return SimpleNamespace(data={}, options=dict(zip(
            (CONF_CHARGER_L1_PHASE, CONF_CHARGER_L2_PHASE, CONF_CHARGER_L3_PHASE), legs)))

    assert profile_phases(None, entry(("B", "A", "C"))) == 3
    assert profile_phases(None, entry(("A", None, None))) == 1
    assert profile_phases(1, entry(("B", "A", "C"))) == 1
