"""Patterns, and the names that the catalogue suggests for them."""

from __future__ import annotations

import pytest

from custom_components.home_power_ledger.core.catalogue import Look, suggest
from custom_components.home_power_ledger.core.patterns import (
    Known,
    Shape,
    find_patterns,
    hours,
    look,
)
from custom_components.home_power_ledger.core.runs import Run, Step
from tests.home import ZONE
from tests.kitchen import COFFEE_COLD, COFFEE_WARM, KETTLE, MICROWAVE, at


def run(day, time, steps, phase: str | None = "L3", factor=1.0):
    return Run(at(day, time), tuple(Step(w * factor, s) for w, s in steps), phase)


def test_similar_runs_are_one_pattern():
    runs = [
        run(day, "09:00", KETTLE, factor=factor)
        for day, factor in ((27, 1.0), (28, 0.97), (29, 1.03), (30, 1.0))
    ]
    (found,) = find_patterns(runs, [], ZONE)
    assert found.shapes[0].watts == pytest.approx((2000,))
    assert len(found.runs) == 4
    assert hours(found, ZONE) == {9: 4}


@pytest.mark.parametrize("days", ((30, 30, 30, 30), (28, 29, 30)))
def test_too_little_is_no_pattern(days):
    runs = [run(day, f"{8 + i}:00", KETTLE) for i, day in enumerate(days)]
    assert find_patterns(runs, [], ZONE) == []


def test_a_warm_device_is_the_same_device():
    runs = [run(day, "08:00", COFFEE_COLD) for day in (27, 28, 29, 30)]
    runs += [run(day, "08:10", COFFEE_WARM) for day in (29, 30)]
    (found,) = find_patterns(runs, [], ZONE)
    assert [len(s.watts) for s in found.shapes] == [2, 1]
    assert len(found.runs) == 6
    assert look(found, 4).heats_up


def test_another_device_with_the_same_last_step():
    """It never runs soon after the first one, so it is not that one when warm."""
    runs = [run(day, "08:00", COFFEE_COLD) for day in (27, 28, 29, 30)]
    runs += [run(day, "18:00", COFFEE_WARM) for day in (27, 28, 29, 30)]
    assert len(find_patterns(runs, [], ZONE)) == 2


def test_phases_stay_apart():
    """A run without a phase joins one of them, and does not connect them."""
    runs = [run(d, "08:00", KETTLE, "L1") for d in (27, 28, 29, 30)]
    runs += [run(d, "12:00", KETTLE, "L3") for d in (27, 28, 29, 30)]
    runs += [run(d, "18:00", KETTLE, None) for d in (27, 28)]
    found = find_patterns(runs, [], ZONE)
    assert sorted(p.phase or "" for p in found) == ["L1", "L3"]
    assert sum(len(p.runs) for p in found) == 10


def test_a_hob_is_not_a_kettle():
    """The same watts and phase, but on and off all the time."""
    kettle = [run(d, "08:00", ((2000, 60),)) for d in (27, 28, 29, 30)]
    hob = [run(d, f"18:{m:02}", ((2000, 30),)) for d in (29, 30) for m in range(9)]
    found = find_patterns(kettle + hob, [], ZONE)
    assert {p.shapes[0].cycles: len(p.runs) for p in found} == {True: 18, False: 4}


def test_named_patterns_take_their_runs_first():
    known = Known("kettle", (Shape((1950.0,), 180.0),), "L3")
    runs = [run(30, "08:00", KETTLE), run(30, "09:00", MICROWAVE)]
    (found,) = find_patterns(runs, [known], ZONE)
    assert found.known == "kettle"
    assert [r.start for r in found.runs] == [at(30, "08:00")]


def test_a_named_pattern_without_runs_stays():
    known = Known("kettle", (Shape((1950.0,), 180.0),), "L3")
    (found,) = find_patterns([], [known], ZONE)
    assert found.runs == ()


def test_round_times():
    lengths = (28, 29, 28, 58, 88, 117)
    runs = [
        run(25 + i, "10:00", ((1500, seconds),)) for i, seconds in enumerate(lengths)
    ]
    found = look(find_patterns(runs, [], ZONE)[0], 14)
    assert found.timer
    assert suggest(found)[0].kind == "Microwave"


def test_other_times_are_not_round():
    runs = [run(25 + i, "10:00", ((1500, 40 + i),)) for i in range(5)]
    assert not look(find_patterns(runs, [], ZONE)[0], 14).timer


KETTLE_LOOK = Look(1920, 210, 1, 3.5, 2)
OVEN_LOOK = Look(2330, 150, 6, 55, 1.8)
COFFEE_LOOK = Look(1020, 215, 1, 4, 1, heats_up=True)


@pytest.mark.parametrize(
    ("seen", "kind"), ((KETTLE_LOOK, "Kettle"), (COFFEE_LOOK, "Filter coffee machine"))
)
def test_suggestions(seen, kind):
    assert suggest(seen)[0].kind == kind


def test_a_device_with_a_plug_is_no_suggestion():
    assert "Washing machine" in [s.kind for s in suggest(OVEN_LOOK)]
    found = suggest(OVEN_LOOK, ["The washing machine plug", "Dishwasher"])
    assert found[0].kind == "Oven"
    assert "Washing machine" not in [s.kind for s in found]


def test_nothing_fits():
    assert suggest(Look(9000, 5, 1, 0.1, 50)) == []
