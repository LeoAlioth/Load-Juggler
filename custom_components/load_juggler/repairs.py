"""Repairs platform: Home Assistant looks for it here; the fixable issues are the Insights parts' (3.0.0)."""
from .insights.repairs import async_create_fix_flow  # noqa: F401
