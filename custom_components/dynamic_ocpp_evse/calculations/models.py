"""
Data models for EVSE calculations - NO Home Assistant dependencies.
Pure Python dataclasses that can be used in tests.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace

from ..units import is_unavailable_state

_LOGGER = logging.getLogger(__name__)

# Valid load phase masks - the site phases a load may occupy. Any other
# value (e.g. "L1", "D", "BA", "") is rejected by get_available/deduct rather
# than crashing the calculation with an AttributeError.
VALID_PHASE_MASKS = frozenset({"A", "B", "C", "AB", "AC", "BC", "ABC"})

# The connector statuses that mean "this load is not drawing anything".
# An EVSE receives power only with a car connected; a hot water tank only while
# its thermostat calls for heat (the HA layer reports "Available" for an idle
# climate); a plug reports "Available" while its switch is off. Read by the
# distribution engine (which additionally treats a plug as always active, so an
# off plug is never stuck off) and by the publisher, which needs to know
# whether a load with an unreadable power monitor could be drawing at all.
INACTIVE_STATUSES = frozenset(
    {"Available", "Unknown", "Unavailable", "Finishing", "Faulted"}
)


def is_inactive_status(status) -> bool:
    """Is a load with this connector status drawing nothing - one of
    INACTIVE_STATUSES, or a status sensor gone offline, which Home Assistant
    writes in lower case ("unavailable", "unknown"; units.is_unavailable_state).
    Spelled only as OCPP writes them, an offline charger read as ACTIVE and kept
    its whole share: Andrej's old charger held 13.3 A of a 9.2 kW budget while
    the second one, car plugged in, got 0.3 A and sat paused (2026-11-01)."""
    return status in INACTIVE_STATUSES or is_unavailable_state(status)


@dataclass
class LoadContext:
    """Individual managed-load state and configuration."""
    # Identity
    load_id: str  # Config entry ID
    entity_id: str   # Entity ID (e.g., "my_load")

    # Configuration
    min_current: float
    max_current: float
    phases: int  # 1 or 3 (EVSE hardware capability)
    priority: int = 1  # Per-load configured priority (lower = higher priority)
    device_type: str = "evse"  # "evse" (OCPP) or "plug" (smart load)
    operating_mode: str = "Standard"  # Mode key - for logs / load_modes export
    mode_behavior: str = "full_power"  # BEHAVIOR_* - what the engine switches on
    mode_priority: int = 1  # Mode urgency tier 1-4 (lower = served first)
    
    # Active car connection (detected from OCPP or configured)
    active_phases_mask: str = None  # "A", "AB", "ABC", "B", "BC", "C", "AC"
    connector_status: str = "Charging"  # OCPP status: Default to active for backward compatibility

    # False when the user has turned this load's Dynamic Control switch OFF.
    #
    # "Hands off" has to mean hands off in the CALCULATION too, not just in the
    # command. The HA layer already skips writing to such a load, but the
    # engine had no idea: it still allocated it, published a permit, deducted
    # it from every pool, charged its rating to the Excess start ledger, and
    # subtracted its draw from the grid readings as though the draw were ours
    # to move. A plug switched off and handed back therefore reserved its whole
    # 2 kW of surplus indefinitely, and a boosting tank on another phase
    # flapped on and off against what was left (measured on the Docker rig,
    # 2026-09-08).
    #
    # An unmanaged load is part of the HOUSE: its draw belongs in the household
    # figure and it competes for nothing.
    dynamic_control: bool = True
    
    def __post_init__(self):
        """Set default phase mask from L1/L2/L3 → site phase mapping.

        For OCPP chargers, the mapping determines which site phases the
        charger occupies. For smart loads, active_phases_mask is set explicitly via
        connected_to_phase in config and this default is skipped.
        """
        if self.active_phases_mask is None:
            self.mask_from_mapping()

    def mask_from_mapping(self) -> None:
        """Set ``active_phases_mask`` to the site phases L1..L(phases) map to
        (left as it is for a phase count other than 1-3)."""
        if self.phases == 3:
            self.active_phases_mask = "".join(sorted({self.l1_phase, self.l2_phase, self.l3_phase}))
        elif self.phases == 2:
            self.active_phases_mask = "".join(sorted({self.l1_phase, self.l2_phase}))
        elif self.phases == 1:
            self.active_phases_mask = self.l1_phase
    
    # L1/L2/L3 → site phase mapping (configurable, default L1=A, L2=B, L3=C)
    l1_phase: str = "A"
    l2_phase: str = "B"
    l3_phase: str = "C"

    # Per-phase current readings (from OCPP L1/L2/L3 attributes)
    l1_current: float = 0  # L1 current (A) - maps to l1_phase
    l2_current: float = 0  # L2 current (A) - maps to l2_phase
    l3_current: float = 0  # L3 current (A) - maps to l3_phase

    # True when the engine has no live draw measurement for this load (an EVSE
    # with no current-import sensor). The load's footprint then falls back to
    # its permit - without a meter we cannot see it draw less than it is
    # granted. Plugs and tanks always carry a correct l1/l2/l3 draw (rating
    # when on, 0 when off), so they are never flagged unmetered.
    unmetered: bool = False

    # True when the per-phase draw above is a fabricated 0 rather than a
    # reading: this load HAS a current/power monitor configured, and it is
    # unreadable with nothing held. The 0 stays for the calculation - it is the
    # conservative figure for the feedback loop, which subtracts managed draws
    # from the grid CTs - but a load that may well be drawing kilowatts must
    # not be PUBLISHED as drawing 0 W (see engine/hub_result.py, which pairs it
    # with the load's own engagement to decide). Set by the HA layer's builders,
    # the only place that knows which monitor produced which number.
    draw_assumed: bool = False

    # EVSE only: True when the car's measured draw has held steady for several
    # cycles - it has reached a ceiling below what we offered, rather than
    # still tracking our ramping permit. Only then is the draw trusted as the
    # EVSE's footprint; while it is moving the engine reserves the full permit.
    # Set by the HA layer (or the test harness) from per-load draw history.
    draw_settled: bool = False

    # EVSE only: True while the charger's readout is judged STUCK (see
    # engine/readout_watch.py) and the load is controlled blind. The HA layer
    # has then replaced l1/l2/l3 with the ASSUMED draw - the limit the charger
    # was last told, on the legs the verdict chose. Unlike draw_assumed (an
    # invented 0) this is a real estimate, so it IS published - as one: see
    # draw_estimate below and engine/hub_result.py. Set the same way, with no
    # verdict, while the reading predates the limit in force - it was last
    # reported before the connector entered Charging or before a command that
    # moved the car (readout_watch.assumed_before_new_reading).
    #
    # Its footprint is the LARGER of its allocation and that assumed draw (see
    # _pool_deduction): while the permit rises, it reserves the permit, as an
    # unsettled EVSE always does; while the permit falls, the charger may still
    # be taking what it was last told until the lower command lands, and the
    # pools must not hand that out before it has.
    draw_blind: bool = False
    # While draw_blind: what the estimate rests on, for the figures published
    # from it - ``{"load": entity id, "evidence": "above_limit" |
    # "household_lockstep" | "reading_predates_limit", "since": UTC
    # datetime}``. Set by the HA layer.
    draw_estimate: dict | None = None
    # A charger awaiting the first reading since its limit was raised is not
    # raised further this cycle (engine/load_builders._await_new_reading): its
    # allocation is trimmed to this AFTER the distribution, so the room it is
    # about to climb into is kept, not handed to the loads ranked behind it
    # (lowering max_current did that: the third site's Nova, priority 2, rose
    # 6 -> 12.5 -> 6 A with every reading of Stara's, 2026-11-05). None = no hold.
    raise_hold: float | None = None

    # The current this load will draw the moment the Excess verdict starts it -
    # its rating for a binary load (a plug in Excess mode, a tank whose mode
    # boosts on surplus and is below its boost setpoint), its minimum for a
    # modulating one (an Excess EVSE or power station); 0 for a load the
    # verdict does not start. Read by the Excess start ledger for loads that
    # are not yet ACTIVE - a tank claims its 2 kW the cycle the verdict turns
    # on, before its thermostat has responded, so a lower-ranked station does
    # not start on a surplus the tank is about to take (SE17K, 2026-09-04).
    excess_claim_current: float = 0.0

    # Pacing (calculations/pacing.py): the per-phase current (A) this load's
    # planned energy allows over the time left, or None when it is not paced -
    # the option off, or no energy / horizon to pace on. Set by the HA layer;
    # the calculator holds an Excess-mode load to it (_source_limit).
    pace_cap_current: float | None = None

    # Catch-up (calculations/catch_up.py): the load's own option, and the
    # engine's latched verdict that its maximum power cannot keep up with the
    # planned energy. Active, a Solar Only / Solar Priority load takes the solar
    # pool below the target SOC too (_mode_source_limit).
    catch_up_enabled: bool = False
    catch_up_active: bool = False

    # Early start (calculations/forecast_excess.py ``starts_early``): the engine's
    # latched answer to "is it time for THIS load to take the forecast Excess
    # verdict?" - true once the time left to the next full charge lets its minimum
    # power spend the planned energy. Default true: with the forecast verdict off
    # nothing reads it.
    early_start_ok: bool = True
    # What the load can still absorb, for the group rule (forecast_excess.early_group):
    # the tank's gap to its boost temperature (K) and the energy it can still take
    # today (kWh, from its optional room sensor). None = not known, counts as able.
    thermal_headroom_k: float | None = None
    early_room_kwh: float | None = None
    # What the load really pulls when it runs (W, from its optional absorption-rate sensor); None = use its minimum power.
    early_rate_w: float | None = None

    # Device hardware current rating (A) - the ceiling for available_current.
    # EVSE: its configured max current. Plug: the socket/relay rating, which
    # is separate from the set-power slider (the slider tracks the connected
    # load, not the plug's capability). Tank: the heating-element current.
    # 0 → callers fall back to max_current.
    rated_current: float = 0

    # Calculated values (populated during calculation)
    # allocated_current = the load's real FOOTPRINT on the budget (measured
    #   draw) - what other loads are budgeted against.
    # available_current = the PERMIT - what the engine grants the device to
    #   draw, up to its rated/max. Drives the device command.
    allocated_current: float = 0
    available_current: float = 0
    # Variable Load sized on fewer legs than it has: its configured legs, and
    # the per-leg current those legs could be given (the phase advice reads it).
    potential_phases_mask: str = ""
    potential_current: float = 0
    # A three-leg charger that may switch to one phase (it reports the
    # capability and its option is on) - read by the engine's phase-switching
    # step (calculations/phase_switch.py), never by the distribution.
    phase_switchable: bool = False
    # With a car connected, no phase change sooner than this after the last (s).
    phase_switch_interval_s: float = 900.0
    # Back to three only for at least this much more power than one phase (W).
    phase_switch_up_margin_w: float = 1000.0

    @property
    def reports_idle(self) -> bool:
        """True when the load itself says it is drawing nothing.

        Its own status is a fact we have without any power monitor: no car
        connected, a thermostat not calling for heat, a switch that is off. That
        is what makes a 0 W figure honest for such a load even when its monitor
        is unreadable - and, conversely, what makes the fabricated 0 of a load
        that reports itself active something we must not publish.
        """
        return is_inactive_status(self.connector_status)

    def get_site_phase_draw(self) -> tuple[float, float, float]:
        """Map L1/L2/L3 current to site phases A/B/C using phase mapping."""
        draw = {"A": 0.0, "B": 0.0, "C": 0.0}
        draw[self.l1_phase] += self.l1_current
        draw[self.l2_phase] += self.l2_current
        draw[self.l3_phase] += self.l3_current
        return draw["A"], draw["B"], draw["C"]


@dataclass
class PhaseValues:
    """Per-phase values (A, B, C) with convenience properties.

    None means the phase does not physically exist on the site.
    0.0 means the phase exists but has no load.
    """
    a: float | None = None
    b: float | None = None
    c: float | None = None

    @property
    def total(self) -> float:
        return sum(v for v in (self.a, self.b, self.c) if v is not None)

    @property
    def active_count(self) -> int:
        """Number of phases that physically exist (non-None)."""
        return sum(1 for v in (self.a, self.b, self.c) if v is not None)

    def __repr__(self) -> str:
        parts = []
        for name, val in [('a', self.a), ('b', self.b), ('c', self.c)]:
            if val is not None:
                parts.append(f"{name}={val:.1f}")
        return f"PV({', '.join(parts)})"


@dataclass
class CircuitGroup:
    """A group of loads sharing a common circuit breaker."""
    group_id: str
    name: str
    current_limit: float  # Per-phase current limit (A)
    member_ids: list[str] = field(default_factory=list)  # load_ids of member loads


@dataclass
class SiteContext:
    """Site-wide electrical system state and configuration."""
    # Grid/Power configuration
    voltage: float = 230
    main_breaker_rating: float | None = 63  # None: not set yet, no grid share

    # Per-phase readings from site meter (Amps)
    grid_current: PhaseValues = field(default_factory=PhaseValues)     # raw meter (+ import, - export)
    consumption: PhaseValues = field(default_factory=PhaseValues)      # max(0, grid_current) per phase
    export_current: PhaseValues = field(default_factory=PhaseValues)   # max(0, -grid_current) per phase

    # Solar
    solar_production_total: float = 0
    solar_is_derived: bool = True  # True = derived from grid meter, False = dedicated entity
    # No member knows its production - no production sensor, no inverter
    # output sensors (engine/fleet.solar_is_metered): solar_production_total is
    # then worked out from the meter and carries the batteries' discharge
    # (target_calculator.sun_power).
    solar_is_metered: bool = False
    household_consumption_total: float | None = None  # Computed when solar entity available (W)
    household_consumption: PhaseValues | None = None  # Per-phase household (A), from inverter entities

    # Per-phase net inverter output: Σ (output - input) over the fleet (A), the
    # term the per-phase household adds to the grid (engine/fleet.net_output)
    inverter_net_per_phase: PhaseValues | None = None

    # Battery
    battery_soc: float | None = None
    battery_power: float | None = None  # Positive = discharging, Negative = charging
    battery_soc_target: float | None = None
    battery_soc_min: float | None = None
    battery_soc_full: float | None = None  # SOC at/above which the battery counts as "full"
    # Off-grid only (None grid-tied): below the minimum the battery's rating
    # stays in the pool for the tanks and heaters down to this SOC (latched).
    battery_soc_freeze_floor: float | None = None
    battery_max_charge_power: float | None = None
    battery_max_discharge_power: float | None = None
    # The most the battery is taken to discharge (W), below its rating: set
    # while a meter-only hybrid is seen at its limit - the grid, not the
    # battery, carrying our loads' growth (engine/hub_calculation.
    # _apply_saturation_latch). None everywhere else.
    battery_discharge_ceiling: float | None = None
    
    # Grid import limit (from smart meter / grid operator)
    max_grid_import_power: float | None = None  # Max total power allowed from grid (W)

    # Inverter specifications (for sites with battery/solar inverter)
    inverter_max_power: float | None = None  # Total inverter power capacity (W)
    inverter_max_power_per_phase: float | None = None  # Max power per phase (W)
    inverter_supports_asymmetric: bool = False  # Can inverter balance power across phases

    # --- Read-time power figures (the pair the inverter coverage gate needs) ---
    # Both are captured when the site is read, BEFORE the feedback loop, and are
    # therefore the only place the calculator can still see the site's real grid
    # position: the feedback loop deliberately erases the managed loads' draws
    # from consumption/export. See _inverter_covers_load() in target_calculator.
    #
    # Fleet AC output right now (W, SIGNED - negative means power is flowing
    # into the inverters). Measured where output entities exist, otherwise a
    # estimate with the signed battery term - engine/fleet.py output_power_total(). None =
    # unknown, which the coverage gate treats as "do not gate".
    inverter_output_total: float | None = None
    # Net grid flow right now (W): positive = importing, negative = exporting.
    # Smoothed, and 0 on an off-grid site (no CTs, nothing to import).
    net_grid_power: float | None = None
    # Per-phase managed draw (A, ``(a, b, c)``) this cycle - the figure the
    # feedback loop subtracts, smoothed on the grid/battery EMA (see
    # engine/hub_calculation._managed_phase_draws). Off-grid there is nothing
    # to subtract it from, and the calculator hands it back to the loads
    # directly (target_calculator._off_grid_held_supply). None = not supplied;
    # the calculator then sums the loads' own draws.
    managed_phase_draws: tuple | None = None
    # Off-grid with no battery, where nothing measures the sun the house
    # leaves: the probe's offer (A, signed) on top of what our loads hold -
    # set by engine/hub_calculation._apply_sun_probe, added to the unused sun
    # (target_calculator._off_grid_unused_sun). 0 everywhere else.
    sun_probe: float = 0.0
    # Has the sun produced within the last few minutes (engine/hub_calculation.
    # _sun_recent)? The battery-full Excess permit needs it, so a full pack
    # in the evening is not run down by the loads that were meant to soak up
    # curtailed sun. True by default: unknown never withholds the permit.
    sun_recent: bool = True

    # Settings
    allow_grid_charging: bool = True
    power_buffer: float = 0
    excess_export_threshold: float = 13000
    # How far below a sink's limit the Excess trigger sits (the hub's trigger
    # margin): a sink at its limit is held slightly under it, so a trigger
    # exactly AT it never fires. Grid-tied it is already in
    # excess_export_threshold; off-grid it comes off the battery's charge
    # allowance (target_calculator.excess_margin). 0 = none.
    excess_trigger_margin: float = 0.0
    # Deadband subtracted from the excess absorption capacity while Excess is
    # engaged, so a load doesn't chatter at the trigger point. The engine owns
    # the latch and sets this; the calculator stays stateless.
    excess_hysteresis: float = 0
    # Forecast-driven Excess (calculations/forecast_excess.py): the engine's
    # latched verdict that the day's sun will overfill the battery, and the cap
    # (W) on the power it adds to the Excess pool - the planned energy over the
    # hours left. The verdict is OR-ed with the margin's, and tops the pool up
    # with the charge the battery is absorbing (target_calculator).
    forecast_excess: bool = False
    forecast_excess_pace_w: float = 0.0
    # Excess start claims of loads that are INACTIVE this cycle but that the
    # verdict is about to start: ``((rank, mask, amps), ...)`` - set by
    # calculate_all_load_targets around the distribution, consumed by the
    # pass-1 ledger (see LoadContext.excess_claim_current).
    excess_potential_claims: tuple = ()
    # The three pools the allocator worked from this cycle (and the physical
    # pool's grid and inverter halves), as plain rounded dicts - OBSERVABILITY
    # ONLY. Written by calculate_all_load_targets, read by engine/hub_result.py
    # for Site Remaining Power and its breakdown, the Overview page and the
    # diagnostics dump. Nothing in the calculation reads it back.
    pool_snapshot: dict = field(default_factory=dict)
    distribution_mode: str = "priority"  # "priority", "shared", "strict", "optimized"
    is_off_grid: bool = False  # True when no grid CT sensors are configured
    phases_summed_for_billing: bool = False  # The meter nets the phases: surplus is the site total (issue 23)
    # Per phase (A, B, C): an inverter feeds it but no grid CT reads it, on a site
    # whose other phases do have CTs (a 3-phase inverter on a 1-phase grid
    # connection). Its grid reading is a synthetic 0 A, so it has no grid
    # headroom and the managed draws are not taken off it - off-grid, per phase.
    gridless_phases: tuple = (False, False, False)
    # Off-grid with a generator on the grid input (JUG-13): its per-phase rating
    # (A; 0 = none) and the AC-in current it is carrying now, per phase (None
    # while no source is connected - the site is then plainly off-grid).
    generator_rating: float = 0.0
    generator_current: PhaseValues | None = None

    # Loads at this site
    loads: list[LoadContext] = field(default_factory=list)

    # Circuit groups (shared breaker limits)
    circuit_groups: list[CircuitGroup] = field(default_factory=list)

    def __post_init__(self):
        # Voltage divides nearly every power→current conversion in the target
        # calculator; a 0/negative reading (dead or misconfigured voltage entity)
        # would raise ZeroDivisionError. Clamp to the standard default.
        if not self.voltage or self.voltage <= 0:
            _LOGGER.warning(
                "SiteContext voltage was %s; clamping to 230 V", self.voltage
            )
            self.voltage = 230

    @property
    def num_phases(self) -> int:
        """Number of phases at this site, derived from consumption data."""
        count = self.consumption.active_count
        return count if count > 0 else 1

    @property
    def total_export_current(self) -> float:
        return self.export_current.total

    @property
    def total_export_power(self) -> float:
        return self.export_current.total * self.voltage

    @property
    def battery_full_in_sun(self) -> bool:
        """The battery is at its Full SOC while the sun still produces: the
        sign that PV is being curtailed, which permits on/off Excess loads."""
        return (
            self.sun_recent
            and self.battery_soc is not None
            and self.battery_soc_full is not None
            and self.battery_soc >= self.battery_soc_full
        )


@dataclass
class PhaseConstraints:
    """Per-phase and combination power constraints (in Amps).

    Keys represent physical phase combinations:
    - A, B, C: single-phase limits
    - AB, AC, BC: two-phase combination limits
    - ABC: three-phase (total) limit

    ``netting`` SAYS WHICH PHYSICS THE POOL OBEYS, and it travels with the pool
    rather than being passed at each call site, because ``deduct`` reaches
    ``normalize`` internally and a call-site flag could not steer that.

    * **Gross** (the default - grid, inverter, group, solar, physical): each
      phase's flow stands on its own, and a combination is bounded by its
      members. Right for a breaker, for what an inverter leg can deliver, and
      for an export LIMIT, which is contractual per exported flow - a site
      pushing 30 A out on two phases while pulling 10 A in on the third is
      exporting 30 A, not 20 A, and Slovenia meters it that way.
    * **Net** (the Excess pool): the total is the algebraic SUM, so an importing
      phase cancels an exporting one. Right for SURPLUS - with A and B importing
      1 A each and C exporting 2 A the site has nothing spare, so ``ABC`` is 0
      and a load on C may take nothing: taking C's 2 A would simply import.
      Under netting values stay signed and ``normalize``'s clamp-and-cascade is
      skipped. That cascade keeps a set of NON-NEGATIVE UPPER BOUNDS mutually
      consistent (``A <= AB`` and ``AB <= A + B``), which is what a gross pool
      holds. A net pool's fields are signed positions whose total is their
      algebraic sum, already consistent by construction, and clamping them at
      zero would throw away the very information the total is read from.

    ``get_available`` does NOT branch on the flag, and deliberately so. It once
    did, until the gross 1-phase rule was fixed to stop letting a two-phase
    field bound a load that is not on it (see below) - after which the two
    readings are provably identical: the remaining pair terms cannot bind,
    because ``(A + B) / 2 >= min(A, B)`` on a summed pool and
    ``total / 2 >= total / 3`` on a pooled one. Verified exhaustively over
    signed inputs. So the flag governs DEDUCTION and normalisation only, and a
    branch there would be dead code claiming a distinction that does not exist.
    """
    A: float = 0.0
    B: float = 0.0
    C: float = 0.0
    AB: float = 0.0
    AC: float = 0.0
    BC: float = 0.0
    ABC: float = 0.0
    netting: bool = False

    @classmethod
    def zeros(cls, netting: bool = False) -> PhaseConstraints:
        return cls(netting=netting)

    @classmethod
    def from_per_phase(
        cls, a: float, b: float, c: float, netting: bool = False
    ) -> PhaseConstraints:
        """Build constraints from per-phase values (symmetric inverter pattern).

        Multi-phase combos are the sum of their components - which is also
        exactly what a NET pool wants, so this is the constructor both use;
        only ``netting`` differs, and it changes how the fields are READ.
        """
        return cls(
            A=a, B=b, C=c,
            AB=a + b, AC=a + c, BC=b + c,
            ABC=a + b + c,
            netting=netting,
        )

    @classmethod
    def from_pool(cls, a: float, b: float, c: float, total: float) -> PhaseConstraints:
        """Build constraints for asymmetric inverter pattern.

        Per-phase limits may be less than total (due to per-phase inverter cap),
        but multi-phase combos can access the full pool.
        """
        return cls(
            A=a, B=b, C=c,
            AB=total, AC=total, BC=total,
            ABC=total,
        )

    # ``netting`` is carried from the LEFT operand throughout: combining pools
    # of different physics is a bug, not a case to average, and every live
    # combination (``_calculate_site_limit``'s grid + inverter) is gross on
    # both sides.
    def __add__(self, other: PhaseConstraints) -> PhaseConstraints:
        return PhaseConstraints(
            A=self.A + other.A, B=self.B + other.B, C=self.C + other.C,
            AB=self.AB + other.AB, AC=self.AC + other.AC, BC=self.BC + other.BC,
            ABC=self.ABC + other.ABC,
            netting=self.netting,
        )

    def get_available(self, mask: str) -> float:
        """Get per-phase current available for a load with given phase mask.

        Implements Multi-Phase Constraint Principle:
        - 1-phase on A: min(A, any 2-phase combo containing A, ABC)
        - 2-phase on AB: min(A, B, AB/2, ABC/2)
        - 3-phase: min(A, B, C, AB/2, AC/2, BC/2, ABC/3)
        """
        if mask not in VALID_PHASE_MASKS:
            _LOGGER.warning("Unknown phase mask '%s', returning 0", mask)
            return 0

        if len(mask) == 1:
            # Own phase and the site TOTAL - not the two-phase fields. ``AC`` is
            # a bound on a load spanning A and C; it is not a bound on a load on
            # C alone. Including it is harmless only while every value is
            # non-negative, where ``A + C >= C`` and the pair can never bind -
            # and wrong the moment a phase can go negative. The SOLAR pool can:
            # ``discharge_drain`` strips the pack's in-flight discharge out per
            # phase, so a phase whose household exceeds its own solar reads
            # negative, truthfully. On an evening site with export (0, 3, 4) A
            # and the pack discharging 6 A, the pool is (-2, 1, 2) with a site
            # total of 1 A, and a Solar Only load on C was refused outright
            # because ``AC = -2 + 2 = 0`` - bound by phase A, which it is not on.
            # Its own phase holds 2 A and the site has 1 A spare, so 1 A is the
            # answer: enough to use the real surplus, not enough to drain the
            # pack, which is what discharge_drain exists to prevent.
            return min(getattr(self, mask), self.ABC)

        elif len(mask) == 2:
            return min(
                getattr(self, mask[0]),
                getattr(self, mask[1]),
                getattr(self, mask) / 2,
                self.ABC / 2,
            )

        elif mask == 'ABC':
            return min(
                self.A, self.B, self.C,
                self.AB / 2, self.AC / 2, self.BC / 2,
                self.ABC / 3,
            )

    def deduct(self, current: float, mask: str) -> PhaseConstraints:
        """Deduct current from all affected phase combinations. Returns new instance."""
        if mask not in VALID_PHASE_MASKS:
            _LOGGER.warning("Unknown phase mask '%s', deduct skipped", mask)
            return self.copy()

        if self.netting:
            # Subtract from the named phases and from the site total. No cascade
            # (a claim on B is not a claim on A and C) and no clamp (the
            # remaining site total must stay readable: a 9.13 A claim against a
            # 4.35 A/phase pool leaves 3.91 A of site surplus, where the gross
            # path zeroed every field).
            #
            # ``ABC`` is carried as its OWN quantity rather than rebuilt from
            # the phase sum. For a netted pool the phases and the total answer
            # different questions - "how much can THIS phase absorb before it
            # buys" against "how much surplus does the site have" - and only on
            # a pool whose phases happen to sum to its total are the two the
            # same number. Rebuilding it assumed that identity, so on any pool
            # without it a deduction INFLATED the site total: the excess pool
            # for an asymmetric inverter is ``from_pool(t, t, t, t)``, where one
            # 9.13 A claim took ABC from 13.04 A to 16.52 A and every later load
            # sized itself on a surplus 3x larger than the site had.
            per_phase = {p: getattr(self, p) for p in "ABC"}
            for phase in mask:
                per_phase[phase] -= current
            a, b, c = per_phase["A"], per_phase["B"], per_phase["C"]
            # A claim on n phases draws ``current`` on each, so n x current
            # leaves the site. The pair fields stay plain sums of their phases;
            # they can never bind a load that spans them once A, B and ABC do.
            return PhaseConstraints(
                A=a, B=b, C=c,
                AB=a + b, AC=a + c, BC=b + c,
                ABC=self.ABC - current * len(mask),
                netting=True,
            )

        # NEVER OVER-DRAW. ``current`` is the load's MEASURED footprint
        # (``_pool_deduction``), so a device ignoring its permit can ask for
        # more than the pool holds - and this is the only pool that can be
        # over-drawn at all, since ``_deduct_from_sources`` caps solar and
        # excess at ``min(current, available)``.
        #
        # Left uncapped, the over-draw landed on the phase AND on every
        # combination containing it, and ``normalize``'s cascade then spread the
        # deficit sideways: at (-1, 8, 8) a 1 A overshoot on A pulled B from
        # 8 A to 6 A and C likewise, and (-5, 2, 2) zeroed all seven fields. The
        # physical pool is per-phase independent - three breaker poles, each
        # carrying its own phase - so an overshoot on one phase says nothing
        # about another's headroom, and shedding loads there was wrong.
        #
        # Capping at what the mask can actually take floors every field at 0 for
        # both pool shapes (a summed pool has ``AB = A + B >= A >= current``; a
        # pooled one has ``AB = total >= A >= current``), so the pool stays a
        # set of honest non-negative bounds and the cascade never meets a
        # signed value. The over-draw itself is a fact about the DEVICE, not
        # about what may be allocated next - the scenario suite's physical
        # invariants are what surface it.
        current = min(current, max(0.0, self.get_available(mask)))

        result = self.copy()

        # Deduct from individual phases
        for phase in mask:
            setattr(result, phase, getattr(result, phase) - current)

        # Deduct from affected 2-phase combinations
        for combo in ('AB', 'AC', 'BC'):
            overlap = sum(1 for p in mask if p in combo)
            if overlap > 0:
                setattr(result, combo, getattr(result, combo) - current * overlap)

        # Deduct total from ABC
        result.ABC -= current * len(mask)

        return result.normalize()

    def normalize(self) -> PhaseConstraints:
        """Apply cascading limits to ensure constraint consistency. Returns new instance."""
        if self.netting:
            # Nothing to reconcile: a net pool's combinations are sums of its
            # phases by construction, so it is always already consistent. And
            # the cascade below would destroy it - it clamps at zero, which
            # discards the signed position the total is read from.
            return self.copy()

        r = self.copy()

        for _ in range(2):
            # DOWNWARD: larger combos limited by smaller components
            r.AB = min(r.AB, r.A + r.B, r.ABC)
            r.AC = min(r.AC, r.A + r.C, r.ABC)
            r.BC = min(r.BC, r.B + r.C, r.ABC)

            r.ABC = min(
                r.ABC,
                r.A + r.B + r.C,
                r.AB + r.C,
                r.AC + r.B,
                r.BC + r.A,
            )

            # UPWARD: smaller components limited by larger combos
            r.A = min(r.A, r.AB, r.AC, r.ABC)
            r.B = min(r.B, r.AB, r.BC, r.ABC)
            r.C = min(r.C, r.AC, r.BC, r.ABC)

        # Clamp non-negative
        for name in ("A", "B", "C", "AB", "AC", "BC", "ABC"):
            setattr(r, name, max(0, getattr(r, name)))

        return r

    def copy(self) -> PhaseConstraints:
        return replace(self)

    def __repr__(self) -> str:
        # The basis is named only when it is the unusual one, so every gross
        # pool's debug line stays byte-identical to what it has always been.
        # It belongs here because the same fields mean different things under
        # each basis, and a log without it cannot be read.
        basis = ", net" if self.netting else ""
        return (f"PC(A={self.A:.1f}, B={self.B:.1f}, C={self.C:.1f}, "
                f"AB={self.AB:.1f}, AC={self.AC:.1f}, BC={self.BC:.1f}, "
                f"ABC={self.ABC:.1f}{basis})")
