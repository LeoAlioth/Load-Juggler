"""The battery SOC the refresh plans with: live sensor, else the last recorded hourly mean.

Needs Home Assistant installed; run with Load Juggler's venv:
    .venv/bin/python dev/tests/insights/ha/test_battery_soc.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dev" / "tests" / "insights"))

from _load import run_main  # noqa: E402
import custom_components.dynamic_ocpp_evse.insights.coordinator as C  # noqa: E402

SITE = SimpleNamespace(battery_soc=["sensor.soc"])
HISTORY = ((1.0, 80.0), (2.0, 84.5))


def hass(state):
    states = {} if state is None else {"sensor.soc": SimpleNamespace(state=state)}
    return SimpleNamespace(states=SimpleNamespace(get=states.get))


def test_the_live_sensor_wins():
    assert C._battery_soc(hass("88"), SITE, HISTORY) == 88.0


def test_a_sensor_not_loaded_yet_takes_the_last_hourly_mean():
    assert C._battery_soc(hass(None), SITE, HISTORY) == 84.5
    assert C._battery_soc(hass("unavailable"), SITE, HISTORY) == 84.5


def test_no_sensor_and_no_history_is_no_battery():
    assert C._battery_soc(hass(None), SITE, ()) is None


if __name__ == "__main__":
    run_main(globals())
