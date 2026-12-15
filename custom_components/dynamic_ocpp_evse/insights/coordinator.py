"""Fetches the site's hourly statistics on the quarter hours and forecasts."""
from __future__ import annotations

import functools
import logging
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

import aiohttp
from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.energy.websocket_api import async_get_energy_platforms
from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder import statistics as rec_stats
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from homeassistant.const import UnitOfEnergy, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_conversion import EnergyConverter, TemperatureConverter

from .const import (
    CONF_BATTERY_CAPACITY_ENTITY,
    CONF_CALENDAR_ENTITIES,
    CONF_DETECTION,
    CONF_PLAN_EXCLUDE_MAX,
    CONF_PLAN_EXCLUDE_MIN,
    CONF_PLAN_EXPORT_LIMIT,
    CONF_HEAT_DEVICES,
    JUGGLER_BOOST_OPTION,
    JUGGLER_AWAY_OPTION,
    JUGGLER_AWAY_SUFFIX,
    JUGGLER_MODE_SUFFIX,
    JUGGLER_BOOST_SUFFIX,
    JUGGLER_NORMAL_OPTION,
    JUGGLER_NORMAL_SUFFIX,
    JUGGLER_CLIMATE,
    JUGGLER_DEVICE_TYPE,
    JUGGLER_DOMAIN,
    JUGGLER_THERMOSTAT_KINDS,
    JUGGLER_TANK_POWER,
    CONF_INPUT_ENTITIES,
    CONF_INPUT_LINKS,
    CONF_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_PLAN_CONSUMPTION_SCALE,
    CONF_PLAN_DAYS,
    CONF_PLAN_FULL_SOC,
    CONF_PLAN_FULL_SOC_ENTITY,
    CONF_PLAN_GRID_CHARGE,
    CONF_PLAN_GRID_CHARGE_ENTITY,
    CONF_PLAN_GRID_CHARGE_MAX,
    CONF_PLAN_SHAVE_FLOOR_ENTITY,
    CONF_PLAN_SHAVE_LIMIT_ENTITY,
    CONF_PLAN_MINIMUM_FLOOR,
    CONF_PLAN_HOLD_ABOVE_MINIMUM,
    CONF_PLAN_MINIMUM_CAP,
    CONF_PLAN_TARGET_MARGIN,
    CONF_PLAN_TARGET_OFFSET,
    CONF_PLAN_PRODUCTION_SCALE,
    CONF_PLAN_SPREAD,
    CONF_SOLAR_CORRECTION,
    CONF_SOLAR_DEFAULT_TILT,
    CONF_SOLAR_LIMIT_ENTITIES,
    CONF_SOLAR_RAW_ENTRIES,
    SOLAR_DEFAULTS,
    THROTTLE_SOC_MARGIN,
    WEATHER_PAST_DAYS,
    WEATHER_STALE_S,
    WEATHER_TTL_S,
    PLAN_DEFAULTS,
    PLAN_SENSORS,
    PLAN_WEIGHTS,
    plan_key,
    CONF_WEATHER_ENTITY,
    DOMAIN,
    HISTORY_WEEKS,
    CONF_INVERTERS,
    CONF_LAYOUT,
    HORIZON_HOURS,
    LAYOUT_ALIASES,
    LAYOUT_PARALLEL,
    LAYOUT_SERIES,
    REFRESH_MINUTES,
    REFRESH_SECOND,
)
from .core.calendars import CalendarSignals
from .core.inputs import LOAD_PREFIX, label_history, own_scoped, project, scoped, usable
from .core.covariates import interpolate_hourly, with_current_point
from .core.detect import site_topology
from .core import heatnudge, snow
from .core.grid import GridForecast, build as build_grid, week_back
from .runtime import inverters_of, site_options
from .detection import base_load_entities, named_load_energy
from .core.planning import (absorption_rate, base_consumption, leave_out, max_soc_by_hour, plan_all, room_from_series,
                            spread_evenly, sun_window)
from ..energy_prefs import SiteModel
from .core.profile import Forecast, assemble, floor_hour, forecast, hour_buckets
from .core.scoring import Ledger
from .core import roommodel
from .core.thermal import KINDS, heating_runs, kwh_per_degree, room_from_thermal
from .core.series import combine, coverage
from .repairs import async_check

STORAGE_VERSION = 1
SITE_KEY = "consumption"
REMAINDER_KEY = "remainder"

_LOGGER = logging.getLogger(__name__)

# a planning reading that cannot be refreshed stands for this long, then the sensor goes unavailable
PLAN_HOLD_MAX = timedelta(hours=12)


def holiday_dates(country: Optional[str], years) -> Optional[Set[date]]:
    """Public holidays for ``country`` over ``years``, or None when they cannot
    be known. Uses the ``holidays`` library that Home Assistant's Workday
    integration depends on - so it is present wherever Workday is set up and
    absent otherwise, in which case holidays are simply not modelled. Read
    for the whole history AND the horizon, which a binary sensor's ten days
    of recorder history could never give."""
    if not country:
        return None
    try:
        import holidays as _holidays  # noqa: PLC0415  optional, see above
    except ImportError:
        return None
    try:
        return set(_holidays.country_holidays(country, years=list(years)).keys())
    except Exception as exc:  # noqa: BLE001  an unknown country code, most likely
        _LOGGER.warning("Holidays for %s not available: %s", country, exc)
        return None


@dataclass
class InsightsData:
    site: SiteModel
    consumption: Forecast
    remainder: Optional[Forecast]
    computed_at: datetime
    remainder_complete_since: Optional[datetime] = None
    devices_without_statistics: tuple = ()
    holidays_known: bool = False
    consumption_fitted: Optional[Forecast] = None   # the house series fitted on its own: supplies the band, kept for comparison
    own_parts: Dict[str, Forecast] = None  # type: ignore[assignment]   # each meter's own part (its series less its mature parts)
    holidays_in_horizon: tuple = ()
    weather_entity: Optional[str] = None
    temperature_entity: Optional[str] = None
    temperature_history_hours: int = 0
    temperature_forecast_hours: int = 0
    temperature_basis: Dict[str, object] = field(default_factory=dict)   # where the temperature came from (INS-20)
    calendar_entities: tuple = ()
    input_entities: tuple = ()
    input_kinds: Dict[str, str] = None  # type: ignore[assignment]
    calendar_signals: tuple = ()
    calendar_on_hours: Dict[str, int] = None  # type: ignore[assignment]
    device_state_sensors: Dict[str, str] = None  # type: ignore[assignment]
    device_state_now: Dict[str, Optional[float]] = None  # type: ignore[assignment]
    # series key -> Ledger (site, remainder, each device by statistic id)
    ledgers: Dict[str, Ledger] = None  # type: ignore[assignment]
    grid: Optional[GridForecast] = None
    # ((hour start timestamp, SOC %), ...) over the last 48 h, from the battery SOC sensor's statistics
    soc_history: tuple = ()
    # SOC planning: sensor (target / minimum / excess) -> {value, attributes, held_since}; None while it has never read
    plan: Dict[str, Optional[dict]] = None  # type: ignore[assignment]
    # the corrected solar forecast (insights/snow.py): hourly kWh, the raw beside it, cover, factor, reason
    solar: Optional[snow.Correction] = None
    # what the Energy dashboard draws: past hours as forecast then (snow.dashboard_hours), never the production
    solar_dashboard: Optional[Dict[float, float]] = None
    # One forecast per individually metered device, keyed by its statistic id.
    # A device with no statistics yet has no entry, and its sensor stays
    # unavailable rather than showing a forecast of nothing.
    devices: Dict[str, Forecast] = None  # type: ignore[assignment]
    # kWh each individually metered device can still take today (planning.room_from_series), by statistic id
    device_room: Dict[str, Optional[float]] = None  # type: ignore[assignment]
    # what the thermal reading of a tank or heater (insights/thermal.py) gave, by statistic id: room, kwh_per_degree, spread, runs, kind
    device_thermal: Dict[str, dict] = None  # type: ignore[assignment]
    # kW each individually metered device pulls when it runs (planning.absorption_rate), by statistic id
    device_rate: Dict[str, Optional[float]] = None  # type: ignore[assignment]
    # heat nudge, shadow mode (insights/heatnudge.publish), by heat device id; {} with none configured
    heat: Dict[str, dict] = None  # type: ignore[assignment]
    heat_devices: tuple = ()      # the configured rows (heatnudge.parse_devices): id, name, source, kind, target, ...


class InsightsCoordinator(DataUpdateCoordinator):
    """One refresh per quarter hour, aligned to the clock rather than to the
    previous refresh, so every run sees the statistics for a just-closed
    period and the forecast lands on the same grid as the tariff blocks."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=None)
        self._unsub = async_track_time_change(
            hass, self._on_quarter, minute=list(REFRESH_MINUTES), second=REFRESH_SECOND
        )
        # The scoring ledgers persist in .storage: a forecast recorded today is
        # only scored when its hour arrives, up to a week later.
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.scoring")
        self._ledgers: Optional[Dict[str, Ledger]] = None
        self._capacity_kwh: Optional[float] = None  # the capacity sensor's last good reading
        self._plan_last: Dict[str, dict] = {}       # each planning sensor's last complete reading
        self._plan_args: Optional[tuple] = None     # _plan's inputs, for the floor's later hours (#7)
        self._plan_inputs: Optional[tuple] = None   # the last refresh's planning inputs, for async_replan
        self.options_seen: dict = {}                # the options the entry runs on (__init__._async_options_changed)
        # a room's hourly rows (insights/roommodel.py merge_hours): the recorder keeps a thermostat's
        # attributes for about ten days, the room model wants a season
        self._room_store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.roomrows")
        self._heat_store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.heatnudge")
        self._thermal_said: Dict[str, str] = {}      # each Load Juggler load's last thermal-room reason, to log changes only
        self.thermal_reasons: Dict[str, str] = {}    # dashboard device -> why it has no thermal room (INS-35), for the room sensor
        self._weather_cache: Dict[tuple, tuple] = {}   # (lat, lon, tilt, azimuth) -> (fetched at, snow.Weather)
        self.weather_fetched: Optional[str] = None     # when the snow model's weather last came in, for the sensor
        self._past_raw: Dict[str, Dict[float, float]] = {}   # raw entry -> its hours as last seen, the last ~26 h kept
        # each hour's corrected forecast as it stood at its first pass (snow.freeze), for the Energy dashboard
        self._frozen_store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.solarfrozen")
        self._frozen: Optional[Dict[float, float]] = None

    def _battery_capacity(self) -> Optional[float]:
        """The capacity sensor's kWh, held at its last good reading while it is
        unreadable; None (the dashboard's figure stands) before it has read."""
        eid = self.config_entry.options.get(CONF_BATTERY_CAPACITY_ENTITY)
        st = self.hass.states.get(eid) if eid else None
        try:
            kwh = EnergyConverter.convert(float(st.state), st.attributes.get("unit_of_measurement"),
                                          UnitOfEnergy.KILO_WATT_HOUR)
        except (AttributeError, TypeError, ValueError, HomeAssistantError):
            kwh = None
        if kwh is not None and kwh > 0:
            self._capacity_kwh = kwh
        return self._capacity_kwh

    async def _load_ledgers(self) -> Dict[str, Ledger]:
        if self._ledgers is None:
            raw = await self._store.async_load() or {}
            self._ledgers = {k: Ledger.from_dict(v) for k, v in (raw.get("ledgers") or {}).items()}
        return self._ledgers

    async def async_follow_renames(self, renames: Dict[str, str]) -> None:
        """A device's forecast score follows its statistic when it is renamed."""
        ledgers = await self._load_ledgers()
        for old, new in renames.items():
            if old in ledgers and new not in ledgers:
                ledgers[new] = ledgers.pop(old)
        await self._save_ledgers()

    async def _save_ledgers(self) -> None:
        if self._ledgers is not None:
            await self._store.async_save({"ledgers": {k: v.to_dict() for k, v in self._ledgers.items()}})

    @callback
    def _on_quarter(self, _now: datetime) -> None:
        self.hass.async_create_task(self.async_request_refresh())

    async def async_shutdown(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        await super().async_shutdown()

    async def _async_update_data(self) -> InsightsData:
        manager = await async_get_manager(self.hass)
        site = SiteModel.from_prefs(manager.data, ignore=base_load_entities(self.hass, self.config_entry.entry_id))
        if not site.has_sources:
            raise UpdateFailed("the Energy dashboard has no grid source configured")
        capacity = self._battery_capacity()
        if capacity:
            site = replace(site, battery_capacity_kwh=capacity)

        now = dt_util.now()
        start = now - timedelta(weeks=HISTORY_WEEKS)
        end_h = now + timedelta(hours=HORIZON_HOURS + 1)
        hols = await self.hass.async_add_executor_job(
            holiday_dates, self.hass.config.country, range(start.year, end_h.year + 1)
        )
        ids = site.all_statistic_ids()
        # Hourly "change" of each energy statistic, normalised to kWh whatever
        # unit the sensor reports in. Recorder work runs on its own executor.
        rows = await get_instance(self.hass).async_add_executor_job(
            rec_stats.statistics_during_period,
            self.hass, start, None, ids, "hour", {"energy": "kWh"}, {"change"},
        )
        series = {sid: _rows_to_samples(rows.get(sid, []), now.tzinfo) for sid in ids}

        # --- the temperature pair: sensor history, weather-entity horizon ---
        opts = site_options(self.hass, self.config_entry) if self.config_entry else {}
        temp_entity = opts.get(CONF_OUTDOOR_TEMPERATURE_ENTITY)
        weather_entity = opts.get(CONF_WEATHER_ENTITY)
        temps_hist: Dict[float, float] = {}
        temps_fc: Dict[float, float] = {}
        if weather_entity:
            temps_fc = await self._forecast_temperatures(weather_entity, now)
            if temp_entity:
                temps_hist = await self._hourly_means(temp_entity, start, {"temperature": UnitOfTemperature.CELSIUS})
        # A sun-heated sensor is corrected with the weather entity (heatnudge.corrected_series, INS-20):
        # the same series feeds the temperature evidence and the heat nudge. Hours older than the
        # recorder's states and the heat store's own are read from the sensor only where it is trusted.
        # With no sensor the weather entity's own recorded temperature is the past ("reference" every
        # hour, nothing to correct): fitted on it, applied to its forecast (the owner, 2026-11-13: no repair)
        reference: Dict[float, float] = {}
        t_basis: Dict[float, str] = {}
        t_bias = None
        if weather_entity and (temps_hist or not temp_entity):
            stored = heatnudge.migrate(await self._heat_store.async_load())["obs"]
            reference = await self._weather_reference(weather_entity, start, now, stored)
            temps_hist, temps_fc, t_basis, t_bias = heatnudge.corrected_series(
                temps_hist, reference, temps_fc, now.timestamp(),
                heatnudge.night_hours(self.hass.config.latitude, self.hass.config.longitude, now.timestamp()))

        # --- calendars: every linked one, over history and horizon ---
        cal_entities = tuple(opts.get(CONF_CALENDAR_ENTITIES) or ())
        hour_keys = [b.timestamp() for b in hour_buckets(floor_hour(start), int((end_h - floor_hour(start)).total_seconds() // 3600) + 1)]
        cal_signals: List[CalendarSignals] = []
        for cal in cal_entities:
            events = await self._calendar_events(cal, start, end_h)
            cal_signals.append(CalendarSignals.from_events(cal, events, hour_keys))

        # --- any other attached entity, fitted the same way ---
        input_entities = tuple(opts.get(CONF_INPUT_ENTITIES) or ())
        input_kinds: Dict[str, str] = {}
        horizon_keys = [b.timestamp() for b in hour_buckets(floor_hour(now), HORIZON_HOURS)]
        for eid in input_entities:
            signal, input_kinds[eid] = await self._input_signal(eid, start, now, horizon_keys)
            if signal is not None:
                cal_signals.append(signal)

        consumption = combine(series, site.consumption_terms())
        if not consumption:
            raise UpdateFailed("no hourly consumption statistics yet")
        # every load is in the house forecast (the "Not in the house forecast" list went 2026-12-11;
        # the SOC planning leaves loads out per number, _plan)
        scored = consumption
        remainder_ids = [d.energy for d in site.remainder_devices()]
        complete_since, missing = coverage(series, remainder_ids) if remainder_ids else (None, [])
        labels = {d.energy: d.label for d in site.devices}

        # An input linked to devices acts on those, the meters they sit in
        # and the site (model.scoped); one linked to nothing, on everything.
        links = opts.get(CONF_INPUT_LINKS) or {}
        parent = {d.energy: d.included_in for d in site.devices}

        def within(target: str) -> List[str]:
            """The device a link names, and every device it sits inside."""
            cur = (named_load_energy(self.hass, self.config_entry, target[len(LOAD_PREFIX):])
                   if target.startswith(LOAD_PREFIX) else target)
            out: List[str] = []
            while cur and cur not in out:
                out.append(cur)
                cur = parent.get(cur)
            return out

        # The fit is pure Python over a few thousand rows - still, never on
        # the event loop.
        fit = lambda rows, signals: self.hass.async_add_executor_job(  # noqa: E731
            forecast, rows, now, HORIZON_HOURS, hols, temps_hist or None, temps_fc or None, signals or None
        )
        cons_fit = await fit(consumption, cal_signals)

        # --- scoring: settle what has arrived, record what is now predicted ---
        ledgers = await self._load_ledgers()

        def score(key: str, fc: Forecast, actual) -> None:
            led = ledgers.setdefault(key, Ledger())
            led.settle(now, actual)
            led.record(now, fc.hourly, fc.bands, fc.tomorrow_kwh)

        # Every listed device, nested ones included - the series are already
        # in hand for the remainder, so this is only the fits. A device with a
        # state sensor also gets its nowcast: the sensor's hourly means over
        # the same window, and its live value now.
        # A number linked to a device nudges its next hours, jointly with any
        # other linked to it (fit_joint keeps each only if it adds) - and its
        # parents' too, which the device is part of (2026-09-28: are
        # they "still taken into account by all of the parent meters?"). The
        # site takes every input, linked or not, among its signals above; a
        # device, the unlinked ones and those linked to it or to a device
        # inside it.
        linked: Dict[str, List[str]] = {}
        for eid in input_entities:
            if eid.split(".", 1)[0] in NUMERIC_STATE_DOMAINS:
                for target in links.get(eid) or []:
                    for stat in within(target):
                        if eid not in linked.setdefault(stat, []):
                            linked[stat].append(eid)
        means: Dict[str, Dict[float, float]] = {}
        state_used: Dict[str, str] = {}
        state_now: Dict[str, Optional[float]] = {}
        device_fc: Dict[str, Forecast] = {}
        for d in site.devices:
            rows = series.get(d.energy) or []
            if not rows:
                continue
            numbers: List[Tuple[str, Dict[float, float], Optional[float]]] = []
            for st_entity in linked.get(d.energy, []):
                if st_entity not in means:
                    means[st_entity] = await self._hourly_means(st_entity, start)
                if not means[st_entity]:
                    continue              # no hourly means: a state, among the signals already
                numbers.append((st_entity, means[st_entity], _read_number(self.hass, [st_entity])))
            fc = await self.hass.async_add_executor_job(
                forecast, rows, now, HORIZON_HOURS, hols, temps_hist or None, temps_fc or None,
                scoped(cal_signals, links, within, d.energy) or None,
                [h for _, h, _ in numbers] or None, [v for _, _, v in numbers] or None,
            )
            device_fc[d.energy] = fc
            if numbers:
                kept = [numbers[i] for i in fc.nowcast.used] if fc.nowcast.used else numbers[:1]
                state_used[d.energy] = ", ".join(e for e, _, _ in kept)
                state_now[d.energy] = kept[0][2] if len(kept) == 1 else None

        # --- the house, and every meter with parts, built from them: its own
        # part (its series less its mature parts) plus each mature part's
        # forecast, bottom-up (profile.assemble). The independent fit of the
        # whole supplies only the band.
        kids_of = {k: tuple(d.energy for d in site.parts_of(k)) for k in [None, *labels]}
        rows_of: Dict[Optional[str], list] = {None: consumption, **{k: v for k, v in series.items() if k in labels and v}}
        fitted: Dict[Optional[str], Forecast] = {None: cons_fit, **device_fc}
        fit_part = lambda stat, rows, signed: forecast(  # noqa: E731
            rows, now, HORIZON_HOURS, hols, temps_hist or None, temps_fc or None,
            own_scoped(cal_signals, links, within, stat) or None, signed=signed)
        fit_whole = lambda stat, rows: forecast(  # noqa: E731
            rows, now, HORIZON_HOURS, hols, temps_hist or None, temps_fc or None,
            (cal_signals if stat is None else scoped(cal_signals, links, within, stat)) or None)
        try:
            built, own, house = await self.hass.async_add_executor_job(
                assemble, rows_of, kids_of, (), fitted, fit_part, now, labels, fit_whole)
        except Exception:  # noqa: BLE001 - one bad fit must not take every forecast with it
            _LOGGER.exception("House forecast from its parts failed; using the independent fits")
            built, own, house = {}, {}, None
        device_fc.update({k: v for k, v in built.items() if k})
        cons_fc = house or cons_fit
        rem_rows, rem_fc = own.get(None, (None, None))

        score(SITE_KEY, cons_fc, scored)
        if rem_fc is not None:
            score(REMAINDER_KEY, rem_fc, rem_rows)
        for k, fc in device_fc.items():
            score(k, fc, rows_of[k])
        await self._save_ledgers()

        # --- what the meter will do: consumption less the PV the dashboard's
        # own forecast integrations predict, then the battery in between ---
        sun: Dict[float, float] = {}       # the site's measured solar, kW per hour (the energy of an hour is its mean kW)
        for sid in site.solar:
            for t, v in series.get(sid, ()):
                if v is not None:
                    sun[t.timestamp()] = sun.get(t.timestamp(), 0.0) + v
        try:
            soc_history = await self._soc_history(site, now)
        except Exception:  # noqa: BLE001 - the SOC sensor then has no actual line, the forecasts go on
            _LOGGER.exception("Battery SOC history not read")
            soc_history = ()
        try:
            solar = await self._solar_correction(site, now, sun, soc_history, opts)
        except Exception:  # noqa: BLE001 - the raw forecast goes on without the correction
            _LOGGER.exception("Solar forecast correction failed; planning on the raw forecast")
            arrays = await self._raw_arrays(site, now)
            raw_pv: Dict[float, float] = {}
            for a in arrays:
                for k, v in a.raw_kwh.items():
                    raw_pv[k] = raw_pv.get(k, 0.0) + v
            solar = snow.Correction(dict(raw_pv), raw_pv, {k: 0.0 for k in raw_pv}, 1.0, None, 0, None, "correction failed")
        # snow on the panels does not change the sun through the windows: the corrected sun plans the
        # battery, the raw sun stays for the rooms, the sun window and the base consumption
        pv, pv_raw = solar.hourly_kwh, solar.raw_kwh
        solar_dashboard = await self._freeze_solar(solar, floor_hour(now).timestamp())
        soc = _battery_soc(self.hass, site, soc_history)
        # Where the pack sits decides which conversions its energy pays for.
        # Only an EXPLICIT setting is used: the layout detection auto-derives
        # from the load reading, which at home is a house-consumption template
        # and says nothing about the battery - and reading it as series there
        # would quietly inflate consumption by the inverter's efficiency.
        stored = (opts.get(CONF_DETECTION) or {}).get(CONF_LAYOUT)
        declared = site_topology(inverters_of(self.hass, self.config_entry), LAYOUT_ALIASES.get(stored, stored))
        topology = declared if declared in (LAYOUT_PARALLEL, LAYOUT_SERIES) else LAYOUT_PARALLEL
        try:
            self._plan_inputs = (site, now, cons_fc, device_fc, pv, pv_raw, soc)
            plan = self._plan(*self._plan_inputs, opts)
        except Exception:  # noqa: BLE001 - the last readings stand, the forecasts go on
            _LOGGER.exception("SOC planning failed; keeping its last readings")
            plan = dict(self._plan_last)
        try:
            floor_kw = await self._inverter_floor(now, [t.timestamp() for t, _ in cons_fc.hourly], opts, plan)
        except Exception:  # noqa: BLE001 - the forecast then runs as if the pack followed the house
            _LOGGER.exception("The inverter's floor was not read; the SOC forecast ignores it this time")
            floor_kw = {}
        grid = await self.hass.async_add_executor_job(
            functools.partial(build_grid, cons_fc.hourly, pv, soc,
                              site.battery_capacity_kwh, topology=topology, **floor_kw),
        )
        device_room = {d.energy: room_from_series(series.get(d.energy, ()), now) for d in site.devices}
        try:
            device_thermal = await self._thermal_rooms(site, series, now, start, opts, temps_hist,
                                                      heatnudge.station_forecast(temps_fc, t_bias), sun, pv_raw)
        except Exception:  # noqa: BLE001 - the history ceilings stand, the forecasts go on
            _LOGGER.exception("Thermal room reading failed; keeping the history ceilings")
            device_thermal = {}
        device_room.update({sid: t["room"] for sid, t in device_thermal.items()})
        heat_devices = heatnudge.parse_devices(opts.get(CONF_HEAT_DEVICES))
        try:
            heat = await self._heat_nudge(heat_devices, now, start, temps_hist, temps_fc, weather_entity, t_basis, t_bias, reference) if heat_devices else {}
        except Exception:  # noqa: BLE001 - shadow mode must never take the forecasts with it
            _LOGGER.exception("Heat nudge failed; its sensors keep their last readings")
            heat = (self.data.heat if self.data is not None else None) or {}
        if reference and not heat_devices:
            # the weather entity's observations kept without a heat device too (_heat_nudge keeps them with
            # one): a weather-only site's past then outlives the recorder's ~10 days, up to OBS_KEEP_DAYS
            # (the owner, 2026-11-13)
            try:
                state = heatnudge.migrate(await self._heat_store.async_load())
                cut = now.timestamp() - heatnudge.OBS_KEEP_DAYS * 86400
                await self._heat_store.async_save({"generation": heatnudge.HEAT_GENERATION, "days": state["days"],
                                                   "forecasts": state["forecasts"],
                                                   "obs": {str(int(k)): round(v, 2) for k, v in reference.items() if k >= cut}})
            except Exception:  # noqa: BLE001 - the forecasts go on; the reference is read again next time
                _LOGGER.exception("Keeping the weather observations failed")
        data = InsightsData(
            site=site, consumption=cons_fc, remainder=rem_fc, computed_at=now,
            soc_history=soc_history,
            solar=solar,
            solar_dashboard=solar_dashboard,
            remainder_complete_since=complete_since,
            devices_without_statistics=tuple(labels.get(m, m) for m in missing),
            devices=device_fc,
            device_room=device_room,
            device_thermal=device_thermal,
            device_rate={d.energy: absorption_rate(series.get(d.energy, ())) for d in site.devices},
            heat=heat,
            heat_devices=tuple(heat_devices),
            consumption_fitted=cons_fit,
            own_parts={k: v[1] for k, v in own.items() if k},
            holidays_known=hols is not None,
            holidays_in_horizon=tuple(sorted(d.isoformat() for d in (hols or ()) if now.date() <= d <= end_h.date())),
            weather_entity=weather_entity,
            temperature_entity=temp_entity,
            temperature_history_hours=len(temps_hist),
            temperature_forecast_hours=len(temps_fc),
            temperature_basis=heatnudge.series_basis(t_bias, t_basis) if t_bias else {},
            ledgers=dict(ledgers),
            grid=grid,
            plan=plan,
            calendar_entities=cal_entities,
            input_entities=input_entities,
            input_kinds=input_kinds,
            calendar_signals=tuple(cal_signals),
            calendar_on_hours={sig.entity: len(sig.existence) for sig in cal_signals},
            device_state_sensors=state_used,
            device_state_now=state_now,
        )
        # things that are silently half-done get said out loud
        if self.config_entry is not None:
            async_check(self.hass, self.config_entry, data)
        return data

    async def _heat_nudge(self, devices: List[dict], now: datetime, start: datetime, temps_hist: Dict[float, float],
                          temps_fc: Dict[float, float], weather_entity: Optional[str], t_basis: Dict[float, str],
                          bias: Optional[dict], reference: Dict[float, float]) -> Dict[str, dict]:
        """Heat nudge, SHADOW MODE (insights/heatnudge.py): per configured heat device, the COP
        index of the coming days, the best hours and the daily scorecard. Reads the device's
        energy or power statistics, the outdoor temperature the forecast already uses (sensor
        history, weather forecast) and optionally an activity entity; writes nothing to any
        device. Stored: the scorecard days and yesterday evening's forecast temperatures."""
        tz = now.tzinfo
        state = heatnudge.migrate(await self._heat_store.async_load())
        # the outdoor temperature arrives corrected (_refresh: heatnudge.corrected_series); without a
        # weather entity there is no reference and nothing was learned
        bias = bias or heatnudge.learn_bias({}, {}, now.timestamp(), set())
        temps = {**temps_hist, **temps_fc}
        state["obs"] = {k: v for k, v in reference.items() if k >= now.timestamp() - heatnudge.OBS_KEEP_DAYS * 86400}
        humidity = await self._forecast_humidity(weather_entity, now) if weather_entity else {}
        today = now.date()
        out: Dict[str, dict] = {}
        for dev in devices:
            target = _read_number(self.hass, [dev["target_entity"]]) if dev["target_entity"] else None
            target = target if target is not None else dev["target"]
            card_days = state["days"].setdefault(dev["id"], {})
            fcs = state["forecasts"].setdefault(dev["id"], {})

            def tbasis(dev=dev):
                counts: Dict[str, int] = {}
                for c in state["days"].get(dev["id"], {}).values():
                    b = c.get("t_basis", "uncorrected") if c.get("basis") != "modelled" else "modelled"
                    counts[b] = counts.get(b, 0) + 1
                return heatnudge.temperature_basis(bias, counts)

            def said(why, dev=dev, target=target):
                return heatnudge.publish(now, None, None, {**heatnudge.summarize(card_days), "last": None}, "none",
                                         target, dev["kind"], why=why, temperature=tbasis())
            if not temps_hist or not temps_fc:
                out[dev["id"]] = said("needs a weather entity (Explanatory inputs)")
                continue
            st = self.hass.states.get(dev["source"])
            dclass = st.attributes.get("device_class") if st is not None else None
            if dclass not in ("energy", "power"):
                out[dev["id"]] = said("the source is not an energy or power sensor with a reading")
                continue
            by_day: Dict[date, str] = {}       # a daily device: each day's own basis (activity, or modelled where none was seen)
            if dclass == "power":
                rows = await get_instance(self.hass).async_add_executor_job(
                    rec_stats.statistics_during_period, self.hass, start, None, {dev["source"]}, "hour",
                    {"power": "W"}, {"mean"})
                hourly = heatnudge.hourly_from_power(
                    [(float(r["start"]), float(r["mean"])) for r in rows.get(dev["source"], []) if r.get("mean") is not None])
                reading, basis = "power", "measured"
            else:
                rows = await get_instance(self.hass).async_add_executor_job(
                    rec_stats.statistics_during_period, self.hass, start, None, {dev["source"]}, "hour",
                    {"energy": "kWh"}, {"change"})
                changes = [(float(r["start"]), float(r["change"])) for r in rows.get(dev["source"], []) if r.get("change") is not None]
                reading = heatnudge.classify_energy(changes, tz)
                basis, by_day = "measured", {}
                if reading == "hourly":
                    hourly = {k: v for k, v in changes if v > 0}
                else:
                    hourly, basis, by_day = await self._spread_days(dev, changes, temps, start, now, tz)
            if not hourly:
                out[dev["id"]] = said("no hourly energy history yet")
                continue
            shift = heatnudge.kind_defaults(dev["kind"])[2]
            rate = absorption_rate(list(hourly.items())) if reading != "daily" else None
            # the finished days, as (clock-hour kWh, kWh, mean outdoor C)
            past = []
            for d in sorted({heatnudge.local_day(k, tz) for k in hourly}):
                if d >= today:
                    continue
                keys = heatnudge.day_keys(d, tz)
                ts = [temps.get(k) for k in keys]
                known = [t for t in ts if t is not None]
                tb = heatnudge.day_basis([t_basis.get(k, "unknown") for k in keys])
                if len(keys) != 24 or len(known) < (8 if tb == "sensor_night" else 18) or not any(k in hourly for k in keys):
                    continue
                e = [hourly.get(k, 0.0) for k in keys]
                tf = fcs.get(d.isoformat())
                card = heatnudge.scorecard_day(e, ts, target, dev["kind"], shift, rate, by_day.get(d, basis), tf, tb)
                past.append((e, sum(e), sum(known) / len(known), tb))
                if card is not None:
                    card_days[d.isoformat()] = heatnudge.keep_scored(card_days.get(d.isoformat()), card)
            state["days"][dev["id"]] = card_days = heatnudge.prune(card_days)
            # days whose sun hours had no reference say little about a day's mean: used only while there is nothing better
            past = [p for p in past if p[3] == "corrected"] or past
            history = [(kwh, tm) for _, kwh, tm, _ in past]
            forecasts = []
            for n in (0, 1):
                day = today + timedelta(days=n)
                keys = heatnudge.day_keys(day, tz)
                ts = [temps.get(k) for k in keys]
                known = [t for t in ts if t is not None]
                if not known:
                    forecasts.append(None)
                    continue
                tm = sum(known) / len(known)
                need, _ = heatnudge.day_need(history, tm)
                shape, _ = heatnudge.hour_shape([(e, t) for (e, _, t, _) in past], tm, [datetime.fromtimestamp(k, tz).hour for k in keys])
                forecasts.append(heatnudge.forecast_day(keys, ts, target, dev["kind"], need, shape, shift, rate,
                                                        [humidity.get(k) for k in keys] if humidity else None))
                # yesterday evening's forecast for tomorrow, kept to judge a real schedule against (hindsight is the other)
                iso = day.isoformat()
                if n == 1 and now.hour >= 18 and iso not in fcs and len(keys) == 24:
                    fcs[iso] = ts
            state["forecasts"][dev["id"]] = {k: fcs[k] for k in sorted(fcs)[-heatnudge.KEEP_FORECASTS:]}
            last = max(card_days) if card_days else None
            card = {**heatnudge.summarize(card_days), "last": ({"date": last, **card_days[last]} if last else None),
                    "recent": [{"date": k, **card_days[k]} for k in sorted(card_days)[-30:]]}
            out[dev["id"]] = heatnudge.publish(now, forecasts[0], forecasts[1], card, reading, target, dev["kind"],
                                               why=None if basis == "measured" else f"hours are {basis}: see the plan",
                                               temperature=tbasis())
        await self._heat_store.async_save({"generation": heatnudge.HEAT_GENERATION, "days": state["days"],
                                           "forecasts": state["forecasts"],
                                           "obs": {str(int(k)): round(v, 2) for k, v in state["obs"].items()}})
        return out

    async def _weather_reference(self, weather_entity: str, start: datetime, now: datetime,
                                 stored: Dict[float, float]) -> Dict[float, float]:
        """Hour key -> the weather entity's own temperature (what it observes now: the attribute of its
        state), from the recorder's state history (about ten days) over what was stored on earlier
        refreshes, so the reference outlives the recorder. {} when it cannot be read."""
        try:
            states = await get_instance(self.hass).async_add_executor_job(
                functools.partial(history.get_significant_states, self.hass, start, now, [weather_entity],
                                  include_start_time_state=True, significant_changes_only=False,
                                  minimal_response=False, no_attributes=False))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("weather history of %s unavailable: %s", weather_entity, exc)
            return dict(stored)
        points = []
        for st in states.get(weather_entity, []):
            t = st.attributes.get("temperature")
            if t is None:
                continue
            try:
                points.append((st.last_updated.timestamp(), _to_c(t, st.attributes.get("temperature_unit") or UnitOfTemperature.CELSIUS)))
            except (TypeError, ValueError, HomeAssistantError):
                continue
        n = int((floor_hour(now) - floor_hour(start)).total_seconds() // 3600) + 1
        keys = [b.timestamp() for b in hour_buckets(floor_hour(start), n)]
        return {**stored, **heatnudge.hourly_from_points(sorted(points), keys)}

    async def _spread_days(self, dev: dict, changes: List[Tuple[float, float]], temps: Dict[float, float],
                           start: datetime, now: datetime, tz) -> Tuple[Dict[float, float], str, Dict[date, str]]:
        """A device that reports once a day (heatnudge.classify_energy): each day's total over its
        hours - by the activity entity's time on when there is one, else by heating demand. The
        hours are then NOT measured, and the scorecard says so (basis) - per day: a day the activity
        entity has no history for (its states are kept about ten days) is modelled, whatever the others are."""
        daily = heatnudge.daily_from_lumps(changes, tz)
        active = await self._activity_changes(dev["activity_entity"], start, now) if dev["activity_entity"] else []
        basis = "activity" if active else "modelled"
        hourly: Dict[float, float] = {}
        by_day: Dict[date, str] = {}
        for d, kwh in daily.items():
            keys = heatnudge.day_keys(d, tz)
            w = heatnudge.active_fractions(active, keys, now.timestamp()) if active else []
            by_day[d] = "activity"
            if sum(w) <= 0:
                w = heatnudge.demand_weights([temps.get(k) for k in keys])
                by_day[d] = "modelled"
            hourly.update(zip(keys, heatnudge.spread_daily(kwh, w)))
        return hourly, basis, by_day

    async def _activity_changes(self, entity_id: str, start: datetime, end: datetime) -> List[Tuple[float, bool]]:
        """(epoch s, on) for an activity entity: a climate's hvac_action is heating, else a state of on / heating."""
        states = await get_instance(self.hass).async_add_executor_job(
            functools.partial(history.get_significant_states, self.hass, start, end, [entity_id],
                              include_start_time_state=True, significant_changes_only=False,
                              minimal_response=False, no_attributes=False))
        out = []
        for st in states.get(entity_id, []):
            action = st.attributes.get("hvac_action")
            on = action == "heating" if action is not None else st.state in ("on", "heating")
            out.append((st.last_updated.timestamp(), on))
        return sorted(out)

    async def _forecast_humidity(self, weather_entity: str, now: datetime) -> Dict[float, float]:
        """Hour key -> forecast relative humidity %, from the weather entity's hourly forecast
        when it carries one; {} otherwise (the frost flag is then simply never raised)."""
        try:
            resp = await self.hass.services.async_call(
                "weather", "get_forecasts", {"type": "hourly", "entity_id": weather_entity},
                blocking=True, return_response=True)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("hourly humidity from %s unavailable: %s", weather_entity, exc)
            return {}
        out: Dict[float, float] = {}
        for it in ((resp or {}).get(weather_entity) or {}).get("forecast") or []:
            t = it.get("datetime")
            t = dt_util.parse_datetime(t) if isinstance(t, str) else t
            if t is not None and it.get("humidity") is not None:
                out[floor_hour(dt_util.as_local(t)).timestamp()] = float(it["humidity"])
        return out

    @callback
    def async_replan(self) -> None:
        """Only the SOC planning again, on the last refresh's inputs and the options as they are
        now: a planning slider moved (number.py). Writes the listeners without touching the
        refresh schedule, so a slider dragged often cannot postpone the next refresh."""
        if self.data is None or self._plan_inputs is None:
            return
        try:
            plan = self._plan(*self._plan_inputs, site_options(self.hass, self.config_entry))
        except Exception:  # noqa: BLE001 - the last readings stand
            _LOGGER.exception("SOC planning failed; keeping its last readings")
            return
        self.data = replace(self.data, plan=plan)
        self.async_update_listeners()

    def _plan(self, site: SiteModel, now: datetime, cons_fc: Forecast, device_fc: Dict[str, Forecast],
              pv: Dict[float, float], pv_raw: Dict[float, float], soc: Optional[float],
              opts) -> Dict[str, Optional[dict]]:
        """The three SOC planning readings (insights/planning.py) from the
        house forecast and the dashboard's sun forecast. One that cannot be
        read this time - an hour of the horizon is missing - keeps its last
        reading, and says since when (``held_since``)."""
        use = {t.timestamp(): v for t, v in cons_fc.hourly}
        hourly = lambda s: {t.timestamp(): v for t, v in device_fc[s].hourly}  # noqa: E731
        spread_ids = [s for s in opts.get(CONF_PLAN_SPREAD) or [] if s in device_fc]
        # each number on the house less its own left-out loads (the owner, 2026-12-11: chargers out of
        # the Max SOC by default); a load left out is not also spread in
        out_of = {"target": [s for s in opts.get(CONF_PLAN_EXCLUDE_MAX) or [] if s in device_fc],
                  "minimum": [s for s in opts.get(CONF_PLAN_EXCLUDE_MIN) or [] if s in device_fc], "excess": []}
        use_for = {n: spread_evenly(leave_out(use, [hourly(s) for s in ids]),
                                    [hourly(s) for s in spread_ids if s not in ids]) for n, ids in out_of.items()}
        get = lambda key: opts.get(key, PLAN_DEFAULTS[key])  # noqa: E731
        weights = {}
        for n in PLAN_SENSORS:
            full_h, derate = PLAN_WEIGHTS[n]
            weights[n] = tuple((opts.get(plan_key(n, side, "full_hours"), full_h), opts.get(plan_key(n, side, "derate"), derate))
                               for side in ("consumption", "production"))
        full = _read_number(self.hass, [opts.get(CONF_PLAN_FULL_SOC_ENTITY)]) if opts.get(CONF_PLAN_FULL_SOC_ENTITY) else None
        cfg = {"days": get(CONF_PLAN_DAYS), "production_scale": get(CONF_PLAN_PRODUCTION_SCALE),
               "consumption_scale": get(CONF_PLAN_CONSUMPTION_SCALE), "floor": get(CONF_PLAN_MINIMUM_FLOOR),
               "minimum_cap": bool(get(CONF_PLAN_MINIMUM_CAP)), "target_offset": get(CONF_PLAN_TARGET_OFFSET),
               "target_margin": get(CONF_PLAN_TARGET_MARGIN), "hold_above_minimum": bool(get(CONF_PLAN_HOLD_ABOVE_MINIMUM)),
               "export_limit": get(CONF_PLAN_EXPORT_LIMIT), "weights": weights}
        full_soc = full if full is not None else get(CONF_PLAN_FULL_SOC)
        # what the inverter's floor needs to re-plan the later hours (#7)
        self._plan_args = (use_for["excess"], pv, site.battery_capacity_kwh, full_soc, cfg, use_for)
        fresh = plan_all(now, use_for["excess"], pv, site.battery_capacity_kwh, soc, full_soc, cfg, use_for=use_for)
        label = lambda s: next((d.label for d in site.devices if d.energy == s), s)  # noqa: E731
        out: Dict[str, Optional[dict]] = {}
        for n, r in fresh.items():
            if r is not None:
                r["attributes"]["inputs"].update({"spread_evenly": [label(s) for s in spread_ids if s not in out_of[n]],
                                                  "left_out": [label(s) for s in out_of[n]]})
                self._plan_last[n] = {**r, "held_since": None}
            elif n in self._plan_last:
                last = self._plan_last[n]
                since = last.get("held_since") or now.isoformat()
                if now - dt_util.parse_datetime(since) > PLAN_HOLD_MAX:
                    del self._plan_last[n]       # an input broken for good must not serve a value for ever
                else:
                    self._plan_last[n] = {**last, "held_since": since}
            out[n] = self._plan_last.get(n)
        # when the forecast sun starts and stops: a function of the sun forecast alone,
        # not of the 120 hours or the pack the three readings above need
        starts, ends = sun_window(now, pv_raw, get(CONF_PLAN_PRODUCTION_SCALE), now.tzinfo)
        out["sun"] = {"starts": starts, "ends": ends} if starts else None
        # the lowest daylight hour of the house forecast, today and tomorrow: from the same two
        # inputs, but unknown is a valid answer here, so it is never held (no held_since)
        out["base"] = base_consumption(now, use, pv_raw, now.tzinfo)
        # when the pack is next full: read off the excess balance (held with it). A balance that never gets
        # there is an answer, not a missing input: the sensor reads unknown with the reason, and stays
        # unavailable only without a balance (Load Juggler's status took the old unavailable for a dropout)
        bal = (out.get("excess") or {}).get("attributes")
        if bal is None:
            out["full"] = None
        elif bal.get("full_at"):
            out["full"] = {"at": bal["full_at"]}
        else:
            out["full"] = {"at": None, "reason": "not full within the forecast",
                           "until_full_kwh": bal.get("until_full_kwh")}
        return out

    def _raw_entries(self, site: SiteModel) -> list:
        """The solar forecast entries the correction starts from: the options page's choice, else the
        dashboard's linked entries - never Load Insights itself, which may be the dashboard's forecast now."""
        opts = site_options(self.hass, self.config_entry) if self.config_entry else {}
        own = self.config_entry.entry_id if self.config_entry else None
        ids = opts.get(CONF_SOLAR_RAW_ENTRIES) or site.solar_forecast_entries or []
        entries = (self.hass.config_entries.async_get_entry(i) for i in ids if i != own)
        return [e for e in entries if e is not None]

    async def _entry_wh(self, entry) -> Dict[float, float]:
        """Hour key -> kWh from one forecast entry's Energy platform: the dashboard's dashed line, asked
        for the same way."""
        platforms = await async_get_energy_platforms(self.hass)
        if entry.domain not in platforms:
            return {}
        fc = await platforms[entry.domain](self.hass, entry.entry_id)
        out: Dict[float, float] = {}
        for iso, wh in ((fc or {}).get("wh_hours") or {}).items():
            t = dt_util.parse_datetime(iso)
            if t is not None:
                k = floor_hour(dt_util.as_local(t)).timestamp()
                out[k] = out.get(k, 0.0) + float(wh) / 1000.0
        return out

    async def _raw_arrays(self, site: SiteModel, now: datetime) -> List[snow.Array]:
        """One Array per raw forecast entry: its hourly kWh and its geometry (tilt = declination, compass
        azimuth, a multi-array entry's lists averaged; the options page's tilt and due south without)."""
        opts = site_options(self.hass, self.config_entry) if self.config_entry else {}
        out = []
        for entry in self._raw_entries(site):
            try:
                wh = await self._entry_wh(entry)
            except Exception as exc:  # noqa: BLE001 - one array missing must not take the others
                _LOGGER.debug("Solar forecast from %s failed: %s", entry.domain, exc)
                continue
            # past hours as last seen: a source that drops them after midnight (forecast.solar) must not cost the
            # measured check yesterday's evidence (snow.COVER_LOOKBACK_H). In memory: Open-Meteo keeps its past anyway.
            # ponytail: lost on restart, a Store if a dropping source ever matters across one
            cut = floor_hour(now).timestamp() - 3600 * (snow.COVER_LOOKBACK_H + 2)
            seen = {k: v for k, v in self._past_raw.get(entry.entry_id, {}).items() if k >= cut}
            seen.update(wh)
            self._past_raw[entry.entry_id] = seen
            wh = {**seen, **wh}
            if not wh:
                continue
            o = {**(entry.data or {}), **(entry.options or {})}
            tilt = _mean(o.get("declination"))
            azimuth = _mean(o.get("azimuth"))
            out.append(snow.Array(
                tilt if tilt is not None else float(opts.get(CONF_SOLAR_DEFAULT_TILT, SOLAR_DEFAULTS[CONF_SOLAR_DEFAULT_TILT])),
                azimuth if azimuth is not None else 180.0, wh))
        return out

    async def _fetch_weather(self, lat: float, lon: float, tilt: float, azimuth: float, days: int, tz_name: str) -> dict:
        """Open-Meteo's forecast API (free, no key): what the snow model needs, two weeks back to ``days`` ahead."""
        params = {"latitude": lat, "longitude": lon, "timezone": tz_name,
                  "hourly": "snowfall,snow_depth,temperature_2m,global_tilted_irradiance",
                  "tilt": tilt, "azimuth": azimuth - 180.0,          # Open-Meteo: 0 = south, compass - 180
                  "past_days": WEATHER_PAST_DAYS, "forecast_days": days}
        session = async_get_clientsession(self.hass)
        async with session.get("https://api.open-meteo.com/v1/forecast", params=params,
                               timeout=aiohttp.ClientTimeout(total=30)) as resp:
            resp.raise_for_status()
            return await resp.json()

    async def _weather(self, lat: float, lon: float, tilt: float, azimuth: float,
                       now: datetime) -> Tuple[Optional[snow.Weather], Optional[str]]:
        """The weather, fetched at most once an hour; a failed fetch keeps the last good one up to
        WEATHER_STALE_S, then (None, reason) and the raw forecast passes through."""
        key = (round(lat, 3), round(lon, 3), round(tilt, 1), round(azimuth, 1))
        cached = self._weather_cache.get(key)
        t = now.timestamp()
        if cached and t - cached[0] < WEATHER_TTL_S:
            return cached[1], None
        opts = site_options(self.hass, self.config_entry) if self.config_entry else {}
        days = min(16, int(opts.get(CONF_PLAN_DAYS, PLAN_DEFAULTS[CONF_PLAN_DAYS])) + 2)
        try:
            payload = await self._fetch_weather(lat, lon, tilt, azimuth, days, getattr(now.tzinfo, "key", "auto"))
            weather = snow.parse_open_meteo(payload, now.tzinfo)
            self._weather_cache[key] = (t, weather)
            self.weather_fetched = now.isoformat()
            return weather, None
        except Exception as exc:  # noqa: BLE001 - the forecast goes on without the correction
            _LOGGER.debug("Weather for the solar correction not fetched: %s", exc)
        if cached and t - cached[0] < WEATHER_STALE_S:
            return cached[1], None
        return None, "weather stale" if cached else "no weather"

    async def _state_changes(self, entity_id: str, start: datetime, end: datetime) -> List[Tuple[float, str]]:
        states = await get_instance(self.hass).async_add_executor_job(
            history.state_changes_during_period, self.hass, start, end, entity_id, True, False, None, True,
        )
        return [(st.last_updated.timestamp(), st.state) for st in states.get(entity_id, [])]

    async def _throttled_hours(self, entities: List[str], soc_history: tuple, full_soc: Optional[float],
                               now: datetime) -> Set[float]:
        """Hours the PV was (or may have been) limited, which the measured check never reads as snow: any
        moment of an hour with an MPPT out of ``mppt_active`` or the "PV limited" sensor on; without such
        entities, an hour the pack sat within THROTTLE_SOC_MARGIN points of full; else none."""
        out: Set[float] = set()
        if entities:
            start = now - timedelta(hours=snow.COVER_LOOKBACK_H + 2)
            for eid in entities:
                changes = sorted(await self._state_changes(eid, start, now))
                for i, (t, state) in enumerate(changes):
                    if state in ("off", "mppt_active", "unknown", "unavailable", ""):
                        continue
                    until = changes[i + 1][0] if i + 1 < len(changes) else now.timestamp()
                    h = floor_hour(datetime.fromtimestamp(t, now.tzinfo)).timestamp()
                    while h < until:
                        out.add(h)
                        h += 3600
            return out
        if full_soc is None:
            return out
        return {float(t) for t, v in soc_history if v is not None and v > full_soc - THROTTLE_SOC_MARGIN}

    async def _freeze_solar(self, solar: snow.Correction, now_key: float) -> Dict[float, float]:
        """Freeze this hour's corrected forecast (stored, saved only when an hour is added) and return
        what the Energy dashboard draws. Hours missed while Home Assistant was down fall back to raw."""
        if self._frozen is None:
            stored = await self._frozen_store.async_load() or {}
            self._frozen = {float(k): v for k, v in (stored.get("hours") or {}).items()}
        frozen = snow.freeze(self._frozen, solar.hourly_kwh, now_key)
        if now_key in frozen and now_key not in self._frozen:
            await self._frozen_store.async_save({"hours": {str(k): v for k, v in frozen.items()}})
        self._frozen = frozen
        return snow.dashboard_hours(solar, frozen, now_key)

    async def _solar_correction(self,site: SiteModel, now: datetime, measured: Dict[float, float],
                                soc_history: tuple, opts) -> snow.Correction:
        """The raw forecast with the snow cover and the measured check applied (insights/snow.py); the
        raw forecast passed through, with the reason, whenever it cannot be."""
        arrays = await self._raw_arrays(site, now)
        raw: Dict[float, float] = {}
        for a in arrays:
            for k, v in a.raw_kwh.items():
                raw[k] = raw.get(k, 0.0) + v

        def through(reason: str) -> snow.Correction:
            return snow.Correction(dict(raw), raw, {k: 0.0 for k in raw}, 1.0, None, 0, None, reason)
        if not arrays:
            return through("no raw forecast")
        if not opts.get(CONF_SOLAR_CORRECTION, SOLAR_DEFAULTS[CONF_SOLAR_CORRECTION]):
            return through("off")
        entries = self._raw_entries(site)
        if any((_mean((e.options or {}).get("max_snowcover_depth_cm")) or 0) > 0 for e in entries):
            # Open-Meteo Solar Forecast's own snow option (ground snow depth): correcting again would count it twice
            return through("a raw entry applies its own snow factor (max_snowcover_depth_cm)")
        lat, lon = self.hass.config.latitude, self.hass.config.longitude
        for e in entries:
            o = {**(e.data or {}), **(e.options or {})}
            try:
                lat, lon = float(o["latitude"]), float(o["longitude"])
                break
            except (KeyError, TypeError, ValueError):
                continue
        weather, why = await self._weather(lat, lon, arrays[0].tilt_deg, arrays[0].azimuth_deg, now)
        if weather is None:
            return through(why or "no weather")
        full = None
        if site.battery_soc:
            ent = opts.get(CONF_PLAN_FULL_SOC_ENTITY)
            full = _read_number(self.hass, [ent]) if ent else None
            full = full if full is not None else opts.get(CONF_PLAN_FULL_SOC, PLAN_DEFAULTS[CONF_PLAN_FULL_SOC])
        throttled = await self._throttled_hours(list(opts.get(CONF_SOLAR_LIMIT_ENTITIES) or []), soc_history, full, now)
        scale = opts.get(CONF_PLAN_PRODUCTION_SCALE, PLAN_DEFAULTS[CONF_PLAN_PRODUCTION_SCALE])
        return snow.correct(arrays, weather, measured, throttled, floor_hour(now).timestamp(), scale, lat, lon)

    async def _input_signal(self, eid: str, start: datetime, now: datetime,
                            horizon_keys: List[float]) -> Tuple[Optional[CalendarSignals], str]:
        """An attached entity as the fit takes it - its labelled history and
        the horizon's projected labels - and how it was read. None when it
        cannot take part yet."""
        raw = await self._input_history(eid, start, now)
        labels, kind = await self.hass.async_add_executor_job(label_history, raw)
        if not usable(labels):
            return None, (f"{kind} (too little history)" if kind in ("categorical", "banded") else kind)
        st = self.hass.states.get(eid)
        current = labels.get(max(labels)) if labels else None
        if st is not None and st.state not in ("unknown", "unavailable", ""):
            # the label the CURRENT state falls under, for the hold window
            current = (await self.hass.async_add_executor_job(
                label_history, {max(labels) if labels else 0.0: st.state}
            ))[0].get(max(labels) if labels else 0.0, current) if kind == "categorical" else current
        future = await self.hass.async_add_executor_job(project, labels, horizon_keys, now.tzinfo, current)
        merged = dict(labels)
        merged.update(future)
        return CalendarSignals.from_labels(eid, merged), kind

    async def _input_history(self, entity_id: str, start: datetime, end: datetime) -> Dict[float, object]:
        """hour key -> the entity's value in that hour. Hourly statistics when
        it has them (years of history), otherwise the recorder's raw states,
        taking the state that was in force at the top of each hour - which is
        what a schedule-like input needs and what the recorder can give for a
        sensor with no statistics."""
        out: Dict[float, object] = await self._hourly_means(entity_id, start)
        if out:
            return out
        states = await get_instance(self.hass).async_add_executor_job(
            history.state_changes_during_period, self.hass, start, end, entity_id, True, False, None, True,
        )
        changes = [(st.last_updated.timestamp(), st.state) for st in states.get(entity_id, [])
                   if st.state not in ("unknown", "unavailable", "")]
        changes.sort()
        if not changes:
            return {}
        i = 0
        current = changes[0][1]
        for b in hour_buckets(floor_hour(start), int((end - floor_hour(start)).total_seconds() // 3600) + 1):
            k = b.timestamp()
            while i < len(changes) and changes[i][0] <= k:
                current = changes[i][1]
                i += 1
            if k >= changes[0][0]:
                out[k] = current
        return out

    def _thermal_note(self, entry, text: str) -> None:
        """Say why a Load Juggler load has no thermal room - once per change of reason."""
        key, title = (entry.entry_id, entry.title) if entry is not None else ("", "all loads")
        if self._thermal_said.get(key) != text:
            self._thermal_said[key] = text
            _LOGGER.info("Thermal room for %s: %s", title, text)

    async def _thermal_rooms(self, site: SiteModel, series: Dict[str, list], now: datetime,
                             start: datetime, opts, outdoor: Dict[float, float],
                             outdoor_fc: Dict[float, float], sun: Dict[float, float],
                             sun_fc: Dict[float, float]) -> Dict[str, dict]:
        """The room of each dashboard device that a Load Juggler tank or heater thermostat
        runs, from kWh per degree (insights/thermal.py) and the thermostat's temperature
        now against its boost setpoint. A device gets an entry only when the figure is
        known; the others keep the history ceiling. The device is matched through the
        registry: the tank's power sensor (or its thermostat) and the dashboard's energy sensor sit on one
        device. ponytail: the temperature comes from the recorder's raw states, which keep
        about ten days, so a heater that runs rarely has few runs; persist the runs if that
        proves too few."""
        registry = er.async_get(self.hass)
        by_device = {}
        for d in site.devices:
            ent = registry.async_get(d.energy)
            if ent is not None and ent.device_id:
                by_device.setdefault(ent.device_id, d.energy)
        out: Dict[str, dict] = {}
        reasons: Dict[str, str] = {}
        self.thermal_reasons = reasons
        entries = self.hass.config_entries.async_entries(JUGGLER_DOMAIN)
        self._thermal_note(None, f"{len(entries)} Load Juggler entries, "
                                 f"{sum(1 for e in entries if e.data.get(JUGGLER_DEVICE_TYPE) in JUGGLER_THERMOSTAT_KINDS)} tanks, "
                                 f"{len(by_device)} dashboard devices on a registry device")
        for entry in entries:
            def conf(key, entry=entry):
                return entry.options.get(key, entry.data.get(key))
            kind_name = JUGGLER_THERMOSTAT_KINDS.get(entry.data.get(JUGGLER_DEVICE_TYPE))
            if kind_name is None:
                continue
            climate = conf(JUGGLER_CLIMATE)
            # the power sensor when the load has one, else the thermostat itself: a generic
            # thermostat sits on its heater's device
            sid = None
            for ref in (conf(JUGGLER_TANK_POWER), climate):
                ent = registry.async_get(ref) if ref else None
                sid = by_device.get(ent.device_id) if ent is not None else None
                if sid:
                    break
            state = self.hass.states.get(climate) if climate else None
            if sid is None or state is None:
                self._thermal_note(entry, "no dashboard device on the thermostat's or power sensor's device" if sid is None
                                   else "its thermostat has no state")
                continue

            def note(text, entry=entry, sid=sid):
                """Log the reason and keep it for the device's room sensor (INS-35: the log line
                alone was unreadable once HA 2026.11 dropped /api/error_log)."""
                self._thermal_note(entry, text)
                reasons[sid] = f"{reasons[sid]}; {text}" if sid in reasons else text
            temps = await self._hourly_attribute(climate, "current_temperature", start, now)
            try:
                current = float(state.attributes["current_temperature"])
            except (KeyError, TypeError, ValueError):
                # right after Home Assistant starts a thermostat has no temperature yet: its last
                # recorded hour stands in, or every restart cost the room figure an hour (INS-35)
                if not temps:
                    note("its thermostat reports no current temperature")
                    continue
                current = temps[max(temps)]
            boost = None
            for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
                if ent.domain == "number" and (ent.unique_id or "").endswith(JUGGLER_BOOST_SUFFIX):
                    boost = _read_number(self.hass, [ent.entity_id])
            boost = boost if boost is not None else conf(JUGGLER_BOOST_OPTION)
            try:
                boost = float(boost)
            except (TypeError, ValueError):
                note("no boost setpoint")
                continue
            energy = [(t.timestamp(), v) for t, v in series.get(sid, ()) if v is not None]
            kind = KINDS[kind_name]       # from the load's device type in Load Juggler
            if kind.name == "room":
                # a room's heat-loss model first (INS-24); its energy per degree below stays the fallback
                why: Dict[str, object] = {}
                targets = await self._hourly_attribute(climate, "temperature", start, now)
                saved = await self._room_store.async_load() or {}
                merged, m_temps, m_energy, m_outdoor, m_sun, m_targets = roommodel.merge_hours(
                    saved.get(sid, {}), temps, energy, outdoor, sun, targets, floor_hour(now).timestamp())
                await self._room_store.async_save({**saved, sid: merged})
                model = roommodel.fit(roommodel.hourly_rows(m_temps, m_energy, m_outdoor, m_sun or None),
                                      roommodel.quantum(m_temps), why)
                rate = absorption_rate(series.get(sid, ()))
                known = [k for k in outdoor if k <= now.timestamp()]
                if model is not None and rate and known:
                    t_out = outdoor[max(known)]
                    room = roommodel.room_to_absorb(model, current, boost, t_out, rate * 1000.0,
                                                    sun.get(floor_hour(now).timestamp()) if model.sun_gain is not None else None)
                    if room is not None:
                        modes = self._room_modes(entry, model, boost, rate, outdoor, outdoor_fc, sun, sun_fc,
                                                 registry, m_targets, m_temps, now)
                        note(f"room model: C {model.c_kwh_per_k:.2f} kWh/K, UA {model.ua_w_per_k:.0f} W/K, "
                                                  f"G {model.g_w:.0f} W from {model.hours} hours")
                        out[sid] = {"room": room, "source": "room_model", "kind": kind.name,
                                    "c_kwh_per_k": round(model.c_kwh_per_k, 3), "ua_w_per_k": round(model.ua_w_per_k, 1),
                                    "g_w": round(model.g_w), "sun_w_per_kw": None if model.sun_gain is None else round(model.sun_gain),
                                    "coast_hours": round(model.coast_hours, 1), "hours": model.hours,
                                    "heated_hours": model.heated, "residual_k": round(model.resid_k, 3),
                                    "temperature": current, "boost": boost, "modes": modes}
                        continue
                note(f"no room model ({why.get('reason') or 'no absorption rate or outdoor temperature'}); "
                                          "energy per degree instead")
            seen: Dict[str, int] = {}
            runs = heating_runs(energy, temps, seen, kind.allow_dips)
            learned = kwh_per_degree(runs, kind)
            if not learned:
                note(f"{len(runs)} clean heating runs in {len(temps)} hours of temperature, "
                                          f"{len(energy)} of energy; not enough or too uneven ({kind.name}); seen {seen}")
            room = room_from_thermal(learned[0], current, boost) if learned else None
            if learned and room is None:
                note(f"{learned[0]:.3f} kWh/K, but no room from {current} against boost {boost}")
            if room is not None:
                note(f"{learned[0]:.3f} kWh/K from {learned[2]} runs ({kind.name})")
                out[sid] = {"room": room, "kwh_per_degree": round(learned[0], 3),
                            "spread": round(learned[1], 2), "runs": learned[2], "kind": kind.name,
                            "temperature": current, "boost": boost}
        return out

    def _room_modes(self, entry, model, boost, rate, outdoor, outdoor_fc, sun, sun_fc, registry, targets, room_temps, now) -> Optional[dict]:
        """The room's energy today and tomorrow at each mode's setpoint (Load Juggler's away, normal
        and boost temperatures), and the expected figure: the base mode's (the load's operating mode: Freeze
        Protection is away, Normal and Solar Priority are normal) weighted against boost by the share of all
        hours at boost in the last week (roommodel.modes_figures). A mode is only a setpoint (INS-24, spec section 9)."""
        def number(suffix, option):
            value = None
            for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
                if ent.domain == "number" and (ent.unique_id or "").endswith(suffix):
                    value = _read_number(self.hass, [ent.entity_id])
            value = value if value is not None else entry.options.get(option, entry.data.get(option))
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
        setpoints = {"away": number(JUGGLER_AWAY_SUFFIX, JUGGLER_AWAY_OPTION),
                     "normal": number(JUGGLER_NORMAL_SUFFIX, JUGGLER_NORMAL_OPTION), "boost": boost}
        if any(v is None for v in setpoints.values()):
            return None
        tz = now.tzinfo
        today = datetime.combine(now.date(), datetime.min.time(), tzinfo=tz)
        days = [(today.timestamp(), (today + timedelta(days=1)).timestamp()),
                ((today + timedelta(days=1)).timestamp(), (today + timedelta(days=2)).timestamp())]
        # today starts from the room's temperature at midnight (above its setpoint it coasts first); tomorrow's is unknown
        t_start = [room_temps.get(today.timestamp()), None]
        return roommodel.modes_figures(model, setpoints, rate * 1000.0, outdoor, outdoor_fc, sun, sun_fc, targets,
                                       days, floor_hour(now).timestamp(), self._operating_mode(entry, registry), t_start)

    def _operating_mode(self, entry, registry) -> Optional[str]:
        """The Load Juggler load's operating mode (its select.*_operating_mode entity), None when unreadable."""
        for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
            if ent.domain == "select" and (ent.unique_id or "").endswith(JUGGLER_MODE_SUFFIX):
                st = self.hass.states.get(ent.entity_id)
                return st.state if st is not None else None
        return None

    async def _hourly_attribute(self, entity_id: str, attribute: str, start: datetime,
                                end: datetime) -> Dict[float, float]:
        """hour key -> a numeric attribute of the entity as it stood at the top of that hour,
        from the recorder's raw states."""
        # every row, attribute-only updates included: state_changes_during_period keeps only the rows
        # where the state itself changed, and a thermostat's stays "heat" while its temperature moves
        states = await get_instance(self.hass).async_add_executor_job(
            functools.partial(history.get_significant_states, self.hass, start, end, [entity_id],
                              include_start_time_state=True, significant_changes_only=False,
                              minimal_response=False, no_attributes=False),
        )
        changes = []
        for st in states.get(entity_id, []):
            try:
                changes.append((st.last_updated.timestamp(), float(st.attributes[attribute])))
            except (KeyError, TypeError, ValueError):
                continue
        changes.sort()
        out: Dict[float, float] = {}
        i, current = 0, None
        for b in hour_buckets(floor_hour(start), int((end - floor_hour(start)).total_seconds() // 3600) + 1):
            k = b.timestamp()
            while i < len(changes) and changes[i][0] <= k:
                current = changes[i][1]
                i += 1
            if current is not None:
                out[k] = current
        return out

    async def _inverter_floor(self, now: datetime, keys: List[float], opts, plan) -> dict:
        """build_grid's floor arguments (#7): the floor SOC by hour (this part's own Max SOC: as it will read at
        each hour; any other entity: its value now), the peak-shaving limit by hour (last week's at the same
        hour, else now's), and the grid charging cap. {} without a floor entity."""
        floor_entity = opts.get(CONF_PLAN_SHAVE_FLOOR_ENTITY)
        if not floor_entity or not keys:
            return {}
        own = er.async_get(self.hass).async_get(floor_entity)
        if own is not None and own.unique_id == f"{self.config_entry.entry_id}_max_soc" and self._plan_args:
            current = (plan.get("target") or {}).get("value")
            use, pv, capacity, full_soc, cfg, use_for = self._plan_args
            floor = await self.hass.async_add_executor_job(functools.partial(
                max_soc_by_hour, keys, now.tzinfo, current, use, pv, capacity, full_soc, cfg, use_for))
        else:
            value = _read_number(self.hass, [floor_entity])
            floor = {k: value for k in keys} if value is not None else {}
        out: dict = {"floor": floor}
        limit_entity = opts.get(CONF_PLAN_SHAVE_LIMIT_ENTITY)
        if limit_entity:
            st = self.hass.states.get(limit_entity)
            scale = 1.0 if st is not None and str(st.attributes.get("unit_of_measurement", "")).lower() == "kw" else 0.001
            now_value = _read_number(self.hass, [limit_entity])
            rows = await get_instance(self.hass).async_add_executor_job(
                functools.partial(history.state_changes_during_period, self.hass, now - timedelta(days=8), now,
                                  limit_entity, no_attributes=True))
            changes = []
            for row in rows.get(limit_entity, ()):
                try:
                    changes.append((row.last_changed.timestamp(), float(row.state) * scale))
                except (TypeError, ValueError):
                    continue
            out["shave_kw"] = week_back(changes, keys, now.tzinfo,
                                        now_value * scale if now_value is not None else None)
        switch = opts.get(CONF_PLAN_GRID_CHARGE_ENTITY)
        charging = (self.hass.states.is_state(switch, "on") if switch
                    else bool(opts.get(CONF_PLAN_GRID_CHARGE, False)))
        if charging:
            cap = opts.get(CONF_PLAN_GRID_CHARGE_MAX)
            out["grid_charge_kw"] = cap / 1000.0 if cap else float("inf")
        return out

    async def _soc_history(self, site: SiteModel, now: datetime, hours: int = 48) -> tuple:
        """((hour start, SOC %), ...) for the last ``hours`` hours: the first of the site's battery SOC sensors
        that has hourly statistics - what the Battery SOC forecast sensor draws as the actual line."""
        start = now - timedelta(hours=hours)
        for entity_id in site.battery_soc:
            means = await self._hourly_means(entity_id, start)
            if means:
                return tuple(sorted(means.items()))
        return ()

    async def _hourly_means(self, entity_id: str, start: datetime,
                            units: Optional[Dict[str, str]] = None) -> Dict[float, float]:
        """hour key -> the entity's hourly mean statistic since ``start``,
        in ``units`` where given."""
        rows = await get_instance(self.hass).async_add_executor_job(
            rec_stats.statistics_during_period,
            self.hass, start, None, {entity_id}, "hour", units, {"mean"},
        )
        return {float(r["start"]): float(r["mean"]) for r in rows.get(entity_id, []) if r.get("mean") is not None}

    async def _calendar_events(self, entity_id: str, start: datetime, end: datetime) -> List[tuple]:
        """(start_key, end_key, title) for every event of a calendar between
        ``start`` and ``end`` - PAST included, which is what lets a calendar
        be fitted rather than declared. All-day events span local midnights."""
        try:
            resp = await self.hass.services.async_call(
                "calendar", "get_events",
                {"entity_id": entity_id, "start_date_time": start.isoformat(), "end_date_time": end.isoformat()},
                blocking=True, return_response=True,
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Calendar %s could not be read: %s", entity_id, exc)
            return []
        out = []
        for ev in ((resp or {}).get(entity_id) or {}).get("events") or []:
            s_raw, e_raw = ev.get("start"), ev.get("end")
            if not s_raw or not e_raw:
                continue
            s_dt = dt_util.parse_datetime(s_raw) if isinstance(s_raw, str) and "T" in s_raw else None
            e_dt = dt_util.parse_datetime(e_raw) if isinstance(e_raw, str) and "T" in e_raw else None
            if s_dt is None:      # all-day: a date
                d = dt_util.parse_date(s_raw) if isinstance(s_raw, str) else s_raw
                s_dt = dt_util.start_of_local_day(d) if d else None
            if e_dt is None:
                d = dt_util.parse_date(e_raw) if isinstance(e_raw, str) else e_raw
                e_dt = dt_util.start_of_local_day(d) if d else None
            if s_dt is None or e_dt is None:
                continue
            out.append((dt_util.as_utc(s_dt).timestamp(), dt_util.as_utc(e_dt).timestamp(), ev.get("summary") or ""))
        return out

    async def _forecast_temperatures(self, weather_entity: str, now: datetime) -> Dict[float, float]:
        """Hour key -> forecast temperature in C over the horizon, from the
        weather entity's hourly forecast when it has one, else its daily one,
        interpolated onto every hour of the horizon. A provider that answers
        neither, or is unavailable, contributes nothing - the profile stands."""
        points = []
        state = self.hass.states.get(weather_entity)
        unit = (state.attributes.get("temperature_unit") if state else None) or UnitOfTemperature.CELSIUS
        for kind in ("hourly", "daily"):
            try:
                resp = await self.hass.services.async_call(
                    "weather", "get_forecasts", {"type": kind, "entity_id": weather_entity},
                    blocking=True, return_response=True,
                )
            except Exception as exc:  # noqa: BLE001  unsupported type, entity gone
                _LOGGER.debug("%s forecast from %s unavailable: %s", kind, weather_entity, exc)
                continue
            items = ((resp or {}).get(weather_entity) or {}).get("forecast") or []
            for it in items:
                t = it.get("datetime")
                if isinstance(t, str):
                    t = dt_util.parse_datetime(t)
                if t is None:
                    continue
                if kind == "daily":
                    # a day's low around 05:00 and high around 15:00 local
                    lo, hi = it.get("templow"), it.get("temperature")
                    day = dt_util.as_local(t).replace(hour=0, minute=0, second=0, microsecond=0)
                    if lo is not None:
                        points.append((day.replace(hour=5).timestamp(), _to_c(lo, unit)))
                    if hi is not None:
                        points.append((day.replace(hour=15).timestamp(), _to_c(hi, unit)))
                elif it.get("temperature") is not None:
                    points.append((t.timestamp(), _to_c(it["temperature"], unit)))
            if points:
                break
        if not points:
            return {}
        # the hourly forecast starts at the next hour: the entity's current reading stands for the hour under way
        try:
            current = _to_c(float(state.attributes["temperature"]), unit) if state else None
        except (KeyError, TypeError, ValueError):
            current = None
        points = with_current_point(points, current, floor_hour(now).timestamp())
        keys = [b.timestamp() for b in hour_buckets(floor_hour(now), HORIZON_HOURS)]
        return interpolate_hourly(points, keys)


def _mean(value) -> Optional[float]:
    """A number, or a list of numbers (a multi-array entry's option) averaged; None for anything else."""
    vals = value if isinstance(value, (list, tuple)) else [value]
    try:
        nums = [float(v) for v in vals if v is not None]
    except (TypeError, ValueError):
        return None
    return sum(nums) / len(nums) if nums else None


def _read_number(hass, entity_ids) -> Optional[float]:
    """The first readable numeric state among ``entity_ids``."""
    for eid in entity_ids or ():
        st = hass.states.get(eid)
        if st is None:
            continue
        try:
            return float(st.state)
        except (TypeError, ValueError):
            continue
    return None


def _battery_soc(hass, site, soc_history) -> Optional[float]:
    """The battery SOC now: the live sensor, else the last recorded hourly mean.

    The refresh at startup can run before the inverter's integration has loaded its SOC sensor
    (Sean's site, 2026-12-08: 4 s after setup), and that refresh then planned the whole first hour
    without the battery and raised battery_not_modelled."""
    soc = _read_number(hass, site.battery_soc)
    if soc is None and soc_history:
        soc = soc_history[-1][1]
    return soc


def _to_c(value, unit) -> float:
    return float(TemperatureConverter.convert(float(value), unit, UnitOfTemperature.CELSIUS))


# A device state entity in these domains is a NUMBER and nudges its next hours;
# anything else is a state, fitted like an attached input.
NUMERIC_STATE_DOMAINS = ("sensor", "input_number", "number")


def _rows_to_samples(rows: List[dict], tz) -> List[tuple]:
    """Recorder rows -> (local period start, kWh). ``start`` is an epoch float
    (StatisticsRow, every core this runs on)."""
    return [(datetime.fromtimestamp(r["start"], tz), float(r["change"])) for r in rows if r.get("change") is not None]
