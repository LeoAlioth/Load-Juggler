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
