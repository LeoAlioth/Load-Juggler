"""Site Remaining Power is the physical pool the loads were offered.

Machine-authored tests - not yet human-reviewed.

``engine/hub_result.py`` used to re-derive Site Remaining Power (and its
per-phase, grid and inverter breakdown) from the site's headroom terms - grid
breaker headroom + solar less the house + battery discharge not yet flowing,
capped at the inverter's rating less its current output - while the chargers
were sized from the ``PhaseConstraints`` the calculator built. Two derivations
of one quantity, and they disagreed: settled, 95 of 223 scenarios published a
Site Remaining Power more than 5 W from the pool. 8 over it, by up to
22 080 W, all with *Allow Grid Charging* off - the breaker published as
headroom the engine never grants; 87 under it, by up to 14 950 W - the
inverter's current output, our own loads' draw included, taken off its rating,
where the pool hands that draw back.

The published figures now come FROM those pools (``SiteContext.pool_snapshot``,
the same dict the Overview shows as the pool detail). Pinned on every
cycle of every YAML scenario: ``test_scenarios.test_scenario`` checks
``_disagreements`` (below) as it runs each one - each published figure equals
the pool it names, to the rounding the sensor publishes. (Its own replay of
every scenario was folded in there 2026-12-11, test-suite consolidation.)
Before the fix, measured: 95 of 223 scenarios settled on a Site Remaining
Power more than 5 W from the pool their loads were offered, from +22 080 W to
-14 950 W; and 52 of 230 published a Solar Remaining Power more than 2 W from
the solar pool's sun share, from +5 599 W to -4 000 W.

Solar Remaining Power / Current joined them later. It was re-derived as the
solar production less ``household_consumption_total`` - a total built only
beside a production sensor - and wherever that total was missing nothing was
taken off: 52 of 230 scenarios published a figure more than 2 W from the sun's
share of the solar pool their Solar loads were offered, on some cycle, from
+5 599 W (a series hybrid's output sensor reading the import passing through
it, all of it published as sun) to -4 000 W (a solar sensor reading 0 W at
night beside a battery whose power is not read, whose export the pool
offers). It now reads the pool's ``sun`` share
(``target_calculator._calculate_solar_surplus``) - and publishes None
(unknown) off-grid where nothing measures the house
(``target_calculator.household_unknown``), where the pool is empty for want
of the battery's flow and the whole production used to be published; and
grid-tied beside a battery whose power is unread, where the pool's sun is the
bare export, every watt of it the battery's at night (4 000 W in
grid-battery-power-unread-2kw-import).
"""

from custom_components.dynamic_ocpp_evse.calculations.target_calculator import (
    household_unknown,
)
from custom_components.dynamic_ocpp_evse.engine.hub_result import (
    _build_hub_result,
)

# The pool snapshot rounds to 0.01 A; at 230 V that is 1.15 W, and the
# published watts round to 1 W.
TOLERANCE_W = 2.0
TOLERANCE_A = 0.051


def _published(site):
    """The hub result for a site the calculator has just run on."""
    return _build_hub_result(site)


def _disagreements(site):
    """Every published figure that is not the pool it names."""
    result = _published(site)
    detail = site.pool_snapshot
    physical = detail["physical"]["start"]
    v = site.voltage
    out = []
    checks = [("total_site_available_power", physical["ABC"] * v, TOLERANCE_W)]
    for part in ("grid", "inverter", "sun"):
        if part not in detail:
            out.append(f"the pool snapshot has no {part} part")
    if not out:
        grid = detail["grid"]["start"]["ABC"]
        checks += [
            ("available_grid_power", grid * v, TOLERANCE_W),
            ("available_grid_current", grid, TOLERANCE_A),
            ("available_inverter_current", detail["inverter"]["start"]["ABC"], TOLERANCE_A),
        ]
        solar_keys = ("available_solar_power", "available_solar_current")
        # A battery whose power is unread: grid-tied the export the pool
        # starts from may be the battery's, and nothing takes it back off;
        # off-grid the pool is built from its flow.
        battery_unread = site.battery_power is None and site.battery_soc is not None
        if household_unknown(site) or battery_unread:
            # Off-grid with nothing measuring the house, the empty pool is not
            # a measurement: Solar Remaining is unknown, not 0 W - nor with
            # nothing telling the sun from the battery.
            out += [
                f"{key} {result[key]} where nothing tells the sun's share"
                for key in solar_keys
                if result[key] is not None
            ]
        else:
            # The sun's share of the solar pool, nothing below 0.
            sun = max(0.0, detail["sun"]["start"]["ABC"])
            checks += list(zip(solar_keys, (sun * v, sun), (TOLERANCE_W, TOLERANCE_A)))
    for key, phase in zip(
        ("available_current_a", "available_current_b", "available_current_c"),
        "ABC",
    ):
        # What a single-phase load on that phase could be offered.
        checks.append((key, min(physical[phase], physical["ABC"]), TOLERANCE_A))
    for key, pool, tolerance in checks:
        if result[key] is None or abs(result[key] - pool) > tolerance:
            out.append(f"{key} {result[key]} where the pool is {pool:.2f}")
    return out
