"""JUG-24 follow-up: the SG Ready heat pump held in Block on a forecast peak - the
Load Insights house forecast within the next 2 hours plus the pump's extra power
over what the grid can supply. Pure state machine and the engine hook, fake hass.

Machine-authored tests - not yet human-reviewed.
"""
from datetime import timedelta

from homeassistant.util import dt as dt_util

from custom_components.dynamic_ocpp_evse.calculations import sg_ready as sg
from custom_components.dynamic_ocpp_evse.calculations.target_calculator import grid_supply_w
from custom_components.dynamic_ocpp_evse.const import CONF_SG_HOUSE_FORECAST_ENTITY_ID

from .test_sg_ready_engine import Hass, decide, device, site, state_of

CFG = sg.SgConfig(breaker_hold_s=0.0)
MIN = CFG.min_state_s
FORECAST = "sensor.house_forecast"


# --- pure -------------------------------------------------------------------

def test_the_peak_needs_both_figures_and_must_exceed_the_supply():
    assert sg.forecast_peak(15000, 2300, 17000)
    assert not sg.forecast_peak(14700, 2300, 17000)  # exactly at the supply
    assert not sg.forecast_peak(None, 2300, 17000)    # no forecast: never Block
    assert not sg.forecast_peak(15000, 2300, None)    # no grid limit (off-grid)


def test_a_forecast_peak_blocks_below_the_overload_row():
    mem = sg.SgMemory(entered_at=0.0)
    d = sg.step(mem, sg.SgInputs(forecast_peak=True, actual_excess=True), CFG, MIN + 1)
    assert (d.state, d.reason, d.blocks_24h) == (sg.BLOCK, "forecast peak", 1)
    mem = sg.SgMemory(entered_at=0.0)
    d = sg.step(mem, sg.SgInputs(forecast_peak=True, breaker_over_w=500), CFG, MIN + 1)
    assert d.reason == "overload"  # overload stays first


def test_a_forecast_peak_waits_for_the_minimum_time_and_the_hold_names_it():
    mem = sg.SgMemory(state=sg.FORCE, entered_at=0.0)
    assert sg.step(mem, sg.SgInputs(forecast_peak=True), CFG, MIN - 1).state == sg.FORCE
    assert sg.step(mem, sg.SgInputs(forecast_peak=True), CFG, MIN).state == sg.BLOCK
    d = sg.step(mem, sg.SgInputs(), CFG, MIN + 60)  # peak gone, still inside the minimum
    assert (d.state, d.reason) == (sg.BLOCK, "forecast peak (held: minimum time)")


def test_a_forecast_block_ends_at_the_maximum_block_time_like_any_block():
    mem = sg.SgMemory(state=sg.BLOCK, entered_at=0.0, block_starts=[0.0], block_cause="forecast peak")
    d = sg.step(mem, sg.SgInputs(forecast_peak=True), CFG, CFG.max_block_s)
    assert (d.state, d.reason) == (sg.NORMAL, "block at its maximum time")
    # and only after the minimum time in Normal may it block again
    assert sg.step(mem, sg.SgInputs(forecast_peak=True), CFG, CFG.max_block_s + MIN - 1).state == sg.NORMAL
    assert sg.step(mem, sg.SgInputs(forecast_peak=True), CFG, CFG.max_block_s + MIN).state == sg.BLOCK


def test_with_the_allowance_used_up_a_forecast_peak_just_falls_through():
    mem = sg.SgMemory(entered_at=0.0, block_starts=[1.0, 2.0, 3.0])
    d = sg.step(mem, sg.SgInputs(forecast_peak=True, actual_excess=True), CFG, MIN + 1)
    assert d.state == sg.FORCE and not d.allowance_used_up


# --- the supply ---------------------------------------------------------------

def test_grid_supply_is_the_breaker_less_buffer_capped_by_max_import():
    s = site()
    assert grid_supply_w(s) == 25 * 3 * 230
    s.power_buffer = 1000
    assert grid_supply_w(s) == 25 * 3 * 230 - 1000
    s.max_grid_import_power = 11000
    assert grid_supply_w(s) == 11000
    s.is_off_grid = True
    assert grid_supply_w(s) is None


# --- the engine hook ------------------------------------------------------------

class ForecastState:
    def __init__(self, now_w, slots=(), state=None):
        now = dt_util.utcnow()
        self.state = state if state is not None else str(now_w)
        self.attributes = {
            "unit_of_measurement": "W",
            "detailedForecast": [
                {"period_start": (now + timedelta(hours=h)).isoformat(), "kwh": kwh}
                for h, kwh in slots
            ],
        }


def pump(hass, forecast):
    hass.states.mapping[FORECAST] = forecast
    load, _ = device(hass, **{CONF_SG_HOUSE_FORECAST_ENTITY_ID: FORECAST})
    return load


def test_a_peak_in_the_next_two_hours_blocks_with_its_reason():
    hass = Hass()
    # 17250 W supply, 2300 W extra: a 15.5 kWh hour (15500 W) in 1 h is over
    load = pump(hass, ForecastState(3000, [(0, 3.0), (1, 15.5)]))
    out = decide(hass, site(), [load], excess_on=True)
    assert (state_of(out, load), out[load.load_id]["reason"]) == (sg.BLOCK, "forecast peak")


def test_a_peak_beyond_two_hours_or_under_the_supply_does_not_block():
    hass = Hass()
    load = pump(hass, ForecastState(3000, [(0, 3.0), (1, 14.0), (3, 20.0)]))
    assert state_of(decide(hass, site(), [load], excess_on=True), load) == sg.FORCE


def test_the_state_alone_counts_and_max_import_is_the_supply():
    hass = Hass()
    load = pump(hass, ForecastState(3000))  # no hourly rows
    s = site()
    s.max_grid_import_power = 5000  # 3000 + 2300 > 5000
    assert state_of(decide(hass, s, [load]), load) == sg.BLOCK


def test_no_forecast_never_blocks():
    hass = Hass()
    load = pump(hass, ForecastState(0, [(1, 50.0)], state="unavailable"))
    assert state_of(decide(hass, site(), [load], excess_on=True), load) == sg.FORCE
    hass2 = Hass()
    load2, _ = device(hass2)  # no sensor configured
    assert state_of(decide(hass2, site(), [load2], excess_on=True), load2) == sg.FORCE
