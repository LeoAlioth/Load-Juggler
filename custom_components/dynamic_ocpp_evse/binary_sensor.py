"""Binary sensors: only the Insights parts have any (3.0.0)."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .insights.runtime import is_part


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    if is_part(entry):
        from .insights import binary_sensor as part

        await part.async_setup_entry(hass, entry, async_add_entities)
