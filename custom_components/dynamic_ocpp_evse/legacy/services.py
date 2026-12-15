"""The old service names (3.0.0, spec 6.6): dynamic_ocpp_evse.* and load_insights.* forward to dynamic_ocpp_evse.*
with their old fields, log a warning once and raise a repair naming the replacement. Remove in 3.2.0."""
from __future__ import annotations

import logging

from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.service import async_set_service_schema

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

LEGACY_SERVICES = {
    "load_insights": ("reset_detection", "name_load", "backfill_statistics", "profile_passes"),
}


def _new_fields(domain: str, name: str, data: dict) -> dict:
    data = dict(data)
    if (domain, name) == ("load_insights", "name_load"):
        # 0.5.x: signature_id was a pair id, load_id a signature id
        pair, signature = data.pop("signature_id", None), data.pop("load_id", None)
        if pair is not None:
            data["pair_id"] = pair
        if signature is not None:
            data["signature_id"] = signature
    return data


def async_register_legacy_services(hass, take_over: bool = False) -> None:
    """Every old name not already owned by old code that is still installed; ``take_over`` replaces the old
    code's own (the import calls it once no old entry of that domain is enabled any more - #57 M5)."""
    warned: set = set()

    def forwarder(domain: str, name: str):
        async def _forward(call):
            if (domain, name) not in warned:
                warned.add((domain, name))
                _LOGGER.warning("%s.%s is deprecated; use %s.%s (the old name goes in 3.2.0)", domain, name, DOMAIN, name)
            ir.async_create_issue(hass, DOMAIN, f"deprecated_service_{domain}_{name}", is_fixable=False,
                                  severity=ir.IssueSeverity.WARNING, translation_key="deprecated_service",
                                  translation_placeholders={"old": f"{domain}.{name}", "new": f"{DOMAIN}.{name}"})
            await hass.services.async_call(DOMAIN, name, _new_fields(domain, name, call.data), blocking=True,
                                           context=call.context)

        return _forward

    for domain, names in LEGACY_SERVICES.items():
        for name in names:
            if take_over and hass.services.has_service(domain, name):
                hass.services.async_remove(domain, name)
            if not hass.services.has_service(domain, name):
                hass.services.async_register(domain, name, forwarder(domain, name))
                # own description: the old integration (and its services.yaml) may be gone - #57
                async_set_service_schema(hass, domain, name, {
                    "name": f"{name} (deprecated)",
                    "description": f"Old name, deprecated: use {DOMAIN}.{name}. Removed in 3.2.0.", "fields": {}})
