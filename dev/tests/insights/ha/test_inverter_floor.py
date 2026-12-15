"""The inverter's floor fed to the battery SOC forecast (#7): the floor by hour, the peak-shaving limit by hour,
the grid charging cap.

Needs Home Assistant installed; run with Load Juggler's venv:
    .venv/bin/python dev/tests/insights/ha/test_inverter_floor.py
"""
import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dev" / "tests" / "insights"))

from _load import run_main  # noqa: E402
import custom_components.dynamic_ocpp_evse.insights.coordinator as C  # noqa: E402

TZ = ZoneInfo("Europe/Ljubljana")
NOW = datetime(2026, 12, 15, 18, 20, tzinfo=TZ)
KEYS = [(NOW.replace(minute=0) + timedelta(hours=i)).timestamp() for i in range(3)]


class Hass:
    def __init__(self, states):
        self._s = {k: SimpleNamespace(state=v[0], attributes=v[1]) for k, v in states.items()}
        self.states = SimpleNamespace(get=self._s.get, is_state=lambda e, s: e in self._s and self._s[e].state == s)

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)


def run(states, opts, plan=None, plan_args=None, own=False, changes=()):
    me = SimpleNamespace(hass=Hass(states), config_entry=SimpleNamespace(entry_id="F"), _plan_args=plan_args)
    registry = SimpleNamespace(async_get=lambda e: SimpleNamespace(unique_id="F_max_soc" if own else "x"))
    rows = {opts.get("plan_shave_limit_entity"): [SimpleNamespace(last_changed=datetime.fromtimestamp(t, TZ), state=v)
                                                    for t, v in changes]}
    with patch.object(C.er, "async_get", lambda hass: registry), \
         patch.object(C, "get_instance", lambda hass: hass), \
         patch.object(C.history, "state_changes_during_period", lambda *a, **k: rows):
        return asyncio.run(C.InsightsCoordinator._inverter_floor(me, NOW, KEYS, opts, plan or {}))


def test_no_floor_entity_changes_nothing():
    assert run({}, {}) == {}


def test_another_entitys_floor_is_held_for_every_hour():
    out = run({"number.slot": ("75", {})}, {"plan_shave_floor_entity": "number.slot"})
    assert out == {"floor": {k: 75.0 for k in KEYS}}


def test_the_own_max_soc_follows_the_planner_hour_by_hour():
    calls = []

    def by_hour(keys, tz, current, *rest):
        calls.append(current)
        return {k: current - 5 * i for i, k in enumerate(keys)}

    with patch.object(C, "max_soc_by_hour", by_hour):
        out = run({}, {"plan_shave_floor_entity": "sensor.f_max_soc"}, plan={"target": {"value": 80}},
                  plan_args=("use", "pv", 10.0, 100, {}, {}), own=True)
    assert calls == [80] and out["floor"] == {KEYS[0]: 80, KEYS[1]: 75, KEYS[2]: 70}


def test_the_limit_comes_from_last_week_in_kilowatts():
    week_ago = (NOW - timedelta(days=7)).replace(minute=0).timestamp()
    out = run({"number.slot": ("80", {}), "number.peak": ("16000", {"unit_of_measurement": "W"})},
              {"plan_shave_floor_entity": "number.slot", "plan_shave_limit_entity": "number.peak"},
              changes=[(week_ago - 3600, "8000"), (week_ago + 3600 * 2, "16000")])
    assert out["shave_kw"] == {KEYS[0]: 8.0, KEYS[1]: 8.0, KEYS[2]: 16.0}


def test_grid_charging_from_the_switch_or_the_setting_with_its_cap():
    base = {"plan_shave_floor_entity": "number.slot"}
    states = {"number.slot": ("80", {}), "switch.gc": ("off", {})}
    assert "grid_charge_kw" not in run(states, {**base, "plan_grid_charge": True, "plan_grid_charge_entity": "switch.gc"})
    assert run(states, {**base, "plan_grid_charge": True})["grid_charge_kw"] == float("inf")
    assert run(states, {**base, "plan_grid_charge": True, "plan_grid_charge_max": 2500})["grid_charge_kw"] == 2.5


if __name__ == "__main__":
    run_main(globals())
