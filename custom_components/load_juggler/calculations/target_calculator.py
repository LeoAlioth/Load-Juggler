"""
Target Calculator - Centralized calculation of charging targets for all loads.

Clear architecture:
0. Refresh SiteContext (done externally)
1. Calculate absolute site limits (per-phase, prevents breaker trips)
2. Calculate solar available
3. Calculate excess available
4. Compute per-load ceilings based on operating mode
5. Distribute power among loads (dual-pool: physical + solar tracking)
6. Enforce circuit group limits (post-distribution capping)
"""

import logging
from dataclasses import fields as dataclass_fields, replace
from typing import Optional

from .models import (
    is_inactive_status,
    SiteContext,
    LoadContext,
    PhaseConstraints,
    PhaseValues,
)
from .pacing import PACE_RUNNING_DRAW_A, pace_limit
from .utils import managed_phase_draws
from ..const import (
    BEHAVIOR_FULL_POWER,
    BEHAVIOR_SOLAR_PRIORITY,
    BEHAVIOR_SOLAR_ONLY,
    BEHAVIOR_EXCESS,
    BEHAVIOR_BINARY_ABOVE_MIN,
    BEHAVIOR_BINARY_ABOVE_TARGET,
    BEHAVIOR_BINARY_EXCESS,
    DEVICE_TYPE_EVSE,
    DEVICE_TYPE_HOT_WATER_TANK,
    DEVICE_TYPE_PLUG,
    DEVICE_TYPE_POWER_STATION,
    DEVICE_TYPE_VARIABLE_LOAD,
    EXCESS_URGENCY_TIER,
    LEG_DRAWING_CURRENT,
    OPTIMIZED_START_MARGIN,
)

_LOGGER = logging.getLogger(__name__)

# Behaviors whose fill-up is bounded by a surplus pool, grouped by the pool that
# bounds them. Used by the shared-mode round to cap each source's group against
# its own pool. Binary behaviors are deliberately absent - see
# _scale_source_increments.
_SOLAR_BOUND_BEHAVIORS = frozenset({BEHAVIOR_SOLAR_PRIORITY, BEHAVIOR_SOLAR_ONLY})
_EXCESS_BOUND_BEHAVIORS = frozenset({BEHAVIOR_EXCESS})


def _measured_draw(load: LoadContext) -> float:
    """The load's real per-phase draw - the max across its occupied phases."""
    return max(load.l1_current, load.l2_current, load.l3_current)


def _pool_deduction(load: LoadContext, fallback: float) -> float:
    """The current a load removes from the shared pools - its footprint.

    Premise: pools are reduced by the load's real draw, not by the permit
    reserved for it. A plug or tank removes its measured draw - which the
    builder placed into l1/l2/l3 (the metered value, its set power when
    unmetered, or 0 when off) - regardless of the rating reserved for it.

    An EVSE is footprint-accounted only once its draw has *settled* - held
    steady for several cycles, meaning the car has reached a ceiling below
    what we offered. A 32 A EVSE feeding a car that holds at 16 A then frees
    the other 16 A to lower-priority loads. While the draw is still moving it
    is merely following our ramping permit (not a real ceiling), and an
    unmetered EVSE has no draw at all - both fall back to ``fallback``, the
    reserved current.

    An EVSE controlled blind (``draw_blind`` - its readout is stuck and l1..l3
    carry the draw ASSUMED from its last command) removes the larger of the
    two: the reservation when it is being allowed more, the last command when
    it is being cut, because until the lower command lands it may still be
    taking what it was told. Either way no pool is ever handed current the
    charger could be drawing.
    """
    if load.device_type == DEVICE_TYPE_EVSE:
        if load.draw_blind:
            return max(fallback, _measured_draw(load))
        if load.unmetered or not load.draw_settled:
            return fallback
        return _measured_draw(load)
    return _measured_draw(load)


def calculate_all_load_targets(site: SiteContext) -> None:
    """
    Calculate allocated and available current for all loads.

    Steps:
    0. Filter active loads (with cars connected)
    1. Calculate absolute site limits (physical pool: grid + inverter)
    2. Calculate solar available power (solar pool)
    3. Calculate excess available power
    4. Distribute power among active loads (dual-pool, per-load ceilings)
    5. Calculate available current for all loads

    Args:
        site: SiteContext containing all site and load data
    """
    # Step 0: Filter active vs inactive loads
    # SuspendedEVSE = the charger is throttling (our profile active), still active.
    # SuspendedEV idle timeout is handled in the HA layer (load_juggler.py),
    # which overrides connector_status to "Finishing" after the grace period.
    # An EVSE receives power only with a car connected; a hot water tank only
    # while its thermostat is calling for heat (the HA layer reports connector
    # status "Available" when the climate's hvac_action is "idle"). Both are
    # inactive otherwise - they get 0 allocated, but still see an available
    # current so the HA layer can permit them to switch back on. A plug has no
    # connector and is always active: an off plug reports "Available", and
    # treating that as inactive would leave it stuck off forever.
    #
    # The membership itself lives in models.is_inactive_status, because the
    # publisher asks the same question of a load whose power monitor cannot be
    # read (engine/hub_result.py) - without the plug carve-out, which is a
    # distribution rule rather than a statement about drawing power.
    all_loads = site.loads
    # A load with Dynamic Control OFF competes for nothing. The HA layer
    # already declines to command it; leaving it in the distribution had it
    # allocated, published a permit, deducted from every pool and - the part
    # that bit - charging its full rating to the Excess start ledger while
    # switched off and drawing nothing, starving loads on other phases. Its
    # draw is household (see calculations/utils.managed_phase_draws).
    managed = [c for c in all_loads if c.dynamic_control]
    unmanaged = [c for c in all_loads if not c.dynamic_control]
    active_loads = [
        c for c in managed
        if c.device_type == DEVICE_TYPE_PLUG
        or not is_inactive_status(c.connector_status)
    ]
    inactive_loads = [
        c for c in managed
        if c.device_type != DEVICE_TYPE_PLUG
        and is_inactive_status(c.connector_status)
    ]

    _mode_summary = ", ".join(
        f"{c.entity_id}={c.operating_mode}" for c in active_loads
    ) if active_loads else "none"
    _LOGGER.debug(
        f"Calculating targets for {len(active_loads)}/{len(all_loads)} active loads - "
        f"Distribution: {site.distribution_mode} | Modes: {_mode_summary}"
    )

    # Steps 1-3: Calculate pools (always, even with no active loads)
    physical_pool, grid_pool, inverter_pool = _calculate_site_limit(site)
    _LOGGER.debug(f"Step 1 - Physical pool (grid+inverter): {physical_pool}")

    solar_pool, sun_pool = _calculate_solar_surplus(site)
    _LOGGER.debug(f"Step 2 - Solar pool: {solar_pool}")

    excess_pool = _calculate_excess_available(site)
    _LOGGER.debug(f"Step 3 - Excess pool: {excess_pool}")

    # Step 4: Distribute power among active loads only.
    # site.loads is temporarily narrowed to the active set; the try/finally
    # guarantees it is restored even if _distribute_power raises, so downstream
    # steps (circuit groups, hub result) still see every load.
    # The pools left after distribution - the start pools when nothing was
    # distributed, since then nothing was taken from them.
    pools_left = (physical_pool, solar_pool, excess_pool)
    if active_loads:
        site.loads = active_loads
        # Loads the verdict is about to start but that are not active yet (a
        # boosting tank whose thermostat has not responded) still claim their
        # rating in the Excess start ledger - see _allocate_minimums.
        site.excess_potential_claims = tuple(
            (_rank(c), c.active_phases_mask, float(c.excess_claim_current))
            for c in inactive_loads
            if c.active_phases_mask and (c.excess_claim_current or 0) > 0
        )
        try:
            pools_left = _distribute_power(
                site, physical_pool, solar_pool, excess_pool
            )
        finally:
            site.loads = all_loads
            site.excess_potential_claims = ()
        # A charger held at its limit until a new reading (LoadContext.raise_hold)
        # keeps its share of the distribution, trimmed to that limit; the rest
        # stays unused for that cycle instead of going down the ranking.
        for load in active_loads:
            if load.raise_hold is not None and load.allocated_current > load.raise_hold:
                load.allocated_current = load.raise_hold

    site.pool_snapshot = _pool_snapshot(
        site, (physical_pool, solar_pool, excess_pool), pools_left,
        (grid_pool, inverter_pool, sun_pool),
    )

    # Set inactive loads to 0 allocated
    for load in inactive_loads:
        load.allocated_current = 0

    # An unmanaged load gets nothing and is told nothing: 0 allocated and 0
    # permitted is the honest report of "Load Juggler is not deciding this".
    for load in unmanaged:
        load.allocated_current = 0
        load.available_current = 0

    # Step 6: Enforce circuit group limits (post-distribution capping)
    if site.circuit_groups:
        _enforce_circuit_groups(site)

    # Step 5: Calculate available current for the loads we actually manage.
    _set_available_current_for_loads(
        active_loads, inactive_loads,
        physical_pool, solar_pool, excess_pool, site,
    )

    # Step 7: Translate allocated_current to the real footprint - the measured
    # draw (or set power) the load removes from the pools, not the rating
    # reserved for it. available_current (the permit) was already captured by
    # _set_available_current_for_loads above. A ramping or unmetered EVSE
    # has no trustworthy draw; _pool_deduction leaves it at the signalled
    # current.
    for load in active_loads:
        if load.allocated_current > 0:
            load.allocated_current = round(
                _pool_deduction(load, load.allocated_current), 1
            )
    for load in all_loads:
        _draw = load.l1_current + load.l2_current + load.l3_current
        _LOGGER.debug(
            f"Final -- {load.entity_id} [{load.operating_mode}]: "
            f"allocated={load.allocated_current:.1f}A "
            f"available={load.available_current:.1f}A | "
            f"draw={_draw:.1f}A (L1:{load.l1_current:.1f} L2:{load.l2_current:.1f} L3:{load.l3_current:.1f})"
        )


def _pool_snapshot(
    site: SiteContext,
    start: tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints],
    left: tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints],
    parts: tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints],
) -> dict:
    """The three pools as plain rounded dicts - for display, never for maths.

    It exists because the watt figures the publisher shows used to be
    RE-DERIVED from the site's headroom terms, while these are the
    ``PhaseConstraints`` the distribution actually consulted - and the two
    disagreed on 95 of 223 scenarios, by up to 22 kW. Site Remaining Power,
    Remaining Current A/B/C and the grid and inverter remaining figures are
    now read FROM here (engine/hub_result.py), so the physical pool's two
    halves travel too, as ``grid`` and ``inverter``, and so does the solar
    pool's sun share, as ``sun``, which Solar Remaining Power / Current
    publish (start only: the distribution deducts from the pools, never from
    a part).

    The dataclass's own field list rather than a hand-written one, so a new
    ``PhaseConstraints`` field reaches the dump without a second edit (read
    once into ``_POOL_FIELDS``: ``asdict`` deep-copied every pool, a tenth of
    a cycle's time). The
    site's phase letters travel along because a single-phase snapshot would
    otherwise read as a three-phase site with two dead legs.
    """
    phases = "".join(
        letter
        for letter, value in zip(
            "ABC", (site.consumption.a, site.consumption.b, site.consumption.c)
        )
        if value is not None
    )

    def fields(pool: PhaseConstraints) -> dict:
        # 2 dp is ~5 W at 230 V: fine enough to catch a real discrepancy,
        # coarse enough that the dump is not a wall of float noise. ``netting``
        # is a bool and must survive un-rounded.
        return {
            key: value if isinstance(value, bool) else round(float(value), 2)
            for key, value in ((k, getattr(pool, k)) for k in _POOL_FIELDS)
        }

    snapshot = {"phases": phases}
    for name, begin, end in zip(("physical", "solar", "excess"), start, left):
        snapshot[name] = {"start": fields(begin), "left": fields(end)}
    for name, part in zip(("grid", "inverter", "sun"), parts):
        snapshot[name] = {"start": fields(part)}
    return snapshot


_POOL_FIELDS = tuple(f.name for f in dataclass_fields(PhaseConstraints))


def _set_available_current_for_loads(
    active_loads: list,
    inactive_loads: list,
    physical_pool: PhaseConstraints,
    solar_pool: PhaseConstraints,
    excess_pool: PhaseConstraints,
    site: SiteContext,
) -> None:
    """
    Set available_current - the permit ceiling - for every load.

    available_current is what the device *could* draw: the pool headroom
    capped by the device's hardware rating. It is informational, computed
    per-device, and may sum to more than the pool.

    - EVSE: the current it was signalled (its allocated_current).
    - Plug / tank the engine powered: the pool headroom left after
      higher-priority loads' real footprints, capped by the hardware rating.
      0 when the engine did not power it.
    - Inactive load: what it could get from the leftover capacity.

    Pools are reduced by each active load's footprint (real draw), per the
    allocated-current premise. (A pool is never changed in place - deduct()
    returns a new one - so the pools handed in are the ones walked.)
    """
    remaining, solar_rem, excess_rem = physical_pool, solar_pool, excess_pool

    # Active loads, in distribution order.
    for load in _sort_loads(active_loads):
        _set_potential_current(load, remaining, solar_rem, excess_rem, site)
        mask = load.active_phases_mask
        if load.device_type in (DEVICE_TYPE_EVSE, DEVICE_TYPE_POWER_STATION, DEVICE_TYPE_VARIABLE_LOAD):
            # A MODULATING load's permit is the current it was signalled.
            #
            # The permit is not merely informational for these two: it is what
            # the HA layer writes to the device (``entities/load.py`` commands
            # on ``available_current``), and a modulating device obeys the
            # number it is given. Handing one the pool headroom instead would
            # discard the sizing the distribution just did - which is exactly
            # what a power station used to get, taking the branch below and so
            # being commanded its full rating whenever it ran at all. Measured
            # on the SE17K pair: 2 392 W against a surplus of 0 W, and the same
            # 2 392 W at every surplus above it. It never modulated.
            load.available_current = round(load.allocated_current, 1)
        elif mask and load.allocated_current > 0:
            # A BINARY load the engine powered (plug, tank): pool headroom,
            # capped by the device's hardware rating. Informational here - the
            # command is on/off, so an over-generous figure costs nothing but
            # tells the user what the phase could still give.
            cap = load.rated_current or load.max_current
            load.available_current = round(
                max(0, min(remaining.get_available(mask), cap)), 1
            )
        else:
            load.available_current = 0
        # Reduce the pools by this load's real footprint before the next.
        footprint = _pool_deduction(load, load.allocated_current)
        if footprint > 0 and mask:
            remaining = remaining.deduct(footprint, mask)
            solar_rem, excess_rem = _deduct_from_sources(
                footprint, mask, solar_rem, excess_rem
            )

    # Inactive loads: what they could get from the leftover capacity.
    for load in inactive_loads:
        _set_potential_current(load, remaining, solar_rem, excess_rem, site)
        mask = load.active_phases_mask
        if not mask:
            load.available_current = 0
            continue
        phys_avail = remaining.get_available(mask)
        src_max = _source_limit(load, site, solar_rem, excess_rem, base=0)
        available = min(phys_avail, src_max)
        if available >= load.min_current:
            load.available_current = round(min(load.max_current, available), 1)
        else:
            load.available_current = 0


def _set_potential_current(load, remaining, solar_rem, excess_rem, site) -> None:
    """Per-leg current a Variable Load could be given on ALL its configured legs.

    Set only while it is sized on fewer (a charger switched to one phase): the
    phase advice must read what switching back would get, not what one leg
    gets. The same physical and mode-source limits an inactive load's permit
    reads, on the configured mask, from the pools left by the loads ranked
    ahead of it. No hardware cap here: the advice caps it at the device's max.
    Circuit-group limits are not in it (the advice is a hint, not a command).
    """
    mask = load.potential_phases_mask
    if not mask:
        return
    whole = replace(load, active_phases_mask=mask, phases=len(mask))
    load.potential_current = round(max(0.0, min(
        remaining.get_available(mask),
        _source_limit(whole, site, solar_rem, excess_rem, base=0),
    )), 1)


def _enforce_circuit_groups(site: SiteContext) -> None:
    """Enforce circuit group breaker limits (post-distribution capping).

    For each group, builds a PhaseConstraints pool from the group's current limit
    and walks members in priority order (highest urgency+priority first).
    Higher-priority loads keep their allocation; lower-priority loads get capped.
    """
    load_by_id = {c.load_id: c for c in site.loads}

    for group in site.circuit_groups:
        members = [load_by_id[mid] for mid in group.member_ids if mid in load_by_id]
        if not members:
            continue

        # Build group budget - per-phase limit on every phase the group's
        # members occupy. The group breaker limit is a property of the group's
        # wiring, independent of which site phases happen to have CT metering.
        group_phases = set()
        for m in members:
            if m.active_phases_mask:
                group_phases.update(m.active_phases_mask)
        group_pool = PhaseConstraints.from_per_phase(
            *(group.current_limit if p in group_phases else 0 for p in "ABC")
        )

        # Walk members in priority order (highest urgency+priority first → keeps allocation)
        sorted_members = _sort_loads(members)

        capped_any = False
        for load in sorted_members:
            mask = load.active_phases_mask
            if not mask or load.allocated_current == 0:
                continue

            avail = group_pool.get_available(mask)
            original = load.allocated_current
            capped = min(original, avail)

            if capped < load.min_current:
                capped = 0

            if capped != original:
                capped_any = True
                _LOGGER.debug(
                    "Circuit group '%s': %s capped %.1fA → %.1fA (group limit %.0fA)",
                    group.name, load.entity_id, original, capped, group.current_limit,
                )

            load.allocated_current = round(capped, 1)
            if capped > 0:
                group_pool = group_pool.deduct(capped, mask)

        if not capped_any:
            _LOGGER.debug("Circuit group '%s': all members within %.0fA limit", group.name, group.current_limit)


def _grid_basis(site: SiteContext):
    """``(rating, consumption)`` the grid half is sized from, or None when the
    site has no grid supply at all (off-grid without a connected generator)."""
    rating, consumption = site.main_breaker_rating, site.consumption
    if not site.is_off_grid and rating is None:
        # No breaker rating yet (a new hub starts empty, 3.0.0): the grid gives the loads nothing until
        # it is set - they run on solar and the battery only, as off-grid.
        return None
    if site.is_off_grid:
        if site.generator_rating <= 0 or site.generator_current is None:
            return None
        # Only on phases the site has: the reading cannot add one.
        rating, consumption = site.generator_rating, PhaseValues(*(
            g if c is not None else None
            for g, c in zip(
                (site.generator_current.a, site.generator_current.b, site.generator_current.c),
                (site.consumption.a, site.consumption.b, site.consumption.c),
            )
        ))
    return rating, consumption


def grid_headrooms_w(site: SiteContext, mask: str) -> tuple[Optional[float], Optional[float]]:
    """``(breaker, import)`` signed grid headroom (W) for a load on the phases in
    ``mask``: positive is what is still allowed, NEGATIVE is the shortage - the
    household alone is over the limit, with every managed load already off
    (``site.consumption`` has our draws taken out). The same arithmetic as
    ``_calculate_grid_limit``, unclamped, and kept apart because the two limits
    are different matters: the breaker (less the power buffer) is safety, the max
    import power the tariff's 15-minute block.

    A load spread over n phases is limited by its tightest phase times n.
    ``breaker`` None when there is no grid limit to judge by (off-grid),
    ``import`` None when no max import power is set. Read by the SG Ready heat
    pump (engine/hub_calculation._apply_sg_ready) for its Block and its release.
    """
    basis = _grid_basis(site)
    if basis is None or site.voltage <= 0:
        return None, None
    rating, consumption = basis
    buffer_per_phase = 0.0
    if site.power_buffer and site.power_buffer > 0:
        buffer_per_phase = (site.power_buffer / site.voltage) / (site.num_phases or 1)
    phases = {
        letter: rating - cons - buffer_per_phase
        for letter, cons in zip("ABC", (consumption.a, consumption.b, consumption.c))
        if cons is not None and letter in (mask or "")
    }
    if not phases:
        return None, None
    breaker = min(phases.values()) * len(phases) * site.voltage
    imported = (
        None if site.max_grid_import_power is None
        else site.max_grid_import_power - consumption.total * site.voltage
    )
    return breaker, imported


def grid_supply_w(site: SiteContext) -> Optional[float]:
    """What the grid can supply the whole site (W): the breaker less the power
    buffer over the phases the site has, capped by the max import power - the
    limits ``grid_headrooms_w`` judges by, as a site total. None without a grid
    limit (off-grid). Read by the SG Ready forecast peak, whose house forecast
    is a site total too."""
    basis = _grid_basis(site)
    if basis is None or site.voltage <= 0:
        return None
    rating, consumption = basis
    present = sum(1 for c in (consumption.a, consumption.b, consumption.c) if c is not None)
    if not present:
        return None
    breaker = rating * present * site.voltage - max(site.power_buffer or 0.0, 0.0)
    if site.max_grid_import_power is None:
        return breaker
    return min(breaker, site.max_grid_import_power)


def grid_headroom_w(site: SiteContext, mask: str) -> Optional[float]:
    """The tighter of the two (``grid_headrooms_w``), None when neither limit applies."""
    known = [h for h in grid_headrooms_w(site, mask) if h is not None]
    return min(known) if known else None


def _calculate_grid_limit(site: SiteContext) -> PhaseConstraints:
    """
    Calculate grid power limit based on main breaker rating and consumption.

    Grid power is per-phase and CANNOT be reallocated between phases.
    """
    # Off-grid: there is no grid feed, so the main breaker rating must not be
    # turned into phantom headroom (consumption reads 0 without grid CTs).
    # All power comes through the inverter pool. The exception is a generator
    # on the grid input while it is connected (JUG-13): it is a supply capped
    # at its own rating, and what it carries now counts as consumption from
    # it. Our loads' draws are NOT taken off that reading (the inverter half
    # already hands them back whole, ``_off_grid_held_supply``), so the room is
    # what the generator has left. Nothing can be exported to it, which the
    # off-grid gates elsewhere already say.
    basis = _grid_basis(site)
    if basis is None:
        return PhaseConstraints.zeros()
    rating, consumption = basis

    # Power buffer (W) is a safety margin kept unused on the grid. Spread it
    # across the phases as an extra per-phase deduction so it is honored on the
    # main-breaker limit even when no max_grid_import_power is configured.
    buffer_per_phase = 0.0
    if site.power_buffer and site.power_buffer > 0:
        buffer_per_phase = (site.power_buffer / site.voltage) / (site.num_phases or 1)

    # Calculate per-phase limits (only for phases that physically exist)
    limits = [
        max(0, rating - cons - buffer_per_phase) if cons is not None else 0
        for cons in (consumption.a, consumption.b, consumption.c)
    ]
    # A phase no grid CT reads has no grid feed to hand out (synthetic 0 A, not
    # a free breaker): only the inverters supply it.
    limits = [0 if gridless else lim for lim, gridless in zip(limits, site.gridless_phases)]

    # Grid charging not allowed (and has battery): no import at all. This used
    # to cap each phase at its export - but the export is inverter output, and
    # the inverter pool offers it already (_calculate_inverter_limit), so it
    # was counted twice: 5 kW of sun, a 1 kW house and a 2 kW battery offered
    # a car 7.36 kW and it imported 1.36 kW with grid charging off
    # (dev/tests/scenarios/features/test_grid_inverter_split.yaml).
    if not site.allow_grid_charging and site.battery_soc is not None:
        limits = [0, 0, 0]

    constraints = PhaseConstraints.from_per_phase(*limits)

    # Apply max grid import power limit (if configured)
    # This is a total (all-phase) constraint from the grid operator / smart meter.
    # The power buffer is already subtracted from max_grid_import_power upstream
    # (in run_hub_calculation) and from the per-phase breaker limits above.
    # Applied as a cap on combination fields (ABC, AB, AC, BC) - NOT by scaling
    # per-phase limits, which would be overly conservative for multi-phase loads.
    if site.max_grid_import_power is not None:
        total_consumption = consumption.total
        max_import_current = site.max_grid_import_power / site.voltage
        available_for_evs = max(0, max_import_current - total_consumption)
        constraints.ABC = min(constraints.ABC, available_for_evs)
        constraints = constraints.normalize()

    return constraints


def grid_overdraw(site: SiteContext) -> float:
    """What the grid carries for our managed loads beyond what the grid half
    grants them (A, over all phases; negative while inside the grant).

    Their share of the import is, per phase, the import with them on less the
    import they would leave (the consumption the feedback loop reconstructs).
    The grid half (``_calculate_grid_limit``) grants them the allowance, the
    breaker's room, or nothing with Allow Grid Charging off; whatever the grid
    carries for them beyond that is supply the inverter half offered and the
    inverters did not deliver. 0 off-grid, where there is no grid to carry it.

    Read by the saturation latch (engine/hub_calculation.
    _apply_saturation_latch).
    """
    if site.is_off_grid or site.net_grid_power is None:
        return 0.0
    carried = site.net_grid_power / site.voltage - site.consumption.total
    return carried - _calculate_grid_limit(site).ABC


def _get_household_per_phase(site: SiteContext) -> tuple[float, float, float]:
    """Get per-phase household consumption in Amps using best available data.

    Data hierarchy (best → worst):
    1. Per-phase household_consumption (from per-phase inverter output entities) - exact
    2. household_consumption_total (from single solar entity) - uniform estimate
    3. consumption from grid CT - visible only when site is importing, 0 when self-consuming
    """
    if site.household_consumption is not None:
        hh = site.household_consumption
        return tuple(v or 0 for v in (hh.a, hh.b, hh.c))
    phases = (site.consumption.a, site.consumption.b, site.consumption.c)
    if site.household_consumption_total is not None:
        uniform = (site.household_consumption_total / site.voltage) / (site.num_phases or 1)
        return tuple(uniform if p is not None else 0 for p in phases)
    return tuple(p or 0 for p in phases)


def _off_grid_held_supply(site: SiteContext) -> Optional[tuple[float, float, float]]:
    """Off-grid: per site phase (A), the supply our managed loads hold right now.

    Every pool is sized as "what the site could give our loads", so what a load
    is ALREADY drawing has to count as available to it, not as spent. Grid-tied
    the feedback loop does that: it takes each managed draw off the grid
    reading, and wherever solar or the battery was serving the draw it comes
    back as export (``engine/hub_calculation._apply_feedback_loop``). Off-grid
    that loop returns early - no CT reading ever contained the draws - so
    nothing handed them back, and the battery's discharge in flight, which
    carries them, was booked as spent: a 3 kW car behind a 1 kW house on a
    5 kW battery saw 1 kW left, under its minimum, was cut, and hunted. This is
    the term that hands it back, standing where the export stands grid-tied.

    It is the managed draw the feedback loop would have subtracted - the same
    SMOOTHED figure (``site.managed_phase_draws``), because the pools set it
    against the smoothed battery reading, and a raw draw leads that reading on
    every step. Measured on the closed loop in
    dev/tests/test_offgrid_battery_headroom.py: on the raw draw a car starting
    at the battery's 4 kW was handed a 6.8 kW pool the next cycle, commanded
    up to 20 A and asked 5.6 kW of the 5 kW battery; on the smoothed draw it
    holds 17.4 A and 5.0 kW from the first command. Without the engine's
    figure (the pure test tier) the loads' own draws stand in, which is the
    same number when nothing is filtered.

    With no battery at all the flow is not unknown but 0, and the sun is the
    whole supply: this is then what our loads hold plus the sun nothing uses
    (``_off_grid_unused_sun``), spread over the site's phases - solar less the
    household, the same identity with no rating to add.

    None on a grid-tied site, or with a battery whose flow is unknown - the
    pools set this against it, and keep their earlier form without it.

    Pure function - unit-testable.
    """
    if not site.is_off_grid:
        return None
    unused = _off_grid_unused_sun(site)
    if site.battery_power is None and unused is None:
        return None
    held = _held_draws(site)
    if unused is None:
        return held
    phases = (site.consumption.a, site.consumption.b, site.consumption.c)
    share = unused / (site.consumption.active_count or 1)
    return tuple(h + share if p is not None else h for h, p in zip(held, phases))


def _held_draws(site: SiteContext) -> tuple[float, float, float]:
    """Per site phase (A), what our managed loads draw: the engine's smoothed
    figure when it supplied one (see ``_off_grid_held_supply``), else the sum
    of the loads' own draws."""
    if site.managed_phase_draws is not None:
        return tuple(site.managed_phase_draws)
    return tuple(managed_phase_draws(site))


def _off_grid_unused_sun(site: SiteContext) -> Optional[float]:
    """Off-grid with NO battery at all: the sun nothing is using (A, signed).

    With no pack and no grid the sun is the site's whole supply, so what our
    loads may have is solar less the household; less what they already hold,
    it is the sun no one is drawing. Every off-grid pool used to be sized from
    the battery's flow, and with no battery that term was taken as unread: the
    solar pool had nothing at all (a Solar Only car got 0 A in 3 kW of spare
    sun) and the physical pool fell back to the gross solar figure, the house
    never taken off (a Standard car was handed the house's own share again
    and climbed on it) - dev/tests/scenarios/features/
    test_off_grid_no_battery.yaml.

    An off-grid array with no pack follows demand, so its output - and a solar
    figure derived from output sensors - is house + our draws, and this is 0:
    the sun it is not asked for shows nowhere. Only a solar production sensor
    read apart from the house the output sensors measure can show it. Negative
    when the house and our loads outrun that reading, which takes our loads
    back down with it.

    Where it is 0 by identity the engine probes for the sun instead, and its
    offer rides here (``site.sun_probe``, engine/hub_calculation.
    _apply_sun_probe), so every pool carries it and caps it alike.

    "No battery" is the calculator's usual test (see ``_charge_allowance``):
    no battery power and no SOC. None anywhere else, and where nothing
    measures the house (``household_unknown``).
    """
    if (
        not site.is_off_grid
        or site.battery_power is not None
        or site.battery_soc is not None
        or household_unknown(site)
    ):
        return None
    return (
        (site.solar_production_total or 0) / site.voltage
        - sum(_get_household_per_phase(site))
        - sum(_held_draws(site))
        + site.sun_probe
    )


def discharge_headroom_unknown(site: SiteContext) -> bool:
    """True when the battery's spare discharge cannot be offered at all.

    The headroom is rating − flow, and with the flow unread (no battery power
    sensor, or one past its INPUT_STALE_TIMEOUT - engine/readers._stale_guard
    holds the last reading until then) it is unknown in both directions. It
    used to be taken as 0 beside a solar production sensor, offering the whole
    rating - but a self-consumption battery is rarely idle: the discharge
    carrying our own car already comes back as export when the feedback loop
    hands the car's draw back, so taking the flow as 0 offered it twice, and
    the car rose until the battery hit its rating and the grid carried the
    rest: 32 A and 1.36 kW past a 2 kW import allowance, 3.36 kW past a 0 W one
    (dev/tests/scenarios/features/test_battery_power_unread.yaml). So
    grid-tied nothing is offered on the battery's word until the reading
    returns; what it really gives still reaches our loads through the meter,
    as that export. Off-grid there is no meter, and the rating stays beside a
    measured solar figure - a derived one already contains the discharge.

    Shared with engine/hub_result.py, whose Battery Remaining Power must not
    advertise what the pool will not grant.
    """
    return site.battery_power is None and (
        site.solar_is_derived or not site.is_off_grid
    )


def household_unknown(site: SiteContext) -> bool:
    """True off-grid with no figure for the household at all: no inverter
    output sensors, and a battery whose power is not read
    (engine/hub_calculation._apply_household_figures builds neither the
    per-phase nor the total figure then). Solar + battery power is such a
    site's one measure of what it draws, and without the battery's half of it
    nothing measures what the inverters are already carrying.

    The inverter pool hands out nothing then (_calculate_inverter_limit), and
    engine/hub_result.py publishes no Solar Remaining Power: with no house to
    take off, what the sun leaves spare is unknown, not 0 W and not the whole
    production.
    """
    return (
        site.is_off_grid
        and site.household_consumption is None
        and site.household_consumption_total is None
    )


def sun_power(site: SiteContext) -> float:
    """The site's solar production (W), the batteries' discharge left out.

    Wherever a member knows its production this is solar_production_total.
    From the meter alone (``site.solar_is_metered``) that figure is the export
    with our loads handed back plus the batteries' charge, and the export
    carries their DISCHARGE too: the car the battery covers comes back as
    export once its draw is handed back, so 3 kW of sun read 6992 W by day and
    4000 W at night (dev/tests/test_gridtied_inverter_pool.py). Battery power
    is + discharging, so export - battery power is export + charge -
    discharge: the sun the house does not use itself (the rest reaches no
    meter). With the battery's power unread nothing takes the discharge off.

    Current Solar Power publishes it (engine/hub_result.py), and the house on
    the inverters is built on it (``_house_on_inverters``).
    """
    if site.solar_is_metered:
        return max(0.0, site.total_export_power - (site.battery_power or 0))
    return site.solar_production_total or 0


def _house_on_inverters(site: SiteContext, flow: float) -> float:
    """What the household already takes from the inverters (A), our loads off.

    That share is inside the inverters' rating before our loads get any of it,
    so the rating caps the inverter pool at the rating LESS this
    (``_calculate_inverter_limit``). ``flow`` is the battery's signed flow in A
    (+ discharging), 0 when unread.

    - Off-grid, or any site with a per-phase household (read through the
      inverters' output and input sensors, ``household_per_phase``): the
      household, less what the grid carries of it on each phase. Not "solar +
      flow − export": an output sensor can read a load port, so solar derived
      from it carries the grid passing through a hybrid (and misses what
      leaves by the grid port) - 5.4 kW of house on a 3 kW one at a 2 kW
      allowance, which cut the car to 0 and back
      (dev/tests/scenarios/features/test_inverter_rating_cap.yaml).
    - Everywhere else, the inverter side's own balance: solar + battery flow
      is what the inverters supply, and what does not leave as export (our
      draws handed back included) is the house's. Exact with a solar sensor;
      with none, the sun the house uses itself never reaches a meter and only
      the battery's share is seen.
      The solar there is ``sun_power``, not the engine's figure: that one
      carries the discharge feeding our own loads, so the house came out as
      the whole discharge - at night a car the battery carried at 17.4 A was
      cut to 0 A under a 6 kW rating and restarted, and by day it settled at
      21.6 A where 30.4 A fit an 8 kW one
      (dev/tests/test_gridtied_inverter_pool.py).
    """
    consumption = (site.consumption.a, site.consumption.b, site.consumption.c)
    if site.is_off_grid or site.household_consumption is not None:
        return sum(
            max(0.0, house - grid)
            for house, grid in zip(_get_household_per_phase(site), consumption)
            if grid is not None
        )
    solar = sun_power(site) / site.voltage
    exported = sum(
        e for e in (site.export_current.a, site.export_current.b, site.export_current.c)
        if e is not None
    )
    return max(0.0, solar + flow - exported)


def _build_inverter_constraints(
    site: SiteContext, total_pool: float, per_phase_pool=None
) -> PhaseConstraints:
    """Build PhaseConstraints for inverter-limited power (solar/battery/excess).

    For ASYMMETRIC inverters, and for every inverter OFF-GRID: power is a
    flexible pool, per-phase capped by the leg's rating minus household.
    For SYMMETRIC inverters grid-tied: power is fixed per-phase -
    ``per_phase_pool`` ``(a, b, c)`` when the caller knows where it is, else
    total_pool / num_phases - capped by inverter_max_power_per_phase.

    Off-grid a symmetric inverter is pooled too. Grid-tied its extra output
    lands a third on each phase and the rest is exported; off-grid there is
    nothing to export to - it delivers what each phase draws, from a battery
    and a sun on the shared DC side, so the whole pool can reach one phase as
    far as that leg carries it. Its leg rating is the configured per-phase one,
    or a third of its total - what symmetric means for the legs. Split into
    thirds instead, a single-phase car on a 4 kW battery with 1.5 kW of house
    was offered 3.6 A of its 10.9 A and never started, and with no per-phase
    rating configured one that did climbed to 19.6 A on a 2 kW leg
    (dev/tests/scenarios/features/test_off_grid_3ph_symmetric.yaml).
    """
    max_per_phase = site.inverter_max_power_per_phase / site.voltage if site.inverter_max_power_per_phase else float('inf')
    pooled = site.inverter_supports_asymmetric or site.is_off_grid
    if pooled:
        if (
            not site.inverter_supports_asymmetric
            and not site.inverter_max_power_per_phase
            and site.inverter_max_power
        ):
            max_per_phase = site.inverter_max_power / (site.num_phases or 1) / site.voltage
        pools = (total_pool, total_pool, total_pool)
    else:
        even = total_pool / site.num_phases
        pools = per_phase_pool or (even, even, even)
    # Either way the inverter phase already serving the household can only
    # hand the remainder to loads.
    phases = [
        min(pool, max(0, max_per_phase - hh)) if cons is not None else 0
        for pool, hh, cons in zip(
            pools,
            _get_household_per_phase(site),
            (site.consumption.a, site.consumption.b, site.consumption.c),
        )
    ]
    if pooled:
        return PhaseConstraints.from_pool(*phases, total_pool)
    return PhaseConstraints.from_per_phase(*phases)


def _calculate_inverter_limit(site: SiteContext) -> PhaseConstraints:
    """
    The inverters' half of the physical pool: their net supply beyond the house.

    Returns PhaseConstraints for ALL phase combinations.
    Solar and battery share the same inverter, so per-phase and total inverter limits
    apply to their combined output.

    THE IDENTITY every configuration satisfies: what our loads may be offered
    is the supply the site can reach less the household,

        import allowance + solar + usable discharge rating − household,

    and the physical pool reaches it as two halves, BOTH read with our loads
    off (the feedback loop's reconstruction). The grid half is the allowance
    less the import the site would show (``_calculate_grid_limit``). This
    half is the export the site would show plus the battery's headroom:

        export with our loads off + (discharge rating − battery flow)

    - the NET supply the inverters put out beyond the house. By the site's
    energy balance that is solar + rating − household less whatever of the
    house the grid carries, which the grid half has already counted.

    It used to be GROSS - solar + (rating − discharge in flight) - and that
    only lands on the identity where "solar" is itself the export-derived
    figure (no output sensors, no solar sensor: after the feedback loop it is
    export + charge). Everywhere else the inverter's output was counted twice
    (dev/tests/scenarios/features/test_grid_inverter_split.yaml,
    dev/tests/test_gridtied_inverter_pool.py). With a dedicated solar sensor or
    a PV inverter's output sensor, the production the house already takes was
    offered again - a 5 kW pool where 4 kW is right, 1 kW over a 0 W import
    allowance, and past the breaker where the breaker binds. On a series
    hybrid read through its output sensor, whose derived solar is output −
    battery, the discharge in flight carries our own loads, so a battery-fed
    car's draw was booked as spent: at a 0 W allowance it was cut and hunted,
    at 2 kW its pool shrank one-for-one with its draw. Off-grid the export is
    the managed draw our loads hold (``_off_grid_held_supply``, which stands
    where the export stands grid-tied) - the same formula, which 8d3553e
    introduced there.

    Signed flow: a charging battery's charge comes back to our loads. Below the
    SOC minimum the rating drops out and the flow in flight still comes off, so
    our loads get the sun's surplus and never the pack.

    With the battery's flow unread the flow term is 0, and grid-tied no
    headroom is offered on the battery's word (``discharge_headroom_unknown``,
    which hub_result shares): the pool is the export the meter measures.
    Off-grid with the flow unread there is no export to start from, and the
    gross sum stays. With no battery at all the flow is 0, not unread: the
    held supply then carries the sun nothing uses too, and the pool is solar
    less the household (``_off_grid_unused_sun``).

    For ASYMMETRIC inverters: Solar+battery power can be allocated to any phase.
    For SYMMETRIC inverters: Solar+battery power is fixed per-phase.
    """
    # Off-grid with no figure for the household at all (household_unknown)
    # nothing measures what the inverters are already carrying. The grid
    # phases are synthetic zeros, so the fallback in _get_household_per_phase
    # would read the house as 0 and hand the whole rating out as headroom,
    # over the rating by exactly the house. Hand out nothing instead: the same
    # the site already gets when it can read neither solar nor battery.
    if household_unknown(site):
        _LOGGER.debug(
            "Off-grid with no household figure (no inverter output, battery "
            "power unread) - no inverter capacity for managed loads"
        )
        return PhaseConstraints.zeros()

    dischargeable = bool(
        site.battery_soc is not None
        and site.battery_soc >= _discharge_floor(site)
        and site.battery_max_discharge_power
    )
    rating = site.battery_max_discharge_power / site.voltage if dischargeable else 0.0
    if discharge_headroom_unknown(site):
        rating = 0.0

    flow = site.battery_power / site.voltage if site.battery_power is not None else 0.0
    held = _off_grid_held_supply(site)
    per_phase = None
    if site.is_off_grid and held is None:
        # Off-grid, battery flow unread: solar + the rating (see above).
        solar_current = (
            site.solar_production_total / site.voltage
            if site.solar_production_total else 0
        )
        total_inverter_current = solar_current + rating
    else:
        if site.battery_discharge_ceiling is not None:
            # A meter-only hybrid seen at its limit: the battery adds no more
            # than it gave then (the latch keeps this at or above the flow).
            rating = min(rating, site.battery_discharge_ceiling / site.voltage)
        headroom = rating - flow
        exports = (site.export_current.a, site.export_current.b, site.export_current.c)
        spare = [
            None if e is None else e + h
            for e, h in zip(exports, held or (0.0, 0.0, 0.0))
        ]
        total_inverter_current = max(
            0.0, sum(x for x in spare if x is not None) + headroom
        )
        # A SYMMETRIC inverter's supply stays on the phase it is on, grid-tied:
        # each phase offers its own spare plus its even share of the battery's
        # headroom (off-grid it pools - _build_inverter_constraints).
        # Split evenly instead, a phase whose house takes more than its share
        # of the output was handed the other phases' export on top of the
        # whole breaker - the inverter output serving that house, credited
        # again: 15 A of house on A of a 6 kW array, and a car on A was
        # permitted 24.5 A where 18.7 A was left, 30.8 A through a 25 A
        # breaker (dev/tests/scenarios/features/test_grid_inverter_split.yaml).
        per_phase = tuple(
            0.0 if x is None else max(0.0, x + headroom / site.num_phases)
            for x in spare
        )

    if total_inverter_current == 0:
        return PhaseConstraints.zeros()

    constraints = _build_inverter_constraints(site, total_inverter_current, per_phase)

    # The inverters' rating, less what the house already takes from them - on
    # every site, not only off-grid: the output serving the house is inside
    # the rating before our loads get any of it. Capped at the FULL rating, a
    # hybrid near it offered its whole rating beside a big house; it clipped
    # and the grid carried the rest - 3 kW of sun and 3 kW of house on a 5 kW
    # inverter permitted a car 21.7 A where 8.7 A was left, 3 kW past a 0 W
    # import allowance (dev/tests/scenarios/features/test_inverter_rating_cap.
    # yaml). Cap combination fields (not per-phase) - same principle as grid
    # limit.
    if site.inverter_max_power:
        max_total_current = max(
            0.0,
            site.inverter_max_power / site.voltage - _house_on_inverters(site, flow),
        )
        constraints.ABC = min(constraints.ABC, max_total_current)
        constraints = constraints.normalize()

    return constraints


def _calculate_site_limit(
    site: SiteContext,
) -> tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints]:
    """
    Step 1: Calculate absolute site power limit (prevents breaker trips).

    Returns ``(physical, grid, inverter)``: the pool and its two halves, each
    PhaseConstraints for ALL phase combinations (Multi-Phase Constraint
    Principle). The halves are returned so the published figures can show
    them rather than work them out again (see _pool_snapshot).

    Always includes grid + inverter (solar + battery when SOC >= min).
    Mode-specific limits are handled by per-load ceilings, not by reducing
    the physical pool.
    """
    grid_constraints = _calculate_grid_limit(site)
    inverter_constraints = _calculate_inverter_limit(site)
    constraints = grid_constraints + inverter_constraints

    _LOGGER.debug(f"Site limit: grid={grid_constraints.ABC:.1f}A + "
                 f"inverter={inverter_constraints.ABC:.1f}A = "
                 f"total={constraints.ABC:.1f}A")

    return constraints, grid_constraints, inverter_constraints


def _calculate_solar_surplus(
    site: SiteContext,
) -> tuple[PhaseConstraints, PhaseConstraints]:
    """
    Step 2: Calculate solar available power.

    Returns ``(pool, sun)``, PhaseConstraints for ALL phase combinations. The
    pool is what Solar Only / Solar Priority loads are offered; ``sun`` is its
    sun's share - the same pool built without the battery's surplus (the
    discharge rating above the SOC target), so the export plus the charge the
    sun is putting into the pack, less the pack's discharge the export
    carries. Solar Remaining Power publishes ``sun`` (engine/hub_result.py)
    rather than working "solar less the house" out a second time: that
    re-derivation had no house to take off wherever no production sensor
    feeds the household total, and published the whole production - 3000 W
    where the sun and a 1 kW house leave 2000 W - or, from the meter alone,
    the battery's discharge carrying our car (dev/tests/
    test_gridtied_inverter_pool.py, test_site_remaining_power.py).

    Export current IS the measured surplus per phase (derived from grid CT).
    If battery_power data is available and battery is charging, add it back
    to surplus - self-consumption hides this solar power from the grid CT.

    For ASYMMETRIC inverters: Solar/battery power is a flexible pool.
    For SYMMETRIC inverters: Solar/battery power is fixed per-phase.
    """
    # Export current IS the solar surplus per phase.
    # No consumption subtraction needed (export is already net).
    #
    # Battery awareness (self-consumption systems):
    # 1. Battery CHARGE hides surplus from export - add it back.
    #    (solar power absorbed by battery is available if load draws instead)
    # 2. Battery DISCHARGE potential when SOC > target - add remaining capacity.
    #    (self-consumption keeps battery idle unless there's demand, but the
    #    load CAN create that demand, making the discharge available)
    #
    # Inverter headroom constraint on discharge:
    #    Battery discharge goes through the inverter. If solar already maxes out
    #    the inverter, there's no room for additional battery discharge.
    #    base_pool (export + charge_back) ≈ solar - household.
    #    estimated_solar ≈ base_pool + household.
    #    Discharge headroom = inverter_max - estimated_solar.
    #
    # Off-grid there is no export to read, and the surplus our loads already
    # hold has to come back to them the way the feedback loop hands it back as
    # export on a grid-tied site - ``_off_grid_held_supply``. Without it only
    # the battery terms were left, and a Solar load's own draw moved them
    # one-for-one against it (less charge, more discharge): the car hunted on
    # the surplus it was using.
    export = site.export_current
    held = _off_grid_held_supply(site)
    if held is not None:
        export = PhaseValues(*(
            None if e is None else e + h
            for e, h in zip((export.a, export.b, export.c), held)
        ))

    charge_back = 0
    discharge_potential = 0
    discharge_drain = 0

    if site.battery_power is not None:
        # Charge absorption: battery_power < 0 = charging
        if site.battery_power < 0:
            charge_back = abs(site.battery_power) / site.voltage
        # Discharge potential: unused discharge capacity when SOC > target
        if (site.battery_soc is not None and site.battery_soc_target is not None and
                site.battery_soc > site.battery_soc_target and
                site.battery_max_discharge_power):
            actual_discharge = max(0, site.battery_power) / site.voltage
            max_discharge = site.battery_max_discharge_power / site.voltage
            discharge_potential = max(0, max_discharge - actual_discharge)
        # At/below target the battery is NOT surplus. A discharge here is
        # covering a load deficit, which props the grid CT up and inflates
        # the export the surplus is derived from - strip it back out so
        # Solar loads cannot quietly drain the battery.
        elif site.battery_power > 0:
            discharge_drain = site.battery_power / site.voltage

    # Limit discharge by inverter headroom: additional discharge only fits in
    # the capacity the inverter is not already using for solar plus the
    # discharge in flight.
    if site.inverter_max_power and discharge_potential > 0:
        inverter_max_current = site.inverter_max_power / site.voltage
        actual_discharge = max(0, site.battery_power or 0) / site.voltage
        if (
            site.household_consumption_total is not None
            or site.inverter_net_per_phase is not None
        ):
            # Accurate: solar_production_total comes from a dedicated solar
            # entity or was derived from the inverter output sensors, so the
            # inverter's current output is simply solar + in-flight discharge.
            estimated_output = (
                site.solar_production_total / site.voltage + actual_discharge
            )
        else:
            # Estimate from CT readings (derived mode). When the site is
            # exporting, the export already CONTAINS the battery discharge
            # (export = solar + discharge − household), so adding the
            # discharge would double-count it. When the battery is only
            # covering local load the CT reads ~0 and the discharge is
            # invisible. The inverter's output is at least the larger of the
            # two views.
            export_total = export.total if export else 0
            base_pool = export_total + charge_back
            household = site.consumption.total or 0
            estimated_output = max(base_pool + household, actual_discharge)
        inverter_headroom = max(0, inverter_max_current - estimated_output)
        discharge_potential = min(discharge_potential, inverter_headroom)

    def build(battery_adjustment_total: float) -> PhaseConstraints:
        if _phases_netted(site):
            # The meter sums the phases: the surplus is the site's NET flow
            # (an importing phase cancels an exporting one) and any phase may
            # take it - the load's phase imports what the others export, billed
            # as nothing. Breakers bound each phase through the physical pool.
            net = sum(f for f in _reconstruct_signed_per_phase(site, 0.0) if f is not None)
            total = max(0.0, net + battery_adjustment_total)
            legs = [
                total if cons is not None else 0.0
                for cons in (site.consumption.a, site.consumption.b, site.consumption.c)
            ]
            constraints = PhaseConstraints.from_pool(*legs, total)
            if site.inverter_max_power:
                household = sum(_get_household_per_phase(site))
                constraints.ABC = min(constraints.ABC, max(0, site.inverter_max_power / site.voltage - household))
                constraints = constraints.normalize()
            return constraints
        # Off-grid a symmetric inverter pools as well - see _build_inverter_constraints.
        per_phase = None
        if not (site.inverter_supports_asymmetric or site.is_off_grid):
            # Symmetric: per-phase export + battery adjustment = per-phase
            # surplus, which _build_inverter_constraints caps by the per-phase
            # inverter capacity left after the household. (Grid-tied, so export
            # is the site's own, None on exactly the phases consumption is.)
            battery_adjustment_per_phase = battery_adjustment_total / (
                site.export_current.active_count or site.consumption.active_count or 1
            ) if battery_adjustment_total else 0
            per_phase = tuple(
                0 if e is None else (e or 0) + battery_adjustment_per_phase
                for e in (export.a, export.b, export.c)
            )
        constraints = _build_inverter_constraints(
            site, (export.total if export else 0) + battery_adjustment_total, per_phase
        )

        # Apply total inverter limit if configured, accounting for household.
        # Cap combination fields (not per-phase) - same principle as grid limit.
        if site.inverter_max_power:
            max_total = site.inverter_max_power / site.voltage
            household = sum(_get_household_per_phase(site))
            max_for_loads = max(0, max_total - household)
            constraints.ABC = min(constraints.ABC, max_for_loads)
            constraints = constraints.normalize()
        return constraints

    constraints = build(charge_back + discharge_potential - discharge_drain)
    # The sun's share: the battery's surplus left out, and the discharge in
    # flight - inside the export above the target, stripped as drain below
    # it - taken off either way.
    sun = build(charge_back - max(0, site.battery_power or 0) / site.voltage)

    _LOGGER.debug(f"Solar available constraints ({'asymmetric' if site.inverter_supports_asymmetric else 'symmetric'}): {constraints}, sun's share {sun.ABC:.1f}A")

    return constraints, sun


def _charge_allowance(site: SiteContext) -> float:
    """The rate the site's battery is PERMITTED to take, as a sink allowance.

    0 when no battery is configured or the one configured is at/above its full
    SOC - a full battery draws nothing, so leaving its rating in an allowance
    would make the sum unreachable exactly when the site is dumping the most
    energy. Otherwise ``battery_max_charge_power``, which the engine has already
    narrowed to whatever our own charge control is enforcing (see
    ``excess_margin`` and ``engine/fleet.charge_power_total``).
    """
    battery_present = site.battery_power is not None or site.battery_soc is not None
    battery_full = (
        site.battery_soc is not None
        and site.battery_soc_full is not None
        and site.battery_soc >= site.battery_soc_full
    )
    if not battery_present or battery_full:
        return 0.0
    return site.battery_max_charge_power or 0


def _reconstruct_placement(site: SiteContext, *, net: bool = False):
    """The load-off reconstruction: ``(export_w, battery_restored_w)``.

    Every figure the Excess verdict decides on is read as the site would read it
    *with our own managed loads off* - that is what makes the number stable
    enough to decide with, since a load that is running must not suppress the
    verdict that engaged it. This is the part of that reconstruction that
    depends on the grid readings, split out because ``excess_margin`` is no
    longer its only consumer: the forecast's charge-limit advice steers on the
    same reconstructed export (see ``engine/hub_result._compute_charge_advice``).

    Off-grid there are no readings at all, so nothing is reconstructed from
    them: export is 0 and the managed draws are handed back wholesale.
    ``_apply_feedback_loop`` returns early there (the grid readings are
    synthetic zeros that never contained the draws), so without that a load's
    own consumption would come straight out of the battery's charge rate and
    suppress the very margin that engaged it - the verdict would chatter every
    cycle. Adding it back makes each load a probe: drawing power makes a
    curtailing inverter ramp up, and the margin settles at the site's *true*
    surplus, which is otherwise invisible off-grid.

    Grid-tied, ``_apply_feedback_loop`` has already taken the draws off the grid
    readings, which is the load-off state for every watt the inverter served by
    exporting less. What it cannot see is the watt served by CHARGING THE
    BATTERY LESS on a site whose phases are unbalanced: the battery's rate falls
    site-wide while the draw is subtracted from one phase, and on a phase that
    still reads net import the subtraction is clamped at zero instead of showing
    up as export. The margin then dropped the moment the load engaged - the
    on/off cycling of #41.

    So finish the reconstruction the same way the site would: give the freed
    power back to the battery, up to the headroom it actually has, and restore
    the per-phase demand that charging represents. Whatever the battery cannot
    take stays where the feedback loop put it, on the export side. A saturated
    (or full, or absent) battery has no headroom, so nothing moves and this is
    exactly the plain gross reading - and a battery sitting on an enforced
    charge limit is saturated in precisely that sense, which is why narrowing
    the allowance to the enforced rate cannot make the verdict move when a load
    starts: the load's draw was taken off the grid readings, the battery has no
    room to be handed it back, so it stays on the export side and the margin is
    unchanged.

    The export term is GROSS and clamped per phase: an export limit is physical
    and contractual per exported flow, so a site pushing 30 A out on two phases
    while pulling 10 A in on the third is exporting 30 A, not 20 A. Import on
    one phase never buys export headroom on another.

    It is also the PHYSICAL export - every watt at the meter, whatever produced
    it. The Excess verdict wants only the SOLAR share and nets the battery's
    discharge off this figure itself (see ``excess_margin``); the charge-limit
    advice wants the physical number, because the meter is the plant it steers,
    and it handles a discharging pack in its own arithmetic instead (the
    battery term goes negative, and a charge cap cannot force a discharge - see
    ``calculations.recommended_charge_limit``). Two consumers, one
    reconstruction, and the mode-dependent part stays with the consumer that
    cares.

    Pure function - unit-testable.
    """
    # battery_power is positive discharging, negative charging.
    charge_power = max(0.0, -(site.battery_power or 0))
    managed_draw = (
        sum(sum(c.get_site_phase_draw()) for c in site.loads) * site.voltage
    )

    if site.is_off_grid:
        return 0.0, managed_draw

    headroom = (
        max(0.0, _charge_allowance(site) - charge_power)
        if (site.battery_power or 0) <= 0
        else 0.0  # discharging: the freed power stops the discharge first
    )
    battery_restored = min(managed_draw, headroom)
    # Charging is symmetric across the phases that exist, so the restored
    # demand lands per phase - which is why it can cancel export on one
    # phase without touching the import on another. Summed GROSS by default
    # and NET on request; see _reconstruct_signed_per_phase for why both are
    # correct and which consumer wants which.
    per_phase = (
        battery_restored / site.export_current.active_count / site.voltage
        if battery_restored and site.export_current.active_count
        else 0.0
    )
    signed = _reconstruct_signed_per_phase(site, per_phase)
    if net:
        export = sum(v for v in signed if v is not None)
    else:
        export = sum(max(0.0, v) for v in signed if v is not None)
    return export * site.voltage, battery_restored


def _phases_netted(site: SiteContext) -> bool:
    """The grid-tied site's meter sums the phases for billing (hub option
    *Phases are billed*, GitHub issue 23): surplus is the site's net total and
    any phase may take it. Off-grid already pools, and an asymmetric inverter
    already places its output on any leg."""
    return site.phases_summed_for_billing and not site.is_off_grid


def _reconstruct_signed_per_phase(site: SiteContext, restored_per_phase: float):
    """Per-phase load-off export in AMPS, SIGNED - ``[a, b, c]``, None where the
    phase does not exist.

    Split out because whether an importing phase CANCELS an exporting one is the
    caller's question, not this function's, and the two answers are both right:

    * **Gross** (clamp each phase at 0, then sum) for anything facing the export
      LIMIT - the limit is contractual per exported flow, so a site pushing 30 A
      out on two phases while pulling 10 A in on the third is exporting 30 A,
      not 20 A. Slovenia meters it that way.
    * **Net** (sum the signed values) for anything asking whether there is
      SURPLUS - with A and B importing 1 A each and C exporting 2 A the site has
      nothing spare, and a load put on C would simply import.

    Pure function - unit-testable.
    """
    return [
        None if exp is None else exp - (cons or 0) - restored_per_phase
        for exp, cons in (
            (site.export_current.a, site.consumption.a),
            (site.export_current.b, site.consumption.b),
            (site.export_current.c, site.consumption.c),
        )
    ]


def reconstructed_export_power(site: SiteContext) -> float:
    """Export in watts as the site would read it with our managed loads off.

    The steering signal for the forecast's charge-limit advice, and the same
    number the Excess verdict places against its allowance - see
    ``_reconstruct_placement`` for why it is not simply the CT reading. Its
    load-invariance is the property the advice needs: an engaged Excess load
    drawing kilowatts must not look like an export shortfall, or the advice
    would be steering on our own loads instead of on the site's real surplus.
    (Above the destination those loads ARE subtracted, deliberately and once,
    as ``excess_draw_w`` - see ``calculations.recommended_charge_limit``.)

    Pure function - unit-testable.
    """
    export, _ = _reconstruct_placement(site)
    return export


def excess_load_draw_power(site: SiteContext) -> float:
    """Watts drawn right now by the loads in an Excess operating mode.

    The measured draw, phase-mapped, which is the same figure the reconstruction
    above credits back to the site. Above the battery's destination this is what
    the battery yields to: the Excess loads get the surplus first and the
    battery only absorbs what they cannot (see
    ``calculations.recommended_charge_limit``).

    Pure function - unit-testable.
    """
    return (
        sum(
            sum(c.get_site_phase_draw())
            for c in site.loads
            if c.mode_behavior in (BEHAVIOR_EXCESS, BEHAVIOR_BINARY_EXCESS)
        )
        * site.voltage
    )


def _outranking_draw_power(site: SiteContext) -> float:
    """Watts drawn right now by the managed loads ranked ABOVE the Excess tier.

    Standard, Continuous, Solar Priority, Solar Only - every load the
    distribution serves before the Excess tier. Their draw is production the
    site has already chosen to place, so the Excess verdict must read it as
    placed, not hand it back as if our loads were off (see ``excess_margin``).
    A boosting tank is demoted to the Excess tier and so is NOT counted here:
    the verdict that engaged it must not be suppressed by its own draw.

    Pure function - unit-testable.
    """
    return (
        sum(
            sum(c.get_site_phase_draw())
            for c in site.loads
            if c.dynamic_control and c.mode_priority < EXCESS_URGENCY_TIER
        )
        * site.voltage
    )


def excess_figures(site: SiteContext, hysteresis: float = 0.0) -> tuple:
    """``(margin, absorbed, charge_off)``: the watts by which the site is over the
    point where Excess mode triggers, and the two figures the forecast verdict's
    top-up is sized on. ``excess_margin`` is the first alone.

    Excess means the site can no longer place its own production anywhere else:
    the grid export allowance is used up AND the battery is taking all it can.
    Both sinks are summed, so one number decides Excess for every load -

        margin = (export - battery discharge + battery charge power
                  + our own managed draws - draws ranked above Excess)
               - (export allowance + battery charge allowance - hysteresis)

    (off-grid the battery's allowance is less the trigger margin - see the
    term itself.)

    ONLY THE EXCESS TIER IS HANDED BACK. The reconstruction below takes every
    managed load off; the loads ranked above Excess are then put back, because
    a Solar Priority car or a Continuous pump is a place the site has CHOSEN to
    put its production, served before any Excess load. Handing their draw back
    too read it as surplus the battery could not take. Kozolec, 3 Oct 2026
    (off-grid, 3 kW charge allowance, SOC 16 %): the pack charging 1963 W plus
    the Solar Priority pond EVSE's 2185 W and the filter's 51 W read +1699 W
    against the latched 2500 W - Excess on, the tank boosting to 75 C - while
    the EVSE alone had already taken the whole 1199 W the reconstruction
    called surplus; across the morning the pack drained from 32 % to 10 %.
    The excess POOL keeps the full load-off figure: the distribution hands it
    out in rank order, so those loads take their share of it first anyway
    (``_calculate_excess_available``).

    The export term is GROSS and clamped per phase: an export limit is physical
    and contractual per exported flow, so a site pushing 30 A out on two phases
    while pulling 10 A in on the third is exporting 30 A, not 20 A. Import on one
    phase never buys export headroom on another.

    And the discharge counts AGAINST it, unclamped and identically on every
    site: only the site's own production can trigger Excess. Stored energy on
    its way out of the meter is not surplus - it is yesterday's surplus being
    sold, and an Excess load engaging on it would be charging a car from the
    house battery; stored energy serving the house or an engaged load is not
    surplus either, and it must count against the margin or an off-grid load
    out-drawing the charge allowance vouches for itself forever while the pack
    drains. See the term itself for the conservation identity that makes one
    signed subtraction cover every inverter work mode, grid-tied and off-grid
    alike.

    Every figure is read as the site would read it *with its Excess-tier loads
    off* - that is what makes the number stable enough to decide with: a load
    that is running must not suppress the verdict that engaged it. Grid-tied, the
    feedback loop has already taken the draws off the grid readings, and the
    managed-draw term finishes the job by handing the freed power back to the
    battery's charge headroom (see the term itself); off-grid, where there are
    no readings at all, it is added wholesale.

    - where ``margin >= 0`` means Excess is on. The value is what the Excess
    tier has left, in watts, ONLY when read with ``hysteresis=0``: called with
    the latch's band it answers the verdict and overstates that by exactly the
    band, which is why ``_calculate_excess_available`` gates on one reading and
    sizes on the other. Callers need nothing else; the breakdown goes to the
    debug log.

    A sink contributes its allowance only while it can actually absorb:

    - **No grid** (off-grid site): export allowance is 0 - nothing can leave.
    - **No battery configured**, or **battery at/above its full SOC**: charge
      allowance is 0. A full battery draws no charge power, so leaving its rating
      in the allowance would make the sum unreachable exactly when the site is
      dumping the most energy.
    - **A battery being held below its rating**: the allowance is the rate it is
      PERMITTED to take, which is what ``site.battery_max_charge_power`` carries.
      Same principle as the full battery, one step short of it: while our own
      charge control holds an inverter's register at, say, 6.5 kW of a 10 kW
      rating - the battery parked at its destination - the missing 3.5 kW is not
      a place this site can put production either, and counting it would make
      the sum unreachable for as long as the hold lasts, which is precisely when
      the surplus Excess loads exist to soak up appears.
      Only actual enforcement narrows it; a battery merely *advised* a lower rate
      still charges at its rating. The engine assembles the number
      (``engine/fleet.charge_power_total``) - this stays one figure in watts.

    Zero counts as on, because it is the saturated case - export sitting at the
    allowance *and* the battery pulling its maximum charge rate is precisely
    "nothing more can be absorbed".

    ``hysteresis`` widens the band once Excess is engaged so a load doesn't
    chatter at the trigger point. It shrinks the allowance rather than shifting
    the margin, and the allowance is clamped at zero - otherwise a site with no
    allowance at all would report a pool larger than the power it actually has.

    A site with no allowance therefore sits exactly at 0: off-grid with a full
    battery. That is correct rather than degenerate - a full battery cannot take
    another watt, and an off-grid inverter in that state is curtailing. The loads
    that read the plain verdict do run there: the hot water tank's boost setpoint,
    a plug on its near-full trigger, and a modulating Excess load at its minimum
    current (a margin of 0 is a pool of 0, and the minimum is a floor while the
    verdict holds - see _source_limit). It self-corrects rather than self-limits:
    if production cannot cover them, the battery discharges, SOC falls below full,
    its charge allowance returns - and the discharge itself counts against the
    margin, so the verdict clears even when the engaged draws exceed the
    returned allowance. Without that term the correction was capped at the
    charge rate: any combined draw above it kept vouching for itself while the
    pack drained, and falling SOC never let go.

    The reconstruction itself - the export the site would read with our loads
    off, and the share of their freed power the battery would take - lives in
    ``_reconstruct_placement``, because the forecast's charge-limit advice
    steers on the same figures. The solar-only subtraction stays HERE rather
    than there: the advice steers the meter, so it wants the physical export,
    and a discharging pack is handled inside its own arithmetic.

    ``absorbed`` is the watts the site is placing, before the allowance comes
    off - the ceiling on any pool - and ``charge_off`` the battery's charge as it
    would read with our loads off (what it takes now plus the draw handed back
    to it), which the forecast verdict's top-up gives to the Excess loads.

    Pure function - unit-testable.
    """
    # battery_power is positive discharging, negative charging.
    charge_power = max(0.0, -(site.battery_power or 0))
    managed_draw = (
        sum(sum(c.get_site_phase_draw()) for c in site.loads) * site.voltage
    )

    export_allowance = 0.0 if site.is_off_grid else (site.excess_export_threshold or 0)
    # The rate the battery is PERMITTED to take, not its nameplate rating - the
    # engine narrows this scalar to whatever our charge control is actually
    # enforcing (see the docstring). Everything else is unchanged by that: a
    # narrower allowance is a smaller headroom in exactly the same way a
    # partly-charged battery is, so the draw add-back keeps cancelling.
    charge_allowance = _charge_allowance(site)
    # The trigger margin, once for the sinks together: a sink at its limit is
    # held slightly under it - an inverter curtailing at the export limit, a
    # BMS at its charge limit - so a trigger exactly AT the limit never fires.
    # Grid-tied the export threshold already sits the margin below the export
    # limit; off-grid the battery is the only sink, so the margin comes off its
    # allowance. Kozolec (2026-10-03): its BMS holds charging at about
    # 3.5 kW, and entered as 3500 W the battery never read as taking all it
    # may - it had been set to 3000 W to make Excess fire at all.
    if site.is_off_grid and charge_allowance > 0:
        charge_allowance = max(0.0, charge_allowance - (site.excess_trigger_margin or 0.0))
    # NET, not gross: this is the SURPLUS question. With A and B importing 1 A
    # each and C exporting 2 A the site has nothing spare - a load put on C
    # would simply import - so the signed sum is 0 and Excess is off. The
    # charge-limit advice reads the same reconstruction GROSS, because it
    # steers the meter against a contractual export limit; see
    # _reconstruct_signed_per_phase. The pool is built on this same net basis
    # (_calculate_excess_available), and the two must never disagree: a gross
    # verdict beside a net pool would engage Excess on an unbalanced site and
    # then hand out nothing, leaving modulating loads pinned at their minimum
    # on GRID power.
    export, battery_restored = _reconstruct_placement(site, net=True)

    # SIGNED DISCHARGE, ONE TERM FOR EVERY SITE. Only the site's own production
    # can be surplus; stored energy on its way out never is. The subtraction is
    # exactly power conservation, which is why one UNCLAMPED term covers every
    # inverter work mode on every site:
    #
    #     export - battery_discharge == production - consumption
    #
    # The cases fall out of it:
    #
    # * battery SELLING to the grid (Deye "Selling First", a slot with sell
    #   semantics, a scheduled sell-down) - subtracted in full, so a pack
    #   emptying itself into the meter can never trigger Excess;
    # * battery serving the HOUSE - counts against the margin: a site whose
    #   loads or household run on stored energy is placing nothing, and the
    #   verdict must read that, not clamp it away. This is what releases the
    #   off-grid site (export ≡ 0, so the term is the bare signed discharge):
    #   the wholesale draw add-back has no headroom cap there, and without the
    #   discharge counting against it, engaged loads out-drawing the charge
    #   allowance vouched for themselves indefinitely while the pack drained -
    #   evening, clouds, nothing ever released them. Grid-tied the same watts
    #   used to clamp at zero; the only verdict that moves is the corner where
    #   the allowance is also ~0 (a zero-export site with a full battery at
    #   night), which used to read Excess-on while the pack discharged into
    #   the house - the signed term reads it off, correctly;
    # * real PV surplus - a charging or idle battery subtracts nothing, so
    #   every daylight figure on a Zero-Export-to-CT site is unchanged.
    #
    # By conservation the margin is the LOAD-OFF surplus against the allowance
    # - the #41 stay-on identity, on- and off-grid alike: an engaged draw
    # served by the inverter appears in the reconstructed export (grid-tied)
    # or the draw add-back (off-grid), and one served by the pack is cancelled
    # by this term. The off-grid probe survives intact: a curtailing inverter
    # ramps production to serve the draw, the discharge stays 0 and the margin
    # holds; a draw landing on stored energy shows up here and releases.
    #
    # Where it lands, and why the per-phase semantics survive: at the site-level
    # AGGREGATION POINT, on the watts ``_reconstruct_placement`` returns, never
    # on the phase figures. Those are gross and clamped per phase because an
    # export limit is per exported flow; battery power is a SITE quantity (one
    # pack behind one inverter, no per-phase reading exists), so it can only be
    # netted against the site total - the same shape as ``battery_restored``,
    # which is likewise a site figure. Subtracting it phase by phase would let
    # one phase's import cancel another's export, the exact semantics the gross
    # clamp exists to prevent. On an unbalanced site the gross sum can exceed
    # the net export, so part of a house-served discharge is still netted off;
    # that errs on the side of reading LESS surplus, which is the safe
    # direction for a verdict that must fire only on production.
    #
    # ``site.battery_power`` is positive discharging, negative charging - the
    # raw sensor value, uninverted, summed across the fleet
    # (``engine/readers`` → ``fleet.battery_power_total``), so the clamp below
    # keeps a charging pack out of this term entirely. The charge-allowance
    # side is untouched: a discharging battery still absorbs nothing. With no
    # battery power reading the term is 0 - the degraded mode can only fail
    # to release, never refuse to engage.
    discharge = max(0.0, site.battery_power or 0)
    # Off-grid with no battery the sun no one draws has nowhere to go - it is
    # surplus by definition, and the one figure that measures it is the same
    # the pools use (_off_grid_unused_sun; 0 on a demand-following array read
    # through its output alone). Without it the margin held our own draw only,
    # and an Excess car sat at its minimum in 3 kW of spare sun.
    unused_sun = (_off_grid_unused_sun(site) or 0.0) * site.voltage

    allowance = max(0.0, export_allowance + charge_allowance - hysteresis)
    outranking = _outranking_draw_power(site)
    absorbed = (
        export - discharge + charge_power + battery_restored + unused_sun
        - outranking
    )
    margin = absorbed - allowance

    _LOGGER.debug(
        "Excess margin %+.0fW: placing %.0fW (export %.0fW - battery discharge"
        " %.0fW + battery charge %.0fW + freed to battery %.0fW of %.0fW"
        " managed draw - %.0fW drawn above the Excess tier) vs allowance %.0fW"
        " (export %.0fW + battery %.0fW - hysteresis %.0fW)",
        margin,
        absorbed,
        export,
        discharge,
        charge_power,
        battery_restored,
        managed_draw,
        outranking,
        allowance,
        export_allowance,
        charge_allowance,
        hysteresis,
    )
    return margin, absorbed, charge_power + battery_restored


def excess_margin(site: SiteContext, hysteresis: float = 0.0) -> float:
    """Watts by which the site is over the point where Excess mode triggers
    (see ``excess_figures``)."""
    return excess_figures(site, hysteresis)[0]


def _margin_verdict(site: SiteContext) -> bool:
    """The surplus half of the verdict: the margin, read with the latch's band."""
    return excess_margin(site, site.excess_hysteresis) >= 0


def _excess_verdict(site: SiteContext, load: LoadContext) -> bool:
    """Is Excess engaged for this load this cycle? The plain verdict, no pool arithmetic.

    Same test ``_calculate_excess_available()`` gates the pool on, and the same
    one the engine's latch has already settled: by the time the calculator runs,
    ``site.excess_hysteresis`` is the widened band while engaged and 0 while not,
    so reading the margin with it reproduces the latch's answer exactly. Kept
    separate because the pool is not the verdict - a margin of 0 IS Excess (the
    saturated case) and yet buys a pool of 0 amps.

    The forecast verdict (``site.forecast_excess``, the engine's latch - see
    calculations/forecast_excess.py) is OR-ed in: the day's sun will overfill the
    battery, so every reader of this verdict behaves as if it were full - once it
    is time for THIS load (``load.early_start_ok``: its minimum power can spend the
    planned energy before the battery is next full). A tank that boosts on the
    setpoint heats at once whatever the pool, so it must not be sent early.
    """
    return (site.forecast_excess and load.early_start_ok) or _margin_verdict(site)


def _forecast_topup_w(site: SiteContext, absorbed: float, charge_off: float) -> float:
    """Watts the forecast verdict adds to the Excess pool this cycle (0 when it
    is off): the solar the battery is absorbing, up to the paced rate.

    The battery's charge is read as it would be with our loads off
    (``charge_off``, as everything the pool is sized on is), so a load that
    starts and takes its power out of the charge does not shrink the top-up it
    is running on. Capped at ``absorbed`` as well - everything the site is
    placing with its loads off - so a charge the margin already counted (a
    battery charging above the allowance our control holds it to) is never
    promised twice.
    """
    if not site.forecast_excess:
        return 0.0
    return min(max(0.0, min(charge_off, site.forecast_excess_pace_w)), max(0.0, absorbed))


def _forecast_topup_per_phase(site: SiteContext) -> float:
    """The top-up as amps per phase that exists - the battery's charge is
    symmetric across the phases, like ``battery_restored`` in the placement."""
    count = site.export_current.active_count
    if not site.forecast_excess or not count or site.voltage <= 0:
        return 0.0
    _, absorbed, charge_off = excess_figures(site, 0.0)
    return _forecast_topup_w(site, absorbed, charge_off) / count / site.voltage


def _calculate_excess_available(site: SiteContext) -> PhaseConstraints:
    """
    Step 3: Calculate excess available power.

    Returns PhaseConstraints for ALL phase combinations.
    Excess mode only charges once the site has run out of places to put its own
    production - see excess_margin() for what that means.

    For ASYMMETRIC inverters: Excess power can be allocated to any phase.
    For SYMMETRIC inverters: Excess power is divided per-phase.

    THE VERDICT DECIDES WHETHER THE POOL EXISTS; THE MARGIN DECIDES ITS SIZE,
    AND THE TWO READ THE HYSTERESIS DIFFERENTLY. The verdict takes it, because
    it is the latch's release band - a running load must ride a momentary dip at
    its minimum instead of being cut. The SIZE must not: a deadband on a
    decision is not surplus, and counting it handed out watts the site never
    had for exactly as long as a load stayed engaged. Measured live
    (2026-09-07): the published margin read 989 W where the site's reconstructed
    export was 489 W over its threshold, the whole difference being the 500 W
    hysteresis, and two loads sized themselves on it.
    """
    margin_on = _margin_verdict(site)
    if not (margin_on or site.forecast_excess) or site.voltage <= 0:
        return PhaseConstraints.zeros(netting=True)

    # The SIZE is the whole load-off surplus, the draws ranked above Excess
    # included: the distribution deducts those loads first, in rank order, so
    # leaving them in the margin too would take them off twice.
    #
    # The forecast verdict (calculations/forecast_excess.py) tops it up with the
    # solar the battery is absorbing - up to the paced rate - because the pool
    # is otherwise empty exactly while the battery soaks up the sun. Without a
    # surplus verdict of its own (the battery still charging inside its
    # allowance) the margin is negative and holds nothing: the pool IS the
    # top-up. The top-up is spread per phase like the battery's own charge
    # (``topup_phase``), which the symmetric arm below needs: there each phase
    # is bounded by its own flow, and a battery absorbing the sun leaves none.
    margin0, absorbed, charge_off = excess_figures(site, 0.0)
    outranking = _outranking_draw_power(site)
    topup = _forecast_topup_w(site, absorbed, charge_off)
    margin = (margin0 + outranking if margin_on else 0.0) + topup
    if topup:
        margin = min(margin, absorbed + outranking)
    total = margin / site.voltage
    topup_phase = (
        topup / site.export_current.active_count / site.voltage
        if topup and site.export_current.active_count
        else 0.0
    )

    if site.inverter_supports_asymmetric or site.is_off_grid or _phases_netted(site):
        # The inverter can put its output on any leg, so the site total is the
        # only bound and a single-phase load may reach all of it. A meter that
        # sums the phases makes that true for billing whatever the inverter
        # does: the load's phase imports what the others export. Same shape as
        # the gross asymmetric pool; ``netting`` only changes how it is read.
        #
        # OFF-GRID joins this branch, and must: the symmetric arm below bounds
        # each phase by its own grid FLOW, and off-grid there is no grid to
        # have a flow. Every phase read 0 there, so ``min(own_phase, ABC)``
        # offered nothing anywhere and an Excess load on an off-grid site could
        # never be allocated - seen live on the kozolec diagnostics
        # (2026-09-09): pool ``A 0.0, B 0.0, C 0.0`` against ``ABC 1.45``.
        # The bound it was reaching for does not exist off-grid either: it is
        # there to stop a load driving its own phase into IMPORT, and nothing
        # can be bought without a grid. What really limits a leg there is the
        # inverter's own per-phase output, and the physical pool already
        # enforces that - every call site takes ``min(phys_avail, src_max)``.
        #
        # Deliberately NOT bounded by the phase's own measured flow, which is
        # what the symmetric arm below does. That bound assumes the leg's share
        # of production is fixed, so its present flow is its headroom. An
        # asymmetric inverter answers a load appearing on one leg by sending
        # more output THERE, so its headroom exceeds what that leg happens to
        # be exporting now, and measuring it would under-allocate. Two arms,
        # two different physics; do not unify them.
        constraints = PhaseConstraints.from_pool(total, total, total, total)
    else:
        # Symmetric: each phase is bounded by its OWN export flow, and the site
        # total is bounded by the allowance. Two bounds, both physical, neither
        # derived from the other.
        #
        # It used to charge every phase a THIRD of the allowance
        # (``flow[i] + (total - sum(flows)) / 3``), so a single-phase load could
        # reach only a third of the site's surplus however much its own phase
        # was exporting. A third of the allowance is not a bound that exists:
        # the export limit is contractually a site TOTAL, and a 3x25 A
        # connection exporting 15/20/25 A is compliant rather than pegged at
        # 20/20/20. Measured on the rig (2026-09-08): a 2 400 W station on
        # phase C was held to 1 564 W while C exported 4 965 W and the site had
        # 4 394 W of surplus, and every unabsorbed watt showed up one-for-one
        # as net grid swing - 1 974 W of it against a 2 188 W solar swing.
        #
        # The phase's own flow prevents import BY CONSTRUCTION: readings are
        # post-feedback, so this is the phase's position WITHOUT the load, and
        # taking all of it brings that phase to exactly zero export, never
        # below. ``_excess_permits`` reads the same expression, so the bound and
        # the guard cannot disagree - which returns the guard to the job it
        # describes, catching the deliberate overshoot a BINARY load takes.
        #
        # The battery needs no share here. Its flow reaches the phases through
        # the inverter, so a measured grid flow already contains it; only the
        # site TOTAL has to account for it, and ``margin`` does.
        #
        # ``total`` is deliberately not clamped: inside the verdict's release
        # band the margin can be negative, every phase then reads negative, and
        # ``_excess_permits`` is what keeps a running load alive on the verdict.
        phases = [
            0.0 if f is None else min(total, max(0.0, f))
            for f in _reconstruct_signed_per_phase(site, -topup_phase)
        ]
        constraints = PhaseConstraints.from_pool(*phases, total)
    constraints.netting = True
    _LOGGER.debug(
        f"Excess constraints ({'asymmetric' if site.inverter_supports_asymmetric else 'symmetric'}, net): {constraints}"
    )
    return constraints


def _discharge_floor(site: SiteContext) -> float:
    """The SOC the battery's rating is in the physical pool down to: the
    minimum, or off-grid the lower freeze floor - below the minimum that
    rating is the tanks' and heaters' alone (_freeze_reserve)."""
    floor = site.battery_soc_min or 0
    if site.battery_soc_freeze_floor is not None:
        floor = min(floor, site.battery_soc_freeze_floor)
    return floor


def _freeze_reserve(site: SiteContext) -> bool:
    """Between the freeze floor and the minimum: the battery carries the tanks
    and heaters (at their away setpoint, control/hot_water_tank) and nothing
    else."""
    return (
        site.battery_soc is not None
        and _discharge_floor(site) <= site.battery_soc < (site.battery_soc_min or 0)
    )


def _below_soc_target(site: SiteContext) -> bool:
    """Check if battery SOC is below target."""
    return (site.battery_soc is not None and site.battery_soc_target is not None
            and site.battery_soc < site.battery_soc_target)


def _rank(load: LoadContext) -> tuple[int, int]:
    """Distribution rank - the same key _sort_loads() serves loads in."""
    return (load.mode_priority, load.priority)


def _load_power(load: LoadContext, site: SiteContext) -> float:
    """Watts this load draws while running: its permit on every phase it spans.

    ``max_current`` is per-phase, and for a binary load it IS the load's rating
    (min == max == rating / (voltage × phases)), so this recovers the plate
    rating exactly whatever the phase count.
    """
    phases = len(load.active_phases_mask or "A")
    return load.max_current * phases * site.voltage


def _inverter_covers_load(load: LoadContext, site: SiteContext) -> bool:
    """Is there room under the inverter's RATING to source this load's draw?

    The SOC-gated binary modes hand out a permit on the strength of stored
    energy alone. That says nothing about the path: while the inverters are
    already putting out everything they are rated for, one more binary load
    cannot be served from the battery at all - its power comes from the grid
    (or, off-grid, pushes the inverters past their plate rating). This gate is
    the second half of the dual gate: SOC says there IS energy, this says the
    inverter can still deliver it. No rating configured (None/0) or no output
    reading → unlimited, the pre-gate behavior.

    **Evaluated with the load off** (issue #41's discipline - a gate a load's
    own draw can flip is a gate that suppresses itself). The load-off output is
    the current output minus the draws that would go away if this load, and
    everything it outranks, were shed:

        freed   = max(0, shed_draw − net_grid)      (net_grid: + import, − export)
        covered = rating − (output − freed) >= load's own rated power

    Two subtleties are why ``freed`` is not simply the shed draw:

    * **Grid import caps the add-back.** A draw the site is IMPORTING for is
      not part of what the inverters are delivering, so shedding it frees no
      inverter capacity. Without this cap, a load whose power comes from the
      grid while the inverters sit at their rating would credit itself with its
      own draw, the gate could never fail once the load was on, and issue #17
      would survive for every load that was already running when saturation
      arrived. When the site is EXPORTING the same term goes the other way and
      credits the export: that output is already on the AC bus and the load can
      have it by displacing it, no extra inverter capacity needed.
    * **Only outranked draws count.** Loads served BEFORE this one keep their
      share of the output (the distributor will not take it back), while loads
      this one outranks would be shed in its favour - so their draw is capacity
      this load may claim. Without this a running low-priority load would lock
      a higher-priority one out of a saturated inverter, undoing preemption.

    This gate is about the inverter's RATING only. Whether the energy exists at
    all stays the SOC gate's and the source pools' business.
    """
    rating = site.inverter_max_power
    output = site.inverter_output_total
    if not rating or output is None:
        return True

    shed_current = sum(
        sum(c.get_site_phase_draw())
        for c in site.loads
        if c is load or _rank(c) > _rank(load)
    )
    # Signed on purpose: importing eats into the add-back, exporting adds to it.
    net_grid = site.net_grid_power or 0.0
    freed = max(0.0, shed_current * site.voltage - net_grid)
    headroom = rating - (output - freed)
    needed = _load_power(load, site)
    covered = headroom >= needed
    if not covered:
        _LOGGER.debug(
            "Inverter coverage denied for %s: needs %.0fW, load-off headroom "
            "%.0fW (rating %.0fW − output %.0fW + freed %.0fW)",
            load.entity_id,
            needed,
            headroom,
            rating,
            output,
            freed,
        )
    return covered


def _excess_phase_is_importing(load: LoadContext, site: SiteContext) -> bool:
    """Is any phase this load occupies already BUYING power?

    This is the guard the Excess behaviors need, and it has to be asked of the
    phase's own FLOW.

    It used to be asked of the phase's slice of the surplus POOL, which is a
    different question and a numerically terrible one. That slice is the
    residue of a 200:1 cancellation - ``grid[i] - (sum(grid) - total) / 3`` - so
    at a +50 W site margin each phase's share is ~0.07 A, arrived at by taking
    ~15.33 A off ~15.4 A. A few hundredths of an amp of asymmetry flips its
    sign: CT rounding, or one phase's meter a sample behind precisely because
    it is the only phase a load perturbs. Measured on the Docker rig
    (2026-09-08): pool slices of ``A=0.1, B=-0.1, C=0.1`` on a healthy site
    total, and a tank on phase B flapping on a 16 second cycle while that phase
    was exporting 15.4 A.

    A phase's flow is not marginal in that way - it either buys or it does not,
    by amps rather than hundredths.

    Overshooting a phase's export is still ALLOWED. A binary load takes its
    whole rating by design, and ``3ph_battery/test_excess.yaml`` pins both
    halves of that: a plug on a phase already importing 2.25 A gets nothing,
    while a plug on a phase exporting 7.75 A takes its full 8.7 A even though
    that is more than the phase had.

    Readings are post-feedback, so a load's own draw has already been taken
    out: this asks what the phase is doing WITHOUT the load in question.
    """
    mask = load.active_phases_mask or ""
    # The forecast verdict's top-up is the battery's charge handed to the loads:
    # it is part of what each phase would export without that charge.
    flows = _reconstruct_signed_per_phase(site, -_forecast_topup_per_phase(site))
    if _phases_netted(site):
        # The meter sums the phases: a phase that buys is paid for by the
        # others' export, so only the site as a whole can be buying.
        return sum(f for f in flows if f is not None) < 0
    return any(
        letter in mask and flow is not None and flow < 0
        for letter, flow in zip("ABC", flows)
    )


def _excess_permits(load: LoadContext, site: SiteContext, pool: float) -> bool:
    """May this Excess load run? ONE rule for both Excess behaviors.

    They used to differ by a watt, and that watt inverted the rank order at the
    threshold: the modulating behavior started on the verdict, the binary one
    demanded ``pool > 0``, so a pool of exactly 0 started the LOWER-ranked
    modulating load while the higher-ranked binary one sat out - and a single
    watt of surplus swapped them back.

An Excess load is refused on a phase that is BUYING - starting or already
    running. Buying power is the one thing it exists to avoid, and a phase that
    has turned around is not a momentary dip: it stays turned around until the
    household on it changes.

    The running carve-out that used to sit here was too generous. A tank that
    started while its phase exported kept drawing 2 kW from the grid
    indefinitely once the household on that phase grew past the inverter's
    share of it (rig, 2026-09-08: phase B importing 18.8 A with the tank
    happily heating on it). The release band is a SITE-level idea and is
    handled where it belongs - the hysteresis inside ``_excess_verdict`` - so
    a running load still rides a dip in the site's margin without needing to
    ride its own phase into import.

    Otherwise the SITE's verdict decides, not the phase's slice of the pool. A
    binary load's whole rating overshoots the pool by design, so an empty pool
    is no more of an objection at 0 W than at 1 W, and the threshold sits
    deliberately below the export limit (by ``excess_trigger_margin``): at a
    pool of zero there is still real headroom in front of it, which is what
    that lead time is for.
    """
    if _excess_phase_is_importing(load, site):
        return False
    if site.forecast_excess and not load.early_start_ok:
        # not this load's turn yet: the battery's charge handed to the loads
        # (the forecast top-up) is not its pool either
        _, absorbed, charge_off = excess_figures(site, 0.0)
        pool = max(0.0, pool - _forecast_topup_w(site, absorbed, charge_off) / site.voltage)
    return pool > 0 or _excess_verdict(site, load)


def _source_limit(
    load: LoadContext,
    site: SiteContext,
    solar: PhaseConstraints,
    excess: PhaseConstraints,
    base: float = 0,
    excess_ahead: "Optional[float]" = None,
) -> float:
    """The mode's source limit (_mode_source_limit); in the freeze reserve
    every load but a tank is held to the sun's share - the solar pool, which
    below the target is what the physical pool held before the battery's
    rating went back in for the tanks (_discharge_floor)."""
    limit = _mode_source_limit(load, site, solar, excess, base, excess_ahead)
    # Pacing holds an Excess-mode load to its planned energy over the time left.
    # Here rather than in the Excess pool: the cap is per load (its own
    # setting, phases and minimum), the pool is shared, and this is the one
    # place every call site - both passes and the permit of an inactive load -
    # reads a load's ceiling from.
    if load.pace_cap_current is not None and load.mode_behavior in (
        BEHAVIOR_EXCESS,
        BEHAVIOR_BINARY_EXCESS,
    ):
        # a load whose minimum is under 2 A is running at half of it, not at 1 A
        running = (
            load.l1_current + load.l2_current + load.l3_current
            >= min(PACE_RUNNING_DRAW_A, load.min_current / 2)
        )
        limit = pace_limit(limit, load.pace_cap_current, load.min_current, running)
    if _freeze_reserve(site) and load.device_type != DEVICE_TYPE_HOT_WATER_TANK:
        return min(limit, base + solar.get_available(load.active_phases_mask))
    return limit


def _mode_source_limit(
    load: LoadContext,
    site: SiteContext,
    solar: PhaseConstraints,
    excess: PhaseConstraints,
    base: float = 0,
    excess_ahead: "Optional[float]" = None,
) -> float:
    """Compute source-limited maximum allocation for a load.

    Returns the maximum per-phase current this load may receive based on its
    mode behavior and available energy sources. Physical pool limits are applied
    separately by the caller. Switches purely on ``load.mode_behavior`` - the
    operating mode and device type never enter here.

    Args:
        base: Current this load has already taken from the source pools (so
              the ceiling includes it) - its BOOKED footprint, never its permit
              base: the two differ while it draws below its minimum, and the
              pools still hold the difference. See _fill_ceiling.
        excess_ahead: Pass 1 only - the Excess surplus (A on this load's mask)
              left after every higher-ranked load's CLAIM, or None when nothing
              ahead has claimed any (this load is the first consumer). Excess
              loads start in rank order: a lower-ranked one starts only while
              something is left - see _allocate_minimums.
    """
    mask = load.active_phases_mask
    behavior = load.mode_behavior

    # Binary smart-plug behaviors - on/off, never grid. With a battery the
    # battery is the stored-solar buffer, and each mode drains it only to a
    # progressively higher SOC floor; with no battery they fall back to a
    # live-surplus rule.
    #
    # Every SOC-derived permit below is a DUAL gate: stored energy (SOC) AND a
    # path for it (_inverter_covers_load). SOC alone would hand out a permit the
    # inverter has to fill from the grid whenever it is already saturated
    # (ISSUES #17). The flow-derived permits need no such gate - an export-driven
    # verdict is already proof the power is on the AC bus.

    # Solar Priority: run while the battery is above its minimum SOC.
    if behavior == BEHAVIOR_BINARY_ABOVE_MIN:
        if site.battery_soc is not None:
            soc_min = site.battery_soc_min or 0
            if site.battery_soc > soc_min and _inverter_covers_load(load, site):
                return load.max_current
            return 0
        behavior = BEHAVIOR_SOLAR_ONLY

    # Solar Only: run while the battery is above its target SOC (only the
    # above-target band counts as stored surplus).
    if behavior == BEHAVIOR_BINARY_ABOVE_TARGET:
        if site.battery_soc is not None:
            if site.battery_soc_target is None:
                return 0
            if not _inverter_covers_load(load, site):
                return 0
            if site.battery_soc > site.battery_soc_target:
                return load.max_current
            # Catch-up: all or nothing at the rating, so the sun the battery is
            # absorbing (never its discharge) has to cover the whole rating.
            if load.catch_up_active and base + solar.get_available(mask) >= load.max_current:
                return load.max_current
            return 0
        behavior = BEHAVIOR_SOLAR_ONLY

    # Excess: run while the battery is near-full, OR whenever the site is
    # exporting - export can reach the threshold before the battery fills
    # (battery charge-rate limited). With no battery it is purely
    # export-driven.
    #
    # Only the near-full shortcut is SOC-derived, so only it takes the inverter
    # gate: "the battery cannot absorb any more" is not evidence that the
    # inverter can pass this load's draw, and a full battery next to a saturated
    # inverter is exactly the grid-draw case. A saturated inverter then falls
    # THROUGH to the export rule rather than answering 0 - a clipping inverter
    # can still be exporting, and a load that displaces export costs the
    # inverter no extra output.
    if behavior == BEHAVIOR_BINARY_EXCESS:
        # Near-full only counts while the sun still produces (site.sun_recent):
        # a full pack after sunset is stored energy, not curtailed sun.
        if site.battery_full_in_sun and _inverter_covers_load(load, site):
            return load.max_current
        # A fixed-power load of the early-start group (``early_start_ok`` is
        # True here only while the group is due) was judged on the ENERGY it
        # can spend before the battery is next full, at the power it really
        # pulls, with a band on each side (calculations/forecast_excess.py). The
        # instantaneous pool - the sun the battery is absorbing right now - is
        # a different, much smaller measure at dawn, and re-testing a running
        # load against it withdrew it after its minimum run while an idle one
        # was let start again after its rest: Kozolec's boiler, 20 Oct 2026,
        # five 5-minute cycles in 47 minutes. A load that cannot vary its power
        # cannot follow a pool anyway, so the group's verdict stands for it
        # until the group releases. The importing guard still applies.
        if site.forecast_excess and load.early_start_ok and not _excess_phase_is_importing(load, site):
            return load.max_current
        if excess_ahead is not None and excess_ahead <= 0:
            return 0
        pool = excess.get_available(mask) if excess_ahead is None else excess_ahead
        if not _excess_permits(load, site, pool):
            return 0
        return load.max_current

    if behavior == BEHAVIOR_FULL_POWER:
        return load.max_current

    if behavior == BEHAVIOR_SOLAR_PRIORITY:
        if _below_soc_target(site):
            if load.catch_up_active:
                # Catch-up: the sun would overfill the battery anyway. The solar
                # pool below the target is the sun's charge the battery is
                # absorbing - never the battery's discharge.
                return min(
                    load.max_current,
                    max(load.min_current, base + solar.get_available(mask)),
                )
            return load.min_current  # Grid-backed minimum only
        return max(load.min_current, base + solar.get_available(mask))

    if behavior == BEHAVIOR_SOLAR_ONLY:
        if _below_soc_target(site):
            if load.catch_up_active:  # as for Solar Priority above
                return min(load.max_current, base + solar.get_available(mask))
            return 0  # Battery needs to charge
        return base + solar.get_available(mask)

    if behavior == BEHAVIOR_EXCESS:
        # The verdict starts this load, the pool only sizes it. A modulating
        # load cannot run below its minimum, so while Excess is engaged the
        # minimum IS the floor - held there while the momentary pool is smaller
        # than it, and followed upward once the pool exceeds it. That is the
        # same start edge the binary Excess loads have always had: they engage
        # on threshold-hit even though their whole rating overshoots the pool.
        #
        # Gating the start on the pool instead leaves a modulating load stuck at
        # 0 forever on the site the pool is smallest at: with our charge control
        # tracking the export overshoot the standing margin sits AT the trigger
        # (a pool of 0 amps - saturated, which is Excess by definition), peaking
        # only between register writes. The pool is checked first because it is
        # free and, above zero, decides on its own: the pool exists only while
        # the verdict is on.
        #
        # Release is untouched - the latch's hysteresis on the reconstructed
        # margin (which adds this load's own draw back) is what lets go.
        #
        # The verdict starts only the FIRST Excess consumer, though. Behind a
        # higher-ranked load that has claimed the surplus, this load starts -
        # and keeps running - only while something is left after that claim
        # (``excess_ahead``; a claim is the permit, not the momentary draw,
        # so a tank that has just been permitted its 2 kW counts in full).
        # It need not cover this load's own minimum: 500 W left after the
        # tank still starts a 1.4 kW EVSE at its floor, exactly as the verdict
        # would. Nothing left means this load yields to the rank above it -
        # two 2 kW steps do not both engage on a 300 W surplus.
        if excess_ahead is not None and excess_ahead <= 0:
            return 0
        e_avail = excess.get_available(mask)
        if excess_ahead is not None:
            # Sized on what the claims ahead leave, too: a load about to start
            # (claimed, not yet drawing) has not reduced the pool, and this
            # load must not be handed the surplus it is about to take. In pass
            # 2 ``base`` is what this load has already taken of it.
            e_avail = min(e_avail, max(0.0, excess_ahead - base))
        if not _excess_permits(load, site, e_avail):
            return 0
        return max(load.min_current, base + e_avail)

    return load.max_current


def _deduct_from_sources(
    current: float,
    mask: str,
    solar: PhaseConstraints,
    excess: PhaseConstraints,
) -> tuple[PhaseConstraints, PhaseConstraints]:
    """Deduct allocated current from source pools.

    ALL draws reduce both solar and excess pools because any power consumption
    reduces grid export, which reduces surplus available for other loads.
    """
    s_avail = solar.get_available(mask)
    if s_avail > 0:
        solar = solar.deduct(min(current, s_avail), mask)
    e_avail = excess.get_available(mask)
    if e_avail > 0:
        excess = excess.deduct(min(current, e_avail), mask)
    return solar, excess


def _sort_loads(loads: list[LoadContext]) -> list[LoadContext]:
    """Sort loads by (mode urgency tier, per-load priority) for distribution."""
    return sorted(loads, key=_rank)


def _distribute_power(
    site: SiteContext,
    physical_pool: PhaseConstraints,
    solar_pool: PhaseConstraints,
    excess_pool: PhaseConstraints,
) -> tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints]:
    """
    Step 4: Distribute power among loads using source-aware pools.

    Three pools tracked simultaneously:
    - Physical pool: hard wire limits (grid + inverter). ALL allocations deduct.
    - Solar pool: surplus from renewables. ALL allocations deduct (any draw
      reduces export, shrinking the surplus available for other loads).
    - Excess pool: surplus above threshold. ALL allocations deduct.

    Mode determines SOURCE LIMIT (max a load may draw):
    - Standard/Continuous: physical pool only (any source)
    - Solar Priority: solar pool + grid minimum guarantee
    - Solar Only: solar pool only
    - Excess: excess pool + minimum guarantee while the verdict is on
    """
    if not site.loads:
        return physical_pool, solar_pool, excess_pool

    _LOGGER.debug(f"Distribution - physical: {physical_pool}")
    _LOGGER.debug(f"Distribution - solar: {solar_pool}")
    _LOGGER.debug(f"Distribution - excess: {excess_pool}")

    for load in site.loads:
        _eff_ph = len(load.active_phases_mask) if load.active_phases_mask else 0
        _draw = load.l1_current + load.l2_current + load.l3_current
        _LOGGER.debug(
            f"  {load.entity_id}: mode={load.operating_mode} "
            f"mask={load.active_phases_mask}({_eff_ph}ph) "
            f"hw={load.phases}ph {load.min_current:.0f}-{load.max_current:.0f}A "
            f"prio={load.priority} [{load.connector_status}] draw={_draw:.1f}A"
        )

    mode = site.distribution_mode.lower() if site.distribution_mode else "priority"

    if "priority" in mode:
        return _distribute_per_phase_priority(site, physical_pool, solar_pool, excess_pool)
    if "shared" in mode:
        return _distribute_per_phase_shared(site, physical_pool, solar_pool, excess_pool)
    if "strict" in mode:
        return _distribute_per_phase_strict(site, physical_pool, solar_pool, excess_pool)
    if "optimized" in mode:
        return _distribute_per_phase_optimized(site, physical_pool, solar_pool, excess_pool)
    _LOGGER.warning(f"Unknown distribution mode '{mode}', using priority")
    return _distribute_per_phase_priority(site, physical_pool, solar_pool, excess_pool)


# How far short of its minimum (A) the site total may be for a load that is
# already running to keep it: the total wobbles by tenths of an amp, and a
# three-phase charger whose 18 A of minimum sat on an 18.0-18.2 A import
# allowance lost and won its place every other cycle, the load behind it
# getting everything in between (the third site, 2026-11-20).
RUNNING_LOAD_SHORT_A = 0.5


def _keeps_its_place(load: LoadContext, physical: PhaseConstraints, mask: str) -> bool:
    """A load that draws keeps its minimum while the SITE TOTAL is short of it
    by no more than RUNNING_LOAD_SHORT_A. Each of its own phases must still
    hold the minimum in full: a breaker is never overbooked, only the total -
    in practice the import power limit, an average over minutes."""
    if (load.l1_current + load.l2_current + load.l3_current) / len(mask) < 1.0:
        return False
    if any(getattr(physical, phase) < load.min_current for phase in mask):
        return False
    return load.min_current - physical.get_available(mask) <= RUNNING_LOAD_SHORT_A


def _allocate_minimums(
    loads: list[LoadContext],
    site: SiteContext,
    physical: PhaseConstraints,
    solar: PhaseConstraints,
    excess: PhaseConstraints,
) -> tuple[dict[str, float], dict[str, float], PhaseConstraints, PhaseConstraints, PhaseConstraints]:
    """Pass 1: Reserve minimum current for all eligible loads.

    Source-aware: each mode checks its allowed energy sources.
    All allocations deduct from physical pool (wire limits apply to all).
    All allocations deduct from solar and excess pools (any draw reduces export).

    Returns (allocated dict, footprints dict, remaining physical, remaining
    solar, remaining excess, excess-ahead dict for pass 2). ``footprints`` is the real draw deducted here
    for each load - never more than the minimum reserved; a load that
    draws above its minimum has the surplus deducted in pass 2, where it
    fills. Pass 2 uses ``footprints`` to deduct only the *additional* real
    draw, so the pools end up reduced by each load's true footprint - and
    measures each load's fill from it, not from the minimum (_fill_ceiling).
    """
    allocated = {}
    footprints = {}
    ahead = {}
    # Excess start order. The pools above are reduced by each load's real
    # footprint, which is right for sizing but wrong for STARTING: a load
    # permitted this cycle has no draw yet, so the next Excess load would see
    # the whole surplus still there and start too - two 2 kW steps engaging
    # on a 300 W surplus, then flapping. So a second ledger, ``claims``, is
    # kept against the pool as it stood before pass 1: every load that gets a
    # permit claims max(footprint, permit) on its phases (a binary or Excess
    # load's permit is what it WILL draw; a grid-backed EVSE claims only what
    # it is measured to draw, so a settled car does not block the surplus it
    # is not using). An Excess load reads what is left after the claims ahead
    # of it and starts only while that is positive - or on the verdict alone
    # when nothing ahead has claimed anything (the saturated single-load site,
    # where the pool is 0 and yet Excess is on).
    excess_start = excess  # never changed in place: deduct() returns a new pool
    claims = {"A": 0.0, "B": 0.0, "C": 0.0}
    # Inactive loads the verdict is about to start (site.excess_potential_claims),
    # folded into the ledger at their rank so a lower-ranked Excess load sees
    # them ahead of it on the very cycle the verdict turns on.
    potential = sorted(site.excess_potential_claims)
    for load in loads:
        mask = load.active_phases_mask
        if not mask:
            allocated[load.entity_id] = 0
            footprints[load.entity_id] = 0
            continue

        while potential and potential[0][0] < _rank(load):
            _, p_mask, p_claim = potential.pop(0)
            for phase in p_mask:
                claims[phase] += p_claim

        # Source limit: is this mode allowed to charge at all?
        ahead[load.entity_id] = _excess_ahead(excess_start, claims, mask, site)
        src_max = _source_limit(
            load, site, solar, excess, base=0, excess_ahead=ahead[load.entity_id]
        )
        if src_max < load.min_current:
            allocated[load.entity_id] = 0
            footprints[load.entity_id] = 0
            continue

        # Physical pool must have room on the wire
        if physical.get_available(mask) < load.min_current and not _keeps_its_place(load, physical, mask):
            allocated[load.entity_id] = 0
            footprints[load.entity_id] = 0
            continue

        # Reserve minimum (the permit base). The pools are reduced by the
        # load's real footprint, but never more than this minimum - a
        # load drawing above its minimum has the surplus deducted in pass 2.
        allocated[load.entity_id] = load.min_current
        draw = min(
            _pool_deduction(load, load.min_current), load.min_current
        )
        footprints[load.entity_id] = draw
        physical = physical.deduct(draw, mask)
        solar, excess = _deduct_from_sources(draw, mask, solar, excess)
        claim = max(draw, load.min_current) if _claims_its_permit(load) else draw
        for phase in mask:
            claims[phase] += claim

    return allocated, footprints, physical, solar, excess, ahead


def _fill_ceiling(
    load: LoadContext,
    site: SiteContext,
    physical: PhaseConstraints,
    solar: PhaseConstraints,
    excess: PhaseConstraints,
    booked: float,
    excess_ahead: "Optional[float]" = None,
) -> float:
    """The most a fill pass may permit a load: what the pools have left plus
    what the load itself is booked at in them - capped by its maximum and its
    mode's source ceiling.

    ``booked`` is what the pools have actually been reduced by for this load
    so far: its footprint, which sits BELOW the permit base pass 1 reserved
    while it draws less than its minimum - a car Charging at 0 A or tapering
    near full (a settled draw), a station that has not started charging yet.
    The pools still hold the unbooked part of that minimum, so a fill measured
    from the permit base counted it twice, as reserved and again as free. On
    a 25 A breaker with an 8 A house, a lone car at 0 A was permitted 23 A in
    Priority mode (its 6 A minimum on top of the 17 A there was) and its whole
    32 A in Shared, whose rounds charged the pool only for the car's draw
    growth - none - and handed the same untouched pool out again every round.

    The caller keeps the permit base as the floor: a car at 0 is still offered
    its minimum to start on, whatever this returns. And the gap a self-limited
    load leaves stays in the pools for the loads after it, since only
    ``booked`` was ever taken from them.
    """
    src_max = _source_limit(
        load, site, solar, excess, base=booked, excess_ahead=excess_ahead
    )
    return min(
        load.max_current,
        src_max,
        booked + physical.get_available(load.active_phases_mask),
    )


def _claims_its_permit(load: LoadContext) -> bool:
    """Whether a load's Excess-start claim is its permit rather than its draw:
    binary loads (rating in, rating out) and the Excess behaviors, which will
    draw what they were just permitted as soon as they respond."""
    return load.min_current == load.max_current or load.mode_behavior in (
        BEHAVIOR_EXCESS,
        BEHAVIOR_BINARY_EXCESS,
    )


def _excess_ahead(
    excess_start: PhaseConstraints, claims: dict, mask: str, site: SiteContext
) -> "Optional[float]":
    """Excess surplus (A on ``mask``) left after the claims ahead - None while
    nothing has been claimed.

    EVERY claim counts, on whatever phase it was made, because what this pool
    rations is the surplus that cannot be EXPORTED and the export position is a
    site total. The pool's own arithmetic does the work: it is a NET pool
    (``PhaseConstraints.netting``), so re-deducting the claims and reading it
    gives own-phase(s) against the remaining site total, with no divisor and no
    per-phase spreading of a claim that landed on one leg.

    That last point is what this replaced. The claim used to be charged either
    to the load's own phases only - handing the same site-wide headroom to two
    loads on different phases (live 2026-09-07: the tank claimed 9.4 A on B and
    the station on C read its pool as untouched) - or, after the first fix,
    spread evenly across the site's phases, which was safe but understated: a
    9.13 A claim against a 4.35 A/phase pool left 900 W of real surplus and
    offered a load on another phase only a third of it.

    ``claims`` is already per-phase accumulated, which is exactly what
    ``deduct`` would have produced: a single-phase claim of X sits on its own
    phase, a three-phase claim of X sits X on each. So the pool can be rebuilt
    from it directly.

    Pure function - unit-testable.
    """
    if not any(claims.values()):
        return None
    if site.inverter_supports_asymmetric or _phases_netted(site):
        # One shared total - the inverter can put its output on any leg (or the
        # meter sums the phases), so every claim comes off that total and what
        # is left spreads over this load's own legs.
        return (excess_start.ABC - sum(claims.values())) / len(mask)
    remaining = PhaseConstraints.from_per_phase(
        excess_start.A - claims["A"],
        excess_start.B - claims["B"],
        excess_start.C - claims["C"],
        netting=True,
    )
    return remaining.get_available(mask)


def _distribute_per_phase_priority(
    site: SiteContext,
    physical_pool: PhaseConstraints,
    solar_pool: PhaseConstraints,
    excess_pool: PhaseConstraints,
) -> tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints]:
    """
    PRIORITY mode: Pass 1 reserve minimums for all eligible loads,
    Pass 2 fill remainder by urgency+priority order.

    Source-aware: each load's fill-up is limited by its mode's source pool.
    All draws deduct from physical, solar, and excess pools.
    """
    sorted_loads = _sort_loads(site.loads)

    # Pass 1: Reserve minimums (source-aware)
    allocated, footprints, remaining, solar_rem, excess_rem, ahead = _allocate_minimums(
        sorted_loads, site, physical_pool, solar_pool, excess_pool
    )

    for cid, alloc in allocated.items():
        _LOGGER.debug(f"  Pass 1: {cid} = {alloc:.1f}A")

    # Pass 2: Fill by priority order, source-limited
    for load in sorted_loads:
        base = allocated.get(load.entity_id, 0)
        mask = load.active_phases_mask
        if not mask or base == 0:
            load.allocated_current = round(base, 1)
            continue

        # Filled from what pass 1 actually took for this load, not from its
        # permit base - they differ while it draws below its minimum (see
        # _fill_ceiling). The base stays the floor.
        booked = min(footprints.get(load.entity_id, 0), base)
        ceiling = _fill_ceiling(
            load, site, remaining, solar_rem, excess_rem, booked,
            excess_ahead=ahead.get(load.entity_id),
        )
        total = max(base, ceiling)

        load.allocated_current = round(total, 1)
        # Deduct this load's real footprint, beyond what pass 1 already
        # took. A ramping load / plug consumes its full permit; a settled
        # EVSE drawing below its permit consumes only its measured draw,
        # leaving the gap for lower-priority loads.
        consumption = _pool_deduction(load, total)
        pool_delta = consumption - footprints.get(load.entity_id, 0)
        if pool_delta > 0:
            remaining = remaining.deduct(pool_delta, mask)
            solar_rem, excess_rem = _deduct_from_sources(
                pool_delta, mask, solar_rem, excess_rem
            )

    return remaining, solar_rem, excess_rem


def _scale_source_increments(
    batch: list[tuple[LoadContext, str, float]],
    behaviors: frozenset[str],
    pool: PhaseConstraints,
) -> list[tuple[LoadContext, str, float]]:
    """Cap one source's group of increments against that source's pool.

    Every increment in a shared-mode round is sized against the same pool
    snapshot, so each one fits on its own while their sum need not - two loads
    on one phase can each be offered the whole surplus. The binding limit is the
    pool on the most constrained mask among the group's loads; scale the group's
    increments down to it proportionally (to zero when nothing is left).

    Only the named behaviors are scaled. Grid-backed loads are untouched - their
    ceiling is the physical pool, not a surplus pool, and their draw still
    drains the surplus afterwards via _deduct_from_sources. Binary behaviors are
    excluded too: they are on/off loads whose whole permit is gated by SOC or
    the excess verdict in _source_limit, so a fractionally scaled increment
    would describe a state they cannot occupy.
    """
    members = [
        (mask, incr)
        for load, mask, incr in batch
        if load.mode_behavior in behaviors and incr > 0
    ]
    if not members:
        return batch

    total = sum(incr for _, incr in members)
    available = min(pool.get_available(mask) for mask, _ in members)
    if total <= available:
        return batch

    scale = max(0.0, available) / total
    return [
        (
            load,
            mask,
            incr * scale if load.mode_behavior in behaviors and incr > 0 else incr,
        )
        for load, mask, incr in batch
    ]


def _distribute_per_phase_shared(
    site: SiteContext,
    physical_pool: PhaseConstraints,
    solar_pool: PhaseConstraints,
    excess_pool: PhaseConstraints,
) -> tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints]:
    """
    SHARED mode: Pass 1 reserve minimums for all eligible loads,
    Pass 2 split remainder equally among charging loads.

    Source-aware: each load's fill-up is limited by its mode's source pool.
    Equal split respects source ceilings - source-limited loads cap early
    and the remainder goes to others in subsequent rounds.
    """
    sorted_loads = _sort_loads(site.loads)

    # Pass 1: Reserve minimums (source-aware)
    allocated, footprints, remaining, solar_rem, excess_rem, ahead = _allocate_minimums(
        sorted_loads, site, physical_pool, solar_pool, excess_pool
    )

    charging_loads = [c for c in sorted_loads if allocated.get(c.entity_id, 0) > 0]
    if not charging_loads:
        for load in site.loads:
            load.allocated_current = 0
        # Pass 1 still ran, so these are the post-minimums pools, not the
        # untouched ones handed in.
        return remaining, solar_rem, excess_rem

    # Track each load's cumulative pool consumption so the loop can deduct
    # only the *real* draw, not the permit increment. A settled EVSE drawing
    # below its permit never consumes more than its measured draw, so the
    # surplus permit doesn't drain the pool - equal-split then routes the
    # slack to other charging loads (the user's "free 9 A to the second
    # EVSE" case). Initialised from pass-1 footprints.
    consumed = dict(footprints)

    # Pass 2: Split remainder equally, respecting source limits.
    # Batch compute increments to avoid order-dependent solar depletion.
    while True:
        loads_wanting_more = []
        # Each load's ceiling this round, from what it has actually taken from
        # the pools rather than from its permit: a settled load's permit grows
        # while its consumption does not, and measured from the permit its
        # ceiling rose with it every round (see _fill_ceiling).
        ceilings = {}
        for c in charging_loads:
            ceilings[c.entity_id] = _fill_ceiling(
                c, site, remaining, solar_rem, excess_rem,
                min(consumed.get(c.entity_id, 0), allocated[c.entity_id]),
                excess_ahead=ahead.get(c.entity_id),
            )
            if allocated[c.entity_id] >= ceilings[c.entity_id]:
                continue
            # A load whose own phases are physically exhausted cannot receive
            # anything, so it is not "wanting more" in any actionable sense.
            # Leaving it in would pin the equal-split share at 0 and freeze
            # every other load - including ones with headroom on other phases.
            if remaining.get_available(c.active_phases_mask) <= 0:
                continue
            loads_wanting_more.append(c)

        if not loads_wanting_more:
            break

        min_available = min(
            remaining.get_available(c.active_phases_mask) for c in loads_wanting_more
        )
        if min_available <= 0:
            break

        per_load_increment = min_available / len(loads_wanting_more)

        # Batch: compute all increments against current pool state
        batch = []
        for load in loads_wanting_more:
            mask = load.active_phases_mask
            additional = min(
                per_load_increment,
                ceilings[load.entity_id] - allocated[load.entity_id],
            )
            additional = max(0, additional)
            batch.append((load, mask, additional))

        # Per-source overshoot: the increments above were all sized against the
        # same snapshot, so loads bound to one surplus pool can each fit and
        # still jointly exceed it. Cap each source's group against its own pool,
        # leaving loads bound to a different source (or to none) alone.
        batch = _scale_source_increments(batch, _SOLAR_BOUND_BEHAVIORS, solar_rem)
        batch = _scale_source_increments(batch, _EXCESS_BOUND_BEHAVIORS, excess_rem)

        # Apply all increments, deducting each load's real consumption
        # growth (not the permit increment) so a settled-and-under-drawing
        # EVSE leaves the unused gap in the pool for others.
        any_progress = False
        for load, mask, additional in batch:
            if additional > 0.001:
                allocated[load.entity_id] += additional
                new_cons = _pool_deduction(load, allocated[load.entity_id])
                pool_delta = new_cons - consumed.get(load.entity_id, 0)
                consumed[load.entity_id] = new_cons
                if pool_delta > 0:
                    remaining = remaining.deduct(pool_delta, mask)
                    solar_rem, excess_rem = _deduct_from_sources(
                        pool_delta, mask, solar_rem, excess_rem
                    )
                any_progress = True

        if not any_progress:
            break

    for load in charging_loads:
        load.allocated_current = round(allocated[load.entity_id], 1)

    for load in site.loads:
        if load not in charging_loads:
            load.allocated_current = 0

    return remaining, solar_rem, excess_rem


def _distribute_per_phase_strict(
    site: SiteContext,
    physical_pool: PhaseConstraints,
    solar_pool: PhaseConstraints,
    excess_pool: PhaseConstraints,
) -> tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints]:
    """
    STRICT mode: Give first load up to max (or source limit), then next, etc.
    Sorted by (urgency, priority). No minimum reservation - sequential greedy.
    """
    remaining, solar_rem, excess_rem = physical_pool, solar_pool, excess_pool
    sorted_loads = _sort_loads(site.loads)

    for load in sorted_loads:
        mask = load.active_phases_mask
        if not mask:
            load.allocated_current = 0
            continue

        src_max = _source_limit(load, site, solar_rem, excess_rem, base=0)
        phys_avail = remaining.get_available(mask)
        allocation = round(min(load.max_current, src_max, phys_avail), 1)

        # Judge on the allocation as it is given, rounded - the minimum is
        # rounded to the same 0.1 A so a binary load whose rating rounds
        # down (900 W / 3 ph = 1.304 -> 1.3 A) is not silently rejected.
        if allocation < round(load.min_current, 1):
            load.allocated_current = 0
            continue

        load.allocated_current = allocation
        draw = _pool_deduction(load, allocation)
        remaining = remaining.deduct(draw, mask)
        solar_rem, excess_rem = _deduct_from_sources(
            draw, mask, solar_rem, excess_rem
        )

    return remaining, solar_rem, excess_rem


def _distribute_per_phase_optimized(
    site: SiteContext,
    physical_pool: PhaseConstraints,
    solar_pool: PhaseConstraints,
    excess_pool: PhaseConstraints,
) -> tuple[PhaseConstraints, PhaseConstraints, PhaseConstraints]:
    """
    OPTIMIZED mode: each load up to its maximum, in (urgency, priority) order.
    When that leaves the next load some room, but less than its minimum, the
    load is trimmed - never under its own minimum - so the next one reaches
    its minimum: OPTIMIZED_START_MARGIN of room to start the next load, any
    room to keep it running. With no room left beyond the load's own maximum,
    or when trimming it to its minimum would still not start the next one, it
    is not trimmed: a trim that starts nothing only wastes current.
    Source-aware.
    """
    remaining, solar_rem, excess_rem = physical_pool, solar_pool, excess_pool
    sorted_loads = _sort_loads(site.loads)

    for i, load in enumerate(sorted_loads):
        mask = load.active_phases_mask
        if not mask:
            load.allocated_current = 0
            continue

        src_max = _source_limit(load, site, solar_rem, excess_rem, base=0)
        if src_max < load.min_current:
            load.allocated_current = 0
            continue

        phys_avail = remaining.get_available(mask)
        wanted = min(load.max_current, src_max, phys_avail)
        reduced = False

        # Check if we should reduce to help next load
        if i < len(sorted_loads) - 1:
            next_load = sorted_loads[i + 1]
            next_mask = next_load.active_phases_mask
            if next_mask:
                # Pre-check: does next load have source potential before our draw?
                pre_src = _source_limit(next_load, site, solar_rem, excess_rem, base=0)
                if pre_src >= next_load.min_current:
                    # Simulate full deduction (physical + sources)
                    temp_remaining = remaining.deduct(wanted, mask)
                    temp_solar, temp_excess = _deduct_from_sources(
                        wanted, mask, solar_rem, excess_rem
                    )
                    next_phys = temp_remaining.get_available(next_mask)
                    next_src = _source_limit(
                        next_load, site, temp_solar, temp_excess, base=0
                    )
                    next_effective = min(next_phys, next_src)
                    shortfall = next_load.min_current - next_effective
                    # Trimmed only with room left over beyond this load's own
                    # maximum, and only when the trim starts the next load: on
                    # 11 A for two 6 A minimums it used to cut the first car
                    # to 6 A and leave the second at 0 - 5 A unused. Starting
                    # the next load takes OPTIMIZED_START_MARGIN of that room,
                    # keeping it running any room at all, so a supply at this
                    # load's maximum does not flip the two.
                    running = _measured_draw(next_load) > LEG_DRAWING_CURRENT
                    left_over = (
                        next_effective > 0 if running
                        else next_effective >= OPTIMIZED_START_MARGIN
                    )
                    if left_over and 0 < shortfall <= wanted - load.min_current:
                        wanted -= shortfall
                        reduced = True

        # Judged on the allocation as it is given, rounded - as Strict does.
        # The reduction above leaves the next load EXACTLY its minimum, so
        # the unrounded figure sat on the boundary: a float's width under it
        # (18.3 - 12.3 A), or the load ahead rounded up by 0.04 A, and the
        # next load got 0 instead of its minimum - every few cycles, each one
        # a stop for a running car (the third site's second charger, 2026-10-04).
        # The minimum is rounded too: a binary load whose rating rounds down
        # (900 W / 3 ph = 1.304 -> 1.3 A) would otherwise never be allocated
        # while it runs (lj-7).
        wanted = round(wanted, 1)
        if wanted < round(load.min_current, 1):
            load.allocated_current = 0
            continue

        load.allocated_current = wanted
        draw = _pool_deduction(load, load.allocated_current)
        if reduced:
            # Cut to leave the next load its minimum, this load books no more
            # than it was cut to - as Priority books no more than a minimum in
            # its first pass. A charger whose draw is assumed (its reading
            # predates the limit in force, or is stuck) otherwise books the
            # higher limit it still holds until the cut lands, which took the
            # minimum straight back: the next car got 0 and paused for 3
            # minutes over a cut that landed seconds later.
            draw = min(draw, wanted)
        remaining = remaining.deduct(draw, mask)
        solar_rem, excess_rem = _deduct_from_sources(
            draw, mask, solar_rem, excess_rem
        )

    return remaining, solar_rem, excess_rem
