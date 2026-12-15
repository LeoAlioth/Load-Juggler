"""Short names for the Insights modules the tests import: ``load("core.profile")`` and ``load_component("phases")``.

One pytest run with Load Juggler's tests since 3.0.0 (Home Assistant installed): the real package, no stubs."""
import importlib


def load(name: str):
    """``load("core.profile")`` -> custom_components.dynamic_ocpp_evse.insights.core.profile."""
    return importlib.import_module(f"custom_components.dynamic_ocpp_evse.insights.{name}")


def load_component(name: str):
    """``load_component("phases")`` -> a module at the package root."""
    return importlib.import_module(f"custom_components.dynamic_ocpp_evse.{name}")
