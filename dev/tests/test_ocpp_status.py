"""OCPP connector states: the charge-control switch (RemoteStartTransaction)
waits for a charger that starts its own transaction - Home's EVBox started one
6 s after the plug and the remote start sent in that window was rejected
(2026-11-29) - and a Faulted connector does not read as charging (JUG-38)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from custom_components.dynamic_ocpp_evse.const import EVSE_RT_REMOTE_START_LEARNED, REMOTE_START_ALWAYS, REMOTE_START_NEVER
from custom_components.dynamic_ocpp_evse.control.ocpp import REMOTE_START_SETTLE_S, learn_remote_start, remote_start_due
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
