"""Export limit 0 = zero export, empty = no limit; and the battery-full Excess
permit only while the sun still produces (owner, 2026-12-10).

Machine-authored tests - not yet human-reviewed.
"""

from types import SimpleNamespace

from custom_components.dynamic_ocpp_evse.calculations.models import (
    LoadContext,
    PhaseConstraints,
    PhaseValues,
    SiteContext,
)
from custom_components.dynamic_ocpp_evse.calculations.target_calculator import (
    _source_limit,
)
from custom_components.dynamic_ocpp_evse.const import (
    CONF_EXCESS_TRIGGER_MARGIN,
    CONF_GRID_EXPORT_LIMIT,
    SUN_RECENT_SECONDS,
)
from custom_components.dynamic_ocpp_evse.const.common import (
    BEHAVIOR_BINARY_EXCESS,
    DEVICE_TYPE_PLUG,
)
from custom_components.dynamic_ocpp_evse.engine.hub_calculation import (
    _read_hub_config,
    _sun_recent,
)

V = 230.0
NO_POOL = PhaseConstraints.zeros()


def _plug(watts=2000.0):
    amps = watts / V
    return LoadContext(
        load_id="toplotna", entity_id="toplotna", min_current=amps, max_current=amps,
        phases=1, priority=1, device_type=DEVICE_TYPE_PLUG, operating_mode="Excess",
        mode_behavior=BEHAVIOR_BINARY_EXCESS, mode_priority=3, active_phases_mask="A",
        rated_current=amps,
    )


def _site(plug, soc, sun_recent):
    site = SiteContext(
        voltage=V, main_breaker_rating=35,
        consumption=PhaseValues(0.0, None, None), export_current=PhaseValues(0.0, None, None),
        battery_soc=soc, battery_soc_min=15.0, battery_soc_target=80.0, battery_soc_full=97.0,
        battery_power=0.0, battery_max_charge_power=5000.0, battery_max_discharge_power=5000.0,
        inverter_max_power=12000.0, inverter_max_power_per_phase=12000.0,
        inverter_output_total=500.0, net_grid_power=0.0, sun_recent=sun_recent,
    )
    site.loads = [plug]
    return site


def test_full_battery_in_sun_permits_an_excess_plug():
    plug = _plug()
    assert _source_limit(plug, _site(plug, 98.0, True), NO_POOL, NO_POOL, base=0) == plug.max_current


def test_full_battery_after_sunset_does_not():
    """A full pack with no sun is stored energy, not curtailed PV."""
    plug = _plug()
    assert _source_limit(plug, _site(plug, 98.0, False), NO_POOL, NO_POOL, base=0) == 0


def test_below_full_in_sun_does_not():
    plug = _plug()
    assert _source_limit(plug, _site(plug, 93.0, True), NO_POOL, NO_POOL, base=0) == 0


def test_sun_recent_holds_through_a_short_cloud_and_ends_after_the_window():
    rt = {}
    assert _sun_recent(rt, 50.0, 0.0) is False  # never seen producing
    assert _sun_recent(rt, 800.0, 100.0) is True
    assert _sun_recent(rt, 20.0, 100.0 + SUN_RECENT_SECONDS) is True  # cloud
    assert _sun_recent(rt, 20.0, 101.0 + SUN_RECENT_SECONDS) is False  # sunset


def _hub(**options):
    return SimpleNamespace(options=options, data={})


def test_export_limit_empty_is_no_limit():
    threshold = _read_hub_config(_hub())[3]
    assert threshold == float("inf")


def test_export_limit_zero_is_zero_export():
    threshold = _read_hub_config(_hub(**{CONF_GRID_EXPORT_LIMIT: 0}))[3]
    assert threshold == 0.0


def test_export_limit_keeps_the_trigger_margin():
    threshold = _read_hub_config(
        _hub(**{CONF_GRID_EXPORT_LIMIT: 5000, CONF_EXCESS_TRIGGER_MARGIN: 500})
    )[3]
    assert threshold == 4500.0


# --- the charge advice on a zero-export site (owner, 2026-12-10) -------------
#
# Zero export has no surplus to hand the battery at its destination, so the
# charge-rate advice is off; the SOC ceiling comes from its source entity alone.


async def test_zero_export_publishes_no_charge_cap(hass):
    from .test_outage_precharge import _rig

    states, _, run = _rig(hass, **{CONF_GRID_EXPORT_LIMIT: 0})
    states(soc=85)
    result = run()
    assert result["forecast_charge_limit_w"] is None
    assert "forecast_battery_max_soc" not in result
