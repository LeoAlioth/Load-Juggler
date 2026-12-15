"""Per-load diagnostic sensors.

Every class here is a pure reader of what the hub's site cycle published (its
own load's slice of it), so they share one shape: no polling, pushed by the
hub coordinator, and available only while that publication is fresh - see
mixins.SiteCycleConsumerMixin.

Only the allocated-current sensor is a measurement. The status sensors publish
text, and the effective-priority sensor publishes an ordinal rank; neither
carries a device_class or a state_class, both of which HA validates against a
numeric measured quantity.
"""

import logging
from datetime import datetime
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from ..const import (
    EVSE_RT_REMOTE_START_LEARNED,
    CONF_CLIMATE_ENTITY_ID,
    CONF_PLUG_SWITCH_ENTITY_ID,
    CONF_STATION_CHARGE_SPEED_ENTITY_ID,
    CONF_STATION_BATTERY_LEVEL_ENTITY_ID,
    CONF_STATION_CHARGE_LIMIT_ENTITY_ID,
    CONF_LOAD_PRIORITY,
    CONF_HUB_ENTRY_ID,
    DEFAULT_LOAD_PRIORITY,
    EVSE_RT_READOUT_WATCH,
    EVSE_RT_PHASES,
    EVSE_RT_PHASES_REASON,
    EVSE_RT_PHASE_SUPPORTED,
    EVSE_RT_ONE_PHASE_AT,
    EVSE_RT_ONE_PHASE_COUNT,
    PHASE_MODE_THREE,
    CONF_SEND_NUMBER_PHASES,
    DEFAULT_SEND_NUMBER_PHASES,
    LOAD_RT_SUN_PROBE,
    SG_RT_STATUS,
    VL_RT_OUTPUTS,
)
from ..control.status import hands_off_status, with_early_start
from ..helpers import get_entry_value, phase_mode, stored_legs
from .. import units
from .mixins import LoadEntityMixin, SiteCycleConsumerMixin
from .readout import (
    estimate_attributes,
    readout_attributes,
    status_with_readout_note,
)
from .sun_probe import status_with_sun_probe_note, sun_probe_attributes

_LOGGER = logging.getLogger(__name__)


class LoadJugglerLoadSensor(SiteCycleConsumerMixin, LoadEntityMixin, SensorEntity):
    """Base for the per-load diagnostic sensors.

    Holds the constructor the seven of them shared verbatim. ``hub_entry`` is
    kept on the instance because LoadEntityMixin's device_info prefers it
    over a registry lookup.
    """

    def __init__(self, hass, config_entry, hub_entry, name, unique_id):
        self._init_entity(hass, config_entry, name, unique_id)
        self.hub_entry = hub_entry

    def _readout_watch(self):
        """This charger's stuck-readout watch state (engine/readout_watch.py),
        or None for a load that has none - every non-EVSE, and an EVSE before
        its first cycle."""
        return self._runtime().get(EVSE_RT_READOUT_WATCH)


class LoadJugglerAllocatedCurrentSensor(LoadJugglerLoadSensor):
    """Sensor showing the allocated current for a managed device."""

    _attr_native_unit_of_measurement = "A"
    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:current-ac"

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        """Initialize the allocated current sensor."""
        super().__init__(
            hass,
            config_entry,
            hub_entry,
            f"{name} Allocated Current",
            f"{entity_id}_allocated_current",
        )
        self._attr_native_value = 0.0

    @property
    def extra_state_attributes(self):
        """``estimated`` while this charger's readout is stuck: the footprint
        is then built on its ASSUMED draw (entities/readout.py)."""
        return estimate_attributes(self._readout_watch())

    def _read_site_data(self):
        """Read allocated current from hass.data (populated by the load processor)."""
        allocations = self._domain_bucket("load_allocations")
        value = allocations.get(self.config_entry.entry_id, 0)
        self._attr_native_value = round(float(value), 1)


class LoadJugglerEffectivePrioritySensor(LoadJugglerLoadSensor):
    """Sensor showing a device's effective priority rank within its hub.

    When power is contended the engine serves loads by mode urgency first, then
    the configured priority number - so a device's real standing can differ
    from the priority it was given (e.g. a Continuous load outranks a
    higher-priority Solar Only load). This sensor reports that resolved rank:
    1 = served first.

    Numeric, but deliberately NOT a measurement: the value is an ordinal rank
    within a set that changes size, so long-term statistics over it would
    average positions in a queue. No state_class, no device_class, no unit.
    """

    _attr_icon = "mdi:sort-numeric-ascending"

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        """Initialize the effective priority sensor."""
        super().__init__(
            hass,
            config_entry,
            hub_entry,
            f"{name} Effective Priority",
            f"{entity_id}_effective_priority",
        )
        self._attr_native_value = None
        self._attrs = {}

    @property
    def extra_state_attributes(self):
        return self._attrs

    def _read_site_data(self):
        """Read the effective priority rank from hass.data (set by the engine)."""
        ranks = self._domain_bucket("load_ranks")
        self._attr_native_value = ranks.get(self.config_entry.entry_id)
        self._attrs = {
            "configured_priority": get_entry_value(
                self.config_entry,
                CONF_LOAD_PRIORITY,
                DEFAULT_LOAD_PRIORITY,
            ),
            "total_devices": self._ranked_siblings(ranks),
            # For the Priorities card: the lane it sits in this cycle and the
            # voltage its watts are shown with.
            "urgency_tier": (self._hub_data().get("load_tier") or {}).get(self.config_entry.entry_id),
            "voltage": self._hub_data().get("voltage"),
        }

    def _ranked_siblings(self, ranks: dict) -> int:
        """Count the ranked loads that share this load's hub.

        "load_ranks" is a flat, domain-wide bucket: it holds every load of
        every hub, and nothing removes a load's key when its config entry is
        deleted. A rank of "2 of N" is only meaningful against the loads the
        engine actually ranked together, so filter at read time rather than
        trusting the bucket's size (issue #40) - stale keys are dropped by the
        config-entry lookup, foreign hubs by the hub id comparison.
        """
        my_hub = self.config_entry.data.get(CONF_HUB_ENTRY_ID)
        total = 0
        for entry_id, rank in ranks.items():
            if rank is None:
                continue
            load_entry = self.hass.config_entries.async_get_entry(entry_id)
            if load_entry is None:
                continue
            if load_entry.data.get(CONF_HUB_ENTRY_ID) != my_hub:
                continue
            total += 1
        return total


class LoadJugglerDeviceStatusSensor(LoadJugglerLoadSensor):
    """Sensor showing the current status reason for a managed device - the
    EVSE's Charging Status, which is what a user reads to see what the charger
    is doing.

    While the charger's readout is judged stuck (engine/readout_watch.py) the
    status says so in words - "Charging (readout stuck - controlled on assumed
    current)" - and carries the readout_* attributes; both clear the cycle the
    episode ends. Likewise "Charging (waiting for a new reading - assumed
    current)" while the charger's reading predates the limit in force. Composed here, on every site cycle, rather than in the load
    processor, which only re-derives its status on command cycles. So is the
    off-grid sun probe's backoff (entities/sun_probe.py): "... (no spare sun
    on 3 tries, next try 14:32)" while it waits, and sun_probe_* attributes.
    """

    _attr_icon = "mdi:information-outline"

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        """Initialize the charging status sensor."""
        super().__init__(
            hass,
            config_entry,
            hub_entry,
            f"{name} Charging Status",
            f"{entity_id}_charging_status",
        )
        self._attr_native_value = "Unknown"

    @property
    def extra_state_attributes(self):
        return {
            **readout_attributes(self._readout_watch()),
            **sun_probe_attributes(self._runtime().get(LOAD_RT_SUN_PROBE)),
            # what the Start charging sessions setting's Auto learned this run:
            # "self" (starts its own sessions), "needs" (waits for a start), None yet
            "session_start_learned": self._runtime().get(EVSE_RT_REMOTE_START_LEARNED),
        }

    def _read_site_data(self):
        """Read charging status from hass.data (populated by the load processor)."""
        status = self._domain_bucket("load_status")
        value = status_with_sun_probe_note(
            status_with_readout_note(
                status.get(self.config_entry.entry_id, "Unknown"),
                self._readout_watch(),
            ),
            self._runtime().get(LOAD_RT_SUN_PROBE),
        )
        # a charger that is not charging says when the forecast verdict starts it
        self._attr_native_value = (
            value if value.startswith("Charging") else with_early_start(value, self._runtime())
        )


class LoadJugglerPlugStatusSensor(LoadJugglerLoadSensor, RestoreEntity):
    """Status sensor for a smart plug - on/off plus error states.

    A plug has no connector to plug a car into, so the EVSE charging-status
    vocabulary ("Unplugged", "Charging", ...) does not apply. This simply
    reflects the controlled switch: ``On`` / ``Off``, ``Manual until HH:MM``
    in a manual override, ``Dynamic Control Off``, or an error state when the
    switch entity is missing or unavailable.
    """

    _PLUG_ICONS = {
        "On": "mdi:power-plug",
        "Off": "mdi:power-plug-off",
        "Manual": "mdi:hand-back-right",
        "Dynamic Control Off": "mdi:hand-back-right",
    }

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        """Initialize the smart plug status sensor."""
        super().__init__(
            hass,
            config_entry,
            hub_entry,
            f"{name} Status",
            # Keep the original unique_id suffix so existing installs upgrade
            # in place (the entity is renamed, not duplicated).
            f"{entity_id}_charging_status",
        )
        self._switch_entity = get_entry_value(config_entry, CONF_PLUG_SWITCH_ENTITY_ID)
        self._attr_native_value = "Unknown"
        self._attr_icon = "mdi:power-plug-off-outline"

    @property
    def extra_state_attributes(self):
        """``restart_count`` while "Restart if it stops drawing" is watching
        (control/plug.py): restarts in a row without the load drawing."""
        count = self._runtime().get("plug_restart_count")
        return {} if count is None else {"restart_count": count}

    @property
    def extra_restore_state_data(self):
        """The restart count, kept over a restart of Home Assistant: it lives in the runtime,
        and sets how long the next restart waits (JUG-27, JUG-33)."""
        rt = self._runtime()
        count = rt.get("plug_restart_count")
        if not count:
            return None
        return RestoredExtraData({"count": count})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_extra_data()
        self._restore(last.as_dict() if last is not None else {})

    def _restore(self, saved: dict) -> None:
        count = saved.get("count")
        if not count:
            return
        rt = self._runtime()
        rt["plug_restart_count"] = int(count)

    def _read_site_data(self):
        """Reflect the smart plug's switch state, surfacing error states."""
        if not self._switch_entity:
            self._attr_native_value = "Not Configured"
        else:
            switch_state = self.hass.states.get(self._switch_entity)
            if units.is_unavailable(switch_state):
                self._attr_native_value = "Unavailable"
            elif not self._runtime().get("dynamic_control", True):
                self._attr_native_value = hands_off_status(self._runtime())
            elif switch_state.state == "on":
                self._attr_native_value = "On"
            else:
                self._attr_native_value = with_early_start("Off", self._runtime())
        self._attr_icon = self._PLUG_ICONS.get(
            self._attr_native_value.split(" until ")[0].split(" - ")[0], "mdi:power-plug-off-outline"
        )
        # A restart says so until the load draws again; hands off (Dynamic Control off), it is stale.
        load_rt = self._runtime()
        note = load_rt.get("plug_finish_status") or load_rt.get("plug_restart_status")
        if (
            note
            and self._attr_native_value.split(" - ")[0] in ("On", "Off")
            and load_rt.get("dynamic_control", True)
        ):
            self._attr_native_value = note


class LoadJugglerSgReadyStatusSensor(LoadJugglerLoadSensor):
    """State sensor of an SG Ready heat pump: Block / Normal / Recommended /
    Force, with the reason in brackets ("Recommended (predicted excess)") and the
    block counters as attributes. No select or number: the state follows the
    site (calculations/sg_ready.py)."""

    _ICONS = {
        "Block": "mdi:cancel",
        "Normal": "mdi:heat-pump-outline",
        "Recommended": "mdi:heat-pump",
        "Force": "mdi:fire",
    }
    _LABELS = {"block": "Block", "normal": "Normal", "recommended": "Recommended", "force": "Force"}

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        super().__init__(
            hass, config_entry, hub_entry, f"{name} State", f"{entity_id}_sg_ready_state"
        )
        self._attr_native_value = "Unknown"
        self._attr_icon = "mdi:heat-pump-outline"
        self._attrs = {}

    @property
    def extra_state_attributes(self):
        return self._attrs

    def _read_site_data(self):
        status = self._runtime().get(SG_RT_STATUS)
        if not status:
            self._attr_native_value = "Unknown"
            self._attrs = {}
            return
        label = self._LABELS[status["state"]]
        reason = status["reason"]
        self._attr_native_value = f"{label} ({reason})"
        self._attr_icon = self._ICONS[label]
        self._attrs = {
            "state": status["state"],
            "reason": reason,
            "blocks_in_last_24h": status["blocks_24h"],
            "minutes_left_in_state": round(status["min_left_s"] / 60, 1),
            "block_allowance_used_up": status["allowance_used_up"],
        }


class LoadJugglerStationStatusSensor(LoadJugglerLoadSensor):
    """Status sensor for a portable power station.

    Shows what Load Juggler last asked of it - ``Charging`` with the resolved
    speed, ``Storm Reserve`` while holding for an outage, ``Full`` once it has
    reached its charge limit, or ``Idle`` when the reserve has been dropped and
    the station is running on (and off) its own battery. Attributes carry the
    resolved reserve so the two knobs are visible in one place.
    """

    _STATION_ICONS = {
        "Charging": "mdi:battery-charging",
        "Storm Reserve": "mdi:weather-lightning",
        "Full": "mdi:battery",
        "Idle": "mdi:battery-arrow-down",
        "Manual": "mdi:hand-back-right",
        "Dynamic Control Off": "mdi:hand-back-right",
    }

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        super().__init__(
            hass,
            config_entry,
            hub_entry,
            f"{name} Status",
            # Same unique_id suffix as the other device types, so switching a
            # device's type upgrades the entity in place.
            f"{entity_id}_charging_status",
        )
        self._attr_native_value = "Unknown"
        self._attr_icon = "mdi:battery-unknown"
        self._attrs = {}

    @property
    def extra_state_attributes(self):
        return self._attrs

    def _read_site_data(self):
        load_rt = self._runtime()
        speed_entity = self.config_entry.data.get(CONF_STATION_CHARGE_SPEED_ENTITY_ID)
        soc = units.read_number(
            self.hass,
            get_entry_value(
                self.config_entry, CONF_STATION_BATTERY_LEVEL_ENTITY_ID, None
            ),
        )
        charge_limit = units.read_number(
            self.hass,
            get_entry_value(
                self.config_entry, CONF_STATION_CHARGE_LIMIT_ENTITY_ID, None
            ),
        )
        speed_state = self.hass.states.get(speed_entity) if speed_entity else None

        if not speed_entity:
            self._attr_native_value = "Not Configured"
        elif units.is_unavailable(speed_state):
            # These integrations talk BLE, one connection at a time - the
            # vendor app taking over looks exactly like this.
            self._attr_native_value = "Unavailable"
        elif not load_rt.get("dynamic_control", True):
            self._attr_native_value = hands_off_status(load_rt)
        elif load_rt.get("station_storm_reserve"):
            self._attr_native_value = "Storm Reserve"
        elif soc is not None and charge_limit is not None and soc >= charge_limit:
            self._attr_native_value = "Full"
        elif load_rt.get("station_charging"):
            self._attr_native_value = "Charging"
        else:
            self._attr_native_value = with_early_start("Idle", load_rt)

        self._attr_icon = self._STATION_ICONS.get(
            self._attr_native_value.split(" until ")[0].split(" - ")[0], "mdi:battery-unknown"
        )
        self._attrs = {
            "operating_mode": load_rt.get("operating_mode"),
            "battery_level": soc,
            "charge_limit": charge_limit,
            "charge_speed": load_rt.get("station_charge_speed"),
            "backup_reserve": load_rt.get("station_reserve"),
            "reserve_source": load_rt.get("station_reserve_label"),
        }


class LoadJugglerPhaseMaskSensor(LoadJugglerLoadSensor):
    """Sensor showing which site phases a 3-phase EVSE is currently drawing on."""

    _attr_icon = "mdi:sine-wave"

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        """Initialize the phase mask sensor."""
        super().__init__(
            hass,
            config_entry,
            hub_entry,
            f"{name} Phase Mask",
            f"{entity_id}_phase_mask",
        )
        self._attr_native_value = "Idle"
        self._wiring_mask = "".join(sorted(set(stored_legs(config_entry))))

    @property
    def extra_state_attributes(self):
        mask = self._attr_native_value
        active = 0 if mask in ("Idle", "Unknown") else len(mask)
        return {
            "wiring_phases": self._wiring_mask,
            "active_phase_count": active,
            # The mask is read off the draw - the ASSUMED one while this
            # charger's readout is stuck (entities/readout.py).
            **estimate_attributes(self._readout_watch()),
            **self._phase_switch_attributes(),
        }

    def _phase_switch_attributes(self) -> dict:
        """Phase switching (calculations/phase_switch.py), for a three-leg
        charger: whether it can, the phase count it was put on and why."""
        if len(self._wiring_mask) != 3:
            return {}
        rt = self._runtime()
        supported = rt.get(EVSE_RT_PHASE_SUPPORTED)
        sends = bool(get_entry_value(self.config_entry, CONF_SEND_NUMBER_PHASES, DEFAULT_SEND_NUMBER_PHASES))
        if not sends or phase_mode(self.config_entry, rt) == PHASE_MODE_THREE:
            state = "off"
        else:
            state = {True: "supported", False: "not supported"}.get(supported, "not asked yet")
        attrs = {"phase_switching": state, "phase_count_sent": sends and supported is True}
        if state == "supported":
            attrs["phases_in_use"] = rt.get(EVSE_RT_PHASES, 3)
            attrs["phase_switch_reason"] = rt.get(EVSE_RT_PHASES_REASON)
        return attrs

    def _read_site_data(self):
        """Read the live phase mask from hass.data (populated by the load processor)."""
        masks = self._domain_bucket("load_phase_masks")
        mask = masks.get(self.config_entry.entry_id)
        self._attr_native_value = mask if mask else "Idle"


class LoadJugglerOnePhaseSensor(LoadJugglerLoadSensor, RestoreEntity):
    """When a three-leg charger last went to one phase (unknown: never), with
    how many times it has (``switches``). Kept over a restart of Home
    Assistant: the runtime holds them, and this sensor restores them there."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:numeric-1-circle-outline"

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        super().__init__(
            hass, config_entry, hub_entry,
            f"{name} Last Switch to One Phase", f"{entity_id}_last_one_phase",
        )
        self._attr_native_value = None

    @property
    def extra_state_attributes(self):
        return {"switches": self._runtime().get(EVSE_RT_ONE_PHASE_COUNT, 0)}

    @property
    def extra_restore_state_data(self):
        rt = self._runtime()
        if not rt.get(EVSE_RT_ONE_PHASE_AT):
            return None
        return RestoredExtraData({
            "at": rt[EVSE_RT_ONE_PHASE_AT], "count": rt.get(EVSE_RT_ONE_PHASE_COUNT, 0),
        })

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_extra_data()
        self._restore(last.as_dict() if last is not None else {})
        await super().async_added_to_hass()

    def _restore(self, saved: dict) -> None:
        rt = self._runtime()
        if saved.get("at") and not rt.get(EVSE_RT_ONE_PHASE_AT):
            rt[EVSE_RT_ONE_PHASE_AT] = saved["at"]
            rt[EVSE_RT_ONE_PHASE_COUNT] = int(saved.get("count") or 0)

    def _read_site_data(self):
        at = self._runtime().get(EVSE_RT_ONE_PHASE_AT)
        self._attr_native_value = datetime.fromisoformat(at) if at else None


class LoadJugglerTankStatusSensor(LoadJugglerLoadSensor):
    """Status sensor for a hot water tank - heating state, temp, and setpoint."""

    _attr_icon = "mdi:water-boiler"

    def __init__(self, hass, config_entry, hub_entry, name, entity_id):
        """Initialize the hot water tank status sensor."""
        super().__init__(
            hass,
            config_entry,
            hub_entry,
            f"{name} Tank Status",
            f"{entity_id}_tank_status",
        )
        self._climate_entity = config_entry.data.get(CONF_CLIMATE_ENTITY_ID)
        self._attr_native_value = "Unknown"
        self._attrs = {}

    @property
    def extra_state_attributes(self):
        return self._attrs

    def _read_site_data(self):
        """Derive the tank state from the thermostat + shared load data."""
        load_rt = self._runtime()
        climate_state = (
            self.hass.states.get(self._climate_entity)
            if self._climate_entity
            else None
        )
        # What the site cycle read (engine/load_builders): a climate's own
        # hvac_action, or a water heater's from its power sensor.
        hvac_action = load_rt.get("tank_hvac_action")
        current_temp = (
            climate_state.attributes.get("current_temperature")
            if climate_state
            else None
        )

        if units.is_unavailable(climate_state):
            self._attr_native_value = "Unavailable"
        elif not load_rt.get("dynamic_control", True):
            # Dynamic Control off or a manual override - Load Juggler is
            # not managing the tank; the thermostat runs on its own.
            self._attr_native_value = hands_off_status(load_rt)
        elif not load_rt.get("tank_heating_permitted", True):
            self._attr_native_value = with_early_start("Waiting for Power", load_rt)
        elif load_rt.get("tank_not_heating"):
            # Permitted, well under its setpoint, and not heating for a while
            # (control/hot_water_tank.judge_not_heating).
            self._attr_native_value = "Not heating - check the heater"
        else:
            state = {
                "heating": "Heating",
                "idle": "Idle",
                "off": "Off",
            }.get(hvac_action, "Idle")
            self._attr_native_value = state if state == "Heating" else with_early_start(state, load_rt)

        self._attrs = {
            "operating_mode": load_rt.get("operating_mode"),
            "current_temperature": current_temp,
            "target_setpoint": load_rt.get("tank_setpoint"),
            "setpoint_source": load_rt.get("tank_setpoint_label"),
            "heating_permitted": load_rt.get("tank_heating_permitted"),
            "not_heating": bool(load_rt.get("tank_not_heating")),
            "priority_elevated": load_rt.get("tank_priority_elevated", False),
        }


class LoadJugglerAllowanceSensor(LoadJugglerLoadSensor):
    """One of a Variable Load's published allowance figures (JUG-30): allowed
    current per leg, the lowest across the legs in use, allowed power, percent
    of maximum, or the phase advice (``single`` / ``multi``, with its reason as
    an attribute). Written by control/variable_load.py on each command cycle;
    unknown until the first."""

    _SPECS = {
        # key: (name, unit, device class, icon)
        "allowed_l1": ("Allowed Current L1", "A", SensorDeviceClass.CURRENT, "mdi:current-ac"),
        "allowed_l2": ("Allowed Current L2", "A", SensorDeviceClass.CURRENT, "mdi:current-ac"),
        "allowed_l3": ("Allowed Current L3", "A", SensorDeviceClass.CURRENT, "mdi:current-ac"),
        "allowed_lowest": ("Allowed Current", "A", SensorDeviceClass.CURRENT, "mdi:current-ac"),
        "allowed_power": ("Allowed Power", "W", SensorDeviceClass.POWER, "mdi:flash"),
        "allowed_percent": ("Allowed Percent", "%", None, "mdi:percent"),
        "phase_advice": ("Phase Advice", None, None, "mdi:sine-wave"),
    }
    _UNIQUE_SUFFIX = {"allowed_lowest": "allowed_current", "allowed_l1": "allowed_current_l1",
                      "allowed_l2": "allowed_current_l2", "allowed_l3": "allowed_current_l3"}

    def __init__(self, hass, config_entry, hub_entry, name, entity_id, key):
        label, unit, device_class, icon = self._SPECS[key]
        super().__init__(
            hass, config_entry, hub_entry, f"{name} {label}",
            f"{entity_id}_{self._UNIQUE_SUFFIX.get(key, key)}",
        )
        self._key = key
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = SensorStateClass.MEASUREMENT if unit else None
        self._attr_icon = icon
        self._attr_native_value = None
        self._attrs = {}

    @property
    def extra_state_attributes(self):
        return self._attrs

    def _read_site_data(self):
        published = self._runtime().get(VL_RT_OUTPUTS) or {}
        self._attr_native_value = published.get(self._key)
        if self._key == "phase_advice":
            self._attrs = {"reason": published.get("phase_advice_reason")}
