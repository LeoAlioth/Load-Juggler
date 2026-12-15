"""#57: the load_insights.* forwarders carry their own descriptions, so Home Assistant does not look for a
load_insights services.yaml (logged as an error at every start once Load Insights is uninstalled)."""
import logging

from homeassistant.helpers.service import async_get_all_descriptions

from custom_components.dynamic_ocpp_evse.legacy.services import async_register_legacy_services


async def test_old_service_names_need_no_services_yaml(hass, caplog):
    async_register_legacy_services(hass)
    with caplog.at_level(logging.ERROR):
        descriptions = await async_get_all_descriptions(hass)
    assert "Failed to load services.yaml for integration: load_insights" not in caplog.text
    assert "deprecated" in descriptions["load_insights"]["name_load"]["description"]


async def test_the_forwarders_take_over_once_no_old_entry_runs(hass):
    """#57 M5: the old Load Insights code registered load_insights.name_load before the import retired its entry;
    with no enabled Load Insights entry left, the forwarder takes the name over."""
    from custom_components.dynamic_ocpp_evse import migration

    calls = []

    async def old_handler(call):
        calls.append("old")

    hass.services.async_register("load_insights", "name_load", old_handler)
    async_register_legacy_services(hass)                       # the old code's service stays while it runs
    await migration.async_finish_import(hass, {})
    forwarded = []

    async def new_handler(call):
        forwarded.append(dict(call.data))

    hass.services.async_register("dynamic_ocpp_evse", "name_load", new_handler)
    await hass.services.async_call("load_insights", "name_load", {"load_id": "x"}, blocking=True)
    assert calls == [] and forwarded == [{"signature_id": "x"}]
