"""The old service names forward to load_juggler.* until 3.2.0 (spec 6.6)."""
from homeassistant.helpers import issue_registry as ir

from custom_components.load_juggler.const import DOMAIN
from custom_components.load_juggler.legacy.services import async_register_legacy_services


async def _capture(hass, name):
    calls = []

    async def handler(call):
        calls.append(dict(call.data))

    hass.services.async_register(DOMAIN, name, handler)
    return calls


async def test_an_old_service_name_forwards_and_raises_a_repair(hass):
    calls = await _capture(hass, "set_max_current")
    async_register_legacy_services(hass)
    await hass.services.async_call("dynamic_ocpp_evse", "set_max_current", {"entity_id": "x", "current": 10},
                                   blocking=True)
    assert calls == [{"entity_id": "x", "current": 10}]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_service_dynamic_ocpp_evse_set_max_current")
    assert issue is not None and issue.translation_placeholders["new"] == "load_juggler.set_max_current"


async def test_old_name_load_takes_its_old_fields(hass):
    calls = await _capture(hass, "name_load")
    async_register_legacy_services(hass)
    await hass.services.async_call("load_insights", "name_load", {"signature_id": 11, "name": "Fridge"}, blocking=True)
    await hass.services.async_call("load_insights", "name_load", {"load_id": 4, "name": "Oven"}, blocking=True)
    assert calls == [{"pair_id": 11, "name": "Fridge"}, {"signature_id": 4, "name": "Oven"}]


async def test_an_old_name_is_not_taken_from_old_code_that_still_owns_it(hass):
    own = []

    async def old_code(call):
        own.append(1)

    hass.services.async_register("load_insights", "reset_detection", old_code)
    await _capture(hass, "reset_detection")
    async_register_legacy_services(hass)
    await hass.services.async_call("load_insights", "reset_detection", {}, blocking=True)
    assert own == [1]
