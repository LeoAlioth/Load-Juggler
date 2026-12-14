"""A deleted entry takes its own Energy dashboard entries off, never the owner's, and drops its store (Sean's site,
2026-12-07: "Hladilnik 3?" and "Neznano A 1.3 kW" were stranded there by a deleted entry).

    .venv/bin/python dev/tests/insights/ha/test_remove_entry_dashboard.py
"""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dev" / "tests" / "insights"))

import custom_components.dynamic_ocpp_evse.insights.autonaming as N  # noqa: E402

OURS, OWNERS = "sensor.hladilnik_3_energy", "sensor.computer_energy"


class Manager:
    def __init__(self):
        self.data = {"device_consumption": [{"stat_consumption": OWNERS}, {"stat_consumption": OURS, "name": "Hladilnik 3?"}]}

    async def async_update(self, update):
        self.data = {**self.data, **update}


class Store:
    removed = False

    def __init__(self, *a):
        pass

    async def async_load(self):
        return {"added": [OURS]}

    async def async_remove(self):
        Store.removed = True


def test_remove_entry_takes_ours_off():
    manager = Manager()

    async def get_manager(hass):
        return manager
    N.Store, N.async_get_manager = Store, get_manager
    asyncio.run(N.async_remove_dashboard(None, "entry"))
    assert [d["stat_consumption"] for d in manager.data["device_consumption"]] == [OWNERS]
    assert Store.removed


if __name__ == "__main__":
    test_remove_entry_takes_ours_off()
    print("ok")
