import logging
from dataclasses import dataclass
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from datetime import datetime, timezone
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util
from ..const import DOMAIN, LAST_FULL_CHARGE_KEY, LAST_FULL_SEEDED_KEY
from .mixins import HubEntityMixin, SiteCycleConsumerMixin
from .readout import hub_estimate_attributes

_LOGGER = logging.getLogger(__name__)


class LoadJugglerHubSensor(SiteCycleConsumerMixin, HubEntityMixin, SensorEntity):
    """Hub-level sensor showing site-wide information.

    The hub's own coordinator (sensor.py) runs the site calculation once per
    site_update_frequency and republishes hub_data - with no loads configured
    too - and this sensor is a pure reader of that result, pushed by the
    coordinator. It never runs the engine itself: a second writer produced a
    differently-shaped hub_data and double-advanced the engine's cycle-counted
    state.
    """

    _attr_native_unit_of_measurement = "W"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:home-lightning-bolt"

    def __init__(self, hass, config_entry, name, entity_id):
        """Initialize the hub sensor."""
        self._init_entity(
            hass,
            config_entry,
            f"{name} Site Remaining Power",
            f"{entity_id}_site_info",
        )
        self._total_site_available_power = None
        self._grid_stale = False
        self._last_update = datetime.min

    @property
    def native_value(self):
        """Remaining site power in W, or None when the engine published none.

        Deliberately NOT 0.0 for "no value": 0 W of remaining power is a real
        and alarming reading (the site is at its limit), and reporting it when
        the truth is "nothing has been calculated yet" is a lie that both a
        dashboard and an automation act on. Unknown says unknown - and the
        freshness gate on `available` covers the case where the producer has
        stopped rather than never started.
        """
        if self._total_site_available_power is None:
            return None
        return round(self._total_site_available_power, 0)

    @property
    def extra_state_attributes(self):
        attrs = {"last_update": self._last_update}
        if self._grid_stale:
            attrs["grid_stale"] = True
        return attrs

    def _read_site_data(self):
        hub_data = self._hub_data()
        if not hub_data:
            return
        self._total_site_available_power = hub_data.get("total_site_available_power")
        self._grid_stale = hub_data.get("grid_stale", False)
        self._last_update = hub_data.get("last_update") or datetime.now(timezone.utc)


class LoadJugglerHubStatusSensor(
    SiteCycleConsumerMixin, HubEntityMixin, SensorEntity
):
    """Hub-level sensor showing site configuration status and warnings.

    A text sensor: no unit, no device_class, and no state_class. HA validates
    those against a numeric state and logs an error for every update of a
    sensor that claims to be a measurement while publishing "OK".
    """

    def __init__(self, hass, config_entry, name, entity_id):
        """Initialize the hub status sensor."""
        self._init_entity(
            hass, config_entry, f"{name} Status", f"{entity_id}_hub_status"
        )
        self._attr_native_value = "Initializing"
        self._attr_icon = "mdi:timer-sand"
        self._warnings = []

    @property
    def extra_state_attributes(self):
        attrs = {}
        if self._warnings:
            attrs["warnings"] = self._warnings
        return attrs

    def _read_site_data(self):
        hub_data = self._hub_data()
        if not hub_data:
            return
        self._attr_native_value = hub_data.get("hub_status", "OK")
        self._warnings = hub_data.get("hub_warnings", [])
        self._attr_icon = (
            "mdi:check-circle-outline"
            if self._attr_native_value == "OK"
            else "mdi:alert-circle-outline"
        )


class LoadJugglerHubLastFullChargeSensor(
    SiteCycleConsumerMixin, HubEntityMixin, SensorEntity, RestoreEntity
):
    """When the battery last reached the hub's Full SOC (JUG-52).

    The engine stamps it (hub_calculation._apply_full_charge) and this sensor
    shows it. It is also the memory across restarts: its restored state seeds
    the engine's value, so the "full charge every N days" count does not start
    over with every restart. A value the engine only seeded with "now" (no
    stamp yet) gives way to the restored one; a real stamp is newer anyway.
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:battery-check"

    def __init__(self, hass, config_entry, name, entity_id):
        self._init_entity(
            hass, config_entry, f"{name} Last Full Charge", f"{entity_id}_last_full_charge"
        )
        self._attr_native_value = None

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_state()
        restored = dt_util.parse_datetime(last.state) if last is not None else None
        if restored is not None:
            restored = dt_util.as_local(restored)
            runtime = self._runtime()
            current = runtime.get(LAST_FULL_CHARGE_KEY)
            if current is None or runtime.get(LAST_FULL_SEEDED_KEY) or restored > current:
                runtime[LAST_FULL_CHARGE_KEY] = restored
                runtime[LAST_FULL_SEEDED_KEY] = False
            self._attr_native_value = runtime.get(LAST_FULL_CHARGE_KEY, restored)
        await super().async_added_to_hass()

    def _read_site_data(self):
        # The runtime, not the published dict: right after the restore above the
        # last published value may still be the engine's "first seen" seed.
        value = self._runtime().get(LAST_FULL_CHARGE_KEY)
        if value is not None:
            self._attr_native_value = value


@dataclass(frozen=True, kw_only=True)
class DataSensorDescription(SensorEntityDescription):
    """A numeric sensor showing one figure of its hub's published site result.

    ``key`` is the unique_id suffix (and an inverter sensor's translation key),
    ``name`` a hub sensor's name suffix, ``data_key`` the figure's key in the
    published dict - hub_data, or the inverter's own section of it - rounded to
    ``decimals``. A reading is MEASUREMENT unless the description says
    otherwise. The requires_* flags gate creation (sensor.py); a
    ``nets_managed_draw`` figure reports when it is an estimate, and the
    ``restores_gain`` one carries the forecast gain series (entities/inverter.py).
    """

    data_key: str
    decimals: int
    state_class: SensorStateClass | str | None = SensorStateClass.MEASUREMENT
    requires_battery: bool = False
    requires_phase: str | None = None
    requires_forecast: bool = False
    requires_forecast_device: bool = False
    nets_managed_draw: bool = False
    restores_gain: bool = False


HUB_SENSOR_DEFINITIONS = [
    DataSensorDescription(
        name="Battery SOC",
        key="battery_soc",
        data_key="battery_soc",
        native_unit_of_measurement="%",
        device_class=SensorDeviceClass.BATTERY,
        icon="mdi:battery-80",
        decimals=1,
        requires_battery=True,
    ),
    DataSensorDescription(
        name="Current Grid Power",
        key="net_site_consumption",
        data_key="grid_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:home-lightning-bolt-outline",
        decimals=0,
    ),
    DataSensorDescription(
        name="Current Solar Power",
        key="solar_power",
        data_key="solar_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:solar-power-variant",
        decimals=0,
    ),
    DataSensorDescription(
        # What the site draws that Load Juggler does NOT control - the whole
        # site less every managed load. The figure has always been computed
        # and published in hub_data; this exposes it so it can be graphed and
        # automated on rather than read off the Overview page.
        name="Household Power",
        key="household_power",
        data_key="household_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:home-lightning-bolt",
        decimals=0,
        # Nets out every managed draw, so a charger's assumed draw is in it.
        nets_managed_draw=True,
    ),
    DataSensorDescription(
        name="Current Battery Power",
        key="battery_power",
        data_key="battery_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:battery-charging",
        decimals=0,
        requires_battery=True,
    ),
    DataSensorDescription(
        name="Remaining Current A",
        key="site_available_current_phase_a",
        data_key="available_current_a",
        native_unit_of_measurement="A",
        device_class=SensorDeviceClass.CURRENT,
        icon="mdi:current-ac",
        decimals=1,
    ),
    DataSensorDescription(
        name="Remaining Current B",
        key="site_available_current_phase_b",
        data_key="available_current_b",
        native_unit_of_measurement="A",
        device_class=SensorDeviceClass.CURRENT,
        icon="mdi:current-ac",
        decimals=1,
        requires_phase="B",
    ),
    DataSensorDescription(
        name="Remaining Current C",
        key="site_available_current_phase_c",
        data_key="available_current_c",
        native_unit_of_measurement="A",
        device_class=SensorDeviceClass.CURRENT,
        icon="mdi:current-ac",
        decimals=1,
        requires_phase="C",
    ),
    DataSensorDescription(
        name="Grid Remaining Current",
        key="site_grid_available_current",
        data_key="available_grid_current",
        native_unit_of_measurement="A",
        device_class=SensorDeviceClass.CURRENT,
        icon="mdi:transmission-tower",
        decimals=1,
    ),
    DataSensorDescription(
        name="Solar Remaining Current",
        key="site_solar_available_current",
        data_key="available_solar_current",
        native_unit_of_measurement="A",
        device_class=SensorDeviceClass.CURRENT,
        icon="mdi:solar-power",
        decimals=1,
    ),
    DataSensorDescription(
        name="Battery Remaining Current",
        key="site_battery_available_current",
        data_key="available_battery_current",
        native_unit_of_measurement="A",
        device_class=SensorDeviceClass.CURRENT,
        icon="mdi:battery-arrow-up",
        decimals=1,
        requires_battery=True,
    ),
    DataSensorDescription(
        name="Inverter Remaining Current",
        key="site_inverter_available_current",
        data_key="available_inverter_current",
        native_unit_of_measurement="A",
        device_class=SensorDeviceClass.CURRENT,
        icon="mdi:flash",
        decimals=1,
    ),
    DataSensorDescription(
        name="Grid Remaining Power",
        key="site_grid_available_power",
        data_key="available_grid_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:transmission-tower",
        decimals=0,
    ),
    DataSensorDescription(
        name="Solar Remaining Power",
        key="solar_available_power",
        data_key="available_solar_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:solar-power",
        decimals=0,
    ),
    DataSensorDescription(
        name="Battery Remaining Power",
        key="battery_available_power",
        data_key="available_battery_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:battery-arrow-up",
        decimals=0,
        requires_battery=True,
    ),
    DataSensorDescription(
        name="Current Managed Power",
        key="total_evse_power",
        data_key="total_evse_power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        icon="mdi:ev-station",
        decimals=0,
        nets_managed_draw=True,
    ),
    # PV clipping forecast - advisory battery headroom. The kWh sensors carry
    # device_class ENERGY with state_class TOTAL (developer decision,
    # 2026-08-17): HA rejects ENERGY + MEASUREMENT, and TOTAL is the class for
    # "an amount that can both increase and decrease" - which is exactly what
    # a remaining-today advisory figure does. TOTAL keeps them out of the
    # energy dashboard's metered pipeline (no last_reset, nothing accumulates).
    #
    # All three describe the NEXT clipping window rather than the calendar day
    # (``select_clipping_window``): the remainder of today while today still
    # clips, and from the evening onward TOMORROW's peak. So these do not fall
    # to zero at dusk and sit there - they roll over to what the site is about
    # to face, which is the figure the overnight SOC reservation is made from.
    # A day with no clip today and none tomorrow reads 0.00 on all three.
    DataSensorDescription(
        name="Forecast Clippable Energy",
        key="forecast_clippable_energy",
        data_key="forecast_clipped_kwh",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:content-cut",
        decimals=2,
        requires_forecast=True,
    ),
    DataSensorDescription(
        name="Forecast Storable Energy",
        key="forecast_storable_energy",
        data_key="forecast_absorbable_kwh",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:battery-plus-variant",
        decimals=2,
        requires_forecast=True,
    ),
    DataSensorDescription(
        name="Battery Headroom Deficit",
        key="forecast_headroom_deficit",
        data_key="forecast_headroom_deficit_kwh",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:battery-alert",
        decimals=2,
        requires_forecast=True,
    ),
    # OBSERVE-ONLY: how much the site ACTUALLY clipped today against what a
    # 15-minute average predicted it would. 100% means the block average told
    # the whole truth; above it is the Jensen gap - clipping is convex and
    # one-sided, so a block average can never overstate it. Measured from the
    # site's own production samples, no cloud model involved. Nothing acts on
    # it (see calculations/calibration.py and dev/TODO.md).
    # The ground truth for the whole clipping feature: what the site ACTUALLY
    # threw away today, next to what the forecast predicted it would
    # (Forecast Clippable Energy). Accumulated only while the Excess verdict
    # holds - export allowance used up AND the battery taking all it can - and
    # estimated as the forecast's excess over measured production, because
    # curtailed energy cannot be metered: the inverter never makes it. Bounded
    # by the forecast's own accuracy, and in the same direction.
    DataSensorDescription(
        name="Clipped Energy Today",
        key="forecast_clipped_actual",
        data_key="forecast_clipped_actual_kwh",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        # Rises through the day and resets at local midnight - the state class
        # HA documents for a daily-resetting energy counter. The advisory
        # forecast kWh sensors above are TOTAL instead because they rise AND
        # fall as the remaining day shrinks.
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:content-cut",
        decimals=2,
        requires_forecast=True,
    ),
    DataSensorDescription(
        name="Forecast Peakiness",
        key="forecast_peakiness",
        data_key="forecast_peakiness_pct",
        native_unit_of_measurement="%",
        icon="mdi:chart-bell-curve",
        decimals=1,
        requires_forecast=True,
    ),
    # The recommended max-SOC and charge-limit sensors live on the inverter
    # entries (entities/inverter.py) - the advice is per battery, and that is
    # where the future write-control will act. The fleet values remain in
    # hub_data (forecast_battery_max_soc / forecast_charge_limit_w) for
    # automations.
]


# Every hub_data key republished into hass.data for the hub entities (and the
# config-flow Overview page) to read. Projected from HUB_SENSOR_DEFINITIONS so
# a new hub sensor republishes automatically, plus keys read by non-sensor
# consumers.
_HUB_REPUBLISH_KEYS = frozenset(
    d.data_key for d in HUB_SENSOR_DEFINITIONS
) | {
    "battery_soc_min",
    "battery_soc_target",
    "total_site_available_power",
    "total_export_power",
    "excess_available",
    "excess_margin_power",
    "forecast_excess",
    "outage_precharge",
    # JUG-52 / JUG-53: the Last Full Charge sensor's value, and whether the grid
    # present sensor says the grid is gone this cycle (for automations).
    "last_full_charge",
    "grid_lost",
    "inverters",
    # Fleet forecast advice - no hub sensor anymore (the per-battery sensors
    # live on the inverter entries) but kept in hub_data for automations.
    "forecast_battery_max_soc",
    "forecast_charge_limit_w",
    # Read by the Overview page (config_flow/pages.py): the raw-basis
    # reconstructed export, the per-load measured draws and permits, and the
    # forecast figures that have no hub sensor of their own. Anything the
    # Overview reads must be listed here or it silently falls back -
    # test_the_overview_reads_only_republished_keys pins the set.
    "total_export_power_raw",
    "load_draw",
    # Which chargers' draws are estimates this cycle (a stuck readout, see
    # engine/readout_watch.py) - read by the Current Managed Power and
    # Household Power sensors to mark themselves estimated, and by the
    # Overview.
    "draw_estimated",
    "load_targets",
    "load_available",
    # A Variable Load's per-leg current on all its legs while it runs on fewer
    # (calculations.target_calculator._set_potential_current) - its phase advice.
    "load_potential",
    "forecast_window_tomorrow",
    "forecast_accuracy_pct",
    "forecast_clipped_actual_yesterday_kwh",
    # The clamped headroom figure the reserve is actually sized on
    # (min(absorbable, capacity)) - absorbable_kwh has a hub sensor, this does
    # not, and the Overview shows this one because the raw rate integral runs
    # past the pack and is discarded before anything decides with it.
    "forecast_room_needed_kwh",
    # The three allocator pools per phase - no hub sensor: seven signed fields
    # per pool is a debugging structure, not a number to graph. Read by the
    # Overview page and carried into the diagnostics dump.
    "pool_detail",
    # Read by the Effective Priority sensor for the Priorities card
    # (frontend/load-juggler-priorities-card.js): each load's urgency tier,
    # and the site voltage its watts are worked out with.
    "load_tier",
    "voltage",
}


def publish_hub_data(hass, hub_entry_id, hub_data):
    """Store the trimmed site result in hass.data for the hub's consumers.

    The single writer is the hub coordinator (sensor.py), once per site cycle.
    Returns the published dict.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    published = {key: hub_data.get(key) for key in _HUB_REPUBLISH_KEYS}
    published.update(
        {
            "last_update": datetime.now(timezone.utc),
            "grid_stale": hub_data.get("grid_stale", False),
            "group_data": hub_data.get("group_data", {}),
            "hub_status": hub_data.get("hub_status", "OK"),
            "hub_warnings": hub_data.get("hub_warnings", []),
        }
    )
    domain_data.setdefault("hub_data", {})[hub_entry_id] = published
    return published


class LoadJugglerHubDataSensor(
    SiteCycleConsumerMixin, HubEntityMixin, SensorEntity
):
    """Generic hub data sensor driven by a DataSensorDescription.

    Every one of these is a numeric reading. W/A/% sensors carry state_class
    MEASUREMENT (the description's default); the advisory kWh sensors override
    it to ENERGY + TOTAL - HA rejects ENERGY + MEASUREMENT, and TOTAL is the
    class for an amount that rises and falls. device_class is optional: a ratio
    in percent has no fitting HA device class, and borrowing one (BATTERY,
    POWER_FACTOR) would mislabel it everywhere.
    """

    def __init__(self, hass, config_entry, name, entity_id, description):
        self._init_entity(
            hass,
            config_entry,
            f"{name} {description.name}",
            f"{entity_id}_{description.key}",
        )
        self.entity_description = description
        self._attr_native_value = None
        self._estimate = None

    @property
    def extra_state_attributes(self):
        """For a figure that nets in the managed draws: whether it is an
        ESTIMATE this cycle - a charger's readout is stuck and its assumed draw
        is in the figure - with which chargers, on what evidence, since when
        (entities/readout.py). Nothing for every other hub figure."""
        if not self.entity_description.nets_managed_draw:
            return None
        return hub_estimate_attributes(self._estimate)

    def _read_site_data(self):
        """Publish this cycle's figure, or unknown when there isn't one.

        A key that arrives as None means the producer ran and reported that it
        has no measurement - a sensor unreadable with nothing to hold, so the
        engine substituted a safety value internally and refuses to publish it
        (see engine/hub_result.py). Clearing the value is what turns that into
        `unknown`; HOLDING the last one would freeze a stale reading that looks
        live, which for a figure like solar production is exactly the lie the
        substitution was suppressed to avoid.

        Before the first cycle there is no hub_data at all and nothing to
        report either way; availability (SiteFreshnessMixin) is the separate
        question of whether the producer is still running.
        """
        hub_data = self._hub_data()
        if not hub_data:
            return
        self._estimate = hub_data.get("draw_estimated")
        value = hub_data.get(self.entity_description.data_key)
        self._attr_native_value = (
            None if value is None else round(float(value), self.entity_description.decimals)
        )
