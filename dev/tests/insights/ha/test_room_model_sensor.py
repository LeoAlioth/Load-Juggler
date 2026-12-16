"""INS-24: the room model's expected energy as a sensor of its own, small enough for the recorder (the
forecast sensor's attributes are ~25 KB, over Home Assistant's 16 KB, so its `modes` were never stored).
One per room-model load, made when the load first has the model's figures. Runs without Home Assistant
running: the sensor class on a stand-in coordinator."""
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
from custom_components.dynamic_ocpp_evse.insights.detection import device_uid  # noqa: E402
from custom_components.dynamic_ocpp_evse.insights.sensor import DeviceRoomModelSensor, room_model_devices  # noqa: E402

ENERGY = "sensor.bee_room_heater_energy"
MODES = {"setpoints": {"away": 3.0, "normal": 16.0, "boost": 24.0}, "boost_share": 0.07,
         "today_kwh": {"away": 1.2, "normal": 9.9, "boost": 12.5, "expected": 10.08},
         "tomorrow_kwh": {"away": 5.4, "normal": 15.4, "boost": 17.49, "expected": 15.54}}


def _sensor(thermal, spread=(8.2, 9.1)):
    devices = {ENERGY: SimpleNamespace(today_kwh=spread[0], tomorrow_kwh=spread[1])} if spread else {}
    coordinator = SimpleNamespace(data=SimpleNamespace(device_thermal=thermal, devices=devices), last_update_success=True)
    entry = SimpleNamespace(entry_id="E")
    return DeviceRoomModelSensor(coordinator, entry, SimpleNamespace(energy=ENERGY, label="Bee Room Heater"))


def test_the_state_is_todays_expected_kwh_and_the_attributes_are_small():
    s = _sensor({ENERGY: {"room": 17.4, "source": "room_model", "modes": MODES}})
    assert s.unique_id == device_uid("E", ENERGY) + "_room_model"
    assert s.translation_key == "device_room_model"
    assert s.native_value == 10.08
    attrs = s.extra_state_attributes
    assert attrs == {"today_kwh": MODES["today_kwh"], "tomorrow_kwh": MODES["tomorrow_kwh"],
                     "boost_share": 0.07, "setpoints": MODES["setpoints"],
                     "spread_today_kwh": 8.2, "spread_tomorrow_kwh": 9.1}     # the history spread's figures, for the bench
    assert len(json.dumps(attrs)) < 1024                    # far under the recorder's 16 KB


def test_an_unknown_figure_is_unknown_not_zero():
    today = dict(MODES["today_kwh"], expected=None)
    s = _sensor({ENERGY: {"modes": dict(MODES, today_kwh=today)}})
    assert s.native_value is None
    assert s.extra_state_attributes["tomorrow_kwh"]["expected"] == 15.54     # tomorrow still published
    gone = _sensor({ENERGY: {"room": 1.0, "kwh_per_degree": 0.3}})           # no model (energy per degree)
    assert gone.native_value is None and gone.extra_state_attributes == {}
    assert _sensor(None).native_value is None
    no_spread = _sensor({ENERGY: {"modes": MODES}}, spread=None)
    assert no_spread.extra_state_attributes["spread_today_kwh"] is None            # no device forecast: unknown, not zero


def test_a_sensor_is_made_for_each_load_with_the_models_figures_once():
    data = SimpleNamespace(device_thermal={ENERGY: {"modes": MODES}, "sensor.boiler": {"room": 2.0},
                                           "sensor.panel": {"modes": None}})
    known = set()
    assert room_model_devices(data, known) == [ENERGY]
    assert room_model_devices(data, known) == []           # already made
    assert room_model_devices(None, set()) == []


def _room_sensor(thermal, reason):
    from custom_components.dynamic_ocpp_evse.insights.sensor import DeviceRoomSensor
    coordinator = SimpleNamespace(data=SimpleNamespace(device_thermal=thermal, device_room={ENERGY: 8.2}),
                                  thermal_reasons={ENERGY: reason} if reason else {}, last_update_success=True)
    return DeviceRoomSensor(coordinator, SimpleNamespace(entry_id="E"), SimpleNamespace(energy=ENERGY, label="Bee Room Heater"))


def test_a_room_that_fell_back_to_energy_per_degree_says_why_the_model_was_refused():
    # Kozolec 2026-12-16: the room sensor read source 'thermal' for a day with no way to see which gate refused the model
    reason = "no room model (the two halves of the window disagree on UA); energy per degree instead; 0.818 kWh/K from 6 runs (room)"
    s = _room_sensor({ENERGY: {"room": 8.2, "kwh_per_degree": 0.818, "runs": 6, "kind": "room"}}, reason)
    assert s.extra_state_attributes["source"] == "thermal"
    assert s.extra_state_attributes["thermal_reason"] == reason


def test_a_room_on_its_model_and_a_tank_publish_no_reason():
    note = "room model: C 0.62 kWh/K, UA 33 W/K, G 45 W from 1075 hours"
    on_model = _room_sensor({ENERGY: {"room": 8.2, "source": "room_model", "kind": "room", "modes": MODES}}, note)
    assert "thermal_reason" not in on_model.extra_state_attributes
    tank = _room_sensor({ENERGY: {"room": 1.6, "kwh_per_degree": 0.3, "kind": "tank"}}, "0.304 kWh/K from 8 runs (tank)")
    assert "thermal_reason" not in tank.extra_state_attributes
    none = _room_sensor(None, "no boost setpoint")
    assert none.extra_state_attributes["thermal_reason"] == "no boost setpoint"        # unchanged: no figure at all
