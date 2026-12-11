"""Off-grid, the household total is the AC side when the inverters' output is read
(the owner, 2026-11-30, JUG-10/11): Kozolec read ~120 W from solar + battery
against 33 W on the Multi's AC out - the difference is the inverters' own losses
and DC consumers, not house load, and the inverter's AC rating is sized against
this figure."""

from types import SimpleNamespace
from unittest.mock import patch

from custom_components.dynamic_ocpp_evse.calculations.models import PhaseValues
from custom_components.dynamic_ocpp_evse.engine import hub_calculation as hc
from custom_components.dynamic_ocpp_evse.engine import hub_result as hr


def _site():
    return SimpleNamespace(is_off_grid=True, inverter_net_per_phase=None, voltage=230.0,
                           export_current=PhaseValues(0.0, 0.0, 0.0),
                           household_consumption_total=None, household_consumption=None)


def _apply(site, net):
    members = [SimpleNamespace(has_battery=True, battery_power=-50.0)]
    hub_entry = SimpleNamespace(options={}, data={})
    with patch.object(hc.fleet, "net_output", return_value=net):
        hc._apply_household_figures(site, members, hub_entry, {}, False, 100.0, 20.0,
                                    [0.0, 0.0, 0.0], [0.0, None, None])


def test_off_grid_with_an_output_sensor_the_total_is_the_ac_side():
    site = _site()
    _apply(site, PhaseValues(33.0 / 230.0, None, None))      # the Multi's AC out: 33 W
    assert abs(site.household_consumption_total - 33.0) < 0.5, site.household_consumption_total


def test_off_grid_without_an_output_sensor_keeps_solar_plus_battery():
    site = _site()
    _apply(site, None)                                       # nothing reads the AC side
    assert abs(site.household_consumption_total - 120.0) < 0.5, site.household_consumption_total


def test_the_published_household_is_the_ac_side_too():
    """Kozolec 2026-12-11: the engine used 35 W (the AC side) but the hub
    published 396 W - solar 4868 W less 4472 W charging - because the published
    figure took the measured-solar identity first. Off-grid with the AC side
    read, the published household is that figure."""
    site = SimpleNamespace(is_off_grid=True, solar_is_derived=False, solar_production_total=4868.0,
                           household_consumption=PhaseValues(35.0 / 230.0, None, None))
    assert hr._published_household(site, identity_w=396.0, voltage=230.0) == (35.0, False)


def test_grid_tied_with_measured_solar_keeps_the_identity():
    site = SimpleNamespace(is_off_grid=False, solar_is_derived=False, solar_production_total=4868.0,
                           household_consumption=PhaseValues(35.0 / 230.0, None, None))
    assert hr._published_household(site, identity_w=396.0, voltage=230.0) == (396.0, True)
