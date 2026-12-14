"""Backtest the measured check's scale-up over every day Kozolec's recorder still holds (bench, not a test).

    python3 tests/snow_backtest.py fetch --start 2026-11-25 --end 2026-12-03
    python3 tests/snow_backtest.py run   --start 2026-11-25 --end 2026-12-03

``fetch`` stores data/snow/backtest-<start>-<end>-kozolec.json: both arrays' forecast rows
(``wh_period`` at every update), the MPPTs' yield / mode history, the battery-limited flag,
Open-Meteo's historical-forecast weather, and the daily yield from long-term statistics
(for the "best day within +-BOUND_DAYS" ceiling).

``run`` views each day at 09:05 .. 15:05 and compares the rest of the day, corrected, with
what came in, for the variants in ``VARIANTS`` (cap, fade "6h" / to sunset, day ceiling, gate,
floor): "now" is the code as built (cap 1.3, fading over 6 h). Ceilings: "hist" the best day
within +-BOUND_DAYS before the date; "cs" clear-sky POA (``clear_poa``) x the site's k, the 99th
percentile of measured kWh per clear-sky kWh/m2 over the 30 days before (``site_k``). Either only
limits a scale-up, never below the uncorrected rest. Floor: the factor re-measured over window hours
whose raw forecast is at least that share of the day's peak hour. Hours the battery limited (MPPT
not tracking) undercount what the sun gave: a view with one in its rest of day counts under ``lim``.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import snow_replay as R  # noqa: E402

S, TZ, ROOT = R.S, R.TZ, R.ROOT
BOUND_DAYS = 14
VIEWS = range(9, 16)
ALL = bool(__import__("os").environ.get("ALL"))   # ALL=1: list every view, not only those scaled up


def _path(start, end):
    return ROOT / "data" / "snow" / f"backtest-{start}-{end}-kozolec.json"


def fetch(start, end):
    token = (ROOT / "data" / R.HOST).read_text().strip()
    d0 = datetime.fromisoformat(start).replace(tzinfo=TZ)
    d1 = min(datetime.fromisoformat(end).replace(tzinfo=TZ) + timedelta(days=1), datetime.now(TZ))
    rows = {}
    for name, eid in R.ARRAYS.items():
        rows[name] = [(r["last_updated"], r["attributes"].get("wh_period", {}))
                      for r in R._history(token, [eid], d0 - timedelta(days=1), d1, attrs=True)[0]]
    hist = R._history(token, R.YIELD + R.MODE + [R.LIMITED], d0 - timedelta(days=1), d1)
    hist = {rs[0]["entity_id"]: [(r["last_changed"], r["state"]) for r in rs] for rs in hist if rs}
    cfg = R._get(f"https://{R.HOST}/api/config", token)
    q = R.urllib.parse.urlencode({
        "latitude": cfg["latitude"], "longitude": cfg["longitude"], "timezone": "Europe/Ljubljana",
        "start_date": (d0 - timedelta(days=R.LOOKBACK_DAYS)).date().isoformat(), "end_date": d1.date().isoformat(),
        "hourly": "snowfall,snow_depth,temperature_2m,global_tilted_irradiance",
        "tilt": R.TILT, "azimuth": R.AZIMUTH - 180})
    weather = R._get(f"https://historical-forecast-api.open-meteo.com/v1/forecast?{q}")
    cmd = [{"type": "recorder/statistics_during_period", "period": "day", "types": ["change"],
            "start_time": (d0 - timedelta(days=400)).isoformat(), "end_time": d1.isoformat(),
            "statistic_ids": R.YIELD}]
    ws = subprocess.run(["node", "/Users/anzek/Projects/HA_Configs/tools/ws.mjs", "kozolec", "-"],
                        input=json.dumps(cmd), capture_output=True, text=True, check=True)
    daily = {}
    for sid, pts in json.loads(ws.stdout)[0]["result"].items():
        for p in pts:
            day = datetime.fromtimestamp(p["start"] / 1000, TZ).date().isoformat()
            daily[day] = daily.get(day, 0.0) + (p.get("change") or 0.0)
    cmd[0]["period"] = "hour"
    ws = subprocess.run(["node", "/Users/anzek/Projects/HA_Configs/tools/ws.mjs", "kozolec", "-"],
                        input=json.dumps(cmd), capture_output=True, text=True, check=True)
    hourly = {}
    for sid, pts in json.loads(ws.stdout)[0]["result"].items():
        for p in pts:
            k = str(int(p["start"] / 1000))
            hourly[k] = hourly.get(k, 0.0) + max(0.0, p.get("change") or 0.0)
    out = {"start": start, "end": end, "fetched": datetime.now(TZ).isoformat(), "forecast": rows,
           "history": hist, "weather": weather, "daily": daily, "hourly": hourly}
    _path(start, end).parent.mkdir(parents=True, exist_ok=True)
    _path(start, end).write_text(json.dumps(out))
    print(f"wrote {_path(start, end)}: {sum(len(r) for r in rows.values())} forecast rows, {len(daily)} daily totals")


def clear_poa(ts, lat, lon, tilt, az_compass):
    """Clear-sky plane-of-array W/m2 at UTC timestamp ts: NOAA-style sun position, Meinel's beam
    (1367 x 0.7^(AM^0.678)), sky diffuse 0.1 x beam on the horizontal, isotropic, ground albedo 0.2."""
    n = datetime.fromtimestamp(ts, tz=timezone.utc).timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1 + ((ts % 86400) / 3600 - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    tst = (ts % 86400) / 60 + eqt + 4 * lon          # true solar time, minutes
    ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    if cz <= 0.02:
        return 0.0
    zen = math.acos(cz)
    saz = math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(decl) * math.cos(la)) + math.pi  # compass
    am = 1 / (cz + 0.50572 * (96.07995 - math.degrees(zen)) ** -1.6364)
    dni = 1367 * 0.7 ** (am ** 0.678)
    dhi = 0.1 * dni
    ghi = dni * cz + dhi
    t, a = math.radians(tilt), math.radians(az_compass)
    aoi = math.cos(zen) * math.cos(t) + math.sin(zen) * math.sin(t) * math.cos(saz - a)
    return max(0.0, dni * aoi) + dhi * (1 + math.cos(t)) / 2 + 0.2 * ghi * (1 - math.cos(t)) / 2


def hour_poa(h, lat, lon):
    """Mean clear-sky POA over the local hour starting at h (kWh/m2), from four samples."""
    return sum(clear_poa(h + 450 + 900 * i, lat, lon, R.TILT, R.AZIMUTH) for i in range(4)) / 4 / 1000


def site_k(hourly, lat, lon, before, days=30):
    """kWh per clear-sky kWh/m2: the 99th percentile of measured / clear-sky over the `days` before
    `before`, hours with clear-sky POA >= 0.2 kWh/m2 - the array's effective size, from its own yield.
    Seasonal: this crude clear-sky model reads low in winter (k 7.3 in June, 12.5 in December)."""
    r = sorted(v / p for k, v in hourly.items() if before - days * 86400 <= int(k) < before
               and (p := hour_poa(int(k), lat, lon)) >= 0.2)
    return r[int(0.99 * (len(r) - 1))] if r else None


def _forecast_at(rows, d0, t):
    """Each array's wh_period as it stood at t, yesterday's hours from yesterday's last row."""
    arrays = []
    for name, rs in rows.items():
        before = [w for ts, w in rs if datetime.fromisoformat(ts) < d0]
        seen = [w for ts, w in rs if datetime.fromisoformat(ts) <= t]
        arrays.append(S.Array(R.TILT, R.AZIMUTH, R._wh_to_kwh({**(before[-1] if before else {}), **(seen[-1] if seen else {})})))
    return arrays


# name: (cap, fade, ceiling, gate) - fade "6h" or "sunset"; ceiling None / "hist" / "cs";
# gate g: the factor may pass 1.3 only once its window's forecast holds >= g x the day's raw forecast
# floor p: the factor re-measured over window hours whose raw forecast is >= p x the day's peak hour
# (the raw forecast misses the low-sun hours' shape; those hours inflate a morning ratio)
VARIANTS = {
    "now": (1.3, "6h", None, 0.0, 0.0),
    "cap2": (2.0, "sunset", None, 0.0, 0.0),
    "c2cs": (2.0, "sunset", "cs", 0.0, 0.0),
    "c2cs_g20": (2.0, "sunset", "cs", 0.20, 0.0),
    "fl25_c13": (1.3, "6h", None, 0.0, 0.25),
    "fl25_c13s": (1.3, "sunset", None, 0.0, 0.25),
    "fl25_c2s": (2.0, "sunset", None, 0.0, 0.25),
    "fl25_c2scs": (2.0, "sunset", "cs", 0.0, 0.25),
    "fl40_c2scs": (2.0, "sunset", "cs", 0.0, 0.40),
}


def _variant(spec, c, now_key, day_end, so_far, ceilings, win_share, floored):
    """The rest of today (hours >= now_key) under the variant, from a correct() run with no cap and no fade."""
    cap, fade, ceiling, gate, floor = spec
    rest = sorted(h for h in c.hourly_kwh if now_key <= h < day_end)
    f_raw = c.factor
    mod = {h: c.hourly_kwh[h] / f_raw if f_raw else c.hourly_kwh[h] for h in rest}
    if floor and c.cover_reset is None:   # no cover reset: the factor is measured / modelled, re-measure it
        f_raw = floored.get(floor) or 1.0
    f = max(S.FACTOR_MIN, min(cap, f_raw))
    if f > 1.3 and win_share < gate:
        f = 1.3
    if fade == "6h":
        span = 6 * 3600
    else:
        lit = [h for h in rest if mod[h] > 0.005]
        span = (lit[-1] + 3600 - now_key) if lit else 3600
    out = {h: mod[h] * (1 + (f - 1) * max(0.0, 1 - (h - now_key) / span)) for h in rest}
    bound = ceilings.get(ceiling)
    if bound is not None and f > 1:
        base, up = sum(mod.values()), sum(out.values())
        room = max(base, bound - so_far)
        if up > room:
            k = (room - base) / (up - base)   # keep the shape, cut only the scale-up
            out = {h: mod[h] + (out[h] - mod[h]) * k for h in rest}
    return out


def run(start, end):
    data = json.loads(_path(start, end).read_text())
    weather = S.parse_open_meteo(data["weather"], TZ)
    lat, lon = data["weather"]["latitude"], data["weather"]["longitude"]
    built = (S.FACTOR_MAX, S.FACTOR_MAX_UNBOUNDED, S.FADE_HOURS, S.WINDOW_PEAK_SHARE)

    def bench_mode(on):   # on: correct() keeps the measured factor whole, unfloored; _variant shapes it
        S.FACTOR_MAX, S.FACTOR_MAX_UNBOUNDED, S.FADE_HOURS, S.WINDOW_PEAK_SHARE = (2.0, 2.0, 1e9, 0.0) if on else built
    bench_mode(True)
    names = list(VARIANTS) + ["live"]
    tot = {k: {n: 0.0 for n in names} for k in ("clean", "lim")}
    over = {n: 0.0 for n in names}   # summed overshoot only, all views: what holds the battery too low
    cnt = {"clean": 0, "lim": 0}
    day = datetime.fromisoformat(start).date()
    while day <= datetime.fromisoformat(end).date():
        d0 = datetime.combine(day, datetime.min.time(), TZ)
        day_end = (d0 + timedelta(days=1)).timestamp()
        actual = R._measured(data["history"], day_end)
        act_day = sum(v for h, v in actual.items() if d0.timestamp() <= h < day_end)
        near = [data["daily"][d] for d in data["daily"]
                if 0 < abs((datetime.fromisoformat(d).date() - day).days) <= BOUND_DAYS
                and datetime.fromisoformat(d).date() < day]   # what the live code could know that day
        k_site = site_k(data["hourly"], lat, lon, d0.timestamp())
        cs_day = sum(hour_poa(d0.timestamp() + 3600 * i, lat, lon) for i in range(24))
        ceilings = {"hist": max(near) if near else None, "cs": k_site * cs_day if k_site else None}
        lim_all = R._throttled(data["history"], day_end)
        print(f"{day} actual {act_day:5.1f} kWh | ceilings: best within +-{BOUND_DAYS} d {ceilings['hist'] or 0:5.1f},"
              f" clear-sky {ceilings['cs'] or 0:5.1f} (k {k_site:.2f} kWh per kWh/m2, clear POA {cs_day:.2f} kWh/m2)")
        for hh in VIEWS:
            t = d0.replace(hour=hh, minute=5)
            now_key = t.replace(minute=0).timestamp()
            meas = R._measured(data["history"], t.timestamp())
            thr = R._throttled(data["history"], t.timestamp())
            arrays = _forecast_at(data["forecast"], d0, t)
            c = S.correct(arrays, weather, meas, thr, now_key, R.SCALE)
            bench_mode(False)
            hist_meas = {float(k): v for k, v in data["hourly"].items() if float(k) < now_key}
            live = S.correct(arrays, weather, {**hist_meas, **meas}, thr, now_key, R.SCALE, lat, lon)
            bench_mode(True)
            raw_day = sum(v for h, v in c.raw_kwh.items() if d0.timestamp() <= h < day_end)
            win = S._window(meas, c.raw_kwh, thr, now_key, 3, 0.05, 6)
            win_share = sum(c.raw_kwh[h] for h in win) / raw_day if raw_day else 0.0
            peak = max((v for h, v in c.raw_kwh.items() if d0.timestamp() <= h < day_end), default=0.0)
            floored = {}
            for fl in {v[4] for v in VARIANTS.values() if v[4]}:
                fw = [h for h in S._window(meas, {h: v for h, v in c.raw_kwh.items() if v >= fl * peak},
                                           thr, now_key, 3, 0.05, 6)]
                floored[fl] = (sum(meas[h] for h in fw) / sum(c.raw_kwh[h] for h in fw)) if len(fw) >= 2 else None
            so_far = sum(v for h, v in actual.items() if d0.timestamp() <= h < now_key)
            act_rest = sum(v for h, v in actual.items() if now_key <= h < day_end)
            raw_rest = sum(v for h, v in c.raw_kwh.items() if now_key <= h < day_end)
            lim = any(now_key <= h < day_end for h in lim_all)
            kk = "lim" if lim else "clean"
            cnt[kk] += 1
            cells = []
            for n in names:
                v = (sum(x for h, x in live.hourly_kwh.items() if now_key <= h < day_end) if n == "live" else
                     sum(_variant(VARIANTS[n], c, now_key, day_end, so_far, ceilings, win_share, floored).values()))
                tot[kk][n] += abs(v - act_rest)
                over[n] += max(0.0, v - act_rest)
                cells.append(f"{v:5.1f}")
            if ALL or c.factor > 1.0 or live.factor > 1.0 or any((v or 1) > 1 for v in floored.values()):
                print(f"  {hh:02d}:05 factor {c.factor:4.2f} live {live.factor:4.2f} ceil {live.ceiling_kwh or 0:4.1f} floored {' '.join(f'{v:.2f}' if v else '-' for v in floored.values())} window {win_share:4.0%} raw {raw_rest:5.1f} actual {act_rest:5.1f}"
                      f"{' lim' if lim else '    '} | " + " ".join(f"{n}={v}" for n, v in zip(names, cells)))
        day += timedelta(days=1)
    print("\nviews with factor > 1 are listed; every view counts in the sums")
    for kk in ("clean", "lim"):
        print(f"{kk}: {cnt[kk]} views, summed |rest-of-day error| kWh")
        for n in names:
            print(f"   {n:11s} {tot[kk][n]:6.1f}")
    print("summed overshoot (forecast above actual), all views, kWh")
    for n in names:
        print(f"   {n:11s} {over[n]:6.1f}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["fetch", "run"])
    p.add_argument("--start", default="2026-11-25")
    p.add_argument("--end", default="2026-12-03")
    a = p.parse_args()
    fetch(a.start, a.end) if a.cmd == "fetch" else run(a.start, a.end)
