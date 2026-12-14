"""3.0.0's deliberate renames: name_load's fields say what they take, and the Effective Priority attribute says
load_priority (charger_priority kept beside it until 3.2.0)."""
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.dynamic_ocpp_evse.const import DOMAIN
from custom_components.dynamic_ocpp_evse.insights import async_setup_component_parts


class _Fleet:
    def __init__(self):
        self.calls = []

    def signature_head(self, ref):
        return SimpleNamespace(name=None)

    def pair(self, ref):
        return SimpleNamespace(name=None)

    def names(self):
        return []


async def _with_runner(hass, monkeypatch):
    fleet, calls = _Fleet(), []

    async def rename(ref, name, signature):
        calls.append((ref, name, signature))
        return True

    runner = SimpleNamespace(fleet=fleet, async_rename=rename)
    import custom_components.dynamic_ocpp_evse.insights as ins
    monkeypatch.setattr(ins, "_loaded", lambda hass: SimpleNamespace(runtime_data=SimpleNamespace(runner=runner)))
    monkeypatch.setattr(ins, "runner_of", lambda entry: runner)
    await async_setup_component_parts(hass)
    return calls


async def test_name_load_takes_pair_id_and_signature_id(hass, monkeypatch):
    calls = await _with_runner(hass, monkeypatch)
    await hass.services.async_call(DOMAIN, "name_load", {"pair_id": 7, "name": "Fridge"}, blocking=True)
    await hass.services.async_call(DOMAIN, "name_load", {"signature_id": 3, "name": "Kettle"}, blocking=True)
    assert calls == [(("", 7), "Fridge", False), (("", 3), "Kettle", True)]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "name_load", {"name": "x"}, blocking=True)


def test_effective_priority_publishes_load_priority_and_charger_priority():
    import inspect

    from custom_components.dynamic_ocpp_evse.entities import load

    src = inspect.getsource(load)
    assert '"load_priority": priority' in src and '"charger_priority": priority' in src
