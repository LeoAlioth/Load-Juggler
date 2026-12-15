"""Import the pure tier without executing the component package.

``custom_components/dynamic_ocpp_evse/__init__.py`` imports Home Assistant, which
the pure tier must never need. Register stub parent packages whose only job
is to carry ``__path__``, then import the pure modules normally through them.
"""
import importlib
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
INSIGHTS = ROOT / "custom_components" / "dynamic_ocpp_evse" / "insights"


def _with_ha() -> bool:
    return importlib.util.find_spec("homeassistant") is not None


def load(name: str):
    """``load("core.profile")`` -> that module. With Home Assistant installed (the venv, CI, one pytest run
    beside Load Juggler's tests) the real package; without it, HA-free through stub parents."""
    if _with_ha():
        return importlib.import_module(f"custom_components.dynamic_ocpp_evse.insights.{name}")
    for pkg, path in (
        ("custom_components", ROOT / "custom_components"),
        ("custom_components.dynamic_ocpp_evse", ROOT / "custom_components" / "dynamic_ocpp_evse"),
        ("custom_components.dynamic_ocpp_evse.insights", INSIGHTS),
    ):
        if pkg not in sys.modules:
            m = types.ModuleType(pkg)
            m.__path__ = [str(path)]
            sys.modules[pkg] = m
    return importlib.import_module(f"custom_components.dynamic_ocpp_evse.insights.{name}")


def load_component(name: str):
    """``load_component("phases")`` -> a pure module at the package root, HA-free."""
    load("core")  # registers the stub packages
    return importlib.import_module(f"custom_components.dynamic_ocpp_evse.{name}")


def run_main(namespace: dict) -> None:
    """LJ-style runner: every ``test_*`` in the module, pytest not required."""
    failed = []
    for name, fn in sorted(namespace.items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failed.append(name)
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print()
    print(f"FAILED - {len(failed)} failure(s)" if failed else "OK - 0 failure(s)")
    sys.exit(1 if failed else 0)
