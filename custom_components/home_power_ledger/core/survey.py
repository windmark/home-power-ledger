"""Tests that were recorded while Home Assistant was off.

`scripts/record_survey.py` writes the file. It has one JSON object in each line,
so that a crash loses nothing:

    {"home_power_ledger_survey": 1, "hold": 90}
    {"t": 1798740000.0, "house": 312.0, "currents": {"L1": 0.5, "L2": 1.1}}
    {"circuit": "Office", "off": 1798740090.0, "on": 1798740180.0}

Only readings and times are in it. The result is calculated here, in the same way
as for a test in Home Assistant.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise

from .switching import Problem, Result, measure

FORMAT = "home_power_ledger_survey"
VERSION = 1
# With a longer gap between two readings, a level is not known.
LONGEST_GAP = 20.0


class SurveyError(ValueError):
    """The file is not a survey."""


@dataclass(frozen=True)
class Tested:
    circuit: str
    off: float
    result: Result | Problem


def read_survey(lines: Iterable[str]) -> list[Tested]:
    """The result of each test, in order."""
    house: list[tuple[float, float]] = []
    currents: dict[str, list[tuple[float, float]]] = defaultdict(list)
    switched: list[tuple[str, float, float]] = []
    hold: float | None = None
    try:
        for line in lines:
            if not line.strip():
                continue
            row = json.loads(line)
            if hold is None:
                if row[FORMAT] != VERSION:
                    raise SurveyError("Unknown version")
                hold = float(row["hold"])
            elif "circuit" in row:
                name = str(row["circuit"])
                switched.append((name, float(row["off"]), float(row["on"])))
            else:
                time = float(row["t"])
                house.append((time, float(row["house"])))
                for phase, amps in row["currents"].items():
                    currents[phase].append((time, float(amps)))
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        raise SurveyError(str(err)) from err
    if hold is None:
        raise SurveyError("The file is empty")

    def result(off: float, on: float) -> Result | Problem:
        start, end = off - hold, on + hold
        times = [start, *(t for t, _ in house if start < t < end)]
        gap = any(b - a > LONGEST_GAP for a, b in pairwise(times))
        if gap or times[-1] < on:
            return Problem.NO_DATA
        # The recording can stop before the last step is over.
        return measure(house, off, on, min(end, times[-1]), currents, hold)

    return [Tested(name, off, result(off, on)) for name, off, on in switched]
