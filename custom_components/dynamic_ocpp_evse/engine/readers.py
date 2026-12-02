"""Load Juggler - HA-state edge of the engine: sensor reading and smoothing.

Everything in here is the boundary between Home Assistant's entity states and
the numbers the calculation engine works with: the ``_UNAVAILABLE`` sentinel a
configured-but-unreadable sensor resolves to, ``_read_entity()`` and the
per-domain readers built on it (grid phases, inverter output, inverter and
fleet-member configuration), the EMA smoothing and stale-guard holdover that
decide what an unavailable feed stands in for, and the small debug formatters
that print a reading and its smoothed value side by side.

Split out of hub_calculation.py, which now consumes these readers rather than
defining them; config_flow.py reuses two of them for its live previews.
"""

import logging
import math
import re
import time
from datetime import datetime, timezone

from homeassistant.util import dt as dt_util

from ..calculations import PhaseValues
from ..const import (
    CONF_BASE_CONSUMPTION,
    DEFAULT_BASE_CONSUMPTION,
    CHARGE_RATE_UNIT_WATTS,
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_CAPACITY_ENTITY_ID,
    CONF_BATTERY_CHARGE_TARGET_ENTITY_ID,
    CONF_BATTERY_MAX_CHARGE_POWER,
    CONF_BATTERY_MAX_DISCHARGE_POWER,
    CONF_BATTERY_POWER_ENTITY_ID,
    CONF_BATTERY_SOC_ENTITY_ID,
    CONF_BATTERY_SOC_FULL,
    CONF_CHARGE_RATE_UNIT,
    CONF_INVERTER_MAX_POWER,
    CONF_INVERTER_MAX_POWER_ENTITY_ID,
    CONF_INVERTER_INPUT_IS_GRID,
    CONF_INVERTER_INPUT_PHASE_A_ENTITY_ID,
    CONF_INVERTER_INPUT_PHASE_B_ENTITY_ID,
    CONF_INVERTER_INPUT_PHASE_C_ENTITY_ID,
    CONF_INVERTER_MAX_POWER_PER_PHASE,
    CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID,
    CONF_INVERTER_OUTPUT_PHASE_B_ENTITY_ID,
    CONF_INVERTER_OUTPUT_PHASE_C_ENTITY_ID,
    CONF_INVERTER_SUPPORTS_ASYMMETRIC,
    CONF_INVERT_PHASES,
    CONF_MAX_IMPORT_POWER_ENTITY_ID,
    CONF_NAME,
    CONF_PACING_ENERGY_ENTITY_ID,
    CONF_BASE_CONSUMPTION_ENTITY_ID,
    CONF_PACING_HORIZON_ENTITY_ID,
    CONF_FORECAST_EXCESS_FULL_ENTITY_ID,
    CONF_PHASE_A_CURRENT_ENTITY_ID,
    CONF_PHASE_B_CURRENT_ENTITY_ID,
    CONF_PHASE_C_CURRENT_ENTITY_ID,
    CONF_SOC_LIMIT_NORMAL_ENTITY_ID,
    CONF_SOLAR_FORECAST_DEVICE_IDS,
    CONF_SOLAR_PRODUCTION_ENTITY_ID,
    DEFAULT_BATTERY_CAPACITY_KWH,
    DEFAULT_BATTERY_SOC_FULL,
    DEFAULT_CHARGE_RATE_UNIT,
    DEFAULT_PHASE_VOLTAGE,
    DOMAIN,
    CTRL_FAST_TAU_S,
    DEFAULT_SITE_UPDATE_FREQUENCY,
    EMA_TAU_S,
    ema_alpha_for,
    INPUT_STALE_TIMEOUT,
    INVERTER_RT_ENFORCED_CHARGE_W,
    WATTS_PROFILE_TOLERANCE,
)
from ..calculations.utils import is_number
from ..helpers import get_entry_value
from ..registry import get_inverters_for_hub
from .. import units
from . import fleet
from .forecast_reader import resolve_forecast_sensor

_LOGGER = logging.getLogger(__name__)


# Phase labels used for loop-based per-phase processing
_PHASE_LABELS = ("A", "B", "C")

# Sentinel: sensor is configured but currently unavailable/unknown
_UNAVAILABLE = object()

# Where the per-cycle weight for this site is stashed, so every _smooth call
# picks it up without threading the refresh interval through a dozen
# signatures. Set once per cycle by set_ema_interval(); absent it falls back to
# the historic fixed weight.
_ALPHA_KEY = "_ema_alpha"
# The cadence that produced that weight, kept beside it so a filter with its
# OWN time constant (the directional pair below) can convert for itself rather
# than scaling someone else's weight.
_DT_KEY = "_ema_dt"
# The charge controller's fast time constant for this cycle - a Filters-page
# dial - stored beside the cadence so _smooth_directional converts it itself.
_FAST_TAU_KEY = "_ema_fast_tau"


def _default_alpha() -> float:
    """The weight for a dict no cycle has set an interval on.

    In production this cannot happen - hub_calculation calls
    ``set_ema_interval`` before every smooth - but direct callers and tests
    reach ``_smooth`` cold. Derived from the default cadence rather than being
    a hand-written weight, so it stays the same filter as a default-configured
    site instead of a second number that can drift away from one.
    """
    return ema_alpha_for(DEFAULT_SITE_UPDATE_FREQUENCY)


def set_ema_interval(ema_dict: dict, dt: float, tau: float = EMA_TAU_S,
                     fast_tau: float = CTRL_FAST_TAU_S) -> float:
    """Record this site's refresh cadence and filter time constants for the
    cycle. Returns the slow weight.

    ``tau`` and ``fast_tau`` are the hub's Filters-page dials. Their defaults
    are the constants they override, so a caller that passes nothing gets the
    pre-page filter exactly.
    """
    alpha = ema_alpha_for(dt, tau)
    ema_dict[_ALPHA_KEY] = alpha
    ema_dict[_DT_KEY] = dt
    ema_dict[_FAST_TAU_KEY] = fast_tau
    return alpha


def _smooth(ema_dict: dict, key: str, raw, alpha: float | None = None):
    """Apply EMA smoothing to a sensor reading. Returns smoothed value.

    State is stored in ema_dict[key] between calls.
    - None values pass through (sensor not configured).
    - _UNAVAILABLE holds the last known EMA value (sensor temporarily down).
    """
    if raw is None:
        return None
    if raw is _UNAVAILABLE:
        # Sensor unavailable - hold last known EMA value
        return ema_dict.get(key)
    try:
        val = float(raw)
    except (ValueError, TypeError):
        return ema_dict.get(key)
    if not math.isfinite(val):
        return ema_dict.get(key)
    if alpha is None:
        alpha = ema_dict.get(_ALPHA_KEY, _default_alpha())
    prev = ema_dict.get(key)
    if prev is None:
        ema_dict[key] = val
        return val
    smoothed = alpha * val + (1 - alpha) * prev
    ema_dict[key] = smoothed
    return round(smoothed, 2)


def _smooth_directional(ema_dict: dict, key: str, raw, fast_away: bool):
    """An EMA whose weight depends on which way the reading is moving.

    ``fast_away=True``: a move AWAY from zero - deeper export, heavier import,
    a sign flip - takes the fast weight; a move back toward zero keeps the slow
    one. ``fast_away=False`` is the mirror, for battery power: fast toward zero,
    slow away. The two are a matched pair for the charge controller's feedback
    law ``battery + (export − setpoint)``: a permit cut is battery↓ and export↑
    in the same instant, so if export were fast and battery slow the law would
    read the transition twice and overshoot (the steady rig hunted through nine
    writes with the export side alone; the mirrored pair settles in one).

    Everything else is ``_smooth``'s contract - None passes through, an
    unavailable reading holds the last value, the first reading seeds - which
    is why this only chooses the weight and delegates.

    The fast weight is time-based like ``_smooth``'s slow one: its own time
    constant (``_FAST_TAU_KEY``) converted at this site's cadence - NOT a ratio
    against the slow weight. The ratio form saturated at 1.0 from about a 4 s
    cadence up, which is "no smoothing at all" and breaks the matched pair the
    feedback law depends on.

    Pure function - unit-testable.
    """
    prev = ema_dict.get(key)
    try:
        val = float(raw)
    except (ValueError, TypeError):
        val = math.nan
    alpha = None  # _smooth's own (slow) weight
    if prev is not None and math.isfinite(val):
        away = abs(val) > abs(prev) or (val * prev < 0)
        if away == fast_away:
            alpha = ema_alpha_for(
                ema_dict.get(_DT_KEY, DEFAULT_SITE_UPDATE_FREQUENCY),
                ema_dict.get(_FAST_TAU_KEY, CTRL_FAST_TAU_S),
            )
    return _smooth(ema_dict, key, raw, alpha)


def _stale_guard(hub_runtime: dict, ema_dict: dict, key: str, raw, fallback):
    """Bound how long an unavailable sensor may coast on its held EMA value.

    While `raw` is _UNAVAILABLE the EMA downstream holds the last known value -
    fine for a brief dropout, but a sensor that died at 8 kW must not feed
    phantom power forever. After INPUT_STALE_TIMEOUT seconds of continuous
    unavailability this clears the EMA state and returns `fallback` instead,
    so the safe value takes effect immediately rather than decaying through
    the EMA. A fresh reading clears the timer.
    """
    stale_since = hub_runtime.setdefault("_input_stale_since", {})
    if raw is _UNAVAILABLE:
        since = stale_since.setdefault(key, time.monotonic())
        elapsed = time.monotonic() - since
        if elapsed > INPUT_STALE_TIMEOUT:
            if ema_dict.pop(key, None) is not None:
                _LOGGER.warning(
                    "Input '%s' unavailable for %.0fs (>%ds) - falling back to %s",
                    key,
                    elapsed,
                    INPUT_STALE_TIMEOUT,
                    fallback,
                )
            return fallback
        return raw
    stale_since.pop(key, None)
    return raw


def _read_phase_attr(attrs: dict, keys: tuple) -> float | None:
    """Try to read a numeric phase current from entity attributes using multiple naming conventions.

    Case-insensitive: handles L1/l1/L1_current/l1_current etc.
    """
    lower_attrs = {k.lower(): v for k, v in attrs.items()}
    for key in keys:
        val = lower_attrs.get(key.lower())
        if val is not None and is_number(val):
            return float(val)
    return None


def _clamp_reported_phase_draw(charger, entry, charger_entity_id, max_current):
    """Clamp a charger's reported per-phase draws at its max_current.

    Some OCPP integrations put the *total* current where a per-phase figure is
    expected - 24 A total on a 3-phase charger booked as 24 A on each line adds
    up to 72 A. The feedback loop then subtracts three times the real draw from
    grid consumption, fabricates export, and the engine hands out phantom
    surplus. Applies to every path that derives all phases from one number.

    Allows WATTS_PROFILE_TOLERANCE (10 %) when using W-based charging profiles
    (voltage and rounding variance make a legitimate draw sit just above
    max_current).
    """
    cru = get_entry_value(entry, CONF_CHARGE_RATE_UNIT, DEFAULT_CHARGE_RATE_UNIT)
    clamp_threshold = (
        max_current * (1 + WATTS_PROFILE_TOLERANCE)
        if cru == CHARGE_RATE_UNIT_WATTS
        else max_current
    )
    for attr in ("l1_current", "l2_current", "l3_current"):
        val = getattr(charger, attr)
        if val > clamp_threshold:
            _LOGGER.warning(
                "EVSE %s: %s=%.1fA exceeds max_current=%.1fA - "
                "clamping (charger may be reporting total instead of per-phase)",
                charger_entity_id,
                attr,
                val,
                max_current,
            )
            setattr(charger, attr, max_current)


def _read_entity(hass, entity_id: str, default=0, unit: str = None, voltage: float = 0.0):
    """Read a numeric value from an HA entity, converted to ``unit``.

    Args:
        hass: Home Assistant instance
        entity_id: The entity ID to read
        default: Default value if entity not configured
        unit: Canonical unit wanted - "A", "W" or "V". None reads the raw
              number (percentages, and entities we ourselves wrote).
        voltage: Site phase voltage, required for A↔W conversions.

    Returns:
        float: The entity's numeric value, converted.
        _UNAVAILABLE: The entity is configured but currently unavailable/unknown.
        default: The entity_id is not provided (not configured).

    The read itself is ``units.read_number`` - conversion, the availability
    predicate and the non-finite check in one place. Everything it rejects (a
    dead sensor, a "nan" state, an Inf manufactured by the conversion) resolves
    to the same sentinel, so a NaN sensor engages the caller's holdover and
    stale timeout exactly like a dead one instead of feeding NaN into the
    arithmetic.
    """
    if not entity_id:
        return default
    value = units.read_number(hass, entity_id, unit, voltage)
    return _UNAVAILABLE if value is None else value


# A phase reading in W or kW is turned into amps with ITS phase's measured voltage
# where the meter publishes one (JUG-51, the third site 2026-12-01: B sagged to
# ~216 V under a one-phase charge and the fixed 230 V read it 1.3 A low, so the
# charger was permitted that much over the breaker). A voltage outside this band
# is taken for a glitch and the fixed one stands for that cycle.
PHASE_VOLTAGE_MIN = 180.0
PHASE_VOLTAGE_MAX = 260.0
_PHASE_TOKEN = re.compile(r"(?<=_)(l?[123]|[abc])(?=_|$)")
_PHASE_NUMBER = {"a": "1", "b": "2", "c": "3", "l1": "1", "l2": "2", "l3": "3", "1": "1", "2": "2", "3": "3"}
# DC voltages on the same device are never a phase's voltage: Kozolec's GX has only
# sensor.gx_device_dc_battery_voltage (~52 V), which the "only voltage sensor" rule took.
_DC_TOKEN = re.compile(r"(?:^|[._])(dc|battery|bat|pv|mppt)(?=_|$)")
# ponytail: cached by entity id for the life of the process; a re-wired meter needs a reload
_VOLTS_FOR: dict = {}


def _phase_of(entity_id: str):
    """The phase an entity id names (its last phase token, as "1"/"2"/"3"), or None."""
    found = _PHASE_TOKEN.findall(entity_id or "")
    return _PHASE_NUMBER.get(found[-1]) if found else None


def phase_voltage_entity(hass, entity_id):
    """The voltage sensor of ``entity_id``'s phase on the same device, or None: the
    one whose name carries the same phase, or the device's only voltage sensor
    (a one-phase meter). Worked out once per entity (_VOLTS_FOR)."""
    if entity_id in _VOLTS_FOR:
        return _VOLTS_FOR[entity_id]
    found = None
    try:
        from homeassistant.helpers import entity_registry as er

        reg = er.async_get(hass)
        entry = reg.async_get(entity_id)
        if entry is not None and entry.device_id:
            volts = []
            for e in er.async_entries_for_device(reg, entry.device_id):
                st = hass.states.get(e.entity_id)
                unit = st.attributes.get("unit_of_measurement") if st is not None else None
                if e.domain == "sensor" and not _DC_TOKEN.search(e.entity_id) and (
                        (e.device_class or e.original_device_class) == "voltage"
                        or units.normalize(unit) in ("V", "MV", "KV")):
                    volts.append(e.entity_id)
            phase = _phase_of(entity_id)
            same = [v for v in volts if phase is not None and _phase_of(v) == phase]
            found = same[0] if len(same) == 1 else (volts[0] if len(volts) == 1 else None)
    except Exception:  # noqa: BLE001 - no registry (tests) or an odd device: the fixed voltage
        found = None
    _VOLTS_FOR[entity_id] = found
    return found


def _measured_voltage(hass, entity_id, voltage):
    """The voltage a W / kW phase reading is divided by: its phase's measured one
    when in PHASE_VOLTAGE_MIN..MAX, else ``voltage`` (the hub's fixed one)."""
    state = hass.states.get(entity_id) if entity_id else None
    unit = units.normalize(state.attributes.get("unit_of_measurement")) if state is not None else ""
    if unit not in ("W", "KW"):
        return voltage
    v = units.read_number(hass, phase_voltage_entity(hass, entity_id), units.DOMAIN_VOLTS)
    return v if v is not None and PHASE_VOLTAGE_MIN <= v <= PHASE_VOLTAGE_MAX else voltage


def _read_signed_amps(hass, entity_id, voltage):
    """One grid CT or inverter output phase in amps, SIGNED (A/mA/W/kW accepted).

    The sign is real information on both, so it is passed straight through. On
    a grid CT negative is export - a meter's power entity is often the only
    signed reading it publishes (its current entity is often magnitude-only),
    which is why watts are accepted at all. On an inverter output negative is
    power flowing IN: a hybrid with another (AC-coupled) inverter on its load
    port reads negative output up to the child's production. Taking a magnitude
    there fabricates output that does not exist, and clamping it to 0 throws
    away the very term the fleet sum needs to net the child's back-feed against
    its parent - the non-negativity clamps live at the aggregates where physics
    demands them (a member's derived production, the fleet solar total,
    per-phase household), never on the raw reading.

    Returns None for an unconfigured phase, _UNAVAILABLE for a configured
    sensor that is temporarily unreadable - the caller's stale guard and EMA
    decide what that stands for.
    """
    if entity_id:
        voltage = _measured_voltage(hass, entity_id, voltage)
    return _read_entity(hass, entity_id, None, unit=units.DOMAIN_AMPS, voltage=voltage)


def _coerce(v, default=0):
    """Convert _UNAVAILABLE sentinel to a safe default for non-smoothed use."""
    return default if v is _UNAVAILABLE else v


def _f(value):
    """``value`` as a float; None stays None."""
    return None if value is None else float(value)


def _unavailable_entities(hass, entry, checks) -> list:
    """``(label, entity_id)`` for each of ``checks`` - ``(label, conf key)``
    pairs - that ``entry`` configures and that cannot be read right now."""
    found = []
    for label, conf_key in checks:
        entity_id = get_entry_value(entry, conf_key, None)
        if entity_id and units.is_unavailable(hass.states.get(entity_id)):
            found.append((label, entity_id))
    return found


def _check_entity_availability(hass, hub_entry, members) -> list:
    """Return unavailable hub-configured entities as ``(label, entity_id)``.

    Grid CTs are tracked separately (stale-timeout logic); this covers the
    hub's max-import-power sensor and every inverter entry's solar, battery
    and output sensors so a missing feed shows up on the hub Status sensor
    instead of silently defaulting to 0.
    Returns the short label and the entity_id so the caller can both name the
    sensor in the status line and spell out the full detail in a warning.
    ``members`` is this cycle's fleet (``_read_fleet_members``), whose forecast
    devices are checked.
    """
    unavailable = _unavailable_entities(hass, hub_entry, (
        # Whenever it is configured, whatever the slider checkbox says: a set
        # override sensor is always read by the engine (hub_calculation.
        # _read_max_import_power), and an unreadable one lifts the cap to
        # unlimited, which is exactly when the owner needs to hear about it.
        # 565a0bf gated this on the checkbox, reading the SE17K's ten dropouts
        # a morning as noise from an unused feature; the sensor was in use,
        # and those dropouts were the SolarEdge integration blinking - the
        # same source as the grid CTs, which is why every load went
        # unavailable in the same instants.
        ("Max import power sensor", CONF_MAX_IMPORT_POWER_ENTITY_ID),
        # Pacing falls back to unpaced when either is unreadable - the very
        # moment a paced load starts racing, so the status says why.
        ("Base consumption sensor", CONF_BASE_CONSUMPTION_ENTITY_ID),
        ("Pacing energy sensor", CONF_PACING_ENERGY_ENTITY_ID),
        ("Pacing horizon sensor", CONF_PACING_HORIZON_ENTITY_ID),
    ))
    # Unknown is an answer for this one, not a dropout: the forecast never
    # reaches a full pack (_no_full_in_sight), and the early start is simply
    # off. Unavailable still warns.
    full = get_entry_value(hub_entry, CONF_FORECAST_EXCESS_FULL_ENTITY_ID, None)
    if full and units.is_unavailable(hass.states.get(full)) and not _no_full_in_sight(hass.states.get(full)):
        unavailable.append(("Next full charge sensor", full))
    # Per-inverter entries: their output and battery sensors feed the fleet
    # aggregation, which fails open member-by-member - the status sensor is
    # where a dropout becomes visible, named per inverter.
    for inv_entry in get_inverters_for_hub(hass, hub_entry.entry_id):
        inv_name = get_entry_value(inv_entry, CONF_NAME, inv_entry.title)
        unavailable += _unavailable_entities(hass, inv_entry, (
            (f"Solar production ({inv_name})", CONF_SOLAR_PRODUCTION_ENTITY_ID),
            (f"Inverter {inv_name} output (L1)", CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID),
            (f"Inverter {inv_name} output (L2)", CONF_INVERTER_OUTPUT_PHASE_B_ENTITY_ID),
            (f"Inverter {inv_name} output (L3)", CONF_INVERTER_OUTPUT_PHASE_C_ENTITY_ID),
            (f"Inverter {inv_name} input (L1)", CONF_INVERTER_INPUT_PHASE_A_ENTITY_ID),
            (f"Inverter {inv_name} input (L2)", CONF_INVERTER_INPUT_PHASE_B_ENTITY_ID),
            (f"Inverter {inv_name} input (L3)", CONF_INVERTER_INPUT_PHASE_C_ENTITY_ID),
            (f"Inverter {inv_name} capacity", CONF_INVERTER_MAX_POWER_ENTITY_ID),
            (f"Battery SOC ({inv_name})", CONF_BATTERY_SOC_ENTITY_ID),
            (f"Battery power ({inv_name})", CONF_BATTERY_POWER_ENTITY_ID),
            (f"Battery charge target ({inv_name})", CONF_BATTERY_CHARGE_TARGET_ENTITY_ID),
        ))

    # Forecast sources fail open in the clipping maths - the status sensor is
    # the only place a dropout is visible. A configured forecast DEVICE with
    # no watts-bearing sensor right now (integration down, states missing)
    # counts as unavailable.
    for device_id in fleet.forecast_device_ids(members):
        if resolve_forecast_sensor(hass, device_id) is None:
            unavailable.append(("Solar forecast device", device_id))
    return unavailable


def _fv(v):
    """Format value for debug: None->'n/a', number->'12.3'."""
    if v is None:
        return "n/a"
    if isinstance(v, (int, float)):
        return f"{v:.1f}"
    return str(v)


def _fv2(raw, smoothed):
    """Format smoothed(raw) pair. Always shows both values."""
    if raw is None:
        return _fv(smoothed)
    return f"{_fv(smoothed)}({_fv(raw)})"


def _read_grid_phases(hass, hub_entry, voltage=DEFAULT_PHASE_VOLTAGE):
    """Read per-phase grid current and apply inversion.

    Returns a 3-list, one entry per phase:
      * ``None``          - no CT configured on this phase
      * ``_UNAVAILABLE``  - CT configured but its reading is not usable
      * ``float``         - signed amps (negative means export)

    The sentinel is NOT coerced to 0 A here, and that is the whole point. 0 A on
    a grid phase means "the house is importing nothing", which grants the entire
    main breaker as headroom - the single most dangerous value this function
    could invent. It used to return exactly that and rely on a separate stale
    block downstream to overwrite it, i.e. on two independently hand-rolled
    "is this usable?" tests agreeing forever. Propagating the sentinel instead
    forces the holdover to be what decides the substitute value; the caller has
    the EMA history and the stale timer, this reader has neither.

    The consumption/export split is deliberately not done here either: the
    caller only has a meaningful split after smoothing and the holdover, so it
    splits the smoothed phases itself.
    """
    phase_entities = [
        get_entry_value(hub_entry, conf, None)
        for conf in (
            CONF_PHASE_A_CURRENT_ENTITY_ID,
            CONF_PHASE_B_CURRENT_ENTITY_ID,
            CONF_PHASE_C_CURRENT_ENTITY_ID,
        )
    ]
    invert_phases = get_entry_value(hub_entry, CONF_INVERT_PHASES, False)

    raw_phases = []
    for entity in phase_entities:
        if not entity:
            raw_phases.append(None)
            continue
        raw = _read_signed_amps(hass, entity, voltage)
        if units.is_unusable_number(raw):
            # Sentinel (or anything else non-numeric) passes straight through -
            # inverting or defaulting it here would destroy the information the
            # caller's holdover needs.
            raw_phases.append(_UNAVAILABLE)
            continue
        raw_phases.append(-raw if invert_phases else raw)

    return raw_phases


def _resolve_grid_phases(raw_phases, ema_inputs, main_breaker_rating):
    """Substitute a safe value for every unreadable grid phase.

    The counterpart to _read_grid_phases' refusal to invent a number, and the
    ONLY place allowed to decide what an unreadable grid CT stands in for.
    Returns ``(resolved_phases, any_stale, assumed_phases)``;
    ``resolved_phases`` holds only floats and Nones, so nothing unusable can
    reach the EMA smoothing, the engine, or the published grid figures.

    Documented failure-mode behaviour, unchanged:
      * a reading we have history for → hold the last known EMA value, which a
        brief dropout then coasts on with no visible effect;
      * no history at all (cold start) → assume the phase is loaded right up to
        the main breaker. Worst case on purpose: it hands out no headroom, where
        the 0 A this used to fall back to handed out all of it.
    The >GRID_STALE_TIMEOUT escalation is the caller's, driven by the
    ``any_stale`` flag through _track_grid_stale.

    ``assumed_phases`` is a per-phase tuple of bools marking ONLY the second
    case - the phases standing on the breaker assumption rather than on a
    reading or a held EMA value. It exists because the two substitutes are
    different kinds of number: a held EMA value is a legitimate estimate of
    what the phase was doing a moment ago and is fine to publish as a
    measurement, whereas the breaker assumption is a fabrication chosen for
    safety, and publishing it paints a 3 x breaker x voltage spike onto the
    grid sensors, the recorder and long-term statistics (issue: cold-start
    failsafe published as a measurement). The publisher (engine/hub_result.py)
    nulls the grid MEASUREMENTS while any phase is flagged; the allocation
    keeps using the assumption, which is what makes it safe. Derived here
    rather than re-tested downstream: this is the one place that knows which
    substitute each phase got.

    Driven by the READINGS, not by a second walk over the config keys. The
    sentinel is the single source of truth for "this CT is unreadable", so there
    is no membership list here that can drift away from the reader's - which is
    what made the old coerce-to-0 arrangement a landmine rather than merely a
    duplication.

    Pure: a list, the EMA dict, a number. No hass, no config entry.
    """
    resolved = list(raw_phases)
    assumed = [False] * len(resolved)
    any_stale = False
    for i, raw in enumerate(resolved):
        if raw is None:
            continue  # No CT and no inverter sensor on this phase
        if not units.is_unusable_number(raw):
            continue  # Usable signed reading
        held = ema_inputs.get(f"grid_{i}")
        resolved[i] = main_breaker_rating if held is None else held
        assumed[i] = held is None
        any_stale = True
    return resolved, any_stale, tuple(assumed)


def _track_grid_stale(hub_runtime, any_stale, now):
    """Seconds of CONTINUOUS grid-CT unavailability, 0 while the CTs are healthy.

    State lives in ``hub_runtime['grid_stale_since']``; a single healthy cycle
    clears it, so the duration only ever measures an unbroken outage. The caller
    compares it against GRID_STALE_TIMEOUT to force charging EVSEs down to
    minimum current and shed binary loads.

    Pure apart from the log lines: the clock is passed in, which is what lets
    the timeout path be tested without waiting a minute.
    """
    if any_stale:
        if "grid_stale_since" not in hub_runtime:
            hub_runtime["grid_stale_since"] = now
            _LOGGER.warning("Grid CT sensor(s) unavailable - holding last known values")
        return now - hub_runtime["grid_stale_since"]
    if "grid_stale_since" in hub_runtime:
        _LOGGER.info(
            "Grid CT sensors recovered after %.0fs",
            now - hub_runtime["grid_stale_since"],
        )
    hub_runtime.pop("grid_stale_since", None)
    return 0


def _smooth_member_output(output_pv, hub_runtime, ema_inputs, key_prefix):
    """Stale-guard + EMA a member's per-phase inverter output, under keys
    namespaced by the inverter entry's id."""
    if output_pv is None:
        return None
    smoothed = [
        _smooth(
            ema_inputs,
            f"{key_prefix}{i}",
            _stale_guard(
                hub_runtime,
                ema_inputs,
                f"{key_prefix}{i}",
                getattr(output_pv, p),
                None,
            ),
        )
        for i, p in enumerate(("a", "b", "c"))
    ]
    return PhaseValues(*smoothed)


def _read_enforced_charge_limit(hass, entry):
    """The charge rate our own control is currently holding this member to, in W.

    Not an entity read: the inverter's charge control records it in that entry's
    runtime dict (``INVERTER_RT_ENFORCED_CHARGE_W``) as it drives the register,
    because it is the only place that knows whether the switch is armed, what the
    register actually reads back, and what unit that register counts in.

    None whenever nothing is being held back - switch off, no advice, released,
    no register configured at all, or simply before the first write pass of a
    fresh start - and None is exactly what leaves the member at its nameplate
    charge rate in ``fleet.charge_power_total()``.
    """
    inverter_rt = hass.data.get(DOMAIN, {}).get("inverters", {}).get(entry.entry_id) or {}
    value = inverter_rt.get(INVERTER_RT_ENFORCED_CHARGE_W)
    return float(value) if is_number(value) else None


# What a capacity sensor reading 0 stands for. The engine reads a falsy capacity as "no
# capacity configured" (unconstrained), so a failsafe that drops the sensor to 0 W must
# land on a figure that still constrains: 1 W allocates nothing.
_CAPACITY_SENSOR_FLOOR_W = 1.0


def _inverter_capacity(hass, entry, hub_runtime):
    """The inverter's total capacity (W): the optional capacity sensor's live value, else
    the fixed setting.

    HELD while the sensor is unreadable - a brief unavailability must not release a
    capacity an automation has just lowered on an over-temperature alarm - and the fixed
    setting only until the sensor has first read in this hub's lifetime.
    """
    fixed = get_entry_value(entry, CONF_INVERTER_MAX_POWER, None)
    entity = get_entry_value(entry, CONF_INVERTER_MAX_POWER_ENTITY_ID, None)
    if not entity:
        return fixed
    held = hub_runtime.setdefault("_inverter_capacity_hold", {})
    live = units.read_number(hass, entity, units.DOMAIN_WATTS)
    if live is None:
        live = held.get(entry.entry_id)
    else:
        held[entry.entry_id] = live
    return fixed if live is None else max(live, _CAPACITY_SENSOR_FLOOR_W)


def _read_base_consumption(hass, hub_entry, hub_runtime):
    """The house's base draw (W) the clipping forecast uses: the optional sensor's live
    value, else the typed setting.

    HELD while the sensor is unreadable, and the typed figure only until it has first read
    in this hub's lifetime (the same shape as ``_inverter_capacity``).
    """
    typed = (
        get_entry_value(hub_entry, CONF_BASE_CONSUMPTION, DEFAULT_BASE_CONSUMPTION) or 0
    )
    entity = get_entry_value(hub_entry, CONF_BASE_CONSUMPTION_ENTITY_ID, None)
    if not entity:
        return typed
    live = units.read_number(hass, entity, units.DOMAIN_WATTS)
    if live is None:
        live = hub_runtime.get("_base_consumption_hold")
    else:
        hub_runtime["_base_consumption_hold"] = live
    return typed if live is None else max(live, 0.0)


def _read_fleet_member(hass, entry, hub_runtime, ema_inputs, voltage):
    """Read one inverter entry into a FleetMember."""
    # Per-phase output entities (optional). Each configured phase is read
    # independently - a B/C-only configuration is valid, and one phase being
    # momentarily unavailable must not discard the others. Unavailable phases
    # carry the _UNAVAILABLE sentinel, which the EMA smoothing below resolves
    # to the last known value.
    output_entities = [
        get_entry_value(entry, conf, None)
        for conf in (
            CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID,
            CONF_INVERTER_OUTPUT_PHASE_B_ENTITY_ID,
            CONF_INVERTER_OUTPUT_PHASE_C_ENTITY_ID,
        )
    ]
    output_pv = (
        PhaseValues(*(_read_signed_amps(hass, e, voltage) for e in output_entities))
        if any(output_entities)
        else None
    )
    output_prefix = f"inv_{entry.entry_id}_"
    output_raw = (
        None
        if output_pv is None
        else PhaseValues(*(_coerce(v, None) for v in (output_pv.a, output_pv.b, output_pv.c)))
    )
    output_pv = _smooth_member_output(output_pv, hub_runtime, ema_inputs, output_prefix)

    # Input entities (optional, the grid side): read exactly like the outputs,
    # under their own EMA keys.
    input_entities = [
        get_entry_value(entry, conf, None)
        for conf in (
            CONF_INVERTER_INPUT_PHASE_A_ENTITY_ID,
            CONF_INVERTER_INPUT_PHASE_B_ENTITY_ID,
            CONF_INVERTER_INPUT_PHASE_C_ENTITY_ID,
        )
    ]
    input_pv = (
        PhaseValues(*(_read_signed_amps(hass, e, voltage) for e in input_entities))
        if any(input_entities)
        else None
    )
    input_raw = (
        None
        if input_pv is None
        else PhaseValues(*(_coerce(v, None) for v in (input_pv.a, input_pv.b, input_pv.c)))
    )
    input_pv = _smooth_member_output(
        input_pv, hub_runtime, ema_inputs, f"inv_in_{entry.entry_id}_"
    )

    # Solar production sensor: this inverter's own PV output.
    solar_entity = get_entry_value(entry, CONF_SOLAR_PRODUCTION_ENTITY_ID, None)
    solar_key = f"solar_{entry.entry_id}"
    solar_measured = None
    solar_assumed = False
    if solar_entity:
        raw_solar = _read_entity(hass, solar_entity, 0, unit="W")  # kW→W if needed
        # A dead solar sensor must not keep feeding its last reading forever
        # (e.g. 8 kW held into the night) - fall back to 0 W after timeout.
        guarded_solar = _stale_guard(
            hub_runtime, ema_inputs, solar_key, raw_solar, 0.0
        )
        # The guard swapped its own 0 W fallback in, which it does only after
        # INPUT_STALE_TIMEOUT of continuous unavailability: from here on the
        # figure is a safety substitute, not a measurement. Detected by the
        # substitution itself rather than by re-testing the timer, so there is
        # only ever one place that knows the rule.
        solar_assumed = raw_solar is _UNAVAILABLE and guarded_solar is not _UNAVAILABLE
        solar_measured = _smooth(ema_inputs, solar_key, guarded_solar)
        # _smooth returns None when the entity is unavailable and there is no
        # EMA history yet (a fresh start at night) - 0 W, not None, since the
        # household maths downstream cannot take None. Flagged for the same
        # reason as above: nothing measured this, so it must not be PUBLISHED
        # as a solar reading (see fleet.FleetMember.solar_assumed).
        if solar_measured is None:
            solar_measured = 0.0
            solar_assumed = True

    soc_entity = get_entry_value(entry, CONF_BATTERY_SOC_ENTITY_ID, None)
    power_entity = get_entry_value(entry, CONF_BATTERY_POWER_ENTITY_ID, None)
    battery_soc = units.read_number(hass, soc_entity)
    power_key = f"battery_power_{entry.entry_id}"
    raw_power = (
        _read_entity(hass, power_entity, None, unit="W") if power_entity else None
    )
    if power_entity:
        # A dead battery power sensor falls back to None after timeout,
        # dropping the battery-power-derived terms instead of coasting.
        raw_power = _stale_guard(hub_runtime, ema_inputs, power_key, raw_power, None)
    battery_power = (
        _smooth(ema_inputs, power_key, raw_power) if power_entity else None
    )
    # The charge controller's view of the same reading: the mirror of its
    # export view - fast when charging falls, slow when it rises - under its
    # own EMA key, so the symmetric value above is untouched for every other
    # consumer (see _smooth_directional for why the pair must be matched).
    battery_power_ctrl = (
        _smooth_directional(ema_inputs, f"{power_key}_ctrl", raw_power, fast_away=False)
        if power_entity
        else None
    )

    # This member's battery DESTINATION - the live value of the same "normal SOC
    # ceiling source" entity the SOC write-control idles its slots at. The
    # clipping reserve is carved out below it rather than below 100 %
    # (fleet.soc_target_weighted → calculations.battery_max_soc).
    #
    # HELD while unreadable, not stale-guarded: this is a SETPOINT, not a
    # measurement. "The user asked for 95 %" stays true through a brief
    # unavailability, where a held power reading would be a phantom kilowatt -
    # and letting it snap back to 100 % would instead raise the published
    # ceiling, which the ratchet would then resist lowering again for the rest
    # of the day. None only while no entity is configured, or one is and has
    # never yet been readable in this hub's lifetime; both anchor at 100 %,
    # exactly as every site did before this existed. (The write-control's own
    # fan-out defers all writes while the entity is unreadable, so nothing is
    # written from a held value either way.)
    #
    # Read regardless of the SOC-limit SEMANTICS flag: that flag says what a
    # WRITE to the slot registers means, never where the pack should go. On a
    # floor inverter whose slot value doubles as the owner's charge target (a
    # Deye slot at 90 doing both jobs), pointing this source at the slot is
    # exactly right - the reserve is carved below 90 and the 90–100 % band
    # stays the export-holding buffer the standing ceiling's feedback fills
    # (``recommended_charge_limit``). A floor whose value is NOT the target
    # (a cheap-tariff 20 %) simply leaves this source unset and anchors at
    # 100 % - that knob already existed, so the flag must not duplicate it.
    #
    # A dedicated charge-target entity (JUG-21) takes precedence as the destination, so
    # the ceiling source above keeps only its write-side job and the slots can be dropped
    # (a cheap-tariff 20 %) without taking the destination with them.
    soc_target_entity = get_entry_value(
        entry, CONF_BATTERY_CHARGE_TARGET_ENTITY_ID, None
    ) or get_entry_value(entry, CONF_SOC_LIMIT_NORMAL_ENTITY_ID, None)
    soc_target = None
    if soc_target_entity:
        held = hub_runtime.setdefault("_soc_target_hold", {})
        soc_target = units.read_number(hass, soc_target_entity)
        if soc_target is None:
            soc_target = held.get(entry.entry_id)
        else:
            held[entry.entry_id] = soc_target

    # A member with no battery entity has no battery, whatever its options
    # carry: the inverter form saves *Battery max charge power* at its default
    # even on a PV-only entry, and letting that number through gave the
    # phantom pack a share of everything summed over the fleet - 53 % of the
    # charge-limit advice (4500 W Deye against a 5000 W default, measured live
    # 2026-09-03: the register sat at 5 A while the inverter curtailed 500 W),
    # 5 kW of Excess allowance the site never had, and the same again on the
    # discharge side. None is what every consumer already reads as "no
    # battery here".
    #
    # The rule is ALL SIX battery fields, not only the ones a bug has been
    # traced to, so that reading this constructor settles whether a phantom
    # pack can reach the fleet - no walk over every consumer to see which ones
    # happen to re-test. ``capacity_kwh`` is the one that could still bite:
    # ``capacity_total`` sums it ungated and it is the divisor in the forecast
    # reserve, where an inflated Σ reserves too FEW SOC percent for the same
    # kWh, so the site under-reserves and clips while the reserve still looks
    # like it is working. It is inert today only because
    # DEFAULT_BATTERY_CAPACITY_KWH is 0 - the power fields default to 5000,
    # which is exactly why they bit first - and prefilling a plausible pack
    # size would bring it straight back. ``soc_full`` and ``soc_target`` are
    # provably unreachable (their consumers need a SOC reading, or filter on
    # has_battery themselves) and are gated for the uniformity, not a fix.
    has_battery = bool(soc_entity or power_entity)

    return fleet.FleetMember(
        entry_id=entry.entry_id,
        name=get_entry_value(entry, CONF_NAME, entry.title),
        max_power=_inverter_capacity(hass, entry, hub_runtime),
        max_power_per_phase=get_entry_value(
            entry, CONF_INVERTER_MAX_POWER_PER_PHASE, None
        ),
        supports_asymmetric=get_entry_value(
            entry, CONF_INVERTER_SUPPORTS_ASYMMETRIC, False
        ),
        output=output_pv,
        output_raw=output_raw,
        input=input_pv,
        input_raw=input_raw,
        grid_input=bool(get_entry_value(entry, CONF_INVERTER_INPUT_IS_GRID, False)),
        has_solar_entity=bool(solar_entity),
        solar_measured=solar_measured,
        solar_assumed=solar_assumed,
        forecast_device_ids=tuple(
            get_entry_value(entry, CONF_SOLAR_FORECAST_DEVICE_IDS, None) or ()
        ),
        has_battery=has_battery,
        has_battery_power_entity=bool(power_entity),
        battery_soc=_f(battery_soc),
        battery_power=_f(battery_power),
        battery_power_ctrl=_f(battery_power_ctrl),
        charge_cap=(
            get_entry_value(entry, CONF_BATTERY_MAX_CHARGE_POWER, None)
            if has_battery
            else None
        ),
        enforced_charge_limit=(
            _read_enforced_charge_limit(hass, entry) if has_battery else None
        ),
        discharge_cap=(
            get_entry_value(entry, CONF_BATTERY_MAX_DISCHARGE_POWER, None)
            if has_battery
            else None
        ),
        # The hub's slider (number.py); the inverter's own setting before it.
        soc_full=(
            hub_runtime.get("battery_soc_full")
            or get_entry_value(entry, CONF_BATTERY_SOC_FULL, DEFAULT_BATTERY_SOC_FULL)
            if has_battery
            else None
        ),
        soc_target=soc_target if has_battery else None,
        capacity_kwh=_read_capacity(hass, entry, hub_runtime) if has_battery else None,
    )


def _read_capacity(hass, entry, hub_runtime):
    """kWh the SOC percentage spans: the capacity sensor's reading (Wh or kWh -
    an installed-Ah x state-of-health helper follows the pack's ageing), held
    at its last good value while it is unreadable, and the entry's kWh figure
    until it has read once."""
    entity = get_entry_value(entry, CONF_BATTERY_CAPACITY_ENTITY_ID, None)
    fixed = get_entry_value(entry, CONF_BATTERY_CAPACITY_KWH, DEFAULT_BATTERY_CAPACITY_KWH)
    if not entity:
        return fixed
    held = hub_runtime.setdefault("_capacity_hold", {})
    kwh = units.read_number(hass, entity, units.DOMAIN_KWH)
    if kwh is not None and kwh > 0:
        held[entry.entry_id] = kwh
    return held.get(entry.entry_id, fixed)


def _read_horizon(hass, entity_id):
    """A timestamp sensor's state as an aware datetime; ``_UNAVAILABLE`` when
    it is configured but unreadable (same sentinel as ``_read_entity``)."""
    state = hass.states.get(entity_id)
    if units.is_unavailable(state):
        return _UNAVAILABLE
    when = dt_util.parse_datetime(str(state.state))
    if when is None:
        return _UNAVAILABLE
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _read_pacing(hass, hub_entry, hub_runtime, now: datetime | None = None):
    """``(energy_kwh, hours_left)`` the hub's pacing entities give, or None.

    None - nobody is paced, behaviour is exactly as without the feature - when
    either entity is not configured, or one has been unreadable past
    INPUT_STALE_TIMEOUT. A shorter dropout holds the last good reading, like
    every other input (``_stale_guard``). ``hours_left`` is the time to the
    horizon, 0 once it has passed; pacing.pace_cap_current floors it.
    """
    energy_entity = get_entry_value(hub_entry, CONF_PACING_ENERGY_ENTITY_ID, None)
    horizon_entity = get_entry_value(hub_entry, CONF_PACING_HORIZON_ENTITY_ID, None)
    if not energy_entity or not horizon_entity:
        return None
    held = hub_runtime.setdefault("_pacing_hold", {})

    def read(key, raw):
        value = _stale_guard(hub_runtime, held, key, raw, None)
        if value is _UNAVAILABLE:  # a dropout inside the stale timeout: hold
            return held.get(key)
        if value is None:  # past it: the guard has cleared the hold
            held.pop(key, None)
        else:
            held[key] = value
        return value

    energy = read(
        "pacing_energy",
        _read_entity(hass, energy_entity, default=None, unit=units.DOMAIN_KWH),
    )
    horizon = read("pacing_horizon", _read_horizon(hass, horizon_entity))
    if energy is None or horizon is None:
        return None
    now = now or dt_util.utcnow()
    return energy, max((horizon - now).total_seconds() / 3600.0, 0.0)


def _no_full_in_sight(state) -> bool:
    """A next-full-charge sensor that is up but has no time: Load Insights' Next
    full charge reads unknown when its forecast never reaches a full pack
    (2026-11-10; it was unavailable, and the hub status took that for a dropout)."""
    return units.is_unknown(state)


def _read_full_hours(hass, hub_entry, hub_runtime, pacing, now: datetime | None = None):
    """Hours until the battery is next full by the forecast, 0 once that time has
    passed - what the early-start rule counts back from
    (calculations/forecast_excess.py ``starts_early``).

    The ``next full charge`` entity's timestamp; the pacing horizon's hours stand
    in while it is not configured (``pacing`` is ``_read_pacing``'s pair). None -
    the early start is off - when it reads unknown (the forecast never gets the
    pack full, _no_full_in_sight), or when it is configured but unreadable past
    INPUT_STALE_TIMEOUT, like the pacing entities.
    """
    entity = get_entry_value(hub_entry, CONF_FORECAST_EXCESS_FULL_ENTITY_ID, None)
    if not entity:
        return pacing[1] if pacing is not None else None
    held = hub_runtime.setdefault("_full_hold", {})
    if _no_full_in_sight(hass.states.get(entity)):
        # the forecast never gets the pack full: no early start, and nothing to hold
        held.pop("full", None)
        hub_runtime.setdefault("_input_stale_since", {}).pop("full", None)
        return None
    value = _stale_guard(hub_runtime, held, "full", _read_horizon(hass, entity), None)
    if value is _UNAVAILABLE:  # a dropout inside the stale timeout: hold
        value = held.get("full")
    elif value is None:  # past it: the guard has cleared the hold
        held.pop("full", None)
    else:
        held["full"] = value
    if value is None:
        return None
    return max((value - (now or dt_util.utcnow())).total_seconds() / 3600.0, 0.0)


def _read_fleet_members(hass, hub_entry, hub_runtime, ema_inputs, voltage):
    """All of the hub's inverters - its inverter entries. Inverter fields
    an old hub still carries are moved onto one by the import at hub setup
    (``_setup_hub_entry``), before the engine first reads anything."""
    return [
        _read_fleet_member(hass, entry, hub_runtime, ema_inputs, voltage)
        for entry in get_inverters_for_hub(hass, hub_entry.entry_id)
    ]
