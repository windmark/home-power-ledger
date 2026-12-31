"""What a test of a circuit finds, and when it refuses to answer."""

from __future__ import annotations

import random

import pytest

from custom_components.home_power_ledger.core.switching import (
    Problem,
    Result,
    combine,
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


def test_something_else_that_switches_near_the_first_step_gives_no_result():
    house = [(t, w + (60 if t > 960 else 0)) for t, w in readings(100)]
    assert measure(house, OFF, ON, END) is Problem.UNSTEADY


def test_something_else_that_switches_later_leaves_the_first_step():
    house = [(t, w + (60 if t > 1140 else 0)) for t, w in readings(100)]
    result = measure(house, OFF, ON, END)
    assert isinstance(result, Result)
    assert result.watts == pytest.approx(100)
    assert (result.confirmed, result.after) == (False, None)


@pytest.mark.parametrize("back", (0, 20, 95))
def test_a_load_that_comes_back_different(back):
    house = [(t, w - (100 - back if t >= ON else 0)) for t, w in readings(100)]
    result = measure(house, OFF, ON, END)
    assert isinstance(result, Result)
    assert result.watts == pytest.approx(100, abs=3)
    assert result.confirmed is (back == 95)
    assert result.after == (None if back == 95 else back)


def test_a_circuit_that_stays_off():
    result = measure(readings(45, on=9999), OFF, None, OFF + 90)
    assert isinstance(result, Result)
    assert result.watts == pytest.approx(45)
    assert (result.confirmed, result.after, result.rest) == (False, None, 300)


def test_several_breakers_take_longer():
    """Three of them, 20 seconds apart, off and on."""
    house = [
        (t, 300 + sum(50 for d in (0, 20, 40) if not OFF + d <= t < 1200 + d))
        for t in map(float, range(0, 1400, 5))
    ]
    result = measure(house, OFF, 1200, 1330, took=(40.0, 40.0))
    assert isinstance(result, Result)
    assert (result.watts, result.confirmed, result.rest) == (150, True, 300)


def result(watts, confirmed=True, after=None, phase=None):
    return Result(watts, 2.0, phase, confirmed, after)


def test_repeats():
    office = result(60, phase="L2")
    assert combine([Problem.NO_DATA]) is Problem.NO_DATA
    # Tested again after a lamp was switched off
    assert combine([office, result(40)]) == result(40, phase="L2")
    # Something else switched during the first test
    assert combine([result(61, False, 30), result(60)]) == result(60)


def test_a_repeat_does_not_hide_what_has_not_started_again():
    """A computer that stays off after a power cut."""
    found = combine([result(45, False, 0), result(0)])
    assert found == result(45, False, 0)
    assert combine([Problem.UNSTEADY, result(0)]) == result(0, False)


def test_an_old_reading_is_a_gap():
    house = [(t, w) for t, w in readings(60) if not 1025 < t < 1060]
    assert isinstance(measure(house, OFF, ON, END), Result)
    assert measure(house, OFF, ON, END, longest_gap=20) is Problem.NO_DATA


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
    # Too small for a meter with steps of 0.1 A
    assert phase(8, currents(l1=0.1)) is None
    assert phase(12, currents(l1=0.05)) is None
    assert phase(230, {}) is None
    assert phase(230, {"L1": [], "L2": [], "L3": []}) is None
