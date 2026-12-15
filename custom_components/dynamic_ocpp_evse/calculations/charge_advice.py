"""Battery charge-rate advice for an export-limited site.

Where the battery is heading is its *Normal SOC ceiling source* - Load
Insights' Max SOC (owner, 2026-12-11). Below it the battery charges at full
rate. At or above it the battery takes only what the site cannot place
otherwise: what is left once export sits at the setpoint, the Excess loads
served first. So the room above the destination fills only from surplus that
would be curtailed.

Pure functions - unit-testable.
"""


def yields_to_excess(battery_soc, soc_target, hysteresis_pct, was_yielding=False):
    """Whether the battery is at its destination - the absorber of LAST RESORT.

    A LATCH: this decides a step of kilowatts in the advice, and an integer SOC
    register sitting exactly on the destination would otherwise flip it. Engage
    at ``battery_soc >= soc_target``, release only below ``soc_target −
    hysteresis_pct`` - the band is on the release side, so below the destination
    the battery is always served first.

    False when no destination is configured. An UNKNOWN SOC holds the previous
    answer: a sensor hiccup must not release the hold and hand the pack full rate
    (live 2026-09-04, a 90 s Modbus dropout took the advice from ~900 W to 4500 W).
    """
    if soc_target is None:
        return False
    if battery_soc is None:
        return bool(was_yielding)
    if was_yielding:
        return battery_soc >= soc_target - hysteresis_pct
    return battery_soc >= soc_target


def recommended_charge_limit(
    battery_max_charge_power,
    battery_charge_w,
    reconstructed_export_w,
    export_setpoint_w,
    excess_draw_w=0.0,
    at_destination=False,
):
    """``(limit_w, limiting)``: full rate below the destination; at or above it
    MEMORYLESS DIRECT FEEDBACK on this cycle's two measurements:

        desired = battery_charge_now + (export_now − export_setpoint) − excess_draw

    Whatever the battery is absorbing now holds that much off the meter, so
    permitting ``battery + error`` lands the meter on the setpoint in one step,
    with no state between cycles. ``export_setpoint_w`` is watts at the meter, a
    trigger margin under the limit: on an inverter that hard-limits export, the
    pinned export makes the value ``battery + margin``, so the permit creeps up by
    one margin per cycle until export falls off the limit.

    ``battery_charge_w`` is positive CHARGING; a discharging pack makes the term
    negative and the clamp at 0 is the honest answer (a cap cannot force a
    discharge). ``excess_draw_w`` - what the engaged Excess loads already draw - is
    subtracted because the reconstructed export credits it back on purpose, so
    without it the battery and the car would both be permitted the same watts.
    """
    full_rate = max(0.0, battery_max_charge_power or 0.0)
    if not at_destination:
        return full_rate, False
    advice = (
        (battery_charge_w or 0.0)
        + ((reconstructed_export_w or 0.0) - (export_setpoint_w or 0.0))
        - max(0.0, excess_draw_w or 0.0)
    )
    return min(full_rate, max(0.0, advice)), True
