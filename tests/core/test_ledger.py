"""The ledger adds up, and finds the load that is always on."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

import pytest

from custom_components.home_power_ledger.core.ledger import (
    MIN_DAYS,
    Circuit,
    full_days,
    make_ledger,
    quietest,
)
from tests.home import FREEZER_W, NETWORK_W, ZONE, freezer, hours, house, phases

WEEK = hours(date(2026, 12, 1), 7)


def ledger(times=WEEK, **more):
    more = {"devices": {"freezer": freezer(times)}, "phases": phases(times)} | more
    return make_ledger(house(times), zone=ZONE, **more)


def test_adds_up_to_the_house():
    result = ledger(circuits=[Circuit("a", "Office", 120)])
    assert result.house == pytest.approx(0.25 * 24 + 2)
    assert result.measured == pytest.approx(0.05 * 24)
    assert result.tested == pytest.approx(0.12 * 24)
    assert result.measured + result.tested + result.unmapped == pytest.approx(
        result.house
    )
    assert result.unmapped_share == pytest.approx(result.unmapped / result.house)


def test_finds_the_always_on_load_without_the_plugs():
    result = ledger()
    assert result.always_on == pytest.approx(NETWORK_W)
    assert result.always_on_measured == pytest.approx(FREEZER_W)
    assert result.phases == pytest.approx({"L1": 50, "L2": 200, "L3": 0})
    assert result.phase_days == 7


def test_a_test_explains_a_part_of_it():
    result = ledger(circuits=[Circuit("a", "Office", 120)])
    assert result.always_on_unexplained == pytest.approx(NETWORK_W - 120)


def test_a_metered_device_on_a_circuit_counts_once():
    result = ledger(circuits=[Circuit("a", "Cellar", 130, devices=["freezer"])])
    assert result.circuits["a"] == pytest.approx(130 - FREEZER_W)
    assert result.always_on_unexplained == pytest.approx(NETWORK_W - 80)


def test_a_plug_of_a_device_on_a_circuit_is_on_the_circuit():
    office = Circuit("a", "Office", 150)
    result = ledger(circuits=[office, Circuit("b", "PC", 60, ["freezer"], "a")])
    assert result.always_on_tested == pytest.approx(100)
    assert result.circuits_left == pytest.approx({"a": 90})


def test_a_plug_that_is_new():
    """It has data for two days only."""
    new = {h: v for h, v in freezer(WEEK).items() if h >= WEEK[-48]}
    result = ledger(
        devices={"freezer": new}, circuits=[Circuit("a", "Cellar", 130, ["freezer"])]
    )
    assert result.devices_always_on["freezer"] == pytest.approx(FREEZER_W)
    assert result.circuits["a"] == pytest.approx(80)
    assert result.always_on == pytest.approx(NETWORK_W)


def test_what_is_not_always_on_does_not_count_as_energy():
    oven = Circuit("a", "Oven", 2000)
    assert ledger(circuits=[oven]).too_much_tested
    result = ledger(circuits=[replace(oven, always_on=False)])
    assert result.tested == 0
    assert not result.too_much_tested
    # A clock on it is always on.
    clock = Circuit("b", "Clock", 5, (), "a")
    result = ledger(circuits=[replace(oven, always_on=False), clock])
    assert result.always_on_tested == 5
    assert result.circuits_left == {}


def test_a_device_on_a_tested_circuit_counts_once():
    office, computer = Circuit("a", "Office", 120), Circuit("b", "PC", 50, (), "a")
    assert ledger(circuits=[office, computer]).always_on_tested == pytest.approx(120)
    # The circuit was removed since, so the device stands for itself.
    assert ledger(circuits=[computer]).always_on_tested == pytest.approx(50)


def test_a_late_plug_does_not_move_the_always_on_load():
    """The plug reports the energy of three hours at once, at night."""
    late = freezer(WEEK)
    for h in WEEK:
        hour = datetime.fromtimestamp(h, ZONE).hour
        if hour in (1, 2, 3):
            late[h] = 0.15 if hour == 3 else 0.0
    assert ledger(devices={"freezer": late}).always_on == pytest.approx(
        NETWORK_W, abs=20
    )


def test_the_power_sensor_corrects_a_late_house_counter():
    """Every second night, the counter reports nothing for three hours."""
    counter = house(WEEK)
    for h in WEEK:
        time = datetime.fromtimestamp(h, ZONE)
        if time.day % 2 and time.hour in (1, 2, 3):
            counter[h] = 0.0
        if time.day % 2 and time.hour == 4:
            counter[h] += 0.75
    power = {h: kwh * 1000 for h, kwh in house(WEEK).items()}
    devices = {"freezer": freezer(WEEK)}
    without = make_ledger(counter, devices, ZONE)
    assert without.always_on == pytest.approx(NETWORK_W - 100, abs=100)
    assert without.always_on != pytest.approx(NETWORK_W, abs=10)
    result = make_ledger(counter, devices, ZONE, power)
    assert result.always_on == pytest.approx(NETWORK_W)
    # The energy of the day is right in the counter.
    assert result.house == pytest.approx(8)


def test_a_day_without_power_readings_uses_the_counter():
    power = {h: kwh * 1000 for h, kwh in house(WEEK).items()}
    del power[WEEK[30]]
    assert ledger(power=power).always_on == pytest.approx(NETWORK_W)


def test_a_counter_that_starts_again_is_not_negative_energy():
    broken = freezer(WEEK) | {WEEK[30]: -800.0}
    assert ledger(devices={"freezer": broken}).measured == pytest.approx(1.2, abs=0.01)


def test_a_house_counter_that_starts_again():
    broken = house(WEEK) | {WEEK[30]: -800.0}
    assert make_ledger(broken, {}, ZONE).house == pytest.approx(8, abs=0.1)


def test_phases_that_do_not_show_the_house_do_not_count():
    """A battery feeds the house at night, so the grid shows less."""
    fed = phases(WEEK) | {"L2": dict.fromkeys(WEEK, NETWORK_W - 150)}
    result = ledger(phases=fed)
    assert result.phases == {}
    assert result.phase_days == 0
    assert result.always_on == pytest.approx(NETWORK_W)


@pytest.mark.parametrize("days", range(MIN_DAYS))
def test_waits_for_enough_days(days):
    result = ledger(hours(date(2026, 12, 1), days))
    assert not result.ready
    assert result.days == days
    assert result.unmapped_share is None


def test_an_incomplete_day_does_not_count():
    result = ledger(WEEK[:-5])
    assert result.days == 6
    assert result.last_day == "2026-12-06"
    assert result.house == pytest.approx(8)


@pytest.mark.parametrize(
    ("day", "length"), ((date(2026, 3, 29), 23), (date(2026, 10, 25), 25))
)
def test_counts_the_days_on_which_the_clock_changes(day, length):
    days = full_days(house(hours(day, 1)), ZONE)
    assert [len(h) for h in days.values()] == [length]


def test_the_quietest_hours_can_be_at_any_time():
    use = dict.fromkeys(WEEK[:24], 1.0) | dict.fromkeys(WEEK[9:13], 0.1)
    assert quietest(use, WEEK[:24]) == WEEK[9:13]


def test_works_without_plugs_and_phases():
    result = make_ledger(house(WEEK), {}, ZONE)
    assert result.measured == 0
    assert result.always_on == pytest.approx(FREEZER_W + NETWORK_W)
