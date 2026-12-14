"""Load Insights' strings live in Load Juggler's translations (3.0.0): one file per language, and no step id
shared by two options flows (Home Assistant looks a step's text up by its id alone)."""
import json
import re
from pathlib import Path

BASE = Path("custom_components/dynamic_ocpp_evse")


def _steps(path):
    return set(re.findall(r"async def async_step_(\w+)", (BASE / path).read_text(encoding="utf-8")))


def test_the_options_flows_share_no_step_id():
    juggler, insights = _steps("config_flow/options.py"), _steps("insights/config_flow.py")
    # init is Home Assistant's entry step of every options flow; its menu labels are one dict
    assert juggler & insights == {"init"}


def test_every_insights_step_has_an_english_and_a_slovenian_title():
    steps = _steps("insights/config_flow.py") - {"init", "naming_done", "naming_named", "reset_confirmed",
                                                "naming_forget", "naming_adopt", "input_links_to"}
    for lang in ("en", "sl"):
        tr = json.loads((BASE / "translations" / f"{lang}.json").read_text(encoding="utf-8"))["options"]["step"]
        missing = sorted(s for s in steps if not (tr.get(s) or {}).get("title"))
        assert not missing, (lang, missing)


def test_insights_keeps_no_translations_of_its_own():
    assert not (BASE / "insights" / "translations").exists()
    assert not (BASE / "insights" / "services.yaml").exists()
