"""Energy dashboard solar forecast platform: Home Assistant looks for it here; the forecasts part answers."""
from .insights.energy import async_get_solar_forecast  # noqa: F401
