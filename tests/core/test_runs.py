"""Runs of large devices in a made-up kitchen."""

from __future__ import annotations

from math import nan

import pytest

from custom_components.home_power_ledger.core.runs import Run, find_runs, on_grid
from tests.kitchen import (
    COFFEE_COLD,
    KETTLE,
    MICROWAVE,
    at,
    currents,
    power,
)

START, END = at(30, "08:00"), at(30, "10:00")


def runs(uses, plugs=(), house=None) -> list[Run]:
    return find_runs(
        house or power(uses, START), plugs, currents(uses, START), START, END
    )


def test_a_mean_keeps_the_energy():
    # 300 W for 7 of 10 seconds
    assert on_grid([(0, 300.0), (7, 0.0)], 0, 15) == pytest.approx([300, 120, 0])


def test_the_grid_shows_gaps():
    values = on_grid([(5, 1.0), (10, nan), (15, 2.0)], 0, 20)
    assert values[1] == 1
    assert values[3] == 2
    assert [v != v for v in values] == [True, False, True, False]


@pytest.mark.parametrize("late", (0.0, 1.0, 2.5, 4.0))
def test_the_length_is_more_exact_than_the_grid(late):
    (run,) = runs([(at(30, "09:00") + late, MICROWAVE, "L3")])
    assert run.seconds == pytest.approx(28, abs=2)
    assert run.start == pytest.approx(at(30, "09:00") + late, abs=2)
    assert run.steps[0].watts == pytest.approx(1500)
    assert run.phase == "L3"


def test_steps():
    (run,) = runs([(at(30, "09:00"), COFFEE_COLD, "L3")])
    assert [s.watts for s in run.steps] == pytest.approx([1600, 1000])
    assert [s.seconds for s in run.steps] == pytest.approx([70, 150], abs=2)
    assert run.kwh == pytest.approx((1600 * 70 + 1000 * 150) / 3.6e6, rel=0.02)


def test_warming_up_is_not_a_step():
    (run,) = runs([(at(30, "09:00"), ((1600.0, 60.0), (1500.0, 60.0)), "L3")])
    assert [s.watts for s in run.steps] == pytest.approx([1550])


def test_two_devices_at_once():
    found = runs(
        [(at(30, "09:00"), KETTLE, "L1"), (at(30, "09:01"), MICROWAVE, "L3")],
    )
    assert [(round(r.steps[0].watts), r.phase) for r in found] == [
        (2000, "L1"),
        (1500, "L3"),
    ]
    assert found[0].seconds == pytest.approx(200, abs=3)


def test_the_first_device_can_stop_first():
    found = runs(
        [(at(30, "09:00"), KETTLE, "L1"), (at(30, "09:03"), COFFEE_COLD, "L3")],
    )
    assert [round(r.steps[0].watts) for r in found] == [2000, 1600]
    assert found[0].seconds == pytest.approx(200, abs=3)


def test_a_plug_that_reports_late_is_no_run():
    uses = [(at(30, "09:00"), KETTLE, "L1")]
    plug = [(time + 20, watts - 300) for time, watts in power(uses, START)]
    assert runs(uses, [[(START, 0.0), *plug]]) == []


def test_a_gap_ends_what_is_known():
    start = at(30, "09:00")
    house = [(START, 300.0), (start, 2300.0), (start + 60, nan), (start + 90, 300.0)]
    assert runs([], house=house) == []


def test_small_loads_do_not_count():
    assert runs([(at(30, "09:00"), ((200.0, 60.0),), "L1")]) == []


def test_two_phases_give_none():
    uses = [(at(30, "09:00"), KETTLE, "L1")]
    amps = currents(uses, START)
    amps["L2"] = amps["L1"]
    (run,) = find_runs(power(uses, START), [], amps, START, END)
    assert run.phase is None
