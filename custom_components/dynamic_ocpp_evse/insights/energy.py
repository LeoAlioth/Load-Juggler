"""Energy dashboard solar forecast platform: the corrected solar forecast (insights/snow.py).

The dashboard asks every integration with this module for ``wh_hours``; picking Load Insights as the
PV source's forecast draws the snow- and conditions-corrected line. Load Insights itself never reads
this back as its raw input (coordinator._raw_entries leaves its own entry out).
"""
from __future__ import annotations

from typing import Any, Optional

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util


async def async_get_solar_forecast(hass: HomeAssistant, config_entry_id: str) -> Optional[dict[str, Any]]:
    entry = hass.config_entries.async_get_entry(config_entry_id)
    runtime = getattr(entry, "runtime_data", None) if entry is not None else None
    data = getattr(getattr(runtime, "coordinator", None), "data", None)
    solar = getattr(data, "solar", None)
    if solar is None:
        return None
    # past hours as they were forecast (coordinator._freeze_solar), not the production hourly_kwh carries
    hours = getattr(data, "solar_dashboard", None) or solar.hourly_kwh
    return {"wh_hours": {dt_util.utc_from_timestamp(k).isoformat(): round(v * 1000)
                         for k, v in sorted(hours.items())}}
