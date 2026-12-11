"""Load Juggler - the hub's published result: charge advice and hub_data.

The far side of the cycle from engine/readers.py. ``_build_hub_result()``
assembles the single dict the hub coordinator publishes - the site figures, the
per-load allocations, the per-inverter data and the hub status - and
``_compute_charge_advice()`` derives the battery charge-rate advice that rides
along with it. Nothing here reads HA states or decides allocations; it shapes
what has already been calculated.

Split out of hub_calculation.py, which now consumes these rather than defining
them.
"""

import logging

from ..calculations import (
    discharge_headroom_unknown,
    household_unknown,
    excess_load_draw_power,
    reconstructed_export_power,
    recommended_charge_limit,
    sun_power,
    yields_to_excess,
)
from ..const import (
    CONF_EXCESS_TRIGGER_MARGIN,
    CONF_GRID_EXPORT_LIMIT,
    CONF_PHASES,
    CONF_TOTAL_ALLOCATED_CURRENT,
    DEFAULT_EXCESS_TRIGGER_MARGIN,
    DEFAULT_GRID_EXPORT_LIMIT,
    DEFAULT_SOC_LIMIT_NORMAL,
    FORECAST_SOC_HYSTERESIS,
    LEG_DRAWING_CURRENT,
)
from ..calculations.target_calculator import _sort_loads
from ..calculations.utils import managed_phase_draws
from ..helpers import get_entry_value
from . import fleet

_LOGGER = logging.getLogger(__name__)

# True in hub_runtime while the battery is being taken to full with its slots
# lifted: the planned-outage pre-charge (JUG-23) or a running periodic full charge
# (JUG-52). Set by engine/hub_calculation.run_hub_calculation, read here (charge
# cap and published SOC stand down) and by the early starts and catch-up.
BATTERY_WANTS_FULL_KEY = "_battery_wants_full"

# The charge advice's carried state in hub_runtime (see
# _compute_charge_advice), dropped together whenever the advice is off.
_FORECAST_LATCHES = ("_forecast_soc_yielding",)


def _compute_charge_advice(hub_entry, hub_runtime, site, members, ctrl_site=None):
    """The battery charge-rate advice for an export-limited site.

    Returns ``(hub_advice_or_None, per_inverter_advice)``.

    Where the battery is heading is each member's *Normal SOC ceiling source*
    (Load Insights' Max SOC, owner 2026-12-11), capacity-weighted across the fleet. Below it the battery
    charges at full rate; at or above it the cap engages and the battery takes
    only what would otherwise be curtailed - what is left once export sits one
    Excess trigger margin under the limit (``recommended_charge_limit``), the
    Excess loads served first. So the room above the destination is filled only
    from a surplus nothing else can place.

    Nothing where nothing can be exported (off-grid, a zero-export limit:
    slowing the charge only curtails sooner), where there is no export limit
    (the grid takes every watt), and while the battery wants full (planned
    outage, periodic full charge).

    Carried state, fleet-level in ``hub_runtime``: ``_forecast_soc_yielding``,
    the destination crossing latched with FORECAST_SOC_HYSTERESIS, dropped
    whenever the advice is off.
    """
    export_limit = get_entry_value(
        hub_entry, CONF_GRID_EXPORT_LIMIT, DEFAULT_GRID_EXPORT_LIMIT
    )
    off_grid = bool(getattr(site, "is_off_grid", False))
    fleet_charge_cap = sum(m.charge_cap or 0 for m in members) or None
    precharge = bool(hub_runtime.get(BATTERY_WANTS_FULL_KEY))
    if (
        export_limit is None
        or off_grid
        or export_limit == 0
        or not fleet_charge_cap
        or precharge
    ):
        for key in _FORECAST_LATCHES:
            hub_runtime.pop(key, None)
        return None, {}

    excess_trigger_margin = (
        get_entry_value(
            hub_entry, CONF_EXCESS_TRIGGER_MARGIN, DEFAULT_EXCESS_TRIGGER_MARGIN
        )
        or 0
    )
    # One Excess trigger margin under the limit: a signal anchored exactly AT a
    # hard limit can never be observed (see ``recommended_charge_limit``).
    export_setpoint = max(0.0, export_limit - excess_trigger_margin)
    soc_target = fleet.soc_target_weighted(members, DEFAULT_SOC_LIMIT_NORMAL)
    battery_soc = site.battery_soc
    yielding = yields_to_excess(
        battery_soc,
        soc_target,
        FORECAST_SOC_HYSTERESIS,
        hub_runtime.get("_forecast_soc_yielding", False),
    )
    hub_runtime["_forecast_soc_yielding"] = yielding
    # The two live plant figures, from the charge-control view of the site when
    # the engine supplies one (directional smoothers, engine/readers).
    view = ctrl_site or site
    battery_charge_w = -(view.battery_power or 0.0)
    export_now_w = reconstructed_export_power(view)
    charge_limit, limiting = recommended_charge_limit(
        fleet_charge_cap,
        battery_charge_w,
        export_now_w,
        export_setpoint,
        excess_draw_w=excess_load_draw_power(site) if yielding else 0.0,
        at_destination=yielding,
    )

    per_inverter = {}
    hub_id = getattr(hub_entry, "entry_id", None)
    charge_shares = fleet.split_charge_limit(members, charge_limit, soc_target)
    for m in members:
        if m.entry_id == hub_id or not m.has_battery:
            continue
        share = charge_shares.get(m.entry_id)
        per_inverter[m.entry_id] = {
            "forecast_charge_limit_w": None if share is None else round(share, 0),
            # The GATE, not the value: only a steady-state correction is paced
            # by the persistence window (control/inverter.py).
            "forecast_charge_limiting": bool(limiting),
        }
    _LOGGER.debug(
        "Charge advice: destination %.1f%%, SOC %s, cap %s (battery %+.0fW,"
        " export %.0fW, setpoint %dW)",
        soc_target,
        battery_soc,
        f"{charge_limit:.0f}W" if charge_limit is not None else "n/a",
        battery_charge_w,
        export_now_w,
        export_setpoint,
    )
    return {
        "forecast_charge_limit_w": (
            round(charge_limit, 0) if charge_limit is not None else None
        ),
    }, per_inverter


def _draw_is_unknown(load, booked):
    """Whether this load's published draw would be a fabrication.

    Two conditions, and both are needed:

    * its monitor produced no reading (``draw_assumed`` - configured, but
      unreadable with nothing held), and
    * we have reason to believe it could be drawing: the engine booked
      footprint for it this cycle (``load_targets``, which for an unmetered
      EVSE is its whole permit), or it reports itself active - a car connected,
      a thermostat calling for heat, a switch that is on.

    The second half is what keeps this from blanking Current Managed Power
    across a whole site because one idle charger is offline - by far the common
    case, since an offline OCPP charger takes every one of its sensors with it.
    For a load the engine booked nothing for and that says it is not running,
    0 W is not a guess: our own allocation and its own status are facts we hold
    without any meter. Once either says otherwise, the 0 is an invention about a
    load that may be pulling kilowatts, and no honest total can contain it.

    The booked figure is deliberately ``load_targets`` and not
    ``load_available``: an inactive load still gets an available current (so the
    HA layer can switch it back on), so the permit alone would call every
    offline charger engaged - the exact false positive this rule exists to
    avoid.
    """
    return bool(load.draw_assumed) and ((booked or 0) > 0 or not load.reports_idle)


def _published_household(site, identity_w, voltage):
    """The published household (W) and whether it came from a solar figure.

    Off-grid with the inverters' AC output read, it is that AC side (the per-phase
    household summed), as the engine's own total is (JUG-10/11): solar + battery
    also holds the inverter's losses and DC consumers - Kozolec published 396 W
    against 35 W on the Multi's AC out (2026-12-11). Otherwise a measured solar
    figure makes the site-bus identity exact, and the per-phase household is the
    fallback; the identity with derived solar is the last resort.
    ``household_from_solar`` is True for the identity forms, which carry a solar
    figure into the result; the per-phase form is grid and inverter output alone.
    """
    hh = getattr(site, "household_consumption", None)
    per_phase = (
        None if hh is None
        else round(sum(v for v in (hh.a, hh.b, hh.c) if v is not None) * voltage, 0)
    )
    if per_phase is not None and site.is_off_grid:
        return per_phase, False
    if not site.solar_is_derived and site.solar_production_total:
        return round(identity_w, 0), True
    if per_phase is not None:
        return per_phase, False
    return round(identity_w, 0), True


def _build_hub_result(
    site,
    auto_detect_notifications=None,
    group_data=None,
    grid_stale=False,
    grid_assumed=False,
    solar_assumed=False,
    hub_status="OK",
    hub_warnings=None,
    excess_available=False,
    excess_margin_power=0,
    forecast_excess=False,
    forecast_advice=None,
    inverters_data=None,
):
    """Build the result dict returned by run_hub_calculation.

    ``grid_assumed`` says that at least one grid phase this cycle is the
    main-breaker worst case invented by ``_resolve_grid_phases`` (a CT
    unreadable with no EMA history - cold start, or the first cycles after an
    entry reload), not a reading and not a held EMA value. It splits the two
    kinds of published figure apart:

    * the grid MEASUREMENTS - ``grid_power``, ``total_export_power`` and the
      ``household_power`` derived from them - publish None, so their sensors
      read unknown and the recorder stores nothing. Publishing the assumption
      instead painted a fabricated grid spike (3 x breaker x voltage) onto
      Current Grid Power and into long-term statistics on every reload;
    * the computed ALLOCATIONS - every ``available_*`` / remaining figure and
      the per-load permits - keep publishing. The engine really did allocate
      on the worst case, so "no headroom" is the truthful consequence of the
      assumption, not a fabrication.

    None for the TOTALS even when only one phase is assumed: a total that
    contains one fabricated phase is itself fabricated, and there is no
    per-phase grid measurement published to partial it out into. A HELD EMA
    value is not covered - that is a legitimate estimate of what the phase was
    doing moments ago, and suppressing it would blank the grid sensors during
    every brief CT dropout.

    ``solar_assumed`` is the same split for solar (``fleet.solar_is_assumed``):
    a CONFIGURED production sensor that is unreadable with nothing to hold
    substitutes 0 W, which the calculation keeps - it is the conservative
    figure, and the household maths cannot take None - while ``solar_power``
    publishes None. A confident 0 W is right at night and a lie in daylight,
    and either way it lands in long-term statistics. ``household_power`` joins
    it ONLY when the household figure was itself computed from solar (the
    supply identity); the inverter-output form does not consume solar and
    stays. A site with NO production sensor configured is not affected at all:
    its solar is derived from the inverter output or grid export, and nothing
    there is invented. Per-inverter figures are handled one member at a time in
    hub_calculation.py, where each member has a published sensor of its own.

    ``site.solar_is_metered`` (``fleet.solar_is_metered``): no member knows
    its production, so the engine's solar is the meter's export with our loads
    handed back, plus the batteries' charge - which carries their discharge
    too. The published solar, and the household identity built on it, take
    that discharge back off (``sun_power``); the engine keeps its figure.

    The third case is the managed draws (``LoadContext.draw_assumed``, resolved
    per load by ``_draw_is_unknown`` below): an unreadable current or power
    monitor leaves its load carrying 0 A, so a charging car could publish 0 W
    of ``total_evse_power``. The internal 0 stays - it is the conservative
    figure for the feedback loop, which subtracts managed draws from the grid
    CTs - while ``total_evse_power``, that load's ``load_draw`` entry and
    ``household_power`` publish None. Household joins them because EVERY form
    of it nets the managed draw out (the identity subtracts it; the per-phase
    form is built on post-feedback consumption), so a fabricated 0 leaves the
    car's kilowatts sitting inside the household figure. ``total_export_power``
    does NOT: with the draw at 0 the feedback loop subtracts nothing, so the
    published export degrades to the CT's own reading rather than to an
    invented number.

    A charger whose readout is judged STUCK is not that case: its draw is the
    limit it last accepted (``LoadContext.draw_blind``, engine/readout_watch.py)
    - an estimate, not an invented 0 - so it is published, in its own
    ``load_draw``, in ``total_evse_power`` and in the household, and
    ``draw_estimated`` names it so the entities can mark those figures as
    estimates (entities/readout.py).
    """
    voltage = site.voltage
    battery_power = site.battery_power
    # The raw (unsmoothed, resolved) grid phases the site was built from.
    raw_phases = (site.grid_current.a, site.grid_current.b, site.grid_current.c)
    load_targets = {c.load_id: c.allocated_current for c in site.loads}
    # Which loads carry an invented 0 draw this cycle (see _draw_is_unknown).
    # Resolved once, here, because both the per-load figure and the total need
    # the same answer, and it needs this cycle's permits.
    draw_unknown = {
        c.load_id: _draw_is_unknown(c, load_targets.get(c.load_id))
        for c in site.loads
    }
    managed_draw_assumed = any(draw_unknown.values())
    # Chargers whose readout is stuck and whose draw is the ASSUMED one - the
    # limit they last accepted (see engine/readout_watch.py). Not unknown: an
    # estimate, published as one. Every figure that nets in their draw -
    # their own load_draw, total_evse_power, household_power - carries it, and
    # this map is what marks those figures estimated on their entities
    # (entities/readout.py). A charger handed back to the user is household.
    draw_estimated = {
        c.load_id: dict(c.draw_estimate)
        for c in site.loads
        if c.draw_blind and c.dynamic_control and c.draw_estimate
    }

    # Battery rated discharge power (gated by SOC >= minimum). This is the
    # battery's capability, not what is spare right now - see battery_remaining.
    #
    # The distribution engine's own gate (discharge_headroom_unknown): with
    # the battery's flow unread the pool offers none of its headroom grid-tied,
    # nor off-grid on a derived solar figure. The display must use the same
    # gate or these sensors would advertise battery headroom the engine never
    # actually grants - masking exactly the case where a large load stays off
    # despite a healthy SOC.
    battery_discharge_unusable = discharge_headroom_unknown(site)
    if (
        site.battery_soc is not None
        and site.battery_soc_min is not None
        and site.battery_soc >= site.battery_soc_min
        and site.battery_max_discharge_power
        and not battery_discharge_unusable
    ):
        battery_rated_discharge = round(float(site.battery_max_discharge_power), 0)
    else:
        battery_rated_discharge = 0

    # Total managed power = sum of actual load draws, for the loads we actually
    # manage. A load with Dynamic Control off is reported as household instead
    # (the feedback loop leaves its draw in the grid figure for the same
    # reason), so that the two published totals still add up to the meter.
    total_evse_power = round(
        sum(
            (c.l1_current + c.l2_current + c.l3_current) * voltage
            for c in site.loads
            if c.dynamic_control
        ),
        0,
    )

    # Net site consumption
    net_consumption = sum(r for r in raw_phases if r is not None) * voltage
    # Raw export with the managed draws added back, per phase (an importing
    # phase adds no export - the same clamp the engine's reconstruction uses).
    _draws = managed_phase_draws(site)
    # Off-grid there is nothing to export to and the phase readings are
    # synthetic zeros, so adding the draws back would fabricate export equal to
    # whatever our loads are drawing (3141 W on a live off-grid site,
    # 2026-09-07). The same early-out ``_apply_feedback_loop`` takes.
    raw_export_with_loads_off = (
        None
        if site.is_off_grid
        else (
            sum(
                max(0.0, -(r or 0.0) + d)
                for r, d in zip(raw_phases, _draws)
                if r is not None
            )
            * voltage
        )
    )

    # Unmanaged (household) draw, W. NOT household_consumption_total - that is
    # only the inverter-served share (solar + battery − export), which omits
    # everything the grid is serving and understated household by the full
    # grid import. The site-bus identity counts both supply paths:
    #   net grid + solar + battery discharge − managed draw
    # (battery power is positive when discharging, so the signed value also
    # handles charging; export shows up as negative net grid).
    # Which form is published: _published_household.
    # The production as published: sun_power, which from the meter alone
    # takes the batteries' discharge back off the engine's solar - built on
    # the engine's figure, the house the identity below gives read 4992 W by
    # day and 5000 W at night where it drew 1 kW
    # (dev/tests/test_gridtied_inverter_pool.py).
    # With a battery's power unread nothing takes the discharge off, and
    # solar_assumed publishes None.
    solar_w = sun_power(site)
    _identity_household = max(
        0,
        net_consumption
        + solar_w
        + (battery_power or 0)
        - total_evse_power,
    )
    household_power, household_from_solar = _published_household(
        site, _identity_household, voltage
    )

    # Battery power still spare for managed loads = rated discharge minus the
    # discharge already serving the household.
    current_battery_discharge = max(0, battery_power or 0)
    battery_remaining = max(0, battery_rated_discharge - current_battery_discharge)
    # A meter-only hybrid seen at its limit gives no more than it did then,
    # and the pool offers no more (hub_calculation._apply_saturation_latch).
    if site.battery_discharge_ceiling is not None:
        battery_remaining = min(
            battery_remaining,
            max(0.0, site.battery_discharge_ceiling - current_battery_discharge),
        )

    # Battery Remaining Power is bounded by the inverter: the battery cannot
    # deliver more to loads than the inverter can pass - its rating less what
    # it is already outputting. That output is MEASURED when output entities
    # exist and otherwise estimated topology-aware per fleet member, and it is
    # site.inverter_output_total - captured at READ time, before the feedback
    # loop, the same one the calculator's coverage gate consumes (#17).
    # Recomputing it here from the post-feedback scalars inflated the estimate
    # on a derived-solar site by the managed draws the feedback loop folds back
    # into solar (issue #48).
    if site.inverter_max_power:
        current_inverter_output = (
            site.inverter_output_total
            if site.inverter_output_total is not None
            else 0.0
        )
        # Clamped to the inverter's own rating: a negative measured output (a
        # cascaded inverter feeding power IN through the load port) does NOT
        # raise this inverter's AC output capability above its nameplate.
        inverter_headroom = max(
            0.0,
            min(
                float(site.inverter_max_power),
                site.inverter_max_power - current_inverter_output,
            ),
        )
        battery_remaining = min(battery_remaining, inverter_headroom)

    # Site Remaining Power, Remaining Current A/B/C and the grid and inverter
    # remaining figures are the PHYSICAL POOL the distribution sized the loads
    # from (calculations.target_calculator._calculate_site_limit), read from
    # its snapshot - never worked out a second time. They used to be: grid
    # breaker headroom + solar less the house + battery discharge not yet
    # flowing, capped at the inverter's rating less its current output. That
    # disagreed with the pool on 95 of 223 scenarios - 22 kW over it with
    # Allow Grid Charging off (the breaker counted as headroom the engine
    # never grants), up to 15 kW under it where the output our own loads were
    # drawing was booked as spent (dev/tests/test_site_remaining_power.py).
    # The pool is what the loads may be offered with their own draw handed
    # back, so a running charger's draw is inside it, as it always was for the
    # grid half.
    #
    # Remaining Current A/B/C is what a single-phase load on that phase could
    # be offered - its own phase within the site total (PhaseConstraints.
    # get_available) - so where a site-wide limit binds (an import allowance,
    # the inverter's rating) the three no longer add up to the total: each of
    # them can have it, not all of them at once. A phase the site does not
    # have reads 0.
    pools = site.pool_snapshot or {}

    def _offered(name, key="ABC"):
        return ((pools.get(name) or {}).get("start") or {}).get(key, 0.0)

    total_site_available = _offered("physical") * voltage
    grid_headroom = _offered("grid") * voltage
    available_per_phase = [
        round(min(_offered("physical", phase), _offered("physical")), 1)
        if phase in pools.get("phases", "")
        else 0
        for phase in "ABC"
    ]
    grid_remaining_current = _offered("grid")
    inverter_remaining_current = _offered("inverter")

    # Solar Remaining Power / Current is the sun's share of the SOLAR pool the
    # Solar Only / Solar Priority loads are offered (target_calculator.
    # _calculate_solar_surplus): the export with our loads off, plus the charge
    # the sun puts into the pack, less the discharge the export carries - the
    # sun the house leaves, per exporting phase and within the inverter's
    # rating. It used to be re-derived here as solar production less
    # household_consumption_total, a total built only beside a production
    # sensor; everywhere else nothing was taken off, and the whole solar
    # figure was published - 3000 W where 3 kW of sun and a 1 kW house leave
    # 2000 W on an output sensor, and from the meter alone the battery's
    # discharge carrying the car, 4000 W at night
    # (dev/tests/test_gridtied_inverter_pool.py). The pool can read below 0
    # where the pack's discharge outruns the export; nothing is spare then.
    #
    # Off-grid with nothing measuring the house (household_unknown - no output
    # sensors, the battery's power unread) there is no house to take off and
    # the pool, built from the battery's flow, is empty: that 0 is not a
    # measurement, and the whole production was published before it. Both
    # publish None - available, unknown - as Solar Power does for an output
    # nothing splits (fleet.solar_is_unsplit); the Overview shows a dash.
    #
    # With a battery whose power is unread (no sensor, or one past its hold)
    # neither battery term is known. Grid-tied the pool's sun is the bare
    # export - at night, the battery covering the car, every watt of it the
    # battery's: 4000 W beside a solar sensor reading 0 W
    # (dev/tests/test_gridtied_inverter_pool.py); off-grid with output
    # sensors it is built from the battery's flow and is empty, 0 W beside a
    # Current Solar Power that reads unknown (dev/tests/
    # test_offgrid_unsplit_solar.py). Nothing tells the sun from the battery
    # there either, so the same None.
    battery_unread = site.battery_power is None and site.battery_soc is not None
    if household_unknown(site) or battery_unread:
        solar_remaining_current = solar_available = None
    else:
        solar_remaining_current = max(0.0, _offered("sun"))
        solar_available = solar_remaining_current * voltage

    # Battery remaining is a source diagnostic, not a pool: the rated
    # discharge not yet flowing (bounded by the inverter above). A managed load
    # only turns on if its minimum current fits within the physical pool, so a
    # reading of ~0 here is the usual reason a large load stays off despite a
    # healthy SOC.
    battery_remaining_current = battery_remaining / voltage if voltage else 0

    # The grid measurements, or None while any phase is the breaker assumption
    # (see the docstring). Computed either way - the household identity above
    # needs the same terms - and dropped only at the point of publication.
    published_grid_power = None if grid_assumed else round(net_consumption, 0)
    published_export_power = (
        None if grid_assumed else round(site.total_export_power, 0)
    )
    # Same for solar, and for the household figure whenever it was derived FROM
    # solar (see the docstring and household_from_solar above).
    published_solar_power = (
        None if solar_assumed else round(solar_w, 0)
    )
    published_household_power = (
        None
        if grid_assumed
        or (solar_assumed and household_from_solar)
        or managed_draw_assumed
        else household_power
    )
    # The managed draw: the total while every engaged load's contribution is a
    # reading, and each load's own figure the same way. Per load because each
    # has a published figure of its own, exactly like the per-inverter solar.
    published_evse_power = None if managed_draw_assumed else total_evse_power

    # Build per-load operating modes dict
    load_modes = {c.load_id: c.operating_mode for c in site.loads}

    # Per-load effective priority rank - the order the engine serves loads
    # when power is contended (_sort_loads: mode urgency first, then the
    # configured priority number). Rank 1 is served first. Exposed so each
    # device can show where it really stands, since mode urgency can override
    # the configured priority number.
    load_rank = {c.load_id: idx + 1 for idx, c in enumerate(_sort_loads(site.loads))}
    # The urgency tier each load was sorted by this cycle (a tank riding surplus
    # sits in Excess) - the Priorities card's lanes.
    load_tier = {c.load_id: c.mode_priority for c in site.loads}

    # Per-load actual draw - the measured current the load is really
    # pulling (sum of phase currents). For a binary load this is what the
    # device draws right now, which can be far below its reserved allocation
    # (e.g. a metered plug switched on but its appliance idle).
    # The connector status the ENGINE settled on, which is not always the
    # entity's: load_builders substitutes "Finishing" once a car has sat in
    # SuspendedEV drawing nothing for SUSPENDED_EV_IDLE_TIMEOUT, and that
    # substitution is the whole reason the load goes inactive. The ACTUATOR has
    # to see the same verdict - re-reading the entity there left it writing
    # profiles into a session the engine had already closed. See
    # control/ocpp.send_ocpp_command.
    load_connector_status = {c.load_id: c.connector_status for c in site.loads}

    load_draw = {
        c.load_id: (
            None
            if draw_unknown[c.load_id]
            else round(c.l1_current + c.l2_current + c.l3_current, 1)
        )
        for c in site.loads
    }

    # Per-load active phase count (for W-based OCPP profiles)
    # Uses actual draw to detect 1-phase car on 3-phase EVSE; falls back to configured phases.
    load_active_phases = {}
    load_phase_masks = {}
    for c in site.loads:
        active = sum(
            1
            for cur in (c.l1_current, c.l2_current, c.l3_current)
            if cur > LEG_DRAWING_CURRENT
        )
        load_active_phases[c.load_id] = active if active > 0 else c.phases
        # Live site-phase mask: which site phases A/B/C are actively drawing
        site_draw = c.get_site_phase_draw()
        load_phase_masks[c.load_id] = "".join(
            phase
            for phase, draw in zip(("A", "B", "C"), site_draw)
            if draw > LEG_DRAWING_CURRENT
        )

    return {
        CONF_TOTAL_ALLOCATED_CURRENT: round(sum(load_targets.values()), 1),
        CONF_PHASES: site.num_phases,
        # Site-level data for hub sensor
        "battery_soc": site.battery_soc,
        "battery_soc_min": site.battery_soc_min,
        "battery_soc_target": site.battery_soc_target,
        "battery_power": battery_power,
        "available_current_a": available_per_phase[0],
        "available_current_b": available_per_phase[1],
        "available_current_c": available_per_phase[2],
        "available_grid_current": round(grid_remaining_current, 1),
        "available_solar_current": (
            None if solar_remaining_current is None
            else round(solar_remaining_current, 1)
        ),
        "available_battery_current": round(battery_remaining_current, 1),
        "available_inverter_current": round(inverter_remaining_current, 1),
        # The pools THEMSELVES, per phase and per combination, exactly as the
        # allocator built them - where the four figures above are re-derived
        # from the site's headroom terms. When the two disagree, this is the
        # one that decided the allocation. Display and diagnostics only.
        "pool_detail": site.pool_snapshot or {},
        "total_site_available_power": round(total_site_available, 0),
        "grid_power": published_grid_power,
        # The reconstructed export on the RAW meter basis: this cycle's meter
        # export plus the managed draws - what the site would export with our
        # loads off, on the same reading ``grid_power`` shows. (The engine's
        # own figure, ``total_export_power``, is the smoothed one.)
        "total_export_power_raw": (
            None
            if grid_assumed or raw_export_with_loads_off is None
            else round(raw_export_with_loads_off, 0)
        ),
        "available_grid_power": round(grid_headroom, 0),
        "available_battery_power": battery_remaining,
        "total_evse_power": published_evse_power,
        "household_power": published_household_power,
        "solar_power": published_solar_power,
        "available_solar_power": (
            None if solar_available is None else round(solar_available, 0)
        ),
        "total_export_power": published_export_power,
        # The one Excess decision, computed by excess_margin() with the hysteresis
        # latch applied. Every Excess-mode load reads this rather than re-deriving
        # the rule - including the hot water tank, whose boost setpoint is
        # resolved in the HA layer. The margin is how many watts past (or short
        # of) the trigger the site is; the per-sink split is in the debug log.
        "excess_available": excess_available,
        "excess_margin_power": round(excess_margin_power, 0),
        # True when the forecast (calculations/forecast_excess.py), not the
        # surplus margin, is what started Excess before the battery was full.
        "forecast_excess": forecast_excess,
        # Per-load targets
        "load_targets": load_targets,
        "load_available": {c.load_id: c.available_current for c in site.loads},
        "load_potential": {
            c.load_id: c.potential_current for c in site.loads if c.potential_phases_mask
        },
        "load_names": {c.load_id: c.entity_id for c in site.loads},
        "load_modes": load_modes,
        "load_rank": load_rank,
        "load_tier": load_tier,
        "voltage": site.voltage,
        "load_draw": load_draw,
        "draw_estimated": draw_estimated,
        "load_connector_status": load_connector_status,
        "load_active_phases": load_active_phases,
        "load_phase_masks": load_phase_masks,
        "distribution_mode": site.distribution_mode,
        # Auto-detection notifications (inversion, phase mapping)
        "auto_detect_notifications": auto_detect_notifications or [],
        # Circuit group data (for group sensors)
        "group_data": group_data or {},
        # Grid sensor health
        "grid_stale": grid_stale,
        # Hub status
        "hub_status": hub_status,
        "hub_warnings": hub_warnings or [],
        # Per-inverter-entry data (for the inverter devices' own sensors)
        "inverters": inverters_data or {},
        # The battery charge-rate advice; None while it is off.
        **(forecast_advice or {"forecast_charge_limit_w": None}),
    }
