"""Diagnostics: every fit, every signal and the whole library in one file.

Home Assistant puts a **Download diagnostics** button on the config entry and
on each of its devices. Downloading gives the same dump either way.

What is in it, and why:

* ``config`` - the entry's data and options verbatim: which meter, which
  inputs, which calendars, which device state sensors. Reproducing a report
  otherwise means a screenshot of every options page.
* ``site`` - what the Energy dashboard told us: the sources, the devices and
  how they nest. Half of what this integration does follows from it.
* ``forecasts`` - for the site, the remainder and each device: how much
  history the fit saw, the level correction, the temperature response, every
  signal's fitted factors, the nowcast, and the first hours of the horizon.
  This is the part that answers "why is it predicting that".
* ``scoring`` - the settled errors per lead, so an accuracy complaint can be
  checked rather than discussed.
* ``detection`` - each meter's baselines and noise floors, the pair
  library with its locations, and the recent sessions.

Nothing is redacted: this integration stores entity ids, statistic ids and
setpoints, and no credentials or tokens. Entity ids do carry whatever names
the devices were given, which is worth knowing before posting a dump
somewhere public.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .coordinator import InsightsCoordinator, InsightsData
from .detection import DetectionRunner, loaded
from .insights.detect import describe_location, edge_story, lag_window, location_confidence, most_specific

HORIZON_SAMPLE = 24        # hours of the horizon worth dumping; the rest is more of the same
_MAX_DEPTH = 6


def _jsonable(value: Any, depth: int = 0) -> Any:
    """Whatever the diagnostics store can serialise, and nothing that hangs."""
    if depth > _MAX_DEPTH:
        return repr(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return _jsonable(asdict(value), depth + 1)
    if isinstance(value, dict):
        return {str(k): _jsonable(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v, depth + 1) for v in value]
    return repr(value)


def _forecast(fc, name: str) -> dict:
    return {
        "series": name,
        "hours_fitted": fc.sample_count,
        "weeks_of_data": round(fc.span_weeks, 2),
        "level_correction": round(fc.level, 4),
        "next_hour_w": None if fc.next_hour_w is None else round(fc.next_hour_w),
        "today_kwh": round(fc.today_kwh, 3),
        "tomorrow_kwh": round(fc.tomorrow_kwh, 3),
        "temperature": _jsonable(fc.temperature),
        "hours_with_forecast_temperature": fc.hours_with_forecast_temperature,
        "signals": [
            {
                "entity": m.entity,
                "engaged": m.engaged,
                "existence": _jsonable(m.existence),
                "titles": {t: _jsonable(f) for t, f in m.titles.items()},
            }
            for m in fc.calendars
        ],
        "nowcast": _jsonable(fc.nowcast),
        "nowcast_deltas": [round(x, 4) for x in fc.nowcast_deltas],
        "horizon": [
            {"period_start": t.isoformat(), "kwh": round(v, 4),
             "p10": round(b[0], 4), "p90": round(b[1], 4)}
            for (t, v), b in list(zip(fc.hourly, fc.bands))[:HORIZON_SAMPLE]
        ],
        "history": [{"period_start": t.isoformat(), "kwh": round(v, 4)} for t, v in fc.history],
    }


def _power_specs(specs) -> list:
    """Each PowerConfig as the dashboard states it, polarity spelled out."""
    return [
        {"rate": s.rate, "rate_inverted": s.rate_inverted,
         "rate_from": s.rate_from, "rate_to": s.rate_to,
         "polarity": s.polarity,
         "means": {1: "positive = import", -1: "positive = export"}.get(s.polarity, "not declared")}
        for s in specs
    ]

def _detection(runner) -> dict:
    """Detection's side of the picture - independent of the forecast."""
    det = runner.detector
    parents = runner.parents
    return {
        "enabled": runner.enabled,
        "config": _jsonable(runner.config),
        "meters": _jsonable(runner.submeters),
        "solar": _jsonable(runner.solar),     # what a cloud is checked against
        # false where the reading does not include the array at all, so
        # no step of it is ever put down to the sun
        "solar_shows_in_meter": dict(runner.pv_visible),
        "processed_until": _jsonable(runner.last_processed),
        "caught_up": runner.caught_up,
        "samples_read": runner.samples_read,
        "last_pass": dict(runner.last_pass),
        # how far behind its meters the grid is read, and which meter's lag sets it
        "horizon": runner.fleet.horizon_source(),
        "last_hourly_check": dict(runner.last_hourly_check),
        "input_cache_check": dict(runner.input_cache_check),
        # streaming: declared time less step time, the daily comparison with the recorder, the minute's work
        "step_latency": dict(runner.step_latency),
        "stream_audit": dict(runner.stream_audit),
        "last_minute": dict(runner.last_minute),
        "footprint": runner.fleet.footprint(),        # what the memory goes to, by count
        "reactive_from": dict(runner.reactive_from),
        # each one-figure inverter's phases on the grid meter's, learned from
        # its voltages (Fleet.inverter_map): Home's SE17K reads a <-> b
        "inverter_phases": {n: dict(m) for n, m in runner.fleet.inverter_phases.items()},
        "inverter_votes": {n: {c: {p: round(r, 2) for p, r in row.items()} for c, row in v.items()}
                           for n, v in runner.fleet.inverter_votes.items()},
        "phases": {p: {"baseline": st.baseline, "noise": st.noise, "level": st.level,
                       # the loads believed to be running, and what each
                       # is still drawing: an edge that never pairs off
                       # is the thing to look at when a load goes missing
                       "running": [{"since": _jsonable(o.since), "watts": round(o.watts),
                                    "levels": len(o.levels)} for o in st.open_edges]}
                   for p, st in det.phases.items()},
        "signatures": [
            {**_jsonable(pair.to_dict()),
             "location": most_specific(pair.locations, pair.count, parents),
             "where": describe_location(pair.locations, pair.count, parents, pair.phases),
             "where_confidence": location_confidence(pair.locations, pair.count, parents),
             "evidence": pair.evidence, "regular": pair.regular, "guess": pair.guess().to_dict(),
             "edge_story": edge_story(det.edges, pair)}
            for pair in sorted(det.pairs, key=lambda x: (-x.evidence, -x.count))
        ],
        "recent_sessions": det.recent[-60:],
        # the edge library: every kind of step the house meter takes, and
        # where each input's changes fall against them
        "edges": [e.to_dict() for e in det.edges],
        "lag_windows": {n: lag_window(h) for n, h in det.lag_hist.items()},
        # how each meter reports (PhaseState.on_change): the gaps it has been judged on, the class, and the
        # settings page's answer where there is one ("forced": true on change, false polled, null auto)
        "reporting": {name: {p: {"gaps": len(st.all_gaps), "change_driven": st.change_driven, "forced": st.forced,
                                 "on_change": st.on_change, "interval_s": st.interval, "latency_s": round(st.latency(), 1)}
                             for p, st in d.phases.items()}
                      for name, d in [("", det), *sorted(runner.fleet.subs.items())]},
        "submeter_signatures": {
            name: [_jsonable(s.to_dict()) for s in d.pairs]
            for name, d in runner.fleet.subs.items()
        },
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    """The whole picture, for a bug report or a question about a number."""
    rt = loaded(entry)
    coordinator: InsightsCoordinator | None = rt.coordinator if rt is not None else None
    runner: DetectionRunner | None = rt.runner if rt is not None else None
    data: InsightsData | None = coordinator.data if coordinator else None

    out: dict[str, Any] = {
        "config": {"data": dict(entry.data), "options": _jsonable(dict(entry.options)),
                   "version": entry.version, "minor_version": entry.minor_version},
    }
    if data is None:
        # Setup no longer waits for the first forecast (2026-09-29), so this
        # is the first minute after every reload; detection has its own state
        # and is dumped regardless.
        out["state"] = "no data yet - the first refresh has not completed"
        if runner is not None:
            out["detection"] = _detection(runner)
        return out

    site = data.site
    out["site"] = {
        "grid_import": list(site.grid_import), "grid_export": list(site.grid_export),
        # The POWER config too, polarity included: whether a meter reports
        # export as positive decides whether the house is the grid reading
        # plus the inverter or minus it, and a dump that leaves it out
        # cannot answer the question (2026-09-18).
        "grid_power": _power_specs(site.grid_power),
        "solar": list(site.solar), "solar_power": list(site.solar_power),
        "solar_forecast_entries": list(site.solar_forecast_entries),
        "battery_in": list(site.battery_in), "battery_out": list(site.battery_out),
        "battery_power": _power_specs(site.battery_power),
        "battery_soc": list(site.battery_soc), "battery_capacity_kwh": site.battery_capacity_kwh,
        "devices": [
            {"statistic_id": d.energy, "name": d.name, "power": d.power, "included_in": d.included_in}
            for d in site.devices
        ],
        "remainder_devices": [d.energy for d in site.remainder_devices()],
        "remainder_complete_since": _jsonable(data.remainder_complete_since),
        "devices_without_statistics": list(data.devices_without_statistics),
    }
    out["computed_at"] = data.computed_at.isoformat()
    out["holidays"] = {"modelled": data.holidays_known, "in_horizon": list(data.holidays_in_horizon)}
    out["inputs"] = {
        "weather_entity": data.weather_entity,
        "temperature_entity": data.temperature_entity,
        "temperature_history_hours": data.temperature_history_hours,
        "temperature_forecast_hours": data.temperature_forecast_hours,
        "temperature_basis": data.temperature_basis,
        "calendars": list(data.calendar_entities),
        "attached_entities": list(data.input_entities),
        "how_each_was_read": _jsonable(data.input_kinds),
    }
    out["forecasts"] = [_forecast(data.consumption, "consumption")]
    if data.remainder is not None:
        out["forecasts"].append(_forecast(data.remainder, "remainder"))
    out["forecasts"] += [_forecast(fc, sid) for sid, fc in (data.devices or {}).items()]
    # the house series fitted on its own, and each meter's own part: compare them with the built forecasts above
    if data.consumption_fitted is not None:
        out["forecasts"].append(_forecast(data.consumption_fitted, "consumption_fitted"))
    out["forecasts"] += [_forecast(fc, f"own:{sid}") for sid, fc in (data.own_parts or {}).items()]
    out["grid"] = _jsonable(data.grid) if data.grid else None
    out["scoring"] = {
        key: {"errors": {str(lead): len(rows) for lead, rows in led.errors.items()},
              "pending": {str(lead): len(p) for lead, p in led.pending.items()},
              "metrics": {str(lead): led.metrics(data.computed_at, lead) for lead in led.errors},
              "band_coverage": led.coverage(data.computed_at),
              "last_day": led.last_day()}
        for key, led in (data.ledgers or {}).items()
    }

    if runner is not None:
        out["detection"] = _detection(runner)
    return out
