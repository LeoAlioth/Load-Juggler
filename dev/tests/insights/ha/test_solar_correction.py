"""The corrected solar forecast in the coordinator (docs/specs/2026-12-02-corrected-solar-forecast.md).

Needs Home Assistant installed; run with Load Juggler's venv:
    .venv/bin/python dev/tests/insights/ha/test_solar_correction.py
"""
import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dev" / "tests" / "insights"))

from _load import run_main  # noqa: E402
import custom_components.dynamic_ocpp_evse.insights.coordinator as C  # noqa: E402
from custom_components.dynamic_ocpp_evse.insights.const import (  # noqa: E402
    CONF_SOLAR_CORRECTION, CONF_SOLAR_DEFAULT_TILT, CONF_SOLAR_LIMIT_ENTITIES, CONF_SOLAR_RAW_ENTRIES)

TZ = ZoneInfo("Europe/Ljubljana")
NOW = datetime(2026, 12, 2, 12, 20, tzinfo=TZ)
H0 = datetime(2026, 12, 2, 0, tzinfo=TZ).timestamp()
H = [H0 + 3600 * i for i in range(48)]
WH = {H[i]: (2.0 if 8 <= i % 24 <= 15 else 0.0) for i in range(48)}


def entry(entry_id, domain="open_meteo_solar_forecast", **options):
    return SimpleNamespace(entry_id=entry_id, domain=domain, options=options, data={})


def coordinator(entries, options=None, own="LI"):
    c = object.__new__(C.InsightsCoordinator)
    c.config_entry = SimpleNamespace(entry_id=own, options=options or {})
    by_id = {e.entry_id: e for e in entries}
    c.hass = SimpleNamespace(config=SimpleNamespace(latitude=46.0, longitude=14.5),
                             config_entries=SimpleNamespace(async_get_entry=by_id.get))
    c._weather_cache = {}
    c._past_raw = {}

    async def entry_wh(e):
        return dict(WH)
    c._entry_wh = entry_wh
    return c


def site(entries):
    return SimpleNamespace(solar_forecast_entries=list(entries), battery_soc=[], battery_capacity_kwh=None)


def run(coro):
    return asyncio.run(coro)


def payload(snow_depth=0.08, snowfall=0.0):
    times = [datetime.fromtimestamp(h, TZ).strftime("%Y-%m-%dT%H:%M") for h in H]
    return {"hourly": {"time": times, "snowfall": [snowfall] * 48, "snow_depth": [snow_depth] * 48,
                       "temperature_2m": [-6.0] * 48, "global_tilted_irradiance": [0.0] * 48}}


def test_own_entry_is_never_a_raw_source():
    c = coordinator([entry("LI", domain="load_insights")])
    assert run(c._raw_arrays(site(["LI"]), NOW)) == []
    corr = run(c._solar_correction(site(["LI"]), NOW, {}, (), {}))
    assert corr.reason == "no raw forecast" and corr.hourly_kwh == {}, corr.reason


def test_raw_entries_option_wins_over_the_dashboard():
    c = coordinator([entry("A", declination=36, azimuth=174), entry("LI", domain="load_insights")],
                    {CONF_SOLAR_RAW_ENTRIES: ["A", "LI"]})
    arrays = run(c._raw_arrays(site(["LI"]), NOW))
    assert [(a.tilt_deg, a.azimuth_deg) for a in arrays] == [(36.0, 174.0)]


def test_geometry_lists_and_missing_geometry():
    c = coordinator([entry("A", declination=[30, 40], azimuth=[170, 190]), entry("B", domain="forecast_solar_x")],
                    {CONF_SOLAR_DEFAULT_TILT: 25})
    arrays = run(c._raw_arrays(site(["A", "B"]), NOW))
    assert [(a.tilt_deg, a.azimuth_deg) for a in arrays] == [(35.0, 180.0), (25.0, 180.0)]


def test_option_off_passes_raw():
    c = coordinator([entry("A", declination=36, azimuth=174)], {CONF_SOLAR_CORRECTION: False})
    corr = run(c._solar_correction(site(["A"]), NOW, {}, (), c.config_entry.options))
    assert corr.reason == "off" and corr.hourly_kwh == WH


def test_a_raw_entry_with_its_own_snow_factor_is_not_corrected_twice():
    c = coordinator([entry("A", declination=36, azimuth=174, max_snowcover_depth_cm=5.0)])
    corr = run(c._solar_correction(site(["A"]), NOW, {}, (), {}))
    assert corr.hourly_kwh == WH and "own snow factor" in corr.reason, corr.reason


def test_weather_failure_keeps_last_then_falls_back():
    c = coordinator([entry("A", declination=36, azimuth=174)])
    calls = []

    async def ok(*args):
        calls.append(args)
        return payload()

    async def broken(*args):
        raise OSError("down")
    c._fetch_weather = ok
    w, why = run(c._weather(46.0, 14.5, 36.0, 174.0, NOW))
    assert w is not None and why is None and len(calls) == 1
    w2, _ = run(c._weather(46.0, 14.5, 36.0, 174.0, NOW + timedelta(minutes=30)))
    assert w2 is w and len(calls) == 1                     # cached within the hour
    c._fetch_weather = broken
    w3, why3 = run(c._weather(46.0, 14.5, 36.0, 174.0, NOW + timedelta(hours=2)))
    assert w3 is w and why3 is None                        # last good one kept
    w4, why4 = run(c._weather(46.0, 14.5, 36.0, 174.0, NOW + timedelta(hours=7)))
    assert w4 is None and why4 == "weather stale"


def test_correction_uses_weather_and_measurement():
    c = coordinator([entry("A", declination=36, azimuth=174)])

    async def ok(*args):
        return payload()
    c._fetch_weather = ok
    measured = {H[i]: 0.1 for i in (9, 10, 11)}
    corr = run(c._solar_correction(site(["A"]), NOW, measured, (), {}))
    assert corr.reason is None and corr.cover_reset == "covered", (corr.reason, corr.cover_reset)
    assert abs(corr.hourly_kwh[H[13]] - 0.1) < 1e-6


def test_throttled_hours_from_mode_entities():
    c = coordinator([])

    async def changes(eid, start, end):
        return [(H[9] + 600, "mppt_active"), (H[10] + 1200, "voltage_or_current_limited"), (H[11] + 300, "mppt_active")]
    c._state_changes = changes
    got = run(c._throttled_hours(["sensor.mppt_mode"], (), None, NOW))
    assert got == {H[10], H[11]}, sorted(got)


def test_throttled_hours_fall_back_to_soc():
    c = coordinator([])
    soc = ((H[9], 50.0), (H[10], 88.0), (H[11], 95.0))
    assert run(c._throttled_hours([], soc, 97.0, NOW)) == {H[10], H[11]}
    assert run(c._throttled_hours([], (), None, NOW)) == set()


def test_sun_window_and_base_read_the_raw_sun():
    # snow on the panels does not move sunrise: the window reads the raw sun even when the corrected one is nil
    c = coordinator([])
    c._plan_last = {}
    cons = SimpleNamespace(hourly=[(datetime.fromtimestamp(h, TZ), 0.4) for h in H])
    s = SimpleNamespace(devices=[], battery_capacity_kwh=None)
    out = c._plan(s, NOW, cons, {}, {h: 0.0 for h in H}, WH, None, {})
    assert out["sun"] is not None and out["sun"]["starts"] is not None, out["sun"]


def _sensor_data():
    from homeassistant.util import dt as dt_util
    from custom_components.dynamic_ocpp_evse.insights.core import snow
    from custom_components.dynamic_ocpp_evse.insights.core.grid import build
    base = dt_util.now().replace(hour=0, minute=0, second=0, microsecond=0)
    keys = [(base + timedelta(hours=i)).timestamp() for i in range(48)]
    corr = {k: ((1.0 if i < 24 else 0.5) if 8 <= i % 24 <= 15 else 0.0) for i, k in enumerate(keys)}
    raw = {k: v * 2 for k, v in corr.items()}
    sol = snow.Correction(corr, raw, {k: 0.5 for k in keys}, 1.0, 0.5, 3, "covered", None)
    grid = build([(base + timedelta(hours=i), 0.2) for i in range(48)], corr, 99.0, 1.0)
    return keys, SimpleNamespace(solar=sol, grid=grid)


def test_sensors_split_by_local_day():
    import custom_components.dynamic_ocpp_evse.insights.sensor as SE
    keys, data = _sensor_data()
    coord = SimpleNamespace(data=data, weather_fetched="t", last_update_success=True)
    e = SimpleNamespace(entry_id="LI")
    today = SE.SolarDaySensor(coord, e, "solar_forecast_today", "solar", 0, False)
    tomorrow = SE.SolarDaySensor(coord, e, "solar_forecast_tomorrow", "solar", 1, False)
    usable = SE.SolarDaySensor(coord, e, "usable_solar_today", "usable", 0, False)
    assert today.native_value == 8.0 and tomorrow.native_value == 4.0, (today.native_value, tomorrow.native_value)
    attrs = today.extra_state_attributes
    assert len(attrs["wh_hours"]) == 24 and attrs["cover_reset"] == "covered"
    assert sum(attrs["raw_wh_hours"].values()) == 16000
    assert usable.native_value < today.native_value       # a full pack takes little of it


def test_energy_platform_returns_corrected_wh_hours():
    import custom_components.dynamic_ocpp_evse.insights.energy as EN
    keys, data = _sensor_data()
    entry = SimpleNamespace(runtime_data=SimpleNamespace(coordinator=SimpleNamespace(data=data)))
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda i: entry if i == "LI" else None))
    out = run(EN.async_get_solar_forecast(hass, "LI"))
    assert sum(out["wh_hours"].values()) == 12000 and len(out["wh_hours"]) == 48
    assert run(EN.async_get_solar_forecast(hass, "nope")) is None


def test_past_raw_hours_are_remembered_when_the_entry_drops_them():
    # a source that only returns today onwards (forecast.solar) must not cost the midnight pass yesterday's evidence
    c = coordinator([entry("A", declination=36, azimuth=174)])
    c._past_raw = {}
    run(c._raw_arrays(site(["A"]), NOW))                       # a pass at noon on day 1 sees the full day

    async def from_midnight(e):
        return {k: v for k, v in WH.items() if k >= H[24]}
    c._entry_wh = from_midnight
    arrays = run(c._raw_arrays(site(["A"]), NOW + timedelta(hours=12)))   # 00:20 on day 2
    assert arrays[0].raw_kwh.get(H[14]) == 2.0, sorted(arrays[0].raw_kwh)[:3]


class _Store:
    def __init__(self, data=None):
        self.data, self.saves = data, 0

    async def async_load(self):
        return self.data

    async def async_save(self, data):
        self.data, self.saves = data, self.saves + 1


def test_frozen_hours_persist_and_feed_the_dashboard():
    from custom_components.dynamic_ocpp_evse.insights.core import snow
    c = coordinator([])
    c._frozen, c._frozen_store = None, _Store({"hours": {str(H[9]): 0.4}})
    corr = snow.Correction({H[9]: 1.9, H[12]: 1.1, H[13]: 1.2}, {H[9]: 2.0, H[11]: 2.0, H[12]: 2.0, H[13]: 2.0},
                           {}, 1.0, None, 0, None, None)
    out = run(c._freeze_solar(corr, H[12]))
    assert out == {H[9]: 0.4, H[11]: 2.0, H[12]: 1.1, H[13]: 1.2}, out
    assert c._frozen_store.saves == 1 and c._frozen_store.data["hours"][str(H[12])] == 1.1
    run(c._freeze_solar(corr, H[12]))                       # nothing new: not saved again
    assert c._frozen_store.saves == 1


def test_energy_platform_draws_the_dashboard_hours():
    import custom_components.dynamic_ocpp_evse.insights.energy as EN
    keys, data = _sensor_data()
    data.solar_dashboard = {keys[0]: 0.25}
    entry = SimpleNamespace(runtime_data=SimpleNamespace(coordinator=SimpleNamespace(data=data)))
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda i: entry))
    assert list(run(EN.async_get_solar_forecast(hass, "LI"))["wh_hours"].values()) == [250]


if __name__ == "__main__":
    run_main(globals())
