"""The battery charge-rate advice (calculations/charge_advice.py): full rate
below the destination, at or above it only the surplus the site cannot place."""

from custom_components.dynamic_ocpp_evse.calculations.charge_advice import (
    recommended_charge_limit,
    yields_to_excess,
)

_SP = 8000.0            # export setpoint at the meter
_DEST = 95.0            # the Normal SOC ceiling source - where the pack heads
_HYST = 2.0             # FORECAST_SOC_HYSTERESIS
_RATE = 4096.0          # 80 A x 51.2 V


def test_yield_engages_at_the_destination_and_releases_a_band_below_it():
    assert yields_to_excess(94.0, _DEST, _HYST, False) is False
    assert yields_to_excess(95.0, _DEST, _HYST, False) is True
    assert yields_to_excess(93.0, _DEST, _HYST, True) is True
    assert yields_to_excess(92.0, _DEST, _HYST, True) is False
    # An unknown SOC holds the previous answer; no destination is never above it.
    assert yields_to_excess(None, _DEST, _HYST, True) is True
    assert yields_to_excess(None, _DEST, _HYST, False) is False
    assert yields_to_excess(99.0, None, _HYST, True) is False


def test_below_the_destination_is_full_rate_whatever_the_surplus():
    for export in (_SP - 5000.0, _SP + 6500.0):
        assert recommended_charge_limit(
            _RATE, 0.0, export, _SP, at_destination=False
        ) == (_RATE, False)


def test_at_the_destination_only_the_surplus_beyond_the_setpoint():
    # Export under the setpoint: nothing to spare, the pack parks.
    assert recommended_charge_limit(
        _RATE, 0.0, _SP - 5000.0, _SP, at_destination=True
    ) == (0.0, True)
    # 1500 W more than may leave: the battery takes exactly that, never full rate.
    assert recommended_charge_limit(
        _RATE, 0.0, _SP + 1500.0, _SP, at_destination=True
    ) == (1500.0, True)
    assert recommended_charge_limit(
        _RATE, 0.0, _SP + 99000.0, _SP, at_destination=True
    ) == (_RATE, True)
    # Feedback: what the battery already takes holds that much off the meter.
    assert recommended_charge_limit(
        _RATE, 1000.0, _SP + 500.0, _SP, at_destination=True
    ) == (1500.0, True)


def test_an_engaged_excess_load_displaces_the_battery_watt_for_watt():
    assert recommended_charge_limit(
        _RATE, 0.0, _SP + 2500.0, _SP, excess_draw_w=2300.0, at_destination=True
    ) == (200.0, True)
    assert recommended_charge_limit(
        _RATE, 0.0, _SP + 2500.0, _SP, excess_draw_w=9000.0, at_destination=True
    ) == (0.0, True)


def test_the_day_holds_at_the_destination_and_releases_a_band_below_it():
    yielding = False
    seen = []
    for soc in (93.0, 94.0, 95.0, 96.0, 94.0, 93.0, 92.0):
        yielding = yields_to_excess(soc, _DEST, _HYST, yielding)
        seen.append(recommended_charge_limit(
            _RATE, 0.0, _SP - 5000.0, _SP, at_destination=yielding
        )[0])
    assert seen == [_RATE, _RATE, 0.0, 0.0, 0.0, 0.0, _RATE]
