"""INS-24 bench: the room model against the current methods on Kozolec's Bee Room (spec section 7).

    roommodel_bench.py fetch [DAYS]     read the recorder (token: data/ha.kozolec.hlevcek.com), cache hourly rows
    roommodel_bench.py [fit|A|B|C|all]  fit on everything / daily energy / room to absorb / stability
    roommodel_bench.py snap             store the forecast sensor's modes / today / tomorrow now (the recorder drops them): 18:00 and 00:30 local; the model's figures need it only until sensor.bee_room_heater_expected_energy_today has history, the spread's always
    ROOMMODEL_SEP=1 roommodel_bench.py ...   the same with the prototype's separate coefficients (INS-24 2a)
    ROOMMODEL_CACHE=a.json,b.json ...   several caches merged (fetch writes to the first); days with a silent thermometer are left out
    roommodel_bench.py live [DAYS]      the model as it stood the evening before, against the spread and the heater (plan INS-24 task 1)

A and B are leave-one-day-out: each day is predicted by a model fitted on the others. The outdoor temperature
and the sun are the day's own (an upper bound: a forecast is worse), the setpoint is the day's mean room
temperature ("oracle") or the all-days median ("fixed"). Baselines: the mean of the other days; the other days'
daily energy regressed on the daily mean outdoor temperature (what a temperature response does); INS-2's k.
"""
import datetime as dt
import json
import os
import statistics as st
import sys
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import load  # noqa: E402

RM = load("insights.roommodel")
TH = load("insights.thermal")
ROOT = Path(__file__).resolve().parents[1]
H = "ha.kozolec.hlevcek.com"
CACHES = [ROOT / "data" / "history" / "kozolec-room" / n for n in
          (os.environ.get("ROOMMODEL_CACHE") or "bee_room.json").split(",")]
CACHE = CACHES[0]
RM.SEPARATE_COEFFICIENTS = os.environ.get("ROOMMODEL_SEP") == "1"
ENT = {"tin": "sensor.bee_room_t_h_temperature", "tout": "sensor.weather_station_temperature",
       "kwh": "sensor.bee_room_heater_energy", "pv": "sensor.kozolec_total_pv_power",
       "p": "sensor.bee_room_heater_power"}
RATING_W = 1030.0
HOUR = 3600.0


def hist(entity, a, b):
    token = (ROOT / "data" / H).read_text().strip()
    url = (f"https://{H}/api/history/period/{a}?end_time={b}&filter_entity_id={entity}"
           "&minimal_response=true&significant_changes_only=0")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    out = []
    for s in (json.load(urllib.request.urlopen(req, timeout=240)) or [[]])[0]:
        try:
            out.append((dt.datetime.fromisoformat((s.get("last_updated") or s["last_changed"]).replace("Z", "+00:00")).timestamp(),
                        float(s["state"])))
        except (ValueError, KeyError, TypeError):
            pass
    return out


def at(rows, t):
    v = None
    for ts, x in rows:
        if ts > t:
            break
        v = x
    return v


def mean_held(rows, t0, t1):
    v = at(rows, t0)
    if v is None:
        return None
    acc, last = 0.0, t0
    for ts, x in rows:
        if ts <= t0:
            continue
        if ts >= t1:
            break
        acc += v * (ts - last)
        last, v = ts, x
    return (acc + v * (t1 - last)) / (t1 - t0)


def fetch(days):
    now = dt.datetime.now(dt.timezone.utc)
    a, b = (now - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"), now.strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = {k: hist(e, a, b) for k, e in ENT.items()}
    top = int(now.timestamp()) // 3600 * 3600
    t0 = top - days * 86400
    out = {"temps": {}, "outdoor": {}, "kwh_counter": {}, "sun": {}, "power": {}, "tin_ts": [ts for ts, _ in raw["tin"]],
           "end": top}
    for t in range(t0, top + 1, 3600):
        for key, src in (("temps", "tin"), ("outdoor", "tout"), ("kwh_counter", "kwh")):
            v = at(raw[src], t)
            if v is not None:
                out[key][str(t)] = v
        if t < top:
            for key, src in (("sun", "pv"), ("power", "p")):
                v = mean_held(raw[src], t, t + 3600)
                if v is not None:
                    out[key][str(t)] = v / 1000.0 if key == "sun" else v
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(out))
    print("cached", CACHE, {k: len(v) for k, v in out.items() if hasattr(v, "__len__")})


def stale_days():
    """Days (day numbers) in which a cache's room thermometer was silent for STALE_H hours: its states are in the cache
    as ``tin_ts`` (the older caches have none: nothing is left out for them)."""
    out = set()
    for c in CACHES:
        d = json.loads(c.read_text())
        if d.get("tin_ts"):
            for a, b in stale_gaps([(t, 0) for t in d["tin_ts"]], d["end"]):
                out.update(range(day_of(a), day_of(b) + 1))
    return out


def data():
    ds = [json.loads(c.read_text()) for c in CACHES]
    f = lambda k: {float(t): v for d in ds for t, v in d[k].items()}
    temps, outdoor, ctr, sun = f("temps"), f("outdoor"), f("kwh_counter"), f("sun")
    energy = [(t, ctr[t + HOUR] - ctr[t]) for t in sorted(ctr) if (t + HOUR) in ctr and ctr[t + HOUR] >= ctr[t]]
    return temps, outdoor, energy, sun


def model_on(temps, outdoor, energy, sun, skip=None, why=None):
    bad = stale_days()           # hours of a day with a silent thermometer are not evidence
    keep = (lambda t: day_of(t) not in bad) if skip is None else (lambda t: day_of(t) not in bad and not skip(t))
    rows = [r for r in RM.hourly_rows(temps, [(t, k) for t, k in energy if keep(t)], outdoor, sun)]
    return RM.fit(rows, RM.quantum(temps), why)


def day_of(t):
    return int(t // 86400)


def show(m):
    ua_out = "" if m.ua_out_w_per_k is None else f" (outdoor {m.ua_out_w_per_k:.1f})"
    print(f"C {m.c_kwh_per_k:.3f} kWh/K  UA {m.ua_w_per_k:.1f}{ua_out} W/K  G {m.g_w:.0f} W  "
          f"sun {'-' if m.sun_gain is None else f'{m.sun_gain:.0f} W/kW'}  coast {m.coast_hours:.1f} h  "
          f"hours {m.hours} heated {m.heated}  resid {m.resid_k:.3f} K  t {m.t_heater:.0f}/{m.t_loss:.0f}  halves differ {m.half_diff:.0%}")


def bench_fit():
    temps, outdoor, energy, sun = data()
    why = {}
    m = model_on(temps, outdoor, energy, sun, why=why)
    if m is None:
        print("unknown:", why)
    else:
        show(m)
    why = {}
    m = model_on(temps, outdoor, energy, None, why=why)
    print("without the sun series:", end=" ")
    show(m) if m else print("unknown:", why)


def days_complete(energy, temps, outdoor):
    by = {}
    for t, k in energy:
        by.setdefault(day_of(t), []).append((t, k))
    bad = stale_days()
    return {d: rows for d, rows in by.items() if len(rows) == 24 and all(t in outdoor for t, _ in rows) and d not in bad}


def mae_bias(errs):
    return st.mean(abs(e) for e in errs), st.mean(errs)


def bench_a():
    temps, outdoor, energy, sun = data()
    days = days_complete(energy, temps, outdoor)
    kwh = {d: sum(k for _, k in rows) for d, rows in days.items()}
    tmean = {d: st.mean(outdoor[t] for t, _ in rows) for d, rows in days.items()}
    room_t = {d: st.mean(temps[t] for t, _ in rows if t in temps) for d, rows in days.items()}
    setfix = st.median(room_t.values())
    out = {"model oracle": [], "model fixed": [], "mean of others": [], "regression on T": []}
    print(f"{len(days)} complete days; fixed setpoint {setfix:.1f} C (median of the days' room temperature)")
    print("day         actual  model(oracle)  model(fixed)  mean-others  regr-on-T   T_out  room")
    for d in sorted(days):
        others = [x for x in days if x != d]
        m = model_on(temps, outdoor, energy, sun, skip=lambda t, d=d: day_of(t) == d)
        if m is None:
            print(day_str(d), "model unknown for this fold"); continue
        outs = [outdoor[t] for t, _ in days[d]]
        suns = [sun.get(t) for t, _ in days[d]]
        pred = {"model oracle": RM.daily_energy(m, room_t[d], outs, RATING_W, suns),
                "model fixed": RM.daily_energy(m, setfix, outs, RATING_W, suns),
                "mean of others": st.mean(kwh[x] for x in others)}
        xs, ys = [tmean[x] for x in others], [kwh[x] for x in others]
        mx, my = st.mean(xs), st.mean(ys)
        sl = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        pred["regression on T"] = my + sl * (tmean[d] - mx)
        for k, v in pred.items():
            out[k].append(v - kwh[d])
        print(f"{day_str(d)}  {kwh[d]:6.2f}  {pred['model oracle']:13.2f}  {pred['model fixed']:12.2f}  {pred['mean of others']:11.2f}  "
              f"{pred['regression on T']:9.2f}  {tmean[d]:5.1f}  {room_t[d]:.1f}")
    print("--- daily energy, kWh: MAE / bias")
    for k, e in out.items():
        if e:
            a, b = mae_bias(e)
            print(f"{k:16s} {a:.2f} / {b:+.2f}")


def day_str(d):
    return dt.datetime.fromtimestamp(d * 86400, dt.timezone.utc).strftime("%Y-%m-%d")


def bench_b():
    temps, outdoor, energy, sun = data()
    runs = TH.heating_runs(energy, temps, None, True)
    print(f"{len(runs)} heating runs (room kind: dips allowed)")
    kwh_of = dict(energy)
    errs = {"model": [], "INS-2 k": []}
    print("start (UTC)        kWh   rise   hours   model   INS-2")
    for i, r in enumerate(runs):
        hours, t = 0, r.start
        while kwh_of.get(t, 0.0) >= 0.2 * max(k for _, k in energy):
            hours += 1; t += HOUR
        hours = max(hours, 1)
        m = model_on(temps, outdoor, energy, sun, skip=lambda t, d=day_of(r.start): day_of(t) == d)
        others = runs[:i] + runs[i + 1:]
        k = TH.kwh_per_degree(others, TH.ROOM)
        start_t = temps[r.start]
        t_out = outdoor.get(r.start)
        pm = RM.room_to_absorb(m, start_t, start_t + r.rise, t_out, r.kwh * 1000.0 / hours, sun.get(r.start)) if m else None
        pk = k[0] * r.rise if k else None
        if pm is not None:
            errs["model"].append(pm - r.kwh)
        if pk is not None:
            errs["INS-2 k"].append(pk - r.kwh)
        ts = dt.datetime.fromtimestamp(r.start, dt.timezone.utc).strftime("%m-%d %H:%M")
        print(f"{ts}  {r.kwh:6.2f}  {r.rise:5.1f}  {hours:5d}  {'-' if pm is None else f'{pm:6.2f}'}  {'-' if pk is None else f'{pk:6.2f}'}")
    print("--- room to absorb over the run, kWh: MAE / bias (n)")
    for k, e in errs.items():
        if e:
            a, b = mae_bias(e)
            print(f"{k:8s} {a:.2f} / {b:+.2f}  ({len(e)})")


def bench_c():
    temps, outdoor, energy, sun = data()
    days = sorted(days_complete(energy, temps, outdoor))
    print("fit on blocks of days (the model must hold under a different weather):")
    for i in range(0, len(days) - 4, 2):
        block = set(days[i:i + 5])
        why = {}
        m = model_on(temps, outdoor, energy, sun, skip=lambda t, b=block: day_of(t) not in b, why=why)
        print(f"{day_str(days[i])}..{day_str(days[i + 4])}: ", end="")
        show(m) if m else print("unknown:", why.get("reason"))


def bench_ext():
    """INS-24 2a: the owner's case - fit on warm days only, then judge cold ones (single UA against the separate
    coefficients). Warm: days whose mean room temperature is >= 12 C; cold: below. The day's own outdoor series and
    its real room temperature (oracle) as the setpoint."""
    temps, outdoor, energy, sun = data()
    days = days_complete(energy, temps, outdoor)
    room_t = {d: st.mean(temps[t] for t, _ in rows if t in temps) for d, rows in days.items()}
    warm = {d for d in days if room_t[d] >= 12.0}
    cold = sorted(d for d in days if d not in warm)
    print(f"fit on {len(warm)} warm days, judge {len(cold)} cold ones")
    errs = {}
    was = RM.SEPARATE_COEFFICIENTS
    try:
        for label, flag in (("single UA", False), ("separate", True)):
            RM.SEPARATE_COEFFICIENTS = flag
            why = {}
            m = model_on(temps, outdoor, energy, sun, skip=lambda t: day_of(t) not in warm, why=why)
            print(f"{label}: ", end="")
            if m is None:
                print("unknown:", why.get("reason"))
                continue
            show(m)
            errs[label] = {d: RM.daily_energy(m, room_t[d], [outdoor[t] for t, _ in days[d]], RATING_W,
                                              [sun.get(t) for t, _ in days[d]]) for d in cold}
    finally:
        RM.SEPARATE_COEFFICIENTS = was
    act = {d: sum(k for _, k in days[d]) for d in cold}
    print("day         actual " + " ".join(f"{k:>10s}" for k in errs) + "   room")
    for d in cold:
        print(f"{day_str(d)}  {act[d]:6.2f} " + " ".join(f"{errs[k][d]:10.2f}" for k in errs) + f"   {room_t[d]:.1f}")
    for k, v in errs.items():
        a, b = mae_bias([v[d] - act[d] for d in cold])
        print(f"{k:10s} MAE {a:.2f} / bias {b:+.2f} kWh (n {len(cold)})")


# ---- live: what the running integration published, judged against what the heater took (INS-24 task 1) ----
LIVE = ROOT / "data" / "history" / "kozolec-room" / "live.json"
TZ = ZoneInfo("Europe/Ljubljana")
LE = {"fc": "sensor.bee_room_heater_forecast", "room": "sensor.bee_hive_room_bee_room_heater_room_to_absorb_today",
      "kwh": ENT["kwh"], "tin": ENT["tin"], "sw": "switch.bee_room_heater",
      "climate": "climate.bee_hive_room_bee_room_heater_bee_room_thermostat",
      "model": "sensor.bee_room_heater_expected_energy_today"}     # the model's figures, recorded (INS-24)
SERIES = (("exp18", ("modes", "tomorrow_kwh", "expected"), "fc", 18), ("norm18", ("modes", "tomorrow_kwh", "normal"), "fc", 18),
          ("boost18", ("modes", "tomorrow_kwh", "boost"), "fc", 18), ("spread18", ("tomorrow_kwh",), "fc", 18),
          ("exp0030", ("modes", "today_kwh", "expected"), "fc", 0.5), ("spread0030", ("today_kwh",), "fc", 0.5))
FIT_KEYS = ("ua_w_per_k", "c_kwh_per_k", "g_w", "hours", "heated_hours", "residual_k")   # half_diff is not published


def attr_at(states, t, path):
    """The attribute at ``path`` as it stood at ``t``: the last state at or before it. None: no state yet, or absent."""
    cur = None
    for ts, attrs in states:
        if ts > t:
            break
        cur = attrs
    for k in path:
        cur = cur.get(k) if isinstance(cur, dict) else None
    return cur


def live_attr(raw, t, path):
    """A forecast figure as it stood at ``t``: the model's (``modes`` ...) from its own recorded sensor when it has
    any history, else from the forecast sensor's states and the snapshots; the spread's always from the latter."""
    if path[0] == "modes" and raw.get("model"):
        return attr_at(raw["model"], t, path[1:])
    if path[0] in ("today_kwh", "tomorrow_kwh") and raw.get("model"):      # the spread: the model sensor carries it too
        v = attr_at(raw["model"], t, ("spread_" + path[0],))
        if v is not None:
            return v
    return attr_at(raw["fc"], t, path)


STALE_H = 12         # a room thermometer silent this long (no state change) makes its day unusable


def stale_gaps(tin, end, hours=STALE_H):
    """[(start, end)] of the stretches of at least ``hours`` hours between two readings of the room thermometer
    (the last one to ``end``): the thermostat holds the last value and the room drifts unseen (Bee Room, 2.8 C
    held from 2026-11-30 17:30 to 12-02 09:00). ``tin``: [(ts, value)] sorted."""
    pts = [ts for ts, _ in tin] + [end]
    return [(a, b) for a, b in zip(pts, pts[1:]) if b - a >= hours * HOUR]


def stale_day(gaps, day0, day1):
    """True when a stale stretch overlaps the day [day0, day1)."""
    return any(a < day1 and b > day0 for a, b in gaps)


def states(entity, a, b):
    """[(ts, attrs + '_state')] with attributes (no no_attributes, no minimal_response); a/b are UTC datetimes."""
    token = (ROOT / "data" / H).read_text().strip()
    f = "%Y-%m-%dT%H:%M:%SZ"
    url = (f"https://{H}/api/history/period/{a.strftime(f)}?end_time={b.strftime(f)}&filter_entity_id={entity}"
           "&significant_changes_only=0")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    out = []
    for s in (json.load(urllib.request.urlopen(req, timeout=300)) or [[]])[0]:
        ts = dt.datetime.fromisoformat((s.get("last_updated") or s["last_changed"]).replace("Z", "+00:00")).timestamp()
        out.append((ts, {**(s.get("attributes") or {}), "_state": s["state"]}))
    return out


def num(states_, pick=lambda a: a["_state"]):
    out = []
    for ts, a in states_:
        try:
            out.append((ts, float(pick(a))))
        except (ValueError, KeyError, TypeError):
            pass
    return out


def local(d, hour):
    return dt.datetime.combine(d, dt.time(), TZ).replace(tzinfo=TZ).timestamp() + hour * HOUR     # d at hour, no DST day in range worth caring


def heater_runs(sw, tin, ctr, room):
    """Per heater start (on after >= 2 h off): the room to absorb it published against the kWh drawn until the room
    reached its boost temperature or the heater stayed off 2 h. INS-2's k x rise where the sensor recorded it."""
    out, off_since = [], None
    for i, (ts, a) in enumerate(sw):
        if a["_state"] == "off":
            off_since = off_since or ts
            continue
        if a["_state"] != "on":
            continue
        long_off = off_since is not None and ts - off_since >= 2 * HOUR
        off_since = None
        if not long_off or attr_at(room, ts, ("source",)) != "room_model":
            continue
        boost, pub = attr_at(room, ts, ("boost",)), num([(ts, {"_state": room_at(room, ts)})])
        t0 = at(tin, ts)
        stop, last_off = ts, None
        for ts2, a2 in sw[i + 1:]:
            if a2["_state"] == "off":
                last_off = last_off or ts2
            elif a2["_state"] == "on":
                if last_off is not None and ts2 - last_off >= 2 * HOUR:
                    break
                last_off = None
            stop = last_off or ts2
        reached = next((t for t, v in tin if t > ts and boost is not None and v >= boost), None)
        end = min(x for x in (stop, reached) if x is not None)
        k = attr_at(room, ts, ("kwh_per_degree",))
        if not pub or at(ctr, end) is None or at(ctr, ts) is None or boost is None or t0 is None:
            continue
        out.append({"start": ts, "kwh": round(at(ctr, end) - at(ctr, ts), 3), "published": pub[0][1],
                    "ins2": None if k is None else round(k * (boost - t0), 3), "reached_boost": reached is not None and reached <= stop})
    return out


def room_at(room, t):
    cur = None
    for ts, a in room:
        if ts > t:
            break
        cur = a["_state"]
    return cur


SNAPS = ROOT / "data" / "history" / "kozolec-room" / "live_snaps.json"


def snaps():
    return [(ts, at) for ts, at in json.loads(SNAPS.read_text())] if SNAPS.exists() else []


def snap():
    """The recorder drops the forecast sensor's attributes (too big), so `modes` and the spread's today / tomorrow
    figures exist only live: store them now. Run it at 18:00 and 00:30 local (cron / scheduled task)."""
    token = (ROOT / "data" / H).read_text().strip()
    req = urllib.request.Request(f"https://{H}/api/states/{LE['fc']}", headers={"Authorization": f"Bearer {token}"})
    a = json.load(urllib.request.urlopen(req, timeout=60))["attributes"]
    have = json.loads(SNAPS.read_text()) if SNAPS.exists() else []
    have.append([dt.datetime.now().timestamp(), {k: a.get(k) for k in ("modes", "today_kwh", "tomorrow_kwh")} | {"_state": "snap"}])
    SNAPS.write_text(json.dumps(have))
    print("snapshot", len(have), {k: a.get(k) for k in ("today_kwh", "tomorrow_kwh")}, (a.get("modes") or {}).get("tomorrow_kwh"))


def live_fetch(days):
    today = dt.datetime.now(TZ).date()
    a = dt.datetime.fromtimestamp(local(today - dt.timedelta(days=days + 2), 0), dt.timezone.utc)
    b = dt.datetime.now(dt.timezone.utc)
    raw = {k: states(e, a, b) for k, e in LE.items()}
    raw["fc"] = sorted(raw["fc"] + [(ts, at) for ts, at in snaps()], key=lambda x: x[0])
    ctr, tin = num(raw["kwh"]), num(raw["tin"])
    gaps = stale_gaps(tin, b.timestamp())
    new = {}
    for n in range(1, days + 1):
        d = today - dt.timedelta(days=n)
        prev = d - dt.timedelta(days=1)
        t18, t0030, day0, day1 = local(prev, 18), local(d, 0.5), local(d, 0), local(d + dt.timedelta(days=1), 0)
        row = {"date": d.isoformat(), "excluded": None}
        row.update({k: live_attr(raw, local(prev, h) if h == 18 else local(d, h), p) for k, p, _, h in SERIES})
        room = {k: attr_at(raw["room"], t0030, (k,)) for k in FIT_KEYS}
        row["fit"] = room
        row["source"] = attr_at(raw["room"], t0030, ("source",))
        row["thermal_reason"] = attr_at(raw["room"], t0030, ("thermal_reason",))
        row["boost_share"] = live_attr(raw, t18, ("modes", "boost_share"))
        row["actual"] = None if at(ctr, day0) is None or at(ctr, day1) is None else round(at(ctr, day1) - at(ctr, day0), 3)
        rs = lambda t: attr_at(raw["room"], t, ("hours",))
        why = []
        if row["source"] != "room_model":
            why.append("refused by the model: " + str(row["thermal_reason"] or "no room_model source")[:120])
        if row["exp18"] is None or row["spread18"] is None:
            why.append("no 18:00 snapshot")
        if row["actual"] is None:
            why.append("no heater counter")
        if stale_day(gaps, day0, day1):
            why.append(f"room thermometer silent >= {STALE_H} h")
        if any(day0 <= ts <= t0030 and a["_state"] in ("unavailable", "unknown") for e in ("fc", "room") for ts, a in raw[e]):
            why.append("restart before 00:30")
        h1, h0 = rs(t0030), rs(local(prev, 0.5))
        if h1 is not None and h0 is not None and h1 < h0 - 24:       # the window slides by a row or two; a reset drops it by days
            why.append(f"reset (hours {h0} -> {h1})")
        if any(day0 <= ts < day1 and a["_state"] == "off" for ts, a in raw["climate"]) or at(num(raw["climate"], lambda a: 1 if a["_state"] != "off" else 0), day0) == 0:
            why.append("heater manually off (thermostat off)")
        row["excluded"] = "; ".join(why) or None
        row["runs"] = [r for r in heater_runs(raw["sw"], tin, ctr, raw["room"]) if day0 <= r["start"] < day1]
        new[row["date"]] = row
    LIVE.parent.mkdir(parents=True, exist_ok=True)
    have = json.loads(LIVE.read_text()) if LIVE.exists() else {}
    have.update(new)                                      # merge by date: a re-run only replaces its own days
    LIVE.write_text(json.dumps(have, indent=1, sort_keys=True))
    return have


def f(v, w=7, p=2):
    return f"{'-':>{w}}" if v is None else f"{v:{w}.{p}f}"


def live_report(have):
    rows = [have[d] for d in sorted(have)]
    use = [r for r in rows if not r["excluded"]]
    print(f"{len(rows)} days on file, {len(use)} usable, {len(rows) - len(use)} excluded")
    for r in rows:
        if r["excluded"]:
            print(f"  excluded {r['date']}: {r['excluded']}")
    names = [n for n, *_ in SERIES]
    print("--- per usable day, kWh (heater actual; then each forecast as it stood)")
    print("date        actual " + " ".join(f"{n:>10s}" for n in names) + "  boost_share")
    for r in use:
        print(f"{r['date']}  {f(r['actual'], 6)} " + " ".join(f"{f(r[n], 10)}" for n in names) + f"  {f(r['boost_share'], 6)}")
    print("--- MAE / bias, kWh (forecast - actual); MAE as % of the mean daily heater kWh")
    mean_act = st.mean(r["actual"] for r in use) if use else None
    for n in names:
        errs = [r[n] - r["actual"] for r in use if r[n] is not None]
        if errs:
            a, b = mae_bias(errs)
            print(f"{n:11s} {a:6.2f} / {b:+6.2f}   {100 * a / mean_act if mean_act else float('nan'):5.0f} %   (n {len(errs)})")
    print(f"mean daily heater kWh {f(mean_act)}")
    print("--- fit stability over the usable days (spread = stdev as % of mean)")
    for k in FIT_KEYS[:3]:
        v = [r["fit"][k] for r in use if r["fit"].get(k) is not None]
        if len(v) > 1 and st.mean(v):
            print(f"{k:12s} mean {st.mean(v):7.2f}  min {min(v):7.2f}  max {max(v):7.2f}  spread {100 * st.stdev(v) / abs(st.mean(v)):4.1f} %  (n {len(v)})")
    refused = [r for r in rows if r["source"] != "room_model"]
    print("--- per heater start (usable days): published room to absorb vs kWh drawn until boost or stop")
    me, ke = [], []
    for r in use:
        for x in r["runs"]:
            t = dt.datetime.fromtimestamp(x["start"], TZ).strftime("%m-%d %H:%M")
            print(f"{t}  published {x['published']:6.2f}  drawn {x['kwh']:6.2f}  INS-2 {f(x['ins2'], 6)}  reached boost {x['reached_boost']}")
            me.append(x["published"] - x["kwh"])
            if x["ins2"] is not None:
                ke.append(x["ins2"] - x["kwh"])
    for n, e in (("room model", me), ("INS-2 k x rise", ke)):
        if e:
            a, b = mae_bias(e)
            print(f"{n:15s} MAE {a:.2f} / bias {b:+.2f}  (n {len(e)})")
        else:
            print(f"{n:15s} no runs recorded")
    print(f"days refused by the model: {len(refused)}" + "".join(f"\n  {r['date']}: {r['thermal_reason']}" for r in refused))
    sh = [r["boost_share"] for r in rows if r["boost_share"] is not None]
    print(f"boost_share per day: {sh} -> {'stuck at 0.5' if sh and all(x == 0.5 for x in sh) else 'moves'}")


def bench_live(days):
    live_report(live_fetch(days))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd == "fetch":
        fetch(int(sys.argv[2]) if len(sys.argv) > 2 else 10)
    elif cmd == "snap":
        snap()
    elif cmd == "ext":
        bench_ext()
    elif cmd == "live":
        bench_live(int(sys.argv[2]) if len(sys.argv) > 2 else 10)
    else:
        for name, fn in (("fit", bench_fit), ("A", bench_a), ("B", bench_b), ("C", bench_c)):
            if cmd in (name, "all"):
                print(f"=== {name}"); fn()
