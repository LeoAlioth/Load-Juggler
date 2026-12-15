import logging
import math
import time
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import callback
from datetime import datetime, timezone
from ..const import (
    behaviour_type,
    PHASE_SWITCH_SETTLE_S,
    RT_PHASE_SWITCH_AT,
    CONF_LOAD_PRIORITY,
    CONF_BINARY_MIN_OFF_TIME,
    CONF_CHARGE_PAUSE_DURATION,
    CONF_PAUSE_PROFILE_VALIDITY,
    CONF_EVSE_DC_OFF_CURRENT,
    EVSE_DC_OFF_MAX,
    CONF_CONNECTED_TO_PHASE,
    CONF_DEVICE_TYPE,
    CONF_EVSE_MAXIMUM_CHARGE_CURRENT,
    CONF_EVSE_MINIMUM_CHARGE_CURRENT,
    CONF_HUB_ENTRY_ID,
    CONF_PHASES,
    CONF_PHASE_VOLTAGE,
    CONF_SOLAR_GRACE_PERIOD,
    CONF_STATION_MIN_CHARGE_POWER,
    CONF_FILTER_DEAD_BAND,
    CONF_UPDATE_FREQUENCY,
    DEAD_BAND,
    DEFAULT_LOAD_PRIORITY,
    DEFAULT_BINARY_MIN_OFF_TIME,
    DEFAULT_CHARGE_PAUSE_DURATION,
    DEFAULT_PAUSE_PROFILE_VALIDITY,
    DEFAULT_MAX_CHARGE_CURRENT,
    DEFAULT_MIN_CHARGE_CURRENT,
    DEFAULT_PHASE_VOLTAGE,
    DEFAULT_SOLAR_GRACE_PERIOD,
    DEFAULT_STATION_MIN_CHARGE_POWER,
    DEFAULT_UPDATE_FREQUENCY,
    DEVICE_TYPE_EVSE,
    DEVICE_TYPE_HOT_WATER_TANK,
    DEVICE_TYPE_PLUG,
    DEVICE_TYPE_POWER_STATION,
    DEVICE_TYPE_SG_READY,
    DEVICE_TYPE_VARIABLE_LOAD,
    DOMAIN,
    EVSE_MODE_EXCESS,
    EVSE_MODE_SOLAR_ONLY,
    EVSE_MODE_SOLAR_PRIORITY,
    EVSE_RT_READOUT_WATCH,
    EVSE_RT_COMMANDED_PHASES,
    EVSE_RT_PHASE_PAUSE_AT,
    EVSE_RT_PHASES_SINCE,
    EVSE_RT_CLEAR_PAUSE,
    LOAD_RT_SUN_PROBE,
    EVSE_MODE_HOLD,
    VL_RT_LEGS_GREW,
    VL_RT_SIZED_COUNT,
)
from ..helpers import get_entry_value, variable_load_amps
from ..ocpp_discovery import ocpp_charge_control_entity, ocpp_connector_status_entity
from .. import units
from .mixins import LoadEntityMixin, SiteFreshnessMixin
from .readout import readout_attributes
from .sun_probe import sun_probe_attributes
from ..registry import get_hub_for_load
from ..control.smoothing import apply_smoothing, cut_now
from ..control.status import determine_charging_status
from ..control.compliance import check_profile_compliance
from ..control import stamp_command
from ..control.ocpp import (
    phase_pause_over, probe_phase_switching, send_ocpp_command, send_slot_open, told_phases,
)
from ..control.plug import send_plug_command
from ..control.hot_water_tank import send_hot_water_tank_command
from ..control.power_station import send_power_station_command
from ..control.sg_ready import send_sg_ready_command
from ..control.variable_load import send_variable_load_command

_LOGGER = logging.getLogger(__name__)



def min_off_hold(permit, off_since, now, min_off_seconds):
    """Withhold a binary load's permit until it has been off long enough.

    Returns ``(permit, off_since, held)``. ``held`` is the dwell in seconds when
    this call decided one - the value the caller logs - and None otherwise.

    One-directional by construction: the only thing it can do to a permit is
    take it away, so it can never keep a load running past a protective shed.
    That is what lets it apply to every cause at once, unlike the grace hold,
    which has to know WHICH cause it is bridging (see ``grace_modes``).

    ``off_since`` is the caller's stored stamp, returned updated: set on the
    cycle the permit first goes to zero, cleared once the dwell is served, so
    the dwell measures from the shed rather than from the recovery.
    """
    if permit <= 0:
        return permit, off_since if off_since is not None else now, None
    if off_since is None:
        return permit, None, None
    held = now - off_since
    if held < min_off_seconds:
        return 0.0, off_since, held
    return permit, None, held


def soc_floor_reached(hub_data) -> bool:
    """Is the battery sitting at (or under) the floor the engine gated on?

    ``battery_soc_min`` in ``hub_data`` is the HYSTERESIS-WIDENED floor - the
    very number ``_source_limit`` compared against this cycle - so this answers
    "was the minimum SOC the reason the permit collapsed?" without the load
    layer having to know anything else about why.

    Unreadable either way counts as reached: an unknown SOC must not buy a
    ride-through that the protective case would refuse.
    """
    live_soc = hub_data.get("battery_soc")
    gated_floor = hub_data.get("battery_soc_min")
    if live_soc is None or gated_floor is None:
        return True
    return live_soc <= gated_floor


def grace_modes(binary_load, hub_data) -> tuple:
    """Which operating modes may hold a collapsed permit through the grace window.

    Solar Only and Excess always may. Solar Priority was excluded outright
    (decided 2026-08-17) because a grace hold cannot tell WHY the permit
    collapsed and would therefore also bridge a minimum-SOC shed, and that floor
    is protective - it has to act on the cycle it happens.

    That reason is answerable rather than fundamental for a BINARY load: the
    live SOC and the gated floor are both published, so the one cause that must
    never be bridged can be named here (``soc_floor_reached``). Above the floor
    a Solar Priority plug or tank now rides out the other causes - a brief
    inverter saturation, a cloud - instead of cycling its relay; at the floor it
    sheds exactly as before. Nothing holds a load on below its floor.

    Modulating loads are unchanged: in Solar Priority they fall back to a
    grid-backed minimum rather than to zero, so there is no collapse to bridge.
    """
    modes = (EVSE_MODE_SOLAR_ONLY.key, EVSE_MODE_EXCESS.key)
    if binary_load and not soc_floor_reached(hub_data):
        modes = (*modes, EVSE_MODE_SOLAR_PRIORITY.key)
    return modes



def rides_grace(mode, device_type, hub_data, tank_label=None) -> bool:
    """May this load hold a collapsed permit through the grace window?

    The modes grace_modes names - and a tank boosting in Freeze Protection or
    Normal: that boost is on the Excess tier (powered from the Excess pool
    alone), so it rides a cloud like an Excess-mode load. Without it the permit
    collapsed on the first dip and the minimum off time then held it off:
    Kozolec 11 Oct 2026, the bathroom IR panel on for 20 s at a time as the sun
    swung 7.4 -> 4.5 kW. Only the boost - normal heating still sheds at once,
    and below the minimum SOC the tank's label is away, which is never held.
    """
    binary_load = device_type in (DEVICE_TYPE_PLUG, DEVICE_TYPE_HOT_WATER_TANK)
    if mode in grace_modes(binary_load, hub_data):
        return True
    return device_type == DEVICE_TYPE_HOT_WATER_TANK and tank_label == "boost"


class LoadJugglerDeviceSensor(SiteFreshnessMixin, LoadEntityMixin, SensorEntity):
    """Representation of a managed device (EVSE, smart plug, etc.).

    This entity does NOT run the site calculation. Its hub's coordinator
    (sensor.py) runs it once per site cycle and then calls async_process()
    on every load registered under that hub, handing it the shared result.
    Platform polling stays off: a poll would dispatch commands a second time
    on the platform's own scan interval. (Nothing in this integration polls
    anymore - every entity is pushed by the site cycle.)

    Unlike the read-only sensors it does not subscribe to the coordinator
    either - being CALLED by the site cycle is its subscription, and it writes
    its own state at the end of every processed cycle.
    """

    _attr_should_poll = False
    _attr_native_unit_of_measurement = "A"
    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:ev-station"

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        """Initialize the sensor."""
        self._init_entity(
            hass,
            config_entry,
            f"{name} Available Current",
            f"{entity_id}_available_current",
        )
        self.hub_entry = hub_entry
        # Classified out of the registries, shared with the engine (same cache),
        # so a renamed status entity and a multi-connector charger both resolve.
        self._connector_status_entity = ocpp_connector_status_entity(
            hass, config_entry
        )
        self._charge_control_entity = ocpp_charge_control_entity(hass, config_entry)
        self._state = None
        self._phases = None
        # Phase count actually seen drawing, from the engine's live per-load
        # measurement - surfaced as the "detected_phases" attribute and used to
        # encode Watts-mode OCPP limits (control/ocpp.py, control/compliance.py).
        self._car_active_phases = None
        self._operating_mode = None
        self._allocated_current = None
        self._available_current = None
        # UTC timestamp of the last cycle this load was processed without error.
        # None (not datetime.min) until the first one - a naive sentinel next to
        # the tz-aware values written later is a comparison landmine.
        self._last_update = None
        # (available, state, attributes but last_update) as last written - see async_process
        self._last_written = None
        self._pause_started_at = None
        # The connector status last seen (not unavailable), so a charger back
        # from Faulted ends a charge pause - see _async_apply.
        self._prev_connector_status = None
        # The pause whose 0 A profile reached the charger (its _pause_started_at),
        # so the rest of that pause sends nothing - see the EVSE command below -
        # and when that profile is due a refresh (monotonic).
        self._pause_sent_for = None
        self._pause_hold_until = 0.0
        # Has this load ever held a RUNNABLE permit in this process? The charge
        # pause may only arm once it has - see the pause branch for why.
        self._had_runnable_permit = False
        # Did the last site cycle see a shortage (permit and raw permit both
        # under the minimum)? The pause takes two in a row - see its branch.
        self._short_last_cycle = False
        self._grace_started_at = None
        # Binary-load grace state: the last permit the engine actually granted
        # (what the hold re-offers) and a latch so a spent grace window cannot
        # re-arm on the next cycle and duty-cycle the load forever.
        self._binary_last_permit = 0.0
        self._grace_exhausted = False
        # Monotonic stamp of the cycle a binary load's permit went to zero; the
        # minimum-off-time dwell measures from it. None while the load is on.
        self._binary_off_since = None
        self._prev_operating_mode = None
        self._prev_distribution_mode = None
        self._last_set_current = 0
        self._last_set_power = None
        self._ema_current = None
        self._schmitt_current = None
        self._schmitt_state = "rising"
        self._rate_limited_current = None
        self._last_commanded_limit = None
        self._last_compliance_limit = None
        self._last_command_time: float = -float("inf")
        self._mismatch_count = 0
        self._mismatch_since = None   # monotonic; control/compliance
        self._last_auto_reset_at = None
        self._profile_reset_count = 0
        self._last_hard_reset_at = None
        self._charging_status = "Unknown"

    async def async_added_to_hass(self):
        """Register as this hub's load processor.

        The hub coordinator drives every registered processor once per site
        cycle. Registration (not a coordinator reference) is the whole link:
        a load can be set up before its hub's coordinator exists - the next
        hub tick simply picks it up. The entry is released with the entity.
        """
        await super().async_added_to_hass()
        hub_entry_id = self.config_entry.data.get(CONF_HUB_ENTRY_ID)
        processors = (
            self.hass.data.setdefault(DOMAIN, {})
            .setdefault("load_processors", {})
            .setdefault(hub_entry_id, {})
        )
        processors[self.config_entry.entry_id] = self

        @callback
        def _unregister() -> None:
            processors.pop(self.config_entry.entry_id, None)

        self.async_on_remove(_unregister)

    @property
    def native_value(self):
        """The current this load is permitted to draw, in A."""
        return self._state

    @property
    def available(self) -> bool:
        """Available while this load's OWN last processed cycle is recent.

        Keyed on `_last_update` rather than on the hub's publication: this
        entity is served by the site cycle one load at a time, and a load whose
        processing raised (or which was never reached) has a stale permit even
        though hub_data is fresh. None until the first clean cycle, so the
        sensor starts unavailable instead of reporting a permit nobody granted.
        """
        return self._is_fresh(self._last_update)

    @property
    def extra_state_attributes(self):
        """Return load-specific attributes only (site-level data is on hub sensor)."""
        pause_remaining = None
        if self._pause_started_at is not None:
            pause_duration_min = get_entry_value(
                self.config_entry,
                CONF_CHARGE_PAUSE_DURATION,
                DEFAULT_CHARGE_PAUSE_DURATION,
            )
            elapsed = time.monotonic() - self._pause_started_at
            pause_remaining = max(0, round(pause_duration_min * 60 - elapsed))

        grace_remaining = None
        if self._grace_started_at is not None:
            grace_period_min = get_entry_value(
                self.config_entry, CONF_SOLAR_GRACE_PERIOD, DEFAULT_SOLAR_GRACE_PERIOD
            )
            elapsed = time.monotonic() - self._grace_started_at
            grace_remaining = max(0, round(grace_period_min * 60 - elapsed))

        attrs = {
            CONF_PHASES: self._phases,
            "detected_phases": self._car_active_phases,
            "allocated_current": self._allocated_current,
            "last_update": self._last_update,
            "pause_active": self._pause_started_at is not None,
            "pause_remaining_seconds": pause_remaining,
            "grace_active": self._grace_started_at is not None,
            "grace_remaining_seconds": grace_remaining,
            "last_set_current": self._last_set_current,
            "last_set_power": self._last_set_power,
            # Published attribute name predates the charger → load rename and
            # is public API for automations/templates - kept as it shipped.
            "charger_priority": get_entry_value(
                self.config_entry, CONF_LOAD_PRIORITY, DEFAULT_LOAD_PRIORITY
            ),
            "hub_entry_id": self.config_entry.data.get(CONF_HUB_ENTRY_ID),
            "auto_reset_mismatch_count": self._mismatch_count,
            "last_auto_reset": self._last_auto_reset_at,
            "profile_reset_count": self._profile_reset_count,
            "last_hard_reset": self._last_hard_reset_at,
            # Any load type the off-grid sun probe may try (entities/sun_probe.py).
            **sun_probe_attributes(self._runtime().get(LOAD_RT_SUN_PROBE)),
        }
        if (
            self.config_entry.data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_EVSE)
            == DEVICE_TYPE_EVSE
        ):
            attrs.update(
                readout_attributes(
                    self._runtime().get(EVSE_RT_READOUT_WATCH)
                )
            )
        return attrs

    def _variable_load_floor(self, hub_entry) -> float:
        """A variable load's minimum per-leg amps: its bounds are in its
        setpoint unit, over the legs it is sized on - see _build_variable_load()."""
        return variable_load_amps(
            self.config_entry,
            get_entry_value(hub_entry, CONF_PHASE_VOLTAGE, DEFAULT_PHASE_VOLTAGE),
            self._runtime().get(VL_RT_SIZED_COUNT),
        )[0]

    async def async_process(self, hub_data):
        """Apply one site result to this load: state, timers and commands.

        Called by the hub coordinator once per site cycle, after the single
        site calculation. Everything here is per-load - the site result is
        read-only input. Errors are contained so one misbehaving load cannot
        stop its siblings from being served.
        """
        try:
            await self._async_apply(hub_data)
            # Advance on every clean cycle, not only on the cycles that actually
            # dispatch a command (the control/ modules also stamp this): the
            # per-load update_frequency gate returns from _async_apply without
            # sending, and "last_update" is meant to say when this load was last
            # processed.
            self._last_update = datetime.now(timezone.utc)
        except Exception as e:
            _LOGGER.error(
                f"Error updating Load Juggler load sensor {self._attr_name}: {e}",
                exc_info=True,
            )
        # Polling is off and there is no coordinator listener, so this is the
        # one place the entity's state reaches HA. Skipped before the entity is
        # registered (a hub tick can precede HA adding the entity). Written only
        # when something besides last_update changed: the stamp moves every
        # cycle, so every cycle was a new state - at Home three idle loads at 0 A
        # wrote ~1 kB each every 5-10 s, each a new attributes row in the
        # recorder (2026-11-10). Availability is compared too, so a load that
        # stops being processed still turns unavailable.
        if self.hass is not None and self.entity_id:
            attrs = dict(self.extra_state_attributes)
            attrs.pop("last_update", None)
            seen = (self.available, self._state, attrs)
            if seen != self._last_written:
                self._last_written = seen
                self.async_write_ha_state()

    async def _async_apply(self, hub_data):
        """The body of async_process - see its docstring."""
        hub_entry = get_hub_for_load(self.hass, self.config_entry.entry_id)
        if not hub_entry:
            _LOGGER.error("Hub not found for load: %s", self._attr_name)
            return

        self.hub_entry = hub_entry

        self._phases = hub_data.get(CONF_PHASES)
        load_active_phases = hub_data.get("load_active_phases", {})
        self._car_active_phases = load_active_phases.get(
            self.config_entry.entry_id,
            self._phases or 1,
        )
        load_phase_masks = hub_data.get("load_phase_masks", {})
        current_distribution_mode = hub_data.get("distribution_mode")

        load_modes = hub_data.get("load_modes", {})
        self._operating_mode = load_modes.get(self.config_entry.entry_id)

        mode_changed = (
            self._prev_operating_mode is not None
            and self._operating_mode != self._prev_operating_mode
        ) or (
            self._prev_distribution_mode is not None
            and current_distribution_mode != self._prev_distribution_mode
        )

        if mode_changed:
            if self._pause_started_at is not None:
                _LOGGER.info(
                    "Mode changed for %s (operating: %s→%s, distribution: %s→%s) - cancelling charge pause",
                    self._attr_name,
                    self._prev_operating_mode,
                    self._operating_mode,
                    self._prev_distribution_mode,
                    current_distribution_mode,
                )
                self._pause_started_at = None
            if self._grace_started_at is not None:
                _LOGGER.info(
                    "Mode changed for %s - cancelling grace timer", self._attr_name
                )
                self._grace_started_at = None
            # A spent grace window belongs to the mode that spent it.
            self._grace_exhausted = False
            # So does a minimum-off-time dwell: picking a mode is an explicit
            # instruction, and making it wait out a dwell begun under the
            # previous mode would read as the switch simply ignoring the user.
            self._binary_off_since = None
            # ...and the minimum time between phase changes: the new mode may
            # need the other phase count now (Shared beside a one-phase charger
            # left the third site's second go-e paused on three, 2026-11-20).
            self._runtime().pop(EVSE_RT_PHASES_SINCE, None)

        self._prev_operating_mode = self._operating_mode
        self._prev_distribution_mode = current_distribution_mode

        # A reset (Reset OCPP) or a charger back from Faulted ends a charge pause:
        # the reset cleared the pause's 0 A, a fault's reboot lost it, and re-sent
        # it stopped the third site's go-e again 20 s after it came back (2026-11-05).
        status_now = units.state_or_unknown(self.hass.states.get(self._connector_status_entity))
        readable = not units.is_unavailable_state(status_now)
        back_from_fault = readable and self._prev_connector_status == "Faulted" and status_now != "Faulted"
        if (self._runtime().pop(EVSE_RT_CLEAR_PAUSE, False) or back_from_fault) and self._pause_started_at is not None:
            _LOGGER.info("%s: charge pause ended by a reset", self._attr_name)
            self._pause_started_at = None
        if readable:
            self._prev_connector_status = status_now


        # The site-level republish into hass.data is the hub coordinator's job
        # (one writer per cycle) - see publish_hub_data in entities/hub.py.

        load_targets = hub_data.get("load_targets", {})

        if load_targets:
            load_names = hub_data.get("load_names", {})
            load_modes = hub_data.get("load_modes", {})
            load_avail = hub_data.get("load_available", {})
            _LOGGER.debug(
                "Load targets: %s",
                ", ".join(
                    [
                        f"{load_names.get(k, k[-8:])}({load_modes.get(k, '?')}): "
                        f"alloc={v:.1f}A avail={load_avail.get(k, 0):.1f}A"
                        for k, v in load_targets.items()
                    ]
                ),
            )

        # allocated_current = the load's real footprint (measured draw).
        # It is what the "Allocated Current" sensor shows, for every
        # device type - no smoothing, it is a measurement.
        self._allocated_current = round(
            load_targets.get(self.config_entry.entry_id, 0), 1
        )

        # available_current = the permit the engine grants this device,
        # up to its rated/max. It drives the device command. For an EVSE
        # the OCPP charge limit is the permit, smoothed to avoid
        # oscillation; binary loads (plug, tank) use it directly.
        load_avail_data = hub_data.get("load_available", {})
        raw_permit = round(
            load_avail_data.get(self.config_entry.entry_id, 0), 1
        )

        device_type = behaviour_type(
            self.config_entry.data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_EVSE)
        )
        legs_grew = device_type == DEVICE_TYPE_VARIABLE_LOAD and self._runtime().pop(
            VL_RT_LEGS_GREW, False
        )
        # A charger the engine has put on another phase count than its last
        # profile carried: the same restart, and the profile goes out now.
        phase_due = False
        if device_type == DEVICE_TYPE_EVSE:
            probe_phase_switching(self, time.monotonic())
            told = told_phases(self._runtime(), self.config_entry)
            phase_due = told is not None and told != self._runtime().get(
                EVSE_RT_COMMANDED_PHASES, 3
            )
            if phase_due and self._pause_started_at is not None:
                # The pause was for the old phase count's shortage.
                self._pause_started_at = None
        if legs_grew or phase_due:
            # It now draws on more legs than it was sized on (switched back to
            # three phases), or on another phase count than it was last told:
            # the allowance it holds was sized for other legs.
            # Restart the permit from the minimum - the new legs only rise
            # through the ramp - and let the cut (or the stop) go out now,
            # not at the command slot, without the one-cycle confirmation.
            floor = (
                self._variable_load_floor(hub_entry)
                if legs_grew
                else self._runtime().get("min_current") or get_entry_value(
                    self.config_entry, CONF_EVSE_MINIMUM_CHARGE_CURRENT, DEFAULT_MIN_CHARGE_CURRENT
                )
            )
            self._ema_current = self._schmitt_current = self._rate_limited_current = floor
            self._schmitt_state = "rising"
            self._short_last_cycle = True
            # During the pause before the switch (control/ocpp.phase_switch_pause)
            # its 0 A went out on the first cycle; the next send waits for the
            # pause to be over, not every 2-s cycle of it.
            pause_at = self._runtime().get(EVSE_RT_PHASE_PAUSE_AT)
            if pause_at is None or phase_pause_over(
                pause_at, hub_data.get("load_draw", {}).get(self.config_entry.entry_id), time.monotonic()
            ):
                self._last_command_time = -float("inf")
            self._last_commanded_limit = None  # not the cut straight to the new permit
            _LOGGER.info(
                "%s %s - restarting its allowance at %.1f A",
                self._attr_name,
                "draws on more legs than it was sized on" if legs_grew else "changes its phase count",
                floor,
            )
        if device_type in (DEVICE_TYPE_EVSE, DEVICE_TYPE_VARIABLE_LOAD):
            self._available_current = apply_smoothing(
                self, raw_permit, mode_changed, hub_entry
            )
        elif device_type == DEVICE_TYPE_POWER_STATION:
            # Identical to the EVSE, including the fast start from 0. The
            # station used to resume at its MINIMUM charge power instead and
            # ramp up from there, on the reasoning that its permit comes from
            # the volatile Excess pool. But the permit was computed inside
            # every site constraint either way, so the step is as safe here as
            # it is for a charger - and crawling up from the minimum wastes the
            # surplus the load exists to absorb, for as long as the ramp takes.
            self._available_current = apply_smoothing(
                self, raw_permit, mode_changed, hub_entry
            )
        else:
            self._available_current = raw_permit
        if (
            device_type in (DEVICE_TYPE_EVSE, DEVICE_TYPE_VARIABLE_LOAD)
            and self._operating_mode == EVSE_MODE_HOLD.key
        ):
            # Hold: nothing allowed. The engine claims nothing for it, but an
            # inactive load is still offered what is left over.
            raw_permit = self._available_current = 0.0
        self._state = self._available_current

        # The pause/grace floor MUST be the same number the engine floored this
        # load's permit with, or allocation and pause decisions disagree: the
        # engine would keep granting the runtime minimum while this processor
        # measured it against the static one and paused anyway (issue #37).
        # Both branches therefore read the live runtime slider first and fall
        # back to the config value exactly as engine/hub_calculation.py does.
        load_rt = self._runtime()
        pause_s = 60 * get_entry_value(
            self.config_entry, CONF_CHARGE_PAUSE_DURATION, DEFAULT_CHARGE_PAUSE_DURATION
        )
        if device_type == DEVICE_TYPE_POWER_STATION:
            # The station's floor is its minimum charge POWER, not a current -
            # see _build_power_station_load().
            _min_power = load_rt.get(
                "station_min_charge_power"
            ) or get_entry_value(
                self.config_entry,
                CONF_STATION_MIN_CHARGE_POWER,
                DEFAULT_STATION_MIN_CHARGE_POWER,
            )
            _voltage = get_entry_value(
                hub_entry, CONF_PHASE_VOLTAGE, DEFAULT_PHASE_VOLTAGE
            )
            _phases = len(
                get_entry_value(self.config_entry, CONF_CONNECTED_TO_PHASE, "A")
                or "A"
            )
            min_charge_current = _min_power / (_voltage * _phases)
        elif device_type == DEVICE_TYPE_VARIABLE_LOAD:
            min_charge_current = self._variable_load_floor(hub_entry)
        else:
            # Mirrors _build_evse_load(): runtime "Min Current" slider, then
            # the configured minimum. Plugs and tanks never publish
            # "min_current" (they are power-rated), so they keep resolving to
            # the config value.
            min_charge_current = load_rt.get("min_current") or get_entry_value(
                self.config_entry,
                CONF_EVSE_MINIMUM_CHARGE_CURRENT,
                DEFAULT_MIN_CHARGE_CURRENT,
            )
        grace_period_minutes = get_entry_value(
            self.config_entry, CONF_SOLAR_GRACE_PERIOD, DEFAULT_SOLAR_GRACE_PERIOD
        )
        grace_period_seconds = grace_period_minutes * 60

        # Binary loads (plug, tank) run no smoothing pipeline: their permit IS
        # the raw permit, so the EVSE hold gate below - "the smoothed permit dipped
        # under the minimum but the engine still physically offers it" - compares a
        # number with itself and can never be true. The grace hold was therefore
        # unreachable for every plug and tank. They get the same idea stated on
        # their own terms: the load had a permit last cycle and it has now
        # collapsed. Any permit > 0 means ON for a binary load, so the hold
        # re-offers the load's own last permit rather than an EVSE minimum current.
        #
        # What the hold bridges is any collapse of the permit while in these
        # modes - a brief inverter saturation, a cloud, an SOC dip past target.
        # This layer cannot see WHY the engine withdrew the permit, and the whole
        # point of grace is that short-lived reasons should not cycle the relay.
        # Sustained ones still shed: the window expires exactly once (the
        # exhausted latch), and only a genuine permit re-arms it.
        binary_load = device_type in (DEVICE_TYPE_PLUG, DEVICE_TYPE_HOT_WATER_TANK)
        if raw_permit > 0:
            self._binary_last_permit = raw_permit
            self._grace_exhausted = False
            if binary_load and self._grace_started_at is not None:
                # A binary load's permit IS the whole answer, so a permit back
                # above 0 is the "conditions recovered" reset the EVSE branch
                # below performs against its minimum current.
                _LOGGER.debug(
                    "Grace timer reset for %s - permit recovered", self._attr_name
                )
                self._grace_started_at = None

        # Solar Priority was excluded from this list (decided 2026-08-17) on the
        # grounds that a grace hold cannot tell WHY the permit collapsed, so it
        # would also bridge minimum-SOC sheds - and the minimum SOC is a
        # protective floor that must act immediately.
        #
        # That reason turns out to be answerable rather than fundamental: the
        # live SOC and the floor the engine actually gated on are both published
        # in hub_data, and that floor is already the hysteresis-widened one, so
        # this layer CAN name the one cause it must never bridge. A Solar
        # Priority binary load therefore rides out every other collapse - a
        # brief inverter saturation, a cloud - while an SOC shed still acts on
        # the cycle it happens, exactly as before. Nothing holds a load on below
        # its floor; the hold is simply no longer forbidden above it.
        if (
            rides_grace(self._operating_mode, device_type, hub_data,
                        load_rt.get("tank_setpoint_label"))
            and grace_period_seconds > 0
        ):
            if self._available_current < min_charge_current:
                load_avail = hub_data.get("load_available", {})
                physical_available = load_avail.get(
                    self.config_entry.entry_id, 0
                )
                # For an EVSE, grace holds only while the engine still
                # physically offers the minimum - a vanished permit means a
                # site limit, and 6 A of grid draw is real money. A power
                # station's permit IS the excess pool, which collapses in
                # every brief export dip - exactly what grace exists to
                # bridge - and its floor is a ~200 W trickle, so it rides
                # the grace window whenever it was actually charging (the
                # was-charging gate stops an idle station from cycling
                # 200 W on/off through the night). This is what stops the
                # reserve flapping over BLE on marginal days. Like a binary
                # load it rides ONE window per collapse: the stop that ends a
                # window waits a cycle for confirmation, and the station is
                # still "charging" on that cycle, so without the exhausted
                # latch the window re-armed for ever and the station charged
                # at its minimum from the grid all evening (Home, 2026-10-13).
                if (
                    device_type == DEVICE_TYPE_POWER_STATION
                    and load_rt.get("station_charging")
                    and not self._grace_exhausted
                ) or (
                    binary_load
                    and self._binary_last_permit > 0
                    and not self._grace_exhausted
                ) or (
                    device_type != DEVICE_TYPE_POWER_STATION
                    and not binary_load
                    and physical_available >= min_charge_current
                ):
                    if self._grace_started_at is None:
                        self._grace_started_at = time.monotonic()
                        _LOGGER.debug(
                            "Grace timer started for %s (mode=%s, grace=%dm)",
                            self._attr_name,
                            self._operating_mode,
                            grace_period_minutes,
                        )
                    elapsed = time.monotonic() - self._grace_started_at
                    if elapsed < grace_period_seconds:
                        self._available_current = float(
                            self._binary_last_permit
                            if binary_load
                            else min_charge_current
                        )
                    else:
                        _LOGGER.info(
                            "Grace timer expired for %s after %dm - allowing pause",
                            self._attr_name,
                            grace_period_minutes,
                        )
                        self._grace_started_at = None
                        if binary_load or device_type == DEVICE_TYPE_POWER_STATION:
                            # Do not re-arm next cycle: for a binary load the
                            # permit is the on/off answer, so a re-arming window
                            # would switch it back on for another grace period,
                            # forever - and a station would hold its minimum.
                            self._grace_exhausted = True
                else:
                    if self._grace_started_at is not None:
                        _LOGGER.info(
                            "Site limit violation for %s - cancelling grace timer",
                            self._attr_name,
                        )
                        self._grace_started_at = None
            else:
                if self._grace_started_at is not None:
                    _LOGGER.debug(
                        "Grace timer reset for %s - conditions recovered",
                        self._attr_name,
                    )
                    self._grace_started_at = None
        else:
            if self._grace_started_at is not None:
                self._grace_started_at = None

        # MINIMUM OFF TIME - the last word on a binary load's permit, applied
        # after grace has had its say. Once the engine sheds the load it stays
        # shed for the configured span whatever recovers in the meantime.
        #
        # Deliberately one-directional: it can only withhold a permit, never
        # hold one, so it cannot keep a load running below the minimum SOC or
        # past any other protective shed. That is what lets it apply to every
        # cause at once, where the grace hold has to reason about which cause
        # it is bridging.
        #
        # It bounds cycle FREQUENCY, which is what damages the appliance behind
        # the relay rather than the relay itself: an EV cut mid-negotiation
        # retries, and enough retries lock its onboard charger out until it is
        # unplugged. Cleared on a mode change, since choosing a mode is an
        # explicit instruction and should not wait out a dwell it predates.
        if binary_load:
            min_off_seconds = (
                float(
                    get_entry_value(
                        self.config_entry,
                        CONF_BINARY_MIN_OFF_TIME,
                        DEFAULT_BINARY_MIN_OFF_TIME,
                    )
                    or 0
                )
                * 60
            )
            permit, self._binary_off_since, held = min_off_hold(
                self._available_current,
                self._binary_off_since,
                time.monotonic(),
                min_off_seconds,
            )
            if permit != self._available_current:
                _LOGGER.debug(
                    "Minimum off time holding %s off for another %.0fs",
                    self._attr_name,
                    min_off_seconds - held,
                )
                self._available_current = permit
            elif held is not None and min_off_seconds > 0:
                _LOGGER.info(
                    "Minimum off time satisfied for %s after %.0fs -"
                    " switching back on",
                    self._attr_name,
                    held,
                )

        if DOMAIN not in self.hass.data:
            self.hass.data[DOMAIN] = {}
        if "load_allocations" not in self.hass.data[DOMAIN]:
            self.hass.data[DOMAIN]["load_allocations"] = {}
        # "Allocated Current" reflects the real footprint for every device
        # type - _allocated_current is the engine's measured draw.
        self.hass.data[DOMAIN]["load_allocations"][
            self.config_entry.entry_id
        ] = self._allocated_current

        # Effective priority rank from the engine - the order this device
        # is served when power is contended (mode urgency, then priority).
        if "load_ranks" not in self.hass.data[DOMAIN]:
            self.hass.data[DOMAIN]["load_ranks"] = {}
        self.hass.data[DOMAIN]["load_ranks"][
            self.config_entry.entry_id
        ] = hub_data.get("load_rank", {}).get(self.config_entry.entry_id)

        if "load_phase_masks" not in self.hass.data[DOMAIN]:
            self.hass.data[DOMAIN]["load_phase_masks"] = {}
        self.hass.data[DOMAIN]["load_phase_masks"][
            self.config_entry.entry_id
        ] = load_phase_masks.get(self.config_entry.entry_id, "")

        if device_type == DEVICE_TYPE_SG_READY:
            # The state machine (engine/hub_calculation._apply_sg_ready) owns the
            # timing - minimum time per state, Block limits - so none of the
            # permit pipeline below (grace, pause, minimum off time) applies.
            status = hub_data.get("sg_ready", {}).get(self.config_entry.entry_id)
            if status is not None:
                await send_sg_ready_command(self, status, time.monotonic())
            return

        # Kept on every cycle, command or not, so the pause below can ask
        # whether the shortage it sees was there on the cycle before too.
        short = max(self._available_current, raw_permit) < min_charge_current
        short_confirmed = short and self._short_last_cycle
        self._short_last_cycle = short

        command_interval = get_entry_value(
            self.config_entry, CONF_UPDATE_FREQUENCY, DEFAULT_UPDATE_FREQUENCY
        )
        now_mono = time.monotonic()
        dynamic_control_on = load_rt.get("dynamic_control", True)
        # A cut that keeps the charger running goes out now, not at its slot:
        # the engine has already handed the room to someone else (a second car
        # starting). Raises, pauses and stops keep the slot.
        cut = None
        if not short and dynamic_control_on and self._pause_started_at is None:
            cut = cut_now(
                self, raw_permit, min_charge_current,
                get_entry_value(hub_entry, CONF_FILTER_DEAD_BAND, DEAD_BAND),
            )
            if cut is not None:
                _LOGGER.debug(
                    "Cut for %s goes out before its slot: %.1f A -> %.1f A",
                    self._attr_name, self._last_commanded_limit, cut,
                )
                self._available_current = cut
        if device_type == DEVICE_TYPE_EVSE:
            # Back-off after a failed send, slow while not Charging (a cut
            # still goes out at once).
            slot_open = send_slot_open(
                load_rt,
                units.state_or_unknown(self.hass.states.get(self._connector_status_entity)),
                self._last_command_time, command_interval, now_mono,
            )
        else:
            slot_open = now_mono - self._last_command_time >= command_interval
        if cut is None and not slot_open:
            _LOGGER.debug(
                "Site refresh for %s (command send in %.0fs)",
                self._attr_name,
                command_interval - (now_mono - self._last_command_time),
            )
            return

        # min_charge_current is the device-type-aware floor computed above
        # (a power station's is min_power / (V × phases), an EVSE's is its
        # configured minimum) - deliberately not re-read here, since a
        # re-read would resolve to the EVSE default 6 A for a station and
        # falsely trip the pause branch below.
        max_charge_current = get_entry_value(
            self.config_entry,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT,
            DEFAULT_MAX_CHARGE_CURRENT,
        )

        if device_type == DEVICE_TYPE_HOT_WATER_TANK:
            # The tank is a binary load whose thermostat - not the engine -
            # decides moment-to-moment draw. While the thermostat is
            # satisfied the engine classes the tank inactive and allocates
            # it 0, so the heating-permitted gate follows the *available*
            # current instead: heating stays permitted whenever the site
            # has room for the tank, and is only forbidden when it does
            # not. The EVSE min-current pause threshold does not apply.
            limit = round(self._available_current, 1)
            self._pause_started_at = None
        elif device_type == DEVICE_TYPE_PLUG:
            # A plug is a binary load - the permit is the on/off answer
            # (its rated current when granted, 0 when denied). The EVSE
            # min-current pause threshold does not apply.
            # Round the permit UP to the next 0.1 A instead of nearest, so
            # plugs with a very low power rating (e.g. 10 W → 0.04 A) still
            # come out > 0 and send the turn-on command.
            limit = math.ceil(self._available_current * 10) / 10 if self._available_current > 0 else 0.0
            self._pause_started_at = None
        elif not dynamic_control_on:
            # The charger's *When Dynamic Control is off* current: its maximum
            # unless set; cleared (None) sends nothing below.
            off = get_entry_value(self.config_entry, CONF_EVSE_DC_OFF_CURRENT, EVSE_DC_OFF_MAX)
            limit = round(float(max_charge_current if off in (EVSE_DC_OFF_MAX, None) else off), 1)
            self._pause_started_at = None
            _LOGGER.debug(
                "Dynamic control OFF for %s - %s",
                self._attr_name,
                "left as it is" if off is None else f"held at {limit}A",
            )
        elif short:
            # A shortage the engine still sees as the command goes out: the
            # permit is under the minimum, and so is the raw permit - on this
            # site cycle and the one before. The smoothed permit alone is no
            # evidence of one: it climbs back to the minimum over some 25 s
            # after any dip, so a dip of a cycle or two that was over well
            # before the command still found it a few tenths short, and the
            # car was paused for the whole dwell (the third site's second charger,
            # 2026-10-04). With the engine offering the minimum again, the
            # branch below runs the load at it. And one cycle's raw 0 is one
            # reading: on the first, the decision waits for the next cycle -
            # the command slot stays open, so a shortage that holds is acted
            # on one site cycle later and one that does not costs nothing.
            if not short_confirmed:
                _LOGGER.debug(
                    "Permit under the minimum for %s on this cycle only -"
                    " deciding on the next",
                    self._attr_name,
                )
                return
            #
            # The pause bounds cycle FREQUENCY (see the minimum-off-time
            # comment below for why that is the quantity that matters), and a
            # cycle needs a previous ON: a load that has never held a runnable
            # permit in this process cannot be cycling. Arming on the cold
            # start read absence of information as a shed - after a restart the
            # engine's permit is 0 only because the CT EMAs have no history and
            # the hub has not published a cycle yet - and then withheld the
            # permit for the whole dwell once it arrived. Measured on the rig
            # (2026-09-08): a power station sat commanded-off through 3 minutes
            # of 1.1 kW surplus after every restart, and an options change
            # reloads the entry, so it was not a rare event. Withholding a
            # permit is only meaningful once there was one to withhold.
            #
            # Nor is it one when the engine gave nothing because the car asks
            # for nothing (it finished): that is not a shed, and the pause it
            # armed met the car's next start. The third
            # site's first charger (2026-11-20): its car sat at its charge
            # limit, a pause was armed, the car was released ten seconds later,
            # got its share and was stopped by that pause's 0 A for 3 minutes.
            idle = hub_data.get("load_connector_status", {}).get(
                self.config_entry.entry_id
            ) == "Finishing"
            # Nor while a phase change of ours settles (JUG-43): the switch
            # restarts the allowance at the minimum and the charger stops to
            # switch, so a shortage of a cycle or two is expected - the third
            # site's Nova moved to one phase to share and then sat paused for
            # 3 minutes with 9.6 A allocated (2026-11-20). The 0 A still goes
            # out while the engine itself sees the shortage.
            # (the cycle that decides the change comes before its stamp).
            settling = phase_due or time.monotonic() - load_rt.get(RT_PHASE_SWITCH_AT, -math.inf) < PHASE_SWITCH_SETTLE_S
            if self._pause_started_at is None and self._had_runnable_permit and not idle and not settling:
                self._pause_started_at = time.monotonic()
                _LOGGER.debug("Charge pause started for %s", self._attr_name)
            limit = 0
        else:
            # Reaching here means the permit is runnable, which is what lets a
            # later collapse arm the pause at all (see above). Set before the
            # dwell test, so a load that is currently serving one still counts
            # as having held a permit. Runnable means at least the minimum:
            # the smoothed permit may still be climbing back to it.
            self._had_runnable_permit = True
            runnable = round(max(self._available_current, min_charge_current), 1)
            if self._pause_started_at is not None:
                elapsed = time.monotonic() - self._pause_started_at
                if elapsed < pause_s:
                    limit = 0
                else:
                    self._pause_started_at = None
                    limit = runnable
            else:
                limit = runnable

        if device_type == DEVICE_TYPE_VARIABLE_LOAD:
            # No OCPP connector: the engine's verdict from its gates.
            connector_status = hub_data.get("load_connector_status", {}).get(
                self.config_entry.entry_id
            ) or units.state_or_unknown(None)
        else:
            connector_status = units.state_or_unknown(
                self.hass.states.get(self._connector_status_entity)
            )

        self._charging_status = determine_charging_status(
            self,
            hub_data,
            limit,
            connector_status,
            dynamic_control_on,
            min_charge_current,
        )

        if "load_status" not in self.hass.data.get(DOMAIN, {}):
            self.hass.data.setdefault(DOMAIN, {})["load_status"] = {}
        self.hass.data[DOMAIN]["load_status"][self.config_entry.entry_id] = (
            self._charging_status
        )

        if device_type == DEVICE_TYPE_PLUG:
            # Dynamic Control off → hands off: leave the plug in whatever
            # state the user set, like an un-managed switch.
            if dynamic_control_on:
                await send_plug_command(self, limit, now_mono)
        elif device_type == DEVICE_TYPE_HOT_WATER_TANK:
            # Dynamic Control off → Load Juggler does not touch the climate
            # entity at all. The tank then behaves as a normal, un-managed
            # thermostat fully under the user's control.
            if dynamic_control_on:
                await send_hot_water_tank_command(
                    self, limit, hub_data, now_mono
                )
        elif device_type == DEVICE_TYPE_POWER_STATION:
            # Dynamic Control off → leave the station's own charge speed and
            # reserve exactly as the user set them.
            if dynamic_control_on:
                await send_power_station_command(
                    self, limit, hub_entry, now_mono
                )
        elif device_type == DEVICE_TYPE_VARIABLE_LOAD:
            # Dynamic Control off → hands off: no write, nothing published.
            if dynamic_control_on:
                await send_variable_load_command(
                    self, limit, hub_entry, now_mono,
                    (hub_data.get("load_potential") or {}).get(self.config_entry.entry_id),
                    offered=hub_data.get("load_available", {}).get(self.config_entry.entry_id, 0.0),
                )
        else:
            if not dynamic_control_on and get_entry_value(
                self.config_entry, CONF_EVSE_DC_OFF_CURRENT, EVSE_DC_OFF_MAX
            ) is None:
                # Left as it is: no profile - the charger keeps the last one until it runs out.
                stamp_command(self, now_mono)
                return
            await check_profile_compliance(self, limit, dynamic_control_on)
            # A pause's 0 A goes out once, valid for the pause profile validity
            # (default 1 h, or the rest of the pause if longer) on top of the
            # usual validity, and is not sent again while it holds: re-sending
            # a 0 A profile every command interval restarted a go-eCharger's
            # charging cycle every 30 s (the third site's Nova). A pause outlives its
            # dwell whenever the permit stays under the minimum (Solar Only or
            # Excess after sunset), so the profile is refreshed once its hold
            # runs out - a lapsed one let Home's EVBox fall back to 16 A and
            # charge at 10 kW in Excess mode (2026-10-12). Any allocation
            # replaces it at once (same profile id and stack level). Sent
            # again early only if the charger draws anyway - a reboot that
            # lost it.
            hold_s = None
            if limit == 0 and self._pause_started_at is not None:
                if (
                    self._pause_sent_for == self._pause_started_at
                    and time.monotonic() < self._pause_hold_until
                    and (hub_data.get("load_draw", {}).get(self.config_entry.entry_id) or 0) < 1.0
                ):
                    stamp_command(self, now_mono)
                    return
                hold_s = max(
                    pause_s - (time.monotonic() - self._pause_started_at),
                    60 * get_entry_value(
                        self.config_entry,
                        CONF_PAUSE_PROFILE_VALIDITY,
                        DEFAULT_PAUSE_PROFILE_VALIDITY,
                    ),
                )
            sent = await send_ocpp_command(
                self,
                limit,
                hub_entry,
                now_mono,
                # The engine's verdict on this connector, which is what makes
                # the load inactive - see send_ocpp_command for why re-reading
                # the entity there was wrong.
                effective_status=hub_data.get("load_connector_status", {}).get(
                    self.config_entry.entry_id
                ),
                hold_s=hold_s,
                draw=hub_data.get("load_draw", {}).get(self.config_entry.entry_id),
            )
            if hold_s is not None and sent:
                self._pause_sent_for = self._pause_started_at
                # Refreshed when the hold runs out, with the usual profile
                # timeout still left on the charger as the margin.
                self._pause_hold_until = time.monotonic() + hold_s
