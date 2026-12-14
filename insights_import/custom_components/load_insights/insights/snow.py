"""Snow on the panels: the cover model and the measured check.

The cover model follows pvlib ``snow.coverage_nrel`` (Marion et al. 2013):
an hour with at least ``SNOWFALL_THRESHOLD_CM`` of snowfall covers the array;
the cover slides off by ``SLIDING_COEFFICIENT * sin(tilt)`` per hour while
``temp_air > poa / SLIDE_M``; bare ground means bare panels.

Pure: no Home Assistant imports. Hour keys are local hour-start timestamps.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional, Sequence, Set, Tuple

SNOWFALL_THRESHOLD_CM = 1.0
DEPTH_THRESHOLD_M = 0.01
# Marion's slide per hour (x sin(tilt)). pvlib's default 0.197 cleared Home's panels ~5x too fast: 13 cm on
# 26 Nov stayed at 0 W through 3 Dec at 600-670 W/m2, and on 4 Dec production implied cover 0.64-0.89 all
# day where 0.197 slid it 0.88 -> 0.19. Swept on Home 4 Dec and Kozolec 25 Nov - 3 Dec (data/snow/,
# replay_home.py / koz_sweep.py): 0.02 the only value passing every Home view, Kozolec's summed error
# 119.1 -> 113.9 kWh, its 2 Dec replay unchanged (the owner, 2026-12-10). Learning it per site is a follow-up.
SLIDING_COEFFICIENT = 0.02
SLIDE_M = -80.0  # W/m2/C, Marion's sliding condition
# Clearing feeds on itself: bare cells take in the sun, warm the panel and loosen the snow left on it
# from below. The bare share x grows logistically, logit(x) rising by GROWTH x (poa - SUN_FLOOR) per
# hour, never slower than Marion's slide (which opens the first gap). Fitted at Kozolec: 2 Dec, hand-
# cleaned to ~11 % bare, went 0.11 -> 0.65 -> ~1 bare at 650 / 722 W/m2 (-4 C); 28 Nov - 1 Dec
# (peaks 250-314 W/m2) stayed covered. The floor sits between those (judgement within 314-498).
SUN_FLOOR_WM2 = 450.0
CLEAR_GROWTH = 0.0135  # per hour per W/m2 above the floor
BARE_SNAP = 0.99  # this bare counts as clear: the logistic never reaches 1 by itself


def _clear_step(cover: float, slide: float, poa: float) -> float:
    x = 1 - cover
    grown = x
    if 0 < x < 1 and poa > SUN_FLOOR_WM2:
        e = math.exp(CLEAR_GROWTH * (poa - SUN_FLOOR_WM2))
        grown = x * e / (1 - x + x * e)
    x = max(x + slide, grown)
    return 0.0 if x >= BARE_SNAP else 1 - x


@dataclass(frozen=True)
class Weather:
    snowfall_cm: Dict[float, float]
    snow_depth_m: Dict[float, float]
    temp_c: Dict[float, float]
    poa_wm2: Dict[float, float]


def parse_open_meteo(payload: dict, tz) -> Weather:
    """Open-Meteo forecast API ``hourly`` block -> Weather keyed by local hour start.

    Snowfall and irradiance are Open-Meteo's sum / mean over the PRECEDING hour, so the value
    labelled 12:00 is the hour that starts at 11:00 (Kozolec 3 Dec: GTI peaks at label 12, the
    panels in the 11:00 hour); snow depth and temperature are instants, kept at their label."""
    h = payload.get("hourly") or {}
    keys = [datetime.fromisoformat(t).replace(tzinfo=tz).timestamp() for t in h.get("time", [])]

    def col(name, shift=0):
        vals = h.get(name) or []
        return {k - shift: float(v) for k, v in zip(keys, vals) if v is not None}

    return Weather(
        snowfall_cm=col("snowfall", 3600),
        snow_depth_m=col("snow_depth"),
        temp_c=col("temperature_2m"),
        poa_wm2=col("global_tilted_irradiance", 3600),
    )


def cover_series(weather: Weather, tilt_deg: float, hours: Sequence[float],
                 start_cover: float = 0.0, hold: bool = False) -> Dict[float, float]:
    """Cover 0..1 per hour, walked in order from ``start_cover``.

    ``hold``: the panels measured inactive under snow, so no slide while fully covered; only bare ground
    clears them (the next measured check sees any output first)."""
    slide = SLIDING_COEFFICIENT * math.sin(math.radians(tilt_deg))
    cover = start_cover
    out: Dict[float, float] = {}
    for h in hours:
        fall = weather.snowfall_cm.get(h)
        depth = weather.snow_depth_m.get(h)
        temp = weather.temp_c.get(h)
        poa = weather.poa_wm2.get(h)
        if fall is not None and fall >= SNOWFALL_THRESHOLD_CM:
            cover = 1.0
        elif depth is not None and depth < DEPTH_THRESHOLD_M:
            cover = 0.0
        elif hold and cover >= 1:
            pass
        elif temp is not None and poa is not None and temp > poa / SLIDE_M:
            cover = _clear_step(cover, slide, poa)
        out[h] = cover
    return out


# --- measured check ---------------------------------------------------------

FADE_HOURS = 6
FACTOR_MIN = 0.3
FACTOR_MAX = 2.0            # with a clear-sky ceiling for the day (the owner, 2026-12-04)
FACTOR_MAX_UNBOUNDED = 1.3  # without one (no location, or too little measured history for k)
# The raw forecast misses the low-sun hours' shape (Kozolec 3 Dec: 08:00 forecast 0.19 kWh, made 2.98)
# while its midday level is near; so the check reads only hours forecast at least this share of the
# peak within 12 h either side. Backtest 25 Nov - 3 Dec (tests/snow_backtest.py): 3 Dec's 10:05
# factor 2.0 -> none (too few hours), later views 1.30 / 1.24 / 1.15 / 1.20; 0.25 and 0.40 alike.
WINDOW_PEAK_SHARE = 0.25
# Clear-sky ceiling: today's total never above K x the clear-sky plane-of-array energy, K (kWh per
# kWh/m2) the CS_PERCENTILE of measured / clear-sky over the last CS_LOOKBACK_DAYS. Seasonal: this
# simple clear-sky model reads low in winter (Kozolec k 7.3 in June, 12.5 in December), so 30 days.
CS_LOOKBACK_DAYS = 30
CS_PERCENTILE = 0.99
CS_MIN_POA = 0.2     # kWh/m2 in the hour: only hours with real sun fit K
CS_MIN_HOURS = 24
RESET_LOW = 0.3
RESET_HIGH = 0.8
CLEAR_COVER = 0.2
INACTIVE_RATIO = 0.02  # below this the panels made nothing: covered, held until they do
SNOW_LOOKBACK_H = 72
COVER_LOOKBACK_H = 24  # cover outlasts the night: the last daylight hours, even yesterday's


@dataclass(frozen=True)
class Array:
    tilt_deg: float
    azimuth_deg: float
    raw_kwh: Dict[float, float]


@dataclass(frozen=True)
class Correction:
    hourly_kwh: Dict[float, float]
    raw_kwh: Dict[float, float]
    cover: Dict[float, float]
    factor: float
    ratio: Optional[float]
    window_hours: int
    cover_reset: Optional[str]
    reason: Optional[str]
    ceiling_kwh: Optional[float] = None   # today's clear-sky ceiling, on the raw footing


def clear_poa(ts: float, lat: float, lon: float, tilt_deg: float, azimuth_deg: float) -> float:
    """Clear-sky plane-of-array W/m2 at the instant ``ts`` (UTC seconds): NOAA sun position, Meinel's
    beam 1367 x 0.7^(AM^0.678), sky diffuse 0.1 x beam, isotropic sky, ground albedo 0.2. Crude on
    purpose; K absorbs its level, ``CS_LOOKBACK_DAYS`` its season. ``azimuth_deg`` compass (180 south)."""
    n = datetime.fromtimestamp(ts, tz=timezone.utc).timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1 + ((ts % 86400) / 3600 - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    ha = math.radians(((ts % 86400) / 60 + eqt + 4 * lon) / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    if cz <= 0.02:
        return 0.0
    zen = math.acos(cz)
    sun_az = math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(decl) * math.cos(la)) + math.pi
    am = 1 / (cz + 0.50572 * (96.07995 - math.degrees(zen)) ** -1.6364)
    dni = 1367 * 0.7 ** (am ** 0.678)
    dhi = 0.1 * dni
    t, a = math.radians(tilt_deg), math.radians(azimuth_deg)
    cos_aoi = cz * math.cos(t) + math.sin(zen) * math.sin(t) * math.cos(sun_az - a)
    return max(0.0, dni * cos_aoi) + dhi * (1 + math.cos(t)) / 2 + 0.2 * (dni * cz + dhi) * (1 - math.cos(t)) / 2


def hour_clear_kwh_m2(h: float, lat: float, lon: float, tilt_deg: float, azimuth_deg: float) -> float:
    """Clear-sky plane-of-array energy over the hour starting at ``h``, kWh/m2 (four samples)."""
    return sum(clear_poa(h + 450 + 900 * i, lat, lon, tilt_deg, azimuth_deg) for i in range(4)) / 4000


def site_k(measured_kwh: Dict[float, float], clear: Dict[float, float], now_key: float) -> Optional[float]:
    """kWh per clear-sky kWh/m2 the array makes at its best: the ``CS_PERCENTILE`` of measured / clear
    over the last ``CS_LOOKBACK_DAYS``, hours with at least ``CS_MIN_POA``; None under ``CS_MIN_HOURS``."""
    since = now_key - CS_LOOKBACK_DAYS * 86400
    r = sorted(v / clear[h] for h, v in measured_kwh.items()
               if since <= h < now_key and clear.get(h, 0.0) >= CS_MIN_POA)
    return r[int(CS_PERCENTILE * (len(r) - 1))] if len(r) >= CS_MIN_HOURS else None


def daylight(clear: Dict[float, float], now_key: float) -> Tuple[list, list]:
    """The current (or, at night, the coming) daylight span by the clear sky: its hours before
    ``now_key`` and from ``now_key`` on. Time-zone free: a day is where the sun is up."""
    before, h = [], now_key - 3600
    while clear.get(h, 0.0) > 0:
        before.append(h)
        h -= 3600
    after, h = [], now_key
    # the hour after sunset still has today's span behind it: no coming span then
    while h < now_key + 24 * 3600 and not ((after or before) and clear.get(h, 0.0) <= 0):
        if clear.get(h, 0.0) > 0:
            after.append(h)
        h += 3600
    return before, after


def _shoulders_out(forecast: Dict[float, float]) -> Dict[float, float]:
    """The hours forecast at least ``WINDOW_PEAK_SHARE`` of the peak within 12 h either side."""
    return {h: v for h, v in forecast.items()
            if v >= WINDOW_PEAK_SHARE * max(forecast.get(h + 3600 * i, 0.0) for i in range(-12, 13))}


def _window(measured_kwh, forecast_kwh, throttled, now_key, window, floor_kwh, lookback_h):
    """The last ``window`` usable hours before ``now_key``, at most ``lookback_h`` back."""
    used = []
    for i in range(1, lookback_h + 1):
        h = now_key - 3600 * i
        if forecast_kwh.get(h, 0.0) < floor_kwh or measured_kwh.get(h) is None or h in throttled:
            continue
        used.append(h)
        if len(used) == window:
            break
    return used


def measured_ratio(measured_kwh: Dict[float, float], forecast_kwh: Dict[float, float],
                   throttled: Set[float], now_key: float, window: int = 3,
                   floor_kwh: float = 0.05, lookback_h: int = FADE_HOURS) -> Tuple[Optional[float], int]:
    """Energy-weighted measured / forecast over the last ``window`` usable hours.

    Usable: before ``now_key``, at most ``lookback_h`` back, forecast >=
    ``floor_kwh``, measured known, not throttled. None with fewer than 2.
    """
    used = _window(measured_kwh, forecast_kwh, throttled, now_key, window, floor_kwh, lookback_h)
    if len(used) < 2:
        return None, 0
    return sum(measured_kwh[h] for h in used) / sum(forecast_kwh[h] for h in used), len(used)


def _sum(dicts: Sequence[Dict[float, float]]) -> Dict[float, float]:
    out: Dict[float, float] = {}
    for d in dicts:
        for h, v in d.items():
            out[h] = out.get(h, 0.0) + v
    return out


def correct(arrays: Sequence[Array], weather: Optional[Weather], measured_kwh: Dict[float, float],
            throttled: Set[float], now_key: float, scale: float = 1.0,
            lat: Optional[float] = None, lon: Optional[float] = None) -> Correction:
    """Raw forecast x (1 - snow cover) x fading conditions factor, per array, summed.

    ``hourly_kwh`` stays before ``production_scale``; ``scale`` only puts the
    measured check on the same footing as the planner. With ``lat`` / ``lon`` and
    enough measured history the factor may reach ``FACTOR_MAX`` under today's
    clear-sky ceiling; otherwise it stops at ``FACTOR_MAX_UNBOUNDED``.
    """
    raw = _sum([a.raw_kwh for a in arrays])
    if not arrays or weather is None:
        return Correction(dict(raw), raw, {h: 0.0 for h in raw}, 1.0, None, 0, None,
                          "no raw forecast" if not arrays else "no weather")
    hours = sorted(set(raw) | set(weather.snowfall_cm))
    covers = [cover_series(weather, a.tilt_deg, hours) for a in arrays]

    def modelled(cs):
        return _sum([{h: v * (1 - c[h]) for h, v in a.raw_kwh.items()} for a, c in zip(arrays, cs)])

    scaled_raw = _shoulders_out({h: v * scale for h, v in raw.items()})
    ceiling, clear, k = None, {}, None
    if lat is not None and lon is not None and scale > 0:
        g = arrays[0]
        clear = {h: hour_clear_kwh_m2(h, lat, lon, g.tilt_deg, g.azimuth_deg)
                 for h in set(measured_kwh) | {now_key + 3600 * i for i in range(-24, 25)}}
        k = site_k({h: v / scale for h, v in measured_kwh.items()}, clear, now_key)
    cap = FACTOR_MAX if k is not None else FACTOR_MAX_UNBOUNDED
    ratio, n = measured_ratio(measured_kwh, scaled_raw, throttled, now_key, lookback_h=COVER_LOOKBACK_H)
    reset, factor = None, 1.0
    if ratio is not None:
        mod = modelled(covers)
        win = _window(measured_kwh, scaled_raw, throttled, now_key, 3, 0.05, COVER_LOOKBACK_H)
        cover_now = 1 - sum(mod.get(h, 0.0) * scale for h in win) / sum(scaled_raw[h] for h in win)
        snow_about = weather.snow_depth_m.get(now_key, 0.0) >= DEPTH_THRESHOLD_M or any(
            weather.snowfall_cm.get(now_key - 3600 * i, 0.0) > 0 for i in range(1, SNOW_LOOKBACK_H + 1))
        start = None
        if cover_now < CLEAR_COVER and ratio < RESET_LOW and snow_about:
            reset, start = "covered", 1 - ratio
        elif cover_now > CLEAR_COVER and ratio > RESET_HIGH:
            reset, start = "cleared", 0.0
        elif cover_now > CLEAR_COVER:
            # the model says covered and the panels say how much: trust the panels
            reset, start = "covered", 1 - ratio
        if start is not None:
            hold = reset == "covered" and ratio < INACTIVE_RATIO
            start = 1.0 if hold else start
            ahead = [h for h in hours if h > now_key]
            covers = [{**{h: c[h] for h in hours if h < now_key}, now_key: start,
                       **cover_series(weather, a.tilt_deg, ahead, start, hold)} for a, c in zip(arrays, covers)]
            factor = ratio / (1 - start) if start < 1 else 1.0
        else:
            f, _ = measured_ratio(measured_kwh, _shoulders_out({h: v * scale for h, v in mod.items()}),
                                  throttled, now_key)
            factor = f if f is not None else 1.0
        factor = min(cap, max(FACTOR_MIN, factor))

    mod = modelled(covers)
    out = {}
    for h, v in mod.items():
        ahead = (h - now_key) / 3600
        if ahead >= 0:
            out[h] = v * (1 + (factor - 1) * max(0.0, 1 - ahead / FADE_HOURS))
        else:   # an hour that is over: what came in, back on the raw footing
            out[h] = measured_kwh[h] / scale if h in measured_kwh and scale > 0 else v
    if k is not None:
        before, after = daylight(clear, now_key)
        ceiling = k * sum(clear[h] for h in before + after)
        if factor > 1:
            # the day (in so far + rest) never above the ceiling; it only limits the scale-up
            so_far = sum(out.get(h, 0.0) for h in before)
            base = sum(mod.get(h, 0.0) for h in after)
            up = sum(out.get(h, 0.0) for h in after)
            room = max(base, ceiling - so_far)
            if up > room:
                cut = (room - base) / (up - base)
                for h in after:
                    if h in out:
                        out[h] = mod[h] + (out[h] - mod[h]) * cut
    cover = {}
    for h in raw:
        tot = raw[h]
        if h < now_key and h in measured_kwh and tot * scale >= 0.05:
            # an hour that is over: the cover its production implies, not the model's guess
            cover[h] = min(1.0, max(0.0, 1 - measured_kwh[h] / (tot * scale)))
            continue
        cover[h] = (sum(a.raw_kwh.get(h, 0.0) * c.get(h, 0.0) for a, c in zip(arrays, covers)) / tot
                    if tot else sum(c.get(h, 0.0) for c in covers) / len(covers))
    return Correction(out, raw, cover, factor, ratio, n, reset, None, ceiling)


FROZEN_KEEP_H = 24 * 400   # a year of hours for the Energy dashboard's past days, and a little over


def freeze(frozen: Dict[float, float], hourly_kwh: Dict[float, float], now_key: float,
           keep_h: int = FROZEN_KEEP_H) -> Dict[float, float]:
    """Each hour's corrected forecast as it stood at the first pass in that hour; later passes keep it."""
    out = {h: v for h, v in frozen.items() if h >= now_key - keep_h * 3600}
    if now_key not in out and now_key in hourly_kwh:
        out[now_key] = hourly_kwh[now_key]
    return out


def dashboard_hours(corr: Correction, frozen: Dict[float, float], now_key: float) -> Dict[float, float]:
    """What the Energy dashboard draws: a past hour's forecast as it stood (frozen; the raw forecast
    for an hour never frozen), never the production that ``hourly_kwh`` carries for it; now onwards
    the live correction."""
    past = {**{h: v for h, v in corr.raw_kwh.items() if h < now_key},
            **{h: v for h, v in frozen.items() if h < now_key}}
    return {**past, **{h: v for h, v in corr.hourly_kwh.items() if h >= now_key}}
