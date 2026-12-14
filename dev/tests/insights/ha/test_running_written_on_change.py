"""INS-39: Running and the running list are written the moment the loads running change, not
only with the minute's update - a load showed up to 60 s after its run opened, on top of the
declaring lag (Hiša's floor heating, 80-140 s, 2026-12-01). Runs without Home Assistant
running: DetectionRunner._write_running on a stand-in fleet."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
from custom_components.dynamic_ocpp_evse.insights.detection import DetectionRunner  # noqa: E402


def test_written_when_the_running_set_changes_and_only_then():
    rows = []
    runner = SimpleNamespace(fleet=SimpleNamespace(running=lambda now: list(rows)),
                             _running_writers={}, _running_was=None)
    writes = []
    runner._running_writers[1] = lambda: writes.append(1)
    step = DetectionRunner._write_running.__get__(runner)
    step(0.0)
    assert writes == [1]                          # the first look writes (nothing known before)
    step(5.0)
    assert writes == [1]                          # nothing changed: no write
    rows.append({"name": "Talno gretje", "ref": ("Hiša", 109)})
    step(10.0)
    assert writes == [1, 1]                       # a load started: written at once
    rows.clear()
    step(15.0)
    assert writes == [1, 1, 1]                    # and when it stopped


if __name__ == "__main__":
    test_written_when_the_running_set_changes_and_only_then()
    print("PASS test_written_when_the_running_set_changes_and_only_then")
    print("OK - 0 failure(s)")
