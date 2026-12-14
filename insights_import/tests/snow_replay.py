"""Replay the corrected solar forecast on a snowy day at Kozolec (bench, not a test).

    python3 tests/snow_replay.py fetch [--day 2026-12-02]
    python3 tests/snow_replay.py run   [--day 2026-12-02] [--at 10:40]

``fetch`` pulls, into data/snow/<day>-kozolec.json (gitignored): both Open-Meteo
Solar Forecast arrays' hourly ``wh_period`` as recorded at 00:05 and at the
``--at`` moment, both MPPTs' yield and operation-mode history, and Open-Meteo's
historical-forecast weather for the three days before through the day after.
The HA token is read from data/ha.kozolec.hlevcek.com (never the command line).

``run`` prints the raw, the corrected and the actual day for the midnight view
(snow model only, a reading) and the ``--at`` view (with the measured check):
PASS when the rest of the day's corrected forecast is within 30 % of actual.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import load  # noqa: E402

S = load("insights.snow")
ROOT = Path(__file__).resolve().parents[1]
HOST = "ha.kozolec.hlevcek.com"
TZ = ZoneInfo("Europe/Ljubljana")
# the two Open-Meteo Solar Forecast entries (options: declination 36, azimuth 174 compass)
ARRAYS = {"150/85": "sensor.energy_production_today", "150/70": "sensor.energy_production_today_2"}
TILT, AZIMUTH = 36.0, 174.0
YIELD = ["sensor.mppt_150_85_yield_today", "sensor.mppt_150_70_yield_today"]
MODE = ["sensor.mppt_150_85_mppt_operation_mode", "sensor.mppt_150_70_mppt_operation_mode"]
LIMITED = "binary_sensor.pv_limited_by_battery"
LOOKBACK_DAYS = 14  # snow that fell two weeks ago can still sit on the panels in a cold spell
SCALE = 1.0  # Kozolec's production_scale is left at 1 for the replay; the ratio is what is judged


def _get(url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        return json.load(r)


def _history(token, entities, start, end, attrs=False):
    q = urllib.parse.urlencode({"filter_entity_id": ",".join(entities), "end_time": end.isoformat(),
                                **({} if attrs else {"minimal_response": "", "no_attributes": ""})})
    return _get(f"https://{HOST}/api/history/period/{urllib.parse.quote(start.isoformat())}?{q}", token)


def _path(day):
    return ROOT / "data" / "snow" / f"{day}-kozolec.json"


def fetch(day, at):
    token = (ROOT / "data" / HOST).read_text().strip()
    d0 = datetime.fromisoformat(day).replace(tzinfo=TZ)
    end = min(d0 + timedelta(days=1), datetime.now(TZ))
    views = {"00:05": d0 + timedelta(minutes=5), at: d0.replace(hour=int(at[:2]), minute=int(at[3:]))}
    forecast = {}
    for name, eid in ARRAYS.items():
        rows = _history(token, [eid], d0 - timedelta(days=1), end, attrs=True)[0]
        # yesterday's own forecast as it stood at its end, so the check can compare yesterday's hours
        before = [r for r in rows if datetime.fromisoformat(r["last_updated"]) < d0]
        yesterday = before[-1]["attributes"].get("wh_period", {}) if before else {}
        for label, t in views.items():
            seen = [r for r in rows if datetime.fromisoformat(r["last_updated"]) <= t]
            forecast.setdefault(label, {})[name] = {**yesterday, **seen[-1]["attributes"].get("wh_period", {})}
    hist = _history(token, YIELD + MODE + [LIMITED], d0 - timedelta(days=1), end)
    hist = {rows[0]["entity_id"]: [(r["last_changed"], r["state"]) for r in rows] for rows in hist if rows}
    cfg = _get(f"https://{HOST}/api/config", token)
    q = urllib.parse.urlencode({
        "latitude": cfg["latitude"], "longitude": cfg["longitude"], "timezone": "Europe/Ljubljana",
        "start_date": (d0 - timedelta(days=LOOKBACK_DAYS)).date().isoformat(), "end_date": (d0 + timedelta(days=1)).date().isoformat(),
        "hourly": "snowfall,snow_depth,temperature_2m,global_tilted_irradiance",
        "tilt": TILT, "azimuth": AZIMUTH - 180})
    weather = _get(f"https://historical-forecast-api.open-meteo.com/v1/forecast?{q}")
    out = {"day": day, "fetched": datetime.now(TZ).isoformat(), "forecast": forecast, "history": hist, "weather": weather}
    _path(day).parent.mkdir(parents=True, exist_ok=True)
    _path(day).write_text(json.dumps(out))
    print(f"wrote {_path(day)}: views {list(forecast)}, history {sorted(hist)}, weather hours {len(weather['hourly']['time'])}")


def _hour(ts):
    t = datetime.fromisoformat(ts).astimezone(TZ)
    return t.replace(minute=0, second=0, microsecond=0).timestamp()


def _wh_to_kwh(wh_period):
    """wh_period {iso: Wh} (hourly or finer) -> {local hour key: kWh}."""
    out = {}
    for ts, wh in wh_period.items():
        h = _hour(ts)
        out[h] = out.get(h, 0.0) + float(wh) / 1000
    return out


def _measured(hist, upto):
    """Hourly kWh from the two daily yield counters (they reset at midnight)."""
    out = {}
    for eid in YIELD:
        last = None
        for ts, st in hist.get(eid, []):
            try:
                v = float(st)
            except ValueError:
                continue
            t = datetime.fromisoformat(ts).timestamp()
            if t > upto:
                break
            if last is not None and v >= last[1]:
                h = _hour(ts)
                out[h] = out.get(h, 0.0) + v - last[1]
            last = (t, v)
    return out


def _throttled(hist, upto):
    bad = set()
    for eid in MODE:
        for ts, st in hist.get(eid, []):
            if datetime.fromisoformat(ts).timestamp() <= upto and st not in ("mppt_active", "off", "unavailable", "unknown"):
                bad.add(_hour(ts))
    for ts, st in hist.get(LIMITED, []):
        if st == "on" and datetime.fromisoformat(ts).timestamp() <= upto:
            bad.add(_hour(ts))
    return bad


def run(day, at):
    data = json.loads(_path(day).read_text())
    d0 = datetime.fromisoformat(day).replace(tzinfo=TZ)
    weather = S.parse_open_meteo(data["weather"], TZ)
    day_end = (d0 + timedelta(days=1)).timestamp()
    actual = _measured(data["history"], day_end)
    act_day = sum(v for h, v in actual.items() if d0.timestamp() <= h < day_end)
    print(f"{day} Kozolec, actual {act_day:.1f} kWh (data fetched {data['fetched'][:16]})")
    ok = None
    for label, at_t in (("00:05", d0), (at, d0.replace(hour=int(at[:2]), minute=int(at[3:])))):
        now_key = at_t.replace(minute=0).timestamp()
        arrays = [S.Array(TILT, AZIMUTH, _wh_to_kwh(wh)) for wh in data["forecast"][label].values()]
        upto = at_t.timestamp()
        c = S.correct(arrays, weather, _measured(data["history"], upto), _throttled(data["history"], upto), now_key, SCALE)
        day_h = [h for h in c.raw_kwh if d0.timestamp() <= h < day_end]
        rest = [h for h in day_h if h >= now_key]
        raw_rest, cor_rest = sum(c.raw_kwh[h] for h in rest), sum(c.hourly_kwh[h] for h in rest)
        act_rest = sum(v for h, v in actual.items() if now_key <= h < day_end)
        err = (cor_rest - act_rest) / act_rest * 100 if act_rest else float("nan")
        print(f"  view {label}: raw day {sum(c.raw_kwh[h] for h in day_h):.1f}, corrected day {sum(c.hourly_kwh[h] for h in day_h):.1f}"
              f" | rest of day raw {raw_rest:.1f} corrected {cor_rest:.1f} actual {act_rest:.1f} ({err:+.0f} %)"
              f" | cover now {c.cover.get(now_key, 0):.2f} factor {c.factor:.2f} ratio {c.ratio} reset {c.cover_reset}")
        if label == at:
            ok = abs(err) <= 30
    print("PASS" if ok else "FAIL", f"({at} view, rest of day within 30 %)")
    return 0 if ok else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["fetch", "run"])
    p.add_argument("--day", default="2026-12-02")
    p.add_argument("--at", default="10:40")
    a = p.parse_args()
    sys.exit(fetch(a.day, a.at) if a.cmd == "fetch" else run(a.day, a.at))
