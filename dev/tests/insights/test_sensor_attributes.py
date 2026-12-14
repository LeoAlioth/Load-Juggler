"""Every attribute a sensor publishes is either recorded on purpose or not at all.

Home Assistant stores a state's attributes in the recorder database unless the
entity names them in ``_unrecorded_attributes``. There is a 16 KB ceiling; over
it, HA logs a warning saying the database will suffer and stores nothing. So a
sensor whose attributes carry a whole library has to exclude them - and the
exclusion list drifted out of date the moment it was a HAND-WRITTEN SUBSET,
which is what happened to Detected loads: three keys were named, ten more were
added over time, and the owner's house logged the warning 989 times (2026-09-22).

This reads the dict each ``extra_state_attributes`` returns and checks the keys
against what the class excludes, so the two cannot drift apart again. Sensors
whose attributes are small and worth keeping opt out by name below. MATCH_ALL
("*"), the recorder's "every attribute", excludes every key - which is what
Detected loads, whose list drifted, now says.
"""
import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import run_main  # noqa: E402

SENSOR = Path(__file__).resolve().parents[3] / "custom_components" / "dynamic_ocpp_evse" / "insights" / "sensor.py"

# Classes whose attributes are deliberately RECORDED - a handful of small
# scalars each, worth having a history of.
RECORDS_ITS_ATTRIBUTES = {
    "UnknownLoadPowerSensor", "BaseLoadSensor", "_Base", "_DetectionBase", "_GridBase",
    "DeviceRoomModelSensor",       # INS-24: recorded for the room model's live judgement, ~0.3 KB
}


def _classes(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            yield node


def _excluded(cls):
    """The frozenset({...}) assigned to _unrecorded_attributes, as a set -
    "*" for MATCH_ALL."""
    for node in cls.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "_unrecorded_attributes" for t in node.targets):
            continue
        out = set()
        for s in ast.walk(node.value):
            if isinstance(s, ast.Constant) and isinstance(s.value, str):
                out.add(s.value)
            elif isinstance(s, ast.Name) and s.id == "MATCH_ALL":
                out.add("*")
        return out
    return None


def _published(cls):
    """Attribute keys whose value is BUILT - a comprehension or a literal
    collection. A scalar (a count, a timestamp, a flag) is small and may well
    be worth a history; a list or dict assembled per update is the shape that
    grows with the site until it hits the ceiling, and those are the ones a
    sensor has to make a decision about."""
    for node in cls.body:
        if not isinstance(node, ast.FunctionDef) or node.name != "extra_state_attributes":
            continue
        built = set()
        for ret in [n for n in ast.walk(node) if isinstance(n, ast.Return)]:
            for d in [n for n in ast.walk(ret) if isinstance(n, ast.Dict)]:
                for k, v in zip(d.keys, d.values):
                    if not (isinstance(k, ast.Constant) and isinstance(k.value, str)):
                        continue
                    if isinstance(v, (ast.ListComp, ast.DictComp, ast.SetComp,
                                      ast.List, ast.Dict)):
                        built.add(k.value)
                break                      # the outermost dict only
        return built
    return None


def test_an_attribute_assembled_per_update_is_kept_out_of_the_database():
    """What a plain reading of the source can see: a value built by a
    comprehension grows with the site. It cannot see one returned by a method
    call - ``named_loads`` is a list too - so this is a floor, not a proof.
    """
    tree = ast.parse(SENSOR.read_text(encoding="utf-8"))
    checked = 0
    for cls in _classes(tree):
        if cls.name in RECORDS_ITS_ATTRIBUTES:
            continue
        built = _published(cls)
        if built is None:
            continue                       # publishes no attributes of its own
        excluded = _excluded(cls) or set()
        missing = [] if "*" in excluded else sorted(built - excluded)
        assert not missing, (
            f"{cls.name} assembles {missing} on every update and lets the "
            f"recorder store them - add them to _unrecorded_attributes")
        checked += 1
    assert checked >= 3, f"only {checked} sensors examined - did the parse work?"


def test_the_card_reads_the_running_rows_the_sensor_publishes():
    """The Load Insights card (frontend/load-insights-card.js, 2026-10-31) is
    served from the path __init__ registers, defines its element, and reads the
    detected loads sensor's ``running`` rows by the keys the sensor writes."""
    import re
    base = SENSOR.parent.parent  # the cards are served by the integration's cards.py since 3.0.0
    card = (base / "frontend" / "load-insights-card.js").read_text(encoding="utf-8")
    assert 'customElements.define("load-insights-card"' in card
    init = (base / "cards.py").read_text(encoding="utf-8")
    files = re.search(r"CARD_FILES = \((.*?)\)", init, re.S).group(1)
    for name in ("load-insights-card.js", "load-insights-forecast-card.js"):
        assert f'"{name}"' in files and (base / "frontend" / name).is_file(), name
    assert 'f"/{DOMAIN}/{name}"' in init and '/ "frontend"' in init
    sensor = SENSOR.read_text(encoding="utf-8")
    row = re.search(r'"running": \[\s*\{(.*?)\}\s*for r in rows', sensor, re.S).group(1)
    keys = set(re.findall(r'"(\w+)":', row))
    assert {"name", "meter", "id", "watts", "phases", "since", "where", "tag"} <= keys, keys
    for k in ("r.meter", "r.id", "r.name", "r.watts", "r.phases", "r.since", "r.where", "r.tag"):
        assert k in card, k


if __name__ == "__main__":
    run_main(globals())
