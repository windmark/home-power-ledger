"""What a test of a circuit finds, and when it refuses to answer."""

from __future__ import annotations

import random

import pytest

from custom_components.home_power_ledger.core.switching import (
    Problem,
    Result,
    measure,
    shortest_wait,
)

OFF, ON, END = 1000.0, 1090.0, 1180.0


def readings(load, base=300.0, off=OFF, on=ON, start=0.0, end=1300.0, noise=0.0):
    """A sensor that reports every 5 seconds."""
    rng = random.Random(1)
    return [
        (float(t), base + (0 if off <= t < on else load) + rng.uniform(-noise, noise))
        for t in range(int(start), int(end), 5)
    ]


@pytest.mark.parametrize("load", (10, 42, 177, 2100))
@pytest.mark.parametrize("late", (-6, 0, 6))
def test_finds_the_load_with_a_button_pressed_early_or_late(load, late):
    result = measure(
        readings(load, off=OFF + late, on=ON + late, noise=2), OFF, ON, END
    )
    assert isinstance(result, Result)
    assert result.watts == pytest.approx(load, abs=3)
    assert result.error < 5


def test_something_else_that_switches_gives_no_result():
    house = [(t, w + (60 if t > 1050 else 0)) for t, w in readings(100)]
    assert measure(house, OFF, ON, END) is Problem.UNSTEADY


def test_a_load_that_does_not_come_back_gives_no_result():
    assert measure(readings(100, on=9999), OFF, ON, END) is Problem.UNSTEADY


def test_a_noisy_house_gives_no_result():
    assert measure(readings(20, noise=80), OFF, ON, END) is Problem.UNSTEADY


def test_nothing_on_the_circuit_is_zero_and_not_negative():
    result = measure(readings(-1), OFF, ON, END)
    assert isinstance(result, Result)
    assert result.watts == 0


@pytest.mark.parametrize(
    ("on", "end"), ((OFF + shortest_wait() - 1, 1300.0), (ON, ON + 30))
)
def test_too_short(on, end):
    assert measure(readings(100, on=on), OFF, on, end) is Problem.TOO_SHORT


def test_no_readings():
    assert measure([], OFF, ON, END) is Problem.NO_DATA
    assert measure(readings(100, start=OFF - 30), OFF, ON, END) is Problem.NO_DATA


def test_off_for_hours_while_the_rest_of_the_house_changes():
    """Only the time around each switch counts."""
    on = OFF + 3 * 3600
    house = [
        (t, w + (400 if OFF + 1800 < t < OFF + 7200 else 0) + t / 200)
        for t, w in readings(60, on=on, end=on + 200)
    ]
    result = measure(house, OFF, on, on + 90)
    assert isinstance(result, Result)
    assert result.watts == pytest.approx(60, abs=2)


def currents(l1=0.0, l2=0.0, l3=0.0):
    return {
        name: readings(amps, base=0.5)
        for name, amps in (("L1", l1), ("L2", l2), ("L3", l3))
    }


def phase(watts, currents):
    result = measure(readings(watts), OFF, ON, END, currents)
    assert isinstance(result, Result)
    return result.phase


def test_tells_the_phase():
    assert phase(230, currents(l2=1.0)) == "L2"
    # Small power supplies take more current than their power needs.
    assert phase(100, currents(l3=0.8)) == "L3"


def test_does_not_guess_the_phase():
    assert phase(690, currents(1.0, 1.0, 1.0)) is None
    # The current does not fit the power, so another phase or a sensor is missing.
    assert phase(1000, currents(l1=0.5)) is None
    assert phase(230, {}) is None
    assert phase(230, {"L1": [], "L2": [], "L3": []}) is None
