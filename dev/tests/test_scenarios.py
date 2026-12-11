"""Every YAML scenario under scenarios/ through the 30-cycle simulation.

One test per scenario, named after it. The cycle-by-cycle trace is captured
and printed on failure; ``-s`` shows it live.
"""

from pathlib import Path

import pytest

from . import run_tests
from .run_tests import load_scenarios, run_scenario_simulation
from .test_site_remaining_power import _disagreements

SCENARIOS = Path(__file__).resolve().parent / "scenarios"


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(
            scenario,
            id=scenario["name"],
            marks=[pytest.mark.verified] if scenario.get("human_verified") else [],
        )
        for path in sorted(SCENARIOS.rglob("*.yaml"))
        for scenario in load_scenarios(path)
    ],
)
def test_scenario(scenario, monkeypatch):
    # Every cycle also checks that each published remaining figure is the pool
    # it names (test_site_remaining_power explains why).
    wrong = []
    real = run_tests.calculate_all_load_targets

    def calculate_and_compare(site):
        real(site)
        wrong.extend(_disagreements(site))

    monkeypatch.setattr(run_tests, "calculate_all_load_targets", calculate_and_compare)
    passed, errors, _ = run_scenario_simulation(scenario, verbose=True, trace=True)
    assert passed, "\n".join(errors)
    assert not wrong, "published figures that are not their pools: " + "; ".join(wrong[:5])
