"""Tests that were recorded while Home Assistant was off.

`scripts/record_survey.py` writes the file. It has one JSON object in each line:

    {"home_power_ledger_survey": 2, "hold": 90}
    {"t": 1798740000.0, "house": 312.0, "currents": {"L1": 0.5}, "raw": {...}}
    {"t": 1798740090.0, "switch": "off", "name": "Office"}
    {"t": 1798740180.0, "switch": "on", "name": "Office"}
    {"t": 1798740200.0, "about": "Office", "group": "RCD 1", "note": "printer"}
    {"t": 1798740300.0, "note": "computer unplugged"}

A test of several circuits at once has "check": true. It is not a circuit of its
own, but shows if the circuits add up. {"switch": "done"} tells when the last of
them was switched, or when a computer has shut down. {"switch": "left"} is a circuit
that stays off, and {"switch": "cancel"} removes the test that is open.

Only readings, times and notes are in the file. The result is calculated here, in
the same way as for a test in Home Assistant. So a better method can use the same
file again. "raw" has more than this method needs.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .switching import Problem, Result, combine, measure

FORMAT = "home_power_ledger_survey"
VERSION = 2
# With an older reading, a level is not known.
LONGEST_GAP = 20.0
# The name of the check of all circuits
ALL = "all"


class SurveyError(ValueError):
    """The file is not a survey."""


@dataclass
class Tested:
    """A circuit, or a check of several, with all of its tests."""

    name: str
    check: bool = False
    group: str = ""
    note: str = ""
    # It stays off for the rest of the survey.
    left_off: bool = False
    # When it was switched off in each test, and the result
    times: list[float] = field(default_factory=list)
    tests: list[Result | Problem] = field(default_factory=list)

    @property
    def result(self) -> Result | Problem:
        """Of all tests together"""
        return combine(self.tests)

    @property
    def draws_now(self) -> float:
        """What a check that comes later finds of it."""
        result = self.result
        if self.left_off or isinstance(result, Problem):
            return 0.0
        return result.watts if result.after is None else result.after


def _plain(name: str) -> str:
    return "".join(name.lower().split())


@dataclass
class Survey:
    tested: list[Tested]
    # Lines that cannot be read, for example after a crash
    damaged: int = 0
    # What was off when the recording stopped
    still_off: str | None = None
    # When the last reading was
    end: float = 0.0

    @property
    def circuits(self) -> list[Tested]:
        return [t for t in self.tested if not t.check]

    @property
    def checks(self) -> list[Tested]:
        return [t for t in self.tested if t.check]

    def sum_for(self, check: Tested) -> float | None:
        """What the circuits of a check draw: all, or those of the group that has its
        name. Nothing if there is no such group."""
        name = _plain(check.name)
        found = [c for c in self.circuits if name in (ALL, _plain(c.group))]
        return sum(c.draws_now for c in found) if found else None


@dataclass
class _Switched:
    name: str
    check: bool
    off: float
    on: float | None = None
    # How long it took to switch all of it off, and on
    took: list[float] = field(default_factory=lambda: [0.0, 0.0])
    left: bool = False


def _switch(switched: list[_Switched], row: Mapping[str, Any]) -> None:
    what, name, time = row["switch"], str(row["name"]), float(row["t"])
    if what == "off":
        switched.append(_Switched(name, bool(row.get("check")), time))
    elif switched and (last := switched[-1]).name == name:
        if what == "on":
            last.on = time
        elif what == "done" and last.on is None:
            last.took[0] = time - last.off
        elif what == "done" and last.on is not None:
            last.took[1] = time - last.on
        elif what == "left":
            last.left = True
        elif what == "cancel":
            switched.pop()


def _rows(lines: Iterable[str]) -> tuple[list[Mapping[str, Any]], int]:
    rows: list[Mapping[str, Any]] = []
    damaged = 0
    for line in lines:
        # A crash can leave zeros.
        if not (text := line.strip("\0 \t\r\n")):
            continue
        try:
            row = json.loads(text)
        except ValueError:
            row = None
        if isinstance(row, dict):
            rows.append(row)
        else:
            damaged += 1
    return rows, damaged


def read_survey(lines: Iterable[str]) -> Survey:
    """All tests, in order. A file can have several parts, each with a header."""
    rows, damaged = _rows(lines)
    if not rows or rows[0].get(FORMAT) != VERSION:
        raise SurveyError("Not a survey, or of another version")

    house: list[tuple[float, float]] = []
    currents: dict[str, list[tuple[float, float]]] = defaultdict(list)
    switched: list[_Switched] = []
    about: dict[str, dict[str, Any]] = defaultdict(dict)
    hold, last_raw = 90.0, None
    try:
        for row in rows:
            if FORMAT in row:
                hold = float(row["hold"])
            elif "house" in row:
                # An inverter that hangs repeats its last answer word for word.
                if (raw := row.get("raw")) and raw == last_raw:
                    continue
                last_raw = raw
                time = float(row["t"])
                house.append((time, float(row["house"])))
                for phase, amps in row["currents"].items():
                    currents[phase].append((time, float(amps)))
            elif "switch" in row:
                _switch(switched, row)
            elif "about" in row:
                # A repeat without a note keeps the first one.
                about[str(row["about"])].update({k: v for k, v in row.items() if v})
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        raise SurveyError(str(err)) from err

    found: dict[tuple[str, bool], Tested] = {}
    for i, test in enumerate(switched):
        start = test.off if test.on is None else test.on
        end = start + sum(test.took) + hold
        if i + 1 < len(switched):
            end = min(end, switched[i + 1].off)
        result = measure(
            house,
            test.off,
            test.on,
            end,
            currents,
            hold,
            LONGEST_GAP,
            (test.took[0], test.took[1]),
        )
        details = {} if test.check else about.get(test.name, {})
        entry = found.setdefault(
            (test.name, test.check),
            Tested(
                test.name,
                test.check,
                str(details.get("group") or ""),
                str(details.get("note") or ""),
            ),
        )
        entry.left_off = test.left
        entry.times.append(test.off)
        entry.tests.append(result)
    last = switched[-1] if switched else None
    return Survey(
        list(found.values()),
        damaged,
        last.name if last and last.on is None and not last.left else None,
        house[-1][0] if house else 0.0,
    )
