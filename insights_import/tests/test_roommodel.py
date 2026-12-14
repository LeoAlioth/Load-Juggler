"""Room model: the fit recovers a known room, gives up when the data cannot carry it, and the derived figures."""
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import load, run_main  # noqa: E402

RM = load("insights.roommodel")
H = 3600.0
C_WH, UA, G, S_GAIN = 300.0, 35.0, 110.0, 25.0     # the room: Wh/K, W/K, W, W per kW of sun


def outdoor_at(day_frac):
    """Degrees: a daily swing on a slow drift between about 2 and 16 C."""
    return 9.0 + 6.0 * math.sin(day_frac / 4.5) + 3.0 * math.sin(day_frac * 2 * math.pi - 2.0)


def sun_at(day_frac):
    return max(0.0, math.sin((day_frac % 1.0 - 0.25) * 2 * math.pi)) * 3.0     # kW


def simulate(days, heater_w=1000.0, with_sun=True, rng=None, offset=0.0, step=0.2):
    """Hourly (temps, energy, outdoor, sun) of a thermostat room, minute steps, T&H steps of ``step``."""
    rng = rng or random.Random(1)
    t_in, on = 20.0, False
    temps, energy, outdoor, sun = {}, [], {}, {}
    for h in range(days * 24 + 1):
        key = h * H
        temps[key] = round((t_in + offset) / step) * step
        outdoor[key] = round(outdoor_at(h / 24.0) + rng.gauss(0, 0.1), 1)
        if h == days * 24:
            break
        kwh, s_sum = 0.0, 0.0
        for m in range(60):
            frac = (h + m / 60.0) / 24.0
            if t_in < 19.0:
                on = True
            elif t_in > 20.0:
                on = False
            p = heater_w if on else 0.0
            s = sun_at(frac) if with_sun else 0.0
            to = outdoor_at(frac)
            t_in += (p - UA * (t_in - to) + G + S_GAIN * s) / C_WH / 60.0
            kwh += p / 60.0 / 1000.0
            s_sum += s / 60.0
        energy.append((key, kwh))
        sun[key] = s_sum
    return temps, energy, outdoor, sun


def fitted(days=10, with_sun=True, **kw):
    temps, energy, outdoor, sun = simulate(days, with_sun=with_sun, **kw)
    rows = RM.hourly_rows(temps, energy, outdoor, sun if with_sun else None)
    why = {}
    return RM.fit(rows, RM.quantum(temps), why), why


def test_the_fit_recovers_the_room():
    m, why = fitted()
    assert m is not None, why
    assert abs(m.ua_w_per_k - UA) < 0.2 * UA
    assert abs(m.c_kwh_per_k * 1000 - C_WH) < 0.3 * C_WH
    assert abs(m.g_w - (G)) < 0.5 * G + 20
    assert m.sun_gain is not None and abs(m.sun_gain - S_GAIN) < 0.5 * S_GAIN


def test_without_a_sun_series_the_constant_takes_the_mean_sun():
    m, why = fitted(with_sun=False)
    assert m is not None, why
    assert m.sun_gain is None
    assert abs(m.ua_w_per_k - UA) < 0.3 * UA


def test_a_constant_sensor_offset_does_not_move_ua_or_c():
    a, _ = fitted(offset=0.0)
    b, _ = fitted(offset=3.0)
    assert a is not None and b is not None
    assert abs(a.ua_w_per_k - b.ua_w_per_k) < 0.1 * a.ua_w_per_k
    assert abs(a.c_kwh_per_k - b.c_kwh_per_k) < 0.1 * a.c_kwh_per_k
    assert abs((b.g_w - a.g_w) - 3.0 * UA) < 0.25 * 3.0 * UA    # a sensor reading 3 K warm: the constant takes UA x 3 K


def test_too_few_hours_is_unknown():
    m, why = fitted(days=2)
    assert m is None and "usable hours" in why["reason"]


def test_a_heater_that_never_runs_is_unknown():
    temps, energy, outdoor, sun = simulate(10)
    rows = RM.hourly_rows(temps, [(t, 0.0) for t, _ in energy], outdoor, sun)
    why = {}
    assert RM.fit(rows, RM.quantum(temps), why) is None and "heater drew" in why["reason"]


def test_a_flat_outdoor_temperature_is_unknown():
    temps, energy, outdoor, sun = simulate(10)
    flat = {t: 8.0 for t in outdoor}
    rows = RM.hourly_rows(temps, energy, flat, sun)
    why = {}
    assert RM.fit(rows, RM.quantum(temps), why) is None and "too little" in why["reason"]


def test_a_stalled_sensor_is_unknown():
    temps, energy, outdoor, sun = simulate(10)
    stalled = {t: 20.0 for t in temps}
    rows = RM.hourly_rows(stalled, energy, outdoor, sun)
    assert RM.fit(rows, 0.2, {}) is None


def test_a_room_that_changes_halfway_is_unknown():
    temps, energy, outdoor, sun = simulate(10)
    rows = RM.hourly_rows(temps, energy, outdoor, sun)
    # the second half loses heat three times as fast (a window left open): the halves disagree
    bent = [r if i < len(rows) // 2 else RM.Row(r.t, r.dt_k - 2.0 * UA / C_WH * r.d_k, r.p_w, r.d_k, r.sun)
            for i, r in enumerate(rows)]
    why = {}
    assert RM.fit(bent, RM.quantum(temps), why) is None, why


def test_derived_figures_follow_the_closed_form():
    m = RM.RoomModel(0.3, 35.0, 110.0, None, 200, 80, 0.2, 10.0, 10.0, 0.1)
    assert abs(m.coast_hours - 300 / 35.0) < 1e-9
    # 20 C inside, 10 C outside: loss 350 - 110 = 240 W
    assert abs(m.loss_w(20.0, 10.0) - 240.0) < 1e-9
    # holding 20 C for 24 hours at 10 C outdoors: 24 x 240 W, within a 1 kW rating
    assert abs(RM.daily_energy(m, 20.0, [10.0] * 24, 1000.0) - 24 * 0.240) < 1e-9
    # a mild hour (loss below zero) asks for nothing, a bitter hour is capped at the rating
    assert RM.daily_energy(m, 20.0, [19.0], 1000.0) == 0.0
    assert RM.daily_energy(m, 20.0, [-40.0], 1000.0) == 1.0
    # 2 K to go, 1 kW heater: held 0.6 kWh, net 1000 - 240 (about) so about 0.6 h of loss
    room = RM.room_to_absorb(m, 18.0, 20.0, 10.0, 1000.0)
    assert 0.6 < room < 0.8
    assert RM.room_to_absorb(m, 21.0, 20.0, 10.0, 1000.0) == 0.0
    assert RM.room_to_absorb(m, None, 20.0, 10.0, 1000.0) is None
    # a heater below the loss: it is held to the horizon at its own rate
    assert RM.room_to_absorb(m, 18.0, 20.0, -40.0, 200.0, horizon_h=12.0) <= 200 * 12 / 1000.0


def test_the_days_of_each_mode_follow_their_setpoints():
    m = RM.RoomModel(0.3, 35.0, 110.0, None, 200, 80, 0.2, 10.0, 10.0, 0.1)
    outdoor = {h * H: 10.0 for h in range(48)}
    got = RM.daily_by_mode(m, {"away": 7.0, "normal": 20.0, "boost": 24.0}, outdoor, 1000.0, [(0.0, 24 * H), (24 * H, 48 * H)])
    assert got["away"] == [0.0, 0.0]                                   # 7 C holds itself against 10 C outdoors
    assert abs(got["normal"][0] - 24 * 0.240) < 0.01 and got["boost"][0] > got["normal"][0]
    short = RM.daily_by_mode(m, {"normal": 20.0}, {h * H: 10.0 for h in range(30)}, 1000.0, [(0.0, 24 * H), (24 * H, 48 * H)])
    assert short["normal"][1] is None                                  # a day with an unknown hour is unknown


SP = {"away": 3.0, "normal": 16.0, "boost": 24.0}


def test_boost_share_counts_away_hours():
    # a day each at away, normal and boost, and a boost hour in four of the next day's normal: away hours are in the base
    targets = {h * H: (3.0 if h < 24 else 16.0 if h < 48 else 24.0) for h in range(72)}
    now = 71 * H
    sh = RM.mode_shares(targets, SP, now)
    assert all(abs(v - 1 / 3) < 1e-9 for v in sh.values())
    assert abs(RM.boost_share(targets, SP, now) - 1 / 3) < 1e-9
    # only the last 7 days count: older boost hours fall out
    old = {h * H: 24.0 for h in range(100)}
    old.update({(300 + h) * H: 3.0 for h in range(168)})
    assert RM.boost_share(old, SP, 468 * H) == 0.0
    assert RM.boost_share({0.0: 24.0}, SP, 1 * H) == 0.5                        # too few hours: halfway


def _modes(operating_mode, targets=None, **kw):
    m = RM.RoomModel(0.5, 35.0, 80.0, None, 200, 80, 0.2, 10.0, 10.0, 0.1)
    outdoor = {h * H: 5.0 for h in range(48)}
    targets = targets or {h * H: (24.0 if h % 5 == 0 else 3.0) for h in range(168)}     # a fifth at boost, the rest away
    return m, RM.modes_figures(m, SP, 1000.0, outdoor, {}, {}, {}, targets, [(0.0, 24 * H), (24 * H, 48 * H)], 167 * H,
                               operating_mode, **kw)


def test_expected_follows_the_rooms_mode():
    _, away = _modes("Freeze Protection")
    day = away["today_kwh"]
    s = away["boost_share"]
    assert abs(s - 34 / 168) < 0.01 and away["base"] == "away"
    assert abs(day["expected"] - ((1 - s) * day["away"] + s * day["boost"])) < 0.05     # s is published rounded
    for mode in ("Normal", "Solar Priority"):
        _, normal = _modes(mode)
        d = normal["today_kwh"]
        assert normal["base"] == "normal" and abs(d["expected"] - ((1 - s) * d["normal"] + s * d["boost"])) < 0.05
    assert day["expected"] < normal["today_kwh"]["expected"]
    # the mode cannot be read: the three-way split of the target history (here 4/5 away, 1/5 boost)
    _, hist = _modes(None)
    d = hist["today_kwh"]
    assert hist["base"] == "history"
    assert abs(d["expected"] - (0.8 * d["away"] + 0.2 * d["boost"])) < 0.15


def test_a_room_above_its_setpoint_coasts_first():
    m = RM.RoomModel(0.5, 35.0, 80.0, None, 200, 80, 0.2, 10.0, 10.0, 0.1)
    flat = RM.daily_energy(m, 16.0, [5.0] * 24, 1000.0)
    coast = RM.daily_energy(m, 16.0, [5.0] * 24, 1000.0, t_start=20.0)
    assert abs(flat - coast - 0.5 * 4.0) < 1e-9                                  # C x 4 K held above the setpoint
    assert RM.daily_energy(m, 16.0, [5.0] * 24, 1000.0, t_start=15.0) == flat    # below it: nothing to coast
    assert RM.daily_energy(m, 16.0, [5.0] * 24, 1000.0, t_start=40.0) == 0.0     # never below zero
    got = RM.daily_by_mode(m, {"away": 3.0}, {h * H: 5.0 for h in range(48)}, 1000.0, [(0.0, 24 * H), (24 * H, 48 * H)], t_start=[20.0, None])
    assert got["away"][0] == 0.0 and got["away"][1] == 0.0                       # 3 C holds itself at 5 C outdoors anyway


def test_forecast_hours_get_the_same_sun_as_measured_hours():
    m = RM.RoomModel(0.5, 35.0, 80.0, 40.0, 200, 80, 0.2, 10.0, 10.0, 0.1)        # 40 W per kWh/h of sun
    out = {h * H: 5.0 for h in range(48)}
    sun = {h * H: 1.5 for h in range(8, 16)}                                         # kWh per hour, measured on day 1
    sun_fc = {(24 + h) * H: 1.5 for h in range(8, 16)}                               # the same kWh, forecast on day 2
    got = RM.modes_figures(m, SP, 1000.0, {k: v for k, v in out.items() if k < 24 * H}, {k: v for k, v in out.items() if k >= 24 * H},
                           sun, sun_fc, {}, [(0.0, 24 * H), (24 * H, 48 * H)], 24 * H)
    assert got["today_kwh"]["normal"] == got["tomorrow_kwh"]["normal"]
    assert got["today_kwh"]["normal"] < RM.daily_by_mode(m, {"n": 16.0}, out, 1000.0, [(0.0, 24 * H)])["n"][0]   # the sun did lower it


def test_a_short_hole_in_the_outdoor_series_is_bridged():
    m = RM.RoomModel(0.5, 35.0, 80.0, None, 200, 80, 0.2, 10.0, 10.0, 0.1)
    holed = {h * H: 5.0 for h in range(24) if h != 5}
    assert RM.daily_by_mode(m, {"n": 16.0}, holed, 1000.0, [(0.0, 24 * H)])["n"][0] is not None
    long = {h * H: 5.0 for h in range(24) if h not in (5, 6, 7)}
    assert RM.daily_by_mode(m, {"n": 16.0}, long, 1000.0, [(0.0, 24 * H)])["n"][0] is None


def test_merged_hours_keep_old_rows_take_fresh_ones_and_prune():
    old = {str(int(h * H)): [20.0, 0.1, 9.0, None, 20.0] for h in range(0, 10)}
    now = 100 * H
    merged, temps, energy, outdoor, sun, targets = RM.merge_hours(
        old, {99 * H: 21.0, 100 * H: 21.5}, [(99 * H, 0.4), (100 * H, 0.2)], {99 * H: 8.0}, {99 * H: 1.0}, {99 * H: 24.0}, now)
    assert temps[99 * H] == 21.0 and temps[100 * H] == 21.5
    assert (99 * H, 0.4) in energy and all(t < now for t, _ in energy)         # the running hour's kWh is not taken
    assert outdoor[99 * H] == 8.0 and sun == {99 * H: 1.0} and targets[99 * H] == 24.0
    assert str(int(5 * H)) in merged                                            # inside the keep window: stays
    gone, *_ = RM.merge_hours(old, {}, [], {}, {}, {}, now, keep_days=1)
    assert str(int(5 * H)) not in gone                                          # outside it: pruned


def test_live_rows_pick_the_attribute_as_it_stood_at_the_hour():
    import roommodel_bench as RB
    states = [(10 * H, {"modes": {"tomorrow_kwh": {"expected": 1.0}}}),
              (17 * H, {"modes": {"tomorrow_kwh": {"expected": 2.0}}}),      # the last one up to 18:00
              (19 * H, {"modes": {"tomorrow_kwh": {"expected": 3.0}}})]      # after: not seen yet
    path = ("modes", "tomorrow_kwh", "expected")
    assert RB.attr_at(states, 18 * H, path) == 2.0
    assert RB.attr_at(states, 18 * H, ("modes", "today_kwh", "expected")) is None     # absent: unknown, not zero
    assert RB.attr_at(states, 9 * H, path) is None                                     # no state yet: dropped, not filled


def test_live_rows_read_the_model_sensor_and_fall_back_to_the_snapshots():
    import roommodel_bench as RB
    snap = [(10 * H, {"modes": {"tomorrow_kwh": {"expected": 1.0}}, "tomorrow_kwh": 4.0})]
    model = [(17 * H, {"tomorrow_kwh": {"expected": 2.0}, "boost_share": 0.1})]
    path = ("modes", "tomorrow_kwh", "expected")
    assert RB.live_attr({"fc": snap, "model": model}, 18 * H, path) == 2.0                 # the recorded sensor first
    assert RB.live_attr({"fc": snap, "model": model}, 18 * H, ("modes", "boost_share")) == 0.1
    assert RB.live_attr({"fc": snap, "model": []}, 18 * H, path) == 1.0                    # none recorded: the snapshot
    assert RB.live_attr({"fc": snap, "model": model}, 18 * H, ("tomorrow_kwh",)) == 4.0    # the spread stays on fc


def test_the_spread_is_read_from_the_model_sensor_when_it_has_it():
    import roommodel_bench as RB
    fc = [(10 * H, {"tomorrow_kwh": 4.0, "today_kwh": 3.0})]
    model = [(17 * H, {"spread_tomorrow_kwh": 5.0, "spread_today_kwh": 6.0})]
    assert RB.live_attr({"fc": fc, "model": model}, 18 * H, ("tomorrow_kwh",)) == 5.0
    assert RB.live_attr({"fc": fc, "model": model}, 18 * H, ("today_kwh",)) == 6.0
    assert RB.live_attr({"fc": fc, "model": [(17 * H, {"boost_share": 0.1})]}, 18 * H, ("tomorrow_kwh",)) == 4.0   # an older sensor row


def test_days_with_a_silent_room_thermometer_are_left_out():
    import roommodel_bench as RB
    d = 86400.0
    # readings every hour, then silence from 17:30 on day 2 until 09:00 on day 4 (the Bee Room, 2026-11-30)
    tin = [(i * H, 5.0) for i in range(0, 41)] + [(2 * d + 9 * H, 2.8)]
    gaps = RB.stale_gaps(tin, 60 * H)
    assert gaps == [(40 * H, 2 * d + 9 * H)]
    assert RB.stale_day(gaps, 1 * d, 2 * d) is True and RB.stale_day(gaps, 0.0, 1 * d) is False
    assert RB.stale_day(gaps, 2 * d, 3 * d) is True
    assert RB.stale_day(gaps, 3 * d, 4 * d) is False
    short, long = (RB.STALE_H - 1) * H, (RB.STALE_H + 1) * H
    assert RB.stale_gaps([(0.0, 5.0)], short) == [] and RB.stale_gaps([(0.0, 5.0)], long) == [(0.0, long)]     # silent to the end of the window
    assert RB.stale_day([], 0.0, d) is False


UA_OUT, UA_GND, T_GND = 25.0, 15.0, 4.0        # a room that also leaks to the ground at a nearly fixed temperature


def simulate_ground(blocks, cold_set=3.0, warm_set=20.0, heater_w=1000.0, step=0.2, seed=3):
    """Alternating 2-day blocks of a warm room (setpoint 20) and a cold one (setpoint 3) with a ground link."""
    rng = random.Random(seed)
    t_in, on = 20.0, False
    temps, energy, outdoor = {}, [], {}
    for h in range(blocks * 48 + 1):
        key = h * H
        temps[key] = round(t_in / step) * step
        outdoor[key] = round(outdoor_at(h / 24.0) - ((h // 48) % 2) * 10.0 + rng.gauss(0, 0.1), 1)     # colder in the cold blocks
        if h == blocks * 48:
            break
        sp = cold_set if (h // 48) % 2 else warm_set
        kwh = 0.0
        for m in range(60):
            if t_in < sp - 0.5:
                on = True
            elif t_in > sp:
                on = False
            p = heater_w if on else 0.0
            to = outdoor_at((h + m / 60.0) / 24.0) - ((h // 48) % 2) * 10.0
            t_in += (p - UA_OUT * (t_in - to) - UA_GND * (t_in - T_GND)) / C_WH / 60.0
            kwh += p / 60.0 / 1000.0
        energy.append((key, kwh))
    return temps, energy, outdoor


def test_a_room_with_a_ground_link_is_judged_at_3_degrees_by_the_separate_coefficients():
    temps, energy, outdoor = simulate_ground(8)
    rows = RM.hourly_rows(temps, energy, outdoor)
    truth = 24 * max(UA_OUT * (3.0 - (-2.0)) + UA_GND * (3.0 - T_GND), 0.0) / 1000.0           # kWh to hold 3 C at -2 C
    cold = [-2.0] * 24
    was = RM.SEPARATE_COEFFICIENTS
    try:
        RM.SEPARATE_COEFFICIENTS = False
        one = RM.fit(rows, RM.quantum(temps))
        RM.SEPARATE_COEFFICIENTS = True
        two = RM.fit(rows, RM.quantum(temps), why := {})
    finally:
        RM.SEPARATE_COEFFICIENTS = was
    assert two is not None, why
    assert abs(RM.daily_energy(two, 3.0, cold, 1000.0) - truth) <= 0.10 * truth
    # the single UA does not hold: refused, or far off (the 2026-11-29 Bee Room: 2.57 kWh modelled against 1.09)
    assert one is None or abs(RM.daily_energy(one, 3.0, cold, 1000.0) - truth) > 0.10 * truth


if __name__ == "__main__":
    run_main(globals())
