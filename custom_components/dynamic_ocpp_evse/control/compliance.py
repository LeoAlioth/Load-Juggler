import logging
import math
import time
from datetime import datetime, timezone
from ..const import (
    DOMAIN,
    PHASE_SWITCH_SETTLE_S,
    RT_PHASE_SWITCH_AT,
    HARD_RESET_COOLDOWN_SECONDS,
    AUTO_RESET_COOLDOWN_SECONDS,
    AUTO_RESET_MISMATCH_SECONDS,
    ESCALATION_PROFILE_RESET_LIMIT,
    COMPLIANCE_IDLE_CONNECTOR_STATUSES,
    FIRMWARE_BUSY_STATES,
    FIRMWARE_BUSY_HOLD_SECONDS,
    COMPLIANCE_TOLERANCE,
    DEAD_BAND,
    CONF_ENTITY_ID,
    CONF_CHARGER_ID,
    CONF_EVSE_CURRENT_OFFERED_ENTITY_ID,
    CONF_EVSE_POWER_OFFERED_ENTITY_ID,
    CONF_FILTER_DEAD_BAND,
    CONF_PHASE_VOLTAGE,
    DEFAULT_PHASE_VOLTAGE,
    EVSE_RT_COMMANDED_LIMIT,
    EVSE_RT_READOUT_WATCH,
    CONF_OCPP_DEVICE_ID,
)
from ..engine.readout_watch import normal_gap
from ..helpers import get_entry_value, load_label
from .. import units

_LOGGER = logging.getLogger(__name__)

# The charger's own current setting, read over OCPP (a go-eCharger's ``amp``).
# Under the command it caps what the charger offers whatever profile it
# accepted - the third site's Nova sat at 6 A on 19-20 Nov and compliance ran
# three resets and a hard reboot for nothing (JUG-46).
OCPP_KEY_STATION_MAX = "Station-MaxCurrent"
# runtime: the charger's limit while it holds the offer under the command (A), shown by the status
EVSE_RT_CHARGER_LIMIT = "charger_limit"


def _issue_id(sensor) -> str:
    return f"charger_limited_{sensor.config_entry.entry_id}"


def charger_limits_itself(sensor, offered: float, commanded: float, tolerance: float) -> bool:
    """Is the offer under the command the charger's OWN current setting? True
    holds back the escalating resets: while the setting is being read (in the
    background, once per episode) and when it is about the offer. False when
    the charger has no such key or its setting is not what holds the offer."""
    runtime = getattr(sensor, "_runtime", None)
    if runtime is None or offered <= 0.0:
        return False                     # 0 A offered is no current setting: the resets stand
    rt = runtime()
    known = rt.get("_station_max")
    if known is None:
        devid = get_entry_value(sensor.config_entry, CONF_OCPP_DEVICE_ID, None)
        if not devid:
            return False
        rt["_station_max"] = "pending"

        async def _read():
            from .ocpp import read_charger_setting
            value = await read_charger_setting(sensor.hass, devid, OCPP_KEY_STATION_MAX)
            try:
                rt["_station_max"] = float(value)
            except (TypeError, ValueError):
                rt["_station_max"] = "n/a"

        sensor.hass.async_create_task(_read())
        return True
    if known == "pending":
        return True
    if not isinstance(known, float) or abs(known - offered) > 1.0 or known >= commanded - tolerance:
        return False
    if rt.get(EVSE_RT_CHARGER_LIMIT) != known:
        rt[EVSE_RT_CHARGER_LIMIT] = known
        _LOGGER.warning(
            "%s: the charger's own current setting is %.0f A, under the %.1f A Load Juggler allows - "
            "raise it in the charger's app; no reset is sent for it",
            load_label(sensor), known, commanded,
        )
        from homeassistant.helpers import issue_registry as ir

        ir.async_create_issue(
            sensor.hass, DOMAIN, _issue_id(sensor), is_fixable=False,
            severity=ir.IssueSeverity.WARNING, translation_key="charger_limited",
            translation_placeholders={"name": load_label(sensor), "limit": f"{known:.0f}",
                                      "allowed": f"{commanded:.0f}"},
        )
    return True


def clear_charger_limit(sensor) -> None:
    """The offer follows the command again: forget the limit, read it afresh next time."""
    runtime = getattr(sensor, "_runtime", None)
    if runtime is None:
        return
    rt = runtime()
    rt.pop("_station_max", None)
    if rt.pop(EVSE_RT_CHARGER_LIMIT, None) is not None:
        from homeassistant.helpers import issue_registry as ir

        ir.async_delete_issue(sensor.hass, DOMAIN, _issue_id(sensor))


def _charger_id(sensor):
    """The OCPP charge point id the charger's own entities are named after."""
    return sensor.config_entry.data.get(CONF_CHARGER_ID) or sensor.config_entry.data.get(CONF_ENTITY_ID)


def firmware_busy(sensor) -> bool:
    """The charger said, within FIRMWARE_BUSY_HOLD_SECONDS, that it is
    fetching or installing firmware - see FIRMWARE_BUSY_STATES."""
    charger_id = _charger_id(sensor)
    state = sensor.hass.states.get(f"sensor.{charger_id}_status_firmware") if charger_id else None
    if state is None or state.state not in FIRMWARE_BUSY_STATES:
        return False
    changed = getattr(state, "last_changed", None)
    return changed is not None and (datetime.now(timezone.utc) - changed).total_seconds() < FIRMWARE_BUSY_HOLD_SECONDS


def _readout_gap(sensor):
    """The longest recent gap between the charger's meter readings, in
    seconds (engine/readout_watch.py) - None until the watch has learned it,
    or on a load that has none."""
    runtime = getattr(sensor, "_runtime", None)
    state = runtime().get(EVSE_RT_READOUT_WATCH) if callable(runtime) else None
    return normal_gap(state) if state else None


def _clear_mismatch(sensor) -> None:
    """Forget the current disagreement: the count that is published and the
    clock that decides. Every path that used to zero the count goes through
    here, so the two can never come apart."""
    sensor._mismatch_count = 0
    sensor._mismatch_since = None


async def check_profile_compliance(
    sensor, limit: float, dynamic_control_on: bool
) -> None:
    """Check if the charger is following commanded profiles and auto-reset if not."""
    if not dynamic_control_on or limit <= 0:
        _clear_mismatch(sensor)
        return

    if sensor._last_commanded_limit is None or sensor._last_commanded_limit <= 0:
        return

    if sensor._last_hard_reset_at is not None:
        elapsed = (datetime.now(timezone.utc) - sensor._last_hard_reset_at).total_seconds()
        if elapsed < HARD_RESET_COOLDOWN_SECONDS:
            _clear_mismatch(sensor)
            return

    if sensor._last_auto_reset_at is not None:
        elapsed = (datetime.now(timezone.utc) - sensor._last_auto_reset_at).total_seconds()
        if elapsed < AUTO_RESET_COOLDOWN_SECONDS:
            _clear_mismatch(sensor)
            return

    # A charger switching between one and three phases sits at 0 A for a few
    # seconds and its offered current lags: not a failure to follow the profile.
    runtime = getattr(sensor, "_runtime", None)
    switched_at = runtime().get(RT_PHASE_SWITCH_AT, -math.inf) if callable(runtime) else -math.inf
    if time.monotonic() - switched_at < PHASE_SWITCH_SETTLE_S:
        _clear_mismatch(sensor)
        return

    connector_status_state = sensor.hass.states.get(sensor._connector_status_entity)
    connector_status = units.state_or_unknown(connector_status_state)
    # No car, or a status we cannot read - nothing to be compliant about.
    if connector_status == "Available" or units.is_unavailable_state(connector_status):
        _clear_mismatch(sensor)
        return
    # The car is not drawing, or the charger is updating itself: nothing a
    # reset could fix, and a reset mid-update is one that can hurt.
    if connector_status in COMPLIANCE_IDLE_CONNECTOR_STATUSES or firmware_busy(sensor):
        _clear_mismatch(sensor)
        return

    # Options-first, like every other charger field: the options charger page
    # rewrites the whole OCPP sensor set when the charger is re-pointed.
    current_offered_entity_id = get_entry_value(
        sensor.config_entry, CONF_EVSE_CURRENT_OFFERED_ENTITY_ID, None
    )
    power_offered_entity_id = get_entry_value(
        sensor.config_entry, CONF_EVSE_POWER_OFFERED_ENTITY_ID, None
    )

    current_offered = units.read_number(sensor.hass, current_offered_entity_id)

    if current_offered is None and power_offered_entity_id:
        state = sensor.hass.states.get(power_offered_entity_id)
        if not units.is_unavailable(state):
            try:
                # kW-aware (units.py): decoding a kW reading as W would put the
                # offered current a thousandfold below what we commanded, and
                # every cycle would then look like a compliance failure.
                power_w = units.to_watts(
                    float(state.state),
                    state.attributes.get("unit_of_measurement"),
                )
                # Must mirror the command-side encoding in control/ocpp.py: the
                # W limit is sent as A × V × _car_active_phases. Decoding with the
                # hardware _phases instead would understate the offered current for
                # a 1-phase car on a multi-phase EVSE (e.g. 3680W/3φ = 5.3A vs the
                # 16A commanded), producing a perpetual compliance mismatch.
                #
                # Field-unvalidated firmware assumption: power_offered echoes the
                # commanded TOTAL power. If a watts-mode charger reports per-phase
                # or measured power instead, this comparison misfires (symptom:
                # false mismatches → escalating resets on a compliant charger) -
                # adjust only this decode to what that firmware actually echoes.
                phases = sensor._car_active_phases or sensor._phases or 1
                # Options-first (get_entry_value), exactly like the command side
                # in control/ocpp.py: the hub reconfigure flow writes the edited
                # voltage to entry.options, and decoding with a stale data-side
                # voltage would fake a permanent compliance mismatch.
                voltage = DEFAULT_PHASE_VOLTAGE
                if sensor.hub_entry:
                    voltage = (
                        get_entry_value(
                            sensor.hub_entry, CONF_PHASE_VOLTAGE, DEFAULT_PHASE_VOLTAGE
                        )
                        or DEFAULT_PHASE_VOLTAGE
                    )
                if voltage > 0 and phases > 0:
                    current_offered = power_w / (voltage * phases)
                    _LOGGER.debug(
                        "Using power_offered fallback for %s: %.0fW → %.1fA "
                        "(voltage=%dV, phases=%d)",
                        load_label(sensor),
                        power_w,
                        current_offered,
                        voltage,
                        phases,
                    )
            except (ValueError, TypeError):
                pass

    # A NaN offered current would make every comparison below False and hide a
    # real mismatch forever - treat it as no reading at all.
    if units.is_unusable_number(current_offered):
        return

    # The hub's Filters page dead band, when this load knows its hub. The
    # tolerance is fixed, not scaled by the update frequency: it used to be
    # RAMP_DOWN_RATE x update_frequency (6 A at 30 s), which let a charger
    # capped at 10 A against a 16 A command go unflagged (2026-10-04). A ramp's
    # lag is the skip below's job, not the tolerance's.
    hub = getattr(sensor, "hub_entry", None)
    dead_band = get_entry_value(hub, CONF_FILTER_DEAD_BAND, DEAD_BAND) if hub else DEAD_BAND
    tolerance = max(dead_band, COMPLIANCE_TOLERANCE)

    # Skip while the commanded limit is still ramping - the charger's offered
    # current legitimately lags a ramp (up or down), which a single-sample diff
    # cannot tell apart from genuine non-compliance. The Schmitt trigger holds a
    # steady-state command within DEAD_BAND, so a larger change means a ramp.
    prev_limit = getattr(sensor, "_last_compliance_limit", None)
    sensor._last_compliance_limit = sensor._last_commanded_limit
    if prev_limit is not None and abs(sensor._last_commanded_limit - prev_limit) > dead_band:
        _clear_mismatch(sensor)
        return

    # Judged no faster than the charger reports. The offered current is read
    # off the charger's meter values, and a charger that sends them only now
    # and then shows a stale figure for that long after every command: a
    # go-eCharger V4 with no transaction running sent clock-aligned values
    # every 15 minutes, so judged in 60 s it drew a hard reset every 12.5
    # minutes - 44 reboots in ten days (2026-10-02). The window is the
    # readout's own longest gap where that is longer.
    window = max(AUTO_RESET_MISMATCH_SECONDS, _readout_gap(sensor) or 0.0)

    diff = abs(current_offered - sensor._last_commanded_limit)
    if diff > tolerance:
        # The count is the published diagnostic; the clock is the decision.
        # Timestamped rather than counted, like the draw-settle detector: a
        # count of checks is a duration only once you know update_frequency.
        sensor._mismatch_count += 1
        if sensor._mismatch_since is None:
            sensor._mismatch_since = time.monotonic()
        mismatched_s = time.monotonic() - sensor._mismatch_since
        _LOGGER.debug(
            "Profile mismatch for %s: commanded=%.1fA, offered=%.1fA, diff=%.1fA "
            "(%d checks, %.0f/%.0f s)",
            load_label(sensor),
            sensor._last_commanded_limit,
            current_offered,
            diff,
            sensor._mismatch_count,
            mismatched_s,
            window,
        )
    else:
        if sensor._mismatch_count > 0:
            _LOGGER.debug(
                "Profile compliance restored for %s (was at %d cycles, %d resets)",
                load_label(sensor),
                sensor._mismatch_count,
                sensor._profile_reset_count,
            )
        _clear_mismatch(sensor)
        sensor._profile_reset_count = 0
        clear_charger_limit(sensor)
        return

    if mismatched_s >= window and current_offered < sensor._last_commanded_limit and charger_limits_itself(
        sensor, current_offered, sensor._last_commanded_limit, tolerance
    ):
        _clear_mismatch(sensor)
        sensor._profile_reset_count = 0
        return

    if mismatched_s >= window:
        _clear_mismatch(sensor)
        sensor._profile_reset_count += 1

        if sensor._profile_reset_count >= ESCALATION_PROFILE_RESET_LIMIT:
            _LOGGER.warning(
                "Escalating to hard reset for %s: profile reset failed %d times",
                load_label(sensor),
                sensor._profile_reset_count,
            )
            await perform_hard_reset(sensor)
            sensor._profile_reset_count = 0
            sensor._last_hard_reset_at = datetime.now(timezone.utc)
            sensor._last_auto_reset_at = None
        else:
            _LOGGER.info(
                "Auto-reset %d/%d for %s: charger offered %.1fA but we commanded %.1fA",
                sensor._profile_reset_count,
                ESCALATION_PROFILE_RESET_LIMIT,
                load_label(sensor),
                current_offered,
                sensor._last_commanded_limit,
            )
            sensor._last_auto_reset_at = datetime.now(timezone.utc)
            try:
                await sensor.hass.services.async_call(
                    DOMAIN,
                    "reset_ocpp_evse",
                    {"entry_id": sensor.config_entry.entry_id},
                )
            except Exception as e:
                _LOGGER.error(
                    "Auto-reset service call failed for %s: %s", load_label(sensor), e
                )


async def perform_hard_reset(sensor) -> None:
    """Perform an OCPP hard reset by pressing the charger's reset button entity."""
    # The OCPP reset button is named after the OCPP charge point ID, not the
    # Load Juggler entity_id - same resolution as the connector/control
    # entities in load.py and hub_calculation.py.
    charger_id = _charger_id(sensor)
    if not charger_id:
        _LOGGER.error(
            "Cannot hard reset %s: no OCPP charger ID configured", load_label(sensor)
        )
        return

    reset_entity_id = f"button.{charger_id}_reset"
    state = sensor.hass.states.get(reset_entity_id)

    if state is None:
        _LOGGER.warning(
            "Hard reset entity %s not found for %s - falling back to profile reset",
            reset_entity_id,
            load_label(sensor),
        )
        try:
            await sensor.hass.services.async_call(
                DOMAIN,
                "reset_ocpp_evse",
                {"entry_id": sensor.config_entry.entry_id},
            )
        except Exception as e:
            _LOGGER.error(
                "Fallback profile reset failed for %s: %s", load_label(sensor), e
            )
        return

    _LOGGER.info("Hard OCPP reset for %s via %s", load_label(sensor), reset_entity_id)
    # A rebooting charger may come back on its own default limit rather than
    # the one last recorded as accepted, so that record stops being a fact
    # about it until the next command lands (see the same step in the
    # reset_ocpp_evse service, which the fallback above goes through).
    sensor._runtime().pop(EVSE_RT_COMMANDED_LIMIT, None)
    try:
        await sensor.hass.services.async_call(
            "button",
            "press",
            {"entity_id": reset_entity_id},
            blocking=True,
        )
    except Exception as e:
        _LOGGER.error("Hard reset failed for %s: %s", load_label(sensor), e)
