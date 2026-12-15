"""Tests for the site update cycle.

These tests create actual sensor entity instances with mocked HA states and
drive one hub site cycle (`_run_site_cycle`, the hub coordinator's own update
function) to verify the data flow from HA entities through the calculation
engine to the sensor state and the device commands.
"""

import time
from unittest.mock import patch, AsyncMock
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import with_inverter

from custom_components.dynamic_ocpp_evse.const import (
    DOMAIN,
    ENTRY_TYPE,
    ENTRY_TYPE_HUB,
    ENTRY_TYPE_LOAD,
    CONF_NAME,
    CONF_ENTITY_ID,
    CONF_HUB_ENTRY_ID,
    CONF_CHARGER_ID,
    CONF_OCPP_DEVICE_ID,
    CONF_EVSE_CURRENT_IMPORT_ENTITY_ID,
    CONF_EVSE_CURRENT_IMPORT_L1_ENTITY_ID,
    CONF_EVSE_CURRENT_IMPORT_L2_ENTITY_ID,
    CONF_EVSE_CURRENT_IMPORT_L3_ENTITY_ID,
    CONF_EVSE_CURRENT_OFFERED_ENTITY_ID,
    CONF_EVSE_POWER_OFFERED_ENTITY_ID,
    CONF_PHASE_A_CURRENT_ENTITY_ID,
    CONF_MAIN_BREAKER_RATING,
    CONF_MAX_IMPORT_POWER_ENTITY_ID,
    CONF_PHASE_VOLTAGE,
    CONF_GRID_EXPORT_LIMIT,
    CONF_BATTERY_SOC_ENTITY_ID,
    CONF_BATTERY_POWER_ENTITY_ID,
    CONF_BATTERY_MAX_CHARGE_POWER,
    CONF_BATTERY_MAX_DISCHARGE_POWER,
    CONF_LOAD_PRIORITY,
    CONF_EVSE_MINIMUM_CHARGE_CURRENT,
    CONF_EVSE_MAXIMUM_CHARGE_CURRENT,
    CONF_CHARGE_RATE_UNIT,
    CONF_PROFILE_VALIDITY_MODE,
    CONF_UPDATE_FREQUENCY,
    CONF_OCPP_PROFILE_TIMEOUT,
    CONF_CHARGE_PAUSE_DURATION,
    CONF_STACK_LEVEL,
    CONF_TOTAL_ALLOCATED_CURRENT,
    CONF_PHASES,
    CONF_EXCESS_TRIGGER_MARGIN,
    CONF_SOLAR_PRODUCTION_ENTITY_ID,
    CONF_BATTERY_CAPACITY_KWH,
    ENTRY_TYPE_INVERTER,
    CONF_CHARGE_LIMIT_ENTITY_ID,
    CONF_CHARGE_LIMIT_UNIT,
    CONF_CHARGE_LIMIT_MINIMUM,
    CONF_CHARGE_CONTROL_INTERVAL,
    CONF_BATTERY_NOMINAL_VOLTAGE,
    RAMP_DOWN_RATE,
    RAMP_UP_RATE,
    CHARGE_LIMIT_UNIT_AMPS,
    CHARGE_LIMIT_UNIT_WATTS,
    INVERTER_RT_APPLIED,
    INVERTER_RT_CONTROL_ENABLED,
    INVERTER_RT_ENFORCED_CHARGE_W,
    INVERTER_RT_LAST_WRITE,
    CONF_SOC_LIMIT_ENTITY_IDS,
    CONF_PHASE_B_CURRENT_ENTITY_ID,
    CONF_PHASE_C_CURRENT_ENTITY_ID,
    CONF_SOC_LIMIT_NORMAL_ENTITY_ID,
    INVERTER_RT_SOC_CONTROL_ENABLED,
    INPUT_STALE_TIMEOUT,
)
from custom_components.dynamic_ocpp_evse.sensor import (
    LoadJugglerDeviceSensor,
    LoadJugglerHubSensor,
    LoadJugglerHubDataSensor,
    HUB_SENSOR_DEFINITIONS,
)
from custom_components.dynamic_ocpp_evse.entities.inverter import (
    LoadJugglerInverterChargeControlSensor,
    LoadJugglerInverterSocControlSensor,
)
from custom_components.dynamic_ocpp_evse.control.inverter import (
    CONTROL_STATE_IDLE,
    CONTROL_STATE_LIMITING,
    CONTROL_STATE_OFF,
    soc_targets,
)
from custom_components.dynamic_ocpp_evse.entities.mixins import SITE_CYCLE_WORKERS


# ── Fixtures ───────────────────────────────────────────────────────────


@pytest.fixture
def setup_domain_data(hass, mock_hub_entry, mock_charger_entry, mock_inverter_entry):
    """Initialize hass.data[DOMAIN] with hub and charger structures."""
    mock_inverter_entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        "hubs": {
            mock_hub_entry.entry_id: {
                "entry": mock_hub_entry,
                "loads": [mock_charger_entry.entry_id],
                "distribution_mode": "Priority",
                "allow_grid_charging": True,
                "power_buffer": 0,
                "max_import_power": None,
                "battery_soc_target": 80,
                "battery_soc_min": 20,
            },
        },
        "loads": {
            mock_charger_entry.entry_id: {
                "entry": mock_charger_entry,
                "hub_entry_id": mock_hub_entry.entry_id,
                "min_current": None,
                "max_current": None,
                "device_power": None,
                "dynamic_control": True,
            },
        },
        "load_allocations": {
            mock_charger_entry.entry_id: 0,
        },
    }


def _set_ha_states(hass, hub_entry):
    """Populate HA entity states simulating a real solar installation.

    This represents a 3-phase system with:
    - Grid importing ~5A per phase
    - Battery at 80% SOC, discharging 500W
    - OCPP charger currently drawing 10A on L1
    """
    # Phase current sensors (what the hub reads to determine grid usage)
    hass.states.async_set(
        "sensor.inverter_phase_a", "5.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.inverter_phase_b", "4.5",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.inverter_phase_c", "3.8",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    # Grid power limit
    hass.states.async_set(
        "sensor.grid_power_limit", "17250",
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    # Battery
    hass.states.async_set(
        "sensor.battery_soc", "80",
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set(
        "sensor.battery_power", "-500",
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    # OCPP charger sensor - currently drawing 10A on L1
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "10.0",
        {
            "l1_current": 10.0,
            "l2_current": 0.0,
            "l3_current": 0.0,
            "device_class": "current",
            "unit_of_measurement": "A",
        },
    )
    hass.states.async_set(
        "sensor.wallbox_1_current_offered", "16.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    # Connector status - car is charging
    hass.states.async_set("sensor.wallbox_1_status_connector", "Charging")
    # Charge control switch - on
    hass.states.async_set("switch.wallbox_1_charge_control", "on")
    # Hub-level runtime state (written to hass.data, not entity states)
    hub_data = hass.data[DOMAIN]["hubs"][hub_entry.entry_id]
    hub_data["distribution_mode"] = "Priority"
    hub_data["allow_grid_charging"] = True
    hub_data["power_buffer"] = 200
    hub_data["battery_soc_target"] = 90
    hub_data["battery_soc_min"] = 20


@pytest.fixture
def charger_sensor(hass, mock_hub_entry, mock_charger_entry, setup_domain_data):
    """The charger's load sensor, on the site ``_set_ha_states`` describes."""
    _set_ha_states(hass, mock_hub_entry)
    return LoadJugglerDeviceSensor(
        hass, mock_charger_entry, mock_hub_entry, "Wallbox", "wallbox_1"
    )


@pytest.fixture
def mock_call():
    """HA's service calls - OCPP's included, there is no OCPP integration
    here - recorded and answered."""
    with patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ) as call:
        yield call


async def _run_site_cycle(hass, hub_entry, *load_sensors):
    """Drive one hub site cycle exactly as the hub's coordinator does.

    Registers the given load sensors as this hub's load processors (production
    does it from LoadJugglerDeviceSensor.async_added_to_hass), then runs the
    coordinator's update function: ONE site calculation, the auto-detect
    notifications, the hub_data republish, then each load processor in turn.
    Returns the published hub_data.
    """
    from custom_components.dynamic_ocpp_evse.sensor import async_run_hub_cycle

    processors = (
        hass.data.setdefault(DOMAIN, {})
        .setdefault("load_processors", {})
        .setdefault(hub_entry.entry_id, {})
    )
    for load_sensor in load_sensors:
        processors[load_sensor.config_entry.entry_id] = load_sensor

    return await async_run_hub_cycle(hass, hub_entry)


# ── Sensor creation tests ─────────────────────────────────────────────


async def test_charger_sensor_initializes(hass, mock_hub_entry, mock_charger_entry):
    """Test that the charger sensor initializes with correct attributes."""
    sensor = LoadJugglerDeviceSensor(
        hass, mock_charger_entry, mock_hub_entry, "Wallbox", "wallbox_1"
    )
    # Modern sensor API: the value is native_value, and unit/class/state_class
    # are declared as _attr_* rather than overridden properties.
    assert sensor.native_value is None
    assert sensor.native_unit_of_measurement == "A"
    assert sensor.device_class == SensorDeviceClass.CURRENT
    assert sensor.state_class == SensorStateClass.MEASUREMENT
    assert sensor.icon == "mdi:ev-station"
    assert sensor._pause_started_at is None
    # No cycle has processed this load, so it has no permit to report.
    assert sensor.available is False

    attrs = sensor.extra_state_attributes
    assert "state_class" not in attrs, (
        "state_class belongs on the entity, not in extra_state_attributes - "
        "HA reads it from the sensor's own property"
    )
    assert attrs["pause_active"] is False
    assert attrs["allocated_current"] is None
    assert attrs[CONF_HUB_ENTRY_ID] == mock_hub_entry.entry_id


async def test_hub_sensor_initializes(hass, mock_hub_entry):
    """Test that the hub sensor initializes with correct attributes."""
    sensor = LoadJugglerHubSensor(hass, mock_hub_entry, "Test Hub", "test_hub")
    # Unknown, NOT 0.0: 0 W of remaining site power is a real reading (the site
    # is at its limit) and must not stand in for "nothing calculated yet".
    assert sensor.native_value is None
    assert sensor.native_unit_of_measurement == "W"
    assert sensor.device_class == SensorDeviceClass.POWER
    assert sensor.state_class == SensorStateClass.MEASUREMENT
    # No hub_data published yet - the producer has never run.
    assert sensor.available is False
    assert "state_class" not in sensor.extra_state_attributes


async def test_hub_data_sensors_initialize(hass, mock_hub_entry):
    """Test that all hub data sensors from HUB_SENSOR_DEFINITIONS are created."""
    sensors = []
    for defn in HUB_SENSOR_DEFINITIONS:
        sensor = LoadJugglerHubDataSensor(
            hass, mock_hub_entry, "Test Hub", "test_hub", defn
        )
        sensors.append(sensor)

    assert len(sensors) == len(HUB_SENSOR_DEFINITIONS)
    # Verify each sensor has correct properties from its definition
    for sensor, defn in zip(sensors, HUB_SENSOR_DEFINITIONS):
        assert sensor._attr_name == f"Test Hub {defn.name}"
        assert sensor._attr_unique_id == f"test_hub_{defn.key}"
        assert sensor.native_value is None  # No data yet
        assert sensor.native_unit_of_measurement == defn.native_unit_of_measurement
        assert sensor.device_class == defn.device_class
        # W/A/% sensors are instantaneous readings (MEASUREMENT); the advisory
        # kWh forecast sensors override to ENERGY + TOTAL per their definitions
        # (HA rejects ENERGY + MEASUREMENT; TOTAL fits a rises-and-falls amount).
        assert sensor.state_class == defn.state_class
        assert sensor.available is False  # nothing published yet


# ── Calculation engine reads HA entity states ─────────────────────────


async def test_calculate_available_current_reads_ha_entities(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Verify that run_hub_calculation reads HA entity states.

    With 3-phase Standard mode, 25A breaker, grid importing ~5A/phase,
    the charger (3p, min=6A, max=16A) should get a real allocation.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)

    result = run_hub_calculation(hass, mock_hub_entry)

    # With the fix, HA entity states are actually read - Standard mode with
    # 25A breaker and grid importing ~5A/phase leaves ~20A headroom per phase,
    # capped by charger max (16A)
    assert result[CONF_TOTAL_ALLOCATED_CURRENT] > 0, (
        "Available current should be > 0 in Standard mode with spare grid capacity"
    )

    # Battery SOC should be read from sensor.battery_soc entity (80%)
    assert result.get("battery_soc") == 80.0, (
        "Battery SOC should be read from the HA entity"
    )

    # Per-phase remaining current (grid + inverter share) sums to
    # Site Remaining Power / voltage.
    per_phase_sum = (
        result.get("available_current_a", 0)
        + result.get("available_current_b", 0)
        + result.get("available_current_c", 0)
    )
    assert per_phase_sum == pytest.approx(
        result["total_site_available_power"] / 230, abs=1.0
    )

    # Charger targets should contain our charger with a real allocation
    load_targets = result.get("load_targets", {})
    assert mock_charger_entry.entry_id in load_targets, (
        "Charger should appear in load_targets"
    )
    assert load_targets[mock_charger_entry.entry_id] > 0, (
        "Charger target should be > 0 in Standard mode with available capacity"
    )


# ── Charger sensor update cycle tests ─────────────────────────────────


async def test_charger_sensor_update_calls_ocpp(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that a site cycle sends an OCPP set_charge_rate service call."""
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # The sensor should have called ocpp.set_charge_rate
    ocpp_calls = [
        c for c in mock_call.call_args_list
        if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]
    assert len(ocpp_calls) == 1, (
        f"Expected exactly 1 OCPP call, got {len(ocpp_calls)}"
    )

    call_data = ocpp_calls[0][0][2]  # positional arg 3 = service_data
    assert call_data["devid"] == "device_wallbox_1"
    assert "custom_profile" in call_data


async def test_charger_sensor_update_writes_hub_data(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that a site cycle populates hass.data hub_data for the hub sensors."""
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Hub data should now be populated
    hub_data = hass.data[DOMAIN].get("hub_data", {}).get(mock_hub_entry.entry_id, {})
    assert hub_data, "hub_data should be populated after charger sensor update"
    assert "last_update" in hub_data
    assert "total_site_available_power" in hub_data


async def test_charger_update_republishes_every_hub_sensor_key(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Every HUB_SENSOR_DEFINITIONS key must survive the site cycle's republish.

    Regression test: the republish used to be a hand-written key list that
    silently dropped sensor keys (available_grid_current & co.), leaving
    those hub sensors permanently unknown.
    """
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    hub_data = hass.data[DOMAIN].get("hub_data", {}).get(mock_hub_entry.entry_id, {})
    missing = [
        d.data_key for d in HUB_SENSOR_DEFINITIONS if d.data_key not in hub_data
    ]
    assert not missing, f"hub sensor keys dropped by the load republish: {missing}"


# ── Site cycle: one calculation per hub, whatever the load count ──────


def _extra_charger_entry(hub_entry, suffix):
    """Another EVSE on the same hub, identical apart from its identity."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title=f"Charger {suffix}",
        data={
            CONF_ENTITY_ID: f"charger_{suffix}",
            CONF_NAME: f"Charger {suffix}",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: f"charger_{suffix}",
            CONF_OCPP_DEVICE_ID: f"ocpp_device_{suffix}",
            CONF_EVSE_CURRENT_IMPORT_ENTITY_ID: "sensor.wallbox_1_current_import",
            CONF_EVSE_CURRENT_OFFERED_ENTITY_ID: "sensor.wallbox_1_current_offered",
            CONF_HUB_ENTRY_ID: hub_entry.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 2,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
            CONF_CHARGE_RATE_UNIT: "A",
            CONF_PROFILE_VALIDITY_MODE: "relative",
            CONF_UPDATE_FREQUENCY: 15,
            CONF_OCPP_PROFILE_TIMEOUT: 120,
            CONF_CHARGE_PAUSE_DURATION: 3,
            CONF_STACK_LEVEL: 3,
        },
    )


async def test_one_calculation_per_cycle_with_three_loads(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """One site cycle = ONE engine run + each load processed exactly once.

    Regression for ISSUES.md #8: with a DataUpdateCoordinator per load, every
    load ran the whole site calculation, so all cycle-counted engine state
    (power_stable_count, and the then cycle-counted settle detector and input
    EMAs) advanced N times per real interval on an N-load site. This test
    fails on that architecture: three loads produced three engine runs per
    interval.
    """
    from custom_components.dynamic_ocpp_evse import sensor as sensor_module

    _set_ha_states(hass, mock_hub_entry)

    load_sensors = [
        LoadJugglerDeviceSensor(
            hass, mock_charger_entry, mock_hub_entry, "Wallbox", "wallbox_1"
        )
    ]
    for suffix in ("b", "c"):
        extra = _extra_charger_entry(mock_hub_entry, suffix)
        hass.data[DOMAIN]["loads"][extra.entry_id] = {
            "entry": extra,
            "hub_entry_id": mock_hub_entry.entry_id,
            "min_current": None,
            "max_current": None,
            "device_power": None,
            "dynamic_control": True,
        }
        hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["loads"].append(extra.entry_id)
        hass.data[DOMAIN]["load_allocations"][extra.entry_id] = 0
        load_sensors.append(
            LoadJugglerDeviceSensor(
                hass, extra, mock_hub_entry, f"Charger {suffix}", f"charger_{suffix}"
            )
        )

    # Count processor runs without replacing the real behavior.
    process_counts = {}
    for load_sensor in load_sensors:
        real_process = load_sensor.async_process

        async def counted(hub_data, s=load_sensor, real_process=real_process):
            process_counts[s.config_entry.entry_id] = (
                process_counts.get(s.config_entry.entry_id, 0) + 1
            )
            await real_process(hub_data)

        load_sensor.async_process = counted

    engine_runs = []
    real_engine = sensor_module.run_hub_calculation

    def counted_engine(*args, **kwargs):
        engine_runs.append(args)
        return real_engine(*args, **kwargs)

    with patch.object(sensor_module, "run_hub_calculation", counted_engine), patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ):
        await _run_site_cycle(hass, mock_hub_entry, *load_sensors)

    assert len(engine_runs) == 1, (
        f"one site cycle must run the calculation once, ran it {len(engine_runs)}x"
    )
    assert engine_runs[0] == (hass, mock_hub_entry)
    assert process_counts == {
        load_sensor.config_entry.entry_id: 1 for load_sensor in load_sensors
    }, f"each load must be processed exactly once, got {process_counts}"
    # Really processed, not just called: every load carries a permit now.
    assert all(load_sensor._state is not None for load_sensor in load_sensors)


async def test_cycle_counted_engine_state_advances_once_per_cycle(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """The symptom behind ISSUES.md #8, in its current form.

    It used to assert `_settle_count`, the SETTLE_DRAW_CYCLES counter: with a
    coordinator per load that counter advanced once per load per interval, so
    three loads reached the settle threshold three times too early and the
    engine freed a still-ramping car's gap to other loads.

    That counter is gone - the settle detector is now a TIMESTAMP against
    SETTLE_DRAW_SECONDS, because a count of cycles is a duration only once you
    know the refresh rate. The marker is immune to the original bug by
    construction: re-running the engine cannot advance a wall-clock elapsed
    time, which is the better property. What this pins now is that the marker
    is seeded ONCE and does not move while the draw holds steady.

    The once-per-cycle invariant itself is pinned by its sibling,
    test_one_calculation_per_cycle_with_three_loads, which asserts the engine
    runs exactly once per site cycle however many loads are attached.
    """
    _set_ha_states(hass, mock_hub_entry)

    for suffix in ("b", "c"):
        extra = _extra_charger_entry(mock_hub_entry, suffix)
        hass.data[DOMAIN]["loads"][extra.entry_id] = {
            "entry": extra,
            "hub_entry_id": mock_hub_entry.entry_id,
            "dynamic_control": True,
        }
        hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["loads"].append(extra.entry_id)
        hass.data[DOMAIN]["load_allocations"][extra.entry_id] = 0
        # Charging like the first: the settle window runs only while energy
        # flows (dev/tests/test_start_settle.py), and without a status sensor
        # these two read Unknown.
        hass.states.async_set(f"sensor.charger_{suffix}_status_connector", "Charging")

    # Two cycles with an unchanged measured draw: the first seeds the counter,
    # the second is the first one that can increment it.
    await _run_site_cycle(hass, mock_hub_entry)
    await _run_site_cycle(hass, mock_hub_entry)

    seeded = {
        entry_id: runtime.get("_settle_since")
        for entry_id, runtime in hass.data[DOMAIN]["loads"].items()
    }
    assert all(v is not None for v in seeded.values()), (
        f"a steady draw must seed the settle marker on every load, got {seeded}"
    )
    first = dict(seeded)

    # A third cycle with the draw still steady must not re-seed it: the elapsed
    # time is the whole mechanism, and restarting the clock each cycle would
    # mean the draw never settles at all.
    await _run_site_cycle(hass, mock_hub_entry)
    again = {
        entry_id: runtime.get("_settle_since")
        for entry_id, runtime in hass.data[DOMAIN]["loads"].items()
    }
    assert again == first, (
        f"the settle marker must not be re-seeded while the draw holds: "
        f"{first} -> {again}"
    )


async def test_site_cycle_publishes_hub_data_with_no_loads(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """A hub with zero loads still gets fresh hub_data every site cycle.

    This is what the hub sensor's own (deleted) self-calculating fallback
    existed for - a second engine writer with a different hub_data shape.
    The hub coordinator now covers it, with the published shape unchanged.
    """
    _set_ha_states(hass, mock_hub_entry)
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["loads"] = []
    hass.data[DOMAIN]["loads"] = {}

    published = await _run_site_cycle(hass, mock_hub_entry)

    assert published is hass.data[DOMAIN]["hub_data"][mock_hub_entry.entry_id]
    missing = [
        d.data_key
        for d in HUB_SENSOR_DEFINITIONS
        if d.data_key not in published
    ]
    assert not missing, f"hub sensor keys missing from the republish: {missing}"
    assert published["last_update"] is not None

    # And the hub sensor reads it without running anything itself.
    hub_sensor = LoadJugglerHubSensor(hass, mock_hub_entry, "Test Hub", "test_hub")
    await hub_sensor.async_update()
    assert hub_sensor._total_site_available_power is not None
    assert hub_sensor.native_value is not None
    # A cycle just published, so the producer is fresh.
    assert hub_sensor.available is True


async def test_hub_sensor_reads_hub_data(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that hub sensor reads the values the site cycle published."""
    # First: run a site cycle to populate hub_data
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Then: run hub sensor update
    hub_sensor = LoadJugglerHubSensor(hass, mock_hub_entry, "Test Hub", "test_hub")
    await hub_sensor.async_update()

    # Hub sensor should have read the data - and publish it as its own value.
    assert hub_sensor._total_site_available_power is not None
    assert hub_sensor.native_value == round(
        hub_sensor._total_site_available_power, 0
    )
    assert hub_sensor.available is True


async def test_hub_data_sensor_reads_values(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that individual hub data sensors read their specific values."""
    # Populate hub_data via a site cycle
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Create a hub data sensor for "grid_power"
    defn = next(d for d in HUB_SENSOR_DEFINITIONS if d.data_key == "grid_power")
    data_sensor = LoadJugglerHubDataSensor(hass, mock_hub_entry, "Test Hub", "test_hub", defn)
    await data_sensor.async_update()

    # The sensor should have read from hub_data
    assert data_sensor.native_value is not None
    assert data_sensor.available is True


# ── Producer freshness: availability tracks the site cycle ────────────


async def test_site_remaining_power_is_unknown_not_zero_without_hub_data(
    hass, mock_hub_entry
):
    """With no site cycle behind it, the hub sensor must not read 0 W.

    0 W of remaining power says "the site is at its limit" - an automation that
    sheds load on that number would act on a value nobody calculated. The
    sensor reports unknown, and unavailable on top, because its producer has
    never run.
    """
    hub_sensor = LoadJugglerHubSensor(hass, mock_hub_entry, "Test Hub", "test_hub")
    await hub_sensor.async_update()

    assert hub_sensor.native_value is None
    assert hub_sensor.native_value != 0.0
    assert hub_sensor.available is False


async def test_hub_sensors_go_unavailable_when_the_producer_goes_stale(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """A hub whose site cycle stopped takes its readers down with it.

    The values in hass.data are still there and still perfectly readable - that
    is exactly the trap. A sensor that keeps publishing the last engine result
    looks live, so the freshness gate is what turns "the engine died 10 minutes
    ago" into something a dashboard and an automation can both see.
    """
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    hub_sensor = LoadJugglerHubSensor(hass, mock_hub_entry, "Test Hub", "test_hub")
    defn = next(d for d in HUB_SENSOR_DEFINITIONS if d.data_key == "grid_power")
    data_sensor = LoadJugglerHubDataSensor(
        hass, mock_hub_entry, "Test Hub", "test_hub", defn
    )
    await hub_sensor.async_update()
    await data_sensor.async_update()

    assert hub_sensor.available is True
    assert data_sensor.available is True
    last_reading = data_sensor.native_value

    # Age the publication past max(30 s, 3 x site_update_frequency) without
    # touching anything else - the producer stopped, the data did not move.
    hub_data = hass.data[DOMAIN]["hub_data"][mock_hub_entry.entry_id]
    hub_data["last_update"] = datetime.now(timezone.utc) - timedelta(minutes=10)

    assert hub_sensor.available is False
    assert data_sensor.available is False
    # The last value is retained (it is what returns the moment a cycle runs
    # again) - availability, not the value, is what carries the staleness.
    assert data_sensor.native_value == last_reading


async def test_load_sensor_availability_follows_its_own_processing(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """The load's permit sensor is keyed on ITS last processed cycle.

    hub_data being fresh is not enough: a load the cycle never reached has no
    permit, and reporting the previous one would be a licence to draw power
    that was not granted this cycle.
    """
    assert charger_sensor.available is False  # never processed

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    assert charger_sensor._last_update is not None
    assert charger_sensor.available is True

    # hub_data stays fresh; only this load's own processing goes stale.
    charger_sensor._last_update = datetime.now(timezone.utc) - timedelta(minutes=10)
    assert charger_sensor.available is False


async def test_a_load_sensor_writes_only_when_more_than_last_update_changed(
    hass,
    mock_hub_entry,
    charger_sensor,
):
    """last_update moves every cycle, so writing on every cycle made every
    cycle a new state: at Home three idle loads at 0 A wrote ~1 kB each every
    5-10 s, each a new attributes row in the recorder (2026-11-10)."""
    charger_sensor.entity_id = charger_sensor.entity_id or "sensor.wallbox_available_current"
    with patch.object(charger_sensor, "_async_apply", new_callable=AsyncMock) as apply, \
            patch.object(charger_sensor, "async_write_ha_state") as write:
        await charger_sensor.async_process({})
        await charger_sensor.async_process({})
        assert write.call_count == 1  # the second cycle moved only last_update

        charger_sensor._state = 7
        await charger_sensor.async_process({})
        assert write.call_count == 2  # a new permit is written

        # processing fails from here on: last_update stops, the load goes stale -
        # and the unavailable state must still reach HA
        apply.side_effect = RuntimeError("boom")
        charger_sensor._last_update = datetime.now(timezone.utc) - timedelta(minutes=10)
        await charger_sensor.async_process({})
        assert write.call_count == 3 and charger_sensor.available is False


async def test_site_cycle_adopts_readers_registered_before_the_hub(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """A reader that registered before its hub's coordinator existed gets bound.

    Child entries (groups, inverters, loads) can have their sensor platform set
    up before the hub's, so `hub_coordinators[hub_entry_id]` may be missing at
    the moment the entity is added. It registers in the site-cycle bucket
    anyway and the hub's next tick adopts it. The same pass re-binds readers
    left on a coordinator a hub reload replaced.
    """
    from custom_components.dynamic_ocpp_evse.entities.mixins import (
        SITE_CYCLE_LISTENERS,
        attach_site_cycle_listeners,
    )

    class _FakeCoordinator:
        def __init__(self):
            self.listeners = []

        def async_add_listener(self, cb):
            self.listeners.append(cb)
            return lambda: self.listeners.remove(cb)

    reader = LoadJugglerHubDataSensor(
        hass,
        mock_hub_entry,
        "Test Hub",
        "test_hub",
        next(d for d in HUB_SENSOR_DEFINITIONS if d.data_key == "grid_power"),
    )
    hass.data[DOMAIN].setdefault(SITE_CYCLE_LISTENERS, {})[mock_hub_entry.entry_id] = {
        id(reader): reader
    }

    first = _FakeCoordinator()
    attach_site_cycle_listeners(hass, mock_hub_entry.entry_id, first)
    assert len(first.listeners) == 1
    assert reader._site_cycle_coordinator is first

    # Idempotent: the per-tick pass must not stack a listener every cycle.
    attach_site_cycle_listeners(hass, mock_hub_entry.entry_id, first)
    assert len(first.listeners) == 1

    # A hub reload swaps the coordinator - the reader moves across, and does
    # not leave a subscription behind on the dead one.
    second = _FakeCoordinator()
    attach_site_cycle_listeners(hass, mock_hub_entry.entry_id, second)
    assert first.listeners == []
    assert len(second.listeners) == 1
    assert reader._site_cycle_coordinator is second

    # No coordinator yet is a no-op, not a crash.
    attach_site_cycle_listeners(hass, mock_hub_entry.entry_id, None)
    assert reader._site_cycle_coordinator is second


# ── Charge pause logic ────────────────────────────────────────────────


async def test_charge_pause_starts_when_below_minimum(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """Test that charge pause starts when allocated current < min_current.

    Uses Solar mode with grid importing (no export surplus). The charger
    is active (connector_status=Charging) but gets 0A because there is
    no solar power available - triggering the pause logic.

    The prior runnable permit is seeded deliberately. This test used to run a
    single cycle on a fresh sensor, which is the COLD START, not a shed - and
    that is the case the pause must now leave alone (see
    test_a_cold_start_does_not_arm_the_charge_pause). What is under test here
    is unchanged: a load that was running and loses its permit pauses.
    """
    # Override to Solar Only mode - with grid importing there is no solar surplus
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Only"

    charger_sensor._had_runnable_permit = True
    # ...and the shortage was there on the cycle before too: a pause takes
    # two site cycles of it in a row, and these tests drive one decision.
    charger_sensor._short_last_cycle = True

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # In Solar Only mode with no export, charger gets 0A which is < min (6A)
    assert charger_sensor._pause_started_at is not None, (
        "Pause should start when allocated current (0) < min_current (6)"
    )
    assert charger_sensor.extra_state_attributes["pause_active"] is True


async def test_a_pause_sends_its_0a_once_valid_for_the_whole_pause(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """A pause's 0 A goes out once, valid for the pause profile validity
    (1 h by default, longer than the 3-min pause) plus the usual 120 s, and
    sends nothing while that holds - re-sending it every command interval
    restarted a go-eCharger's charging cycle every 30 s. A charger that draws
    anyway (a reboot lost the profile) gets it again, and so does one whose
    hold ran out while the pause went on: a lapsed 0 A let Home's EVBox fall
    back to 16 A in Excess mode after sunset (2026-10-12)."""
    from datetime import datetime

    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Only"
    charger_sensor._had_runnable_permit = True
    charger_sensor._short_last_cycle = True

    def profiles():
        return [
            c[0][2]["custom_profile"] for c in mock_call.call_args_list
            if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
        ]

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is not None
    (first,) = profiles()
    assert first["chargingSchedule"]["chargingSchedulePeriod"][0]["limit"] == 0
    if "validTo" in first:  # absolute validity
        valid_s = (
            datetime.strptime(first["validTo"], "%Y-%m-%dT%H:%M:%SZ")
            - datetime.strptime(first["validFrom"], "%Y-%m-%dT%H:%M:%SZ")
        ).total_seconds() - 60  # validFrom lies PROFILE_VALID_FROM_LEAD_S back
    else:  # relative
        valid_s = first["chargingSchedule"]["duration"]
    assert 120 + 3595 <= valid_s <= 120 + 3600, valid_s  # 1 h hold + 120 s

    # The car obeys: the rest of the pause sends nothing.
    hass.states.async_set("sensor.wallbox_1_current_import", "0.0", {"unit_of_measurement": "A"})
    for _ in range(3):
        charger_sensor._last_command_time -= 10_000
        await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is not None
    assert len(profiles()) == 1

    # The charger draws anyway (a reboot lost the profile): the 0 A goes out
    # again. The draw is put straight into the hub's published figures - the
    # engine's own readout guard would take a fixture reading for 0 A.
    hub_data = await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert len(profiles()) == 1
    hub_data = {**hub_data, "load_draw": {**hub_data.get("load_draw", {}), mock_charger_entry.entry_id: 10.0}}
    charger_sensor._last_command_time -= 10_000
    await charger_sensor.async_process(hub_data)
    assert len(profiles()) == 2
    assert profiles()[-1]["chargingSchedule"]["chargingSchedulePeriod"][0]["limit"] == 0

    # The car obeys again, and the pause outlives the hold (no surplus after
    # sunset): nothing until the hold runs out, then one refresh.
    hub_data = {**hub_data, "load_draw": {**hub_data.get("load_draw", {}), mock_charger_entry.entry_id: 0.0}}
    charger_sensor._last_command_time -= 10_000
    await charger_sensor.async_process(hub_data)
    assert len(profiles()) == 2
    charger_sensor._pause_hold_until -= 10_000
    charger_sensor._last_command_time -= 10_000
    await charger_sensor.async_process(hub_data)
    assert len(profiles()) == 3
    assert profiles()[-1]["chargingSchedule"]["chargingSchedulePeriod"][0]["limit"] == 0
    charger_sensor._last_command_time -= 10_000
    await charger_sensor.async_process(hub_data)
    assert len(profiles()) == 3


async def test_a_cold_start_does_not_arm_the_charge_pause(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """A permit of 0 on the first cycle is missing information, not a shed.

    After a restart the engine's permit is 0 because the CT EMAs have no
    history and the hub has not published a cycle yet. Arming the pause on it
    withheld the permit for the whole dwell once it did arrive - on the rig a
    power station sat commanded-off through 3 minutes of 1.1 kW surplus after
    every restart, and an options change reloads the entry.
    """
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Only"

    assert charger_sensor._had_runnable_permit is False, "fresh sensor, nothing granted yet"

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    assert charger_sensor._pause_started_at is None, (
        "A load that has never held a permit cannot be cycling, so there is "
        "nothing for the pause to bound"
    )
    assert charger_sensor.extra_state_attributes["pause_active"] is False
    # The command is still 0 - that comes from the permit being below the
    # minimum, not from the pause. Only RECOVERY was ever at stake.
    assert charger_sensor._available_current < 6.0


async def test_a_car_that_finished_does_not_arm_the_charge_pause(
    hass, mock_hub_entry, mock_charger_entry, charger_sensor, mock_call,
):
    """A permit of 0 because the car asks for nothing is not a shed. The third
    site, 2026-11-20: a car at its charge limit (Finishing) armed the pause,
    was released ten seconds later and was held at 0 A for 3 minutes."""
    # Solar Only with no surplus: nothing to give, whatever the car wants.
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Only"
    charger_sensor._had_runnable_permit = True
    charger_sensor._short_last_cycle = True
    hass.states.async_set("sensor.wallbox_1_status_connector", "Finishing")

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._available_current < 6.0
    assert charger_sensor._pause_started_at is None

    # the same shortage with a car that wants to charge does arm it
    hass.states.async_set("sensor.wallbox_1_status_connector", "Charging")
    charger_sensor._last_command_time = float("-inf")
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is not None


async def test_a_permit_after_a_cold_start_is_not_withheld(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """The whole point of the guard: recovery is immediate, not after a dwell.

    Cold start with no surplus, then surplus arrives. Without the guard the
    first cycle armed a 3-minute dwell and this second cycle still commanded 0.
    """
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Only"

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is None

    # Surplus arrives: back to the default mode, which the rig's states grant.
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Standard"
    # The per-load update_frequency gate RETURNS before the limit and pause
    # block, so a cycle this soon after the last send would skip the decision
    # entirely and prove nothing. Backdating the last send is what a real site
    # gets for free by waiting out its own update frequency.
    charger_sensor._last_command_time -= 10_000
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Asserted on the DECISION rather than the OCPP call: the per-load
    # update_frequency gate suppresses a send this soon after the last one, so
    # back-to-back cycles dispatch nothing and the call list would be empty
    # whatever the pause did. No armed pause plus a runnable permit is exactly
    # what makes the limit branch return the permit (`limit =
    # round(self._available_current, 1)`), so this pins the same thing.
    assert charger_sensor._pause_started_at is None, (
        "no dwell may stand between the load and a permit it never lost"
    )
    assert charger_sensor.extra_state_attributes["pause_active"] is False
    assert charger_sensor._available_current >= 6.0, charger_sensor._available_current
    assert charger_sensor._had_runnable_permit is True


async def test_charge_pause_holds_at_zero(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """Test that during pause, the OCPP profile limit is set to 0.

    Uses Solar mode with no export surplus so the charger gets 0A allocation.
    """
    # Override to Solar Only mode - charger gets 0A allocation
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Only"
    # The shortage was there on the cycle before too (a pause takes two site
    # cycles of it in a row), so this one cycle decides.
    charger_sensor._short_last_cycle = True

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Find the OCPP call and check the limit
    ocpp_calls = [
        c for c in mock_call.call_args_list
        if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]
    assert len(ocpp_calls) == 1
    profile = ocpp_calls[0][0][2]["custom_profile"]
    limit = profile["chargingSchedule"]["chargingSchedulePeriod"][0]["limit"]
    assert limit == 0, f"During pause, limit should be 0A but got {limit}"


async def test_no_ocpp_call_without_device_id(
    hass,
    mock_hub_entry,
    setup_domain_data,
):
    """Test that sensor skips OCPP call when OCPP device ID is missing."""
    _set_ha_states(hass, mock_hub_entry)

    # Create a charger entry without OCPP device ID
    charger_entry_no_device = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="No Device Charger",
        data={
            CONF_ENTITY_ID: "no_device_charger",
            CONF_NAME: "No Device",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: "no_device",
            # No CONF_OCPP_DEVICE_ID!
            CONF_EVSE_CURRENT_IMPORT_ENTITY_ID: "sensor.wallbox_1_current_import",
            CONF_EVSE_CURRENT_OFFERED_ENTITY_ID: "sensor.wallbox_1_current_offered",
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 1,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
            CONF_CHARGE_RATE_UNIT: "A",
            CONF_PROFILE_VALIDITY_MODE: "relative",
            CONF_UPDATE_FREQUENCY: 15,
            CONF_OCPP_PROFILE_TIMEOUT: 120,
            CONF_CHARGE_PAUSE_DURATION: 3,
            CONF_STACK_LEVEL: 3,
        },
    )

    # Register in domain data
    hass.data[DOMAIN]["loads"][charger_entry_no_device.entry_id] = {
        "entry": charger_entry_no_device,
        "hub_entry_id": mock_hub_entry.entry_id,
        "min_current": None,
        "max_current": None,
        "device_power": None,
        "dynamic_control": True,
    }
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["loads"].append(
        charger_entry_no_device.entry_id
    )
    hass.data[DOMAIN]["load_allocations"][charger_entry_no_device.entry_id] = 0

    sensor = LoadJugglerDeviceSensor(
        hass, charger_entry_no_device, mock_hub_entry, "No Device", "no_device_charger"
    )

    with patch("homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock) as mock_call:
        await _run_site_cycle(hass, mock_hub_entry, sensor)

        # Should NOT have called any OCPP service
        ocpp_calls = [
            c for c in mock_call.call_args_list
            if c[0][0] == "ocpp"
        ]
        assert len(ocpp_calls) == 0, "Should not call OCPP without device ID"


# ── OCPP profile format tests ─────────────────────────────────────────


async def test_relative_profile_format(hass, mock_hub_entry, charger_sensor, mock_call):
    """Test that a relative-mode profile has correct structure."""
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    ocpp_calls = [
        c for c in mock_call.call_args_list
        if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]
    profile = ocpp_calls[0][0][2]["custom_profile"]

    # Relative profile structure
    assert profile["chargingProfileKind"] == "Relative"
    assert profile["chargingProfilePurpose"] == "TxDefaultProfile"
    assert profile["stackLevel"] == 3
    assert "duration" in profile["chargingSchedule"]
    assert profile["chargingSchedule"]["chargingRateUnit"] == "A"


async def test_absolute_profile_format(
    hass,
    mock_hub_entry,
    setup_domain_data,
):
    """Test that an absolute-mode profile has validFrom/validTo timestamps."""
    _set_ha_states(hass, mock_hub_entry)

    # Create charger with absolute profile mode
    charger_absolute = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Abs Charger",
        data={
            CONF_ENTITY_ID: "abs_charger",
            CONF_NAME: "Abs Charger",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: "abs_charger",
            CONF_OCPP_DEVICE_ID: "device_abs",
            CONF_EVSE_CURRENT_IMPORT_ENTITY_ID: "sensor.wallbox_1_current_import",
            CONF_EVSE_CURRENT_OFFERED_ENTITY_ID: "sensor.wallbox_1_current_offered",
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 1,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
            CONF_CHARGE_RATE_UNIT: "A",
            CONF_PROFILE_VALIDITY_MODE: "absolute",
            CONF_UPDATE_FREQUENCY: 15,
            CONF_OCPP_PROFILE_TIMEOUT: 120,
            CONF_CHARGE_PAUSE_DURATION: 3,
            CONF_STACK_LEVEL: 3,
        },
    )

    hass.data[DOMAIN]["loads"][charger_absolute.entry_id] = {
        "entry": charger_absolute,
        "hub_entry_id": mock_hub_entry.entry_id,
        "min_current": None,
        "max_current": None,
        "device_power": None,
        "dynamic_control": True,
    }
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["loads"].append(
        charger_absolute.entry_id
    )
    hass.data[DOMAIN]["load_allocations"][charger_absolute.entry_id] = 0

    sensor = LoadJugglerDeviceSensor(
        hass, charger_absolute, mock_hub_entry, "Abs Charger", "abs_charger"
    )

    with patch("homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock) as mock_call:
        await _run_site_cycle(hass, mock_hub_entry, sensor)

        ocpp_calls = [
            c for c in mock_call.call_args_list
            if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
        ]
        profile = ocpp_calls[0][0][2]["custom_profile"]

        # Absolute profile structure
        assert profile["chargingProfileKind"] == "Absolute"
        assert "validFrom" in profile
        assert "validTo" in profile
        assert "startSchedule" in profile["chargingSchedule"]


# ── Charge rate unit conversion ────────────────────────────────────────


async def test_watts_charge_rate_conversion(
    hass,
    mock_hub_entry,
    setup_domain_data,
):
    """Test that charge rate in Watts mode converts A to W correctly."""
    _set_ha_states(hass, mock_hub_entry)

    charger_watts = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Watts Charger",
        data={
            CONF_ENTITY_ID: "watts_charger",
            CONF_NAME: "Watts Charger",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: "watts_charger",
            CONF_OCPP_DEVICE_ID: "device_watts",
            CONF_EVSE_CURRENT_IMPORT_ENTITY_ID: "sensor.wallbox_1_current_import",
            CONF_EVSE_CURRENT_OFFERED_ENTITY_ID: "sensor.wallbox_1_current_offered",
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 1,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
            CONF_CHARGE_RATE_UNIT: "W",
            CONF_PROFILE_VALIDITY_MODE: "relative",
            CONF_UPDATE_FREQUENCY: 15,
            CONF_OCPP_PROFILE_TIMEOUT: 120,
            CONF_CHARGE_PAUSE_DURATION: 3,
            CONF_STACK_LEVEL: 3,
        },
    )

    hass.data[DOMAIN]["loads"][charger_watts.entry_id] = {
        "entry": charger_watts,
        "hub_entry_id": mock_hub_entry.entry_id,
        "min_current": None,
        "max_current": None,
        "device_power": None,
        "dynamic_control": True,
    }
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["loads"].append(
        charger_watts.entry_id
    )
    hass.data[DOMAIN]["load_allocations"][charger_watts.entry_id] = 0

    sensor = LoadJugglerDeviceSensor(
        hass, charger_watts, mock_hub_entry, "Watts Charger", "watts_charger"
    )

    with patch("homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock) as mock_call:
        await _run_site_cycle(hass, mock_hub_entry, sensor)

        ocpp_calls = [
            c for c in mock_call.call_args_list
            if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
        ]
        profile = ocpp_calls[0][0][2]["custom_profile"]
        assert profile["chargingSchedule"]["chargingRateUnit"] == "W"


# ── Hub status: name the unavailable sensor ──────────────────────────


async def test_hub_status_names_unavailable_sensor(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """An unavailable configured sensor is named in the status line itself,
    not just buried in the warnings attribute."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    # Knock out the battery power sensor.
    hass.states.async_set(
        "sensor.battery_power", "unavailable",
        {"device_class": "power", "unit_of_measurement": "W"},
    )

    result = run_hub_calculation(hass, mock_hub_entry)

    # The status line names the sensor; the warning carries the entity_id.
    assert result["hub_status"].startswith("Sensor unavailable:")
    assert "Battery power (Inverter)" in result["hub_status"]
    assert any(
        "sensor.battery_power" in w for w in result["hub_warnings"]
    )


async def test_the_override_sensor_applies_whatever_the_slider_checkbox_says(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """A configured max-import override sensor IS the limit, ticked box or not.

    The checkbox is "Create max import power limit slider" and its help text
    says the override sensor "takes precedence over both the slider and this
    checkbox". 565a0bf inverted that and gated the sensor on the box, reading
    an unticked box beside a configured sensor as a leftover. It was the
    intended configuration - a site driving the limit from its own sensor
    has no use for a slider - and the live SE17K's 15-minute block limit went
    unapplied from 2026-09-07 until the 2026-09-14 export showed the published
    grid headroom up to 9 kW above sensor-minus-import.

    Pinned on all three paths that read the pair: the engine's limit, the hub
    status report of the sensor's dropouts, and (by absence) the slider.
    """
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_ENABLE_MAX_IMPORT_POWER,
        CONF_MAX_IMPORT_POWER_ENTITY_ID,
    )
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    mock_hub_entry.add_to_hass(hass)
    _set_ha_states(hass, mock_hub_entry)
    # A limit low enough to bind: the fixture imports ~3 kW.
    hass.states.async_set(
        "sensor.grid_power_limit", "6000",
        {"device_class": "power", "unit_of_measurement": "W"},
    )

    def _with(**options):
        hass.config_entries.async_update_entry(
            mock_hub_entry, options={**mock_hub_entry.options, **options}
        )
        return run_hub_calculation(hass, mock_hub_entry)

    ticked = _with(**{CONF_ENABLE_MAX_IMPORT_POWER: True})
    unticked = _with(**{CONF_ENABLE_MAX_IMPORT_POWER: False})

    # The engine's limit: the sensor binds, and the checkbox changes nothing.
    assert ticked["available_grid_power"] <= 6000, ticked["available_grid_power"]
    assert unticked["available_grid_power"] == ticked["available_grid_power"]
    assert unticked["load_targets"] == ticked["load_targets"]

    # The sensor's dropouts are the site's business either way, so the hub
    # status reports them - and meanwhile the last limit read still binds:
    # an unreadable override sensor used to lift the cap to unlimited.
    hass.states.async_set("sensor.grid_power_limit", "unavailable")
    dropped = _with(**{CONF_ENABLE_MAX_IMPORT_POWER: False})
    assert "Max import power sensor" in dropped["hub_status"], dropped["hub_status"]
    assert dropped["available_grid_power"] == ticked["available_grid_power"]
    assert dropped["load_targets"] == ticked["load_targets"]

    # With NO sensor and the box unticked there is no limit and nothing to
    # report - that, not a configured sensor, is what "unused" looks like.
    options = {k: v for k, v in mock_hub_entry.options.items() if k != CONF_MAX_IMPORT_POWER_ENTITY_ID}
    hass.config_entries.async_update_entry(
        mock_hub_entry, options={**options, CONF_ENABLE_MAX_IMPORT_POWER: False}
    )
    unused = run_hub_calculation(hass, mock_hub_entry)
    assert unused["available_grid_power"] > 6000, unused["available_grid_power"]
    assert "Max import power" not in unused["hub_status"]
    assert not any("Max import power" in w for w in unused["hub_warnings"])


# ── Cold-start grid failsafe: assumed for safety, never published ────


def _knock_out_grid_cts(hass):
    """Every grid CT unreadable, as on a cold start or an entry reload."""
    for entity_id in (
        "sensor.inverter_phase_a",
        "sensor.inverter_phase_b",
        "sensor.inverter_phase_c",
    ):
        hass.states.async_set(
            entity_id,
            "unavailable",
            {"device_class": "current", "unit_of_measurement": "A"},
        )


async def test_cold_start_grid_assumption_is_not_published_as_a_measurement(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """The failsafe drives the allocation; it must not become a reading.

    With the CTs unreadable and no EMA history, _resolve_grid_phases assumes
    every phase is loaded right up to the main breaker - deliberately, so a
    blind site hands out no grid headroom. That number is a safety fabrication,
    and publishing it painted a 3 x 25 A x 230 V = 17,250 W grid spike onto
    Current Grid Power, the recorder and long-term statistics on every reload.
    The allocation still runs on the assumption; the published grid
    MEASUREMENTS report nothing at all.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    _knock_out_grid_cts(hass)

    result = run_hub_calculation(hass, mock_hub_entry)

    # --- The allocation side, unchanged: the worst case still binds. ---
    # Every phase is taken as loaded to the 25 A breaker, so the only grid
    # headroom left is the charger's own measured draw, which the feedback loop
    # hands back: post-feedback import (25-10) + 25 + 25 = 65 A = 14,950 W
    # against the 17,250 W import limit less the 200 W buffer -> 2,100 W.
    assert result["available_grid_power"] == 2100
    # The permit that leaves is well under the charger's 16 A maximum.
    assert result["load_targets"][mock_charger_entry.entry_id] == 8.0
    assert result[CONF_TOTAL_ALLOCATED_CURRENT] == 8.0

    # --- The measurement side: None, not the fabrication. ---
    for key in ("grid_power", "total_export_power", "household_power"):
        assert result[key] is None, key
    # The exact spike the maintainer saw on the live site.
    assert result["grid_power"] != 3 * 25 * 230

    # A real reading resumes publication on the very next cycle.
    _set_ha_states(hass, mock_hub_entry)
    recovered = run_hub_calculation(hass, mock_hub_entry)
    assert recovered["grid_power"] is not None
    assert recovered["grid_power"] > 0
    assert recovered["total_export_power"] is not None
    assert recovered["household_power"] is not None


async def test_cold_start_hands_out_no_grid_sourced_permit(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Pin the failsafe's whole purpose: a blind site allocates strictly less.

    The same site, the same sensors, the only difference being whether the CTs
    can be read. Nulling the published measurements must not loosen the
    allocation by a single amp.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    _knock_out_grid_cts(hass)
    blind = run_hub_calculation(hass, mock_hub_entry)

    # Fresh hub runtime (no EMA history carried over) with healthy CTs, for
    # the comparison: a site that can see itself grants strictly more.
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id].pop("_ema_inputs", None)
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id].pop("grid_stale_since", None)
    _set_ha_states(hass, mock_hub_entry)
    seeing = run_hub_calculation(hass, mock_hub_entry)

    assert blind["available_grid_power"] < seeing["available_grid_power"]
    assert (
        blind["total_site_available_power"]
        < seeing["total_site_available_power"]
    )
    assert (
        blind["load_available"][mock_charger_entry.entry_id]
        < seeing["load_available"][mock_charger_entry.entry_id]
    )
    # And the blind cycle is the one publishing no grid measurement, so the
    # comparison is between a real reading and a deliberate silence.
    assert blind["grid_power"] is None
    assert seeing["grid_power"] is not None


async def test_a_held_grid_reading_still_publishes_after_a_dropout(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """A held EMA value is an estimate, not a fabrication - so it publishes.

    The distinction the whole fix rests on: the sensor died mid-run, so we know
    what the phase was doing moments ago and holding it is honest. Blanking the
    grid sensors through every brief CT dropout would be its own bug.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    healthy = run_hub_calculation(hass, mock_hub_entry)
    assert healthy["grid_power"] is not None

    # Now the CTs drop out, with EMA history behind them.
    _knock_out_grid_cts(hass)
    held = run_hub_calculation(hass, mock_hub_entry)

    assert held["grid_power"] is not None
    assert held["grid_power"] == pytest.approx(healthy["grid_power"], rel=0.05)
    assert held["household_power"] is not None


async def test_current_grid_power_sensor_reads_unknown_on_a_cold_start(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Entity tier: None in hub_data reaches HA as `unknown`.

    Availability is not the mechanism here - the producer ran, on time, and
    reported honestly that it has no grid measurement. The state is unknown
    while the sensor stays available, which is exactly what keeps the fake
    spike out of the recorder.
    """
    _knock_out_grid_cts(hass)

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    defn = next(d for d in HUB_SENSOR_DEFINITIONS if d.data_key == "grid_power")
    sensor = LoadJugglerHubDataSensor(
        hass, mock_hub_entry, "Test Hub", "test_hub", defn
    )
    await sensor.async_update()

    assert hass.data[DOMAIN]["hub_data"][mock_hub_entry.entry_id]["grid_power"] is None
    assert sensor.native_value is None
    assert sensor.available is True

    # The first healthy cycle gives the sensor its reading.
    _set_ha_states(hass, mock_hub_entry)
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    await sensor.async_update()
    assert sensor.native_value is not None


# ── Dead solar sensor: 0 W for the maths, nothing published ──────────


def _solar_hub(hass, slug, solar_entity):
    """A hub whose one inverter has only a solar production sensor.

    Measured solar (not derived), so ``solar_power`` is exactly that sensor's
    reading and ``household_power`` comes from the supply identity - the two
    published figures a fabricated 0 W would poison.
    """
    return with_inverter(hass, MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title=f"Solar Hub {slug}",
        data={
            CONF_NAME: f"Solar Hub {slug}",
            CONF_ENTITY_ID: f"solar_hub_{slug}",
            ENTRY_TYPE: ENTRY_TYPE_HUB,
        },
        options={
            CONF_PHASE_A_CURRENT_ENTITY_ID: f"sensor.sl_{slug}_phase_a",
            CONF_MAIN_BREAKER_RATING: 25,
            CONF_PHASE_VOLTAGE: 230,
            CONF_SOLAR_PRODUCTION_ENTITY_ID: solar_entity,
        },
    ), slug=f"solar_inverter_{slug}")


def _set_solar_states(hass, slug, solar_entity, solar_state):
    """2 A of import on phase A, and whatever the solar sensor is doing."""
    hass.states.async_set(
        f"sensor.sl_{slug}_phase_a", "2.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        solar_entity, solar_state,
        {"device_class": "power", "unit_of_measurement": "W"},
    )


async def test_a_dead_solar_sensor_publishes_no_production(hass):
    """Configured, unreadable, no history - 0 W internally, unknown outside.

    The one place that substitutes it (engine/readers.py) keeps handing 0 W to
    the calculation, because the household maths cannot take None and 0 W is
    the conservative figure. Publishing it painted a confident 0 W onto Current
    Solar Power - right at night, a lie in daylight, and in long-term
    statistics either way.

    Two hubs identical but for what their solar sensor says decide it: the one
    reading a real 0 W and the one that cannot be read at all must allocate
    identically (the internal figure really is the same 0 W), and differ only
    in what they publish.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    dead = _solar_hub(hass, "dead", "sensor.sl_dead_pv")
    zero = _solar_hub(hass, "zero", "sensor.sl_zero_pv")
    hass.data[DOMAIN] = {
        "hubs": {dead.entry_id: {"loads": []}, zero.entry_id: {"loads": []}},
        "loads": {},
        "load_allocations": {},
    }
    _set_solar_states(hass, "dead", "sensor.sl_dead_pv", STATE_UNAVAILABLE)
    _set_solar_states(hass, "zero", "sensor.sl_zero_pv", "0")

    dead_result = run_hub_calculation(hass, dead)
    zero_result = run_hub_calculation(hass, zero)

    # --- The measurement side: nothing, rather than a confident 0 W. ---
    assert dead_result["solar_power"] is None
    # The household figure is the supply identity, which consumes solar - so it
    # carries the fabrication and goes with it.
    assert dead_result["household_power"] is None

    # --- The allocation side: byte-for-byte the same as a measured 0 W. ---
    assert zero_result["solar_power"] == 0
    for key in (
        "available_solar_power",
        "available_solar_current",
        "available_grid_power",
        "total_site_available_power",
        "available_current_a",
        "excess_available",
    ):
        assert dead_result[key] == zero_result[key], key


async def test_a_solar_reading_resumes_publication_on_the_first_cycle(hass):
    """The silence lasts exactly as long as the sensor is unreadable."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _solar_hub(hass, "resume", "sensor.sl_resume_pv")
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": []}},
        "loads": {},
        "load_allocations": {},
    }
    _set_solar_states(hass, "resume", "sensor.sl_resume_pv", STATE_UNAVAILABLE)
    assert run_hub_calculation(hass, hub)["solar_power"] is None

    _set_solar_states(hass, "resume", "sensor.sl_resume_pv", "3000")
    recovered = run_hub_calculation(hass, hub)
    assert recovered["solar_power"] == 3000
    assert recovered["household_power"] is not None


async def test_a_held_solar_reading_still_publishes_after_a_dropout(hass):
    """A held EMA value is an estimate, not a fabrication - so it publishes.

    Same distinction the grid fix rests on: the sensor died moments ago and we
    know what it was reading, so holding it is honest. Blanking Current Solar
    Power through every brief dropout would be its own bug.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _solar_hub(hass, "held", "sensor.sl_held_pv")
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": []}},
        "loads": {},
        "load_allocations": {},
    }
    _set_solar_states(hass, "held", "sensor.sl_held_pv", "4000")
    healthy = run_hub_calculation(hass, hub)
    assert healthy["solar_power"] == 4000

    _set_solar_states(hass, "held", "sensor.sl_held_pv", STATE_UNAVAILABLE)
    held = run_hub_calculation(hass, hub)
    assert held["solar_power"] == 4000
    assert held["household_power"] is not None


async def test_a_site_with_no_solar_sensor_is_unaffected(hass, mock_hub_entry, mock_charger_entry,
                                                         setup_domain_data):
    """No production sensor configured is not a fabrication.

    Such a site derives its production from the inverter output, or falls back
    to grid export plus the fleet's charging draw. Nothing there is invented,
    so the figure publishes exactly as it always did.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    result = run_hub_calculation(hass, mock_hub_entry)

    assert result["solar_power"] is not None
    assert result["household_power"] is not None


def _solar_inverter(hub_entry, slug, solar_entity):
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=4,
        title=f"Inverter {slug}",
        data={
            CONF_NAME: f"Inverter {slug}",
            CONF_ENTITY_ID: f"lj_inv_{slug}",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: hub_entry.entry_id,
        },
        options={CONF_SOLAR_PRODUCTION_ENTITY_ID: solar_entity},
    )


async def test_one_dead_inverter_keeps_its_sibling_publishing(hass):
    """Per-inverter honesty, fleet-total silence.

    Each inverter has a Solar Production sensor of its OWN, so a healthy
    member's real figure is a measurement worth keeping and only the dead
    member's device sensor reads unknown. The fleet total is a sum containing an
    invented term, which makes the whole sum fabricated - the same rule the
    grid phases follow, and here the true value is unknowable in BOTH
    directions (idle array or full output), which argues for silence rather
    than against it.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Fleet Hub",
        data={
            CONF_NAME: "Fleet Hub",
            CONF_ENTITY_ID: "fleet_hub",
            ENTRY_TYPE: ENTRY_TYPE_HUB,
        },
        options={
            CONF_PHASE_A_CURRENT_ENTITY_ID: "sensor.fl_phase_a",
            CONF_MAIN_BREAKER_RATING: 25,
            CONF_PHASE_VOLTAGE: 230,
        },
    )
    live = _solar_inverter(hub, "live", "sensor.fl_live_pv")
    dead = _solar_inverter(hub, "dead", "sensor.fl_dead_pv")
    live.add_to_hass(hass)
    dead.add_to_hass(hass)
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": []}},
        "loads": {},
        "load_allocations": {},
        "inverters": {},
    }
    hass.states.async_set(
        "sensor.fl_phase_a", "2.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.fl_live_pv", "3000",
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    hass.states.async_set(
        "sensor.fl_dead_pv", STATE_UNAVAILABLE,
        {"device_class": "power", "unit_of_measurement": "W"},
    )

    result = run_hub_calculation(hass, hub)

    assert result["inverters"][live.entry_id]["solar_w"] == 3000
    assert result["inverters"][dead.entry_id]["solar_w"] is None
    assert result["solar_power"] is None


async def test_current_solar_power_clears_when_the_sensor_dies_mid_run(hass):
    """The mid-run case the grid fix could not reach - and the sensor hold.

    A solar sensor that dies at noon is held for INPUT_STALE_TIMEOUT (honest,
    published), and after that the stale guard substitutes its 0 W fallback:
    a mid-run None, which the grid keys could never produce. A hub data sensor
    that HELD its last value there would freeze 5,000 W of production onto a
    dark array - a stale reading that looks live, which is exactly what the
    suppression exists to prevent. It clears to unknown instead, and stays
    available: the producer ran and reported honestly that it has nothing.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )
    from custom_components.dynamic_ocpp_evse.entities.hub import publish_hub_data

    hub = _solar_hub(hass, "midrun", "sensor.sl_midrun_pv")
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": []}},
        "loads": {},
        "load_allocations": {},
    }
    defn = next(
        d for d in HUB_SENSOR_DEFINITIONS if d.data_key == "solar_power"
    )
    sensor = LoadJugglerHubDataSensor(
        hass, hub, "Solar Hub", "solar_hub_midrun", defn
    )

    # Hours of healthy readings.
    _set_solar_states(hass, "midrun", "sensor.sl_midrun_pv", "5000")
    publish_hub_data(hass, hub.entry_id, run_hub_calculation(hass, hub))
    await sensor.async_update()
    assert sensor.native_value == 5000

    # The sensor dies. Within the timeout the held value still publishes.
    _set_solar_states(hass, "midrun", "sensor.sl_midrun_pv", STATE_UNAVAILABLE)
    publish_hub_data(hass, hub.entry_id, run_hub_calculation(hass, hub))
    await sensor.async_update()
    assert sensor.native_value == 5000

    # Past INPUT_STALE_TIMEOUT the guard gives up on the held value, and the
    # published figure goes with it.
    from custom_components.dynamic_ocpp_evse.registry import get_inverters_for_hub

    (inverter,) = get_inverters_for_hub(hass, hub.entry_id)
    hub_runtime = hass.data[DOMAIN]["hubs"][hub.entry_id]
    hub_runtime["_input_stale_since"][f"solar_{inverter.entry_id}"] = (
        time.monotonic() - INPUT_STALE_TIMEOUT - 5
    )
    published = publish_hub_data(hass, hub.entry_id, run_hub_calculation(hass, hub))
    assert published["solar_power"] is None
    await sensor.async_update()
    assert sensor.native_value is None
    assert sensor.available is True

    # And a returning sensor publishes again on its very first reading (the
    # value ramps because the stale guard cleared the EMA - the point here is
    # that a number is being reported at all).
    _set_solar_states(hass, "midrun", "sensor.sl_midrun_pv", "4500")
    publish_hub_data(hass, hub.entry_id, run_hub_calculation(hass, hub))
    await sensor.async_update()
    assert sensor.native_value is not None
    assert sensor.native_value > 0


# ── Unreadable load monitor: 0 A for the loop, nothing published ─────


def _set_charger_import(hass, state, attrs=None):
    """Whatever the charger's Current Import sensor is doing this cycle."""
    hass.states.async_set(
        "sensor.wallbox_1_current_import",
        state,
        {
            "device_class": "current",
            "unit_of_measurement": "A",
            **(attrs or {}),
        },
    )


async def test_a_charging_car_with_a_dead_monitor_publishes_no_managed_power(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """The defect: a charging car could publish 0 W of Current Managed Power.

    Its Current Import sensor is unreadable, so the load carries 0 A into the
    cycle. That 0 is deliberately conservative for the feedback loop - which
    subtracts managed draws from the grid CTs, and must never subtract more
    than it can see - so it stays. What must not happen is publishing it: a car
    pulling 7 kW reported as 0 W, in the sensor and in long-term statistics.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    _set_charger_import(hass, STATE_UNAVAILABLE)  # the car is still "Charging"

    result = run_hub_calculation(hass, mock_hub_entry)

    # --- The measurement side: nothing at all. ---
    assert result["total_evse_power"] is None
    assert result["load_draw"][mock_charger_entry.entry_id] is None
    # Every household form nets the managed draw out, so it carries the same
    # fabrication - the car's kilowatts would sit inside the household figure.
    assert result["household_power"] is None

    # --- The allocation side keeps publishing, exactly as before. ---
    assert result["load_targets"][mock_charger_entry.entry_id] > 0
    assert result["load_available"][mock_charger_entry.entry_id] > 0
    assert result[CONF_TOTAL_ALLOCATED_CURRENT] > 0
    # The grid measurement is the raw CT reading and is untouched by any of it.
    assert result["grid_power"] is not None

    # --- The feedback loop's view: still the conservative 0 A. ---
    # A genuine 0 A reading gives byte-identical grid headroom, which is what
    # "the internal zero stays" means - nothing was handed back to the pools.
    _set_charger_import(
        hass, "0.0", {"l1_current": 0.0, "l2_current": 0.0, "l3_current": 0.0}
    )
    measured_zero = run_hub_calculation(hass, mock_hub_entry)
    assert measured_zero["available_grid_power"] == result["available_grid_power"]
    # ...and a MEASURED 0 W publishes. Only the invented one is the bug.
    assert measured_zero["total_evse_power"] == 0
    assert measured_zero["household_power"] is not None


async def test_an_idle_charger_with_a_dead_monitor_still_publishes_zero(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """No car connected: 0 W is a fact, not a guess.

    An offline OCPP charger takes all of its sensors with it - status included
    - so this is the common case, and blanking Current Managed Power for every
    site with an idle charger would be a worse bug than the one being fixed.
    The engine books nothing for it and it reports itself inactive; both are
    things we know without a meter.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    _set_charger_import(hass, STATE_UNAVAILABLE)
    hass.states.async_set("sensor.wallbox_1_status_connector", "Available")

    result = run_hub_calculation(hass, mock_hub_entry)

    assert result["load_targets"][mock_charger_entry.entry_id] == 0
    assert result["total_evse_power"] == 0
    assert result["load_draw"][mock_charger_entry.entry_id] == 0
    assert result["household_power"] is not None


async def test_a_healthy_monitor_resumes_managed_power_publication(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """The silence lasts exactly as long as the monitor is unreadable."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    _set_charger_import(hass, STATE_UNAVAILABLE)
    assert run_hub_calculation(hass, mock_hub_entry)["total_evse_power"] is None

    _set_ha_states(hass, mock_hub_entry)  # 10 A on L1 again
    recovered = run_hub_calculation(hass, mock_hub_entry)
    assert recovered["total_evse_power"] == round(10.0 * 230, 0)
    assert recovered["load_draw"][mock_charger_entry.entry_id] == 10.0
    assert recovered["household_power"] is not None


async def test_one_dead_phase_sensor_fabricates_the_whole_draw(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Per-phase monitors: a partly-read draw is still a fabricated total.

    Two of three phase sensors read, the third is unreadable and silently
    contributes 0 A - which makes the sum look measured while it is short by
    whatever that phase is really pulling. There is no per-phase managed-power
    figure published to partial it out into, so the total goes.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    per_phase = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Per-phase Charger",
        data={
            CONF_ENTITY_ID: "pp_charger",
            CONF_NAME: "Per-phase Charger",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: "pp_charger",
            CONF_EVSE_CURRENT_IMPORT_L1_ENTITY_ID: "sensor.pp_l1",
            CONF_EVSE_CURRENT_IMPORT_L2_ENTITY_ID: "sensor.pp_l2",
            CONF_EVSE_CURRENT_IMPORT_L3_ENTITY_ID: "sensor.pp_l3",
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 1,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
        },
    )
    _set_ha_states(hass, mock_hub_entry)
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["loads"] = [per_phase.entry_id]
    hass.data[DOMAIN]["loads"] = {
        per_phase.entry_id: {
            "entry": per_phase,
            "hub_entry_id": mock_hub_entry.entry_id,
            "dynamic_control": True,
        }
    }
    hass.states.async_set("sensor.pp_charger_status_connector", "Charging")
    for entity, value in (
        ("sensor.pp_l1", "10.0"),
        ("sensor.pp_l2", "10.0"),
        ("sensor.pp_l3", STATE_UNAVAILABLE),
    ):
        hass.states.async_set(
            entity, value,
            {"device_class": "current", "unit_of_measurement": "A"},
        )

    result = run_hub_calculation(hass, mock_hub_entry, load_entries=[per_phase])

    assert result["total_evse_power"] is None
    assert result["load_draw"][per_phase.entry_id] is None
    # The engine still saw the two phases it could read - the internal draw is
    # untouched, so allocation and the feedback loop behave exactly as before.
    assert result["load_targets"][per_phase.entry_id] > 0

    # All three readable: the total publishes again.
    hass.states.async_set(
        "sensor.pp_l3", "10.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    healthy = run_hub_calculation(hass, mock_hub_entry, load_entries=[per_phase])
    assert healthy["total_evse_power"] == round(30.0 * 230, 0)


async def test_current_managed_power_sensor_reads_unknown_mid_charge(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Entity tier, and the mid-run hold: a monitor can die at any moment.

    Unlike the grid failsafe, this None is reachable mid-run - the car is
    charging and its meter simply stops answering. A sensor that HELD its last
    value would keep graphing 2.3 kW of managed power against a car whose draw
    is unknown, so the hub data sensors clear instead (entities/hub.py).
    """
    from custom_components.dynamic_ocpp_evse.entities.hub import publish_hub_data
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    defn = next(
        d for d in HUB_SENSOR_DEFINITIONS if d.data_key == "total_evse_power"
    )
    sensor = LoadJugglerHubDataSensor(
        hass, mock_hub_entry, "Test Hub", "test_hub", defn
    )

    publish_hub_data(hass, mock_hub_entry.entry_id, run_hub_calculation(hass, mock_hub_entry))
    await sensor.async_update()
    assert sensor.native_value == round(10.0 * 230, 0)

    _set_charger_import(hass, STATE_UNAVAILABLE)
    published = publish_hub_data(
        hass, mock_hub_entry.entry_id, run_hub_calculation(hass, mock_hub_entry)
    )
    assert published["total_evse_power"] is None
    await sensor.async_update()
    assert sensor.native_value is None
    assert sensor.available is True

    _set_ha_states(hass, mock_hub_entry)
    publish_hub_data(hass, mock_hub_entry.entry_id, run_hub_calculation(hass, mock_hub_entry))
    await sensor.async_update()
    assert sensor.native_value == round(10.0 * 230, 0)


# ── Result dict completeness test ────────────────────────────────────


async def test_result_dict_all_keys_populated(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Verify every key in the result dict is populated (not None) when
    HA entities are fully configured.

    This test acts as a safety net: if a new hub sensor key is added to
    sensor.py but not to the result dict in dynamic_ocpp_evse.py, this
    test will catch the mismatch.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)

    result = run_hub_calculation(hass, mock_hub_entry)

    # Every key that hub_data storage (sensor.py) reads must be present
    # in the result dict AND must not be None when entities are configured.
    expected_keys = {
        CONF_TOTAL_ALLOCATED_CURRENT,
        CONF_PHASES,
        "battery_soc",
        "battery_soc_min",
        "battery_soc_target",
        "battery_power",
        "available_battery_power",
        "available_current_a",
        "available_current_b",
        "available_current_c",
        "available_grid_current",
        "available_solar_current",
        "available_battery_current",
        "available_inverter_current",
        "total_site_available_power",
        "grid_power",
        "available_grid_power",
        "total_evse_power",
        "solar_power",
        "available_solar_power",
        "load_targets",
        "load_names",
        "distribution_mode",
    }

    missing = expected_keys - set(result.keys())
    assert not missing, f"Result dict missing keys: {missing}"

    none_keys = {k for k in expected_keys if result.get(k) is None}
    assert not none_keys, (
        f"These result dict keys are None when all HA entities are configured: {none_keys}"
    )


async def test_result_dict_values_are_reasonable(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Verify result dict values match expectations for the test scenario.

    Test scenario: 3-phase, 25A breaker, importing ~5A/phase, battery at 80%
    SOC discharging 500W, charger drawing 10A on L1.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)

    result = run_hub_calculation(hass, mock_hub_entry)

    # --- Grid / phase values ---
    assert result[CONF_PHASES] == 3
    # Per-phase remaining current = grid + inverter share; the three phases
    # sum to Site Remaining Power / voltage.
    per_phase_sum = (
        result["available_current_a"]
        + result["available_current_b"]
        + result["available_current_c"]
    )
    assert per_phase_sum == pytest.approx(
        result["total_site_available_power"] / 230, abs=1.0
    )
    # Total site available = grid import headroom + inverter-sourced power
    # (solar available + battery discharge available). Verified against the
    # individual components rather than a magic number.
    assert result["total_site_available_power"] == pytest.approx(
        result["available_grid_power"]
        + result["available_solar_power"]
        + result["available_battery_power"],
        abs=1.0,
    )
    # Net consumption: (5.0 + 4.5 + 3.8) * 230 ≈ 3059W
    assert 3000 < result["grid_power"] < 3200
    # Grid headroom: breaker ≈ 14191W,
    # capped by max_import (17050W) - post-feedback consumption
    # post-feedback: (0+4.5+3.8)*230 = 1909W → 17050-1909 = 15141W (no cap)
    assert result["available_grid_power"] > 14000
    # --- Battery ---
    assert result["battery_soc"] == 80.0
    assert result["battery_power"] == -500.0  # charging at 500W
    assert result["battery_soc_min"] is not None
    assert result["battery_soc_target"] == 90.0
    # SOC 80% >= min 20% and battery_max_discharge = 5000 → available
    assert result["available_battery_power"] == 5000

    # --- EVSE ---
    # Charger drawing 10A on L1 → 10 * 230 = 2300W
    assert result["total_evse_power"] == 2300

    # --- Grid sensor health ---
    assert result["grid_stale"] is False

    # --- Charger targets ---
    assert result["distribution_mode"] == "Priority"
    assert mock_charger_entry.entry_id in result["load_targets"]
    assert result[CONF_TOTAL_ALLOCATED_CURRENT] > 0


async def test_allow_grid_charging_off_reduces_available(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """When allow_grid_charging switch is OFF, the grid contribution is removed
    so the charger target should be lower than when ON (inverter-only power)."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    # First: run with grid charging ON
    _set_ha_states(hass, mock_hub_entry)
    result_on = run_hub_calculation(hass, mock_hub_entry)
    target_on = result_on["load_targets"].get(mock_charger_entry.entry_id, 0)

    # Then: run with grid charging OFF
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["allow_grid_charging"] = False
    result_off = run_hub_calculation(hass, mock_hub_entry)
    target_off = result_off["load_targets"].get(mock_charger_entry.entry_id, 0)

    # Grid charging OFF should yield less power than ON
    assert target_off < target_on, (
        f"allow_grid_charging=off ({target_off:.1f}A) should give less than "
        f"allow_grid_charging=on ({target_on:.1f}A)"
    )


async def test_power_buffer_reduces_grid_available(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Power buffer is subtracted from max_grid_import_power, reducing
    the grid available power and thus the charger target.

    Test scenario: 3-phase, importing ~5A/phase (~3060W total consumption).
    grid_power_limit = 6000W → available for EVs = (6000-3060)/230 ≈ 12.8A total → 4.3A/phase.
    With 2000W buffer → effective = 4000W → (4000-3060)/230 ≈ 4.1A total → below min_current → 0A.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    # Set a low grid power limit so it becomes the binding constraint
    hass.states.async_set("sensor.grid_power_limit", "6000")

    # Run with power buffer = 0
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["power_buffer"] = 0
    result_no_buf = run_hub_calculation(hass, mock_hub_entry)
    target_no_buf = result_no_buf["load_targets"].get(mock_charger_entry.entry_id, 0)

    # Run with 2000W buffer → effective grid limit drops significantly
    hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["power_buffer"] = 2000
    result_buf = run_hub_calculation(hass, mock_hub_entry)
    target_buf = result_buf["load_targets"].get(mock_charger_entry.entry_id, 0)

    # With the buffer reducing effective grid import, charger gets less power
    assert target_buf < target_no_buf, (
        f"power_buffer=2000W ({target_buf:.1f}A) should give less than "
        f"power_buffer=0 ({target_no_buf:.1f}A)"
    )


# ── Rate limiting tests ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("prev_a", "target_a", "mode", "rate"),
    [(6.0, 16.0, "Standard", RAMP_UP_RATE),
     (16.0, 6.0, "Solar Priority", RAMP_DOWN_RATE)],
    ids=["up", "down"],
)
async def test_rate_limit_ramp_capped(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
    prev_a,
    target_a,
    mode,
    rate,
):
    """A change of permit is capped by the smoothing pipeline (EMA + dead band
    + rate limit), up and down.

    Up: previous output 6 A, the engine wants 16 A (Standard, the maximum).
    Down: previous output 16 A, the engine wants 6 A (Solar Priority with the
    battery below its target: the minimum). The EMA pulls toward the target,
    the dead band passes, and the step is the LARGER of the fixed floor
    (RAMP_UP_RATE / RAMP_DOWN_RATE x the 2 s default cycle) and a fraction of
    the RAW error (10 A x 0.30, the approach RAMP_TAU_S gives at 2 s = 3.0 A).

    The bound moved when the constant slew gained that proportional term: a
    fixed 0.2A per cycle could not track a moving surplus, leaving 719 W
    unabsorbed on average (rig, 2026-09-08). What is under test is unchanged -
    the pipeline still caps the change far below what the engine asked for.
    """
    from custom_components.dynamic_ocpp_evse.const import (
        DEFAULT_SITE_UPDATE_FREQUENCY,
        RAMP_TAU_S,
        ema_alpha_for,
    )

    # Simulate the previous cycle's output.
    charger_sensor._ema_current = prev_a
    charger_sensor._rate_limited_current = prev_a
    charger_sensor._prev_operating_mode = mode
    charger_sensor._prev_distribution_mode = "Priority"
    if mode == "Solar Priority":
        # Battery SOC below target - the engine gives min_current (6A).
        hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = mode
        hass.states.async_set("sensor.battery_soc", "50")
        hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["battery_soc_target"] = 90

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    ocpp_calls = [
        c for c in mock_call.call_args_list
        if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]
    assert len(ocpp_calls) == 1
    profile = ocpp_calls[0][0][2]["custom_profile"]
    limit = profile["chargingSchedule"]["chargingSchedulePeriod"][0]["limit"]

    freq = DEFAULT_SITE_UPDATE_FREQUENCY
    # Of the RAW error, not of the distance to the smoothed target: the filter
    # holds that inside the floor, so taking the fraction of it meant the
    # floor always won and this stage never acted.
    step = max(rate * freq, abs(target_a - prev_a) * ema_alpha_for(freq, RAMP_TAU_S))
    assert abs(limit - prev_a) <= step + 0.05, (
        f"Rate-limited ramp from {prev_a}A should move <= {step}A, got {limit}A"
    )
    assert min(prev_a, target_a) < limit < max(prev_a, target_a), (
        f"Limit should have moved from {prev_a}A toward {target_a}A and still "
        f"be capped, got {limit}A"
    )


async def test_rate_limit_not_applied_on_resume_from_pause(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that smoothing is NOT applied when resuming from pause (0 → N).

    When _rate_limited_current is 0 (pause), the charger should jump directly
    to the calculated value without any smoothing or rate limiting.
    """
    # Simulate coming out of pause - both EMA and rate_limited are 0
    charger_sensor._ema_current = 0.0
    charger_sensor._rate_limited_current = 0.0

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    ocpp_calls = [
        c for c in mock_call.call_args_list
        if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]
    assert len(ocpp_calls) == 1
    profile = ocpp_calls[0][0][2]["custom_profile"]
    limit = profile["chargingSchedule"]["chargingSchedulePeriod"][0]["limit"]

    # Should jump directly to full allocation (16A max), not be smoothed
    assert limit > 1.5, (
        f"Resume from pause should NOT rate-limit, got {limit}A (would be tiny if limited)"
    )


# ── Auto-reset detection tests ───────────────────────────────────────


async def test_auto_reset_mismatch_counter_increments(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that mismatch counter increments when current_offered differs."""
    # Simulate: last cycle we sent 16A
    charger_sensor._last_commanded_limit = 16.0

    # But charger is offering 0A (stuck / ignoring us)
    hass.states.async_set(
        "sensor.wallbox_1_current_offered", "0.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    assert charger_sensor._mismatch_count >= 1, (
        f"Mismatch count should be >= 1, got {sensor._mismatch_count}"
    )


async def test_auto_reset_counter_resets_on_compliance(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that mismatch counter resets when charger becomes compliant."""
    charger_sensor._mismatch_count = 3  # Simulate prior mismatches
    charger_sensor._last_commanded_limit = 16.0

    # Charger is offering 16A - matches what we sent
    hass.states.async_set(
        "sensor.wallbox_1_current_offered", "16.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    assert charger_sensor._mismatch_count == 0, (
        f"Mismatch count should reset to 0 when compliant, got {sensor._mismatch_count}"
    )


async def test_auto_reset_triggers_after_threshold(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Auto-reset fires once the mismatch has lasted AUTO_RESET_MISMATCH_SECONDS.

    The decision is the clock, not the count: the count is back-dated to what
    four prior checks would have left, but it is the timestamp that lets the
    next check fire. Same back-dating as the SuspendedEV and stale-input tests.
    """
    from custom_components.dynamic_ocpp_evse.const import AUTO_RESET_MISMATCH_SECONDS

    # A disagreement that started AUTO_RESET_MISMATCH_SECONDS ago.
    charger_sensor._mismatch_count = 4
    charger_sensor._mismatch_since = time.monotonic() - AUTO_RESET_MISMATCH_SECONDS - 1
    charger_sensor._last_commanded_limit = 16.0

    # Charger offering 0A - big mismatch
    hass.states.async_set(
        "sensor.wallbox_1_current_offered", "0.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Check that reset_ocpp_evse was called
    reset_calls = [
        c for c in mock_call.call_args_list
        if len(c[0]) >= 2 and c[0][0] == DOMAIN and c[0][1] == "reset_ocpp_evse"
    ]
    assert len(reset_calls) == 1, (
        f"Auto-reset should have been triggered, got {len(reset_calls)} calls"
    )
    assert charger_sensor._last_auto_reset_at is not None


async def test_auto_reset_cooldown_prevents_retrigger(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that cooldown prevents immediate re-triggering after reset."""
    from custom_components.dynamic_ocpp_evse.const import AUTO_RESET_MISMATCH_SECONDS

    # Simulate: just reset recently
    charger_sensor._last_auto_reset_at = datetime.now()
    charger_sensor._last_commanded_limit = 16.0
    # A disagreement old enough to fire - the cooldown must still hold it.
    charger_sensor._mismatch_count = 10
    charger_sensor._mismatch_since = time.monotonic() - AUTO_RESET_MISMATCH_SECONDS * 3

    # Charger still offering 0A
    hass.states.async_set(
        "sensor.wallbox_1_current_offered", "0.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Should NOT trigger reset during cooldown
    reset_calls = [
        c for c in mock_call.call_args_list
        if len(c[0]) >= 2 and c[0][0] == DOMAIN and c[0][1] == "reset_ocpp_evse"
    ]
    assert len(reset_calls) == 0, (
        f"Should NOT reset during cooldown, got {len(reset_calls)} reset calls"
    )


async def test_feedback_loop_subtracts_charger_draw_from_consumption(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Test that charger draw is subtracted from grid consumption before engine runs.

    Grid CTs measure total site current INCLUDING charger draws. Without the
    feedback loop fix, the engine double-counts charger power. With the fix,
    the charger's 10A L1 draw is subtracted from phase_a consumption (5A),
    resulting in adjusted consumption of 0A on phase A.

    This means the engine sees more available headroom on phase A than the
    raw sensor reading would suggest.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)

    result = run_hub_calculation(hass, mock_hub_entry)

    # The charger draws 10A on L1 (from entity attributes).
    # Phase A grid reading is 5.0A import.
    # After subtracting: adjusted consumption = max(0, 5.0 - 10.0) = 0.0A
    # The engine should see 25A available on phase A (full breaker rating).
    # Charger target should still be 16A (max) since there's plenty of headroom.
    load_targets = result.get("load_targets", {})
    target = load_targets.get(mock_charger_entry.entry_id, 0)
    assert target == 16.0, (
        f"With feedback loop fix, charger should get full 16A (max), got {target}A"
    )

    # The per-phase remaining current display (grid + inverter share) sums to
    # Site Remaining Power / voltage.
    per_phase_sum = (
        result["available_current_a"]
        + result["available_current_b"]
        + result["available_current_c"]
    )
    assert per_phase_sum == pytest.approx(
        result["total_site_available_power"] / 230, abs=1.0
    )


async def test_feedback_loop_with_constrained_breaker(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Test feedback loop fix with heavy charger draw on a normal breaker.

    Grid reads ~5A/phase import, but charger is drawing 4A/phase. Without fix,
    the engine sees 5A consumption; with fix it sees max(0, 5-4)=1A, giving
    more headroom: 25-1=24A on phase A vs 25-5=20A without fix.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    # Charger drawing 4A on all 3 phases (instead of default 10/0/0)
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "4.0",
        {
            "l1_current": 4.0,
            "l2_current": 4.0,
            "l3_current": 4.0,
            "device_class": "current",
            "unit_of_measurement": "A",
        },
    )

    result = run_hub_calculation(hass, mock_hub_entry)

    # Phase A: consumption=5.0A, charger_l1=4.0A → adjusted=1.0A → headroom=24.0A
    # Phase B: consumption=4.5A, charger_l2=4.0A → adjusted=0.5A → headroom=24.5A
    # Phase C: consumption=3.8A, charger_l3=4.0A → adjusted=0.0A → headroom=25.0A
    # 3-phase charger gets min(24, 24.5, 25) = 16A (capped at max_current)
    load_targets = result.get("load_targets", {})
    target = load_targets.get(mock_charger_entry.entry_id, 0)
    assert target == 16.0, (
        f"With feedback loop fix, charger should get 16A (max), got {target}A"
    )

    # Per-phase remaining current display (grid + inverter share) sums to
    # Site Remaining Power / voltage.
    per_phase_sum = (
        result["available_current_a"]
        + result["available_current_b"]
        + result["available_current_c"]
    )
    assert per_phase_sum == pytest.approx(
        result["total_site_available_power"] / 230, abs=1.0
    )


@pytest.mark.parametrize(
    "distribution_too", [False, True], ids=["operating-mode", "distribution-mode"]
)
async def test_charge_pause_cancelled_on_mode_change(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
    distribution_too,
):
    """An active charge pause is cancelled when the user changes a mode.

    Start in Solar Only mode (no surplus → pause starts), then switch the
    load to Standard - and, ``distribution_too``, the hub's distribution mode
    to Shared. The pause is cancelled on the change, and Standard mode
    provides enough current to prevent a new pause from starting.
    """
    load_rt = hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]
    hub_rt = hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]
    # Start in Solar Only mode - no export surplus → charger gets 0A → pause starts
    load_rt["operating_mode"] = "Solar Only"

    # Seeded: these tests are about a load that HAD a permit and lost it.
    # Without it they would be exercising the cold start, which no longer
    # arms the pause (test_a_cold_start_does_not_arm_the_charge_pause).
    charger_sensor._had_runnable_permit = True
    # ...and the shortage was there on the cycle before too: a pause takes
    # two site cycles of it in a row, and these tests drive one decision.
    charger_sensor._short_last_cycle = True

    # First update: Solar Only mode, no surplus → pause starts
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is not None, "Pause should have started in Solar Only mode"
    assert charger_sensor._prev_operating_mode == "Solar Only"
    assert charger_sensor._prev_distribution_mode == "Priority"

    load_rt["operating_mode"] = "Standard"
    if distribution_too:
        hub_rt["distribution_mode"] = "Shared"

    load_rt["phase_switch_since"] = 1e12   # a phase change "just now"

    # Second update: mode changed → pause cancelled, Standard gives current
    # → no new pause
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is None, (
        "Pause should be cancelled when the operating or distribution mode changes"
    )
    # ... and so is the minimum time between phase changes
    assert "phase_switch_since" not in load_rt
    assert charger_sensor._prev_operating_mode == "Standard"
    assert charger_sensor._prev_distribution_mode == (
        "Shared" if distribution_too else "Priority"
    )


@pytest.mark.parametrize("how", ["reset", "back_from_fault"])
async def test_a_reset_or_a_charger_back_from_faulted_ends_the_charge_pause(
    hass, mock_hub_entry, mock_charger_entry, charger_sensor, mock_call, how,
):
    """Reset OCPP ends a charge pause, and so does the charger coming back from
    Faulted: the third site's go-e, reset out of a fault while Load Juggler still
    had it paused, came back on its own default, and the pause's 0 A was sent
    again and stopped it 20 s later (2026-11-05). The shortage still decides
    afresh: here it is on this cycle only, so nothing re-arms."""
    from custom_components.dynamic_ocpp_evse.const import EVSE_RT_CLEAR_PAUSE

    load_rt = hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]
    load_rt["operating_mode"] = "Solar Only"
    charger_sensor._had_runnable_permit = True
    charger_sensor._short_last_cycle = True
    status = charger_sensor._connector_status_entity
    if how == "back_from_fault":
        hass.states.async_set(status, "Faulted")
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is not None

    if how == "reset":
        load_rt[EVSE_RT_CLEAR_PAUSE] = True
    else:
        hass.states.async_set(status, "Charging")
    charger_sensor._short_last_cycle = False
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)
    assert charger_sensor._pause_started_at is None
    assert EVSE_RT_CLEAR_PAUSE not in load_rt


async def test_charge_pause_remaining_seconds_attribute(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """Test that pause_remaining_seconds attribute is populated during active pause."""
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Only"

    # Seeded: these tests are about a load that HAD a permit and lost it.
    # Without it they would be exercising the cold start, which no longer
    # arms the pause (test_a_cold_start_does_not_arm_the_charge_pause).
    charger_sensor._had_runnable_permit = True
    # ...and the shortage was there on the cycle before too: a pause takes
    # two site cycles of it in a row, and these tests drive one decision.
    charger_sensor._short_last_cycle = True

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Pause should be active with remaining seconds
    attrs = charger_sensor.extra_state_attributes
    assert attrs["pause_active"] is True
    assert attrs["pause_remaining_seconds"] is not None
    assert attrs["pause_remaining_seconds"] > 0
    assert attrs["pause_remaining_seconds"] <= 180  # Default pause duration (3 min = 180s)


async def test_auto_reset_skips_when_car_not_plugged_in(
    hass,
    mock_hub_entry,
    charger_sensor,
    mock_call,
):
    """Test that auto-reset check is skipped when connector is Available."""
    # Car not plugged in
    hass.states.async_set("sensor.wallbox_1_status_connector", "Available")

    charger_sensor._mismatch_count = 10  # Would normally trigger
    charger_sensor._last_commanded_limit = 16.0

    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    # Counter should be reset (car not plugged in)
    assert charger_sensor._mismatch_count == 0, (
        "Mismatch count should reset when car not plugged in"
    )

    # No reset should have been triggered
    reset_calls = [
        c for c in mock_call.call_args_list
        if len(c[0]) >= 2 and c[0][0] == DOMAIN and c[0][1] == "reset_ocpp_evse"
    ]
    assert len(reset_calls) == 0


async def test_eco_mode_night_with_feedback_loop(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """Test Eco mode at night gives min_current, not inflated solar surplus.

    Reproduces the real-world bug where Eco mode targeted 11.2A at night instead
    of the expected 6A (min_current). Root cause: solar_production_total was
    derived from ORIGINAL consumption (before charger subtraction), but the
    engine's solar surplus calculation used ADJUSTED consumption. This created
    a fake surplus equal to the charger's own draw.

    With the fix, solar_production_total is recalculated after the feedback loop
    adjustment, so the surplus is correctly near zero at night.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    # Night scenario: high consumption (includes charger draws), no export
    # Grid reads ~15A/phase import (consumption ~15A, export 0A)
    hass.states.async_set(
        "sensor.inverter_phase_a", "14.64",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.inverter_phase_b", "13.26",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.inverter_phase_c", "18.43",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    # Charger drawing ~10A on all 3 phases
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "9.8",
        {
            "l1_current": 9.8,
            "l2_current": 9.8,
            "l3_current": 9.8,
            "device_class": "current",
            "unit_of_measurement": "A",
        },
    )
    # No battery (night, typical for non-battery setups)
    hass.states.async_set("sensor.battery_soc", "unknown")
    hass.states.async_set("sensor.battery_power", "unknown")
    # Solar Priority mode (was "Eco")
    hass.data[DOMAIN]["loads"][mock_charger_entry.entry_id]["operating_mode"] = "Solar Priority"

    result = run_hub_calculation(hass, mock_hub_entry)

    load_targets = result.get("load_targets", {})
    target = load_targets.get(mock_charger_entry.entry_id, 0)

    # Eco mode at night: no solar, so target should be min_current (6A)
    # NOT 11.2A (the bug value from fake solar surplus)
    assert target == 6.0, (
        f"Eco mode at night should give min_current (6A), got {target}A. "
        f"If >6A, solar_production_total was likely not recalculated after "
        f"feedback loop adjustment."
    )


async def test_dual_frequency_throttles_ocpp_commands(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """Test that site info refreshes on every cycle but OCPP commands are throttled.

    The hub site cycle runs at the fast site_update_frequency (default 2s),
    but OCPP set_charge_rate commands are only sent when the charger's
    update_frequency (default 15s) has elapsed.
    """
    # First update: _last_command_time is 0, so command should fire
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    ocpp_calls = [
        c for c in mock_call.call_args_list
        if len(c[0]) >= 2 and c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]
    assert len(ocpp_calls) == 1, (
        f"First update should send OCPP command, got {len(ocpp_calls)} calls"
    )

    # Verify hub_data was populated (site info refreshed)
    hub_entry_id = mock_charger_entry.data.get("hub_entry_id")
    hub_data = hass.data.get(DOMAIN, {}).get("hub_data", {}).get(hub_entry_id, {})
    assert hub_data, "Hub data should be populated after first update"

    # Reset mock to count only new calls
    mock_call.reset_mock()

    # Second update immediately after: should be throttled (no OCPP command)
    # _last_command_time was just set, and update_frequency is 15s
    await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    ocpp_calls_2 = [
        c for c in mock_call.call_args_list
        if len(c[0]) >= 2 and c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]
    assert len(ocpp_calls_2) == 0, (
        f"Second immediate update should be throttled, got {len(ocpp_calls_2)} OCPP calls"
    )

    # Verify hub_data was STILL refreshed (site info updates every cycle)
    hub_data_2 = hass.data.get(DOMAIN, {}).get("hub_data", {}).get(hub_entry_id, {})
    assert hub_data_2, "Hub data should still be populated on throttled cycle"


# ── Watts-profile compliance: phase-count regression (ISSUES.md #9) ─────


def _watts_power_offered_charger(hub_entry):
    """A Watts-unit charger that reports compliance via a power_offered entity.

    charger_id is "wallbox_1" so the derived connector-status entity matches
    the one _set_ha_states drives to "Charging". No current_offered entity is
    configured, forcing check_profile_compliance down the power_offered (W→A)
    decode path.
    """
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Watts Power-Offered Charger",
        data={
            CONF_ENTITY_ID: "wallbox_1",
            CONF_NAME: "Wallbox",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: "wallbox_1",
            CONF_OCPP_DEVICE_ID: "wallbox_1",
            CONF_EVSE_CURRENT_IMPORT_ENTITY_ID: "sensor.wallbox_1_current_import",
            CONF_EVSE_POWER_OFFERED_ENTITY_ID: "sensor.wallbox_1_power_offered",
            CONF_HUB_ENTRY_ID: hub_entry.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 1,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
            CONF_CHARGE_RATE_UNIT: "W",
            CONF_PROFILE_VALIDITY_MODE: "relative",
            CONF_UPDATE_FREQUENCY: 15,
            CONF_OCPP_PROFILE_TIMEOUT: 120,
            CONF_CHARGE_PAUSE_DURATION: 3,
            CONF_STACK_LEVEL: 3,
        },
    )


@pytest.mark.parametrize(
    ("offered_w", "mismatches"),
    [(11040, 0), (3680, 1)],
    ids=["uses_wired_legs", "detects_real_mismatch"],
)
async def test_compliance_watts_decode(
    hass,
    mock_hub_entry,
    setup_domain_data,
    offered_w,
    mismatches,
):
    """A 1-phase car on a 3-phase power-only EVSE: the W limit is A x V x the
    charger's wired legs (control/ocpp.profile_phases), whatever the car draws
    on - Sean's Huawei divides a W limit by three (2026-12-08). 16 A is 11040 W
    and the decode must invert with the same factor; 3680 W (16 A on one phase,
    the old encoding) is a third of it and must read as a mismatch - the
    positive control that the W decode path runs at all.
    """
    from custom_components.dynamic_ocpp_evse.control.compliance import (
        check_profile_compliance,
    )

    _set_ha_states(hass, mock_hub_entry)

    charger = _watts_power_offered_charger(mock_hub_entry)
    sensor = LoadJugglerDeviceSensor(
        hass, charger, mock_hub_entry, "Wallbox", "wallbox_1"
    )
    # 3-phase EVSE hardware, 1-phase car connected.
    sensor._phases = 3
    sensor._car_active_phases = 1
    sensor._last_commanded_limit = 16.0
    sensor._mismatch_count = 0

    hass.states.async_set(
        "sensor.wallbox_1_power_offered", str(offered_w),
        {"device_class": "power", "unit_of_measurement": "W"},
    )

    await check_profile_compliance(sensor, 16.0, True)

    assert min(sensor._mismatch_count, 1) == mismatches, (
        f"16A commanded on a 1-phase car, {offered_w}W offered: expected "
        f"{'a' if mismatches else 'no'} mismatch, got "
        f"mismatch_count={sensor._mismatch_count} (the decode should use "
        "the charger's wired legs, not the car's phases)"
    )


# ── Battery charge advice: the destination is the Normal SOC ceiling source ──
#
# Where the battery is heading is the per-inverter "normal SOC ceiling source"
# entity (on real sites Load Insights' Max SOC); a site that configures none
# heads for 100. Below the destination the battery charges at full rate; at or
# above it the advice is memoryless direct feedback on the meter and the pack.


def _destination_hub(slug, extra_options=None):
    """A hub with the grid CT and a 5 kW export limit. The battery and its
    ceiling source belong to the inverter entry (``_destination_inverter``)."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=4,
        title=f"Destination Hub {slug}",
        data={
            CONF_NAME: f"Destination Hub {slug}",
            CONF_ENTITY_ID: f"destination_hub_{slug}",
            ENTRY_TYPE: ENTRY_TYPE_HUB,
        },
        options={
            CONF_PHASE_A_CURRENT_ENTITY_ID: "sensor.dst_phase_a",
            CONF_MAIN_BREAKER_RATING: 25,
            CONF_PHASE_VOLTAGE: 230,
            CONF_GRID_EXPORT_LIMIT: 5000,
            **(extra_options or {}),
        },
    )


def _destination_inverter(hass, hub, slug, normal_entity=None, solar_entity=None):
    """That hub's inverter: a 20 kWh battery with a 5 kW charge cap and,
    optionally, a ceiling source."""
    options = {
        CONF_BATTERY_SOC_ENTITY_ID: "sensor.dst_battery_soc",
        CONF_BATTERY_POWER_ENTITY_ID: "sensor.dst_battery_power",
        CONF_BATTERY_MAX_CHARGE_POWER: 5000,
        CONF_BATTERY_MAX_DISCHARGE_POWER: 5000,
        CONF_BATTERY_CAPACITY_KWH: 20,
    }
    if normal_entity:
        options[CONF_SOC_LIMIT_NORMAL_ENTITY_ID] = normal_entity
    if solar_entity:
        options[CONF_SOLAR_PRODUCTION_ENTITY_ID] = solar_entity
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=4,
        title=f"Destination Inverter {slug}",
        data={
            CONF_NAME: f"Destination Inverter {slug}",
            CONF_ENTITY_ID: f"destination_inverter_{slug}",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: hub.entry_id,
        },
        options=options,
    )


def _set_destination_states(hass, soc, normal="95"):
    hass.states.async_set(
        "sensor.dst_phase_a", "2.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.dst_battery_soc", str(soc),
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set(
        "sensor.dst_battery_power", "-500",
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    hass.states.async_set(
        "number.dst_normal", normal, {"unit_of_measurement": "%"}
    )


def _set_plant(hass, soc, export_w, battery_w, normal="95"):
    """The plant the advice reads: ``export_w`` leaving the meter (a negative
    CT reading) and ``battery_w`` going into the pack (a negative power)."""
    _set_destination_states(hass, soc=soc, normal=normal)
    hass.states.async_set(
        "sensor.dst_phase_a", str(-export_w / 230.0),
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.dst_battery_power", str(-battery_w),
        {"device_class": "power", "unit_of_measurement": "W"},
    )


def _dst_runtime(hass, *hubs, loads=None):
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": []} for hub in hubs},
        "loads": loads or {},
        "load_allocations": {},
        "inverters": {},
    }


async def test_forecast_charge_limit_steers_to_a_setpoint_a_margin_under_the_limit(hass):
    """The engaged advice steers export to (export limit - trigger margin).

    On an inverter that hard-enforces the export limit, a controller whose
    setpoint IS the limit can never see an error, so its permit freezes while
    real kilowatts are curtailed. A margin under the limit, the pinned error is
    exactly that margin and the permit creeps out.

    Two hubs identical but for the trigger margin - 0 W and 800 W - with the
    meter pinned at the 5 kW limit and the pack taking 500 W: the advice must
    differ by EXACTLY the margin.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    at_limit = _destination_hub("atlimit", {CONF_EXCESS_TRIGGER_MARGIN: 0})
    shifted = _destination_hub("shifted", {CONF_EXCESS_TRIGGER_MARGIN: 800})
    for hub in (at_limit, shifted):
        _destination_inverter(hass, hub, hub.title, "number.dst_normal").add_to_hass(hass)
    _dst_runtime(hass, at_limit, shifted)
    # SOC 96 sits above the 95 % destination: the cap is engaged.
    _set_plant(hass, soc=96, export_w=5000.0, battery_w=500.0)

    at_limit_result = run_hub_calculation(hass, at_limit)
    shifted_result = run_hub_calculation(hass, shifted)

    #   500 + (5000 - (5000 - 0))   =  500 W - the degenerate case, frozen
    #   500 + (5000 - (5000 - 800)) = 1300 W - one margin of escape per cycle
    assert at_limit_result["forecast_charge_limit_w"] == 500
    assert shifted_result["forecast_charge_limit_w"] == 1300


async def test_the_export_setpoint_never_goes_below_zero(hass):
    """Edge: a trigger margin larger than the export limit clamps at 0 W.

    The setpoint is ``max(export limit - margin, 0)`` - watts at the meter - so
    a tiny export limit cannot push it negative and inflate the advice.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _destination_hub(
        "clamped", {CONF_GRID_EXPORT_LIMIT: 400, CONF_EXCESS_TRIGGER_MARGIN: 500}
    )
    _destination_inverter(hass, hub, "clamped", "number.dst_normal").add_to_hass(hass)
    _dst_runtime(hass, hub)
    _set_plant(hass, soc=96, export_w=400.0, battery_w=500.0)

    result = run_hub_calculation(hass, hub)

    # Setpoint clamped to 0: 500 + (400 - 0) = 900 W. Unclamped the setpoint
    # would be -100 W and the advice 1000 W.
    assert result["forecast_charge_limit_w"] == 900


async def test_forecast_charge_limit_latch_round_trips_through_hub_runtime(hass):
    """The destination crossing is latched in hub_runtime, so an integer SOC
    tick at the destination cannot flap the published limit: engage at the
    destination, release only below it by FORECAST_SOC_HYSTERESIS (2)."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _destination_hub("latch")
    inverter = _destination_inverter(hass, hub, "latch", "number.dst_normal")
    inverter.add_to_hass(hass)
    _dst_runtime(hass, hub)
    runtime = hass.data[DOMAIN]["hubs"][hub.entry_id]

    def at_soc(soc):
        # Importing 2 A, so with the destination reached there is nothing to
        # charge with: the engaged value is the floor.
        _set_destination_states(hass, soc=soc, normal="90")
        result = run_hub_calculation(hass, hub)
        own = result["inverters"][inverter.entry_id]
        return result["forecast_charge_limit_w"], own["forecast_charge_limiting"]

    # Below the destination: released, full rate, no latch.
    assert at_soc(80) == (5000, False)
    assert runtime["_forecast_soc_yielding"] is False

    # At the destination the cap engages.
    assert at_soc(90) == (0, True)
    assert runtime["_forecast_soc_yielding"] is True

    # One integer tick down: inside the band, the latch holds.
    for soc in (89, 90, 89, 88):
        assert at_soc(soc) == (0, True), f"released at SOC {soc}"

    # A full band below the destination - the latch lets go.
    assert at_soc(87) == (5000, False)
    assert runtime["_forecast_soc_yielding"] is False


async def test_the_destination_is_the_ceiling_source_not_a_flat_100(hass):
    """Same SOC, same plant: a hub whose ceiling source reads 90 holds the pack
    at 93, a hub with no ceiling source heads for 100 and charges at full rate."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    with_dest = _destination_hub("with")
    without = _destination_hub("without")
    inv_with = _destination_inverter(hass, with_dest, "with", "number.dst_normal")
    inv_without = _destination_inverter(hass, without, "without")
    for entry in (inv_with, inv_without):
        entry.add_to_hass(hass)
    _dst_runtime(hass, with_dest, without)
    _set_destination_states(hass, soc=93, normal="90")

    dest_result = run_hub_calculation(hass, with_dest)
    flat_result = run_hub_calculation(hass, without)

    assert dest_result["forecast_charge_limit_w"] == 0
    assert dest_result["inverters"][inv_with.entry_id]["forecast_charge_limiting"] is True
    assert flat_result["forecast_charge_limit_w"] == 5000
    assert flat_result["inverters"][inv_without.entry_id]["forecast_charge_limiting"] is False


async def test_a_mid_day_destination_change_moves_the_advice_with_it(hass):
    """The user (or Load Insights) moves the ceiling at noon; the advice follows
    on the next cycle, in both directions."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _destination_hub("moving")
    _destination_inverter(hass, hub, "moving", "number.dst_normal").add_to_hass(hass)
    _dst_runtime(hass, hub)
    _set_destination_states(hass, soc=85, normal="95")

    assert run_hub_calculation(hass, hub)["forecast_charge_limit_w"] == 5000

    # Lowered to 80 %: the pack is now above its destination.
    hass.states.async_set("number.dst_normal", "80", {"unit_of_measurement": "%"})
    assert run_hub_calculation(hass, hub)["forecast_charge_limit_w"] == 0

    # Raised back: a rise is never resisted, and 85 is more than a band below it.
    hass.states.async_set("number.dst_normal", "95", {"unit_of_measurement": "%"})
    assert run_hub_calculation(hass, hub)["forecast_charge_limit_w"] == 5000


async def test_an_unreadable_destination_holds_its_last_known_value(hass):
    """A ceiling source is a SETPOINT, so it is held rather than stale-guarded.

    "The user asked for 90 %" stays true through a dropout; snapping back to
    the 100 % anchor would hand the pack full rate for as long as it lasts.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _destination_hub("dropout")
    _destination_inverter(hass, hub, "dropout", "number.dst_normal").add_to_hass(hass)
    _dst_runtime(hass, hub)
    _set_destination_states(hass, soc=93, normal="90")

    assert run_hub_calculation(hass, hub)["forecast_charge_limit_w"] == 0

    hass.states.async_set("number.dst_normal", STATE_UNAVAILABLE)
    assert run_hub_calculation(hass, hub)["forecast_charge_limit_w"] == 0

    # Never readable at all (a fresh hub, a typo'd entity) is the one case with
    # nothing better to hold: the 100 % anchor.
    fresh_hub = _destination_hub("fresh")
    _destination_inverter(
        hass, fresh_hub, "fresh", "number.dst_missing"
    ).add_to_hass(hass)
    hass.data[DOMAIN]["hubs"][fresh_hub.entry_id] = {"loads": []}
    assert run_hub_calculation(hass, fresh_hub)["forecast_charge_limit_w"] == 5000


# ── The engaged advice, through the real cycle ────────────────────────
#
# The engaged value is memoryless direct feedback - what the pack is absorbing
# plus (RECONSTRUCTED export - the export setpoint) - so these run the real hub
# cycle with a plant on the other side of it and read the loop's own behaviour.

_FB_SOLAR_W = 8000.0     # measured production, honestly under the hard limit
_FB_HOUSE_W = 500.0      # what the house really draws
_FB_SETPOINT_W = 4500.0  # export limit 5000 - trigger margin 500
# Where this plant's feedback equilibrium is: production - house - setpoint.
_FB_EQUILIBRIUM_W = _FB_SOLAR_W - _FB_HOUSE_W - _FB_SETPOINT_W  # 3000 W


def _fb_site(hass, inverter, advice_w):
    """Apply an advice to the plant: the battery takes it, the rest exports.

    Also republishes the enforcement the charge control would have written
    (INVERTER_RT_ENFORCED_CHARGE_W), so the Excess verdict's allowance narrows
    to the rate the battery is really permitted - one cycle behind, exactly as
    in production.
    """
    export_w = _FB_SOLAR_W - _FB_HOUSE_W - advice_w
    hass.states.async_set(
        "sensor.dst_phase_a", str(-export_w / 230.0),
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.dst_battery_power", str(-advice_w),
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    hass.data[DOMAIN]["inverters"][inverter.entry_id] = {
        INVERTER_RT_ENFORCED_CHARGE_W: advice_w
    }


def _fb_rig(hass, slug, soc=96):
    """A destination hub (95 %) whose production is measured, parked above the
    destination and ready for a plant loop."""
    hub = _destination_hub(slug)
    inverter = _destination_inverter(
        hass, hub, slug, "number.dst_normal", solar_entity="sensor.dst_solar"
    )
    inverter.add_to_hass(hass)
    runtime = {"loads": []}
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN].setdefault("hubs", {})[hub.entry_id] = runtime
    hass.data[DOMAIN].setdefault("loads", {})
    hass.data[DOMAIN].setdefault("load_allocations", {})
    hass.data[DOMAIN].setdefault("inverters", {})
    _set_destination_states(hass, soc=soc)
    hass.states.async_set(
        "sensor.dst_solar", str(_FB_SOLAR_W),
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    # Start the plant 200 W of battery too much and 200 W of export too little.
    # One cycle of the controller corrects it.
    _fb_site(hass, inverter, _FB_SOLAR_W - (_FB_SETPOINT_W + 300))
    return hub, inverter, runtime


async def test_the_advice_puts_the_site_on_the_excess_trigger_at_once(hass):
    """The loop end to end, through the real cycle and the real reconstruction.

    Closed loop: each cycle's published advice becomes the next cycle's battery
    power and CT reading, and the charge control's enforcement narrows the Excess
    allowance as it does in production. Direct feedback closes it on the FIRST
    cycle: the meter says export is 200 W short, so the battery gives exactly
    200 W back and export lands on (limit - margin).
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, runtime = _fb_rig(hass, "feedback")
    start = _FB_SOLAR_W - (_FB_SETPOINT_W + 300)   # 3200 W

    with freeze_time("2026-08-14 08:00:00+00:00") as frozen:
        result = run_hub_calculation(hass, hub)
        advice = result["forecast_charge_limit_w"]
        assert runtime["_forecast_soc_yielding"] is True
        assert advice == _FB_EQUILIBRIUM_W == start - 200

        # Applied, the site sits ON the trigger and it is a fixed point: zero
        # error means "permit what you already take".
        for _ in range(20):
            frozen.tick(10)
            _fb_site(hass, inverter, advice)
            result = run_hub_calculation(hass, hub)
            advice = result["forecast_charge_limit_w"]
            # Within the amps<->watts round trip of the CT reading.
            assert advice == pytest.approx(_FB_EQUILIBRIUM_W, abs=2)

        assert _FB_SOLAR_W - _FB_HOUSE_W - advice == pytest.approx(
            _FB_SETPOINT_W, abs=2
        )
        assert result["excess_available"] is True
        assert result["excess_margin_power"] > 0
        # Nothing accumulated anywhere: no trim state to reset, and no stamp.
        assert not [key for key in runtime if "trim" in key]


async def test_the_advice_carries_nothing_out_of_a_cloud(hass):
    """A cloud is two different cycles, and that is the whole handling: the
    collapse is what the meter says now, the recovery is what it says next -
    with no earned value to hold, freeze, or re-converge."""
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, runtime = _fb_rig(hass, "cloud")

    with freeze_time("2026-08-14 08:00:00+00:00") as frozen:
        advice = None
        for _ in range(10):
            frozen.tick(10)
            _fb_site(hass, inverter, advice or _FB_EQUILIBRIUM_W)
            advice = run_hub_calculation(hass, hub)["forecast_charge_limit_w"]
        assert advice == pytest.approx(_FB_EQUILIBRIUM_W, abs=2)

        # The cloud: production collapses below the house draw, so the battery
        # stops charging and the site imports. The honest answer is "charge
        # nothing".
        hass.states.async_set(
            "sensor.dst_solar", "300",
            {"device_class": "power", "unit_of_measurement": "W"},
        )
        for cycle in range(60):  # ten minutes of cloud
            frozen.tick(10)
            hass.states.async_set(
                "sensor.dst_phase_a", str(200.0 / 230.0),
                {"device_class": "current", "unit_of_measurement": "A"},
            )
            hass.states.async_set(
                "sensor.dst_battery_power", "0",
                {"device_class": "power", "unit_of_measurement": "W"},
            )
            hass.data[DOMAIN]["inverters"][inverter.entry_id] = {
                INVERTER_RT_ENFORCED_CHARGE_W: 0.0
            }
            result = run_hub_calculation(hass, hub)
            assert runtime["_forecast_soc_yielding"] is True
            if cycle < 20:
                continue  # the input EMAs are still following the sun down
            assert result["forecast_charge_limit_w"] == 0

        # The sun returns to the same plant, and the value comes back to the same
        # equilibrium - no overshoot on the way.
        hass.states.async_set(
            "sensor.dst_solar", str(_FB_SOLAR_W),
            {"device_class": "power", "unit_of_measurement": "W"},
        )
        for _ in range(30):
            frozen.tick(10)
            _fb_site(hass, inverter, _FB_EQUILIBRIUM_W)
            after = run_hub_calculation(hass, hub)
            assert after["forecast_charge_limit_w"] <= _FB_EQUILIBRIUM_W + 2
        assert after["forecast_charge_limit_w"] == pytest.approx(
            _FB_EQUILIBRIUM_W, abs=2
        )
        assert not [key for key in runtime if "trim" in key]


async def test_a_selling_pack_needs_no_freeze_rule(hass):
    """A CHARGE limit cannot correct an export error the battery is causing.

    The pack SELLS 2 kW, so the arithmetic asks for a discharge, and the clamp
    at 0 is the honest answer - for as long as it lasts, and not one cycle
    longer.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, runtime = _fb_rig(hass, "selling")

    with freeze_time("2026-08-14 08:00:00+00:00") as frozen:
        for _ in range(10):
            frozen.tick(10)
            _fb_site(hass, inverter, _FB_EQUILIBRIUM_W)
            advice = run_hub_calculation(hass, hub)["forecast_charge_limit_w"]
        assert advice == pytest.approx(_FB_EQUILIBRIUM_W, abs=2)

        # The pack flips to selling 2 kW: the meter reads 2 kW MORE export than
        # the array is making, and the pack is absorbing nothing.
        def _selling():
            hass.states.async_set(
                "sensor.dst_battery_power", "2000",
                {"device_class": "power", "unit_of_measurement": "W"},
            )
            hass.states.async_set(
                "sensor.dst_phase_a",
                str(-(_FB_SETPOINT_W + 2000.0) / 230.0),
                {"device_class": "current", "unit_of_measurement": "A"},
            )

        for cycle in range(60):
            frozen.tick(10)
            _selling()
            result = run_hub_calculation(hass, hub)
            assert runtime["_forecast_soc_yielding"] is True
            if cycle < 20:
                continue  # the input EMAs are still crossing into discharge
            # -2000 + 2000 = 0: stopping the sale would put those watts back on
            # the meter, so there is nothing here for the battery to be
            # permitted.
            assert result["forecast_charge_limit_w"] == pytest.approx(0, abs=5)

        # Charging resumes, and so does the permit - from the plant, never past
        # the equilibrium on the way.
        for _ in range(30):
            frozen.tick(10)
            _fb_site(hass, inverter, _FB_EQUILIBRIUM_W)
            result = run_hub_calculation(hass, hub)
            assert result["forecast_charge_limit_w"] <= _FB_EQUILIBRIUM_W + 2
        assert result["forecast_charge_limit_w"] == pytest.approx(
            _FB_EQUILIBRIUM_W, abs=2
        )


async def test_the_battery_yields_to_an_engaged_excess_load_above_its_destination(hass):
    """Above the destination the battery is the absorber of LAST RESORT.

    An engaged Excess EVSE drawing 2300 W displaces battery charging watt for
    watt above the 95 % destination; below it, the battery is served first at
    full rate and the same car changes nothing. The draw arrives through the
    real reconstruction, so the verdict that engaged the car does not move
    either.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _destination_hub("yield")
    inverter = _destination_inverter(
        hass, hub, "yield", "number.dst_normal", solar_entity="sensor.dst_solar"
    )
    load = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=4,
        title="Excess EVSE",
        data={
            CONF_NAME: "Excess EVSE",
            CONF_ENTITY_ID: "excess_evse",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: "excess_evse",
            CONF_EVSE_CURRENT_IMPORT_ENTITY_ID: "sensor.dst_evse_current",
            CONF_HUB_ENTRY_ID: hub.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 1,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
            CONF_PHASES: 1,
        },
    )
    inverter.add_to_hass(hass)
    load.add_to_hass(hass)
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": [load.entry_id]}},
        "loads": {
            load.entry_id: {
                "entry": load,
                "hub_entry_id": hub.entry_id,
                "operating_mode": "Excess",
                "dynamic_control": True,
            }
        },
        "load_allocations": {load.entry_id: 0},
        "inverters": {},
    }
    _set_destination_states(hass, soc=96)
    hass.states.async_set(
        "sensor.dst_solar", "8000",
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    # The pack is absorbing 3 kW and the meter is pinned at the 5 kW wall, so
    # the engaged value is 3000 + (5000 - 4500) = 3500 W of permit.
    hass.states.async_set(
        "sensor.dst_battery_power", "-3000",
        {"device_class": "power", "unit_of_measurement": "W"},
    )

    def cycle(evse_amps, repeats=20):
        """Hold one physical state until the EMAs have followed it, then read."""
        draw_w = evse_amps * 230.0
        # What the charge control is enforcing, which production always
        # publishes while the cap is engaged: with the pack sitting ON its
        # enforced rate it has no headroom, so the reconstruction leaves the
        # car's freed power on the EXPORT side - see ``_reconstruct_placement``.
        hass.data[DOMAIN]["inverters"][inverter.entry_id] = {
            INVERTER_RT_ENFORCED_CHARGE_W: 3000.0
        }
        for _ in range(repeats):
            # Physics: the car's draw comes off the meter, and the engine's
            # feedback loop plus reconstruction put it back.
            hass.states.async_set(
                "sensor.dst_phase_a", str(-(5000.0 - draw_w) / 230.0),
                {"device_class": "current", "unit_of_measurement": "A"},
            )
            hass.states.async_set(
                "sensor.dst_evse_current", str(evse_amps),
                {"device_class": "current", "unit_of_measurement": "A"},
            )
            result = run_hub_calculation(hass, hub)
        return result

    with freeze_time("2026-08-14 08:00:00+00:00"):
        idle = cycle(0.0)
        assert idle["forecast_charge_limit_w"] == pytest.approx(3500, abs=2)

        drawing = cycle(10.0)  # 10 A on one phase = 2300 W
        assert drawing["forecast_charge_limit_w"] == pytest.approx(
            3500 - 2300, abs=2
        )
        # Draw-invariant verdict: the same answer with the car running as
        # without it - the reconstruction is what makes the yield safe.
        assert drawing["excess_available"] == idle["excess_available"]

        # Below the destination the battery comes first, at FULL rate: same
        # car, no yield, nothing reserved.
        hass.states.async_set(
            "sensor.dst_battery_soc", "88",
            {"device_class": "battery", "unit_of_measurement": "%"},
        )
        below = cycle(10.0)
        assert below["forecast_charge_limit_w"] == 5000


async def test_the_verdict_does_not_flap_while_the_battery_yields_above_target(hass):
    """The interaction the yield could have broken: allowance narrowing.

    Above the destination an engaged Excess load takes the surplus and the
    battery's advice drops by its draw; the charge control then enforces that
    lower rate, which narrows the Excess allowance in turn. The worry is a loop
    - narrower allowance, smaller margin, load dropped, advice back up. It
    cannot happen, because both halves of the verdict are load-invariant: the
    draw is credited back on the export side, and a battery sitting on an
    enforced limit has no headroom to be handed anything. The margin only ever
    grows as the battery yields.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _destination_hub("noflap")
    inverter = _destination_inverter(
        hass, hub, "noflap", "number.dst_normal", solar_entity="sensor.dst_solar"
    )
    load = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=4,
        title="Excess EVSE",
        data={
            CONF_NAME: "Excess EVSE",
            CONF_ENTITY_ID: "excess_evse_noflap",
            ENTRY_TYPE: ENTRY_TYPE_LOAD,
            CONF_CHARGER_ID: "excess_evse_noflap",
            CONF_EVSE_CURRENT_IMPORT_ENTITY_ID: "sensor.dst_evse_current",
            CONF_HUB_ENTRY_ID: hub.entry_id,
        },
        options={
            CONF_LOAD_PRIORITY: 1,
            CONF_EVSE_MINIMUM_CHARGE_CURRENT: 6,
            CONF_EVSE_MAXIMUM_CHARGE_CURRENT: 16,
            CONF_PHASES: 1,
        },
    )
    inverter.add_to_hass(hass)
    load.add_to_hass(hass)
    runtime = {"loads": [load.entry_id]}
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: runtime},
        "loads": {
            load.entry_id: {
                "entry": load,
                "hub_entry_id": hub.entry_id,
                "operating_mode": "Excess",
                "dynamic_control": True,
            }
        },
        "load_allocations": {load.entry_id: 0},
        "inverters": {},
    }
    _set_destination_states(hass, soc=96)
    hass.states.async_set(
        "sensor.dst_solar", "8000",
        {"device_class": "power", "unit_of_measurement": "W"},
    )

    def stage(export_w, battery_w, enforced_w, evse_amps, repeats=20):
        """Hold one physical state until the EMAs have followed it, then read."""
        hass.data[DOMAIN]["inverters"][inverter.entry_id] = {
            INVERTER_RT_ENFORCED_CHARGE_W: enforced_w
        }
        for _ in range(repeats):
            hass.states.async_set(
                "sensor.dst_phase_a", str(-export_w / 230.0),
                {"device_class": "current", "unit_of_measurement": "A"},
            )
            hass.states.async_set(
                "sensor.dst_battery_power", str(-battery_w),
                {"device_class": "power", "unit_of_measurement": "W"},
            )
            hass.states.async_set(
                "sensor.dst_evse_current", str(evse_amps),
                {"device_class": "current", "unit_of_measurement": "A"},
            )
            result = run_hub_calculation(hass, hub)
        return result

    with freeze_time("2026-08-14 08:00:00+00:00"):
        # 1. Car idle: 8000 W produced, 500 W house, the battery on its enforced
        #    3000 W, 4500 W leaving - export exactly on the trigger, and Excess
        #    on precisely because the allowance is the enforced rate rather
        #    than the 5 kW nameplate.
        idle = stage(4500.0, 3000.0, 3000.0, 0.0)
        assert idle["excess_available"] is True
        # Export ON the setpoint: zero error, so the permit is what the pack
        # already takes.
        assert idle["forecast_charge_limit_w"] == pytest.approx(3000, abs=2)

        # 2. The car engages on the surplus, taking 2300 W of what was being
        #    exported. The verdict must not move - and the battery yields.
        engaged = stage(2200.0, 3000.0, 3000.0, 10.0)
        assert engaged["excess_available"] is True
        # Unmoved to within the EMAs' own 0.01 A (2.3 W) output rounding.
        assert engaged["excess_margin_power"] >= idle["excess_margin_power"] - 5
        assert engaged["forecast_charge_limit_w"] == pytest.approx(
            3000 - 2300, abs=2
        )

        # 3. The control writes that lower rate, so the battery really does take
        #    700 W and the allowance narrows with it. The margin only widens:
        #    nothing here can drop the load that earned it.
        yielded = stage(4500.0, 700.0, 700.0, 10.0)
        assert yielded["excess_available"] is True
        assert yielded["excess_margin_power"] > engaged["excess_margin_power"]
        assert yielded["forecast_charge_limit_w"] == pytest.approx(
            3000 - 2300, abs=2
        )


# ── The destination is a STANDING ceiling ──────────────────────────────
#
# The live event of 2026-08-25. Destination 95 %, a 20 kWh pack: the pack must
# stop at its destination instead of running on to 98 % at the BMS's own rate.
# The 5 % above the destination is the buffer for a day that beats the forecast
# and it must not be spent.


def _no_clip_rig(hass, slug, soc, solar_w=4000.0, normal_entity="number.dst_normal"):
    """The destination rig with the PV production measured."""
    hub = _destination_hub(slug)
    inverter = _destination_inverter(
        hass, hub, slug, normal_entity, solar_entity="sensor.dst_solar"
    )
    inverter.add_to_hass(hass)
    runtime = {"loads": []}
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: runtime},
        "loads": {},
        "load_allocations": {},
        "inverters": {},
    }
    _set_destination_states(hass, soc=soc)
    hass.states.async_set(
        "sensor.dst_solar", str(solar_w),
        {"device_class": "power", "unit_of_measurement": "W"},
    )
    return hub, inverter, runtime


async def test_the_destination_stops_the_charge_with_nothing_forecast_to_clip(hass):
    """The live event, replayed: SOC 93 -> 94 -> 95 -> 96 -> 97, then back down.

    Full rate below the destination and the floor from 95 on, with the latch
    engaged.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, runtime = _no_clip_rig(hass, "standing", soc=93)

    def at_soc(soc):
        hass.states.async_set(
            "sensor.dst_battery_soc", str(soc),
            {"device_class": "battery", "unit_of_measurement": "%"},
        )
        with freeze_time("2026-08-25 09:00:00+00:00"):
            return run_hub_calculation(hass, hub)

    for soc in (93, 94):
        result = at_soc(soc)
        assert result["forecast_charge_limit_w"] == 5000, f"held at SOC {soc}"
        assert runtime["_forecast_soc_yielding"] is False
        assert result["inverters"][inverter.entry_id]["forecast_charge_limiting"] is False

    # The crossing. Production is under the export limit, so there is no
    # overshoot to charge with and the advice is the floor.
    for soc in (95, 96, 97):
        result = at_soc(soc)
        assert result["forecast_charge_limit_w"] == 0, f"ran on at SOC {soc}"
        assert runtime["_forecast_soc_yielding"] is True
        own = result["inverters"][inverter.entry_id]
        assert own["forecast_charge_limit_w"] == 0
        assert own["forecast_charge_limiting"] is True

    # A tick back inside the band still holds (the latch releases a full
    # FORECAST_SOC_HYSTERESIS below the destination, not on the first tick).
    for soc in (94, 93):
        assert at_soc(soc)["forecast_charge_limit_w"] == 0, f"released at SOC {soc}"

    # The evening: the house takes the pack down a full band and the hold lets go.
    released = at_soc(92)
    assert released["forecast_charge_limit_w"] == 5000
    assert runtime["_forecast_soc_yielding"] is False


async def test_a_parked_pack_accumulates_nothing_at_all(hass):
    """An afternoon parked on the floor leaves nothing behind to kick.

    Memoryless: every cycle is the same recomputation, and the only state the
    advice carries in the hub runtime is the destination latch.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    # Production far below the export setpoint and the site importing, so the
    # standing error is the biggest it ever gets.
    hub, _inverter, runtime = _no_clip_rig(hass, "parkedtrim", soc=95, solar_w=1000.0)

    with freeze_time("2026-08-25 09:00:00+00:00") as frozen:
        for _ in range(180):  # half an hour at the 10 s cycle
            frozen.tick(10)
            result = run_hub_calculation(hass, hub)
            assert result["forecast_charge_limit_w"] == 0
            assert runtime["_forecast_soc_yielding"] is True
        assert sorted(k for k in runtime if k.startswith("_forecast")) == [
            "_forecast_soc_yielding"
        ]


async def test_a_site_with_no_ceiling_source_is_untouched_by_the_hold(hass):
    """No ceiling source anywhere: the destination is 100 %, so the gate cannot
    engage below it and such a site charges at full rate all the way up."""
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, _inverter, runtime = _no_clip_rig(
        hass, "nosource", soc=90, normal_entity=None
    )

    def at_soc(soc):
        hass.states.async_set(
            "sensor.dst_battery_soc", str(soc),
            {"device_class": "battery", "unit_of_measurement": "%"},
        )
        with freeze_time("2026-08-25 09:00:00+00:00"):
            return run_hub_calculation(hass, hub)

    for soc in range(0, 100, 7):
        result = at_soc(soc)
        assert result["forecast_charge_limit_w"] == 5000, f"held at SOC {soc}"
        assert runtime["_forecast_soc_yielding"] is False
    for soc in (96, 97, 98, 99):
        assert at_soc(soc)["forecast_charge_limit_w"] == 5000, f"held at SOC {soc}"

    # At 100 the pack IS at its destination, and a full battery held on the
    # floor is what a standing ceiling means - it cannot charge either way.
    assert at_soc(100)["forecast_charge_limit_w"] == 0
    assert runtime["_forecast_soc_yielding"] is True


async def test_the_parked_battery_hands_the_surplus_to_the_excess_verdict(hass):
    """Why the hold must report ``limiting``.

    A held advice sends the control down its LIMITING branch, which publishes
    what the register really permits (INVERTER_RT_ENFORCED_CHARGE_W). That is
    what narrows the Excess verdict's battery allowance to the floor: it is how
    the surplus a parked battery refuses reaches the Excess loads that exist to
    soak it up.

    The plant: 4800 W produced, a 300 W house, the battery parked and taking
    nothing, and 4500 W leaving - the export limit less the trigger margin.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, runtime = _no_clip_rig(hass, "parked", soc=95, solar_w=4800.0)

    def cycle(enforced_w, repeats=6):
        """Hold one physical state until the EMAs have followed it."""
        hass.data[DOMAIN]["inverters"][inverter.entry_id] = {
            INVERTER_RT_ENFORCED_CHARGE_W: enforced_w
        }
        for _ in range(repeats):
            hass.states.async_set(
                "sensor.dst_phase_a", str(-4500.0 / 230.0),
                {"device_class": "current", "unit_of_measurement": "A"},
            )
            hass.states.async_set(
                "sensor.dst_battery_power", "0",
                {"device_class": "power", "unit_of_measurement": "W"},
            )
            result = run_hub_calculation(hass, hub)
        return result

    with freeze_time("2026-08-25 09:00:00+00:00"):
        # What the control has written: the floor, because the pack is parked at
        # its destination with no overshoot to admit.
        parked = cycle(0.0)
        assert parked["forecast_charge_limit_w"] == pytest.approx(0, abs=2)
        assert runtime["_forecast_soc_yielding"] is True
        # Allowance = the export limit less the trigger margin, and nothing at
        # all for a battery that may take nothing - so the 4500 W leaving the
        # site sits exactly on it and Excess fires. The reading is +500 rather
        # than 0 because the verdict has latched on and its release band
        # (DEFAULT_EXCESS_HYSTERESIS) widens the margin from the second cycle.
        assert parked["excess_available"] is True
        assert parked["excess_margin_power"] == pytest.approx(500.0, abs=1.0)

        # The bite: without the narrowing the same site reads 5 kW short of
        # Excess, because the nameplate rate counts as somewhere to put power
        # the battery is in fact refusing.
        unnarrowed = cycle(None)
        assert unnarrowed["excess_margin_power"] == pytest.approx(-5000.0, abs=1.0)
        assert unnarrowed["excess_available"] is False



async def test_grid_phases_in_watts_are_converted_to_amps(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """A grid CT configured as a POWER sensor must be converted to amps.

    Meters commonly publish an unsigned current entity and a signed power
    entity, and only the signed one can show export - so watts are a valid
    choice for these fields. Without conversion the watt value was read as
    amps and then multiplied by voltage again: 1.3 kW of import surfaced as
    ~300 kW of grid power.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    # 1150 W per phase at 230 V = 5 A per phase - the same site state the
    # amps-based fixture sets up, expressed the other way.
    for entity in (
        "sensor.inverter_phase_a",
        "sensor.inverter_phase_b",
        "sensor.inverter_phase_c",
    ):
        hass.states.async_set(
            entity, "1150", {"device_class": "power", "unit_of_measurement": "W"}
        )

    result = run_hub_calculation(hass, mock_hub_entry)

    # 3 × 1150 W = 3450 W, not 3 × 1150 A × 230 V
    assert result["grid_power"] == pytest.approx(3450, abs=50)


async def test_grid_phase_export_keeps_its_sign(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    setup_domain_data,
):
    """A negative (exporting) power reading must stay negative through the
    conversion - the sign is the only thing that distinguishes export."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    _set_ha_states(hass, mock_hub_entry)
    for entity in (
        "sensor.inverter_phase_a",
        "sensor.inverter_phase_b",
        "sensor.inverter_phase_c",
    ):
        hass.states.async_set(
            entity, "-2300", {"device_class": "power", "unit_of_measurement": "W"}
        )

    result = run_hub_calculation(hass, mock_hub_entry)

    # 3 × −2300 W of export, so the published grid power is negative
    assert result["grid_power"] == pytest.approx(-6900, abs=50)


# ── Inverter charge control: driven by the site cycle, not by a poll ───
#
# This sensor was the last platform-polled entity in the integration: its update
# AWAITS a Modbus register write, which a coordinator listener (a synchronous
# callback) cannot do. It now joins the cycle as a site-cycle *worker* - awaited
# by the coordinator after the result is published - and the platform's
# SCAN_INTERVAL is gone. What these pin is the drive mechanism: registration,
# the write happening through the real cycle, the opt-in gate, the pacing across
# cycles, and async_update no longer writing anything.
#
# The sensor's PUBLISHED VALUE is a measurement of the target register - the
# number the inverter's charge-limit entity holds, in that register's own unit -
# and our own standing ("off"/"idle"/"limiting") is the ``control_state``
# attribute beside it. So each of these also pins what the cycle publishes:
# a numeric state that keeps moving with the register whether or not this cycle
# wrote anything, which is what makes the sensor graphable and gives it long-term
# statistics. The register read-back is taken BEFORE the write, so the value is
# what the inverter last reported rather than an echo of our own intention.
#
# The pacing/deadband/release contract itself is tested in
# dev/tests/test_inverter_control.py.

CHARGE_TARGET = "number.deye_max_charge_current"


@pytest.fixture
def inverter_entry(mock_hub_entry: MockConfigEntry) -> MockConfigEntry:
    """An inverter entry on the test hub that writes a charge-limit register."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Deye Hybrid",
        data={
            CONF_NAME: "Deye Hybrid",
            CONF_ENTITY_ID: "deye_hybrid",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_CHARGE_LIMIT_ENTITY_ID: CHARGE_TARGET,
            CONF_BATTERY_NOMINAL_VOLTAGE: 51.2,
            CONF_CHARGE_CONTROL_INTERVAL: 300,
        },
    )


@pytest.fixture
def inverter_entry_floored(mock_hub_entry: MockConfigEntry) -> MockConfigEntry:
    """The same inverter, with a 2 A floor under the engaged limit."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Deye Hybrid",
        data={
            CONF_NAME: "Deye Hybrid",
            CONF_ENTITY_ID: "deye_hybrid",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_CHARGE_LIMIT_ENTITY_ID: CHARGE_TARGET,
            CONF_BATTERY_NOMINAL_VOLTAGE: 51.2,
            CONF_CHARGE_CONTROL_INTERVAL: 300,
            CONF_CHARGE_LIMIT_MINIMUM: 2,
        },
    )


@pytest.fixture
def inverter_entry_watts(mock_hub_entry: MockConfigEntry) -> MockConfigEntry:
    """The same, on an inverter whose register counts watts instead of DC amps."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Watt Hybrid",
        data={
            CONF_NAME: "Watt Hybrid",
            CONF_ENTITY_ID: "watt_hybrid",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_CHARGE_LIMIT_ENTITY_ID: CHARGE_TARGET,
            CONF_CHARGE_LIMIT_UNIT: CHARGE_LIMIT_UNIT_WATTS,
            CONF_CHARGE_CONTROL_INTERVAL: 300,
        },
    )


async def _add_charge_control(hass, inverter_entry, *, armed=True, register="100"):
    """Create the charge-control sensor and let it join its hub's site cycle.

    Registration goes through async_added_to_hass - the production path, which
    HA calls when it adds the entity - rather than by poking the bucket, so the
    registration itself is under test. Note there is no hub coordinator in these
    tests at all: registration, not a coordinator reference, is the whole link.

    The register starts at its 100 A maximum, which is also the value a release
    restores (no configured normal), making the deadband 5 % of 100 A. That
    starting value is what the sensor reports until the inverter moves it.
    """
    hass.states.async_set(CHARGE_TARGET, register, {"max": float(register)})
    hass.data.setdefault(DOMAIN, {}).setdefault("inverters", {})[
        inverter_entry.entry_id
    ] = {INVERTER_RT_CONTROL_ENABLED: armed}
    sensor = LoadJugglerInverterChargeControlSensor(hass, inverter_entry, "deye_hybrid")
    await sensor.async_added_to_hass()
    return sensor


def _advice_cycle(inverter_entry, advice_w):
    """Run the cycle with one crafted piece of forecast advice.

    The engine is patched out on purpose: producing this number for real needs a
    whole configured clipping forecast, and these tests are about who performs
    the write and when, not about how the advice is computed. ``None`` is the
    release signal - the forecast having nothing to say. The gate rides beside
    the advice as ``engine/hub_result`` publishes it: on with an advice, off
    without one.
    """
    return patch(
        "custom_components.dynamic_ocpp_evse.sensor.run_hub_calculation",
        return_value={
            "inverters": {
                inverter_entry.entry_id: {
                    "forecast_charge_limit_w": advice_w,
                    "forecast_charge_limiting": advice_w is not None,
                }
            },
        },
    )


def _register_writes(mock_call):
    """The number.set_value calls among everything the cycle called."""
    return [
        c for c in mock_call.call_args_list
        if c[0][0] == "number" and c[0][1] == "set_value"
    ]


def _accepting_register(hass, maximum=100):
    """Patch the service registry with an inverter that ACCEPTS what we write.

    A bare AsyncMock swallows the write, so the register would sit at its
    starting value forever - and the register is what this sensor now reports.
    This applies ``number.set_value`` to the state machine the way a real number
    entity would, which is what lets the next cycle read our own write back.
    Calls are still recorded, so ``_register_writes`` works unchanged.
    """

    async def _apply(domain, service, data, *args, **kwargs):
        # Patched on the class, so there is no self argument (see _register_writes
        # indexing the same positional triple).
        if (domain, service) == ("number", "set_value"):
            hass.states.async_set(
                str(data["entity_id"]), str(data["value"]), {"max": maximum}
            )

    return patch(
        "homeassistant.core.ServiceRegistry.async_call",
        new_callable=AsyncMock,
        side_effect=_apply,
    )


async def test_charge_control_registers_as_a_site_cycle_worker(
    hass, mock_hub_entry, inverter_entry
):
    sensor = await _add_charge_control(hass, inverter_entry)

    workers = hass.data[DOMAIN][SITE_CYCLE_WORKERS][mock_hub_entry.entry_id]
    assert list(workers.values()) == [sensor]
    # A poll would be a second caller of the write that nothing serializes.
    assert sensor.should_poll is False
    # Unconditionally available - deliberately, even though the value is now a
    # reading: a charge-limit register only changes when something writes it, so
    # the last value read stays true, and the reading's own failure (unreadable)
    # is reported as unknown rather than by blanking the entity.
    assert sensor.available is True
    # No cycle has read the register yet, so there is no value - unknown, not 0,
    # which would claim a real limit of zero.
    assert sensor.native_value is None
    # The standing is an attribute now, and before the first cycle it is "off" -
    # the control has recorded nothing and has written nothing.
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_OFF
    assert sensor.extra_state_attributes["seconds_since_write"] is None


async def test_the_site_cycle_performs_the_charge_limit_write(
    hass, mock_hub_entry, inverter_entry
):
    """The write rides the coordinator's cycle - no poll involved.

    And the sensor reports the register through it: 100 A while that is still what
    the inverter holds, 50 A once it has taken the write.
    """
    sensor = await _add_charge_control(hass, inverter_entry)

    with _accepting_register(hass) as mock_call, _advice_cycle(
        inverter_entry, 2560.0
    ):
        await _run_site_cycle(hass, mock_hub_entry)

        writes = _register_writes(mock_call)
        assert len(writes) == 1, writes
        # 2560 W at 51.2 V = 50 A, half the register's 100 A
        assert writes[0][0][2] == {"entity_id": CHARGE_TARGET, "value": 50.0}
        # The read-back precedes the write, so this cycle still reports the value
        # the inverter had. The state is a measurement of the register, never an
        # echo of what we asked for.
        assert sensor.native_value == 100.0
        attributes = sensor.extra_state_attributes
        assert attributes["control_state"] == CONTROL_STATE_LIMITING
        assert attributes["recommended_value"] == 50.0
        assert attributes["applied_value"] == 50.0
        assert attributes["normal_value"] == 100.0
        assert sensor.native_unit_of_measurement == CHARGE_LIMIT_UNIT_AMPS

        # The inverter took the 50 A. The next cycle writes nothing (paced out)
        # and still reports the new value - the read-back does not depend on a
        # write having happened, which is what makes this a graph.
        await _run_site_cycle(hass, mock_hub_entry)

        assert len(_register_writes(mock_call)) == 1
        assert sensor.native_value == 50.0
        assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_LIMITING

    inverter_rt = hass.data[DOMAIN]["inverters"][inverter_entry.entry_id]
    assert inverter_rt[INVERTER_RT_APPLIED] == 50.0


async def test_the_sensor_reports_the_floor_the_cycle_wrote(
    hass, mock_hub_entry, inverter_entry_floored
):
    """A 0 W advice under a 2 A floor: the register goes to 2 A, and the sensor
    reports 2 A because it measures the register rather than the advice.

    This is the sensor half of the floor - no separate publication and no extra
    attribute, just the read-back moving to where we actually put it.
    """
    sensor = await _add_charge_control(hass, inverter_entry_floored)

    with _accepting_register(hass) as mock_call, _advice_cycle(
        inverter_entry_floored, 0.0
    ):
        await _run_site_cycle(hass, mock_hub_entry)

        writes = _register_writes(mock_call)
        assert len(writes) == 1, writes
        assert writes[0][0][2] == {"entity_id": CHARGE_TARGET, "value": 2.0}
        # The read-back still precedes the write, so this cycle reports the 100 A
        # the inverter held; the next one reports what we wrote.
        assert sensor.native_value == 100.0
        assert sensor.extra_state_attributes["recommended_value"] == 2.0

        await _run_site_cycle(hass, mock_hub_entry)

        assert len(_register_writes(mock_call)) == 1
        assert sensor.native_value == 2.0
        assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_LIMITING


async def test_nothing_is_written_while_the_switch_is_off(
    hass, mock_hub_entry, inverter_entry
):
    """The opt-in gate is per call, so a faster cadence cannot leak a write."""
    sensor = await _add_charge_control(hass, inverter_entry, armed=False)

    with _accepting_register(hass) as mock_call, _advice_cycle(inverter_entry, 2560.0):
        for _ in range(5):
            await _run_site_cycle(hass, mock_hub_entry)

    assert _register_writes(mock_call) == []
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_OFF
    # An unarmed control still reports the register: the value is the inverter's,
    # not ours, so the graph runs continuously through the periods we do nothing.
    assert sensor.native_value == 100.0
    assert sensor.available is True


async def test_repeated_cycles_write_once_inside_the_interval(
    hass, mock_hub_entry, inverter_entry
):
    """The cadence change's whole risk, at the entity level.

    The check now runs every site cycle (2 s by default) instead of every 10 s
    platform poll. The persistence window is wall-clock, so five cycles back to
    back are still one write: the engagement, and a reduction still waiting.
    """
    await _add_charge_control(hass, inverter_entry)

    with patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ) as mock_call, _advice_cycle(inverter_entry, 2560.0):
        for _ in range(5):
            await _run_site_cycle(hass, mock_hub_entry)

    assert len(_register_writes(mock_call)) == 1


async def test_the_cycle_ramps_the_release_and_then_stops(
    hass, mock_hub_entry, inverter_entry
):
    """Advice stopping walks the register back UP to the normal value one Excess
    trigger margin per write, and then stops for good.

    Two failures in one test, because the fix for the first caused the second:
    the release must not hand the battery full rate in a single step (it would
    drink the clipping reserve out of exportable power in minutes), and it must
    not be rewritten every 2 s all night either. The ramp arithmetic itself is
    pinned in test_inverter_control.py; this is the same contract through the
    real cycle, with the register accepting every write.
    """
    sensor = await _add_charge_control(hass, inverter_entry)

    with patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ), _advice_cycle(inverter_entry, 2560.0):
        await _run_site_cycle(hass, mock_hub_entry)

    inverter_rt = hass.data[DOMAIN]["inverters"][inverter_entry.entry_id]
    # The inverter took the 50 A we wrote; now the forecast releases.
    hass.states.async_set(CHARGE_TARGET, "50", {"max": 100})
    with _accepting_register(hass) as mock_call, _advice_cycle(inverter_entry, None):
        # Four back-to-back cycles inside the 300 s write window: the release is
        # paced like every other write, so none of them writes anything.
        for _ in range(4):
            await _run_site_cycle(hass, mock_hub_entry)
        assert _register_writes(mock_call) == []
        assert inverter_rt[INVERTER_RT_APPLIED] == 50.0

        # Now open the write window repeatedly - backdating our own pacing marker
        # rather than patching the clock - and let the ramp run to its end.
        for _ in range(10):
            inverter_rt[INVERTER_RT_LAST_WRITE] -= 400
            await _run_site_cycle(hass, mock_hub_entry)
            if inverter_rt[INVERTER_RT_APPLIED] is None:
                break

    # 500 W of margin at 51.2 V is a 9.8 A step. The last 1 A of the climb is
    # inside the 5 A deadband, so the ramp ends by clearing the marker rather
    # than by spending a write on it.
    written = [call[0][2]["value"] for call in _register_writes(mock_call)]
    assert written == [59.8, 69.6, 79.4, 89.2, 99.0]
    assert inverter_rt[INVERTER_RT_APPLIED] is None
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_IDLE
    # And the climb is visible in the value the sensor graphs, read from the
    # register the later cycles saw.
    assert sensor.native_value == 99.0


async def test_the_ramp_step_comes_from_the_hubs_trigger_margin(
    hass, mock_hub_entry, inverter_entry
):
    """The slew step is a SITE-level setting, so it has to travel from the hub
    entry to a control that is handed the inverter's own entry. This is that
    wiring, end to end: change the hub's Excess trigger margin and the size of
    the release step changes with it."""
    mock_hub_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_hub_entry,
        options={**mock_hub_entry.options, CONF_EXCESS_TRIGGER_MARGIN: 1024},
    )
    await _add_charge_control(hass, inverter_entry)

    with patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ), _advice_cycle(inverter_entry, 2560.0):
        await _run_site_cycle(hass, mock_hub_entry)

    inverter_rt = hass.data[DOMAIN]["inverters"][inverter_entry.entry_id]
    hass.states.async_set(CHARGE_TARGET, "50", {"max": 100})
    with _accepting_register(hass) as mock_call, _advice_cycle(inverter_entry, None):
        inverter_rt[INVERTER_RT_LAST_WRITE] -= 400
        await _run_site_cycle(hass, mock_hub_entry)

    # 1024 W at 51.2 V is a 20 A step, not the 9.8 A the 500 W default gives.
    assert [c[0][2]["value"] for c in _register_writes(mock_call)] == [70.0]


async def test_update_entity_refreshes_the_status_without_writing(
    hass, mock_hub_entry, inverter_entry
):
    """``homeassistant.update_entity`` is a service any automation can call at
    any rate. It must only re-read what the last cycle recorded: writing here
    would be a second writer nothing serializes, able to overlap the cycle's own
    write and to spend the min-interval budget outside it."""
    sensor = await _add_charge_control(hass, inverter_entry)

    with _accepting_register(hass), _advice_cycle(inverter_entry, 2560.0):
        await _run_site_cycle(hass, mock_hub_entry)

    with patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ) as mock_call:
        for _ in range(10):
            await sensor.async_update()

    assert _register_writes(mock_call) == []
    # The register is at 50 A by now (the inverter took the write), but the last
    # cycle read it back at 100 A before writing - and re-reading what the cycle
    # recorded is exactly all this does. It reads no register of its own: that
    # would be a second reader on a device the control loop owns, running at
    # whatever rate an automation calls the service.
    assert sensor.native_value == 100.0
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_LIMITING


async def test_the_unit_and_device_class_follow_the_configured_register_unit(
    hass, inverter_entry, inverter_entry_watts
):
    """The register's unit is a per-entry choice - a Deye counts DC amps, other
    hybrids watts - so the sensor's unit, device class and precision follow the
    entry rather than being fixed. Getting this wrong is not cosmetic: HA rejects
    a unit its device class does not recognise, and the sensor would have no
    statistics at all.
    """
    amps = await _add_charge_control(hass, inverter_entry)
    watts = await _add_charge_control(hass, inverter_entry_watts)

    assert amps.native_unit_of_measurement == CHARGE_LIMIT_UNIT_AMPS
    assert amps.device_class == SensorDeviceClass.CURRENT
    assert amps.suggested_display_precision == 1

    assert watts.native_unit_of_measurement == CHARGE_LIMIT_UNIT_WATTS
    assert watts.device_class == SensorDeviceClass.POWER
    assert watts.suggested_display_precision == 0

    # Either way it is a measurement - that is what earns long-term statistics,
    # and what the text state it replaced could never have.
    for sensor in (amps, watts):
        assert sensor.state_class == SensorStateClass.MEASUREMENT
    # Amps is the default: an entry that never chose (the fixture's own case is
    # explicit only for watts) still gets a coherent unit/class pair.
    assert CONF_CHARGE_LIMIT_UNIT not in inverter_entry.options


async def test_a_watts_register_is_reported_in_watts(
    hass, mock_hub_entry, inverter_entry_watts
):
    """The advice is computed in watts, so a watts register takes it unconverted -
    and the value graphs in watts with no battery voltage involved anywhere."""
    sensor = await _add_charge_control(hass, inverter_entry_watts, register="5000")

    with _accepting_register(hass, maximum=5000) as mock_call, _advice_cycle(
        inverter_entry_watts, 2560.0
    ):
        await _run_site_cycle(hass, mock_hub_entry)
        assert _register_writes(mock_call)[0][0][2]["value"] == 2560.0
        # Second cycle: the inverter has taken it, nothing new is written.
        await _run_site_cycle(hass, mock_hub_entry)

    assert len(_register_writes(mock_call)) == 1
    assert sensor.native_value == 2560.0
    assert sensor.native_unit_of_measurement == CHARGE_LIMIT_UNIT_WATTS
    assert sensor.extra_state_attributes["recommended_value"] == 2560.0
    assert sensor.extra_state_attributes["normal_value"] == 5000.0


async def test_an_unreadable_register_reports_unknown(
    hass, mock_hub_entry, inverter_entry
):
    """No read-back, no value: None (unknown), never a held number and never 0 -
    a 0 A charge limit is a real and very different claim.

    The entity stays available through it. That is the deliberate half of the
    availability decision: the thing that failed is the reading, and the reading
    says so itself, while ``control_state`` still reports what our control is
    doing about it.
    """
    sensor = await _add_charge_control(hass, inverter_entry)

    with _accepting_register(hass), _advice_cycle(inverter_entry, 2560.0):
        await _run_site_cycle(hass, mock_hub_entry)
        assert sensor.native_value == 100.0

        # The Modbus link drops: the number entity goes unavailable.
        hass.states.async_set(CHARGE_TARGET, STATE_UNAVAILABLE)
        await _run_site_cycle(hass, mock_hub_entry)

    assert sensor.native_value is None
    assert sensor.available is True
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_LIMITING


async def test_removing_the_entity_releases_its_worker_slot(
    hass, mock_hub_entry, inverter_entry
):
    """An unloaded inverter entry must stop being driven - otherwise a removed
    entity keeps writing to a register nobody is watching."""
    sensor = await _add_charge_control(hass, inverter_entry)
    workers = hass.data[DOMAIN][SITE_CYCLE_WORKERS][mock_hub_entry.entry_id]
    assert list(workers.values()) == [sensor]

    # What HA's Entity.async_remove() does with the callbacks async_on_remove
    # collected. Reproduced here because this entity was never added to an
    # entity platform, so the real removal path has no platform state to unwind.
    assert sensor._on_remove, "the worker registered no removal callback"
    while sensor._on_remove:
        sensor._on_remove.pop()()

    assert workers == {}
    with patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ) as mock_call, _advice_cycle(inverter_entry, 2560.0):
        await _run_site_cycle(hass, mock_hub_entry)

    assert _register_writes(mock_call) == []


# ── Inverter SOC control: one ceiling, several time-of-use slots ───────
#
# The SOC twin of the block above, and the half these tests exist for is the
# fan-out: on a Deye the "charge up to %" ceiling is not one register but one
# `number` per time-of-use slot, so this control drives a LIST of entities from
# a single recommendation. What is pinned here is the entity-level half - the
# sensor and switch appearing only when slots are configured, the writes going
# out through the real coordinator cycle, and the sensor reporting the ceiling
# being enforced with the per-slot read-backs beside it.
#
# The min()/deadband/pacing contract itself is in dev/tests/test_inverter_control.py.

SOC_SLOTS = ["number.deye_tou_soc_1", "number.deye_tou_soc_2"]
SOC_NORMAL_ENTITY = "input_number.battery_ceiling"


@pytest.fixture
def soc_inverter_entry(mock_hub_entry: MockConfigEntry) -> MockConfigEntry:
    """An inverter entry that drives two SOC slots and no charge register.

    Deliberately no CONF_CHARGE_LIMIT_ENTITY_ID: this is the configuration that
    proves the SOC control does not depend on the charge-rate one being set up,
    which is why it is a site-cycle worker in its own right.
    """
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Deye TOU",
        data={
            CONF_NAME: "Deye TOU",
            CONF_ENTITY_ID: "deye_tou",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_SOC_LIMIT_ENTITY_IDS: list(SOC_SLOTS),
            CONF_CHARGE_CONTROL_INTERVAL: 300,
        },
    )


@pytest.fixture
def soc_inverter_entry_with_normal(mock_hub_entry: MockConfigEntry) -> MockConfigEntry:
    """The same, plus a live normal-ceiling entity the user's automations own."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Deye TOU",
        data={
            CONF_NAME: "Deye TOU",
            CONF_ENTITY_ID: "deye_tou",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_SOC_LIMIT_ENTITY_IDS: list(SOC_SLOTS),
            CONF_SOC_LIMIT_NORMAL_ENTITY_ID: SOC_NORMAL_ENTITY,
            CONF_CHARGE_CONTROL_INTERVAL: 300,
        },
    )


@pytest.fixture
def dual_control_inverter_entry(mock_hub_entry: MockConfigEntry) -> MockConfigEntry:
    """An inverter running BOTH write-controls - the Deye case in full."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Deye Both",
        data={
            CONF_NAME: "Deye Both",
            CONF_ENTITY_ID: "deye_both",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: mock_hub_entry.entry_id,
        },
        options={
            CONF_CHARGE_LIMIT_ENTITY_ID: CHARGE_TARGET,
            CONF_SOC_LIMIT_ENTITY_IDS: list(SOC_SLOTS),
            CONF_CHARGE_CONTROL_INTERVAL: 300,
        },
    )


async def _add_soc_control(hass, inverter_entry, *, armed=True, slots=100, normal=None):
    """Create the SOC-control sensor and let it join its hub's site cycle.

    Registration goes through async_added_to_hass, the production path, so the
    registration itself is under test - as with the charge-control sensor, there
    is no hub coordinator in these tests at all.
    """
    for entity_id in soc_targets(inverter_entry):
        hass.states.async_set(entity_id, str(slots), {"max": 100})
    if normal is not None:
        hass.states.async_set(SOC_NORMAL_ENTITY, str(normal))
    hass.data.setdefault(DOMAIN, {}).setdefault("inverters", {})[
        inverter_entry.entry_id
    ] = {INVERTER_RT_SOC_CONTROL_ENABLED: armed}
    sensor = LoadJugglerInverterSocControlSensor(hass, inverter_entry, "deye_tou")
    await sensor.async_added_to_hass()
    return sensor


def _soc_cycle(inverter_entry):
    """Run the cycle with the engine patched out: these tests are about who
    writes the slots and when - they follow the normal SOC source - not about
    the engine's result."""
    return patch(
        "custom_components.dynamic_ocpp_evse.sensor.run_hub_calculation",
        return_value={"inverters": {inverter_entry.entry_id: {}}},
    )


def _slot_writes(mock_call):
    """(entity_id, value) of every set_value call the cycle made, any domain."""
    return [
        (c[0][2]["entity_id"], c[0][2]["value"])
        for c in mock_call.call_args_list
        if c[0][1] == "set_value"
    ]


def _accepting_slots(hass):
    """Patch the service registry with slots that ACCEPT what we write.

    Without this a bare AsyncMock swallows the write and the slots sit at their
    starting value forever, so the per-slot deadband could never be observed.
    """

    async def _apply(domain, service, data, *args, **kwargs):
        if service == "set_value":
            hass.states.async_set(str(data["entity_id"]), str(data["value"]),
                                  {"max": 100})

    return patch(
        "homeassistant.core.ServiceRegistry.async_call",
        new_callable=AsyncMock,
        side_effect=_apply,
    )


async def test_soc_control_registers_as_its_own_site_cycle_worker(
    hass, mock_hub_entry, soc_inverter_entry
):
    """It has to be its own worker: this entry configures no charge-limit
    register, so there is no charge-control sensor here to ride."""
    sensor = await _add_soc_control(hass, soc_inverter_entry)

    workers = hass.data[DOMAIN][SITE_CYCLE_WORKERS][mock_hub_entry.entry_id]
    assert list(workers.values()) == [sensor]
    assert sensor.should_poll is False
    # Nothing enforced yet, so no value - unknown, not 100, which would be a
    # claim about the slots we are not making.
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_OFF
    assert sensor.extra_state_attributes["seconds_since_write"] is None
    # Its unit and device class match the Recommended Battery Max SOC sensor's,
    # so the recommendation and what was enforced share one axis.
    assert sensor.native_unit_of_measurement == "%"
    assert sensor.device_class == SensorDeviceClass.BATTERY
    assert sensor.state_class == SensorStateClass.MEASUREMENT


async def test_the_site_cycle_writes_every_configured_slot(
    hass, mock_hub_entry, soc_inverter_entry_with_normal
):
    """The fan-out through the real cycle: one normal ceiling, both slots."""
    soc_inverter_entry = soc_inverter_entry_with_normal
    sensor = await _add_soc_control(hass, soc_inverter_entry, normal=70)

    with _accepting_slots(hass) as mock_call, _soc_cycle(soc_inverter_entry):
        await _run_site_cycle(hass, mock_hub_entry)

        assert _slot_writes(mock_call) == [(eid, 70.0) for eid in SOC_SLOTS]
        # The state is what is being enforced - the normal ceiling itself, so
        # the control is idle (nothing is held below what its owner asked for).
        assert sensor.native_value == 70.0
        attributes = sensor.extra_state_attributes
        assert attributes["control_state"] == CONTROL_STATE_IDLE
        assert "recommended_value" not in attributes
        assert attributes["normal_value"] == 70.0
        # Read BEFORE the write, so these are what the inverter last reported.
        assert attributes["slot_values"] == {eid: 100.0 for eid in SOC_SLOTS}
        assert attributes["seconds_since_write"] == 0

        # The slots took the 70. The next cycle is paced out AND every slot is
        # inside the deadband, so nothing is written and the read-backs move.
        await _run_site_cycle(hass, mock_hub_entry)

    assert _slot_writes(mock_call) == [(eid, 70.0) for eid in SOC_SLOTS]
    assert sensor.extra_state_attributes["slot_values"] == {
        eid: 70.0 for eid in SOC_SLOTS
    }
    assert sensor.native_value == 70.0


async def test_nothing_is_written_while_the_soc_switch_is_off(
    hass, mock_hub_entry, soc_inverter_entry
):
    """Default off, checked per call - a faster cadence cannot leak a write."""
    sensor = await _add_soc_control(hass, soc_inverter_entry, armed=False)

    with _accepting_slots(hass) as mock_call, _soc_cycle(soc_inverter_entry):
        for _ in range(5):
            await _run_site_cycle(hass, mock_hub_entry)

    assert _slot_writes(mock_call) == []
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_OFF
    # The slots are still read while disarmed, so the attribute keeps reporting
    # what their owner has them at.
    assert sensor.extra_state_attributes["slot_values"] == {
        eid: 100.0 for eid in SOC_SLOTS
    }


async def test_the_slots_follow_the_normal_entity(
    hass, mock_hub_entry, soc_inverter_entry_with_normal
):
    """The normal entity owns the ceiling: an owner asking for 80 gets 80."""
    soc_inverter_entry = soc_inverter_entry_with_normal
    sensor = await _add_soc_control(hass, soc_inverter_entry, normal=80)

    with _accepting_slots(hass) as mock_call, _soc_cycle(soc_inverter_entry):
        await _run_site_cycle(hass, mock_hub_entry)

    assert _slot_writes(mock_call) == [(eid, 80.0) for eid in SOC_SLOTS]
    assert sensor.native_value == 80.0
    # Holding the owner's own ceiling is idle, not limiting.
    assert sensor.extra_state_attributes["control_state"] == CONTROL_STATE_IDLE
    assert sensor.extra_state_attributes["normal_entity"] == SOC_NORMAL_ENTITY


async def test_an_unreadable_normal_entity_defers_the_writes(
    hass, mock_hub_entry, soc_inverter_entry_with_normal
):
    """We never invent somebody else's setting: with the normal ceiling
    unavailable the cycle writes nothing and reports no enforced value."""
    soc_inverter_entry = soc_inverter_entry_with_normal
    sensor = await _add_soc_control(hass, soc_inverter_entry, normal=80)
    hass.states.async_set(SOC_NORMAL_ENTITY, STATE_UNAVAILABLE)

    with _accepting_slots(hass) as mock_call, _soc_cycle(soc_inverter_entry):
        await _run_site_cycle(hass, mock_hub_entry)

    assert _slot_writes(mock_call) == []
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["normal_value"] is None
    # The slots themselves are still reported - only the ceiling is unknown.
    assert sensor.extra_state_attributes["slot_values"] == {
        eid: 100.0 for eid in SOC_SLOTS
    }


async def test_an_unreadable_slot_is_skipped_and_its_sibling_is_written(
    hass, mock_hub_entry, soc_inverter_entry_with_normal
):
    """One dead slot degrades this to partial control, not to none."""
    soc_inverter_entry = soc_inverter_entry_with_normal
    sensor = await _add_soc_control(hass, soc_inverter_entry, normal=70)
    hass.states.async_set(SOC_SLOTS[0], STATE_UNAVAILABLE)

    with _accepting_slots(hass) as mock_call, _soc_cycle(soc_inverter_entry):
        await _run_site_cycle(hass, mock_hub_entry)

    assert _slot_writes(mock_call) == [(SOC_SLOTS[1], 70.0)]
    # And the attribute says which one is missing, so it is diagnosable without
    # reading the log.
    assert sensor.extra_state_attributes["slot_values"] == {
        SOC_SLOTS[0]: None,
        SOC_SLOTS[1]: 100.0,
    }


async def test_the_soc_sensor_goes_unavailable_with_a_dead_site_cycle(
    hass, mock_hub_entry, soc_inverter_entry
):
    """Unlike the charge-control sensor beside it. That one measures a device
    register, which stays true while nobody writes it; this one reports our own
    intention, which only exists while the cycle computing it runs."""
    sensor = await _add_soc_control(hass, soc_inverter_entry)

    # Before any cycle there is no publication to be fresh.
    assert sensor.available is False

    with _accepting_slots(hass), _soc_cycle(soc_inverter_entry):
        await _run_site_cycle(hass, mock_hub_entry)

    assert sensor.available is True


async def test_soc_update_entity_refreshes_without_writing(
    hass, mock_hub_entry, soc_inverter_entry_with_normal
):
    """``homeassistant.update_entity`` must not become a second writer on the
    slots, at whatever rate an automation calls it."""
    soc_inverter_entry = soc_inverter_entry_with_normal
    sensor = await _add_soc_control(hass, soc_inverter_entry, normal=70)

    with _accepting_slots(hass), _soc_cycle(soc_inverter_entry):
        await _run_site_cycle(hass, mock_hub_entry)

    with patch(
        "homeassistant.core.ServiceRegistry.async_call", new_callable=AsyncMock
    ) as mock_call:
        for _ in range(10):
            await sensor.async_update()

    assert _slot_writes(mock_call) == []
    assert sensor.native_value == 70.0


async def test_removing_the_soc_sensor_releases_its_worker_slot(
    hass, mock_hub_entry, soc_inverter_entry
):
    """An unloaded inverter entry must stop being driven."""
    sensor = await _add_soc_control(hass, soc_inverter_entry)
    workers = hass.data[DOMAIN][SITE_CYCLE_WORKERS][mock_hub_entry.entry_id]
    assert list(workers.values()) == [sensor]

    assert sensor._on_remove, "the worker registered no removal callback"
    while sensor._on_remove:
        sensor._on_remove.pop()()

    assert workers == {}
    with _accepting_slots(hass) as mock_call, _soc_cycle(soc_inverter_entry):
        await _run_site_cycle(hass, mock_hub_entry)

    assert _slot_writes(mock_call) == []


async def test_a_missing_normal_source_raises_a_repair_after_ten_minutes(
    hass, soc_inverter_entry_with_normal
):
    """The configured Normal SOC ceiling source that does not exist at all (not
    merely unavailable) raises ``soc_source_missing_<entry>`` once it has been
    absent for SOC_SOURCE_MISSING_S, and the issue goes when the entity exists."""
    from homeassistant.helpers import issue_registry as ir
    from custom_components.dynamic_ocpp_evse.control.inverter import (
        SOC_SOURCE_MISSING_S,
        send_inverter_soc_limit,
    )

    entry = soc_inverter_entry_with_normal
    await _add_soc_control(hass, entry)  # no normal entity state: it is missing
    issue_id = f"soc_source_missing_{entry.entry_id}"
    registry = ir.async_get(hass)

    await send_inverter_soc_limit(hass, entry, 1000.0)
    assert registry.async_get_issue(DOMAIN, issue_id) is None

    await send_inverter_soc_limit(hass, entry, 1000.0 + SOC_SOURCE_MISSING_S - 1)
    assert registry.async_get_issue(DOMAIN, issue_id) is None

    await send_inverter_soc_limit(hass, entry, 1000.0 + SOC_SOURCE_MISSING_S)
    assert registry.async_get_issue(DOMAIN, issue_id) is not None

    hass.states.async_set(SOC_NORMAL_ENTITY, "80")
    await send_inverter_soc_limit(hass, entry, 1000.0 + SOC_SOURCE_MISSING_S + 10)
    assert registry.async_get_issue(DOMAIN, issue_id) is None


# ── Platform gating: each control's entities need its own target ───────


async def test_the_soc_entities_exist_only_when_slots_are_configured(
    hass, mock_hub_entry, inverter_entry, soc_inverter_entry, dual_control_inverter_entry
):
    """The two write-controls gate independently. The charge-rate entry gets a
    Charge Control sensor and no SOC one; the TOU entry the reverse; an inverter
    running both gets both, each driving its own control."""
    from custom_components.dynamic_ocpp_evse.sensor import (
        async_setup_entry as sensor_setup,
    )

    async def _created(entry):
        added = []
        await sensor_setup(hass, entry, lambda entities, *a, **kw: added.extend(entities))
        return {type(e).__name__ for e in added}

    charge_side = await _created(inverter_entry)
    assert "LoadJugglerInverterChargeControlSensor" in charge_side
    assert "LoadJugglerInverterSocControlSensor" not in charge_side

    soc_side = await _created(soc_inverter_entry)
    assert "LoadJugglerInverterSocControlSensor" in soc_side
    assert "LoadJugglerInverterChargeControlSensor" not in soc_side

    both = await _created(dual_control_inverter_entry)
    assert {
        "LoadJugglerInverterChargeControlSensor",
        "LoadJugglerInverterSocControlSensor",
    } <= both


async def test_the_soc_switch_appears_only_when_slots_are_configured(
    hass, mock_hub_entry, inverter_entry, soc_inverter_entry, dual_control_inverter_entry
):
    """Same gate on the switch platform - an opt-in with nothing to write to
    would be a lie, and the two switches are independent."""
    from custom_components.dynamic_ocpp_evse.switch import (
        async_setup_entry as switch_setup,
    )

    async def _created(entry):
        added = []
        await switch_setup(hass, entry, lambda entities, *a, **kw: added.extend(entities))
        return {type(e).__name__ for e in added}

    assert await _created(inverter_entry) == {"BatteryChargeControlSwitch"}
    assert await _created(soc_inverter_entry) == {"BatterySocControlSwitch"}
    # Both configured on one inverter: both switches, armed separately.
    assert await _created(dual_control_inverter_entry) == {
        "BatteryChargeControlSwitch",
        "BatterySocControlSwitch",
    }


# ── The connector-status sensor is resolved, not composed ──────────────


def _renamed_status_sensor(hass, charge_point_id, object_id):
    """An ocpp charge point whose status sensor was renamed by the user."""
    ocpp_entry = MockConfigEntry(domain="ocpp", title="OCPP")
    ocpp_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=ocpp_entry.entry_id,
        identifiers={("ocpp", charge_point_id)},
        name=charge_point_id,
    )
    return (
        er.async_get(hass)
        .async_get_or_create(
            "sensor",
            "ocpp",
            f"ocpp.{charge_point_id}.status_connector.sensor",
            suggested_object_id=object_id,
            original_name="Status Connector",
            config_entry=ocpp_entry,
            device_id=device.id,
        )
        .entity_id
    )


async def test_engine_reads_the_resolved_connector_status_entity(
    hass, mock_hub_entry, mock_charger_entry, setup_domain_data
):
    """The whole point of the fix, end to end through the load builder.

    The composed ``sensor.wallbox_1_status_connector`` exists and says
    "Available"; the charger's REAL status sensor was renamed and says
    "Charging". Reading the wrong one strands a charging car at 0 A.
    """
    from custom_components.dynamic_ocpp_evse.engine.load_builders import (
        _build_evse_load,
    )

    mock_charger_entry.add_to_hass(hass)
    renamed = _renamed_status_sensor(hass, "device_wallbox_1", "garage_wallbox_state")
    hass.states.async_set(renamed, "Charging")
    hass.states.async_set("sensor.wallbox_1_status_connector", "Available")

    load = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)

    assert load.connector_status == "Charging"

    # And the entity the command layer checks (control/ocpp.py, compliance)
    # is the same one, off the same cached resolution.
    sensor = LoadJugglerDeviceSensor(
        hass, mock_charger_entry, mock_hub_entry, "Wallbox", "wallbox_1"
    )
    assert sensor._connector_status_entity == renamed == "sensor.garage_wallbox_state"


async def test_an_empty_connector_reports_no_draw_however_stale_its_meter(
    hass, mock_hub_entry, mock_charger_entry, setup_domain_data
):
    """A charger with no car cannot be drawing current.

    Chargers commonly stop sending MeterValues when a session ends, and Home
    Assistant holds the last state, so `current_import` freezes at whatever the
    car was taking. Live on the SE17K Elvi (2026-09-11): 13.2 A reported into
    an empty connector for hours, which the loads-off reconstruction then added
    back - grid headroom read the whole breaker, a solar pool appeared on a
    phase that had none, and household clamped at 0.
    """
    from custom_components.dynamic_ocpp_evse.engine.load_builders import (
        _build_evse_load,
    )

    mock_charger_entry.add_to_hass(hass)
    hass.states.async_set("sensor.wallbox_1_status_connector", "Available")
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "13.2",
        {"device_class": "current", "unit_of_measurement": "A"},
    )

    load = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)

    assert load.connector_status == "Available"
    assert load.l1_current == 0.0, f"stale meter believed: {load.l1_current} A"
    assert load.l2_current == 0.0
    assert load.l3_current == 0.0


async def test_a_plugged_in_charger_keeps_its_measured_draw(
    hass, mock_hub_entry, mock_charger_entry, setup_domain_data
):
    """The mirror, and the reason the guard keys on "Available" alone.

    Every other status may have a car behind it, including the ones that mean
    trouble - so only OCPP's own word for an empty connector zeroes the draw.
    An unreadable status is NOT evidence of no car; inventing a zero there
    would repeat the grid-CT mistake in the other direction.
    """
    from custom_components.dynamic_ocpp_evse.engine.load_builders import (
        _build_evse_load,
    )

    mock_charger_entry.add_to_hass(hass)
    for status in ("Charging", "SuspendedEV", "Finishing", "unavailable"):
        hass.states.async_set("sensor.wallbox_1_status_connector", status)
        hass.states.async_set(
            "sensor.wallbox_1_current_import", "13.2",
            {"device_class": "current", "unit_of_measurement": "A"},
        )
        load = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
        assert load.l1_current == 13.2, (
            f"status {status!r} must keep its measured draw, got {load.l1_current}"
        )


async def test_composed_status_name_still_used_without_a_registry_entry(
    hass, mock_hub_entry, mock_charger_entry, setup_domain_data
):
    """Template-sensor sites keep working - nothing to classify, so guess."""
    from custom_components.dynamic_ocpp_evse.engine.load_builders import (
        _build_evse_load,
    )

    mock_charger_entry.add_to_hass(hass)
    hass.states.async_set("sensor.wallbox_1_status_connector", "SuspendedEV")

    load = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)

    assert load.connector_status == "SuspendedEV"


async def test_a_finished_car_stops_getting_profiles_even_though_the_entity_says_suspended(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
    mock_call,
):
    """The engine's verdict reaches the actuator, not just the allocator.

    When a car finishes charging the connector sits in SuspendedEV - plugged
    in, drawing nothing - and after SUSPENDED_EV_IDLE_TIMEOUT the engine
    rewrites the load's status to "Finishing" so the session counts as over.
    That rewrite lived only on the engine's LoadContext while the dispatch
    guard re-read the ENTITY, which still says SuspendedEV, so a 0 A profile
    went out on every command interval for as long as the car stayed plugged
    in. On the SE17K Elvi that produced "Set charging profile failed with
    response Exception", repeatedly, always after a car finished.
    """
    import time

    # A finished car: still plugged (SuspendedEV), drawing nothing. BOTH halves
    # matter - the engine's substitution gates on the status AND on the draw
    # being under 1 A, so the fixture's 10 A charger has to go quiet too or the
    # session never counts as over.
    hass.states.async_set(
        "sensor.wallbox_1_status_connector", "SuspendedEV"
    )
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "0.0",
        {"device_class": "current", "unit_of_measurement": "A",
         "l1_current": 0.0, "l2_current": 0.0, "l3_current": 0.0},
    )
    # The phase CT loses the charger's share with it, or the site reads a
    # household that is not there.
    hass.states.async_set(
        "sensor.phase_a_current", "-5.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )

    # Backdate the idle marker past the timeout, which is what the engine keys
    # its substitution on. Reaching into load_rt is how the harness would see
    # it after a real minute of SuspendedEV.
    load_rt = (
        hass.data.setdefault(DOMAIN, {})
        .setdefault("loads", {})
        .setdefault(mock_charger_entry.entry_id, {})
    )
    load_rt["_suspended_ev_since"] = time.monotonic() - 600

    hub_data = await _run_site_cycle(hass, mock_hub_entry, charger_sensor)

    ocpp_calls = [
        c for c in mock_call.call_args_list
        if c[0][0] == "ocpp" and c[0][1] == "set_charge_rate"
    ]

    # The entity still disagrees, which is the whole point of the test.
    assert hass.states.get("sensor.wallbox_1_status_connector").state == (
        "SuspendedEV"
    )
    # Nothing was written to the charger.
    assert ocpp_calls == [], (
        "a session the engine has closed must get no more profiles: "
        f"{len(ocpp_calls)} sent"
    )

    # And the engine half, asserted directly rather than through the published
    # hub_data - `_run_site_cycle` returns the TRIMMED result and per-load
    # dicts are not republished (the load processors receive the raw one).
    from custom_components.dynamic_ocpp_evse.engine.load_builders import (
        _build_evse_load,
    )

    load_rt["_suspended_ev_since"] = time.monotonic() - 600
    rebuilt = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert rebuilt.connector_status == "Finishing", (
        "the engine substitutes Finishing once SuspendedEV has been idle past "
        f"the timeout, got {rebuilt.connector_status}"
    )


async def test_our_own_hold_keeps_a_finished_car_out_of_the_share(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
):
    """JUG-44, the third site 2026-11-20 19:40: a charger we held at 0 A
    (SuspendedEVSE, here a phase switch's pause) whose car had finished kept
    half of the Shared pool. The car-idle marker now outlives our hold; a hold
    that starts with no marker (the car was charging) keeps the charger active."""
    import time

    from custom_components.dynamic_ocpp_evse.engine.load_builders import (
        _build_evse_load,
    )

    hass.states.async_set("sensor.wallbox_1_status_connector", "SuspendedEVSE")
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "0.0",
        {"device_class": "current", "unit_of_measurement": "A",
         "l1_current": 0.0, "l2_current": 0.0, "l3_current": 0.0},
    )
    load_rt = (
        hass.data.setdefault(DOMAIN, {})
        .setdefault("loads", {})
        .setdefault(mock_charger_entry.entry_id, {})
    )
    # held while charging: no idle marker, still wants power
    load_rt.pop("_suspended_ev_since", None)
    held = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert held.connector_status == "SuspendedEVSE"
    assert "_suspended_ev_since" not in load_rt
    # held after the car had sat idle (SuspendedEV, 0 A) past the timeout
    load_rt["_suspended_ev_since"] = time.monotonic() - 600
    finished = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert finished.connector_status == "Finishing"
    # the car draws again: the marker goes
    hass.states.async_set("sensor.wallbox_1_status_connector", "Charging")
    _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert "_suspended_ev_since" not in load_rt


async def test_a_charger_gone_offline_mid_charge_is_booked_at_its_maximum_for_a_while(
    hass,
    mock_hub_entry,
    mock_charger_entry,
    charger_sensor,
):
    """JUG-45, the third site 2026-11-20 19:34: Nova rebooted mid-charge and for
    20 s charged at its own default (16 A on three phases) while its unavailable
    status read as no car, so the other charger was paused. Unavailable within
    EVSE_OFFLINE_HOLD_S of Charging, it is booked at its maximum on its legs;
    later, or with no charge before, unavailable stays inactive."""
    import time

    from custom_components.dynamic_ocpp_evse.calculations.models import is_inactive_status
    from custom_components.dynamic_ocpp_evse.const import EVSE_OFFLINE_HOLD_S
    from custom_components.dynamic_ocpp_evse.engine.load_builders import (
        _build_evse_load,
    )

    load_rt = (
        hass.data.setdefault(DOMAIN, {})
        .setdefault("loads", {})
        .setdefault(mock_charger_entry.entry_id, {})
    )
    hass.states.async_set("sensor.wallbox_1_status_connector", "Charging")
    _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert "_charging_seen_at" in load_rt

    # off OCPP: the status and its meter go unavailable together
    hass.states.async_set("sensor.wallbox_1_status_connector", "unavailable")
    hass.states.async_set("sensor.wallbox_1_current_import", "unavailable")
    held = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert held.connector_status == "Charging"
    assert held.l1_current == held.l2_current == held.l3_current == held.max_current > 0
    assert held.draw_settled and not held.unmetered
    # a meter that still reads is believed (test_a_plugged_in_charger_keeps_its_measured_draw)
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "13.2",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    metered = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert metered.connector_status == "Charging" and metered.l1_current == 13.2
    hass.states.async_set("sensor.wallbox_1_current_import", "unavailable")

    # past the hold: an offline charger draws nothing as far as we know
    load_rt["_charging_seen_at"] = time.monotonic() - EVSE_OFFLINE_HOLD_S - 1
    gone = _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1)
    assert is_inactive_status(gone.connector_status)

    # never seen charging: no hold either
    load_rt.pop("_charging_seen_at")
    assert is_inactive_status(
        _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1).connector_status
    )


# ── The Excess verdict counts only the rate the battery MAY take ───────
#
# The engine half of the narrowing. The charge control publishes what it is
# holding a member's register at (INVERTER_RT_ENFORCED_CHARGE_W, written by
# control/inverter.py and covered in dev/tests/test_inverter_control.py); the
# fleet read picks it up per member, and the Excess verdict's battery allowance
# becomes the sum of the PERMITTED rates instead of the nameplate ones.
#
# One cycle behind by nature: the register write is a site-cycle worker that runs
# after the result is published, so a cycle can only know what the previous
# cycle's write enforced. That is what these drive - the runtime dict as the
# hand-off, and the published excess_margin_power as the visible consequence.

CLIP_EXPORT_LIMIT = 9200.0  # W - the site's hard export limit
CLIP_EXPORT_A = 40.0  # A on phase A = 9200 W leaving the site
CLIP_THRESHOLD = CLIP_EXPORT_LIMIT - 500.0  # the default trigger margin below it
ENFORCING_NAMEPLATE = 10000.0
ADVICE_ONLY_NAMEPLATE = 4000.0
ENFORCED_RATE = 6500.0


@pytest.fixture
def clipping_hub() -> MockConfigEntry:
    """A one-phase hub with an export limit and no battery of its own.

    No hub-level battery fields on purpose: every battery belongs to an inverter
    entry here, so the fleet is exactly the two members below and each one's
    share of the allowance is attributable.
    """
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title="Clipping Hub",
        data={
            CONF_NAME: "Clipping Hub",
            CONF_ENTITY_ID: "clipping_hub",
            ENTRY_TYPE: ENTRY_TYPE_HUB,
        },
        options={
            CONF_PHASE_A_CURRENT_ENTITY_ID: "sensor.clip_phase_a",
            CONF_MAIN_BREAKER_RATING: 63,
            CONF_PHASE_VOLTAGE: 230,
            CONF_GRID_EXPORT_LIMIT: CLIP_EXPORT_LIMIT,
        },
    )


def _battery_inverter(hub, title, entity_id, charge_cap):
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        title=title,
        data={
            CONF_NAME: title,
            CONF_ENTITY_ID: entity_id,
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: hub.entry_id,
        },
        options={
            CONF_BATTERY_SOC_ENTITY_ID: f"sensor.{entity_id}_soc",
            CONF_BATTERY_POWER_ENTITY_ID: f"sensor.{entity_id}_power",
            CONF_BATTERY_MAX_CHARGE_POWER: charge_cap,
            CONF_BATTERY_MAX_DISCHARGE_POWER: charge_cap,
        },
    )


def _clipping_site_states(hass, enforcing, advice_only):
    """Midday: 9.2 kW leaving the site, both batteries pinned at their own rate.

    The enforcing member is charging at the 6.5 kW its register is being held to,
    the advice-only one at its full 4 kW plate - so the site is placing every watt
    it can, which is exactly the state the verdict has to recognise.
    """
    hass.states.async_set(
        "sensor.clip_phase_a", str(-CLIP_EXPORT_A),
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    for entry, power in ((enforcing, -ENFORCED_RATE), (advice_only, -ADVICE_ONLY_NAMEPLATE)):
        name = entry.data[CONF_ENTITY_ID]
        hass.states.async_set(
            f"sensor.{name}_soc", "70",
            {"device_class": "battery", "unit_of_measurement": "%"},
        )
        hass.states.async_set(
            f"sensor.{name}_power", str(power),
            {"device_class": "power", "unit_of_measurement": "W"},
        )


@pytest.fixture
def clipping_fleet(hass, clipping_hub):
    """The hub, its two battery inverters and the runtime buckets, wired up."""
    enforcing = _battery_inverter(
        clipping_hub, "Enforcing Hybrid", "enforcing", ENFORCING_NAMEPLATE
    )
    advice_only = _battery_inverter(
        clipping_hub, "Advice Only Hybrid", "advice_only", ADVICE_ONLY_NAMEPLATE
    )
    for entry in (clipping_hub, enforcing, advice_only):
        entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        "hubs": {clipping_hub.entry_id: {"entry": clipping_hub, "loads": []}},
        "loads": {},
        "load_allocations": {},
        "inverters": {enforcing.entry_id: {}, advice_only.entry_id: {}},
    }
    _clipping_site_states(hass, enforcing, advice_only)
    return clipping_hub, enforcing, advice_only


async def test_the_enforced_rate_round_trips_from_the_runtime_into_the_verdict(
    hass, clipping_fleet
):
    """The hand-off, end to end.

    Cycle one: nothing is being held back, so the allowance is the two nameplate
    rates (14 kW) and the site - placing 9.2 kW of export plus 10.5 kW of
    charging - reads 3 kW short of Excess. That is the bug: a clipping window
    reported as a site with room to spare.

    Cycle two: the charge control has written its limit and recorded the 6.5 kW
    it is holding the enforcing member to. The allowance becomes the 10.5 kW the
    two batteries may actually take, and the same readings read +500 W - the
    watts the site is genuinely placing beyond the Excess threshold.
    """
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, enforcing, _advice_only = clipping_fleet

    nameplate = run_hub_calculation(hass, hub)["excess_margin_power"]
    assert nameplate == pytest.approx(
        CLIP_EXPORT_LIMIT
        + ENFORCED_RATE
        + ADVICE_ONLY_NAMEPLATE
        - (CLIP_THRESHOLD + ENFORCING_NAMEPLATE + ADVICE_ONLY_NAMEPLATE),
        abs=1.0,
    )
    assert nameplate < 0

    hass.data[DOMAIN]["inverters"][enforcing.entry_id][
        INVERTER_RT_ENFORCED_CHARGE_W
    ] = ENFORCED_RATE

    enforced = run_hub_calculation(hass, hub)["excess_margin_power"]

    # Only the enforcing member's share narrowed: the whole difference is the
    # 3.5 kW its register is forbidding, and the advice-only member's 4 kW plate
    # is still counted in full.
    assert enforced - nameplate == pytest.approx(
        ENFORCING_NAMEPLATE - ENFORCED_RATE, abs=1.0
    )
    assert enforced == pytest.approx(500.0, abs=1.0)
    assert enforced > 0


async def test_an_advice_only_fleet_keeps_its_nameplate_allowance(
    hass, clipping_fleet
):
    """Neither switch armed: nothing is written to either inverter, so both
    batteries really do still charge at their plate rate. Narrowing on the mere
    existence of a forecast advice would report an allowance the site does not
    have and engage Excess against a battery still free to absorb."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, enforcing, advice_only = clipping_fleet
    # What an unarmed control leaves behind: the runtime bucket exists (its
    # sensor is running) and says nothing is being held back.
    for entry in (enforcing, advice_only):
        hass.data[DOMAIN]["inverters"][entry.entry_id][
            INVERTER_RT_ENFORCED_CHARGE_W
        ] = None

    result = run_hub_calculation(hass, hub)

    assert result["excess_margin_power"] == pytest.approx(-3000.0, abs=1.0)


async def test_a_released_limit_hands_the_nameplate_allowance_back(
    hass, clipping_fleet
):
    """Evening: the forecast releases, the control restores full rate and clears
    what it was enforcing. The allowance must widen again in the same cycle the
    battery is free - a narrowing that outlived the limit would hold Excess on
    against a battery with real headroom."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, enforcing, _advice_only = clipping_fleet
    rt = hass.data[DOMAIN]["inverters"][enforcing.entry_id]

    rt[INVERTER_RT_ENFORCED_CHARGE_W] = ENFORCED_RATE
    assert run_hub_calculation(hass, hub)["excess_margin_power"] > 0

    rt[INVERTER_RT_ENFORCED_CHARGE_W] = None
    assert run_hub_calculation(hass, hub)["excess_margin_power"] < 0


# --- Inverter sensor definitions --------------------------------------------
#
# A definition could name a data_key nothing publishes, or miss a translation,
# and only a real install would notice - so both tables are round-tripped.


def _inverter_defn_sensors(hass, inverter_entry):
    from custom_components.dynamic_ocpp_evse.entities.inverter import (
        INVERTER_SENSOR_DEFINITIONS,
        LoadJugglerInverterDataSensor,
    )

    return INVERTER_SENSOR_DEFINITIONS, [
        LoadJugglerInverterDataSensor(hass, inverter_entry, "test_inv", defn)
        for defn in INVERTER_SENSOR_DEFINITIONS
    ]


async def test_inverter_data_sensors_initialize(hass: HomeAssistant):
    """Every definition builds a sensor whose properties come from it.

    Constructing them is itself the assertion for a definition missing a key
    the constructor indexes - which is exactly how a `%s` sensor with no
    device_class would have failed before that lookup became optional.
    """
    hub, inverter, _rt = _no_clip_rig(hass, "invdefn", soc=90)
    defns, sensors = _inverter_defn_sensors(hass, inverter)

    assert len(sensors) == len(defns)
    for sensor, defn in zip(sensors, defns):
        assert sensor.native_value is None  # nothing published yet
        assert sensor.native_unit_of_measurement == defn.native_unit_of_measurement
        assert sensor.device_class == defn.device_class
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        # The key (unique_id suffix) doubles as the translation key, so it must
        # be the stable identifier in both places.
        assert sensor.unique_id == f"test_inv_{defn.key}"
        assert sensor.translation_key == defn.key


async def test_every_inverter_sensor_has_a_name_translation(hass: HomeAssistant):
    """A sensor whose translation key is missing shows the raw key as its name
    in every language - cosmetic, invisible in tests, and permanent."""
    import json
    from pathlib import Path

    root = Path("custom_components/dynamic_ocpp_evse")
    hub, inverter, _rt = _no_clip_rig(hass, "invtrans", soc=90)
    defns, _sensors = _inverter_defn_sensors(hass, inverter)

    for name in ("translations/en.json", "translations/sl.json"):
        names = json.loads((root / name).read_text())["entity"]["sensor"]
        for defn in defns:
            key = defn.key
            assert key in names, f"{name} has no entity.sensor.{key}"
            assert names[key].get("name"), f"{name}: {key} has no name"


async def test_every_inverter_sensor_key_is_published_by_the_engine(
    hass: HomeAssistant,
):
    """A definition naming a data_key the engine never publishes reads unknown
    for ever - the sensor exists, is available, and says nothing.

    Run on a rig with an export limit and a battery SOC entity, so the charge
    advice is genuinely produced rather than skipped.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, _rt = _no_clip_rig(hass, "invkeys", soc=95, solar_w=4000.0)

    with freeze_time("2026-08-25 09:30:00+00:00"):
        run_hub_calculation(hass, hub)
        result = run_hub_calculation(hass, hub)

    own = result["inverters"][inverter.entry_id]
    defns, _sensors = _inverter_defn_sensors(hass, inverter)
    missing = [d.data_key for d in defns if d.data_key not in own]
    assert not missing, f"defined but never published: {missing}"


async def test_every_hub_sensor_key_is_published_by_the_engine(hass: HomeAssistant):
    """The same contract for the hub table. It had a properties round-trip but
    nothing tying a definition to a key the producer actually emits."""
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, _rt = _no_clip_rig(hass, "hubkeys", soc=95, solar_w=4000.0)

    with freeze_time("2026-08-25 09:30:00+00:00"):
        run_hub_calculation(hass, hub)
        result = run_hub_calculation(hass, hub)

    missing = [
        d.data_key
        for d in HUB_SENSOR_DEFINITIONS
        if d.data_key not in result
    ]
    assert not missing, f"defined but never published: {missing}"


# --- SOC limit semantics: a write-side flag that never disturbs the read ------
#
# The flag says what the fan-out may WRITE into the slot registers (a floor
# register must never receive a lowered ceiling - the inverter would read it as
# a grid-charge target). It says nothing about where the pack should go: a Deye
# whose slot value doubles as the owner's charge target points the ceiling
# source at the slot, the reserve is carved below that number, and the band
# above it stays the export-holding buffer the engaged feedback fills. A floor
# whose value is NOT the target leaves the source unset - anchoring at 100% is
# that knob's job, not this flag's.


async def test_floor_semantics_does_not_disturb_the_destination_read(
    hass: HomeAssistant,
):
    """Declaring the entities a FLOOR changes nothing about the read side: the
    configured source is still the destination and a pack above it yields -
    identical to ceiling semantics."""
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_SOC_LIMIT_SEMANTICS,
        SOC_LIMIT_SEMANTICS_FLOOR,
    )
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, _rt = _no_clip_rig(hass, "floorsem", soc=93)
    # The source reads 90 - on this inverter a floor whose value is also the
    # owner's charge target, so it is the destination all the same.
    hass.states.async_set("number.dst_normal", "90", {"unit_of_measurement": "%"})
    hass.config_entries.async_update_entry(
        inverter,
        options={**inverter.options,
                 CONF_SOC_LIMIT_SEMANTICS: SOC_LIMIT_SEMANTICS_FLOOR},
    )

    with freeze_time("2026-08-25 09:30:00+00:00"):
        result = run_hub_calculation(hass, hub)

    own = result["inverters"][inverter.entry_id]
    # Same numbers the ceiling test below asserts: the flag is invisible here.
    assert own["forecast_charge_limiting"] is True
    assert own["forecast_charge_limit_w"] == 0


async def test_ceiling_semantics_still_reads_the_destination(hass: HomeAssistant):
    """The default is unchanged: an inverter that really does stop charging at
    the configured number keeps its destination, and a pack above it yields."""
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub, inverter, _rt = _no_clip_rig(hass, "ceilsem", soc=93)
    hass.states.async_set("number.dst_normal", "90", {"unit_of_measurement": "%"})

    with freeze_time("2026-08-25 09:30:00+00:00"):
        result = run_hub_calculation(hass, hub)

    own = result["inverters"][inverter.entry_id]
    assert own["forecast_charge_limiting"] is True
    assert own["forecast_charge_limit_w"] == 0


# --- A PV-only inverter carries no battery, whatever its options say ----------
#
# The inverter form saves *Battery max charge power* at its 5000 W default even
# on an entry with no battery entity. Live (2026-09-03), that phantom took 53 %
# of the charge-limit advice - 4500 W Deye against a 5000 W SolarEdge default -
# so the register sat at 5 A while the inverter curtailed 500 W, and the same
# 5 kW widened the Excess allowance. The reader now hands the fleet None for
# every battery figure of a member without a battery entity.


def _pv_only_inverter(hub, slug):
    """A string inverter with a PV sensor and the form's battery defaults left
    behind in its options - no SOC, no battery power."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=4,
        title=f"PV Only {slug}",
        data={
            CONF_NAME: f"PV Only {slug}",
            CONF_ENTITY_ID: f"pv_only_{slug}",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: hub.entry_id,
        },
        options={
            CONF_SOLAR_PRODUCTION_ENTITY_ID: "sensor.pv_only_production",
            CONF_BATTERY_MAX_CHARGE_POWER: 5000,
            CONF_BATTERY_MAX_DISCHARGE_POWER: 5000,
        },
    )


async def test_a_pv_only_inverter_takes_no_share_of_the_battery_advice(hass):
    """Two inverters on one hub: a 5 kW hybrid parked at its 95 % destination
    and a PV-only array whose options still carry the 5000 W battery defaults.

    Meter pinned at the 5 kW export limit with the pack taking 500 W, so the
    engaged feedback asks for 500 + (5000 − 4500) = 1000 W. Split by charge cap
    over a fleet that wrongly counts the array, the hybrid was advised 500 W;
    it must be advised the whole 1000 W. And the Excess allowance is the
    hybrid's 5 kW nameplate alone (advice-only, nothing enforced): export 5000
    + charging 500 against the 4500 W trigger plus 5000 W of battery is
    −4000 W of margin, not the −9000 W a phantom second battery reads.
    """
    from freezegun import freeze_time
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = _destination_hub("pvonly")
    hybrid = _destination_inverter(hass, hub, "pvonly", "number.dst_normal")
    array = _pv_only_inverter(hub, "pvonly")
    for entry in (hybrid, array):
        entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": []}},
        "loads": {},
        "load_allocations": {},
        "inverters": {},
    }
    _set_destination_states(hass, soc=95, normal="95")
    # Export pinned at the 5 kW limit: 5000 / 230 A leaving on the one phase.
    hass.states.async_set(
        "sensor.dst_phase_a", str(-5000.0 / 230.0),
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    hass.states.async_set(
        "sensor.pv_only_production", "3000",
        {"device_class": "power", "unit_of_measurement": "W"},
    )

    with freeze_time("2026-08-14 08:00:00+00:00"):
        result = run_hub_calculation(hass, hub)

    own = result["inverters"][hybrid.entry_id]
    assert own["forecast_charge_limiting"] is True
    assert result["forecast_charge_limit_w"] == 1000
    assert own["forecast_charge_limit_w"] == 1000
    assert "forecast_charge_limit_w" not in result["inverters"].get(array.entry_id, {})
    assert result["excess_margin_power"] == pytest.approx(-4000.0, abs=1.0)


async def test_an_off_grid_site_publishes_no_reconstructed_export(hass: HomeAssistant):
    """Off-grid the phase readings are synthetic zeros, so adding the managed
    draws back would report our own loads' consumption as export (a live
    off-grid site read 3141 W of it, 2026-09-07)."""
    from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
        run_hub_calculation,
    )

    hub = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=8,
        title="Off-grid Hub",
        data={
            CONF_NAME: "Off-grid Hub",
            CONF_ENTITY_ID: "offgrid_hub",
            ENTRY_TYPE: ENTRY_TYPE_HUB,
        },
        options={CONF_MAIN_BREAKER_RATING: 40, CONF_PHASE_VOLTAGE: 230},
    )
    inverter = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=8,
        title="Off-grid Inverter",
        data={
            CONF_NAME: "Off-grid Inverter",
            CONF_ENTITY_ID: "offgrid_inv",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: hub.entry_id,
        },
        options={
            CONF_BATTERY_SOC_ENTITY_ID: "sensor.og_soc",
            CONF_BATTERY_POWER_ENTITY_ID: "sensor.og_batt",
            CONF_SOLAR_PRODUCTION_ENTITY_ID: "sensor.og_solar",
            CONF_BATTERY_CAPACITY_KWH: 9.5,
        },
    )
    for entry in (hub, inverter):
        entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        "hubs": {hub.entry_id: {"loads": []}},
        "loads": {},
        "load_allocations": {},
        "inverters": {},
    }
    hass.states.async_set(
        "sensor.og_soc", "100", {"device_class": "battery", "unit_of_measurement": "%"}
    )
    hass.states.async_set(
        "sensor.og_batt", "-2731", {"device_class": "power", "unit_of_measurement": "W"}
    )
    hass.states.async_set(
        "sensor.og_solar", "6542", {"device_class": "power", "unit_of_measurement": "W"}
    )

    result = run_hub_calculation(hass, hub)

    assert result["total_export_power"] == 0
    # Not a number at all: there is no meter to reconstruct from.
    assert result["total_export_power_raw"] is None


# ── The Filters page reaches the engine ──────────────────────────────


async def _hub_with_options(hass, hub_entry, **options):
    """Store Filters-page dials on the hub entry the way the options flow does."""
    if hass.config_entries.async_get_entry(hub_entry.entry_id) is None:
        hub_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        hub_entry, options={**dict(hub_entry.options), **options}
    )
    return hub_entry


async def test_the_reading_filter_dials_reach_the_readers_through_the_hub_entry(
    hass, mock_hub_entry, setup_domain_data
):
    """The site cycle hands the two reader time constants from the hub entry
    to set_ema_interval, so the weight in the shared EMA dict is the dial's,
    not the constant's."""
    from custom_components.dynamic_ocpp_evse.const import (
        CONF_FILTER_CTRL_FAST_TAU_S, CONF_FILTER_INPUT_TAU_S,
        CONF_SITE_UPDATE_FREQUENCY, DEFAULT_SITE_UPDATE_FREQUENCY, ema_alpha_for,
    )
    from custom_components.dynamic_ocpp_evse.engine.readers import _ALPHA_KEY, _FAST_TAU_KEY
    from custom_components.dynamic_ocpp_evse.helpers import get_entry_value

    _set_ha_states(hass, mock_hub_entry)
    await _hub_with_options(
        hass, mock_hub_entry, **{CONF_FILTER_INPUT_TAU_S: 20.0, CONF_FILTER_CTRL_FAST_TAU_S: 0.7}
    )
    await _run_site_cycle(hass, mock_hub_entry)

    ema = hass.data[DOMAIN]["hubs"][mock_hub_entry.entry_id]["_ema_inputs"]
    dt = get_entry_value(mock_hub_entry, CONF_SITE_UPDATE_FREQUENCY, DEFAULT_SITE_UPDATE_FREQUENCY)
    assert ema[_ALPHA_KEY] == ema_alpha_for(dt, 20.0), ema[_ALPHA_KEY]
    assert ema[_FAST_TAU_KEY] == 0.7


async def test_the_settle_dial_reaches_the_evse_builder(
    hass, mock_hub_entry, mock_charger_entry, setup_domain_data
):
    """A draw steady for 10 s is settled against a 5 s dial and not against a
    60 s one. The builder takes the dial as an argument; the site cycle reads
    it off the hub entry (CONF_FILTER_SETTLE_SECONDS) and passes it down."""
    from custom_components.dynamic_ocpp_evse.engine.load_builders import _build_evse_load

    mock_charger_entry.add_to_hass(hass)
    hass.states.async_set("sensor.wallbox_1_status_connector", "Charging")
    hass.states.async_set(
        "sensor.wallbox_1_current_import", "10.0",
        {"device_class": "current", "unit_of_measurement": "A"},
    )
    load_rt = hass.data[DOMAIN]["loads"].setdefault(mock_charger_entry.entry_id, {})
    load_rt["_settle_last_draw"] = 10.0
    load_rt["_settle_since"] = time.monotonic() - 10.0
    load_rt["_last_permit"] = 16.0   # drawing well under it: the case that settles

    assert _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1, settle_seconds=5.0).draw_settled
    assert not _build_evse_load(hass, mock_charger_entry, 230, "wallbox_1", 1, settle_seconds=60.0).draw_settled
