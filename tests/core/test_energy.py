"""The energy of runs, divided over the hours."""

from __future__ import annotations

import pytest

from custom_components.home_power_ledger.core.energy import by_hour
from tests.core.test_patterns import run
from tests.kitchen import COFFEE_COLD, KETTLE, at


def test_in_one_hour():
    found = by_hour([run(30, "08:10", KETTLE), run(30, "08:40", COFFEE_COLD)])
    assert list(found) == [at(30, "08:00")]
    kwh = (2000 * 200 + 1600 * 70 + 1000 * 150) / 3.6e6
    assert sum(found.values()) == pytest.approx(kwh)


def test_over_two_full_hours():
    found = by_hour([run(30, "08:30", ((1000, 2 * 3600),))])
    assert [found[int(at(30, f"{h:02}:00"))] for h in (8, 9, 10)] == pytest.approx(
        [0.5, 1.0, 0.5]
    )
