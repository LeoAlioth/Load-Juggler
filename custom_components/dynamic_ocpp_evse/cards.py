"""The dashboard cards in frontend/: served at /dynamic_ocpp_evse/<file> and kept as Lovelace resources.

A resource, not frontend.add_extra_js_url: HA's frontend (2026.10) swaps in a scoped custom-element
registry polyfill after the extra modules have run, and forgets what they defined ("Custom element
doesn't exist"); resources load after it, like every HACS card (2026-11-02). Each URL carries a
hash of its file, so a new build's card replaces a cached one.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

FOLDER = Path(__file__).parent / "frontend"
# The Priorities card (docs/plans/2026-11-01/dashboard-cards.md), Insights' naming / running card
# (2026-10-31) and its forecast card (2026-11-01).
CARD_FILES = (
    "load-juggler-priorities-card.js",
    "load-insights-card.js",
    "load-insights-forecast-card.js",
)


async def _ensure_lovelace_resource(hass: HomeAssistant, url: str) -> None:
    """Keep one Lovelace resource (a module) for ``url``, its ``?v=`` hash updated to this build's."""
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    data = hass.data.get(LOVELACE_DATA)
    if data is None or data.resource_mode != "storage":
        _LOGGER.warning("Dashboard resources are kept in YAML - add %s (type module) by hand", url)
        return
    resources = data.resources
    await resources.async_get_info()  # loads the stored list before it is read
    base = url.split("?")[0]
    mine = [item for item in resources.async_items() if item.get("url", "").split("?")[0] == base]
    if not mine:
        await resources.async_create_item({"res_type": "module", "url": url})
    elif mine[0]["url"] != url or mine[0].get("type") != "module":
        await resources.async_update_item(mine[0]["id"], {"res_type": "module", "url": url})


async def async_register_cards(hass: HomeAssistant, files: tuple[str, ...] | list[str] = CARD_FILES) -> None:
    """Serve each card file at /dynamic_ocpp_evse/<file> and keep it a dashboard resource."""
    from homeassistant.components.http import StaticPathConfig

    if hass.http is None:  # no web server (tests)
        return
    digests = await hass.async_add_executor_job(
        lambda: {name: hashlib.sha1((FOLDER / name).read_bytes()).hexdigest()[:10] for name in files}
    )
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"/{DOMAIN}/{name}", str(FOLDER / name), False) for name in files]
    )
    for name, digest in digests.items():
        await _ensure_lovelace_resource(hass, f"/{DOMAIN}/{name}?v={digest}")
