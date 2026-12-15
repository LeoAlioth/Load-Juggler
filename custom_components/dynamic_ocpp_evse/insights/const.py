"""Load Insights - constants."""

# The pure layer owns the words for what it measures, so they have one
# definition; the rest of the integration keeps importing from here.
from .core.grid import LAYOUT_PARALLEL, LAYOUT_SERIES  # noqa: F401  - one definition, re-exported

from ..const.common import DOMAIN  # noqa: E402  (dynamic_ocpp_evse, shared with Load Juggler)

CONF_NAME = "name"
DEFAULT_NAME = "Home"

# Explanatory inputs. The weather entity supplies the horizon's temperatures,
# the sensor the history's - the same quantity, so a response fitted on one
# can be applied to the other. Either alone is useless for a week-ahead
# forecast, which is why they are a pair.
CONF_WEATHER_ENTITY = "weather_entity"
CONF_OUTDOOR_TEMPERATURE_ENTITY = "outdoor_temperature_entity"
# Calendars are linked without saying what they mean; the fit decides.
CONF_CALENDAR_ENTITIES = "calendar_entities"
# Any other entity worth trying as an explanation - a tariff block, a price,
# irradiance, an occupancy sensor. Fitted like a calendar and kept only if it
# explains something.
CONF_INPUT_ENTITIES = "input_entities"
# A Wh/kWh sensor for the battery's usable capacity (installed Ah x state of
# health x nominal volts), taking over from the Energy dashboard's fixed figure
# while it reads, so the pack's ageing follows.
CONF_BATTERY_CAPACITY_ENTITY = "battery_capacity_entity"
# input -> what it is linked to: Energy dashboard devices, or LOAD_PREFIX + a
# named load. Every input counts for the site; a link adds a device (and every
# device it sits inside), whose next hours a number then nudges. Before
# 2026-09-28 each device kept its own under "device_state_sensors" - see
# insights.inputs.migrate_inputs.
CONF_INPUT_LINKS = "input_links"
# The old "Not in the house forecast" list, removed 2026-12-11 (the owner): every
# load is in the house forecast; the SOC planning leaves loads out per number
# (CONF_PLAN_EXCLUDE_MAX / _MIN). Read only by the migration (__init__._migrate_plan).
CONF_FORECAST_EXCLUDE = "forecast_exclude"

# SOC planning (the "SOC planning" options page; insights/planning.py).
# One horizon for the page, and one scale for each side shared by the three
# sensors; each sensor then has its own weights, per side: full weight for
# <side>_full_hours hours, then <side>_derate percent less per hour. The
# owner's values are the defaults (2026-10-17).
CONF_PLAN_DAYS = "plan_days"
CONF_PLAN_PRODUCTION_SCALE = "plan_production_scale"
CONF_PLAN_CONSUMPTION_SCALE = "plan_consumption_scale"
CONF_PLAN_FULL_SOC = "plan_full_soc"                  # the target counts down from here, in %
CONF_PLAN_FULL_SOC_ENTITY = "plan_full_soc_entity"    # a number entity that takes over from it
CONF_PLAN_MINIMUM_FLOOR = "plan_minimum_floor"
# The minimum SOC held to [0, 100 %, or the target when lower] (planning.capped_minimum);
# off by default: the raw value, as before (the owner, 2026-11-16, for Dom's 872 %)
CONF_PLAN_MINIMUM_CAP = "plan_minimum_cap"
# The target SOC held at least this many points above the minimum (planning.plan_all):
# the dip must be covered before room is left for the sun (the owner, 2026-12-06)
CONF_PLAN_TARGET_OFFSET = "plan_target_offset"
# The Top buffer (named so 2026-12-11; the key kept): extra room left for the sun below the
# Max SOC, in points of the pack (the owner, 2026-12-07:
# the slots of a grid-charging inverter follow the target, so the forecast's own error is covered)
CONF_PLAN_TARGET_MARGIN = "plan_target_margin"
# On: the target is held above the minimum SOC (off-grid: the pack alone carries the dip).
# Off (default): above the floor only (grid-tied: the grid carries the dip; the owner, 2026-12-07).
CONF_PLAN_HOLD_ABOVE_MINIMUM = "plan_hold_above_minimum"
CONF_PLAN_SPREAD = "plan_spread_evenly"               # devices planned with their energy spread evenly
# kW the site may export (the owner, 2026-12-11): only the surplus above it needs room in the pack.
# 0 = zero export / off-grid, today's figure.
CONF_PLAN_EXPORT_LIMIT = "plan_export_limit"
# Energy dashboard devices left out of the house forecast the Max SOC / the Min SOC is planned on
# (the owner, 2026-12-11): chargers out of the Max SOC by default (ticked once, remembered in
# CONF_PLAN_CHARGERS_SEEDED so an unticked one stays so), nothing out of the Min SOC.
CONF_PLAN_EXCLUDE_MAX = "plan_exclude_max"
# The inverter's floor in the battery SOC forecast (#7, the owner 2026-12-14): below the floor SOC the inverter
# only peak-shaves - the pack covers the import above the limit and nothing else. The floor entity may be this
# part's own Max SOC sensor (then it follows Max SOC hour by hour); the limit takes last week's value at the same
# hour. Grid charging (or a switch standing in for it) fills back toward the floor, at most the maximum power.
CONF_PLAN_SHAVE_FLOOR_ENTITY = "plan_shave_floor_entity"
CONF_PLAN_SHAVE_LIMIT_ENTITY = "plan_shave_limit_entity"
CONF_PLAN_GRID_CHARGE = "plan_grid_charge"
CONF_PLAN_GRID_CHARGE_ENTITY = "plan_grid_charge_entity"
CONF_PLAN_GRID_CHARGE_MAX = "plan_grid_charge_max"     # W; empty = no limit
CONF_PLAN_EXCLUDE_MIN = "plan_exclude_min"
CONF_PLAN_CHARGERS_SEEDED = "plan_chargers_seeded"
OCPP_DOMAIN = "ocpp"
JUGGLER_EVSE = "evse"                                 # a Load Juggler entry's device_type for a charger
PLAN_DEFAULTS = {
    CONF_PLAN_DAYS: 5, CONF_PLAN_PRODUCTION_SCALE: 1.0, CONF_PLAN_CONSUMPTION_SCALE: 1.0,
    CONF_PLAN_FULL_SOC: 100, CONF_PLAN_MINIMUM_FLOOR: 10, CONF_PLAN_MINIMUM_CAP: False,
    CONF_PLAN_TARGET_OFFSET: 5, CONF_PLAN_TARGET_MARGIN: 10, CONF_PLAN_HOLD_ABOVE_MINIMUM: False,
    CONF_PLAN_EXPORT_LIMIT: 0.0, CONF_PLAN_GRID_CHARGE: False,
}
PLAN_SENSORS = ("target", "minimum", "excess")
# per sensor and side: (full hours, derate %/h)
PLAN_WEIGHTS = {"target": (24, 0.9), "minimum": (48, 0.5), "excess": (24, 0.0)}


def plan_key(sensor: str, side: str, what: str) -> str:
    """The option for one sensor's one side: ``plan_target_consumption_full_hours``."""
    return f"plan_{sensor}_{side}_{what}"


# Corrected solar forecast (insights/snow.py, docs/specs/2026-12-02-corrected-solar-forecast.md)
CONF_SOLAR_CORRECTION = "solar_correction"            # on by default
CONF_SOLAR_RAW_ENTRIES = "solar_raw_entries"          # empty: the dashboard's forecast entries, less this one
CONF_SOLAR_LIMIT_ENTITIES = "solar_limit_entities"    # MPPT operation modes / a "PV limited" binary sensor
CONF_SOLAR_DEFAULT_TILT = "solar_default_tilt"        # for a raw entry that carries no geometry
SOLAR_DEFAULTS = {CONF_SOLAR_CORRECTION: True, CONF_SOLAR_DEFAULT_TILT: 30}
WEATHER_TTL_S = 3600
WEATHER_STALE_S = 6 * 3600
WEATHER_PAST_DAYS = 14     # snow from two weeks back can still sit on the panels in a cold spell
THROTTLE_SOC_MARGIN = 10   # fallback: an hour within this many points of full_soc may be throttled

# Detection: the meter's raw per-phase readings. Active power is the one
# that matters most; PF (or reactive power), current and voltage refine the
# pairs where the meter publishes them. All optional, per phase.
CONF_DETECTION = "detection"            # the main meter's fields, flat: power_a, pf_b, ...
# Inside that same dict, the GRID connection's per-phase power and how it
# relates to the load reading. Two readings of one site are not
# interchangeable: grid-tied, the meter carries the house MINUS what the
# inverter makes, so the load is their sum; behind a transfer switch or off
# grid, everything reaches the loads through the inverter and adding the
# grid would count the pass-through twice.
CONF_GRID_DEVICE = "grid_device"
# Each ROLE carries the whole electrical set, not just watts. Voltage and
# current belong to the meter that publishes them, and pairing one meter's
# amps with another meter's watts is not a power factor - it is a
# subtraction artefact. Home did exactly that: the load reading was a
# template of house consumption while the volts and amps came off the grid
# meter, and the reactive power derived from the pair turned 121 pairs
# into 199 in a single day (2026-09-18). The load's own set has no prefix.
GRID_PREFIX = "grid_"
# Inverters, as a LIST from the start: one site already has two - a SolarEdge
# cabled to a Deye hybrid's load port - and retrofitting a list onto a
# single-inverter config would be a migration across every site.
CONF_INVERTERS = "inverters"
CONF_INV_DEVICE = "device"
CONF_INV_TOPOLOGY = "topology"
# An inverter's GRID-side reading, stored beside its output under this
# prefix. What it contributes to the house is output minus input, so a
# hybrid does not hand back the grid power it merely passed along; a PV
# string inverter has no input and contributes its output whole.
CONF_INV_INPUT_PREFIX = "in_"
CONF_LAYOUT = "layout"
# What was stored before the word was borrowed from Load Juggler, which
# describes the same two wirings and had the better name for this one.
LAYOUT_ALIASES = {"separate": LAYOUT_SERIES}
# WHAT is connected there, which the topology does not say. An AC input is
# an AC input whether the utility or a generator is behind it, and Kozolec
# has the second: an off-grid site whose MultiPlus input port feeds from a
# generator, idle - and so reading zero - almost all the time (the owner,
# 2026-09-18). It changes nothing electrically and everything about what a
# shortfall MEANS: energy bought at a tariff, a generator someone has to
# start, or a load that simply goes unserved.
# Said, not read off the data: an "auto" choice was offered until 2026-10-01
# and never worked anything out - nothing set what it read, so it was the
# utility, which it still is where an entry stored it (as is no choice).
CONF_SOURCE_KIND = "source_kind"
SOURCE_UTILITY = "utility"
SOURCE_GENERATOR = "generator"
SOURCE_NONE = "none"
SOURCE_KINDS = (SOURCE_UTILITY, SOURCE_GENERATOR, SOURCE_NONE)
# Inside CONF_DETECTION: at most how long, in seconds, live detection waits
# for the meters below the grid before judging its steps - see
# METER_WAIT_CAP_S in insights/detect.py, which is its default.
CONF_METER_WAIT = "meter_wait_s"
# Inside CONF_DETECTION: the Energy-dashboard devices (by statistic id) whose
# meter holds ONE device. Absent until the detection page is saved; then every
# meter not listed holds several.
CONF_SINGLE_DEVICE = "single_device"
# Inside CONF_DETECTION, keyed the same way: meters left out of detection
# altogether - not read, as if not on the Energy dashboard - and meters still
# read whose lag does not set how far behind its meters the grid is read (a
# slow polled one not worth waiting for; see Fleet._horizon).
CONF_IGNORE_METERS = "ignore_meters"
CONF_HORIZON_SKIP = "horizon_skip"
# ...and how a meter reports, when not left to detection (PhaseState._classify): on change, or polled
CONF_CHANGE_METERS = "change_meters"
CONF_PERIODIC_METERS = "periodic_meters"
# Inside CONF_DETECTION, both ON when absent (the owner, 2026-10-20; INS-21): name a
# confidently detected fridge or heating element by itself (insights/autoname.py),
# and, as its own switch, add the auto-named load's energy to the Energy
# dashboard. The second only means something while the first is on.
CONF_AUTONAME = "autoname"
CONF_AUTONAME_DASHBOARD = "autoname_dashboard"
# Inside CONF_DETECTION: each meter's idle floor offered as a load of its own,
# "Base load" (the owner, 2026-10-30) - the meters that offer one (statistic
# ids, BASE_LOAD_GRID for the grid meter; every meter when absent) and the
# ones whose base load is split by phase (none when absent). A floor under
# BASE_LOAD_MIN_W is not offered: a policy of what to show, not a measurement.
CONF_BASE_LOAD = "base_load_meters"
CONF_BASE_LOAD_PHASES = "base_load_phases"
BASE_LOAD_GRID = "grid"
BASE_LOAD_MIN_W = 2.0
# How often the recorder is re-read: every minute, on the clock's minute
# (detection._on_minute, 2026-11-09; until then a minute after the last pass
# ended). The pass itself costs well under a millisecond and its overheads no
# longer scale with it - one query rather than one per entity, and the state
# written hourly rather than every pass (2026-09-18). It was a setting until
# 2026-10-01, for a large site or slow storage; a slower one bought latency,
# not accuracy, and an entry that stored one keeps it unread.
DETECTION_BACKFILL_DAYS = 10
# A gap the recorder fills (a fresh start, the stretch a restart missed) is read in slices of this many hours,
# every meter in one query a slice (detection._recorder_rows): six hours of every meter at once was ~90 MB at Home
DETECTION_SLICE_HOURS = 1
# Streaming (docs/specs/2026-11-11-streaming-pipeline.md, the owner 2026-11-11): every STREAM_TICK_S the readings up to
# STREAM_SETTLE_S ago are put in order, assembled and run, in one executor job. A meter's phases arrive within
# milliseconds (Home's SolarEdge poll ~14 ms, its 3EMs ~1 ms, 2026-11-11), so one second holds a whole update; a
# reading that arrives later than that, behind what its window ran, is dropped and counted (stream_late).
# A step every 5 s, not every second (the owner, 2026-11-13, INS-33): the step's fixed costs - ~109 steps per 2 min
# at Home, detector advance 2.3 s, assembling 1.5 s, ingest 1.05 s - made streaming ~5 s CPU per 2 min dearer than
# the minute pass it replaced; the detector runs on the readings' clock, so the step size changes no answer, and
# live power trails by up to 4 s more against a 60-80 s horizon
STREAM_TICK_S = 5.0
STREAM_SETTLE_S = 1.0
# How long the detector's state may sit in memory unwritten. The snapshot is
# the whole pair library - well over a hundred kilobytes - and writing
# it every pass is what makes the polling interval expensive rather than the
# detection itself, which costs under a millisecond per pass. An hour caps
# what an ungraceful shutdown can lose; a clean one always writes.
SAVE_MAX_INTERVAL_S = 3600.0
# The year of hours confident unnamed loads keep (Pair.older) is written
# daily: it only changes as hours age out of the library's window, and losing
# a day of them to a crash only shortens what a later name is carried.
HISTORY_SAVE_INTERVAL_S = 86400.0
# How far behind the detector may be before the naming page will show its
# library. A backfill part way through holds whatever happened in the first
# few days, and rows that change under the reader are worse than no rows.
# Past this it shows them anyway: a detector wedged days back should still
# offer what it has rather than nothing at all.
NAMING_MAX_STALE_S = 3600.0
# How sure the detector must be that a pair is a real repeating load
# before it is offered for naming. A house makes far more shapes than it has
# appliances, and a list of two hundred is a list nobody reads (the owner,
# 2026-09-18). Evidence is the score: how often it has been seen and how
# tightly its power and duration repeat. A fixed policy since 2026-09-23 - it
# was a setting nobody could judge a value for.
# 0.7, not 0.5: evidence is 0.5*seen + 0.3*tight_power + 0.2*tight_duration,
# so anything seen five times already scores 0.5 and a bar there filters
# nothing at all - 153 of home's 153 namable pairs cleared it. At 0.7 it
# asks for a load that also REPEATS tightly, which is 99 at home and 13 at
# Kozolec (measured over ten days, 2026-09-18).
DEFAULT_MIN_EVIDENCE = 0.7
# ...but a threshold that hides everything is worse than one set too low, so
# when too few clear it, the best of the rest come along anyway. That is the
# "lower it slowly if we are not getting good hits" without any state to
# decay: the bar is what it is, and the list simply never runs dry.
NAMING_MIN_ROWS = 5
# The naming page earns its length. It opens with a handful - the few loads the
# library is surest of - and lengthens as the user names them, because the
# right number of rows is not a property of the site but of how much work the
# person has already done (2026-09-22). A static bar cannot do this: set
# high it hides a big house's real loads for ever, set low it opens with two
# hundred rows and is put down unread. Nothing is lost either way - the library
# holds every pair and the page says how many are waiting.
NAMING_START_ROWS = 6
NAMING_ROWS_PER_NAME = 4
# Bumped whenever a pair is named, so the entry reloads and the named
# load's entities appear. The names themselves live with the detector.
CONF_PAIR_REVISION = "signature_revision"

SERVICE_RESET_DETECTION = "reset_detection"
SERVICE_NAME_LOAD = "name_load"
SERVICE_BACKFILL_STATISTICS = "backfill_statistics"
SERVICE_PROFILE_PASSES = "profile_passes"

# How much history the profile is fitted on. Twelve weeks of hourly rows is
# ~2 000 rows per statistic - cheap to refetch in full every refresh, so
# phase 1 does exactly that and nothing incremental.
HISTORY_WEEKS = 12

# The model is hourly - it can only change when a completed hour's statistic
# arrives - so the forecast is recomputed once an hour, a little after the
# mark so the recorder has compiled that hour. It was every quarter hour;
# three of those four refreshes carried nothing new (2026-09-16).
REFRESH_MINUTES = (0,)
REFRESH_SECOND = 30

HORIZON_HOURS = 168

# Load Juggler's tank entries, read from outside (its config keys and the boost slider's unique id suffix)
JUGGLER_DOMAIN = DOMAIN  # Load Juggler and Insights are one integration since 3.0.0
JUGGLER_DEVICE_TYPE = "device_type"
# a thermostat load's device type -> what Load Insights learns it as (insights/thermal.py KINDS)
JUGGLER_THERMOSTAT_KINDS = {"hot_water_tank": "tank", "room_thermostat": "room"}
JUGGLER_TANK_POWER = "tank_power_entity_id"
JUGGLER_CLIMATE = "climate_entity_id"
JUGGLER_BOOST_OPTION = "tank_boost_temperature"
JUGGLER_BOOST_SUFFIX = "_tank_boost_temperature"
JUGGLER_NORMAL_OPTION = "tank_normal_temperature"
JUGGLER_NORMAL_SUFFIX = "_tank_normal_temperature"
JUGGLER_AWAY_OPTION = "tank_away_temperature"
JUGGLER_AWAY_SUFFIX = "_tank_away_temperature"
JUGGLER_MODE_SUFFIX = "_operating_mode"      # the load's operating-mode select

# Heat nudge, shadow mode (insights/heatnudge.py; the "Heat devices" options page): a list of
# {name, source, kind, target, target_entity, activity_entity}, read with heatnudge.parse_devices.
CONF_HEAT_DEVICES = "heat_devices"

# Which part keeps which option (3.0.0): the detection entry, the forecasts entry, or the hub (the site).
# CONF_DETECTION holds the meters' readings, the grid's among them (GRID_PREFIX, filled from the hub's grid
# meter when not set - detection.DetectionRunner.config); CONF_INVERTERS sits on the hub until the
# inverter entries take it over.
DETECTION_KEYS = frozenset({CONF_DETECTION, CONF_PAIR_REVISION})
FORECASTS_KEYS = frozenset({
    CONF_WEATHER_ENTITY, CONF_OUTDOOR_TEMPERATURE_ENTITY, CONF_CALENDAR_ENTITIES, CONF_INPUT_ENTITIES,
    CONF_BATTERY_CAPACITY_ENTITY, CONF_INPUT_LINKS, CONF_FORECAST_EXCLUDE,
    CONF_PLAN_DAYS, CONF_PLAN_PRODUCTION_SCALE, CONF_PLAN_CONSUMPTION_SCALE, CONF_PLAN_FULL_SOC,
    CONF_PLAN_FULL_SOC_ENTITY, CONF_PLAN_MINIMUM_FLOOR, CONF_PLAN_MINIMUM_CAP, CONF_PLAN_TARGET_OFFSET,
    CONF_PLAN_TARGET_MARGIN, CONF_PLAN_HOLD_ABOVE_MINIMUM, CONF_PLAN_SPREAD, CONF_PLAN_EXPORT_LIMIT,
    CONF_PLAN_EXCLUDE_MAX, CONF_PLAN_EXCLUDE_MIN, CONF_PLAN_CHARGERS_SEEDED,
    CONF_PLAN_SHAVE_FLOOR_ENTITY, CONF_PLAN_SHAVE_LIMIT_ENTITY, CONF_PLAN_GRID_CHARGE, CONF_PLAN_GRID_CHARGE_ENTITY,
    CONF_PLAN_GRID_CHARGE_MAX,
    CONF_SOLAR_CORRECTION, CONF_SOLAR_RAW_ENTRIES, CONF_SOLAR_LIMIT_ENTITIES, CONF_SOLAR_DEFAULT_TILT,
    CONF_HEAT_DEVICES,
})
SITE_KEYS = frozenset({CONF_INVERTERS})
