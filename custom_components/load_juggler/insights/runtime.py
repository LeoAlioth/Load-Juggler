"""How the two Insights parts find each other (3.0.0).

Load detection (a ``detection`` entry, its DetectionRunner) and the forecasts (a ``forecasts`` entry, its
InsightsCoordinator) are separate children of one hub. Each registers here, under its hub, and reads the
other through ``site_of`` - either may be missing, or loaded later. Kept in its own hass.data key rather
than the hub's bucket, which a hub reload rebuilds.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from ..const import CONF_HUB_ENTRY_ID, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS

SITES_KEY = "insights_sites"


@dataclass
class InsightsSite:
    detection: Any = None          # DetectionRunner of the hub's detection entry, None while not loaded
    forecasts: Any = None          # InsightsCoordinator of the hub's forecasts entry
    detection_entry: Any = None    # the ConfigEntry of each, while loaded
    forecasts_entry: Any = None


def site_of(hass, hub_entry_id: str) -> InsightsSite:
    return hass.data.setdefault(DOMAIN, {}).setdefault(SITES_KEY, {}).setdefault(hub_entry_id, InsightsSite())


def hub_of(entry) -> Optional[str]:
    return (getattr(entry, "data", None) or {}).get(CONF_HUB_ENTRY_ID)


def is_part(entry) -> bool:
    return (getattr(entry, "data", None) or {}).get(ENTRY_TYPE) in (ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS)


def site_options(hass, entry) -> dict:
    """The options a part reads: the hub's site keys, then the other part's, then its own (which win).
    A key the other part owns (detection reads the forecast inputs, the forecasts the detector layout)
    is found wherever it is stored."""
    hub_id = hub_of(entry)
    if hass is None or hub_id is None:
        return dict(getattr(entry, "options", None) or {})
    hub = hass.config_entries.async_get_entry(hub_id)
    site = site_of(hass, hub_id)
    out: dict = {}
    if hub is not None:
        from .const import SITE_KEYS
        out.update({k: v for k, v in (hub.options or {}).items() if k in SITE_KEYS})
    for other in (site.detection_entry, site.forecasts_entry):
        if other is not None and other is not entry:
            out.update(other.options or {})
    out.update(entry.options or {})
    return out


def is_forecasts(entry) -> bool:
    return (getattr(entry, "data", None) or {}).get(ENTRY_TYPE) == ENTRY_TYPE_FORECASTS


def detection_entry_id(hass, entry) -> Optional[str]:
    """The hub's detection part's entry id, whose base loads and named loads the forecasts read."""
    if not is_forecasts(entry):
        return entry.entry_id if entry is not None else None
    other = site_of(hass, hub_of(entry)).detection_entry if hub_of(entry) else None
    return other.entry_id if other is not None else None
