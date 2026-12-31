"""What a circuit or a device draws, from switching it off and on again.

The power of the house gives the watts. The current of each phase only tells
which phase it is: many small devices take more current than their power needs,
so current times voltage is too high for them.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from statistics import median

# Time in seconds since 1970 and the value from then on, in order
type Samples = Sequence[tuple[float, float]]

# The tap and the switch are not at the same moment, and a sensor can spread a
# step over a few readings.
BEFORE_SWITCH = 10
AFTER_SWITCH = 20
# The shortest time to look at each level
SHORTEST = 30
STEP = 5
# How far the levels before and after may differ, and how much each may move
DRIFT_W = 15.0
DRIFT = 0.25
# No result is more exact than this.
RESOLUTION_W = 2.0
# One phase must take most of the change, and clearly more than the others.
PHASE_LEAD = 2.0
VOLTS = 230.0


class Problem(StrEnum):
    """Why a test has no result."""

    TOO_SHORT = "too_short"
    NO_DATA = "no_data"
    UNSTEADY = "unsteady"


@dataclass(frozen=True)
class Result:
    watts: float
    error: float
    phase: str | None


@dataclass(frozen=True)
class _Level:
    middle: float
    # Between the values that leave out the lowest and the highest tenth
    spread: float


def _level(samples: Samples, start: float, end: float) -> _Level | None:
    times = [t for t, _ in samples]
    values = []
    at = start
    while at <= end:
        if (i := bisect_right(times, at) - 1) < 0:
            return None
        values.append(samples[i][1])
        at += STEP
    values.sort()
    tenth = len(values) // 10
    return _Level(median(values), values[-1 - tenth] - values[tenth])


def shortest_wait() -> int:
    """The time that each state must last, in seconds."""
    return BEFORE_SWITCH + AFTER_SWITCH + SHORTEST


def measure(
    house: Samples,
    off: float,
    on: float,
    end: float,
    currents: Mapping[str, Samples] | None = None,
    hold: float = 90,
) -> Result | Problem:
    """off, on: when it was switched. end: until when it was on after that.
    hold: how far from each switch to look, so it may be off for hours."""
    spans = (
        (off - hold, off - BEFORE_SWITCH),
        (off + AFTER_SWITCH, min(off + hold, on - BEFORE_SWITCH)),
        (max(on - hold, off + AFTER_SWITCH), on - BEFORE_SWITCH),
        (on + AFTER_SWITCH, min(end, on + hold)),
    )
    if any(b - a < SHORTEST for a, b in spans):
        return Problem.TOO_SHORT
    levels = [x for a, b in spans if (x := _level(house, a, b))]
    if len(levels) < len(spans):
        return Problem.NO_DATA
    going_off, going_on = _steps(levels)
    watts = (going_off + going_on) / 2
    drift = abs(going_off - going_on)
    allowed = max(DRIFT_W, DRIFT * abs(watts))
    if max(drift, *(x.spread for x in levels)) > allowed:
        return Problem.UNSTEADY
    return Result(
        max(0.0, watts),
        max(RESOLUTION_W, drift),
        _phase(currents or {}, spans, watts),
    )


def _steps(levels: Sequence[_Level]) -> tuple[float, float]:
    before, off_first, off_last, after = (x.middle for x in levels)
    return before - off_first, after - off_last


def _phase(
    currents: Mapping[str, Samples],
    spans: Sequence[tuple[float, float]],
    watts: float,
) -> str | None:
    steps = {}
    for name, samples in currents.items():
        levels = [x for a, b in spans if (x := _level(samples, a, b))]
        if len(levels) < len(spans):
            return None
        steps[name] = sum(_steps(levels)) / 2
    if len(steps) < 2:
        return None
    first, second = sorted(steps, key=lambda n: steps[n], reverse=True)[:2]
    clear = steps[first] >= PHASE_LEAD * abs(steps[second])
    return first if clear and steps[first] * VOLTS >= watts / 2 > 0 else None
