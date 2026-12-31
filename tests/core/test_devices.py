"""Which pattern belongs to which device that somebody owns."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.home_power_ledger.core.catalogue import kinds_without_plug
from custom_components.home_power_ledger.core.devices import (
    Device,
    Refused,
    each_use,
    habit,
    questions,
)
from custom_components.home_power_ledger.core.patterns import (
    Pattern,
    Shape,
    find_patterns,
)
from tests.core.test_patterns import run
from tests.home import ZONE
from tests.kitchen import COFFEE_COLD, COFFEE_WARM, KETTLE, at

DAYS = 7
NOW = at(31, "22:00")
WEEK = range(24, 31)


def known(*devices):
    return [k for d in devices if (k := d.known)]


def kitchen(*devices, runs):
    return questions(devices, find_patterns(runs, known(*devices), ZONE), DAYS, NOW)


def confirmed(device: Device, pattern: Pattern) -> Device:
    phases = (pattern.phase,) if pattern.phase else ()
    return replace(device, shapes=pattern.shapes, phases=phases)


ON_L3 = [run(d, "08:00", KETTLE, "L3") for d in WEEK]
ON_L1 = [run(d, "12:00", KETTLE, "L1") for d in (27, 28, 29, 30)]


def test_there_is_only_one_kettle():
    asked = kitchen(Device("Kettle"), runs=ON_L3 + ON_L1)
    assert {name: p.phase for name, p in asked.items()} == {"Kettle": "L3"}
    # And no question about the other phase after that
    kettle = confirmed(Device("Kettle"), asked["Kettle"])
    assert kitchen(kettle, runs=ON_L3 + ON_L1) == {}


def test_a_device_from_the_cupboard_can_change_its_phase():
    asked = kitchen(Device("Hair dryer"), runs=ON_L3 + ON_L1)
    dryer = confirmed(Device("Hair dryer"), asked["Hair dryer"])
    (found,) = find_patterns(ON_L3 + ON_L1, known(dryer), ZONE)
    assert len(found.runs) == len(ON_L3 + ON_L1)


def test_two_devices_do_not_get_the_same_pattern():
    asked = kitchen(Device("Kettle"), Device("Hair dryer"), runs=ON_L3)
    assert list(asked) == ["Kettle"]


def test_a_hob_has_several():
    zones = [
        run(d, f"18:{m:02}", ((watts, 30),), phase)
        for d in (28, 29, 30)
        for m in range(10)
        for watts, phase in ((1200, "L1"), (1900, "L2"))
    ]
    hob = Device("Ceramic hob")
    first = kitchen(hob, runs=zones)["Ceramic hob"]
    second = kitchen(confirmed(hob, first), runs=zones)["Ceramic hob"]
    assert {first.phase, second.phase} == {"L1", "L2"}


def test_no_means_no():
    pattern = kitchen(Device("Kettle"), runs=ON_L3)["Kettle"]
    refused = (Refused(pattern.shapes[0], pattern.phase),)
    asked = kitchen(Device("Kettle", refused=refused), runs=ON_L3 + ON_L1)
    assert asked["Kettle"].phase == "L1"


def test_later():
    assert kitchen(Device("Kettle", later=NOW + 1), runs=ON_L3) == {}
    assert kitchen(Device("Kettle", later=NOW - 1), runs=ON_L3)


def test_a_device_that_is_not_in_the_catalogue():
    raclette = Device("Raclette")
    assert kitchen(raclette, runs=ON_L3) == {}
    # One use, in the middle of others, does not tell if it switches in turns.
    shown = replace(raclette, shapes=(Shape((2000.0,), 200.0, None),), phases=("L1",))
    (found,) = find_patterns(ON_L3, known(shown), ZONE)
    assert found.known == "Raclette"
    assert len(found.runs) == len(ON_L3)


def test_a_name_with_more_words():
    assert list(kitchen(Device("Kettle upstairs"), runs=ON_L3)) == ["Kettle upstairs"]


COFFEE = [run(d, "08:00", COFFEE_COLD) for d in WEEK]


def test_another_way_to_run():
    """Without a full run before it, a warm one is only a possible match."""
    machine = Device("Filter coffee machine")
    pattern = kitchen(machine, runs=COFFEE)["Filter coffee machine"]
    machine = confirmed(machine, pattern)
    warm = [run(d, "15:00", COFFEE_WARM) for d in WEEK]
    assert kitchen(machine, runs=COFFEE + warm)["Filter coffee machine"].runs[
        0
    ].start == at(24, "15:00")
    # It cannot run twice at the same time.
    same_time = [run(d, "08:01", COFFEE_WARM) for d in WEEK]
    assert kitchen(machine, runs=COFFEE + same_time) == {}


def test_a_kettle_that_heats_in_bursts():
    """Water at 40 degrees needs little energy, in a few bursts."""
    bursts = [
        run(d, time, ((watts, 18),), "L3")
        for d in WEEK
        for time, watts in (("21:00", 1960), ("21:01", 2000))
    ]
    kettle = Device("Kettle")
    # Not enough for a question about a new device
    assert kitchen(kettle, runs=bursts[::2]) == {}
    kettle = confirmed(kettle, kitchen(kettle, runs=ON_L3)["Kettle"])
    pattern = kitchen(kettle, runs=ON_L3 + bursts)["Kettle"]
    assert len(pattern.runs) == 2 * len(WEEK)
    assert [seconds for _, seconds in each_use(pattern)] == [78] * len(WEEK)
    # With other watts, it is too little to ask about.
    other = [run(d, "21:00", ((2200, 18),), "L3") for d in WEEK]
    assert kitchen(kettle, runs=ON_L3 + other) == {}


def test_little_energy_is_no_question():
    small = [run(d, "08:00", ((500, 15),)) for d in WEEK]
    assert kitchen(Device("Vacuum cleaner"), runs=small) == {}


@pytest.mark.parametrize(
    ("plugs", "gone"),
    (
        (["dryer_plug"], {"Heat pump dryer", "Condenser dryer"}),
        (["Washing Machine Plug"], {"Washing machine"}),
        ([], set()),
    ),
)
def test_devices_with_a_plug_are_not_offered(plugs, gone):
    everything = {k.name for k in kinds_without_plug([])}
    assert everything - {k.name for k in kinds_without_plug(plugs)} == gone


def test_habits():
    (kettle,) = find_patterns(ON_L3, [], ZONE)
    assert habit(kettle, DAYS, ZONE) == (
        "Runs for about 3 minutes in one go, about once a day, mostly in the morning."
    )
    (coffee,) = find_patterns(COFFEE, [], ZONE)
    assert habit(coffee, DAYS, ZONE) == (
        "Starts strong for about a minute, then goes on with less, for 4 minutes in "
        "all, about once a day, mostly in the morning."
    )
    oven = [
        run(d, f"{12 + m // 60}:{m % 60:02}", ((2300, 150),))
        for d in (28, 30)
        for m in range(0, 60, 10)
    ]
    (found,) = find_patterns(oven, [], ZONE)
    assert habit(found, DAYS, ZONE) == (
        "Switches on and off by itself for about an hour, about twice a week, "
        "mostly around noon."
    )
    # An hour in the oven is one use.
    assert [round(seconds / 60) for _, seconds in each_use(found)] == [52, 52]


def test_nothing_to_tell():
    assert habit(Pattern((Shape((1.0,), 1.0),), None, ()), DAYS, ZONE) == ""
