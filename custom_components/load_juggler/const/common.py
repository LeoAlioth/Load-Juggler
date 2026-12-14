"""Shared constants - used across the hub and every device type.

This is the leaf module of the ``const`` package: it imports nothing from its
siblings, so the per-device modules (evse / plug / hot_water_tank) can safely
import the shared ``OPERATING_MODE_*`` keys, ``BEHAVIOR_*`` constants and the
``OperatingMode`` dataclass from here.
"""

import math
from dataclasses import dataclass

DOMAIN = "load_juggler"
# The domains this integration replaced in 3.0.0; their config entries are imported at startup.
LEGACY_JUGGLER_DOMAIN = "dynamic_ocpp_evse"
LEGACY_INSIGHTS_DOMAIN = "load_insights"

# Entry types for the hub/load architecture
ENTRY_TYPE = "entry_type"
ENTRY_TYPE_HUB = "hub"
ENTRY_TYPE_LOAD = "load"
ENTRY_TYPE_GROUP = "group"
# An inverter (a power SOURCE, optionally carrying its own battery), linked to
# a hub via CONF_HUB_ENTRY_ID like loads and groups. Inverter entries reuse
# the hub-level CONF_INVERTER_* / CONF_BATTERY_* key names (const/hub.py) in
# their own options, so the one-time auto-import of an old hub's fields is a
# verbatim key copy.
ENTRY_TYPE_INVERTER = "inverter"
# The two Insights parts (3.0.0): at most one of each per Home Assistant, each under a hub.
ENTRY_TYPE_DETECTION = "detection"
ENTRY_TYPE_FORECASTS = "forecasts"

# configuration keys - common
CONF_NAME = "name"
CONF_ENTITY_ID = "entity_id"

# Device type (load-level) - EVSE (OCPP), smart plug, hot water tank,
# portable power station, group
CONF_DEVICE_TYPE = "device_type"
DEVICE_TYPE_EVSE = "evse"
DEVICE_TYPE_PLUG = "plug"
DEVICE_TYPE_HOT_WATER_TANK = "hot_water_tank"
DEVICE_TYPE_ROOM_THERMOSTAT = "room_thermostat"


def behaviour_type(device_type):
    """The type whose machinery a device runs on: a room thermostat is a thermostat-driven
    binary heating load exactly like a hot water tank, so the engine, entities and flows
    treat it as one. Only the labels, the setpoint defaults and what Load Insights learns
    from it (kWh per degree of a room, not of water) differ."""
    return DEVICE_TYPE_HOT_WATER_TANK if device_type == DEVICE_TYPE_ROOM_THERMOSTAT else device_type
DEVICE_TYPE_POWER_STATION = "power_station"
DEVICE_TYPE_SG_READY = "sg_ready"
DEVICE_TYPE_VARIABLE_LOAD = "variable_load"  # a setpoint entity, amps or watts (JUG-30)
DEVICE_TYPE_GROUP = "group"
DEVICE_TYPE_INVERTER = "inverter"

# Load-specific configuration keys shared by every device type
CONF_HUB_ENTRY_ID = "hub_entry_id"
# The OCPP charge-point identifier - EVSE-only, hence the name.
CONF_CHARGER_ID = "charger_id"
CONF_LOAD_PRIORITY = "load_priority"
CONF_PRIORITY_ORDER = "priority_order"  # Transient form key: ordered list of device entry_ids (hub options)
CONF_CONNECTED_TO_PHASE = "connected_to_phase"  # Which phase(s) the device is wired to
CONF_UPDATE_FREQUENCY = "update_frequency"

# sensor attributes
CONF_PHASES = "phases"
CONF_TOTAL_ALLOCATED_CURRENT = "total_allocated_current"

# Shared default values
DEFAULT_PHASE_VOLTAGE = 230
DEFAULT_UPDATE_FREQUENCY = 15
DEFAULT_LOAD_PRIORITY = 1

# Current ramp rates (A per second) - limits how fast the commanded current changes
RAMP_UP_RATE = 0.1       # Max 0.1 A/s ramp up
RAMP_DOWN_RATE = 0.2     # Max 0.2 A/s ramp down
# Fraction of the REMAINING error a modulating load may close each second, on
# top of the fixed floors above. The floors alone are a constant slew, and a
# constant slew cannot track a moving surplus: measured on the rig
# (2026-09-08), a permit chasing a 0 -> 2 400 W swing needed 104 s at 0.1 A/s
# while the surplus turned over in 75 s, so the limiter was saturated the whole
# time and the load absorbed 719 W less than was available, on average.
#
# Closing a FRACTION instead is fast when far from target and gentle near it -
# the adaptive behaviour a constant rate cannot give - and because the step
# always shrinks as the error shrinks it cannot overshoot. Cascaded with the
# EMA above it stays overdamped, so this buys tracking without reintroducing
# the ring the floors were there to damp.
# 0.15/s measured best on the rig's moving-surplus test: mean tracking error
# fell 719 -> 596 W against the old constant slew, with register writes
# unchanged (3.2 -> 3.6 per minute). Raising it to 0.4/s made the error WORSE
# (668 W), which is the useful result - past ~0.15/s this stage stops being the
# bottleneck and the measurement chain upstream (the CT lag plus the engine's
# own grid EMA) dominates. Tuning this number further buys nothing; closing the
# remaining gap would need feed-forward from the solar reading rather than a
# faster follower.
#
# Expressed as a TIME CONSTANT rather than that per-second fraction, for the
# reason the two EMAs were converted before it: a fraction multiplied by the
# refresh interval is a per-CYCLE quantity wearing per-second clothes, and it
# made the refresh rate a control-loop tuning knob. It hid behind the 0.9 cap -
# past a ~6 s interval every site closed 90% of its error per cycle, so a 10 s
# site ramped with tau ~4.3 s where a 1 s site used tau ~6.2 s, and the 10 s
# site tracked BETTER for a reason nothing in the UI explained (rig, 2026-09-08:
# 717 W against 832 W).
#
# 5.6 s is the same number as EMA_TAU_S, and deliberately a SEPARATE constant:
# it is derived independently - the old 0.15/s over the 2 s default closes 0.30
# of the error, and tau = -2 / ln(1 - 0.30) = 5.6 s, which also keeps
# default-configured sites bit-identical - and the ramp and the input filter
# are different design decisions that should be retunable apart. The measured
# optimum was tau ~6.2 s (0.15/s at 1 s), well inside the rig's resolution.
RAMP_TAU_S = 5.6
# The PERMIT filter's own time constant. `apply_smoothing`'s EMA is the second
# exponential lag on the same signal: its input is the engine's answer, which
# was already computed from readings smoothed at EMA_TAU_S. The first guess was
# that it should be SHORTER than the input filter - a second 5.6 s buys no
# further noise rejection and costs another 5.6 s of phase - and the rig says
# the opposite (below): what it is for is damping the loop, not the noise.
#
# Measured on the rig (2026-09-08), and this is the failure a matched 5.6 s
# caused rather than a preference: the ramp's proportional term never engaged
# at all. It closes `|delta| * approach` where delta is the distance to the
# SMOOTHED target, and the matched filter held that within 140 W of where the
# ramp already stood, so `max(floor, proportional)` chose the floor every
# cycle. The permit rose in near-constant 115 W steps (0.1 A/s, exactly
# RAMP_UP_RATE) while the real error was 600 W, and the adaptive rate that was
# added to fix constant-slew tracking was doing nothing.
#
# The same lag holds the permit UP after a surplus falls: export dipped to
# 9 147 W against an 11 000 W limit while the station drew 2 392 W against a
# 1 527 W ideal.
#
# The real fault was in the rate limiter, not here: it took its proportional
# step from the distance to the SMOOTHED target, which this filter holds inside
# the fixed floor, so the adaptive step was frequently not the binding one.
# With the limiter reading the raw error instead, the loop moves faster and
# then needs MORE damping here, not less.
#
# 7 s is the shortest value clear of the ring, measured on the rig
# (dev/ha-test, 2026-09-24: 1 s site refresh, the station's register written
# every 5 s, CTs 5-10 s behind, curtailment on). Each value was run cold from a
# Home Assistant restart, changing nothing else: solar held flat at 14.7 kW
# (register peak-to-peak per 30 s window, mean of the second half, per run), a
# step from 800 to 2 000 W of surplus (overshoot above where it settled), and
# moving_surplus.py (14.7 kW +/- 1.1 kW over 2 x 150 s, mean of 3-6 runs):
#
#     tau   flat ring       step overshoot   tracking error   curtailed
#     1.0   300 W           -                434 W            105 W
#     1.5   225 W           -                422 W            121 W
#     2.0   150, 250 W      312 W, rings on  441 W            128 W
#     3.0   0, 200 W        276 W, rings on  482 W            128 W
#     4.0   0, 0 W          100 W            530 W            134 W
#     5.0   0, 75 W         263 W, rings on  509 W            134 W
#     7.0   0, 0, 0 W       0 W              533 W            149 W
#    10.0   0 W             -                655 W            189 W
#
# Up to 2 s every run rang, indefinitely, on a dead-flat input - and tracked
# better on the averages BECAUSE it rang, since mean-|error| rewards a ring
# centred on the right answer over an honest lag. 3 and 5 s ring in some runs
# and not in others, and 4 s, clean in its two, sits between them: a loop at
# the edge of its margin. 7 s never rang, and what 4-5 s would buy for that
# risk is small: tracking no better (530 and 509 against 533 W, run-to-run
# standard deviation 14-34 W), 15 W less curtailed, and no faster rise (44-48 s
# against 47 s to 90% of the step). 10 s costs 120 W of tracking and 40 W of
# curtailment. 6 s was not run: half of the 15 W is below what three to six
# runs resolve. Register writes were 7-8 per minute at every value.
#
# The FIRST choice of 7 s (2026-09-08) was right for a reason that was not. It
# stood on a sweep of dev/tests/dynamics.py that subtracted the managed draw
# RAW while production smoothed it, so the ~1 kW ring that sweep showed up to
# 4 s came from the harness, not the loop (79dc691 reproduces it byte for byte
# from the raw draw), and on rig runs made while production advanced that
# smoothing twice a cycle (until 4cbbdd1). Closed through the production cycle,
# the harness rings only at 1 s and tracks best at 1.5 s; the rig rings at
# 1.5 s. The ring comes from what the harness did not then model: the rig's
# station has no AC output sensor, so it is booked at its COMMANDED speed
# (load_builders' fallback) while the CTs see the real draw 5-10 s later; its
# register moves every 5 s, not every cycle; and the rig's instruments tick
# every 5 s. Since ad9f5d9 the harness models all three through production's
# own code and rings as the rig does (mean of the five tick phases: 290 W at
# 1 s, 190 W at 2 s, 0 at 7 s - dev/tests/test_dynamics_harness.py). A station
# read through both AC sensors lacks the first, but a charger whose readout is
# judged stuck is also controlled on its command, so the value has to hold for
# that loop. At the production default 2 s refresh the faithful harness rings
# 305/240/150/70/60/20 W at 1/1.5/2/3/4/5 s and not at all at 7 or 10 s, so
# 7 s holds there too; at the default 15 s command interval nothing rings at
# any value (2026-09-24).
#
# It is deliberately no longer equal to EMA_TAU_S. The two are cascaded on one
# signal, so they are not the same design decision: the input filter answers
# how noisy the readings are, this one answers how much phase the loop can
# afford. Their sharing a value was a coincidence of derivation, not a
# constraint - and holding them equal is what made the first attempt look like
# a choice between filtering and tracking.
PERMIT_TAU_S = 7.0
# There is deliberately NO cap on the approach fraction. There was one
# (RAMP_APPROACH_MAX = 0.9, "never close more than this much of the error in
# one cycle"), which read as a safety rail and was not one: the step it bounds
# is PROPORTIONAL to the error with no integral term, so closing the whole
# error lands exactly on target and cannot overshoot. Arithmetically it only
# bound above ~12.9 s, the cadence where ema_alpha_for(dt, RAMP_TAU_S) first
# exceeds 0.9, so at every cadence anyone had measured it was dead code. Run
# at the cadences where it DID bind (15 / 30 / 60 s, dev/tests/dynamics.py)
# removing it left tracking, curtailment, ring and writes identical at 15 and
# 60 s and improved mean tracking error by 3.8 W at 30 s. What actually bounds
# a step is RAMP_UP_RATE / RAMP_DOWN_RATE below, which are in amps per second
# and so mean the same thing at any cadence.

# EMA smoothing - exponential moving average on engine output before rate
# limiting.
#
# The EMA's time constant, in SECONDS. It replaced ``EMA_ALPHA = 0.3``, a
# weight per CALL, which made the filter's speed a hidden function of how often
# the site refreshes: tau = interval / alpha. At the 2 s default that is ~6.7 s,
# but a site polled every 60 s to be kind to its inverter's Modbus silently
# gets tau ~200 s - longer than a cloud takes to pass, so every control loop
# on it is detuned by a setting that says nothing about filtering.
#
# Measured on the rig (2026-09-08) by changing NOTHING but the refresh: mean
# tracking error on a moving surplus went 596 W at 1 s to 1 164 W at 10 s.
#
# Chosen so that at DEFAULT_SITE_UPDATE_FREQUENCY (2 s) the effective weight is
# exactly the 0.3 it replaced, leaving default-configured sites bit-identical:
#     tau = -2 / ln(1 - 0.3) = 5.6 s
# A first-order low-pass has a single REAL pole, so moving its time constant
# can never make that pole complex - no value of tau can introduce oscillation.
# That is what makes this safe to speed up, unlike an integral term.
EMA_TAU_S = 5.6


def ema_alpha_for(dt: float, tau: float = EMA_TAU_S) -> float:
    """The weight that gives ``tau`` seconds of smoothing at a ``dt`` s cadence.

    ``1 - exp(-dt/tau)`` is the exact discrete equivalent of a continuous
    first-order lag, so the filter's behaviour in SECONDS is the same however
    often it is sampled. Clamped to (0, 1]: a dt of 0 or less would divide by
    nothing, and a very slow cadence tends to 1 (no smoothing left to do,
    which is correct - there is nothing between the samples to smooth).

    It lives here, beside the time constant it converts, because BOTH tiers
    need it and they are not allowed to share code any other way: the readers
    filter the site's inputs and ``control/smoothing`` filters the permit that
    comes back out, but the actuation layer may import only const/helpers/units
    (AGENTS.md), never engine. A second copy of the formula would let the pair
    drift apart with nothing to notice.
    """
    # The site interval cannot be set below 1 s - config_flow/schemas.py caps
    # the field at 1..60 - so a smaller value never came from the UI. It can
    # only be a hand-edited entry, a migration, or a test. Clamp to that floor
    # rather than substituting a weight: 1 s is a real cadence with a real
    # answer (alpha 0.164 at EMA_TAU_S), where the historic per-cycle weight
    # describes a different filter speed altogether and would quietly apply it
    # to a site whose stored interval happened to be unreadable.
    dt = max(1.0, float(dt or 0.0))
    return min(1.0, max(1e-3, 1.0 - math.exp(-dt / float(tau))))


# The battery charge controller reads export and battery power through its OWN
# smoothers, which are DIRECTIONAL (engine/readers._smooth_directional): a move
# toward a limit - deeper export, heavier import, or the mirror for battery
# power - takes THIS time constant; a move back toward zero keeps EMA_TAU_S.
#
# In SECONDS, for the same reason EMA_TAU_S is. It was CTRL_FAST_ALPHA = 0.8, a
# weight per call, carried to other cadences as a RATIO against the slow weight
# (``alpha * (0.8 / 0.3)``, capped at 1), which is not a filter speed and does
# not hold one. Against what a real 1.24 s lag gives:
#     1 s   0.436 against 0.553   too SLOW
#     2 s   0.801 against 0.800   the anchor, and the only cadence they agree
#     3 s   1.000 against 0.911   pinned - no smoothing at all
#     4 s   1.000 against 0.960
# From a 3 s cadence up the ratio is stuck at 1.0, so the fast half of the pair
# passes its input straight through while the slow half still filters - which
# is exactly the two-readings-to-converge behaviour the 0.8 was calibrated to
# get, removed on every site slower than the default.
#
# 1.2427 s is the tau whose weight at the 2 s default is exactly 0.8, so
# default-configured sites are bit-identical through the change - the same
# anchoring EMA_TAU_S got. The 0.8 it reproduces was calibrated on the rig: two
# readings to converge, not one. 1.0 passed every lensing spike straight into
# the register and fed the register↔Excess-allowance loop (21 verdict flips on
# the lensing+EVSE rig against 1), and a single reading is also how a motor's
# start-up inrush looks. 0.6 gave back a third of the curtailment win. 0.8 kept
# the verdict at 1 flip and halved curtailment - dev/tests/test_charge_control_loop.py.
CTRL_FAST_TAU_S = 1.2427
DEAD_BAND = 0.3          # Ignore changes smaller than this (Schmitt trigger, amps)
GRID_STALE_TIMEOUT = 60  # Seconds of grid CT unavailability before falling to min_current
INPUT_STALE_TIMEOUT = 60  # Seconds of solar/battery/inverter sensor unavailability before falling back to a safe value
SUSPENDED_EV_IDLE_TIMEOUT = 60  # Seconds of SuspendedEV + near-zero draw before treating as inactive
# Seconds a charger whose status went unavailable while Charging is still booked at its
# maximum on every leg: off OCPP (a reboot) it charges at its own default (JUG-45)
EVSE_OFFLINE_HOLD_S = 120

# Household hold - per-phase household is derived from the inverter output minus
# the managed draws. The draw side (OCPP, sub-second) rises the moment a car
# ramps, while the inverter output side lags 10-30 s (Modbus polling + input
# EMA), so the subtraction transiently clamps household to 0 and the engine
# would hand the real household's power out as phantom headroom. An asymmetric
# wall-clock hold bridges that window: household rises instantly, but can only
# fall to HOUSEHOLD_HOLD_RESIDUAL of the held value over
# HOUSEHOLD_HOLD_BRIDGE_SECONDS. Per-cycle factor:
#     decay = HOUSEHOLD_HOLD_RESIDUAL ** (cycle_seconds / HOUSEHOLD_HOLD_BRIDGE_SECONDS)
# (The reverse direction - an overstated household - is the safe direction and
# needs no hold, hence the asymmetry.)
HOUSEHOLD_HOLD_BRIDGE_SECONDS = 15.0  # Wall-clock length of the bridge window
HOUSEHOLD_HOLD_RESIDUAL = 0.1         # Fraction of the held value left after the window

# Off-grid sun probe (engine/hub_calculation._apply_sun_probe): each failed try
# in a row doubles the pause before the next, from the load's own restart
# dwell + one command interval (3 min 15 s at the defaults), up to this cap; a
# try the production follows resets it. A JUDGEMENT, not a measurement: the
# longest wait between tries a person still reads as "it is trying" rather
# than "it gave up" - and so the longest a sun that comes back can go unfound.
# On a marginal 12 h day it leaves 26 tries where the fixed pause made 179
# (dev/tests/test_offgrid_sun_probe.py). Not tied to the daylight left or the
# forecast: neither says when a cloud clears or the house frees the sun, which
# is all the next try is for.
SUN_PROBE_MAX_PAUSE_S = 30 * 60
# The probe's per-load backoff, in the load's ``hass.data[DOMAIN]["loads"]``
# bucket: ``{"failed_tries", "pause_s", "next_try_at" (UTC)}``, absent until a
# try fails and again once one succeeds. Shown on the load's status
# (entities/sun_probe.py).
LOAD_RT_SUN_PROBE = "sun_probe"

# EVSE draw-settle detection - the measured draw is trusted as the EVSE's real
# footprint (freeing the unused gap to lower-priority loads) only once it has
# held steady for SETTLE_DRAW_SECONDS within SETTLE_DRAW_TOLERANCE.
# A car still ramping toward its permit keeps changing and stays "unsettled".
SETTLE_DRAW_TOLERANCE = 0.5   # Amps - draw change below this counts as steady
# How long the draw must hold steady, in SECONDS. It was 3 consecutive CYCLES,
# which is the same defect the filters had: a cycle count is a duration only
# once you know the refresh rate, so it meant 3 s on a 1 s site, 6 s at the 2 s
# default and 30 s at 10 s - and nothing said so. 15 s is a duration a car's
# ramp can be reasoned about against, whatever the site polls at.
SETTLE_DRAW_SECONDS = 15.0
# An EVSE only counts as settled-and-capped when its draw is also measurably
# below the permit we offered it last cycle - that is the under-drawing case
# the footprint model is meant to free. A car drawing essentially what we
# offered (util ≈ 1.0) is using all of it, so the permit, not the draw, is
# the correct pool footprint.
SETTLE_PERMIT_MARGIN = 1.0    # Amps - draw must be this far below last permit

# A charger leg counts as CARRYING current above this (A). It is what tells a
# 1-phase car on a 3-phase charger apart from a 3-phase one - a leg reading a
# few tenths of an amp is a meter's noise floor, not a car. Read by the
# published active-phase count and phase mask (engine/hub_result.py) and by
# the stuck-readout watch, which assumes the commanded limit only on the legs
# that were carrying current when the reading froze.
LEG_DRAWING_CURRENT = 1.0

# Runtime key (any load's bucket): when Load Juggler last changed the device's
# phase count (monotonic) - a charger's profile with another numberPhases, a
# Variable Load's phase entity. For PHASE_SWITCH_SETTLE_S after it the device's
# own 0 A dip while it switches is not a compliance failure
# (control/compliance.py) nor a manual change (control.manual_change).
RT_PHASE_SWITCH_AT = "_phase_switch_at"
PHASE_SWITCH_SETTLE_S = 120

# How far a W-encoded charging profile may legitimately let a leg's current
# sit above the amps it was computed from, as a fraction: the limit is sent as
# A x V x phases, and the charger converts it back with ITS voltage, not ours,
# so voltage and rounding variance put a genuine draw a little above the amps
# we meant. Used where a reported draw is judged against a limit - the clamp on
# a charger reporting its total as a per-phase figure (engine/readers.py) and
# the stuck-readout watch (engine/readout_watch.py).
WATTS_PROFILE_TOLERANCE = 0.10

# Auto-reset detection - triggers reset_ocpp_evse when charger ignores profiles.
# How long the charger must keep offering something other than what it was
# told, in SECONDS, before a profile reset is sent. It was 5 consecutive
# mismatched CHECKS, which is a duration only once you know the load's own
# update_frequency: 60 s at the 15 s default, 25 s on a 5 s load, 5 minutes at
# 60 s - and nothing said so. 60 s reproduces the default exactly: five checks
# at 15 s span 60 s from the first to the fifth, so the fifth check is the one
# that fires, as before. (Not 75 - that would be the SIXTH check.) The
# mismatch COUNT survives as the auto_reset_mismatch_count attribute, which is
# a useful diagnostic and public; it no longer decides anything.
# ...and never shorter than the charger's own readout gap (control/compliance.py):
# a go-eCharger V4 reporting every 15 minutes was judged stale and reset every
# 12.5 minutes, 44 reboots in ten days (2026-10-02).
AUTO_RESET_MISMATCH_SECONDS = 60.0
AUTO_RESET_COOLDOWN_SECONDS = 120    # seconds to wait after reset before checking again
ESCALATION_PROFILE_RESET_LIMIT = 3   # profile resets before escalating to hard reset
HARD_RESET_COOLDOWN_SECONDS = 300    # seconds to wait after hard reset (5 minutes)
# Connector states in which the car is not drawing, so there is nothing to
# comply with: a suspended car's charger reports its offered current rarely -
# Home's Elvi said 6-8 A all night against 16 A commanded, the car drawing
# nothing - and no reset changes that. Judged anyway, it was a profile reset
# every three minutes and a hard reset every fourteen, for nine nights
# (2026-09-29).
# A charger offering more than this off the commanded limit is not following it
# (A). Above the whole-amp rounding some chargers apply.
COMPLIANCE_TOLERANCE = 1.0
COMPLIANCE_IDLE_CONNECTOR_STATUSES = ("SuspendedEV", "SuspendedEVSE")
# A charger fetching or installing firmware is not reset: FirmwareStatus as
# the OCPP integration's "status firmware" sensor carries it...
FIRMWARE_BUSY_STATES = ("Downloading", "Downloaded", "Installing")
# ...but only a report this recent counts. The sensor keeps the last one
# for good, and the Elvi's has said Downloading since 21 Sep; restored on a
# restart, it holds the checks for this long after one.
FIRMWARE_BUSY_HOLD_SECONDS = 3600

# Operating mode configuration (per-load). The shared pieces are only the
# OperatingMode dataclass and the BEHAVIOR_* engine behaviors below. Each
# device type defines its own operating modes independently - see
# const/evse.py, const/plug.py, const/hot_water_tank.py, const/power_station.py.
CONF_OPERATING_MODE = "operating_mode"

# Transient marker set in a plug load entry's data by async_migrate_entry
# (2.2 → 2.3): the operating-mode select migrates its restored "Solar Only"
# state to "Solar Priority" once, then clears the marker.
MIGRATE_PLUG_SOLAR_ONLY_FLAG = "_migrate_plug_solar_only"

# Engine behaviors - how a load competes for power. The distribution engine
# switches on the behavior, never on the device type or the mode label; each
# OperatingMode names the one it competes with.
# Modulating behaviors (EVSE - varies the current).
BEHAVIOR_FULL_POWER = "full_power"          # draw at max from any source
BEHAVIOR_SOLAR_PRIORITY = "solar_priority"  # follow solar, grid-backed minimum
BEHAVIOR_SOLAR_ONLY = "solar_only"          # solar surplus only, no grid
BEHAVIOR_EXCESS = "excess"                  # only run on excess export
# Binary behaviors (smart plug - on/off, never grid; with a battery the SOC
# band gates it, without a battery it falls back to live solar surplus).
BEHAVIOR_BINARY_ABOVE_MIN = "binary_above_min"        # run while battery > minimum SOC

# Minimum time a binary load (smart plug / relay) stays OFF once the engine has
# shed it, before any permit may switch it back on. Minutes; 0 disables it.
#
# It only ever delays switching ON, never a shed, so it cannot hold a load on
# below a protective floor - which is what makes it safe to apply to every
# cause at once. What it bounds is CYCLE FREQUENCY: the appliance behind the
# relay, not the relay, is usually the fragile part. An EV whose outlet is cut
# mid-negotiation retries, and enough retries in a row lock its onboard charger
# out until it is unplugged (observed live 2026-08-29); compressors need a
# similar rest before restarting against head pressure.
CONF_BINARY_MIN_OFF_TIME = "binary_min_off_time"
DEFAULT_BINARY_MIN_OFF_TIME = 5  # minutes

# A manual override - the device operated outside Load Juggler - hands the
# load to the user for this long, then Load Juggler takes it back. Minutes,
# per load, entered as hours and minutes. Every override ends. The Dynamic
# Control switch is no override: off stays off (2026-10-14).
# 0 never hands the load over: a change Load Juggler did not ask for is
# written over at its next command (the owner, 2026-10-30 - reverses
# 2026-10-13's "never 0"; GitHub issue 21: a Variable Load's charger reset
# its own limit at unplug and read as a hand on the dial). 0 by default for a
# Variable Load, whose setpoint entity an integration or charger writes too;
# 120 for a plug, tank or station, where a person pressing the device's own
# button is the normal case. A load that never saved it follows its default.
CONF_MANUAL_OVERRIDE_TIMEOUT = "manual_override_timeout"
DEFAULT_MANUAL_OVERRIDE_TIMEOUT = 120
DEFAULT_MANUAL_OVERRIDE_TIMEOUT_VARIABLE_LOAD = 0


def manual_override_default(device_type) -> int:
    """The manual override timeout a load of ``device_type`` has until it is set (minutes)."""
    if device_type == DEVICE_TYPE_VARIABLE_LOAD:
        return DEFAULT_MANUAL_OVERRIDE_TIMEOUT_VARIABLE_LOAD
    return DEFAULT_MANUAL_OVERRIDE_TIMEOUT
# A device reporting a value Load Juggler asked for this recently is still
# answering that command, not being operated by hand: a slow (cloud) device's
# report of the previous command can land after the next one went out.
MANUAL_ECHO_S = 120

# Per-load pacing (GitHub issue 22, owner 2026-10-17): an Excess-mode load with
# this on is held to the planned energy spread over the time left - see
# calculations/pacing.py. Off by default, so nothing changes until it is ticked.
CONF_PACE_OVER_HORIZON = "pace_over_horizon"
# Early start (calculations/forecast_excess.py): a kWh sensor saying how much more
# this load can take today - Load Insights' "Room to absorb today". Optional;
# without it the load counts as able to take what is planned.
CONF_EARLY_ROOM_ENTITY_ID = "early_room_entity_id"
CONF_EARLY_RATE_ENTITY_ID = "early_rate_entity_id"   # kW (or W) sensor: what the load really pulls (Load Insights' "Absorption rate")
DEFAULT_PACE_OVER_HORIZON = False

# Per-load catch-up (owner 2026-10-17): a Solar Only / Solar Priority load may
# start below the target SOC when its own maximum power could not otherwise
# keep up with the planned energy - see calculations/catch_up.py. Off by default.
CONF_CATCH_UP_ENABLED = "catch_up_enabled"
DEFAULT_CATCH_UP_ENABLED = False

BEHAVIOR_BINARY_ABOVE_TARGET = "binary_above_target"  # run while battery > target SOC
BEHAVIOR_BINARY_EXCESS = "binary_excess"              # run while battery near-full or exporting

# The urgency tier the Excess modes compete at - the last one served. A load
# ranked above it has first call on the surplus, so the Excess verdict reads
# its draw as production already placed (calculations.excess_margin).
EXCESS_URGENCY_TIER = 4


@dataclass(frozen=True)
class OperatingMode:
    """One device-type operating mode.

    key       stored string value (select entity state + runtime dict)
    label     user-facing display name
    priority  distribution urgency tier, 1-4 (lower = served first)
    icon      mdi icon for the select entity
    behavior  the engine BEHAVIOR_* it competes with
    """

    key: str
    label: str
    priority: int
    icon: str
    behavior: str
