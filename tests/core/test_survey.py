"""Reading a file that was recorded without Home Assistant."""

from __future__ import annotations

import json

import pytest

from custom_components.home_power_ledger.core.survey import SurveyError, read_survey
from custom_components.home_power_ledger.core.switching import Problem, Result

HEADER = '{"home_power_ledger_survey": 1, "hold": 90}'


def reading(t, house, l2=1.0):
    currents = {"L1": 0.5, "L2": l2, "L3": 0.5}
    return json.dumps({"t": t, "house": house, "currents": currents})


def survey(*missing, end=600):
    """The office is off from 100 to 190, the cellar from 290 to 380."""
    lines = [HEADER]
    for t in range(0, end, 5):
        office = 0 if 100 <= t < 190 else 120
        cellar = 0 if 290 <= t < 380 else 40
        if t not in missing:
            lines.append(reading(t, 100 + office + cellar, 0.5 + office / 200))
    lines += [
        json.dumps({"circuit": "Office", "off": 100, "on": 190}),
        json.dumps({"circuit": "Cellar", "off": 290, "on": 380}),
        "",
    ]
    return lines


def test_reads_all_tests():
    office, cellar = read_survey(survey())
    assert isinstance(office.result, Result)
    assert isinstance(cellar.result, Result)
    assert (office.circuit, office.off) == ("Office", 100)
    assert office.result.watts == pytest.approx(120)
    assert office.result.phase == "L2"
    assert cellar.result.watts == pytest.approx(40)
    assert cellar.result.phase is None


def test_a_gap_spoils_only_the_test_that_it_is_in():
    office, cellar = read_survey(survey(*range(140, 170, 5)))
    assert office.result is Problem.NO_DATA
    assert isinstance(cellar.result, Result)


@pytest.mark.parametrize(
    ("end", "problem"), ((300, Problem.NO_DATA), (400, Problem.TOO_SHORT))
)
def test_a_recording_that_stopped_too_early(end, problem):
    office, cellar = read_survey(survey(end=end))
    assert isinstance(office.result, Result)
    assert cellar.result is problem


@pytest.mark.parametrize(
    "lines",
    (
        [],
        ["not json"],
        ['{"something": "else"}'],
        ["[1, 2]"],
        ['{"home_power_ledger_survey": 2, "hold": 90}'],
        [HEADER, '{"t": 1}'],
        [HEADER, '{"t": 1, "house": "much", "currents": {}}'],
    ),
)
def test_refuses_other_files(lines):
    with pytest.raises(SurveyError):
        read_survey(lines)
