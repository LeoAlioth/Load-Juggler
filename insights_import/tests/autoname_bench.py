"""The auto-naming bar against real pairs (INS-21; plan docs/auto-naming-plan.md).

    python3 tests/autoname_bench.py                # data/autoname/{home,kozolec,andrejg}.json + lib_{home,kozolec}.json

Two sources per site, both read-only:
  * the LIVE export of the detected-loads sensor's `pairs` attribute (with
    the owner's names; carries no first/last-seen or level count, so those
    tests are skipped or read from the description),
  * `lib_<site>.json`: a production-style replay of the last ten days
    (`tools/dumplib.py` style: every meter's pairs with all fields, NO
    names - a replay has none).
Prints, per source, every pair that clears the bar and, for the export,
each hand-named load with what stopped it.
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import load  # noqa: E402

A = load("insights.autoname")
DATA = Path(__file__).resolve().parents[1] / "data" / "autoname"


def facts_from_export(s: dict, names: dict) -> "A.Facts":
    m = re.search(r"over ([\d.]+) (days|h)\b", s.get("description", ""))
    span = None if not m else float(m.group(1)) / (1.0 if m.group(2) == "days" else 24.0)
    g = s.get("guess") or {}
    return A.Facts(ref=("", s["id"]), phases=s["phases"].lower(), watts=float(sum(s["watts_by_phase"].values())),
                   duration_s=float(s["typical_duration_s"]), interval_s=s["typical_interval_s"], count=s["count"],
                   span_days=span, evidence=s["evidence"], hour_wh=s["hour_wh"], day_wh=s["day_wh"],
                   guess_kind=g.get("kind"), guess_confidence=g.get("confidence") or 0.0,
                   appliance=g.get("appliance"), named=names.get(s["id"]))


def facts_from_lib(s: dict) -> "A.Facts":
    g = s.get("guess") or {}
    return A.Facts(ref=(s["meter"], s["id"]), phases=s["phases"], watts=float(s["watts"]), duration_s=s["duration_s"],
                   interval_s=s["interval_s"], count=s["count"],
                   span_days=(s["last_seen"] - s["first_seen"]) / 86400.0, evidence=s["evidence"],
                   hour_wh=s["hour_wh"], day_wh=s["day_wh"], level_count=s["level_count"],
                   interval_mad=s["interval_mad"], guess_kind=g.get("kind"),
                   guess_confidence=g.get("confidence") or 0.0, appliance=g.get("appliance"), named=s.get("name"))


def line(f) -> str:
    return (f"{f.ref[0] or 'main':>10} #{f.ref[1]:<6} {f.phases:3s} {f.watts:6.0f} W run {f.duration_s:6.0f} s "
            f"every {f.interval_s or 0:7.0f} s x{f.count:<5} ev {f.evidence:.2f} busy {A.busy_hours(f.hour_wh):2d}")


def main() -> None:
    for site in ("home", "kozolec", "andrejg"):
        path = DATA / f"{site}.json"
        if path.exists():
            d = json.loads(path.read_text())
            names = {r: n for n, refs in d["named_loads"].items() for r in refs if isinstance(r, int)}
            print(f"=== {site}: live export, {len(d['signatures'])} pairs, named {sorted(d['named_loads'])}")
            clearing, hand = [], []
            for s in d["signatures"]:
                f = facts_from_export(s, names)
                v = A.recognise(f)
                if f.named:
                    hand.append((f, v))
                elif v.kind:
                    clearing.append((f, v))
            for f, v in hand:
                print(f"  NAMED {f.named!r:22} {line(f)} -> {v.kind or 'no: nearest ' + str(v.nearest) + ' fails ' + ', '.join(v.failed)}")
            for f, v in clearing:
                print(f"  CLEARS {v.kind:7} {line(f)}")
            print(f"  -> {len(clearing)} unnamed load(s) clear the bar")
        path = DATA / f"lib_{site}.json"
        if path.exists():
            d = json.loads(path.read_text())
            rows = [(facts_from_lib(s), s) for s in d["sigs"]]
            clearing = [(f, A.recognise(f)) for f, _ in rows]
            clearing = [(f, v) for f, v in clearing if v.kind]
            print(f"=== {site}: ten-day replay, {len(rows)} pairs (every meter)")
            for f, v in clearing:
                print(f"  CLEARS {v.kind:7} {line(f)}")
            print(f"  -> {len(clearing)} clear the bar")


# ---------------------------------------------------------------- INS-22: joining fragments to a named fridge
#     python3 tests/autoname_bench.py join             # the exports: no run windows, so no overlap test (said so)
#     python3 tests/autoname_bench.py join SITE        # one replay (home | kozolec, fed, SLICE=6) with the day windows
C = load("insights.classify")
# the phases' measured noise (root AGENTS.md: Home 26 / 25 / 37 W, Kozolec 10 W): the exports carry none. Andrej's
# site's is not known - a STAND-IN of 10 W. The exports carry no power_mad either, so there the band is the noise.
EXPORT_NOISE = {"home": {"a": 26.0, "b": 25.0, "c": 37.0}, "kozolec": {"a": 10.0}, "andrejg": {"a": 10.0, "b": 10.0, "c": 10.0}}
# Andrej's truth (the owner's hand joins of 2026-10-20): #72, #8 and #37 one fridge. The export is from before that
# morning, so #8 alone wears the name; #72 is named here as the owner did, #37 must join; #929 / #109 (63 / 53 W) must not - not in it.
ANDREJ_FRIDGE = "Hladilnik A 70 W"
ANDREJ_MUST = {37, 89}       # #89: 69 W, 8 min, 11 runs - the plan's piece, under the naming bar


def join_exports() -> None:
    for site in ("andrejg", "home", "kozolec"):
        path = DATA / f"{site}.json"
        if not path.exists():
            continue
        d = json.loads(path.read_text())
        names = {r: n for n, refs in d["named_loads"].items() for r in refs if isinstance(r, int)}
        if site == "andrejg":
            names[72] = ANDREJ_FRIDGE                 # the owner's join of #72 into #8, the export's same morning
        rows = {s["id"]: s for s in d["signatures"]}
        facts = {i: facts_from_export(s, names) for i, s in rows.items()}
        facts = {i: A.Facts(**{**f.__dict__, "noise": max(EXPORT_NOISE[site].get(p, 0.0) for p in f.phases)})
                 for i, f in facts.items()}
        named = [(f.named, f) for f in facts.values() if f.named and C.appliance_from_name(f.named) == C.FRIDGE]
        print(f"=== {site}: live export, named fridges {sorted({n for n, _ in named})} - NO run windows: overlap not tested")
        joins = [(f, t) for f in facts.values() if (t := A.join_target(f, named, None))]
        kwh = sum(sum(f.day_wh) for f, _ in joins) / 1000.0
        print(f"  {len(joins)} join(s), {kwh:.2f} kWh over the export's week")
        for f, t in sorted(joins, key=lambda x: x[0].ref[1]):
            print(f"    {t!r:22} <- {line(f)}  {sum(f.day_wh) / 1000.0:.2f} kWh")
        if site == "andrejg":
            got = {f.ref[1] for f, _ in joins}
            print(f"    must join {sorted(ANDREJ_MUST)}: {sorted(ANDREJ_MUST & got)} made, {sorted(ANDREJ_MUST - got)} "
                  f"missed; {len(got - ANDREJ_MUST)} other join(s) {sorted(got - ANDREJ_MUST)}")


def join_replay(site: str) -> None:
    """One production-style replay (fed: every meter its own library, SLICE=6), scored by energy_bench: each fridge
    truth load names the signature holding most of its energy, as the owner would, and every other signature of that
    meter is put to join_target over the last DAY_WINDOWS_DAYS repaired days' windows. A join is
    RIGHT kWh as far as the fridge's truth credits it, OTHER kWh where another measured load is credited, UNKNOWN the
    rest (Kozolec's fridge truth judges the sessions its run finder found, about half)."""
    import bench as B
    import energy_bench as E
    captured = {}
    table = E._table

    def keep(per_pair, *a, **k):
        captured.setdefault("per_pair", per_pair)
        return table(per_pair, *a, **k)
    E._table = keep
    dials = ["SUBS=prod", "SLICE=6", *E._site_dials(site), *(["WORTH=1"] if site == "kozolec" else [])]
    res = E.energy(site, E._folder(site), dials)
    fleet = next(iter(B._RUNS.values()))[0]
    per_pair = captured["per_pair"]
    fridges = [n for n in ("Fridge A", "Fridge B", E.KITCHEN) if any(n in r for r in per_pair.values())]
    # the loads a joined piece's energy can be "another load's": the device meters and the fridges' truths - never a
    # circuit (Hiša, Mansarda, Delavnica), which holds every load under it
    measured = set(E._tables(site)["devices"]) | {n for r in per_pair.values() for n in r if n.startswith("Fridge ")} \
        | {E.KITCHEN}

    def where(sid):
        if isinstance(sid, int):
            return "", sid
        if isinstance(sid, str) and "#" in sid and not sid.split("#")[1].startswith("gone"):
            m, i = sid.split("#")
            return m, int(i)
        return None
    sig_rows = {}                                   # (meter, signature) -> [per_pair rows]
    for sid, row in per_pair.items():
        ref = where(sid)
        pair = fleet.pair(ref) if ref else None
        if pair is not None:
            sig_rows.setdefault((ref[0], pair.signature), []).append(row)

    def noise(det, pair):
        return max((det.phases[p].noise for p in pair.phases if p in det.phases), default=None)

    heads = {}                                      # (meter, signature) -> its biggest pair
    for meter, det in fleet.detectors():
        for p in det.pairs:
            k = (meter, p.signature)
            if k not in heads or p.count > heads[k].count:
                heads[k] = p
    named, windows, owned = [], {}, {}
    for n in fridges:
        best = max(sig_rows, key=lambda k: sum(r.get(n, 0.0) for r in sig_rows[k]))
        if best in owned:
            print(f"  {n}: its biggest signature is {owned[best]}'s already - not named")
            continue
        owned[best] = n
        det = fleet._det(best[0])
        head = heads[best]
        named.append((n, A.Facts(**{**A.facts_of((best[0], head.id), head, noise(det, head)).__dict__, "named": n})))
        windows[n] = det.day_windows.get(best[1], [])
        print(f"  named {n!r} on {best[0] or 'grid'} signature {best[1]}: {line(named[-1][1])} mad {head.power_mad:.1f} "
              f"noise {noise(det, head) or 0:.1f} W, {len(windows[n])} windows, "
              f"{sum(r.get(n, 0.0) for r in sig_rows[best]) / 1000.0:.2f} of its {sum(r.get(n, 0.0) for r in per_pair.values()) / 1000.0:.2f} kWh")
    pieces = []
    for (meter, sig), head in heads.items():
        if (meter, sig) in owned:
            continue
        det = fleet._det(meter)
        f = A.facts_of((meter, head.id), head, noise(det, head))
        windows[A.key_of(f.ref)] = det.day_windows.get(sig, [])
        rows = sig_rows.get((meter, sig), [])
        pieces.append((f, len(det.signature_of(head)), rows))
    print(f"=== {site}: replay {E._folder(site)} {' '.join(dials)}: {len(pieces)} unnamed signatures; "
          f"fridges' truth {', '.join(f'{n} {sum(r.get(n, 0.0) for r in per_pair.values()) / 1000.0:.2f} kWh' for n in fridges)}")
    # the near misses: every piece of a named fridge's meter and phases within 30 % of its watts, and what it fails
    for n, nf in named:
        for f, _, rows in pieces:
            if f.ref[0] == nf.ref[0] and f.phases == nf.phases and abs(f.watts - nf.watts) <= 0.3 * nf.watts:
                mine = windows.get(A.key_of(f.ref), [])
                print(f"    near {n!r}: {line(f)} band {A.join_band(nf):.1f} W, {len(mine)} win, "
                      f"{A.overlaps(mine, windows[n])} with it, one compressor beside "
                      f"{A.one_compressor_beside(mine, windows[n])}, {sum(r['total'] for r in rows) / 1000.0:.2f} kWh")
    if os.environ.get("JOIN_DUMP"):                 # the windows and attributions, to try a join rule without a replay
        near = [(f, rows) for f, _, rows in pieces
                if len(windows.get(A.key_of(f.ref), [])) >= A.JOIN_MIN_RUNS
                or any(f.ref[0] == nf.ref[0] and f.phases == nf.phases and abs(f.watts - nf.watts) <= 0.5 * nf.watts
                       for _, nf in named)]
        Path(os.environ["JOIN_DUMP"]).write_text(json.dumps({
            "named": [{"name": n, "facts": nf.__dict__, "windows": windows[n]} for n, nf in named],
            "pieces": [{"facts": f.__dict__, "windows": windows.get(A.key_of(f.ref), []),
                        "total": sum(r["total"] for r in rows) / 1000.0,
                        "by": {n: sum(r.get(n, 0.0) for r in rows) / 1000.0 for n in measured}} for f, rows in near]},
            default=list))
    out = []
    for f, npairs, rows in pieces:
        t = A.join_target(f, named, windows)
        if t:
            tot = sum(r["total"] for r in rows) / 1000.0
            right = sum(r.get(t, 0.0) for r in rows) / 1000.0
            other = {n: sum(r.get(n, 0.0) for r in rows) / 1000.0 for n in measured if n != t}
            other = {n: v for n, v in other.items() if v > 0.0005}
            out.append((f, t, npairs, tot, right, other))
    R = sum(x[4] for x in out)
    O = sum(sum(x[5].values()) for x in out)
    U = sum(x[3] for x in out) - R - O
    wrong = [x for x in out if sum(x[5].values()) > x[4]]
    print(f"  {len(out)} join(s), {len(wrong)} mostly another load's; "
          f"kWh right {R:.2f}, other loads' {O:.2f}, unknown {U:.2f}")
    for f, t, npairs, tot, right, other in sorted(out, key=lambda x: -x[3]):
        flag = ""
        if site == "home" and f.phases == "c" and 50.0 <= f.watts <= 80.0 and 40.0 <= f.duration_s <= 150.0 \
                and f.evidence <= 0.75:
            flag = "  !! a phase-C ~65 W piece (must not join)"
        if site == "kozolec" and t in ("Fridge A", "Fridge B") and any(n.startswith("Fridge") for n in other) \
                and max(other.get("Fridge A", 0), other.get("Fridge B", 0)) > right:
            flag = "  !! the other fridge's (must not join)"
        print(f"    {t!r:18} <- {line(f)} {len(windows.get(A.key_of(f.ref), []))} win  {tot:.2f} kWh: "
              f"right {right:.2f}, " + ", ".join(f"{n} {v:.2f}" for n, v in sorted(other.items(), key=lambda kv: -kv[1])) + flag)
    # stand-ins: every unnamed signature with JOIN_MIN_RUNS windows as the named fridge in turn, every other one on
    # its meter and phases, in its band, never overlapping, as the piece - other loads all, so every join is wrong
    # (a fridge among them would be a right one: listed with its fridge truth's kWh)
    full = [(f, windows.get(A.key_of(f.ref), []), rows) for f, _, rows in pieces
            if len(windows.get(A.key_of(f.ref), [])) >= A.JOIN_MIN_RUNS]
    old, new = [], []
    for nf, its, _ in full:
        for f, mine, rows in full:
            if f is nf or f.ref[0] != nf.ref[0] or f.phases != nf.phases or abs(f.watts - nf.watts) > A.join_band(nf) \
                    or A.overlaps(mine, its):
                continue
            kwh = sum(r["total"] for r in rows) / 1000.0
            old.append(kwh)
            if A.one_compressor_beside(mine, its):
                new.append(kwh)
                print(f"    stand-in join: {line(f)} {len(mine)} win {kwh:.2f} kWh "
                      f"(fridges' {sum(r.get(n, 0.0) for r in rows for n in fridges) / 1000.0:.2f}) -> {line(nf)} {len(its)} win")
    print(f"  stand-ins: {len(full)} signatures with >= {A.JOIN_MIN_RUNS} windows; joins on the overlap test alone "
          f"{len(old)} ({sum(old):.2f} kWh), with one_compressor_beside {len(new)} ({sum(new):.2f} kWh)")


if __name__ == "__main__":
    if sys.argv[1:2] == ["join"]:
        join_replay(sys.argv[2]) if len(sys.argv) > 2 else join_exports()
    else:
        main()
