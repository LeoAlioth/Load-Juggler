"""The SOC planning sliders (number.py, the owner 2026-12-11): a change to their options alone re-plans
and never reloads the entry (a slider must not restart the detector); any other option change still
reloads. And a slider writes its option back, rounded. Stand-ins, without Home Assistant running."""
import asyncio
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
from custom_components.dynamic_ocpp_evse.insights import _async_options_changed  # noqa: E402
from custom_components.dynamic_ocpp_evse.insights.const import CONF_PLAN_FULL_SOC, CONF_PLAN_TARGET_MARGIN  # noqa: E402
from custom_components.dynamic_ocpp_evse.insights.number import PLAN_NUMBERS, PlanNumber  # noqa: E402


def setup(options):
    calls = []
    coord = NS(options_seen=dict(options), async_replan=lambda: calls.append("replan"))
    # the sliders are the forecasts part's (3.0.0)
    entry = NS(entry_id="e1", data={"entry_type": "forecasts"}, options=dict(options), runtime_data=NS(coordinator=coord))

    async def reload(entry_id):
        calls.append("reload")
    hass = NS(config_entries=NS(async_reload=reload))
    return hass, entry, calls


def changed(options, **new):
    hass, entry, calls = setup(options)
    entry.options = {**options, **new}
    asyncio.run(_async_options_changed(hass, entry))
    return calls, entry.runtime_data.coordinator.options_seen


base = {CONF_PLAN_TARGET_MARGIN: 10, "plan_days": 5}


def test_a_slider_change_replans_and_any_other_change_reloads():
    calls, seen = changed(base, **{CONF_PLAN_TARGET_MARGIN: 15})
    assert calls == ["replan"], calls
    assert seen[CONF_PLAN_TARGET_MARGIN] == 15                     # the next change compares against this one

    calls, _ = changed(base, **{CONF_PLAN_FULL_SOC: 90, CONF_PLAN_TARGET_MARGIN: 5})
    assert calls == ["replan"], calls                              # several slider options at once

    calls, _ = changed(base, plan_days=4)
    assert calls == ["reload"], calls                              # any other option reloads, as before

    calls, _ = changed(base, plan_days=4, **{CONF_PLAN_TARGET_MARGIN: 15})
    assert calls == ["reload"], calls                              # mixed: reload


def test_a_slider_writes_its_option_back_rounded():
    # a slider writes its own option back, rounded, keeping the others
    written = []
    entry = NS(entry_id="e1", options=dict(base))
    n = PlanNumber(entry, *next(p for p in PLAN_NUMBERS if p[1] == CONF_PLAN_TARGET_MARGIN))
    n.hass = NS(config_entries=NS(async_update_entry=lambda e, options: written.append(options)))
    assert n.native_value == 10.0
    asyncio.run(n.async_set_native_value(12.4))
    assert written == [{**base, CONF_PLAN_TARGET_MARGIN: 12}], written
    full = PlanNumber(NS(entry_id="e1", options={}), *PLAN_NUMBERS[0])
    assert full.native_value == 100.0                               # the default when never set


if __name__ == "__main__":
    test_a_slider_change_replans_and_any_other_change_reloads()
    test_a_slider_writes_its_option_back_rounded()
    print("ok")
