"""SOC planning: the weighted hourly balance and its three readings."""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import load  # noqa: E402

PL = load("core.planning")
TZ = ZoneInfo("Europe/Ljubljana")
NOW = datetime(2026, 10, 17, 10, 20, tzinfo=TZ)
KEYS = PL.hour_keys(NOW, 168)
FLAT = PL.Spec(PL.Side(1e9, 0), PL.Side(1e9, 0))      # no derate


def day_sun(peak):
    """Production by hour: a triangle from 07:00 to 17:00, ``peak`` kWh at noon."""
    out = {}
    for k in KEYS:
        h = datetime.fromtimestamp(k, TZ).hour
        out[k] = max(0.0, peak * (1 - abs(h - 12) / 5)) if 7 <= h <= 17 else 0.0
    return out


def test_the_weight_is_full_then_falls_per_hour_and_stops_at_zero():
    s = PL.Side(24, 0.9)
    assert PL.weight(0, s) == 1.0 and PL.weight(24, s) == 1.0
    assert abs(PL.weight(48, s) - (1 - 0.009 * 24)) < 1e-9
    assert PL.weight(24 + 112, s) == 0.0


def test_both_sides_are_weighted_each_with_its_own_numbers():
    use = {k: 1.0 for k in KEYS}
    prod = {k: 2.0 for k in KEYS}
    spec = PL.Spec(PL.Side(0, 50), PL.Side(1e9, 0))        # use halves per hour from hour 0
    b = PL.balance(NOW, 6, prod, use, spec, production_scale=0.5, consumption_scale=2.0)
    assert [round(v, 6) for v in b.net[:4]] == [1 - 2.0 * 1.0, 1 - 2.0 * 0.5, 1.0, 1.0]


def test_a_missing_hour_gives_none_so_the_caller_keeps_its_last_value():
    use = {k: 1.0 for k in KEYS}
    prod = {k: 1.0 for k in KEYS[:60]}                     # forecast ends 60 h out
    assert PL.balance(NOW, 120, prod, use, FLAT) is None
    assert PL.balance(NOW, 40, prod, use, FLAT) is not None
    gap = {k: v for k, v in prod.items() if k != KEYS[5]}  # a hole inside its span is a zero (night) hour
    assert PL.balance(NOW, 40, gap, use, FLAT).net[5] == -1.0
    assert PL.balance(NOW, 40, prod, {k: v for k, v in use.items() if k != KEYS[5]}, FLAT) is None


def test_target_is_full_less_the_peak_and_minimum_is_the_floor_plus_the_dip():
    use = {k: 0.5 for k in KEYS}
    cap = 50.0
    strong = PL.balance(NOW, 120, day_sun(3.0), use, FLAT)           # 15 kWh of sun a day against 12 of use
    t, ta = PL.target(strong, 100.0, cap, TZ)
    assert t == round(100 - ta["peak_surplus_kwh"] / cap * 100) and ta["peak_surplus_kwh"] > 0 and ta["peak_at"]
    weak = PL.balance(NOW, 120, day_sun(0.5), use, FLAT)             # 2.5 kWh a day: the pack only runs down
    m, ma = PL.minimum(weak, 10.0, cap, TZ)
    assert m == round(10 + ma["dip_kwh"] / cap * 100) and ma["dip_kwh"] > 0 and ma["dip_at"]
    # nothing ever above now: the target is full
    t3, a3 = PL.target(weak, 90.0, cap, TZ)
    assert t3 == 90 and a3["peak_at"] is None
    # raw: a surplus bigger than the pack takes the target below zero
    assert PL.target(PL.balance(NOW, 120, day_sun(40.0), use, FLAT), 90.0, 20.0, TZ)[0] < 0


def test_excess_is_each_days_peak_less_what_the_pack_still_takes():
    use = {k: 0.0 for k in KEYS}
    sun = day_sun(4.0)
    bal = PL.balance(NOW, PL.hours_until_day(NOW, 3), sun, use, FLAT, under_way=True)
    state, att = PL.excess(bal, 3, 10.0, TZ)
    day = lambda n: sum(v for k, v in sun.items() if k >= NOW.replace(minute=0).timestamp()  # noqa: E731
                        and datetime.fromtimestamp(k, TZ).date() == NOW.date() + timedelta(days=n))
    under_way = sun[NOW.replace(minute=0).timestamp()] * (1 - 40 / 60)     # 10:00's hour is 40 minutes from over
    assert len(att["days"]) == 3 and state == att["excess_kwh"][0]
    assert abs(att["excess_kwh"][0] - (day(0) - under_way - 10.0)) < 0.06
    assert abs(att["excess_kwh"][1] - (day(0) - under_way + day(1) - 10.0)) < 0.06


def test_the_hour_under_way_counts_only_for_the_part_still_ahead():
    use = {k: 0.0 for k in KEYS}
    full = PL.balance(NOW, 3, {k: 1.0 for k in KEYS}, use, FLAT)
    part = PL.balance(NOW, 3, {k: 1.0 for k in KEYS}, use, FLAT, under_way=True)
    assert full.net[0] == 1.0 and abs(part.net[0] - 40 / 60) < 1e-9 and part.net[1] == 1.0


def test_spread_evenly_keeps_the_energy_and_moves_it_round_the_clock():
    use = {k: 3.0 for k in KEYS[:24]}
    tank = {k: (2.0 if i == 12 else 0.0) for i, k in enumerate(KEYS[:24])}     # one boost hour
    out = PL.spread_evenly(use, [tank])
    assert abs(sum(out.values()) - sum(use.values())) < 1e-9
    assert abs(out[KEYS[12]] - (3.0 - 2.0 + 2.0 / 24)) < 1e-9 and abs(out[KEYS[0]] - (3.0 + 2.0 / 24)) < 1e-9


def test_sun_window_is_the_first_and_last_sunlit_hour_of_the_first_day_with_any_left():
    prod = day_sun(3.0)
    start, end = PL.sun_window(NOW, prod, 1.0, TZ)
    assert end.startswith("2026-10-17T17:00") and start.startswith("2026-10-17T")
    late = NOW.replace(hour=20)
    start2, end2 = PL.sun_window(late, prod, 1.0, TZ)
    assert end2.startswith("2026-10-18T17:00") and start2.startswith("2026-10-18T")
    assert PL.sun_window(NOW, {}, 1.0, TZ) == (None, None)


def test_sun_window_ignores_a_few_watts_at_the_edges():
    prod = {k: 0.0 for k in KEYS}
    base = NOW.replace(hour=0, minute=0).timestamp()
    for h, v in {5: 0.005, 6: 0.4, 7: 1.5, 12: 2.0, 16: 0.5, 17: 0.004}.items():
        prod[base + h * 3600] = v
    start, end = PL.sun_window(NOW.replace(hour=1), prod, 1.0, TZ)
    assert start.startswith("2026-10-17T06:00") and end.startswith("2026-10-17T17:00")


def test_sun_window_starts_at_the_days_sunrise_even_after_it_has_passed():
    # at 10:20 the 08:00 hour is behind us; "Production starts" still says 08:00, not the hour under way
    base = NOW.replace(hour=0, minute=0).timestamp()
    prod = {base + h * 3600: v for h, v in {8: 0.6, 9: 1.2, 10: 1.8, 11: 2.4, 12: 3.0, 13: 2.4, 16: 0.6}.items()}
    start, end = PL.sun_window(NOW, prod, 1.0, TZ)
    assert start.startswith("2026-10-17T08:00") and end.startswith("2026-10-17T17:00")


def test_a_night_before_the_first_forecast_hour_is_zero_sun_not_unknown():
    # an integration that leaves out its night zeros and starts at sunrise: at 03:00 the hours before it are 0,
    # the hours after its last day's end stay unknown
    prod = {NOW.replace(hour=h, minute=0).timestamp(): 1.0 for h in range(8, 17)}
    assert PL.production_hour(prod, NOW.replace(hour=3, minute=0).timestamp()) == 0.0
    assert PL.production_hour(prod, NOW.replace(hour=12, minute=0).timestamp()) == 1.0
    assert PL.production_hour(prod, NOW.replace(hour=20, minute=0).timestamp()) is None


def test_full_at_is_the_start_of_the_hour_the_running_balance_covers_the_pack():
    use = {k: 0.5 for k in KEYS}
    bal = PL.balance(NOW, 30, day_sun(3.0), use, FLAT, under_way=True)
    at = PL.full_at(bal, 2.0, TZ)
    k = next(k for k, s in zip(bal.keys, bal.running) if s >= 2.0)
    assert at == datetime.fromtimestamp(k, TZ).isoformat() and datetime.fromisoformat(at).minute == 0
    assert datetime.fromisoformat(at) > NOW                      # not yet full this morning
    assert PL.full_at(bal, 0.0, TZ) == datetime.fromtimestamp(bal.keys[0], TZ).isoformat()   # full now
    assert PL.full_at(bal, 1e6, TZ) is None                      # never within the window
    out = PL.plan_all(NOW, use, day_sun(3.0), 50.0, 95.0, 90.0, {"days": 2, "production_scale": 1.0,
        "consumption_scale": 1.0, "floor": 10, "weights": {n: ((1e9, 0), (1e9, 0)) for n in ("target", "minimum", "excess")}})
    assert out["excess"]["attributes"]["full_at"] is not None


def _days(kwh_by_offset, hour=12):
    """Hourly Wh with one hour of energy on each day: offset 0 = today, -1 = yesterday."""
    day0 = NOW.replace(hour=hour, minute=0, second=0, microsecond=0)
    return {(day0 + timedelta(days=o)).timestamp(): kwh * 1000.0 for o, kwh in kwh_by_offset.items()}


def test_room_to_absorb_is_the_heavy_days_ceiling_less_today_so_far():
    # six days back (the oldest is part-covered and left out): 1..5 kWh a day, 2 kWh so far today
    hourly = _days({-6: 9.0, -5: 1.0, -4: 2.0, -3: 3.0, -2: 4.0, -1: 5.0, 0: 2.0})
    # five complete days 1,2,3,4,5: the 90th percentile is 4.6 kWh
    assert PL.room_to_absorb(hourly, NOW, TZ) == 2.6
    # already past the ceiling today: never negative
    assert PL.room_to_absorb(_days({-6: 9.0, -5: 1.0, -4: 2.0, -3: 3.0, -2: 4.0, -1: 5.0, 0: 7.0}), NOW, TZ) == 0.0


def test_room_to_absorb_is_unknown_for_a_load_with_too_little_history():
    assert PL.room_to_absorb(_days({-2: 9.0, -1: 5.0, 0: 1.0}), NOW, TZ) is None
    assert PL.room_to_absorb({}, NOW, TZ) is None


def test_room_from_series_reads_a_devices_hourly_kwh_the_same_way():
    # the coordinator's per-device series is (hour start, kWh); the room is the same ceiling less today's energy
    series = [(datetime.fromtimestamp(k, TZ), wh / 1000.0)
              for k, wh in _days({-6: 9.0, -5: 1.0, -4: 2.0, -3: 3.0, -2: 4.0, -1: 5.0, 0: 2.0}).items()]
    assert PL.room_from_series(series, NOW) == 2.6
    assert PL.room_from_series([(t, None) for t, _ in series], NOW) is None
    assert PL.room_from_series([], NOW) is None


def test_plan_all_gives_three_readings_and_holds_nothing_back_when_complete():
    cfg = {"days": 5, "production_scale": 0.95, "consumption_scale": 1.0, "floor": 10,
           "weights": {"target": ((24, 0.9), (24, 0.9)), "minimum": ((48, 0.5), (48, 0.5)), "excess": ((24, 0), (24, 0))}}
    use = {k: 0.5 for k in KEYS}
    out = PL.plan_all(NOW, use, day_sun(3.0), 50.0, 60.0, 90.0, cfg)
    assert set(out) == {"target", "minimum", "excess"} and all(out.values())
    assert out["excess"]["value"] == out["excess"]["attributes"]["excess_kwh"][0]
    assert len(out["excess"]["attributes"]["days"]) == 5
    # sun that stops after 3 days: the 5-day readings are None, so the caller keeps its last value
    short = {k: v for k, v in day_sun(3.0).items() if k < KEYS[0] + 72 * 3600}
    assert PL.plan_all(NOW, use, short, 50.0, 60.0, 90.0, cfg) == {"target": None, "minimum": None, "excess": None}
    # no pack size, no readings; no SOC, no excess
    assert not any(PL.plan_all(NOW, use, day_sun(3.0), None, 60.0, 90.0, cfg).values())
    assert PL.plan_all(NOW, use, day_sun(3.0), 50.0, None, 90.0, cfg)["excess"] is None




def test_the_minimum_cap_holds_it_to_100_or_the_target_and_keeps_the_raw_value():
    """Dom, 2026-11-16: a 172.4 kWh dip on a 20 kWh pack over a 10 % floor is
    10 + 862 = 872 % raw."""
    raw = round(10 + 172.4 / 20 * 100)
    assert raw == 872
    assert PL.capped_minimum(raw, None) == (100, "100")             # no target: capped at 100
    assert PL.capped_minimum(raw, 100) == (100, "100")
    assert PL.capped_minimum(raw, 64) == (64, "target")             # the target leaves room for the sun
    assert PL.capped_minimum(raw, -5) == (0, "target")              # a raw target under 0 caps at 0
    assert PL.capped_minimum(10, 64) == (10, None)                  # the floor alone: nothing to cap
    assert PL.capped_minimum(-3, 64) == (0, "0")


def test_each_planning_reading_owns_its_inputs_so_the_caller_can_label_them_apart():
    # the coordinator adds each reading's own left_out / spread_evenly to its "inputs"; one dict shared by the
    # three readings made the last one (excess) overwrite the others' (Gitea #61)
    cfg = {"days": 5, "production_scale": 0.95, "consumption_scale": 1.0, "floor": 10,
           "weights": {"target": ((24, 0.9), (24, 0.9)), "minimum": ((48, 0.5), (48, 0.5)), "excess": ((24, 0), (24, 0))}}
    out = PL.plan_all(NOW, {k: 0.5 for k in KEYS}, day_sun(3.0), 50.0, 60.0, 90.0, cfg)
    out["target"]["attributes"]["inputs"]["left_out"] = ["Pond EVSE"]
    assert "left_out" not in out["minimum"]["attributes"]["inputs"]
    assert "left_out" not in out["excess"]["attributes"]["inputs"]


def test_plan_all_caps_the_minimum_only_with_the_option_and_says_by_what():
    cfg = {"days": 5, "production_scale": 1.0, "consumption_scale": 1.0, "floor": 10, "hold_above_minimum": True,
           "weights": {"target": ((24, 0.9), (24, 0.9)), "minimum": ((48, 0.5), (48, 0.5)), "excess": ((24, 0), (24, 0))}}
    use = {k: 2.0 for k in KEYS}                                     # a dull week: 48 kWh a day against little sun
    off = PL.plan_all(NOW, use, day_sun(1.0), 20.0, 50.0, 100.0, cfg)
    assert off["minimum"]["value"] == 100                            # a percentage, held to 0-100
    assert off["minimum"]["attributes"]["raw_value"] > 100           # the raw dip kept beside it
    on = PL.plan_all(NOW, use, day_sun(1.0), 20.0, 50.0, 100.0, {**cfg, "minimum_cap": True})
    assert on["minimum"]["value"] == 100 and on["minimum"]["attributes"]["capped_by"] == "100"
    assert on["minimum"]["attributes"]["raw_value"] == off["minimum"]["attributes"]["raw_value"]
    assert on["target"]["attributes"]["raw_value"] == off["target"]["attributes"]["raw_value"]
    assert on["excess"] == off["excess"]
    # a sunny week on a big pack: target 70, the minimum is the floor alone, nothing capped
    sunny = PL.plan_all(NOW, {k: 0.5 for k in KEYS}, day_sun(3.0), 50.0, 50.0, 100.0, {**cfg, "minimum_cap": True})
    assert sunny["target"]["value"] == 70
    assert sunny["minimum"]["value"] == 10 and sunny["minimum"]["attributes"]["capped_by"] is None
    # the sun outruns a small pack: the raw target is below 0, so the minimum is held at 0 by it
    small = PL.plan_all(NOW, {k: 0.2 for k in KEYS}, day_sun(3.0), 20.0, 50.0, 100.0, {**cfg, "minimum_cap": True})
    assert small["target"]["attributes"]["raw_value"] < 0
    assert (small["minimum"]["value"], small["minimum"]["attributes"]["capped_by"]) == (0, "target")
    assert small["target"]["value"] == 0                             # held at the minimum


def test_the_target_is_held_above_the_minimum_by_the_offset():
    """Kozolec, 2026-12-06: target 11 (a sunny week ahead) under minimum 16 (the night's dip)."""
    cfg = {"days": 5, "production_scale": 1.0, "consumption_scale": 1.0, "floor": 10, "hold_above_minimum": True,
           "weights": {"target": ((24, 0.9), (24, 0.9)), "minimum": ((48, 0.5), (48, 0.5)), "excess": ((24, 0), (24, 0))}}
    use, sun = {k: 0.2 for k in KEYS}, day_sun(3.0)
    raw = PL.plan_all(NOW, use, sun, 20.0, 50.0, 100.0, cfg)
    t, m = raw["target"], raw["minimum"]["value"]
    assert t["attributes"]["raw_value"] < m and t["value"] == m and t["attributes"]["held_by_minimum"]
    held = PL.plan_all(NOW, use, sun, 20.0, 50.0, 100.0, {**cfg, "target_offset": 5})
    assert held["target"]["value"] == m + 5
    # a target already above the minimum + offset is left alone
    sunny = PL.plan_all(NOW, {k: 0.5 for k in KEYS}, sun, 50.0, 50.0, 100.0, {**cfg, "target_offset": 5})
    assert sunny["target"]["value"] == 70 and not sunny["target"]["attributes"]["held_by_minimum"]


def test_the_margin_leaves_more_room_and_the_target_stays_within_0_100():
    """Sean's site, 2026-12-07: the slots follow the target, 10 points below the forecast's room."""
    cfg = {"days": 5, "production_scale": 1.0, "consumption_scale": 1.0, "floor": 10, "hold_above_minimum": True, "target_offset": 5,
           "weights": {"target": ((24, 0.9), (24, 0.9)), "minimum": ((48, 0.5), (48, 0.5)), "excess": ((24, 0), (24, 0))}}
    use, sun = {k: 0.5 for k in KEYS}, day_sun(3.0)
    t = PL.plan_all(NOW, use, sun, 50.0, 50.0, 100.0, {**cfg, "target_margin": 10})["target"]
    assert t["value"] == 60 and t["attributes"]["top_buffer"] == 10
    # a dull week: the minimum holds the target far above 100 - it is kept at 100
    dull = PL.plan_all(NOW, {k: 3.0 for k in KEYS}, day_sun(0.1), 5.0, 50.0, 100.0, {**cfg, "target_margin": 10})
    assert dull["target"]["value"] == 100 and dull["minimum"]["attributes"]["raw_value"] > 100


def test_the_max_soc_keeps_room_only_for_the_surplus_above_the_export_limit():
    """2026-12-11 (the owner): a site that may export needs room in the pack only
    for what the sun makes above its use and the export limit. One flat day from
    10:00: surpluses 1.3 1.9 2.5 1.9 1.3 0.7 0.1 kWh peak S at 9.7 kWh; with
    1 kW leaving by the grid 0.3 0.9 1.5 0.9 0.3, 3.9 kWh."""
    flat = ((1e9, 0), (1e9, 0))
    cfg = {"days": 1, "production_scale": 1.0, "consumption_scale": 1.0, "floor": 0,
           "weights": {n: flat for n in ("target", "minimum", "excess")}}
    use, sun = {k: 0.5 for k in KEYS}, day_sun(3.0)
    none = PL.plan_all(NOW, use, sun, 50.0, 50.0, 100.0, cfg)["target"]
    some = PL.plan_all(NOW, use, sun, 50.0, 50.0, 100.0, {**cfg, "export_limit": 1.0})["target"]
    assert none["value"] == round(100 - 9.7 / 50 * 100) == 81
    assert some["value"] == round(100 - 3.9 / 50 * 100) == 92 and some["attributes"]["export_limit_kw"] == 1.0


def test_each_number_can_leave_its_own_loads_out_of_the_house_forecast():
    """2026-12-11 (the owner): a charger left out of the Max SOC only - the
    minimum still plans on the whole house."""
    flat = ((1e9, 0), (1e9, 0))
    cfg = {"days": 1, "production_scale": 1.0, "consumption_scale": 1.0, "floor": 0,
           "weights": {n: flat for n in ("target", "minimum", "excess")}}
    house, without = {k: 1.0 for k in KEYS}, {k: 0.5 for k in KEYS}
    sun = day_sun(3.0)
    both = PL.plan_all(NOW, house, sun, 50.0, 50.0, 100.0, cfg)
    split = PL.plan_all(NOW, house, sun, 50.0, 50.0, 100.0, cfg, use_for={"target": without})
    assert split["minimum"] == both["minimum"]
    assert split["target"]["value"] < both["target"]["value"]


def test_a_grid_tied_site_holds_the_target_above_the_floor_not_the_minimum():
    """Sean's site, 2026-12-07: the grid carries the dull week, so the dip must not fill the pack."""
    cfg = {"days": 5, "production_scale": 1.0, "consumption_scale": 1.0, "floor": 10, "target_offset": 5,
           "target_margin": 10, "hold_above_minimum": False,
           "weights": {"target": ((24, 0.9), (24, 0.9)), "minimum": ((48, 0.5), (48, 0.5)), "excess": ((24, 0), (24, 0))}}
    dull = PL.plan_all(NOW, {k: 3.0 for k in KEYS}, day_sun(0.1), 5.0, 50.0, 100.0, cfg)
    t = dull["target"]
    assert dull["minimum"]["value"] == 100 and dull["minimum"]["attributes"]["raw_value"] > 100
    assert t["value"] == t["attributes"]["raw_value"] < 100
    assert t["attributes"]["held_by"] is None and not t["attributes"]["held_by_minimum"]
    # a sunny week: room for more than the pack - held at floor + offset
    sunny = PL.plan_all(NOW, {k: 0.2 for k in KEYS}, day_sun(30.0), 10.0, 50.0, 100.0, cfg)["target"]
    assert sunny["value"] == 15 and sunny["attributes"]["held_by"] == "floor"

def test_the_absorption_rate_is_what_the_full_hours_pull():
    full = [(NOW + timedelta(hours=h), 1.9) for h in range(8)]          # a 1.9 kW element, eight full hours
    ends = [(NOW + timedelta(hours=100 + h), 0.4) for h in range(4)]    # part hours at the ends of runs
    standby = [(NOW + timedelta(hours=200 + h), 0.01) for h in range(50)]
    assert PL.absorption_rate(full + ends + standby) == 1.9             # standby and part hours do not drag it down
    assert PL.absorption_rate(full[:4]) is None                         # too few active hours to believe
    assert PL.absorption_rate([]) is None and PL.absorption_rate([(NOW, None)]) is None


def test_a_cycling_thermostats_rate_is_its_full_hours_not_its_mean():
    hours = [1.0, 0.3, 1.0, 0.5, 1.0, 1.0, 0.2, 1.0, 0.6, 1.0]          # a heater with a duty cycle
    assert PL.absorption_rate([(NOW + timedelta(hours=i), v) for i, v in enumerate(hours)]) == 1.0


def test_a_named_loads_rate_reads_its_hourly_wh_as_kw():
    hourly = {NOW.timestamp() + i * 3600.0: 1900.0 for i in range(8)}      # Wh an hour: 1.9 kW
    hourly.update({NOW.timestamp() + (100 + i) * 3600.0: 400.0 for i in range(4)})
    assert PL.rate_from_wh(hourly) == 1.9
    assert PL.rate_from_wh({}) is None and PL.rate_from_wh({NOW.timestamp(): 1900.0}) is None


def _whole_days(use_at):
    """Sun (kWh, a triangle 08-16 h) and use (kWh an hour, ``use_at(day, hour)``) by the hour for
    eight days from local midnight today, and the hour keys of the horizon from ``now``'s hour."""
    midnight = NOW.replace(hour=0, minute=0)
    sun = {}
    for k in PL.hour_keys(midnight, 192):
        t = datetime.fromtimestamp(k, TZ)
        sun[k] = max(0.0, 3.0 * (1 - abs(t.hour - 12) / 5)) if 7 <= t.hour <= 17 else 0.0
    use = lambda now: {k: use_at((datetime.fromtimestamp(k, TZ).date() - NOW.date()).days,   # noqa: E731
                                 datetime.fromtimestamp(k, TZ).hour) for k in PL.hour_keys(now, 168)}
    return sun, use


def test_base_consumption_is_the_lower_days_tenth_percentile_of_daylight_hours_in_watts():
    low = {(0, 13): 0.3, (0, 14): 0.3, (1, 12): 0.2, (1, 13): 0.2, (1, 3): 0.05, (0, 22): 0.01}   # a dip each day; the night's are not daylight
    sun, use = _whole_days(lambda d, h: low.get((d, h), 0.5))
    got = PL.base_consumption(NOW, use(NOW), sun, TZ)
    assert got["value"] == 200, got                                      # kWh an hour x 1000, tomorrow's is lower
    assert got["attributes"]["today"]["watts"] == 300 and got["attributes"]["tomorrow"]["watts"] == 200
    assert got["attributes"]["tomorrow"]["at"].startswith("2026-10-18T12:00") and got["attributes"]["today"]["at"].startswith("2026-10-17T13:00")
    low[(0, 13)] = low[(0, 14)] = 0.1
    assert PL.base_consumption(NOW, use(NOW), sun, TZ)["value"] == 100   # and today's, when it is the lower


def test_one_odd_hour_is_not_the_base():
    """Kozolec 2026-10-19: 8 W at tomorrow 11:00 against a day of 170-500 W. The lowest hour is still
    published (``minimum_watts``), the figure is the 10th percentile."""
    sun, use = _whole_days(lambda d, h: 0.008 if (d, h) == (1, 11) else 0.5)
    got = PL.base_consumption(NOW, use(NOW), sun, TZ)
    tomorrow = got["attributes"]["tomorrow"]
    assert tomorrow["minimum_watts"] == 8 and 380 < tomorrow["watts"] < 420, tomorrow
    assert got["value"] == 402 and got["attributes"]["today"]["watts"] == 500 and tomorrow["hours"] == 9
    assert PL._percentile([5.0], 0.1) == 5.0 and PL._percentile([1.0, 2.0], 0.5) == 1.5


def test_base_consumption_counts_only_daylight_hours_the_horizon_still_has():
    sun, use = _whole_days(lambda d, h: 0.05 if h < 7 or h >= 18 else (0.4 if d == 0 else 0.6))
    late = NOW.replace(hour=14, minute=5)                               # today's daylight is half gone
    got = PL.base_consumption(late, use(late), sun, TZ)
    assert got["attributes"]["today"]["hours"] == 3 and got["value"] == 400    # 14, 15, 16 h; the night's 50 W is not it
    evening = NOW.replace(hour=20, minute=0)                            # no daylight left today: unknown, tomorrow stands
    got = PL.base_consumption(evening, use(evening), sun, TZ)
    assert got["attributes"]["today"] is None and got["value"] == 600


def test_base_consumption_is_unknown_without_a_forecast_for_either_day():
    sun, use = _whole_days(lambda d, h: 0.5)
    assert PL.base_consumption(NOW, {}, sun, TZ) is None                # no house forecast
    assert PL.base_consumption(NOW, use(NOW), {}, TZ) is None           # no sun forecast: no daylight
    dark = {k: 0.0 for k in sun}
    assert PL.base_consumption(NOW, use(NOW), dark, TZ) is None
    today_only = {k: v for k, v in sun.items() if datetime.fromtimestamp(k, TZ).date() == NOW.date()}
    got = PL.base_consumption(NOW, use(NOW), today_only, TZ)            # the sun forecast ends tonight: tomorrow unknown
    assert got["value"] == 500 and got["attributes"]["tomorrow"] is None


def test_max_soc_by_hour_starts_at_the_one_in_force_and_follows_the_planner():
    """#7: the floor follows Max SOC hour by hour - each forecast hour re-plans with that hour as now; an hour
    the horizon cannot cover keeps the last value."""
    cfg = {"days": 1, "production_scale": 1.0, "consumption_scale": 1.0, "floor": 10,
           "weights": {n: ((1e9, 0), (1e9, 0)) for n in ("target", "minimum", "excess")}}
    use = {k: 0.5 for k in KEYS[:72]}
    sun = {k: v for k, v in day_sun(3.0).items() if k in use}
    keys = KEYS[:72]
    by_hour = PL.max_soc_by_hour(keys, TZ, 77, use, sun, 50.0, 90.0, cfg)
    assert by_hour[keys[0]] == 77                                     # the hour under way: the Max SOC in force
    one = PL.plan_all(datetime.fromtimestamp(keys[5], TZ), use, sun, 50.0, None, 90.0, cfg)["target"]["value"]
    assert by_hour[keys[5]] == one
    last = PL.plan_all(datetime.fromtimestamp(keys[48], TZ), use, sun, 50.0, None, 90.0, cfg)["target"]["value"]
    assert by_hour[keys[71]] == last                                  # past the horizon's reach: held
