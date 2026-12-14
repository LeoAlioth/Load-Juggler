import logging
from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.config_entries import ConfigEntry
from .entities.mixins import LoadEntityMixin
from .const import (
    DOMAIN,
    ENTRY_TYPE,
    ENTRY_TYPE_LOAD,
    CONF_NAME,
    CONF_ENTITY_ID,
    CONF_DEVICE_TYPE,
    DEVICE_TYPE_EVSE,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback):
    """Set up the button entity."""
    from .insights.runtime import is_part

    if is_part(entry):  # an Insights part: its own platform (3.0.0)
        from .insights import button as part

        return await part.async_setup_entry(hass, entry, async_add_entities)
    entry_type = entry.data.get(ENTRY_TYPE)
    if entry_type != ENTRY_TYPE_LOAD:
        _LOGGER.debug("Skipping button setup for non-load entry: %s", entry.title)
        return

    # The reset button performs an OCPP reset - only meaningful for EVSEs.
    if entry.data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_EVSE) != DEVICE_TYPE_EVSE:
        _LOGGER.debug("Skipping OCPP reset button for non-EVSE device: %s", entry.title)
        return

    name = entry.data.get(CONF_NAME, "OCPP Charger")
    entity_id = entry.data.get(CONF_ENTITY_ID, "load")

    async_add_entities([ResetButton(hass, entry, name, entity_id)])
    _LOGGER.info(f"Setting up load reset button for: {name}")


class ResetButton(LoadEntityMixin, ButtonEntity):
    """Representation of a reset button for a load."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry, name: str, entity_id: str):
        self._init_entity(hass, config_entry, f"{name} Reset OCPP", f"{entity_id}_reset_button")
        self._attr_icon = "mdi:restart"

    async def async_press(self) -> None:
        _LOGGER.info(f"Reset button pressed for load: {self.config_entry.title}")
        await self.hass.services.async_call(
            DOMAIN,
            "reset_ocpp_evse",
            {"entry_id": self.config_entry.entry_id}
        )
