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
    house = [(START, 300.0), (start, 2300.0), (start + 60, nan), (start + 180, 300.0)]
    assert runs([], house=house) == []


def test_small_loads_do_not_count():
    assert runs([(at(30, "09:00"), ((200.0, 60.0),), "L1")]) == []


def test_two_phases_give_none():
    uses = [(at(30, "09:00"), KETTLE, "L1")]
    amps = currents(uses, START)
    amps["L2"] = amps["L1"]
    (run,) = find_runs(power(uses, START), [], amps, START, END)
    assert run.phase is None


def late(samples, seconds=20.0, base=300.0):
    """A plug that measures the same as the house, but reports it later."""
    return [(START, 0.0), *((time + seconds, w - base) for time, w in samples[1:])]


def test_a_late_plug_does_not_change_what_comes_after():
    """The house is below nothing until the plug reports. That is not the new base."""
    metered = [(at(30, "09:00"), KETTLE, "L1")]
    after = [(at(30, "09:10"), MICROWAVE, "L3")]
    plug = late(power(metered, START))
    (run,) = runs(metered + after, [plug])
    assert run.steps[0].watts == pytest.approx(1500, abs=20)
    assert run.seconds == pytest.approx(28, abs=2)


@pytest.mark.parametrize("later", (45, 70, 87, 100, 200))
def test_plugs_that_disagree_with_the_house(later):
    """A washing machine stops, and soon after it a dishwasher starts to heat. The
    first plug is late, the second one early."""
    first, second = at(30, "09:00"), at(30, "09:00") + later
    house = [
        (START, 2600.0),
        (first, 600.0),
        (second, 3400.0),
        (second + 60, 600.0),
    ]
    late = [(START, 2000.0), (first + 25, 0.0)]
    early = [(START, 0.0), (second - 15, 2800.0), (second + 70, 0.0)]
    assert runs([], [late, early], house=house) == []


def test_pulses_that_were_there_from_the_start():
    """It starts in the middle of a pulse, so the first base is too high."""
    house = [(START, 2300.0), (START + 60, 300.0)]
    for i in range(5):
        house += [(START + 90 + i * 60, 2300.0), (START + 120 + i * 60, 300.0)]
    assert [round(r.steps[0].watts) for r in runs([], house=house)] == [2000] * 5


def test_a_run_that_stops_slowly_does_not_go_on():
    start = at(30, "09:00")
    house = [(START, 300.0), (start, 1300.0)]
    house += [(start + 300 + i * 10, 1300.0 - i * 50) for i in range(1, 21)]
    assert sum(r.kwh for r in runs([], house=house)) < 0.15


def test_a_short_gap_does_not_matter():
    start = at(30, "09:00")
    house = [
        (START, 300.0),
        (start, 2300.0),
        (start + 60, nan),
        (start + 80, 2300.0),
        (start + 200, 300.0),
    ]
    (run,) = runs([], house=house)
    assert run.seconds == pytest.approx(200, abs=3)


@pytest.mark.parametrize("gap", (20, 120))
def test_a_plug_that_is_gone_while_its_device_runs(gap):
    start = at(30, "09:00")
    uses = [(start, KETTLE, "L1")]
    plug = [
        (START, 0.0),
        (start, 2000.0),
        (start + 50, nan),
        (start + 50 + gap, 2000.0),
        (start + 200, 0.0),
    ]
    assert runs(uses, [plug]) == []


def test_a_plug_that_is_gone_while_its_device_is_off():
    uses = [(at(30, "09:00"), MICROWAVE, "L3")]
    plug = [(START, 0.0), (at(30, "08:30"), nan)]
    assert len(runs(uses, [plug])) == 1


def test_a_load_that_went_off_lowers_the_base():
    start = at(30, "09:00")
    house = [(START, 900.0), (start, 300.0), (start + 40, 600.0), (start + 100, 300.0)]
    (run,) = runs([], house=house)
    assert run.steps[0].watts == pytest.approx(300)


def test_what_is_always_on_and_stops_for_a_moment_is_no_long_run():
    start = at(30, "08:40")
    house = [(START, 700.0), (start, 200.0), (start + 60, 700.0)]
    house += [(start + 3000, 200.0)]
    assert runs([], house=house) == []


def test_a_long_run():
    (run,) = runs([(at(30, "08:40"), ((500.0, 3000.0),), "L2")])
    assert run.seconds == pytest.approx(3000, abs=3)
