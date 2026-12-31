"""Reading a file that was recorded without Home Assistant."""

from __future__ import annotations

import json

import pytest

from custom_components.home_power_ledger.core.survey import SurveyError, read_survey
from custom_components.home_power_ledger.core.switching import Problem, Result

HEADER = '{"home_power_ledger_survey": 2, "hold": 90}'


def line(**row):
    return json.dumps(row)


def reading(t, house, l2=1.0, **more):
    currents = {"L1": 0.5, "L2": l2, "L3": 0.5}
    return line(t=t, house=house, currents=currents, **more)


def switch(name, off, on=None, **more):
    lines = [line(t=off, switch="off", name=name, **more)]
    return lines if on is None else [*lines, line(t=on, switch="on", name=name)]


def survey(*missing, end=600):
    """The office is off from 100 to 190, the cellar from 290 to 380."""
    lines = [HEADER]
    for t in range(0, end, 5):
        office = 0 if 100 <= t < 190 else 120
        cellar = 0 if 290 <= t < 380 else 40
        if t not in missing:
            lines.append(reading(t, 100 + office + cellar, 0.5 + office / 200))
    return [
        *lines,
        *switch("Office", 100, 190),
        line(t=110, about="Office", group="RCD 1", note="printer"),
        line(t=250, note="a note alone"),
        *switch("Cellar", 290, 380),
        "",
    ]


def test_reads_all_tests():
    found = read_survey(survey())
    office, cellar = found.tested
    assert found.damaged == 0
    assert isinstance(office.result, Result)
    assert isinstance(cellar.result, Result)
    assert (office.name, office.times) == ("Office", [100])
    assert (office.group, office.note) == ("RCD 1", "printer")
    assert office.result.watts == pytest.approx(120)
    assert office.result.phase == "L2"
    assert office.result.confirmed
    assert cellar.result.watts == pytest.approx(40)
    assert cellar.result.phase is None


def test_a_gap_spoils_only_the_test_that_it_is_in():
    office, cellar = read_survey(survey(*range(125, 170, 5))).tested
    assert office.result is Problem.NO_DATA
    assert isinstance(cellar.result, Result)


def test_a_gap_that_no_level_needs():
    """Off for ten minutes, with a gap in the middle."""
    lines = [
        reading(t, 100 + (0 if 100 <= t < 700 else 60))
        for t in range(0, 1000, 5)
        if not 300 < t < 400
    ]
    (office,) = read_survey([HEADER, *lines, *switch("Office", 100, 700)]).tested
    assert isinstance(office.result, Result)


def test_a_recording_that_stopped_after_the_first_step():
    (office, cellar) = read_survey(survey(end=370)).tested
    assert isinstance(office.result, Result)
    assert isinstance(cellar.result, Result)
    assert cellar.result.watts == pytest.approx(40)
    assert not cellar.result.confirmed


def test_an_inverter_that_repeats_old_values():
    lines = [
        reading(t, 312, raw={"1": "00" if t > 120 else f"{t:04x}"})
        for t in range(0, 400, 5)
    ]
    (office,) = read_survey([HEADER, *lines, *switch("Office", 150, 240)]).tested
    assert office.result is Problem.NO_DATA


@pytest.mark.parametrize("end", ('{"t": 600, "hou', "\0\0\0\0", "[1, 2]"))
def test_a_crash_costs_one_line(end):
    lines = survey()
    found = read_survey([*lines[:30], end, *lines[30:], end])
    assert len(found.tested) == 2
    assert found.damaged == (0 if end.startswith("\0") else 2)


def test_a_file_with_two_parts():
    lines = [*survey(), HEADER]
    lines += [reading(t, 300 if t >= 9100 else 360) for t in range(9000, 9200, 5)]
    office, _, attic = read_survey([*lines, *switch("Attic", 9100)]).tested
    assert isinstance(office.result, Result)
    assert isinstance(attic.result, Result)
    assert attic.result.watts == 60


def test_a_test_that_was_cancelled():
    lines = [
        *survey(),
        *switch("Attic", 500),
        line(t=501, switch="cancel", name="Attic"),
    ]
    assert [t.name for t in read_survey(lines).tested] == ["Office", "Cellar"]


def test_a_check_tells_if_the_circuits_add_up():
    """An RCD with the office on it, switched off in three steps."""
    lines = survey(end=420)
    for t in range(420, 900, 5):
        done = min(3, max(0, (t - 600) // 10 + 1)) if t < 720 else 0
        lines.append(reading(t, 260 - 40 * done))
    lines += [
        line(t=600, switch="off", name="RCD 1", check=True),
        line(t=625, switch="done", name="RCD 1"),
        line(t=720, switch="on", name="RCD 1", check=True),
        line(t=725, switch="done", name="RCD 1"),
    ]
    found = read_survey(lines)
    assert [t.name for t in found.circuits] == ["Office", "Cellar"]
    (check,) = found.checks
    assert isinstance(check.result, Result)
    assert (check.result.watts, check.result.rest) == (120, 140)
    assert found.sum_for(check) == pytest.approx(120)
    check.name = "All"
    assert found.sum_for(check) == pytest.approx(160)
    # What does not draw anything now is not a part of it.
    found.circuits[1].left_off = True
    assert found.sum_for(check) == pytest.approx(120)
    check.name = "RCD 7"
    assert found.sum_for(check) is None


def test_a_check_with_the_name_of_a_circuit():
    lines = [*survey(), *switch("Office", 500, check=True)]
    found = read_survey(lines)
    assert [len(t.tests) for t in found.tested] == [1, 1, 1]
    assert len(found.checks) == 1


def test_knows_what_was_off_at_the_end():
    lines = [*survey(), *switch("Attic", 500)]
    assert read_survey(lines).still_off == "Attic"
    lines.append(line(t=510, switch="left", name="Attic"))
    assert read_survey(lines).still_off is None


@pytest.mark.parametrize(
    "lines",
    (
        [],
        ["not json"],
        ['{"something": "else"}'],
        ['{"home_power_ledger_survey": 1, "hold": 90}'],
        [HEADER, '{"t": 1, "house": "much", "currents": {}}'],
        [HEADER, '{"house": 1, "currents": {}}'],
    ),
)
def test_refuses_other_files(lines):
    with pytest.raises(SurveyError):
        read_survey(lines)
