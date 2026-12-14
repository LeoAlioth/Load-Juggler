"""meter_devices finds a meter's phase devices by either link: via_device_id (up to
Home Assistant 2026.11) or parent_device_id (2026.12's sub-devices: Shelly Pro 3EM
phases lost via_device_id, Hisa and Mansarda were read as one channel and their
named loads were lost, 2026-12-02).

.venv/bin/python dev/tests/insights/ha/test_meter_devices.py"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dev" / "tests" / "insights"))
from _load import run_main  # noqa: E402
import custom_components.dynamic_ocpp_evse.insights.detection as D  # noqa: E402


def _registry(devices):
    """As 2026.9+'s registry: a config entry lists its regular devices only; child devices (parent_device_id)
    come from async_entries_for_parent_device."""
    by_id = {d.id: d for d in devices}
    reg = SimpleNamespace(async_get=by_id.get)
    D.dr = SimpleNamespace(
        async_get=lambda hass: reg,
        async_entries_for_config_entry=lambda r, entry_id: [d for d in devices if d.config_entry_id == entry_id
                                                            and not getattr(d, "parent_device_id", None)],
        async_entries_for_parent_device=lambda r, parent: [d for d in devices
                                                           if getattr(d, "parent_device_id", None) == parent])


class _Device:                       # config_entry_id on the class, as 2026.12's DeviceEntry has it
    config_entry_id = "e1"

    def __init__(self, id, **kw):
        self.id = id
        self.__dict__.update(kw)


_dev = _Device


def test_phase_devices_linked_by_parent_device_id_are_the_meters():
    _registry([_dev("meter"), _dev("pa", parent_device_id="meter"), _dev("pc", parent_device_id="meter"),
               _dev("other", parent_device_id="elsewhere")])
    assert D.meter_devices(None, "meter") == ["meter", "pa", "pc"]


def test_phase_devices_linked_by_via_device_id_still_are():
    _registry([_dev("meter", via_device_id=None), _dev("pa", via_device_id="meter"),
               _dev("pb", via_device_id="meter")])
    assert D.meter_devices(None, "meter") == ["meter", "pa", "pb"]


def test_a_meter_read_through_other_channels_starts_again():
    assert D.channels_changed({"Hiša": ["a"]}, {"Hiša": ["a", "b", "c"]}, {"Hiša": ["a"]})
    assert D.channels_changed({"Hiša": ["a", "b", "c"]}, {"Hiša": ["a"]}, {"Hiša": ["a", "b", "c"]})
    assert not D.channels_changed({"Hiša": ["a", "b", "c"]}, {"Hiša": ["a", "b", "c"]}, {"Hiša": ["a"]})
    assert not D.channels_changed({"Hiša": ["a"]}, {"Hiša": ["a"], "New": ["a", "b"]}, {})   # a meter new: no change


def test_before_channels_were_stored_the_detectors_own_channels_decide():
    # Home 2026-12-04: Hisa's library learned on its total alone, now found per phase again
    assert D.channels_changed(None, {"Hiša": ["a", "b", "c"], "Plug": ["a"]}, {"Hiša": ["a"], "Plug": ["a"]})
    assert D.channels_changed(None, {"Hiša": ["a"]}, {"Hiša": ["a", "b", "c"]})
    assert not D.channels_changed(None, {"Hiša": ["a", "b", "c"], "Plug": ["a"]},
                                  {"Hiša": ["a", "b", "c"], "Plug": ["a"], "Empty": []})


if __name__ == "__main__":
    run_main(globals())
