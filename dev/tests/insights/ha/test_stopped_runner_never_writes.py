"""A detection runner stopped while a pass was running wrote the library after the next runner had read it
(Kozolec rehearsal 2026-12-15: the import reloads the part at once; the two writes raced on the one .tmp file,
and the stale one could land last). A stopped runner's pass writes nothing; the stop's own forced write stays.
Runs without Home Assistant: DetectionRunner._persist on a stand-in."""
import asyncio
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
from custom_components.dynamic_ocpp_evse.insights.detection import DetectionRunner  # noqa: E402


def _runner(stopping):
    writes = []

    async def job(fn, *a):
        return fn(*a)

    history = SimpleNamespace(async_save=lambda data: asyncio.sleep(0), async_delay_save=lambda *a: None)
    runner = SimpleNamespace(_stopping=stopping, _saved_at=None, _history_saved_at=None, _history=history,
                             _older=lambda: {}, _write_store=lambda: writes.append(1),
                             hass=SimpleNamespace(async_add_executor_job=job))
    return DetectionRunner._persist.__get__(runner), writes


def test_a_stopped_runners_pass_writes_nothing():
    persist, writes = _runner(stopping=True)
    asyncio.run(persist())
    assert writes == []


def test_the_stops_own_forced_write_still_goes():
    persist, writes = _runner(stopping=True)
    asyncio.run(persist(force=True))
    assert writes == [1]


def test_a_running_runner_still_writes_when_due():
    persist, writes = _runner(stopping=False)
    asyncio.run(persist())
    assert writes == [1]


if __name__ == "__main__":
    for t in (test_a_stopped_runners_pass_writes_nothing, test_the_stops_own_forced_write_still_goes,
              test_a_running_runner_still_writes_when_due):
        t()
        print("PASS", t.__name__)
    print("OK - 0 failure(s)")
